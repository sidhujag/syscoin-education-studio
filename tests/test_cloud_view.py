"""The shared view reads a disposable integrated Studio without starting workers."""

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_work_receipts
from studio import cloud_view, org_cases, org_projects, org_store, org_work
from studio.pg_org import Database
from tests import seeded_roster


NOW = 1_800_000_000
PRIVATE = "Owner-only detail"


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
        self.assertEqual(set(data), {"now","version","members","projects","cases","activity"})
        self.assertEqual((data["now"],data["version"]), (NOW,1))
        self.assertNotIn("enabled",data)
        self.assertNotIn("usage",data)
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
                return historical_work_receipts.seed_project_update(db, org_store.member(db,"engineering"), NOW,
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
        current = self.read()
        self.assertEqual([r["id"] for r in current["activity"]],[event,unrelated])
        self.assertEqual(next(m["last_at"] for m in current["members"] if m["id"]=="engineering"),NOW)
        with org_store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,'dm:engineering')", (event,))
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
            org_store.remember(db,NOW,"owner","personal",org_store.member(db,"engineering"),
                               "note","Separate note",PRIVATE,"Owner")
            db.execute("UPDATE org_members SET active=0,retired_at=%s,name=%s WHERE id='auxpow'",(NOW,PRIVATE))
        data = self.read()
        self.assertEqual(data["activity"], [
            dict(id=failure,member_id="coordinator",kind="interruption",at=NOW-9),
            dict(id=visible,member_id="engineering",kind="progress",at=NOW-10)])
        members = {m["id"]:m for m in data["members"]}
        self.assertNotIn("auxpow", members)
        self.assertEqual(members["engineering"]["last_at"], NOW-10)
        self.assertIsNone(members["marketing"]["last_at"])
