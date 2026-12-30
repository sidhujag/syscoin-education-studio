"""The shared view reads a disposable integrated Studio without starting workers."""

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_view, org_cases, org_projects, org_store, org_work
from studio.pg_org import Database
from tests import seeded_roster


NOW = 1_800_000_000
PRIVATE = "Owner-only detail"


def historical_marker(db, actor, turn, label, *, threads=(), groups=()):
    # Historical fixture only; native independent presence ignores turn markers.
    db.execute("""INSERT INTO org_activity_now VALUES(%s,%s,%s,%s,%s)
                  ON CONFLICT(actor,source) DO UPDATE SET ref=excluded.ref,
                  phase=excluded.phase,detail=excluded.detail""",
               (actor,"turn",turn,label,org_store.compact({
                   "threads":list(threads),"groups":list(groups),"at":0})))


class CloudView(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, NOW)
        self.swarm = SimpleNamespace(db_path=self.path)
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "codex"}, clear=True))
        # The synthetic loopback PG is the only transport allowed here; provider
        # network and subprocess calls are never needed for a snapshot.
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Snapshot must stay offline.")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Snapshot must stay offline.")))

    def read(self):
        data = cloud_view.snapshot(self.swarm, NOW)
        self.assertNotIn(PRIVATE, json.dumps(data))
        return data

    def test_fresh_integrated_database_is_read_only(self):
        execute = Database.execute
        outputs = []
        reads = []
        def guarded(db, query, params=None):
            self.assertEqual(execute(db,"SHOW transaction_read_only").fetchone()[0],"on")
            self.assertFalse(db.write)
            if isinstance(query,str) and query.lstrip().upper().startswith("SELECT"):
                reads.append(query)
                plan = execute(db,"EXPLAIN (VERBOSE,FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                outputs.extend(plan.get("Output",[]))
            return execute(db,query,params)

        with patch.object(Database,"execute",guarded):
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
        self.assertTrue(any("m.name" in query for query in reads))
        # Native EXPLAIN's verbose output identifies the actual source
        # expressions, distinguishing private columns from anonymized aliases.
        plan = json.dumps(outputs)
        query_text = "\n".join(reads)
        self.assertIn("m.name", plan)
        for field in ("goal","issue","personality","body","input_tokens","question"):
            self.assertNotRegex(plan, rf"\b[A-Za-z_][A-Za-z_0-9]*\.{field}\b")
            self.assertNotRegex(query_text, rf"\b{field}\b")
        self.assertNotRegex(plan, r"\b(?:p|c|e)\.title\b")
        self.assertNotRegex(query_text, r"\b(?:p|c|e)\.title\b")


    def test_private_project_fields_and_local_cases_stay_off_the_board(self):
        with org_store.database(self.path, write=True) as db:
            def project(title):
                return org_projects.apply(db, org_store.member(db,"engineering"), NOW,
                    dict(action="create", id=0, title=title, body=PRIVATE, status="active", lead_id="protocol"))
            shared = project(PRIVATE)
            child = project("Another " + PRIVATE)
            case = org_cases.act(db, NOW, dict(action="case_create", approved=True, title=PRIVATE,
                url="https://github.com/syscoin/syscoin/issues/123", lead_id="engineering",
                criteria=PRIVATE, next_action=PRIVATE, call_budget=5, due_at=NOW+60))["case_id"]
            db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                          call_budget,remaining_calls,status,created_at,updated_at)
                          VALUES(1,'engineering',%s,%s,%s,1,5,5,'unanswered',%s,%s)""", (PRIVATE,PRIVATE,PRIVATE,NOW,NOW))
            unrelated = org_store.event(db, NOW-10, "engineering", "progress", "Ordinary progress", "Independent report.")
            event = org_store.event(db, NOW, "engineering", "progress", PRIVATE, PRIVATE)
            from tests import historical_hosted_receipts as archived
            _,source=archived.reviewed(db,NOW,"engineering",events=[event])
        current = self.read()
        self.assertEqual([r["id"] for r in current["activity"]],[event,unrelated])
        self.assertEqual(next(m["last_at"] for m in current["members"] if m["id"]=="engineering"),NOW)
        with org_store.database(self.path,write=True) as db:
            archived.withdraw_review(db,NOW,source)
        data = self.read()
        self.assertEqual({p["id"] for p in data["projects"]},{shared,child})
        for p in data["projects"]:
            self.assertEqual(p["title"],f'Project #{p["id"]}')
        self.assertEqual(data["cases"], [dict(id=case,title=f"Case #{case}",status="unanswered",
                                             lead_id="engineering",updated_at=NOW)])
        self.assertEqual(data["activity"],[dict(id=unrelated,member_id="engineering",kind="progress",at=NOW-10)])
        self.assertEqual(next(m["last_at"] for m in data["members"] if m["id"]=="engineering"),NOW-10)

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
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,'dm:engineering')",(reply,))
            org_store.event(db,NOW,"engineering","work",PRIVATE,PRIVATE,peer="marketing")
            db.execute("UPDATE org_minds SET last_at=%s,focus=%s,outlook=%s", (NOW,PRIVATE,PRIVATE))
            db.execute("UPDATE org_members SET active=0,retired_at=%s,name=%s WHERE id='auxpow'",(NOW,PRIVATE))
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
                VALUES('engineering',%s,%s,%s,'fixture','working','Org worker 1') RETURNING id""",
                (epoch,NOW-1,NOW+60)).fetchone()[0]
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
            self.assertEqual(tuple(db.execute("SELECT status,epoch,deadline FROM org_turns WHERE id=%s",
                                              (old,)).fetchone()),("working",0,NOW+60))
        with org_store.database(self.path,write=True) as db:
            org_store.interrupt(db,NOW,"engineering")
            new=working(db)
        self.assertFalse(roster()["working"])
        self.assertNotIn("live",roster(True))
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_turns SET deadline=%s WHERE id=%s",(NOW,new))
        self.assertFalse(roster()["working"])
        self.assertNotIn("live",roster(True))

    def test_restored_turn_marker_never_reveals_group_activity(self):
        from studio import cloud_presence, org_chat
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
                VALUES('engineering',%s,%s,%s,'fixture','working','Org worker 1') RETURNING id""",
                (org_store.settings(db)["epoch"],NOW-1,NOW+60)).fetchone()[0]
            room=org_chat.change(db,NOW,dict(action="create_group",title="Release review",
                                            members=["engineering","protocol"]))["group_id"]
            def revision():
                return db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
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
        def turn(db, actor, result, *, private=False):
            epoch=org_store.settings(db)["epoch"]
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
                VALUES(%s,%s,%s,%s, 'fixture','working',%s) RETURNING id""",(actor,epoch,NOW-1,NOW+60,result)).fetchone()[0]
            if private:
                db.execute("INSERT INTO org_reasoning VALUES(%s,'low','Private reply')",(key,))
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
            # Explicit retained historical state; current Studio has no
            # centralized provider control writer. Preserve its old unresolved
            # billing metadata and the exact event the current read can see.
            self.assertEqual(db.execute("""UPDATE org_control SET enabled=0,stopped_at=%s,
                version=version+1,issue=%s WHERE enabled=1 AND epoch=0""",
                (NOW,"Provider needs attention.")).rowcount,1)
            org_store.event(db,NOW,"studio","control","Provider needs attention","Provider needs attention.")
            self.assertFalse(org_store.settings(db)["enabled"])
            # Blocking a provider is not a new authorization epoch and must
            # preserve the unresolved original turn for late billing.
            self.assertEqual(tuple(db.execute("SELECT status,epoch,deadline FROM org_turns WHERE id=%s",(old,)).fetchone()),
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
            db.execute("UPDATE org_turns SET deadline=%s WHERE id=%s",(NOW,new))
        self.assertFalse(members()["engineering"]["working"])
        self.assertNotIn("live",members(True)["engineering"])

    def test_rolling_total_counts_all_calls_without_identifying_voice_participants(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,version=3,budget=96,reserve=24,goal=%s,issue=%s",
                       (PRIVATE,PRIVATE))
            def turn(actor, slot, sent=NOW-1, deadline=NOW+60, charged=1):
                return db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                              sent_at,result,charged) VALUES(%s,0,%s,%s,%s,'working',%s,%s,%s) RETURNING id""",
                              (actor,sent,deadline,PRIVATE,sent,slot,charged)).fetchone()[0]
            turn("engineering","Org worker 1")
            turn("protocol","Org worker 2",sent=NOW-org_store.DAY,deadline=NOW)
            turn("rpc","Org worker 3",charged=0,deadline=NOW)
            spoken = turn("coordinator","")
            db.execute("INSERT INTO org_reasoning VALUES(%s,'low','Live spoken reply')",(spoken,))
            turn("marketing","Org voice")
        data = self.read()
        self.assertTrue(data["enabled"])
        self.assertEqual(data["version"], 3)
        self.assertEqual(data["usage"], dict(calls=3,budget=96,reserve=24))
        self.assertEqual([m["id"] for m in data["members"] if m["working"]], [])
        self.assertEqual(data["activity"], [])
