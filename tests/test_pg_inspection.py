"""Synthetic Google sessions through the real API and disposable PostgreSQL workspace."""
from unittest import TestCase
from unittest.mock import patch

from tests import test_vercel_http as web
from studio import org_pods, org_store as store


PROFILE = web.API + "member-inspection&member=rpc"


class ProfileHTTP(TestCase):
    def setUp(self):
        self.web = web.VercelHTTP()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.client = self.web.client

    def test_owner_gate_query_and_cold_read_with_no_private_material(self):
        c, w = self.client, self.web
        self.assertEqual(c.get(PROFILE).status_code, 401)
        reader = w.open()
        w.login("reader", reader)
        self.assertEqual(reader.get(PROFILE).status_code, 403)
        w.login()
        self.assertEqual(c.post(PROFILE, json={}).status_code, 404)
        for url in (web.API+"member-inspection", PROFILE+"&before=1", PROFILE+"&member=marketing",
                    PROFILE+"&role=owner", PROFILE+"%2Fsomeone", PROFILE+"&op=messages"):
            self.assertEqual(c.get(url).status_code, 400, url)
        self.assertEqual(c.get(web.API+"member-inspection&member=missing").status_code, 409)
        with store.database(w.service.swarm.db_path, write=True) as db:
            org_pods.configure(db, "rpc", revision=0, voice="ash", recall=3)
            w.service.private_records.put_note(db, "rpc", "secret-map", 0, "Hidden title", "Private contents")
            w.service.private_records.put_credential(db, "rpc", "service-id", 0, "Hidden connection",
                                                   ("private-site","private-account"), b"private-test-secret")
            store.event(db, 1800000000, "owner", "message", "Private subject", "Private question", peer="rpc", notify=True)
            before = tuple(store.settings(db))
        with patch.object(w.service.private_records, "list", side_effect=AssertionError("no private reads")):
            original = c.get(PROFILE)
        self.assertEqual(original.status_code, 200, original.text)
        self.assertIn("no-store", original.headers["Cache-Control"])
        data = original.json()
        self.assertEqual(data["settings"], dict(voice="ash", recall=3))
        self.assertEqual(data["mode"], "stopped")
        self.assertEqual(data["model"]["route"], "openai:hosted-model")
        for forbidden in ("secret-map","Hidden","Private","private-","service-id",w.key,w.config.owner):
            self.assertNotIn(forbidden, original.text)
        restored = w.cold(c).get(PROFILE).json()
        restored.pop("as_of")
        data.pop("as_of")
        self.assertEqual(restored, data)
        with store.database(w.service.swarm.db_path) as db:
            self.assertEqual(tuple(store.settings(db)), before)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE body='Private question'").fetchone()[0], 1)

    def test_session_revoked_during_inspection_suppresses_response(self):
        self.web.login()
        original = self.web.service.identity.validate
        def revoke(token):
            user = original(token)
            self.web.service.identity.logout(token)
            return user
        with patch.object(self.web.service.identity, "validate", side_effect=revoke):
            response = self.client.get(PROFILE)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(set(response.json()), {"error"})
