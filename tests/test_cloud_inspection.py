"""On-demand profile projection from real local workers, grants and isolated tools."""
import json
import os
from tests import historical_hosted_receipts as archived
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_tools, cloud_inspection, cloud_learning, org_dispatch, org_grants
from studio import org_decisions, org_enrollment_signup, org_store as store
from tests import test_agent_tools as tools, test_cloud_portal_requests as web
from tests import test_org_grants as grants, test_org_learning as studies
from tests import seeded_roster


class ReadOnlyProfile(TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def read(self, swarm, actor, now=grants.NOW):
        with store.database(swarm.db_path) as db:
            db.execute("PRAGMA query_only=ON")
            return cloud_inspection.view(db, swarm, actor, now)

    def test_only_archived_receipt_fields_and_not_agent_private_model_choice(self):
        swarm=self.fixture(web.PortalRequests).service.swarm
        with store.database(swarm.db_path,write=True) as db:
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,result,charged,input_tokens,output_tokens)
                VALUES('coordinator',1,10,30,'archived-model','completed',11,20,'Private old response',1,47,32)""").lastrowid
            db.execute("INSERT INTO org_reasoning VALUES(?,?,?)",(turn,"low","Private old reasoning"))
        view=self.read(swarm,"coordinator")
        self.assertEqual(view["mode"],"independent")
        self.assertEqual(view["model"]["route"],"Agent-managed")
        self.assertEqual(view["model"]["choices"],[])
        last,=view["model"]["recent"]
        self.assertEqual((last["route"],last["input_tokens"],last["output_tokens"],last["cost_micros"]),
                         ("openai:archived-model",47,32,None))
        self.assertNotIn("Private old",str(view))
        self.assertFalse(self.read(swarm,"engineering")["model"]["recent"])

    def test_negative_measurement_counts_as_outcome_without_exposing_the_findings(self):
        case = self.fixture(studies.Learning)
        trial = case.verify(case.due(sample=dict(numerator=2, cost_micros=89)))
        case.call(trial, "decide", decision="reject", reason="A sensitive result.", lesson="Test elsewhere.")
        swarm = self.fixture(web.PortalRequests).service.swarm
        view = cloud_inspection.view(case.db, swarm, "rpc", case.now)
        study, = view["usage"]
        self.assertEqual((study["outcomes"], study["negative"], study["adopted"]), (1, 1, 0))
        self.assertEqual(study["per_outcome_micros"], 1_000_089)
        self.assertNotIn("sensitive", str(view))
        self.assertNotIn("Test elsewhere", str(view))

    def test_author_review_release_and_actual_rollback_without_examples_or_sources(self):
        case = self.fixture(web.PortalRequests)
        swarm = case.service.swarm
        def step(label):
            return dict(now=tools.NOW, objective="private-plan", request_id=label)
        for v in (1, 2):
            with store.database(swarm.db_path, write=True) as db:
                row = agent_tools.synthesize(db, "auxpow", "build-parser", tools.TRAIN, **step(f"draft-{v}"))
                self.assertTrue(row["ok"], row)
                key = row["id"]
                self.assertEqual(row["version"], v)
                self.assertEqual(agent_tools.submit(db, "auxpow", key, v, now=tools.NOW), "protocol")
            assigned = self.read(swarm, "protocol")
            self.assertEqual(assigned["tools"][0]["scope"], "review")
            check = assigned["tools"][0]
            self.assertEqual((check["awaiting"], check["reviews_left"]), ("protocol", 3))
            self.assertTrue(check["reviewer_name"])
            self.assertIn("review", str(assigned["attention"]))
            self.assertFalse(any(item["version"] == v for item in self.read(swarm, "marketing")["tools"]))
            with store.database(swarm.db_path, write=True) as db:
                blind = [dict(c, input=str(v)+c["input"]) for c in tools.BLIND]
                self.assertTrue(agent_tools.evaluate(db, "protocol", key, v, blind, **step(f"check-{v}"))["ok"])
                sign_release(db, "protocol", key, v, now=tools.NOW, reason="Private approval text.")
        with store.database(swarm.db_path, write=True) as db:
            self.assertEqual(agent_tools.rollback(db, "protocol", key, 2, now=tools.NOW, reason="Private rollback."), 1)
        seeded_roster.init(swarm.db_path, tools.NOW + 1)
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("inspection must not run tools")):
            own = self.read(swarm, "auxpow")
            undo, active = own["tools"]
            self.assertEqual((undo["version"], undo["state"], undo["restored"]), (2, "rolled_back", 1))
            self.assertEqual(undo["regression"], {"passed": 5, "tested": 5})
            self.assertEqual((active["version"], active["passed"], active["tested"], active["shared"]), (1, 3, 3, True))
            self.assertEqual(active["independent"], {"passed": 2, "tested": 2})
            shared, = self.read(swarm, "marketing")["tools"]
            self.assertEqual((shared["version"], shared["scope"]), (1, "shared"))
            self.assertEqual(shared["independent"], {"passed": 2, "tested": 2})
            reviewer = self.read(swarm, "protocol")
            self.assertEqual(reviewer["decisions"][0]["action"], "rollback")
            for text in ("Private", "private-plan", "WAT", "manifest", "first{", "alpha", "gamma", "module_sha256"):
                self.assertNotIn(text, str([own, reviewer, shared]))
        with store.database(swarm.db_path, write=True) as db:
            agent_tools.withdraw(db, "auxpow", key, 1, now=tools.NOW+2, reason="Withdrawn proof.")
        self.assertFalse(self.read(swarm, "marketing")["tools"])

    def test_path_operator_budget_and_unknown_receipt_survive_only_where_applicable(self):
        f = self.fixture(web.PortalRequests)
        swarm = f.service.swarm
        target = dict(action="draft_pr", target=grants.REPO, minimum_micros=0)
        with store.database(swarm.db_path, write=True) as db:
            key = grants.issue(db, day_limit=1, evidence="Hidden evidence", remedy="Hidden remedy")
        with patch.object(cloud_learning, "_targets", return_value=[(target, "revision")]):
            with patch.dict(target, operator="protocol"):
                self.assertFalse(self.read(swarm, "rpc")["permissions"])
            allowed, = self.read(swarm, "rpc")["permissions"]
            self.assertEqual((allowed["id"], allowed["team"], allowed["status"]), (key, True, "active"))
            self.assertFalse(self.read(swarm, "marketing")["permissions"])
            with store.database(swarm.db_path, write=True) as db:
                claim = grants.reserve(db, max_micros=60)
                self.assertTrue(org_grants.finish(db, grants.NOW, claim, "unknown", spent_micros=7))
            held = self.read(swarm, "rpc")
            item, = held["permissions"]
            self.assertEqual((item["remaining_micros"], item["status"]), (40, "daily_limit"))
            self.assertIn("Unconfirmed operations", str(held["attention"]))
            self.assertNotIn("Hidden", str(held))
            self.assertNotIn(grants.REPO, str(held))
            self.assertFalse(self.read(swarm, "rpc", grants.NOW+8*store.DAY)["permissions"])
            with store.database(swarm.db_path, write=True) as db:
                store.retire(db, grants.NOW, store.member(db, "engineering-team"), "Replacement.", True, owner=True)
            moved = self.read(swarm, "rpc")
            self.assertFalse(moved["permissions"])
            self.assertIn("Unconfirmed operations", str(moved["attention"]))
            self.assertTrue(self.read(swarm, "auxpow")["permissions"])
            with store.database(swarm.db_path, write=True) as db:
                org_grants.manage(db, grants.NOW, dict(id=key, revision=1, action="revoke"), [])
            self.assertFalse(self.read(swarm, "auxpow")["permissions"])

    def _held_turn(self, swarm, actor, other):
        # Seed the retained centrally hosted receipt, not a new dispatch.
        # The current read and cleanup paths do not create or upgrade it.
        with store.database(swarm.db_path, write=True) as db:
            db.execute("""CREATE TABLE org_pending_sends(
                member_id TEXT PRIMARY KEY REFERENCES org_members(id),
                turn_id INTEGER NOT NULL UNIQUE REFERENCES org_turns(id),
                follows_lookup INTEGER NOT NULL, lookup INTEGER NOT NULL DEFAULT 0)""")
            key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,result,charged) VALUES(?,1,10,30,'test-chat','expired',11,31,'Private input',1)""",
                (actor,)).lastrowid
            db.execute("INSERT INTO org_reasoning VALUES(?,?,?)", (key, "low", "Private reasoning"))
            db.execute("INSERT INTO org_pending_sends VALUES(?,?,0,0)",(actor,key))
        data = self.read(swarm, actor)
        self.assertIn("unconfirmed", str(data["attention"]))
        self.assertNotIn("Private", str(data))
        self.assertFalse(self.read(swarm, other)["attention"])
        with store.database(swarm.db_path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_pending_sends")],[(actor,key,0,0)])
            self.assertEqual(org_dispatch.answers(db,grants.NOW),0)
        # The older retained layout has no lookup column. Read it as-is,
        # without resurrecting the hosted migration on a current request.
        with store.database(swarm.db_path,write=True) as db:
            db.execute("ALTER TABLE org_pending_sends DROP COLUMN lookup")
        self.assertEqual(self.read(swarm,actor),data)
        with store.database(swarm.db_path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertFalse(db.execute("SELECT 1 FROM pragma_table_info('org_pending_sends') WHERE name='lookup'").fetchone())
            self.assertEqual(org_dispatch.answers(db,grants.NOW),0)
        with store.database(swarm.db_path,write=True) as db:
            org_dispatch.settle(db,key,grants.NOW,completed=True)
            self.assertTrue(db.execute("SELECT 1 FROM org_pending_sends WHERE turn_id=?",(key,)).fetchone())
            org_dispatch.retire(db,actor)
            self.assertFalse(db.execute("SELECT 1 FROM org_pending_sends WHERE turn_id=?",(key,)).fetchone())
            self.assertEqual(db.execute("SELECT charged FROM org_turns WHERE id=?",(key,)).fetchone()[0],1)

    def test_held_turn_has_an_action_but_no_answer_or_reason_and_remains_held(self):
        s=self.fixture(web.PortalRequests).service.swarm
        self._held_turn(s,"rpc","marketing")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_retained_held_turn_postgres(self):
        from tests import test_vercel_http as hosted
        f=self.fixture(hosted.VercelHTTP)
        self._held_turn(f.service.swarm,f.engineering,f.marketing)

    def test_unknown_registration_and_pending_decision_give_actions_without_private_text(self):
        s = self.fixture(web.PortalRequests).service.swarm
        with store.database(s.db_path, write=True) as db:
            org_enrollment_signup.install(db)
            db.execute("""INSERT INTO org_agent_signup(actor,revision,status,username,path,approved_at,
                expires_at,epoch,deployment,receipt) VALUES('rpc',1,'unknown','private-alias','private-path',
                1,2,1,'private-deploy','private-receipt')""")
            question = "Should we invite private-party to the next review?"
            key = store.event(db, grants.NOW, "rpc", "owner", "private-subject", question, attention=True)
            archived.direct(db,grants.NOW,key)
        view = self.read(s, "rpc")
        self.assertIn("Resources", str(view["attention"]))
        self.assertIn("Open Work", str(view["attention"]))
        self.assertNotIn("private-", json.dumps(view))
        self.assertFalse(self.read(s, "auxpow")["attention"])
        with store.database(s.db_path, write=True) as db:
            db.execute("UPDATE org_events SET resolved_at=? WHERE id=?", (grants.NOW + 1, key))
            db.execute("UPDATE org_agent_signup SET status='verified' WHERE actor='rpc'")
        self.assertFalse(self.read(s, "rpc", grants.NOW + 1)["attention"])

    def test_current_owner_projection_has_no_managed_budget_and_no_former_profiles(self):
        f=self.fixture(web.PortalRequests)
        before=f.state()
        url=web.API+"member-inspection&member="
        result=f.client.get(url+"rpc")
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["mode"],"independent")
        self.assertNotIn("managed_cents",result.json())
        self.assertEqual(f.state(),before)
        with store.database(f.service.swarm.db_path,write=True) as db:
            db.execute("INSERT INTO org_reading VALUES('rpc',NULL)")
            store.retire(db,grants.NOW,store.member(db,"auxpow"),"Replacement.",True,owner=True)
        for actor in ("auxpow","rpc"):
            self.assertEqual(f.client.get(url+actor).status_code,409)
