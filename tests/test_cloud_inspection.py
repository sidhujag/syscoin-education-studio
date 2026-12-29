"""On-demand profile projection from real local workers, grants and isolated tools."""
import json
import os
from tests import portable_history
from tests import historical_hosted_receipts as archived
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import org_portable_tools as agent_tools, cloud_inspection, cloud_learning, org_dispatch, org_grants
from studio import org_decisions, org_store as store
from tests import test_agent_tools as tools, test_cloud_portal_requests as web
from tests import test_org_grants as grants, test_org_learning as studies
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements
from tests.native_signed_checks import assert_read_only


class ReadOnlyProfile(TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def read(self, swarm, actor, now=grants.NOW):
        with store.database(swarm.db_path) as db:
            with trace_statements() as queries:
                view=cloud_inspection.view(db,swarm,actor,now)
            assert_read_only(queries)
            return view

    def test_only_archived_receipt_fields_and_not_agent_private_model_choice(self):
        swarm=self.fixture(web.PortalRequests).service.swarm
        with store.database(swarm.db_path,write=True) as db:
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,result,charged,input_tokens,output_tokens)
                VALUES('coordinator',1,10,30,'archived-model','completed',11,20,'Private old response',1,47,32) RETURNING id""").fetchone()[0]
            db.execute("INSERT INTO org_reasoning VALUES(%s,%s,%s)",(turn,"low","Private old reasoning"))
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

    def test_author_review_release_and_actual_withdrawal_restores_prior_without_examples_or_sources(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        from tests.portable_history import Studio
        case=self.fixture(web.PortalRequests)
        swarm=case.service.swarm
        root=Path(self.enterContext(TemporaryDirectory()))
        author=Agent.create(root/"author","Author",actor="auxpow")
        host=Studio(swarm.db_path,"auxpow",clock=lambda:tools.NOW)
        host.authorize(author,kinds=["tool"],expires=tools.NOW+60)
        author.connect(host)
        def step(label):
            return dict(now=tools.NOW,objective="private-plan",request_id=label)
        for v in (1,2):
            local=author.synthesize("build-parser",tools.TRAIN,objective="private-plan",
                                    purpose=f"Release comparison {v}",request_id=f"draft-{v}")
            self.assertTrue(local["ok"],local)
            operation=portable_history.select(author, local["id"],version=local["version"])
            row,=author.sync(only=operation)
            self.assertEqual((row["state"],row["review"],row["version"],row["reviewer"]),
                             ("shared","pending",v,"protocol"))
            if v==1:
                key=row["id"]
            self.assertEqual(row["id"],key)
            assigned=self.read(swarm,"protocol")
            self.assertEqual(assigned["tools"][0]["scope"],"review")
            check=assigned["tools"][0]
            self.assertEqual((check["awaiting"],check["reviews_left"]),("protocol",3))
            self.assertTrue(check["reviewer_name"])
            self.assertIn("review",str(assigned["attention"]))
            self.assertFalse(any(item["version"]==v for item in self.read(swarm,"marketing")["tools"]))
            with store.database(swarm.db_path,write=True) as db:
                blind=[dict(c,input=str(v)+c["input"]) for c in tools.BLIND]
                self.assertTrue(portable_history.evaluate(db,"protocol",key,v,blind,**step(f"check-{v}"))["ok"])
                sign_release(db,"protocol",key,v,now=tools.NOW,reason="Private approval text.",registry=agent_tools)
        # Current native registry has an explicit reviewed withdrawal, not
        # the removed hosted synthesis/rollback writer. Restore the eligible
        # prior release through its actual current fallback receipt.
        with store.database(swarm.db_path,write=True) as db:
            agent_tools.withdraw(db,"protocol",key,2,now=tools.NOW,reason="Private rollback.")
            self.assertEqual(db.execute("SELECT shared FROM agent_tools WHERE id=%s",(key,)).fetchone()[0],1)
        swarm.db_path=reopen_workspace(self,swarm.db_path)
        case.service.pool=swarm.db_path.pool
        with patch.object(agent_tools.wasm,"run",side_effect=AssertionError("inspection must not run tools")):
            own=self.read(swarm,"auxpow")
            undone,active=own["tools"]
            self.assertEqual((undone["version"],undone["state"],undone["shared"]),(2,"withdrawn",False))
            self.assertEqual(undone["regression"],{"passed":5,"tested":5})
            self.assertEqual((active["version"],active["passed"],active["tested"],active["shared"]),(1,3,3,True))
            self.assertEqual(active["independent"],{"passed":2,"tested":2})
            shared,=self.read(swarm,"marketing")["tools"]
            self.assertEqual((shared["version"],shared["scope"]),(1,"shared"))
            self.assertEqual(shared["independent"],{"passed":2,"tested":2})
            reviewer=self.read(swarm,"protocol")
            self.assertEqual(reviewer["decisions"][0]["action"],"withdraw")
            for text in ("Private","private-plan","WAT","manifest","first{","alpha","gamma","module_sha256"):
                self.assertNotIn(text,str([own,reviewer,shared]))
        with store.database(swarm.db_path,write=True) as db:
            agent_tools.withdraw(db,"auxpow",key,1,now=tools.NOW+2,reason="Withdrawn proof.")
        self.assertFalse(self.read(swarm,"marketing")["tools"])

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
                turn_id BIGINT NOT NULL UNIQUE REFERENCES org_turns(id),
                follows_lookup INTEGER NOT NULL, lookup INTEGER NOT NULL DEFAULT 0)""")
            key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,result,charged) VALUES(%s,1,10,30,'test-chat','expired',11,31,'Private input',1) RETURNING id""",
                (actor,)).fetchone()[0]
            db.execute("INSERT INTO org_reasoning VALUES(%s,%s,%s)", (key, "low", "Private reasoning"))
            db.execute("INSERT INTO org_pending_sends VALUES(%s,%s,0,0)",(actor,key))
        data = self.read(swarm, actor)
        self.assertIn("unconfirmed", str(data["attention"]))
        self.assertNotIn("Private", str(data))
        self.assertFalse(self.read(swarm, other)["attention"])
        with store.database(swarm.db_path) as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_pending_sends")],[(actor,key,0,0)])
            self.assertEqual(org_dispatch.answers(db,grants.NOW),0)
        # The older retained layout has no lookup column. Read it as-is,
        # without resurrecting the hosted migration on a current request.
        with store.database(swarm.db_path,write=True) as db:
            db.execute("ALTER TABLE org_pending_sends DROP COLUMN lookup")
        self.assertEqual(self.read(swarm,actor),data)
        with store.database(swarm.db_path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='org_pending_sends' AND column_name='lookup'").fetchone())
            self.assertEqual(org_dispatch.answers(db,grants.NOW),0)
        with store.database(swarm.db_path,write=True) as db:
            org_dispatch.settle(db,key,grants.NOW,completed=True)
            self.assertTrue(db.execute("SELECT 1 FROM org_pending_sends WHERE turn_id=%s",(key,)).fetchone())
            org_dispatch.retire(db,actor)
            self.assertFalse(db.execute("SELECT 1 FROM org_pending_sends WHERE turn_id=%s",(key,)).fetchone())
            self.assertEqual(db.execute("SELECT charged FROM org_turns WHERE id=%s",(key,)).fetchone()[0],1)

    def test_held_turn_has_an_action_but_no_answer_or_reason_and_remains_held(self):
        s=self.fixture(web.PortalRequests).service.swarm
        self._held_turn(s,"rpc","marketing")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_retained_held_turn_postgres(self):
        from tests.independent_pg_fixture import IndependentService
        f=self.fixture(IndependentService)
        self._held_turn(f.owner.swarm,f.members["engineering"],f.members["marketing"])

    def test_pending_decision_gives_actions_without_private_text(self):
        s = self.fixture(web.PortalRequests).service.swarm
        with store.database(s.db_path, write=True) as db:
            question = "Should we invite private-party to the next review?"
            key = store.event(db, grants.NOW, "rpc", "owner", "private-subject", question, attention=True)
            archived.direct(db,grants.NOW,key)
        view = self.read(s, "rpc")
        self.assertIn("Open Work", str(view["attention"]))
        self.assertNotIn("private-", json.dumps(view))
        self.assertFalse(self.read(s, "auxpow")["attention"])
        with store.database(s.db_path, write=True) as db:
            db.execute("UPDATE org_events SET resolved_at=%s WHERE id=%s", (grants.NOW + 1, key))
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
