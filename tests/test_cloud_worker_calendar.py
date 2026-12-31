"""The external scheduler calls the actual Studio worker endpoint, with no live identity or traffic."""
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import json
import os
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

from tests.independent_pg_fixture import IndependentService
from studio.agent_arrival import public_key
from tests.test_pg_invitation_check import CONFIG
from studio import (cloud, cloud_invitation_reader as display, cloud_meet, cloud_meet_host as host,
                    cloud_operator_live, cloud_worker, org_attendance, org_store as store, pg_tls)


class WorkerCalendar(TestCase):
    def setUp(self):
        import requests
        from fastapi.testclient import TestClient
        self.enterContext(patch.dict(os.environ, STUDIO_REMOTE_WORKER="1", VERCEL_ENV="production",
            VERCEL_DEPLOYMENT_ID="dpl_calendar", VERCEL_GIT_COMMIT_SHA="c"*40,
            STUDIO_LIVE_OPERATOR="fixture", STUDIO_SHARED_VOICE="1"))
        self.enterContext(patch.object(cloud_operator_live, "route", return_value="a"*64))
        f = self.f = IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.addCleanup(self.assertEqual, f.calls, [])
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        config = replace(f.config, deployment="dpl_calendar")
        self.portal = dict(CONFIG, VERCEL="1", STUDIO_OPERATOR_MEET="1")
        with patch.dict(os.environ, self.portal):
            self.api = f.cold(config)
        self.client = self.enterContext(TestClient(cloud.routes(self.api), base_url=config.origin))
        self.actions, self.status, self.google = [], [], []
        self.oidc = ["fixture-platform-subject"]
        self.during = self.after = self.override = None
        def stamp(offset):
            return dict(dateTime=datetime.fromtimestamp(f.now+offset, timezone.utc).isoformat())
        self.event = dict(id="hidden-id", summary="Design meeting", status="confirmed",
            organizer=dict(email=config.owner), start=stamp(-30), end=stamp(600),
            attendees=[dict(email="engineering@example.org", responseStatus="accepted"),
                       dict(email="another@example.org", responseStatus="accepted")],
            description="hidden description", hangoutLink="https://meet.google.com/abc-defg-hij")
        self.page = dict(kind="calendar#events", accessRole="reader", items=[self.event])
        self.enterContext(patch.object(requests.Session, "send", lambda _, req, **kw:self.send(req, kw)))
        os.environ.update(STUDIO_PORTAL_ORIGIN=config.origin, CLOUD_VAULT_KEY=config.encryption,
                          CLOUD_VIEWERS=",".join(config.viewers))
        # Replace only the selection of a live database with the disposable schema.
        with patch.object(pg_tls, "settings", return_value="fixture"), patch.object(cloud, "Pool", return_value=f.worker.pool):
            self.worker = cloud_worker.connect()
        self.worker.heartbeat()
        self.path = self.worker.swarm.db_path
        self.actor = f.members["engineering"]
        f.owner = self.api
        self.enterContext(patch.object(cloud_operator_live, "operator", return_value=public_key(f.agents["coordinator"])))
        self.assertTrue(f.agents["engineering"].voice(enabled=True, worker=True, meet=True,
                            approver=f.agents["coordinator"])["enabled"])
        with store.database(self.path, write=True) as db:
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.api,self.actor,"engineering@example.org")

    def send(self, req, options):
        from requests import Response
        r = Response()
        r.request, r.status_code = req, 200
        if req.url == self.api.config.origin+"/api/studio?op=worker":
            self.assertEqual((req.method, req.body, options["allow_redirects"]), ("POST",None,False))
            self.assertNotIn("x-vercel-oidc-token", req.headers)
            self.proof = req.headers["Authorization"]
            self.actions.append(self.proof.partition(" ")[2].partition(".")[0])
            headers = list(req.headers.items()) + [("x-vercel-oidc-token",v) for v in self.oidc]
            with patch.dict(os.environ, self.portal):
                result = self.client.post(req.url, headers=headers)
            self.assertIn("no-store", result.headers["cache-control"])
            for private in (self.api.config.encryption, self.proof, "fixture-platform", "fixture-exchange",
                            "fixture-calendar", "hidden-id", "hidden description", "another@example.org",
                            "engineering@example.org"):
                self.assertNotIn(private, result.text)
            self.status.append(result.status_code)
            r.status_code, r.raw = result.status_code, BytesIO(result.content)
            if self.override and result.is_success:
                changed = result.json()
                changed["result"].update(self.override)
                r.raw = BytesIO(json.dumps(changed).encode())
            if self.after:
                self.after()
            return r

        _, ticket, proof = self.proof.split(".")
        for private in (ticket, proof, self.api.config.encryption, self.api.config.origin):
            self.assertNotIn(private, str((req.headers,req.url,req.body)))
        if req.url == "https://sts.googleapis.com/v1/token":
            self.google.append("exchange")
            self.assertNotIn("Authorization", req.headers)
            form = parse_qs(req.body.decode())
            self.assertEqual(form["subject_token"], self.oidc)
            self.assertEqual(form["audience"], [CONFIG["CLOUD_CALENDAR_PROVIDER"]])
            body = dict(access_token="fixture-exchange", expires_in=3600, token_type="Bearer")
        elif req.url == ("https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                         + CONFIG["CLOUD_CALENDAR_READER"] + ":generateAccessToken"):
            self.google.append("reader")
            self.assertEqual(req.headers["Authorization"], "Bearer fixture-exchange")
            self.assertEqual(json.loads(req.body)["scope"], [display.SCOPE])
            self.assertNotIn("fixture-platform", str((req.headers,req.body)))
            body = dict(accessToken="fixture-calendar", expireTime="2099-01-01T00:00:00Z")
        elif req.url.startswith("https://www.googleapis.com/calendar/v3/calendars/owner%40example.org/events?"):
            self.google.append("events")
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.headers["Authorization"], "Bearer fixture-calendar")
            self.assertNotIn("fixture-platform", str((req.headers,req.body)))
            self.assertNotIn("fixture-exchange", str((req.headers,req.body)))
            if self.during:
                self.during()
            body = self.page
        else:
            raise AssertionError("Unexpected transport")
        r._content = json.dumps(body).encode()
        return r

    def approve(self, action="auto"):
        view = host.status(self.api)
        data = dict(action=action, revision=view["revision"])
        if action == "auto":
            option, = view["options"]
            data.update(slot="operator", proof=option["proof"])
        host.change(self.api, data, authorize=lambda:True)

    def watch(self):
        self.approve()
        binding, _ = host.current(self.worker)
        def valid():
            grant = host.current(self.worker)
            if not grant or grant[0] != binding:
                raise PermissionError()
        self.calendar = self.worker.calendar_reader.bridge_calendar(binding, valid)

    def poll(self):
        return cloud_meet._poll(self.worker, self.calendar, None, int(time.time()), {})

    def accept_poll(self):
        # Calendar verification presents an offer; this fixture chooses the
        # exact actor's visit before testing connector admission/withdrawal.
        self.assertFalse(self.poll())
        with store.database(self.path,write=True) as db:
            now=int(time.time())
            current=org_attendance.view(db,self.actor,now)
            self.assertIsNotNone(current)
            self.assertTrue(org_attendance.request(db,self.actor,now,current["reference"],"join")["accepted"])
        return self.poll()

    def current_visits(self):
        with store.database(self.path) as db:
            return list(db.execute("""SELECT ticket,binding,expires FROM org_attendance
                WHERE actor=%s AND checked>0 AND expires>%s ORDER BY ticket""",
                (self.actor,int(time.time()))))

    def test_profile_display_and_admission_are_separate(self):
        self.assertEqual(self.worker.calendar_reader.binding, self.api.calendar_reader.binding)
        self.assertEqual(self.actions, ["profile"])
        self.assertEqual(self.google, [])
        self.worker.calendar_reader.tick(self.worker)
        with store.database(self.path) as db:
            row = self.api.swarm.org_calendar(db, self.actor, int(time.time()))
            self.assertEqual(row["invitations"][0]["title"], "Design meeting")
        self.assertEqual(self.current_visits(), [])
        self.oidc = ["fixture-platform-two"]
        self.watch()
        self.assertIn(self.actor, self.accept_poll())
        self.assertEqual(len(self.current_visits()),1)
        self.assertEqual(self.actions, ["profile","invitations","meet","meet"])
        self.assertEqual(self.google, ["exchange","reader","events"]*3)
        self.assertIsNone(self.worker.calendar_reader.session)
        self.assertIsNone(self.api.calendar_reader.session)

    def test_missing_or_duplicate_platform_identity_does_no_google_work(self):
        self.watch()
        for tokens in ([], self.oidc*2):
            self.oidc = tokens
            with self.assertRaises(PermissionError):
                self.poll()
            with self.assertRaises(PermissionError):
                self.worker.calendar_reader.tick(self.worker)
        self.assertEqual(self.status, [200,403,403,403,403])
        self.assertEqual(self.google, [])

    def test_withdraw_during_google_read(self):
        self.watch()
        self.assertTrue(self.accept_poll())
        self.during = lambda:self.approve("disable")
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(self.status[-1], 403)
        self.assertEqual(self.current_visits(), [])

    def test_withdraw_after_http_success(self):
        self.watch()
        self.assertTrue(self.accept_poll())
        self.after = lambda:self.approve("disable")
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(self.status[-1], 200)
        self.assertEqual(self.current_visits(), [])

    def test_actor_leave_after_http_success_stays_out(self):
        self.watch()
        prior = self.accept_poll()[self.actor]
        def leave():
            with store.database(self.path, write=True) as db:
                now = int(time.time())
                ref = org_attendance.view(db, self.actor, now)["reference"]
                self.assertTrue(org_attendance.request(db, self.actor, now, ref, "leave")["accepted"])
        self.after = leave
        self.assertEqual(self.poll(), {})
        with store.database(self.path, write=True) as db:
            with self.assertRaises(store.Conflict):
                org_attendance.claim(db, prior, int(time.time()))

    def test_changed_calendar_schema_is_not_an_admission(self):
        self.watch()
        self.assertTrue(self.accept_poll())
        self.page["accessRole"] = "writer"
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(self.status[-1], 503)
        self.assertEqual(self.current_visits(), [])
        self.worker.calendar_reader.tick(self.worker)
        with store.database(self.path) as db:
            self.assertEqual(self.api.calendar_reader.status(db, int(time.time()))["state"], "denied")

    def test_endpoint_on_another_schema_cannot_serve_or_keep_prior_approval_alive(self):
        from fastapi.testclient import TestClient
        from tests.pg_fixture import pg_pool
        self.watch()
        prior = self.accept_poll()[self.actor]
        with pg_pool(shared=True) as other:
            other_api = cloud.Service(self.api.config, other)
            with TestClient(cloud.routes(other_api), base_url=self.api.config.origin) as other_client:
                with patch.object(self, "client", other_client):
                    with self.assertRaises(PermissionError):
                        self.poll()
                    with self.assertRaises(PermissionError):
                        self.worker.calendar_reader.tick(self.worker)
        self.assertEqual(self.status[-2:], [403,403])
        self.assertEqual(self.google, ["exchange","reader","events"]*2)
        self.assertEqual(self.current_visits(), [])
        with store.database(self.path, write=True) as db:
            with self.assertRaises(store.Conflict):
                org_attendance.claim(db, prior, int(time.time()))

    def test_late_or_malformed_response_does_not_let_stale_join_through(self):
        self.watch()
        prior = self.accept_poll()[self.actor]
        for invalid in (dict(checked=self.f.now-60), dict(calendar="other"), dict(visits=42)):
            self.override = invalid
            with self.assertRaises((PermissionError,TypeError,ValueError)):
                self.poll()
            self.assertEqual(self.status[-1], 200)
            self.assertEqual(self.current_visits(), [])
            with store.database(self.path, write=True) as db:
                with self.assertRaises(store.Conflict):
                    org_attendance.claim(db, prior, int(time.time()))

    def test_non_unique_meet_snapshot_never_selects_or_keeps_a_join(self):
        self.watch()
        prior = self.accept_poll()[self.actor]
        self.page["items"].append(dict(id=self.event["id"], status="cancelled"))
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])
        with store.database(self.path, write=True) as db:
            with self.assertRaises(store.Conflict):
                org_attendance.claim(db, prior, int(time.time()))

    def test_server_turns_off_host_while_worker_has_old_profile(self):
        self.watch()
        self.assertTrue(self.accept_poll())
        self.portal["STUDIO_OPERATOR_MEET"] = "0"
        self.assertTrue(host.current(self.worker))
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(self.status[-1], 403)
        self.assertEqual(self.google, ["exchange","reader","events"]*2)
        self.assertEqual(self.current_visits(), [])
        # The independent display read still works.
        self.worker.calendar_reader.tick(self.worker)
        with store.database(self.path) as db:
            self.assertEqual(self.api.calendar_reader.status(db, int(time.time()))["state"], "checked")
