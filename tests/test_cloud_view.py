"""The shared view reads a disposable integrated Studio without starting workers."""

import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from tests import historical_hosted_receipts as archived
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_view, org_cases, org_coordination, org_projects, org_store, org_work
from tests.hosted_fixture import hosted
from tests import seeded_roster


NOW = 1_800_000_000
PRIVATE = "Owner-only detail"


def historical_marker(db, actor, turn, label, *, threads=(), groups=()):
    # Restored hosted work can retain its original marker and receipts, but
    # it is not current activity in an independent workspace.
    db.execute("""CREATE TABLE IF NOT EXISTS org_activity_now(
        actor TEXT, source TEXT, ref INTEGER, phase TEXT, detail TEXT,
        PRIMARY KEY(actor,source)) WITHOUT ROWID""")
    db.execute("INSERT OR REPLACE INTO org_activity_now VALUES(?,?,?,?,?)",
               (actor,"turn",turn,label,org_store.compact({
                   "threads":list(threads),"groups":list(groups),"at":0})))


class CloudView(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "codex"}, clear=True))
        for method in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(method, side_effect=AssertionError("Snapshot must stay offline.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "test.db"
        self.swarm = hosted(self.path, Path(__file__).resolve().parents[1] / "sources")
        seeded_roster.init(self.path, NOW)

    def read(self):
        data = cloud_view.snapshot(self.swarm, NOW)
        self.assertNotIn(PRIVATE, json.dumps(data))
        return data

    def test_fresh_integrated_database_is_read_only(self):
        connect = org_store.connect
        reads = set()

        def authorize(action, table, column, *_):
            if action == sqlite3.SQLITE_READ:
                reads.add((table, column))
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_PRAGMA,
                          sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_FUNCTION):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        def guarded(path):
            db = connect(path)
            db.set_authorizer(authorize)
            return db

        with patch.object(org_store, "connect", guarded):
            data = self.read()
        self.assertEqual(set(data), {"now","enabled","version","usage","members","projects","cases","activity"})
        self.assertEqual((data["now"],data["enabled"],data["version"]), (NOW,False,1))
        self.assertEqual(data["usage"], dict(calls=0,budget=0,reserve=0))
        self.assertEqual((data["projects"], data["cases"], data["activity"]), ([], [], []))
        self.assertIsNone(data["members"][0]["manager_id"])
        for member in data["members"]:
            self.assertEqual(set(member), {"id","name","role","sector","rank","manager_id","working","last_at","portrait"})
            self.assertRegex(member["portrait"], r"^p(0[1-9]|1[0-6])$")
            self.assertIs(member["working"], False)
            self.assertIsNone(member["last_at"])
        self.assertIn(("org_members","name"), reads)
        self.assertTrue(reads.isdisjoint({("org_control","goal"), ("org_control","issue"),
                                         ("org_members","personality"), ("org_projects","title"),
                                         ("org_cases","title"), ("org_events","title"), ("org_events","body"),
                                         ("org_turns","input_tokens"), ("org_questions","question")}))

    def test_private_briefs_and_local_cases_stay_off_the_board(self):
        with org_store.database(self.path, write=True) as db:
            def project(title):
                return org_projects.apply(db, org_store.member(db,"engineering"), NOW,
                    dict(action="create", id=0, title=title, body=PRIVATE, status="active", lead_id="protocol"))
            shared = project(PRIVATE)
            brief = archived.brief(db, NOW, dict(title=PRIVATE, body=PRIVATE, track="joint"))["project_id"]
            child = project("Another " + PRIVATE)
            db.execute("""INSERT INTO org_brief_links SELECT 'update',last_update,?
                          FROM org_projects WHERE id=?""", (brief, child))
            case = org_cases.act(db, NOW, dict(action="case_create", approved=True, title=PRIVATE,
                url="https://github.com/syscoin/syscoin/issues/123", lead_id="engineering",
                criteria=PRIVATE, next_action=PRIVATE, call_budget=5, due_at=NOW+60))["case_id"]
            db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                          call_budget,remaining_calls,status,created_at,updated_at)
                          VALUES(1,'engineering',?,?,?,1,5,5,'unanswered',?,?)""", (PRIVATE,PRIVATE,PRIVATE,NOW,NOW))
            event = org_store.event(db, NOW, "engineering", "progress", PRIVATE, PRIVATE)
            db.execute("INSERT INTO org_brief_links VALUES('event',?,?)", (event,brief))
        data = self.read()
        self.assertEqual(data["projects"], [dict(id=shared,title=f"Project #{shared}",status="active",
                                                lead_id="protocol",updated_at=NOW)])
        self.assertEqual(data["cases"], [dict(id=case,title=f"Case #{case}",status="unanswered",
                                             lead_id="engineering",updated_at=NOW)])
        self.assertEqual(data["activity"], [])

    def test_only_shared_events_set_member_activity(self):
        with org_store.database(self.path, write=True) as db:
            visible = org_store.event(db,NOW-10,"engineering","progress",PRIVATE,PRIVATE)
            failure = org_store.event(db,NOW-9,"coordinator","interruption",PRIVATE,PRIVATE)
            for kind in ("standup","message","group","owner","decision","case","handoff",PRIVATE):
                org_store.event(db,NOW,"engineering",kind,PRIVATE,PRIVATE)
            # Work is saved as a separate event before the report becomes a DM.
            spec = org_work.prepare(dict(kind="brief",title=PRIVATE,body=PRIVATE,revision_of=0,code=""), None)
            work = org_work.save(db,NOW,org_store.member(db,"engineering"),spec,[])
            reply = org_store.event(db,NOW,"engineering","progress",PRIVATE,PRIVATE,work_id=work)
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,'dm:engineering')",(reply,))
            org_store.event(db,NOW,"engineering","work",PRIVATE,PRIVATE,peer="marketing")
            db.execute("UPDATE org_minds SET last_at=?,focus=?,outlook=?", (NOW,PRIVATE,PRIVATE))
            db.execute("UPDATE org_members SET active=0,retired_at=?,name=? WHERE id='auxpow'",(NOW,PRIVATE))
        data = self.read()
        self.assertEqual(data["activity"], [
            dict(id=failure,member_id="coordinator",kind="interruption",at=NOW-9),
            dict(id=visible,member_id="engineering",kind="progress",at=NOW-10)])
        members = {m["id"]:m for m in data["members"]}
        self.assertNotIn("auxpow", members)
        self.assertEqual(members["engineering"]["last_at"], NOW-10)
        self.assertIsNone(members["marketing"]["last_at"])

    def test_roster_fences_old_epoch_work_without_releasing_its_receipt(self):
        from studio import cloud_presence, org_shared_work
        def working(db):
            epoch = org_store.settings(db)["epoch"]
            turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
                VALUES('engineering',?,?,?,'fixture','working','Org worker 1')""",
                (epoch,NOW-1,NOW+60)).lastrowid
            historical_marker(db,"engineering",turn,"Thinking")
            return turn
        def roster(owner=False):
            snapshot=cloud_view.snapshot(self.swarm,NOW,owner=owner)
            return next(person for person in snapshot["members"] if person["id"]=="engineering")
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            old=working(db)
        self.assertFalse(roster()["working"])
        self.assertNotIn("live",roster(True))
        with org_store.database(self.path, write=True) as db:
            org_shared_work.change(db,NOW,org_store.settings(db)["goal"],False,initial=True)
            org_shared_work.change(db,NOW,"Review the new build.",True)
            self.assertEqual(cloud_presence.read(db,NOW),{})
        # Goal changes advance the authorization epoch. An unresolved old
        # attempt can retain its receipt for billing, but isn't current work.
        self.assertFalse(roster()["working"])
        self.assertFalse(roster(True)["working"])
        self.assertNotIn("live",roster(True))
        with org_store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT status,epoch,deadline FROM org_turns WHERE id=?",
                                              (old,)).fetchone()),("working",0,NOW+60))
        with org_store.database(self.path,write=True) as db:
            org_store.interrupt(db,NOW,"engineering")
            new=working(db)
        self.assertFalse(roster()["working"])
        self.assertNotIn("live",roster(True))
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_turns SET deadline=? WHERE id=?",(NOW,new))
        self.assertFalse(roster()["working"])
        self.assertNotIn("live",roster(True))

    def test_restored_turn_marker_never_reveals_group_activity(self):
        from studio import cloud_presence, org_chat
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
                VALUES('engineering',?,?,?,'fixture','working','Org worker 1')""",
                (org_store.settings(db)["epoch"],NOW-1,NOW+60)).lastrowid
            room=org_chat.change(db,NOW,dict(action="create_group",title="Release review",
                                            members=["engineering","protocol"]))["group_id"]
            def revision():
                return db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(room,)).fetchone()[0]
            def mark(ref=key):
                historical_marker(db,"engineering",ref,"Reading messages",
                                     threads=[f"group:{room}"],groups=[(room,revision())])
            def read():
                return cloud_presence.read(db,NOW).get("engineering")
            mark()
            self.assertIsNone(read())
            org_chat.change(db,NOW,dict(action="add_group",group_id=room,revision=revision(),members=["rpc"]))
            self.assertIsNone(read())
            mark()
            self.assertIsNone(read())
            # A current-looking marker for the wrong turn cannot reveal a
            # thread, and a fresh group revision cannot restore an old stay.
            mark(key+1)
            self.assertIsNone(read())
            mark()
            org_chat.change(db,NOW,dict(action="remove_group",group_id=room,revision=revision(),members=["engineering"]))
            mark()
            self.assertIsNone(read())

    def test_historical_provider_block_retains_billing_without_live_activity(self):
        from studio import cloud_presence, org_capacity
        def turn(db, actor, result, *, private=False):
            epoch=org_store.settings(db)["epoch"]
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
                VALUES(?,?,?,?, 'fixture','working',?)""",(actor,epoch,NOW-1,NOW+60,result)).lastrowid
            if private:
                db.execute("INSERT INTO org_reasoning VALUES(?,'low','Private reply')",(key,))
            else:
                historical_marker(db,actor,key,"Thinking")
            return key
        def members(owner=False):
            return {p["id"]:p for p in cloud_view.snapshot(self.swarm,NOW,owner=owner)["members"]}
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            old=turn(db,"engineering","Org worker 1")
        self.assertFalse(members()["engineering"]["working"])
        self.assertNotIn("live",members(True)["engineering"])
        with org_store.database(self.path,write=True) as db:
            org_capacity.block(db,0,NOW,"Provider needs attention.")
            self.assertFalse(org_store.settings(db)["enabled"])
            # Blocking a provider is not a new authorization epoch and must
            # preserve the unresolved original turn for late billing.
            self.assertEqual(tuple(db.execute("SELECT status,epoch,deadline FROM org_turns WHERE id=?",(old,)).fetchone()),
                             ("working",0,NOW+60))
            turn(db,"marketing","",private=True)
        public,owner=members(),members(True)
        self.assertFalse(public["engineering"]["working"])
        self.assertFalse(owner["engineering"]["working"])
        self.assertNotIn("live",owner["engineering"])
        self.assertFalse(public["marketing"]["working"])
        self.assertFalse(owner["marketing"]["working"])
        self.assertNotIn("live",owner["marketing"])
        # A legacy hosted restart advances the epoch; an old receipt must
        # never renew public activity simply because the provider recovers.
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,epoch=epoch+1")
        owner=members(True)
        self.assertFalse(owner["engineering"]["working"])
        self.assertFalse(owner["marketing"]["working"])
        with org_store.database(self.path,write=True) as db:
            org_store.interrupt(db,NOW,"engineering")
            new=turn(db,"engineering","Org worker 1")
        self.assertFalse(members()["engineering"]["working"])
        self.assertNotIn("live",members(True)["engineering"])
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_turns SET deadline=? WHERE id=?",(NOW,new))
        self.assertFalse(members()["engineering"]["working"])
        self.assertNotIn("live",members(True)["engineering"])

    def test_rolling_total_counts_all_calls_without_identifying_voice_participants(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,version=3,budget=96,reserve=24,goal=?,issue=?",
                       (PRIVATE,PRIVATE))
            def turn(actor, slot, sent=NOW-1, deadline=NOW+60, charged=1):
                return db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                              sent_at,result,charged) VALUES(?,0,?,?,?,'working',?,?,?)""",
                              (actor,sent,deadline,PRIVATE,sent,slot,charged)).lastrowid
            turn("engineering","Org worker 1")
            turn("protocol","Org worker 2",sent=NOW-org_store.DAY,deadline=NOW)
            turn("rpc","Org worker 3",charged=0,deadline=NOW)
            spoken = turn("coordinator","")
            db.execute("INSERT INTO org_reasoning VALUES(?,'low','Live spoken reply')",(spoken,))
            turn("marketing","Org voice")
        data = self.read()
        self.assertTrue(data["enabled"])
        self.assertEqual(data["version"], 3)
        self.assertEqual(data["usage"], dict(calls=3,budget=96,reserve=24))
        self.assertEqual([m["id"] for m in data["members"] if m["working"]], [])
        self.assertEqual(data["activity"], [])
