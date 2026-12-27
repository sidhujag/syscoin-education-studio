"""Synthetic Google sessions through the real API and disposable PostgreSQL workspace."""
from unittest import TestCase
from unittest.mock import patch

from tests import test_vercel_http as web
from studio import org_pods, org_store as store



class ProfileHTTP(TestCase):
    def setUp(self):
        self.web = web.VercelHTTP()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.client = self.web.client
        self.actor = self.web.engineering
        self.profile = web.API + "member-inspection&member=" + self.actor

    def test_owner_gate_query_and_cold_read_with_no_private_material(self):
        c, w, actor, profile = self.client, self.web, self.actor, self.profile
        self.assertEqual(c.get(profile).status_code, 401)
        reader = w.open()
        w.login("reader", reader)
        self.assertEqual(reader.get(profile).status_code, 403)
        w.login()
        self.assertEqual(c.post(profile, json={}).status_code, 404)
        for url in (web.API+"member-inspection", profile+"&before=1", profile+"&member=marketing",
                    profile+"&role=owner", profile+"%2Fsomeone", profile+"&op=messages"):
            self.assertEqual(c.get(url).status_code, 400, url)
        self.assertEqual(c.get(web.API+"member-inspection&member=missing").status_code, 409)
        with store.database(w.service.swarm.db_path, write=True) as db:
            # Earlier sealed settings and records: explicitly seed history
            # against the real signed placement, never use retired write routes.
            org_pods.configure(db, actor, revision=0, voice="ash", recall=3)
            w.service.private_records.put_note(db, actor, "secret-map", 0, "Hidden title", "Private contents")
            w.service.private_records.put_credential(db, actor, "service-id", 0, "Hidden connection",
                                                   ("private-site","private-account"), b"private-test-secret")
            store.event(db, 1800000000, "owner", "message", "Private subject", "Private question", peer=actor, notify=True)
            before = tuple(store.settings(db))
        with patch.object(w.service.private_records, "list", side_effect=AssertionError("no private reads")):
            original = c.get(profile)
        self.assertEqual(original.status_code, 200, original.text)
        self.assertIn("no-store", original.headers["Cache-Control"])
        data = original.json()
        self.assertEqual(data["settings"], dict(voice="ash", recall=3))
        self.assertEqual(data["mode"], "independent")
        self.assertEqual(data["model"]["route"], "Agent-managed")
        for forbidden in ("secret-map","Hidden","Private","private-","service-id",w.config.owner):
            self.assertNotIn(forbidden, original.text)
        restored = w.cold(c).get(profile).json()
        restored.pop("as_of")
        data.pop("as_of")
        self.assertEqual(restored, data)
        with store.database(w.service.swarm.db_path) as db:
            self.assertEqual(tuple(store.settings(db)), before)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE body='Private question'").fetchone()[0], 1)

    def test_session_revoked_during_inspection_suppresses_response(self):
        from concurrent.futures import ThreadPoolExecutor
        from studio import cloud, cloud_inspection, org_standing
        identity=self.web.service.identity
        other=self.web.open()
        self.web.login(client=other)
        other_token=other.cookies[cloud.SESSION]
        for module,op in ((cloud_inspection,"member-inspection"),(org_standing,"member-standing")):
            with self.subTest(op=op):
                self.web.login()
                token=self.client.cookies[cloud.SESSION]
                profile=web.API+op+"&member="+self.actor
                original=module.view
                def logout():
                    identity.logout(token)
                    self.assertIsNone(identity.validate(token))
                def revoke(*args,**kwargs):
                    result=original(*args,**kwargs)
                    # Commit from another request/transaction while the
                    # original owner projection is still in its snapshot.
                    with ThreadPoolExecutor(max_workers=1) as worker:
                        worker.submit(logout).result(timeout=5)
                    return result
                with patch.object(module,"view",side_effect=revoke) as observed:
                    response=self.client.get(profile)
                observed.assert_called_once()
                self.assertEqual(response.status_code,401)
                self.assertEqual(set(response.json()),{"error"})
                self.assertEqual(self.client.get(profile).status_code,401)
                self.assertEqual(self.client.get(web.API+"session").status_code,401)
                self.assertIsNotNone(identity.validate(other_token))
                self.assertEqual(other.get(profile).status_code,200)
