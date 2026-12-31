"""Two independent service instances, a temporary PostgreSQL workspace and synthetic Calendar responses."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from threading import Event
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.independent_pg_fixture import IndependentService
from studio import cloud_invitation_reader as reader, org_store as store


CONFIG = dict(CLOUD_CALENDAR_READER="reader@studio-fixture.iam.gserviceaccount.com",
              CLOUD_CALENDAR_PROVIDER="//iam.googleapis.com/projects/123456789/locations/global/"
                                      "workloadIdentityPools/studio-calendar/providers/vercel")


class InvitationCheck(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, CONFIG))
        self.read_pages = reader.Reader._fetch
        self.fetch = self.enterContext(patch.object(reader.Reader, "_fetch", autospec=True, return_value=[]))
        self.f = f = IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.addCleanup(self.assertEqual, f.calls, [])
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        self.deploy("dpl_one")
        with store.database(f.owner.swarm.db_path, write=True) as db:
            from tests.meet_fixtures import verified_guest
            for key in ("engineering","coordinator"):
                verified_guest(db,f.owner,f.members[key],key+"@example.org")

    def deploy(self, deployment):
        f = self.f
        f.config = replace(f.config, deployment=deployment)
        f.owner, f.worker = f.cold(), f.cold()
        f.worker.heartbeat()

    def event(self, actor="engineering", title="Engineering meeting"):
        def stamp(offset):
            return dict(dateTime=datetime.fromtimestamp(self.f.now+offset,timezone.utc).isoformat())
        return dict(id="private-source-"+actor,summary=title,status="confirmed",
                    organizer=dict(email=self.f.config.owner),start=stamp(1800),end=stamp(2700),
                    attendees=[dict(email=actor+"@example.org",responseStatus="needsAction")],
                    description="Do not retain this field",hangoutLink="https://meet.google.com/abc-defg-hij")

    def age(self):
        with self.f.pool.connection() as pg:
            pg.execute("""UPDATE studio_invitation_check SET started=started-interval '1 day',
                          seen=seen-interval '1 day'""")

    def fresh_poll(self,events):
        with self.f.pool.connection() as pg:
            pg.execute("UPDATE studio_invitation_check SET started=started-interval '30 seconds'")
        self.fetch.return_value=events
        self.tick()

    def test_explicit_cancellation_is_private_and_never_inferred_from_absence(self):
        event=self.event()
        self.fresh_poll([event,self.event("coordinator","Another call")])
        self.fresh_poll([dict(id=event["id"],status="cancelled")])
        self.assertEqual(self.status("checked")["matched"],0)
        self.f.owner=self.f.cold()
        first=self.member()
        self.assertEqual(first["recent_changes"][0]["change"],"cancelled")
        self.assertEqual(first["recent_changes"][0]["title"],"Engineering meeting")
        self.assertNotIn("private-source",str(first))
        self.assertEqual(self.member("coordinator")["recent_changes"][0]["change"],"no longer listed")
        self.assertNotIn("Another call",str(first))
        self.assertNotIn("meet",self.page("engineering"))
        self.fresh_poll([])
        self.assertEqual(self.member(),first)
        with store.database(self.f.owner.swarm.db_path) as db:
            self.assertFalse(db.table_exists("org_calendar_updates"))
        self.fresh_poll([event])
        self.assertNotIn("recent_changes",self.member())

    def test_replaced_invitation_and_rescheduling_do_not_claim_cancellation(self):
        event=self.event()
        self.fresh_poll([event])
        self.fresh_poll([{**event,"id":"reissued"}])
        self.assertNotIn("recent_changes",self.member())
        self.fresh_poll([{**event,"id":"reissued","start":event["end"],
                          "end":dict(dateTime=datetime.fromtimestamp(self.f.now+3600,timezone.utc).isoformat())}])
        self.assertNotIn("recent_changes",self.member())

    def tick(self, service=None):
        service = service or self.f.worker
        service.calendar_reader.tick(service)

    def member(self, actor="engineering", now=None):
        swarm = self.f.owner.swarm
        with store.database(swarm.db_path) as db:
            return swarm.org_calendar(db,self.f.members[actor],int(time.time()) if now is None else now)

    def page(self, actor, **data):
        result = self.f.owner.owner_action("messages",data,self.f.members[actor])
        self.assertEqual(result.status_code,200)
        return json.loads(result.body)

    def status(self, state):
        view = self.f.owner.settings()["invitation_check"]
        self.assertEqual(view["state"],state)
        self.assertIn("seen",view)
        if state!="checked":
            self.assertNotIn("matched",view)
        return view

    def test_private_first_page_only_and_no_workspace_or_meet_changes(self):
        f = self.f
        self.status("waiting")
        f.owner.calendar_checked(False)
        revision = f.owner.swarm.db_path.revision()
        self.fetch.return_value = [self.event(),self.event("coordinator","Team planning")]
        self.tick()
        self.tick(f.cold())
        self.assertEqual(self.fetch.call_count,1)
        self.assertEqual(self.status("checked")["matched"],2)
        self.assertEqual(f.owner.settings()["calendar"]["state"],"failed")
        for actor,title in (("engineering","Engineering meeting"),("coordinator","Team planning")):
            view = self.member(actor)
            self.assertEqual(view["state"],"checked")
            invitation, = view["invitations"]
            self.assertEqual(set(invitation),{"title","start","end"})
            self.assertEqual(invitation["title"],title)
            self.assertEqual(self.page(actor)["calendar"],view)
            self.assertNotIn("calendar",self.page(actor,before="42"))
        self.assertIsNone(self.member("marketing"))
        self.assertNotIn("calendar",self.page("marketing"))
        with f.pool.connection() as pg:
            saved, = pg.execute("SELECT matches::text FROM studio_invitation_check").fetchone()
        for private in ("@example.org","https://","private-source-","Do not retain"):
            self.assertNotIn(private,saved)
        self.assertEqual(f.owner.swarm.db_path.revision(),revision)

    def test_cold_readers_preserve_each_invitation_offset_even_at_the_same_time(self):
        f=self.f
        self.fetch.side_effect=self.read_pages
        session=f.worker.calendar_reader.session=Mock()
        item=self.event()
        for part in ("start","end"):
            dt=datetime.fromisoformat(item[part]["dateTime"])
            item[part]["dateTime"]=dt.astimezone(timezone(-timedelta(hours=7))).isoformat()
        other=self.event(title="No local offset")
        other["id"]="same-time"
        other["start"]["dateTime"]=other["start"]["dateTime"][:-6]+"-00:00"
        session.get.return_value.status_code=200
        session.get.return_value.json.return_value=dict(kind="calendar#events",accessRole="reader",
            timeZone="America/Vancouver",items=[item,other])
        self.tick()
        f.owner=f.cold()
        row,utc=self.page("engineering")["calendar"]["invitations"]
        self.assertEqual((row["time_zone"],row["local_start"],row["local_end"]),
                         ("America/Vancouver",item["start"]["dateTime"],item["end"]["dateTime"]))
        self.assertEqual(utc,dict(title=other["summary"],start=row["start"],end=row["end"]))
        self.assertEqual(self.status("checked")["matched"],2)
        self.assertFalse(self.member("coordinator")["invitations"])
        self.assertEqual(self.member()["invitations"],[row,utc])
        session.get.assert_called_once()

    def test_stale_and_failed_checks_are_not_empty_successes(self):
        self.fetch.return_value = [self.event()]
        self.tick()
        seen = self.status("checked")["seen"]
        self.assertTrue(self.member(now=seen+89)["invitations"])
        self.assertEqual(self.member(now=seen+90),{"state":"unavailable"})
        self.age()
        self.status("stale")
        self.assertEqual(self.member(),{"state":"unavailable"})
        self.fetch.side_effect = reader.ReaderError("denied")
        self.tick()
        self.status("denied")
        self.assertEqual(self.page("engineering")["calendar"],{"state":"unavailable"})
        self.age()
        self.fetch.side_effect = None
        self.fetch.return_value = []
        self.tick()
        self.assertEqual(self.status("checked")["matched"],0)
        self.assertEqual(self.member(),dict(state="checked",invitations=[]))

    def test_mailbox_reassignment_does_not_transfer_the_old_snapshot(self):
        self.fetch.return_value = [self.event()]
        self.tick()
        self.assertTrue(self.member()["invitations"])
        with store.database(self.f.owner.swarm.db_path,write=True) as db:
            from tests.meet_fixtures import verified_guest, withdraw_guest
            withdraw_guest(db,self.f.members["engineering"])
            verified_guest(db,self.f.owner,self.f.members["marketing"],"engineering@example.org")
        self.assertIsNone(self.member())
        self.assertNotIn("calendar",self.page("engineering"))
        self.assertEqual(self.member("marketing"),{"state":"unavailable"})
        self.assertEqual(self.status("checked")["matched"],0)

    def test_mailbox_replaced_while_fetching_invalidates_the_result(self):
        def change(_,now):
            with store.database(self.f.owner.swarm.db_path,write=True) as db:
                from tests.meet_fixtures import verified_guest
                verified_guest(db,self.f.owner,self.f.members["engineering"],"replacement@example.org")
            return [self.event()]
        self.fetch.side_effect = change
        self.tick()
        self.status("limited")
        self.assertEqual(self.member(),{"state":"unavailable"})

    def test_expired_claim_cannot_overwrite_another_workers_result(self):
        other = self.f.cold()
        entered, release = Event(), Event()
        def fetch(_,now):
            if not entered.is_set():
                entered.set()
                release.wait(5)
                return [self.event(title="Old result")]
            return [self.event(title="Current result")]
        self.fetch.side_effect = fetch
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.tick)
            try:
                self.assertTrue(entered.wait(5))
                self.tick(other)
                self.assertEqual(self.fetch.call_count,1)
                self.age()
                self.tick(other)
                self.assertEqual(self.fetch.call_count,2)
                self.assertFalse(pending.done())
            finally:
                release.set()
            pending.result(timeout=5)
        self.assertEqual(self.member()["invitations"][0]["title"],"Current result")

    def test_shutdown_worker_does_not_read_an_independent_teams_calendar(self):
        standby = self.f.cold(replace(self.f.config,deployment="dpl_other"))
        standby.swarm.org_shutdown.set()
        self.tick(standby)
        self.fetch.assert_not_called()
        self.tick()
        self.assertEqual(self.fetch.call_count,1)
        self.age()
        self.tick()
        self.assertEqual(self.fetch.call_count,2)

    def test_an_old_result_cannot_cross_shutdown_and_a_new_deployment(self):
        previous = self.f.worker
        def switch(_,now):
            previous.swarm.org_shutdown.set()
            self.deploy("dpl_two")
            return [self.event(title="Previous deployment")]
        self.fetch.side_effect = switch
        self.tick(previous)
        self.assertEqual(self.fetch.call_count,1)
        self.assertNotIn("Previous deployment",str(self.member()))
        self.age()
        self.fetch.side_effect = None
        self.fetch.return_value = [self.event(title="New deployment")]
        self.tick(previous)
        self.assertEqual(self.fetch.call_count,1)
        self.tick()
        self.assertEqual(self.member()["invitations"][0]["title"],"New deployment")

    def test_two_deployment_bindings_cannot_starve_one_another(self):
        old = self.f.worker
        self.deploy("dpl_two")
        self.fetch.return_value = [self.event(title="Older build")]
        self.tick(old)
        self.status("waiting")
        self.fetch.return_value = [self.event(title="Current build")]
        self.tick()
        self.assertEqual(self.status("checked")["matched"],1)
        self.assertEqual(self.member()["invitations"][0]["title"],"Current build")
        self.assertEqual(self.fetch.call_count,2)
        self.age()
        self.tick()
        with self.f.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_invitation_check").fetchone()[0],1)

    def test_invitation_reports_separate_connector_health_without_authorizing_attendance(self):
        f=self.f
        self.fetch.return_value=[self.event()]
        self.tick()
        def verify(expected):
            calendar=self.member()
            self.assertEqual(calendar["meet_connector"],expected)
            self.assertEqual(calendar["state"],"checked")
            self.assertEqual(f.owner.settings()["calendar"]["state"],expected)
            page=self.page("engineering")
            self.assertEqual(page["calendar"],calendar)
            self.assertNotIn("meet",page)
            self.assertNotIn("meet_connector",self.member("coordinator"))
            self.assertEqual(self.fetch.call_count,1)
        verify("unknown")
        f.owner.calendar_checked(False)
        verify("failed")
        f.owner.calendar_checked(True)
        verify("checked")
        with f.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET deployment='another-release'")
        verify("different build")
        with f.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET seen=seen-interval '61 seconds'")
        verify("stale")

    def test_owner_follow_includes_current_invitation_connector_health(self):
        from types import SimpleNamespace
        from uuid import uuid4
        from studio import app_meet, cloud_apps, org_apps

        f=self.f
        self.fetch.return_value=[self.event()]
        self.tick()
        service=f.owner
        actor=f.members["engineering"]
        user=SimpleNamespace(role="owner",expires_at=int(time.time())+3600)
        service.identity=SimpleNamespace(validate=lambda token,**kw:user)
        service.apps=org_apps.Hub(owner=f.config.owner,native=(app_meet.APP,))

        def owner(**data):
            return cloud_apps.portal(service,"synthetic-owner",user,data)

        profile,=owner(action="catalog")["items"]
        app=dict(app=profile["id"],revision=profile["revision"])
        tool=next(t for t in owner(action="tools",**app)["items"] if t["name"]=="invitations")

        def calendar(member=actor):
            return owner(action="call",**app,tool="invitations",version=tool["version"],
                         arguments=dict(member=member),request_id=uuid4().hex)["item"]["data"]["calendar"]

        def read_changes():
            # Merely checking the new hint must not mutate the workspace.
            rev=service.swarm.db_path.revision()
            result=owner(action="changes")["items"]
            self.assertEqual(service.swarm.db_path.revision(),rev)
            return result

        def acknowledge():
            update,=read_changes()
            self.assertEqual(read_changes(),[update])
            owner(action="acknowledge",**app,stamp=update["stamp"])
            self.assertEqual(read_changes(),[])

        original=calendar()
        self.assertEqual(original["meet_connector"],"unknown")
        self.assertNotIn("meet_connector",calendar(f.members["coordinator"]))
        owner(action="preferences",**app,subscribed=True)
        self.assertEqual(read_changes(),[])
        for ok,expected in ((False,"failed"),(True,"checked")):
            f.owner.calendar_checked(ok)
            self.assertEqual(calendar(),dict(original,meet_connector=expected))
            acknowledge()
            f.owner.calendar_checked(ok)
            self.assertEqual(read_changes(),[])
        with f.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET deployment='another-release'")
        self.assertEqual(calendar(),dict(original,meet_connector="different build"))
        acknowledge()
        with f.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET seen=seen-interval '61 seconds'")
        self.assertEqual(calendar(),dict(original,meet_connector="stale"))
        acknowledge()
        self.assertEqual(self.fetch.call_count,1)

        # Losing this exact current mailbox removes its old snapshot from the
        # follow projection. Connector health alone cannot signal private
        # former guests or a member with an empty authorized Calendar.
        with store.database(service.swarm.db_path,write=True) as db:
            from tests.meet_fixtures import withdraw_guest
            withdraw_guest(db,actor)
        self.assertIsNone(calendar())
        acknowledge()
        f.owner.calendar_checked(False)
        self.assertEqual(read_changes(),[])
        self.assertNotIn("meet_connector",calendar(f.members["coordinator"]))
        viewer=SimpleNamespace(role="viewer",expires_at=user.expires_at)
        with patch.object(service.identity,"validate",return_value=viewer):
            with self.assertRaises((PermissionError,ValueError)):
                cloud_apps.portal(service,"synthetic-viewer",viewer,dict(action="call",**app,
                    tool="invitations",version=tool["version"],arguments=dict(member=actor),request_id=uuid4().hex))
        self.assertEqual(self.fetch.call_count,1)
        self.assertFalse(self.f.rows(service,"SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))

    def test_member_cache_read_projects_only_the_requested_calendar(self):
        from hashlib import sha256
        from psycopg.types.json import Jsonb
        self.tick()
        seen=self.status("checked")["seen"]
        with store.database(self.f.owner.swarm.db_path) as db:
            roster=reader._roster(db,self.f.config)
        accounts={**roster,**{f"fixture-{i}":(f"fixture-{i}@example.org",sha256(f"fixture-{i}".encode()).hexdigest())
                              for i in range(62)}}
        events=reader._Events();events.zone="UTC"
        for actor,(email,_) in accounts.items():
            for i in range(9):
                start=seen+100+i*50
                events.append(dict(id=f"fixture-{actor}-{i}",summary=f"Ordinary meeting {actor} {i}",status="confirmed",
                    organizer=dict(email=self.f.config.owner),start=dict(dateTime=reader._stamp(start)),
                    end=dict(dateTime=reader._stamp(start+30)),attendees=[dict(email=email,responseStatus="accepted")]))
        previous=reader._matches(events,self.f.config.owner,accounts,seen,track=True)
        current=reader._Events(e for e in events if not e["id"].endswith("-8"));current.zone=events.zone
        snapshot=reader._matches(current,self.f.config.owner,accounts,seen,track=True)
        reader._changes(current,previous,snapshot,seen)
        calendar=self.f.owner.calendar_reader
        with self.f.pool.connection() as pg:
            pg.execute("UPDATE studio_invitation_check SET matches=%s WHERE binding=%s",(Jsonb(snapshot),calendar.binding))
        full_status,full=calendar._read(seen,following=True)
        self.assertEqual(full,snapshot)  # The all-member aggregate still uses the same cache.
        for account in roster.values():
            key=account[1]
            status,projected=calendar._read(seen,key,following=True)
            self.assertEqual(status,full_status)
            self.assertEqual(set(projected),{key,"_changes","_changes_limited"})
            for family in ("_changes","_changes_limited"):
                self.assertEqual(set(projected[family]),{key})
            for following in (False,True):
                self.assertEqual(calendar._member(account,seen,status,projected,following=following),
                                 calendar._member(account,seen,full_status,full,following=following))
            self.assertLess(len(store.compact(projected)),len(store.compact(full))//10)
