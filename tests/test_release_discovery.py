"""Team, Knowledge and signed Find must resolve the same live release without running it."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_peer_tools, agent_wasm, app_search, org_agent_library as library
from studio import org_economy, org_library_view as view, org_portable_tools, org_skill_ops, org_skills, org_store
from studio.pg_org import Database
from tests import portable_history, seeded_roster, test_app_search, test_peer_signoffs, test_team_board_tools
from tests.borrowed_fixture import setup_fixture
from tests.test_org_economy import run
from tests.test_org_shared_skills import APPROVE, CHECK, SHARE, WITHDRAW, approved
from tests.test_org_skills import NOW, apply
from tests.test_peer_records import HTTPStatusError
from tests.tool_signatures import sign_release
from tests import numeric_history as history


class Releases(TestCase):
    def setUp(self):
        self.team = setup_fixture(self, test_team_board_tools.TeamTools())
        self.w, self.peer = self.team.w, self.team.peer
        self.actor, self.reader = self.w.members
        self.client = agent_apps.Client(self.w.agents[1], self.w.transport)
        self.peer_key = f"peer:{self.peer.key}:1"
        self.skill = "skill:1:1"

    def owner(self, **kwargs):
        with self.w.db() as db:
            return view.page(db, self.w.now, **kwargs)

    def find(self, query, **options):
        with self.w.db() as db:
            ctx = test_app_search.Context(db, self.w.now, "owner")
            data = dict(action="discover", query=query, kinds=["tool"], **options)
            return app_search.prepare(ctx, data, ()).finish(ctx, (), None)["items"]

    def propose(self):
        with self.w.db(write=True) as db:
            self.assertIn("awaits", apply(db, self.actor, self.w.now, **SHARE))

    def approve(self):
        with self.w.db(write=True) as db:
            self.assertIn("passed", apply(db, self.peer.line[0], self.w.now, **CHECK))
            for member in self.peer.line:
                apply(db, member, self.w.now, **APPROVE)
        self.team.decide(self.peer.line[0], "evaluate", cases=test_peer_signoffs.CASES)
        for member in self.peer.line:
            self.team.decide(member, "approve", reason="Independent examples passed.")

    def portable(self, ident):
        with self.w.db(write=True) as db:
            reviewer = self.peer.line[0]
            check = portable_history.evaluate(db, reviewer, ident, 1, test_peer_signoffs.CASES,
                objective=self.w.goal, request_id="review-one", now=self.w.now)
            self.assertTrue(check["ok"])
            sign_release(db, reviewer, ident, 1, now=self.w.now, reason="Checked.", registry=org_portable_tools)

    def read_only(self):
        for module in (agent_wasm, history):
            self.enterContext(patch.object(module, "run", side_effect=AssertionError("Read executed a tool")))

    def test_pending_is_exact_owner_only_and_never_a_citation(self):
        self.propose()
        _, _, submit = self.team.transfer()
        wasm = f"wasm:{submit(1)}:1"
        with self.w.db(write=True) as db:
            self.assertIn("passed", apply(db, self.peer.line[0], self.w.now, **CHECK))
        self.read_only()
        self.assertEqual(self.owner(kind="tool")["total"], 0)
        for key in (self.peer_key, self.skill, wasm):
            detail = self.owner(item=key)["item"]
            self.assertEqual((detail["key"], detail["release"], detail["revision"]), (key, key, 1))
            self.assertEqual(detail["state"], "checked" if key == self.skill else "pending")
            self.assertEqual(detail["reviewer"], self.peer.line[0])
            self.assertTrue(detail["reviewer_name"])
            self.assertFalse(detail["published"])
            self.assertFalse(detail["citation"])
            self.assertFalse(self.owner(search=key)["items"])
            self.assertFalse(self.find(key))
            self.assertFalse(self.client.discover(key, kinds=["tool"])["items"])
            self.assertRaises(HTTPStatusError, self.peer.b.fetch, key, grant=self.peer.gb)
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                self.assertRaises(org_store.Conflict, library.release, scope, key)
                self.assertRaises(org_store.Conflict, view.check_citations, db, self.w.now, "Example",
                                  [dict(key=key, status="reference")])
            self.assertRaises(org_store.Conflict, self.owner, item=key[:-1]+"2")
        self.w.share(False)
        for key in (self.peer_key, self.skill, wasm):
            self.assertRaises(org_store.Conflict, self.owner, item=key)

    def test_signed_and_owner_same_version_filter_paging_and_artifact_boundary(self):
        self.propose()
        host, author, submit = self.team.transfer()
        ident = submit(1)
        wasm = f"wasm:{ident}:1"
        self.portable(ident)
        self.approve()
        self.read_only()
        keys = {self.peer_key, self.skill, wasm}
        rows, before = [], ""
        while True:
            page = self.owner(kind="tool", limit=1, before=before)
            self.assertEqual(page["total"], 3)
            rows.extend(page["items"])
            before = page["before"]
            if not before:
                break
        self.assertEqual(len(rows), 3)
        self.assertEqual({item["release"] for item in rows}, keys)
        self.assertEqual({item["release"] for item in self.find("", author=self.actor)}, keys)
        self.assertEqual({item["release"] for item in self.client.discover(
            "", kinds=["tool"], author=self.actor)["items"]}, keys)
        for key in keys:
            detail = self.owner(item=key)["item"]
            self.assertEqual((detail["release"], detail["state"]), (key, "approved"))
            self.assertTrue(detail["published"])
            self.assertEqual(detail["citation"], f"{key} · {detail['title']} · Revision 1")
            self.assertNotIn("Written example", str(detail))
            self.assertNotIn(SHARE["name"], str(detail))
            self.assertNotIn(SHARE["intent"], str(detail))
            owner, = self.find(key)
            worker, = self.client.discover(key, kinds=["tool"])["items"]
            for hit in (owner, worker):
                self.assertEqual((hit["kind"], hit["release"], hit["state"]), ("tool", key, "approved"))
            download = self.peer.b.fetch(worker["release"], grant=self.peer.gb)
            self.assertEqual(download["record"]["release"], key)
            self.assertNotIn("Written example", str(download))
            self.assertNotIn(SHARE["name"], str(download))
            self.assertNotIn(SHARE["intent"], str(download))
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                current = library.release(scope, key)
                self.assertEqual(current["release"], key)
                self.assertEqual(current, library.page(db, self.w.now, self.reader, key)["tools"][0])
                self.assertNotIn("artifact", current)
                self.assertEqual(view.check_citations(db, self.w.now, detail["citation"],
                                 [dict(key=key, status=detail["status"])]), "")
                if key != self.peer_key:
                    self.assertEqual((detail["runs"], detail["reusers"], detail["task_key"]), (0, 0, ""))
                    selected = library.fetch(scope, key)
                    self.assertEqual(selected, download)
                    self.assertEqual(selected["record"], current)
                    artifact = selected["artifact"]
                    if key == wasm:
                        self.assertNotIn("tests", artifact)
                        self.assertEqual(current["fingerprint"], agent_peer_tools.fingerprint(artifact))
                    else:
                        self.assertEqual(artifact, dict(field=SHARE["field"], steps=SHARE["steps"]))
                        self.assertEqual(current["fingerprint"], org_skill_ops.validate(**artifact))
            self.assertFalse(self.client.discover(key[:-1]+"2", kinds=["tool"])["items"])
        self.assertFalse(self.find(SHARE["name"]))
        self.assertFalse(self.client.discover(SHARE["name"], kinds=["tool"])["items"])
        with self.w.db(write=True) as db:
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'tools',1,1,0)", (self.reader,))
        for key in keys:
            self.assertFalse(self.client.discover(key, kinds=["tool"])["items"])
            self.assertRaises(HTTPStatusError, self.peer.b.fetch, key, grant=self.peer.gb)
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                self.assertRaises(org_store.Conflict, library.release, scope, key)
                self.assertRaises(org_store.Conflict, library.fetch, scope, key)
        host.revoke(author)
        with self.w.db(write=True) as db:
            self.assertIn("withdrawn", history.adopt(db, self.actor, self.w.now, 1, 1,
                                                        WITHDRAW["action"], WITHDRAW["reason"]))
        for key in (wasm, self.skill):
            self.assertRaises(org_store.Conflict, self.owner, item=key)
            self.assertFalse(self.find(key))
        self.assertEqual(self.owner(kind="tool")["total"], 1)
        legacy = self.owner(item=f"tool:{self.peer.key}")["item"]
        self.assertEqual(legacy["release"], self.peer_key)

    def test_displayed_release_eligibility_batched(self):
        team, w = self.team, self.w
        with w.db(write=True) as db:
            self.assertIn("awaits", apply(db, w.members[0], w.now, **SHARE))
            self.assertIn("passed", apply(db, team.peer.line[0], w.now, **CHECK))
            for member in team.peer.line:
                apply(db, member, w.now, **APPROVE)
        self.read_only()

        def read(**kwargs):
            queries = []
            def traced(method):
                def call(db, sql, *args, **options):
                    queries.append(sql)
                    return method(db, sql, *args, **options)
                return call
            with patch.object(Database, "execute", traced(Database.execute)), patch.object(Database, "stream", traced(Database.stream)):
                response = team.board(**kwargs)
            return response, len(queries)

        one, baseline = read()
        self.assertEqual(one["approved_tools"]["count"], 1)
        with w.db(write=True) as db:
            # Scale the same independently approved calculation under distinct IDs.
            db.execute("""INSERT INTO org_skills(id,author,sector,name,active)
                SELECT n,author,sector,name||n,active FROM org_skills CROSS JOIN generate_series(2,100) n WHERE id=1""")
            db.execute("""INSERT INTO org_skill_versions(skill,revision,parent,intent,field,steps,digest,state,created,due)
                SELECT n,revision,parent,intent,field,steps,digest,state,created,due
                FROM org_skill_versions CROSS JOIN generate_series(2,100) n WHERE skill=1""")
            db.execute("""INSERT INTO org_tool_reviews(kind,tool,version,author,digest,reviewers)
                SELECT kind,n::text,version,author,digest,reviewers FROM org_tool_reviews
                CROSS JOIN generate_series(2,100) n WHERE kind='skill' AND tool='1'""")
            db.execute("""INSERT INTO org_skill_decisions(skill,revision,actor,decision,reason,digest,created)
                SELECT n,revision,actor,decision,reason,digest,created FROM org_skill_decisions
                CROSS JOIN generate_series(2,100) n WHERE skill=1 ORDER BY n,id""")
            db.execute("""INSERT INTO org_skill_trials(skill,revision,digest,actor,phase,inputs,expected,observed,
                    elapsed_ns,timings,ok,artifact,created)
                SELECT n,revision,digest,actor,phase,inputs,expected,observed,elapsed_ns,timings,ok,artifact,created
                FROM org_skill_trials CROSS JOIN generate_series(2,100) n WHERE skill=1 ORDER BY n,id""")
        many, direct = read()
        self.assertEqual(many["approved_tools"]["count"],100)
        cursor = many["approved_tools"]["before"]
        page, extra = read(expanded={"approved_tools": cursor})
        self.assertEqual(len(page["expanded"]["approved_tools"]["items"]),12)
        self.assertLessEqual(max(direct, extra), baseline+3)
        with w.db(write=True) as db:
            db.execute("UPDATE org_tool_reviews SET reviewers='[]' WHERE kind='skill' AND tool='94'")
            db.execute("UPDATE org_skill_trials SET artifact='corrupted' WHERE skill=38 AND phase='review'")
        self.assertEqual(team.board()["approved_tools"]["count"], 98)
        self.assertEqual(self.owner(kind="tool")["total"], 98)


class StoredEvidence(TestCase):
    def test_studio_has_no_numerical_writer_or_executor(self):
        for module, names in ((org_skills, ("apply", "call", "adopt", "offer", "session_tools")),
                              (org_skill_ops, ("run", "measure")), (org_economy, ("adopt",))):
            for name in names:
                self.assertFalse(hasattr(module, name), (module, name))

    def test_live_adoption_requires_intact_proof_and_examples_without_execution(self):
        path = seeded_roster.init(self, now=NOW)
        with org_store.database(path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            approved(db)
            trial = run(db, 1, "visual")
            history.adopt_use(db, "visual", NOW, trial, "largest_gap", "Used for comparison.")
        with org_store.database(path, write=True) as db, patch.object(history, "run", side_effect=AssertionError):
            def counts():
                row, = org_skills.team_versions(db, NOW)
                org_skills.team_usage(db, [row], NOW)
                return row["runs"], row["reusers"]
            self.assertEqual(counts(), (1, 1))
            self.assertTrue(org_skills.trial(db, "visual", trial)["ok"])
            overview = org_economy.overview(db, NOW)
            self.assertEqual(overview["evidence"][0]["status"], "active")
            self.assertTrue(org_economy.receipt(db, NOW, overview["evidence"][0]["id"])["earned"])
            db.execute("SAVEPOINT intact")
            db.execute("UPDATE org_contributions SET proof='stale'")
            self.assertEqual(counts(), (1, 0))
            db.execute("ROLLBACK TO intact")
            db.execute("UPDATE org_skill_trials SET observed=42 WHERE phase='review'")
            self.assertFalse(list(org_skills.team_versions(db, NOW, shared=True)))
            db.execute("ROLLBACK TO intact")
            self.assertEqual(counts(), (1, 1))
