"""Built-in portraits on synthetic workspaces, with no external calls."""
from contextlib import closing, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_portraits as portraits, org_roster, org_store as store
from tests import test_org_people_view as channels
from tests import seeded_roster


class Portraits(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "team"
        seeded_roster.init(self.path, channels.NOW, founder_only=True)

    def test_read_only_defaults_and_choices_survive_retirement_and_restart(self):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(portraits.current(db, "coordinator"), "p01")
            self.assertFalse(portraits._installed(db))
        with store.database(self.path, write=True) as db:
            def add():
                return org_roster.add(db, "coordinator", "staff", "", "", "", channels.NOW)

            first, second = add(), add()
            self.assertEqual(portraits.current(db, second), "p03")
            org_roster.retire(db, first, "End of assignment", channels.NOW)
            self.assertEqual(portraits.current(db, second), "p03")
            self.assertFalse(portraits.current(db, first))
            self.assertEqual(portraits.current(db, add()), "p02")
            for _ in range(13):
                add()
            self.assertCountEqual(portraits._agents(db).values(), portraits.CHOICES)
            # Choosing a portrait already in use never changes the other identity.
            original = portraits._agents(db)
            portraits.portal(db, "owner", dict(member_id=second, portrait="p13", previous="p03"))
        seeded_roster.init(self.path, channels.NOW+100)
        with store.database(self.path) as db:
            self.assertEqual(portraits._agents(db), {**original, second:"p13"})
            self.assertEqual(store.settings(db)["version"], 1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_pending_coordinator_is_not_a_person(self):
        from studio import org_founder
        with closing(store.connect(":memory:")) as db:
            db.deserialize(org_founder.initial(None))
            self.assertEqual(portraits.current(db, "coordinator"), "")
            with self.assertRaises(PermissionError):
                portraits.portal(db, "owner", dict(member_id="coordinator", portrait="p14", previous="p01"))
            portraits.portal(db, "owner", dict(member_id="owner", portrait="p14", previous=""))
            self.assertEqual(portraits.current(db, "owner"), "p14")

    def test_interrupted_save_leaves_the_initial_roster_untouched(self):
        with self.assertRaises(TimeoutError), store.database(self.path, write=True) as db:
            portraits.portal(db, "owner", dict(member_id="coordinator", portrait="p11", previous="p01"))
            self.assertEqual(portraits.current(db, "coordinator"), "p11")
            raise TimeoutError("No commit")
        with store.database(self.path) as db:
            self.assertFalse(portraits._installed(db))
            self.assertEqual(portraits.current(db, "coordinator"), "p01")

    def test_two_tabs_cannot_both_replace_the_same_choice(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        ready = Barrier(2, timeout=5)

        def choose(code):
            ready.wait()
            try:
                with store.database(self.path, write=True) as db:
                    return portraits.portal(db, "owner", dict(member_id="coordinator",
                                                              portrait=code, previous="p01"))["portrait"]
            except store.Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = list(filter(None, pool.map(choose, ["p09", "p10"])))
        with store.database(self.path) as db:
            self.assertEqual(winners, [portraits.current(db, "coordinator")])




class Portal(TestCase):
    def setUp(self):
        from tests import test_cloud_discussions
        self.web = web = test_cloud_discussions.Discussion()
        self.addCleanup(web.doCleanups)
        web.setUp()
        self.owner = web.user
        with store.database(web.path, write=True) as db:
            self.sam = channels.add(db, web.room)
            self.ren = channels.add(db, web.room, "Ren Lane")
            self.other = channels.create(db, "Second channel")
            channels.add(db, self.other, "Ren Lane")

    def read(self, op):
        reply = self.web.client.get("/api/studio?op="+op, headers=self.web.headers)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()

    def save(self, member, code, previous="", status=200, **extra):
        reply = self.web.client.post("/api/studio?op=portrait", headers=self.web.headers,
            json=dict(member_id=member, portrait=code, previous=previous, **extra))
        self.assertEqual(reply.status_code, status, reply.text)
        if status == 200:
            self.assertEqual(reply.json(), dict(member_id=member, portrait=code))

    def test_owner_replay_and_newer_choice_without_change_of_authority(self):
        initial = self.read("snapshot")
        self.assertEqual(initial["owner_portrait"], "")
        self.save("owner", "p10")
        self.save("coordinator", "p16", "p01")
        self.save("coordinator", "p16", "p01")
        self.save("coordinator", "p03", "p01", 409)
        self.save("coordinator", "", "p16", 400)
        self.save(self.sam, "p08", status=403)
        for bad in ("p17", "p00", "P01", "/image", "https://invalid.example/p01", 2, None):
            self.save("owner", bad, "p10", 400)
        self.save("owner", "p09", "p10", 400, action="invite")
        after = self.read("snapshot")
        self.assertEqual(after["owner_portrait"], "p10")
        self.assertEqual(after["members"][0]["portrait"], "p16")
        for field in ("version", "usage", "activity", "enabled"):
            self.assertEqual(after[field], initial[field])
        self.save("owner", "", "p10")
        self.assertFalse(self.read("snapshot")["owner_portrait"])

    def test_current_participant_only_and_channel_scoped_refresh(self):
        web = self.web
        self.save("owner", "p04")
        web.user = replace(self.owner, email=self.sam, role="participant")
        summary = self.read("channel-list")
        self.assertEqual(summary["owner_portrait"], "p04")
        self.assertEqual(summary["members"][0]["portrait"], "p01")
        self.save("owner", "p02", "p04", 403)
        self.save(self.ren, "p08", status=403)
        self.save("engineering", "p05", "p02", 403)
        self.save(self.sam, "p12")
        self.assertEqual(self.read("channel-list")["portrait"], "p12")
        web.user = replace(self.owner, email=self.ren, role="participant")
        rooms = {r["id"]: r for r in self.read("channel-list")["channels"]}
        self.assertIn("portrait_revision", rooms[web.room])
        self.assertEqual(rooms[web.room]["revision"], summary["channels"][0]["revision"])
        self.assertNotIn("portrait_revision", rooms[self.other])
        folks = self.read("channel-read&member="+web.thread)["group"]["people"]
        self.assertEqual([p.get("portrait") for p in folks if p["id"] == self.sam], ["p12"])
        web.user = self.owner
        self.assertEqual(web.read()["group"]["people"], folks)
        with store.database(web.path, write=True) as db:
            channels.remove(db, web.room, self.sam)
            who = channels.add(db, web.room)
        web.user = replace(self.owner, email=self.sam, role="participant")
        self.save(self.sam, "p09", "p12", 403)
        web.user = replace(self.owner, email=who, role="participant")
        self.assertEqual(self.read("channel-list")["portrait"], "")
        self.save(who, "p04")
        self.save(who, "", "p04")
        self.assertNotIn("portrait_revision", self.read("channel-list")["channels"][0])

    def test_session_recheck_and_viewer_grant(self):
        web = self.web
        with patch.object(web.service.identity, "validate", side_effect=[self.owner, None]):
            self.save("owner", "p08", status=401)
        self.assertEqual(self.read("snapshot")["owner_portrait"], "")
        web.user = replace(self.owner, email="guest@example.invalid", role="viewer")
        web.service.identity.participant = None
        self.save(self.sam, "p09", status=403)
        web.service.identity.participant = lambda address:self.sam
        self.save(self.sam, "p09")
        self.save("owner", "p08", status=403)


class Signed(TestCase):
    def setUp(self):
        # This suite exercises the stock-portrait compatibility route under
        # the explicit emergency disable, not the default signed appearance.
        self.enterContext(patch.dict("os.environ",STUDIO_CANONICAL_APPEARANCE="0"))
        from studio import agent_arrival
        from tests import test_peer_placement
        self.wire = agent_arrival
        self.team = team = test_peer_placement.Placement()
        self.addCleanup(team.doCleanups)
        team.setUp()
        self.staff = team.submit("Uma")
        team.call(team.decision())
        self.member = agent_arrival.call(self.staff, "status", {}, team.exchange)["member"]

    def test_default_managed_pending_seat_has_no_stock_override(self):
        import os
        with patch.dict(os.environ):
            os.environ.pop("STUDIO_CANONICAL_APPEARANCE",None)
            team,picture=self.team,self.wire.portrait
            self.assertEqual(picture(self.staff,team.exchange)["portrait"],"")
            with self.assertRaises((ValueError,store.Conflict)):
                picture(self.staff,team.exchange,choice="p07",previous="")
            with team.db() as db:
                self.assertEqual(portraits.current(db,self.member),"")
                if portraits._installed(db):
                    self.assertIsNone(db.execute("SELECT actor FROM org_portraits WHERE actor=?",(self.member,)).fetchone())

    def test_new_placement_signed_self_and_authorized_assignment(self):
        team, picture = self.team, self.wire.portrait
        self.assertEqual(picture(team.agent, team.exchange)["portrait"], "p01")
        self.assertEqual(picture(self.staff, team.exchange)["portrait"], "p02")
        picture(team.agent, team.exchange, member=self.member, choice="p04", previous="p02")
        self.assertEqual(picture(self.staff, team.exchange)["portrait"], "p04")
        with self.assertRaises(ValueError):
            picture(self.staff, team.exchange, member="coordinator", choice="p10", previous="p01")
        team.share(False)
        with self.assertRaises(PermissionError):
            picture(team.agent, team.exchange, member=self.member, choice="p11", previous="p04")
        team.share(True)
        with team.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
        with self.assertRaises(PermissionError):
            picture(team.agent, team.exchange, member=self.member, choice="p11", previous="p04")
        picture(self.staff, team.exchange, choice="p05", previous="p04")
        with team.db() as db:
            self.assertEqual(portraits.current(db, self.member), "p05")
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_signed_lost_response_reopen_and_retired_seat(self):
        from studio.agent import Agent
        team, picture = self.team, self.wire.portrait

        def lost(message):
            team.exchange(message)
            raise TimeoutError()

        with self.assertRaises(TimeoutError):
            picture(self.staff, lost, choice="p07", previous="p02")
        reopened = Agent(self.staff.path)
        self.assertEqual(picture(reopened, team.exchange)["portrait"], "p07")
        picture(reopened, team.exchange, choice="p07", previous="p02")
        with self.assertRaises(store.Conflict):
            picture(reopened, team.exchange, choice="p09", previous="p02")
        with team.db() as db:
            org_roster.retire(db, self.member, "Assignment ended", team.now)
        with self.assertRaises(ValueError):
            picture(reopened, team.exchange, choice="p10", previous="p07")

    def test_unplaced_or_superseded_identity_cannot_change_a_portrait(self):
        team = self.team
        pending = team.submit("Lee")
        with self.assertRaises(ValueError):
            self.wire.call(pending, "portrait", dict(member_id=self.member, portrait="p11", previous="p02"),
                           team.exchange)
        with team.db() as db:
            db.execute("UPDATE org_assembly SET batch='different'")
        with self.assertRaises(PermissionError):
            self.wire.portrait(self.staff, team.exchange, choice="p11", previous="p02")
        with team.db() as db:
            db.execute("UPDATE org_assembly SET batch=?", (team.batch,))
        self.assertEqual(self.wire.portrait(self.staff, team.exchange)["portrait"], "p02")

    def test_cli_checks_one_manual_choice(self):
        output = StringIO()
        with patch.object(self.wire, "https", return_value=self.team.exchange), redirect_stdout(output):
            result = self.wire.main(["--db", str(self.staff.path), "--studio", "https://studio.example.invalid",
                                     "portrait", "--set", "p12", "--previous", "p02"])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue()), dict(member_id=self.member, portrait="p12"))

    def test_current_portrait_allocation_skips_retired_roster(self):
        self._scale(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_portrait_allocation_on_postgres(self):
        self._scale(postgres=True)

    def _scale(self, *, postgres):
        from studio import cloud_view
        from tests.independent_fixtures import place
        team = self.team
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=team.path.read_bytes()):
                team.path = team.service.swarm.db_path = pg_workspace.Workspace(pool,None)

        def sample():
            with store.database(team.path) as db:
                db.execute("PRAGMA query_only=ON")
                portraits._agents(db)
                ticks = []
                db.set_progress_handler(lambda:ticks.append(1) or 0,10)
                try:
                    current = portraits._agents(db)
                finally:
                    db.set_progress_handler(None,0)
                return current,len(ticks)

        original,work = sample()
        self.assertEqual(original,{"coordinator":"p01",self.member:"p02"})
        with team.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(?,'coordinator','studio','staff',?,'Old role','Global','','',0,1,2)""",
                ((f"former-{i}",f"Former contributor {i}") for i in range(12000)))
        current,current_work = sample()
        self.assertEqual(list(current.items()),list(original.items()))
        self.assertLessEqual(current_work,work+20)

        # Actual signed stock choice freezes the original roster. A newly
        # placed member receives the same least-used unpinned fallback.
        self.assertEqual(self.wire.portrait(self.staff,team.exchange,choice="p07",previous="p02")["portrait"],"p07")
        newcomer = team.submit("New portrait member")
        def chart(packet):
            applicant = next(a["application"] for a in packet["applications"] if a["name"]=="New portrait member")
            return dict(partial=True,placements=[place(applicant)])
        team.call(team.decision(operation="portrait-new-seat",policy=chart))
        member = self.wire.call(newcomer,"status",{},team.exchange)["member"]
        pinned,pinned_work = sample()
        self.assertEqual(pinned,{"coordinator":"p01",self.member:"p07",member:"p02"})
        self.assertLessEqual(pinned_work,work+40)
        with team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_portraits WHERE actor=?",(member,)).fetchone())
            db.execute("""INSERT INTO org_portraits SELECT id,'p03' FROM org_members WHERE id LIKE 'former-%'""")
        retained,retained_work = sample()
        self.assertEqual(list(retained.items()),list(pinned.items()))
        self.assertLessEqual(retained_work,pinned_work+20)
        for owner in (True,False):
            page = cloud_view.snapshot(team.service.swarm,team.now,owner=owner)
            self.assertEqual({m["id"]:m["portrait"] for m in page["members"]},pinned)

        # A pre-index image remains readable and no read changes its pins or
        # schema. Resume the existing current schema before a signed write.
        with team.db() as db:
            ddl = db.execute("SELECT sql FROM sqlite_master WHERE name='org_active_role'").fetchone()[0]
            history = list(map(tuple,db.execute("SELECT * FROM org_portraits ORDER BY actor")))
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(list(sample()[0].items()),list(pinned.items()))
        with store.database(team.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_active_role'").fetchone())
            self.assertEqual(list(map(tuple,db.execute("SELECT * FROM org_portraits ORDER BY actor"))),history)
        with team.db() as db:
            db.execute(ddl)
        self.wire.call(self.staff,"leave",{},team.exchange)
        self.assertEqual(sample()[0],{"coordinator":"p01",member:"p02"})
