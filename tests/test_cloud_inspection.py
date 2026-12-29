"""On-demand profile projection from real local workers, grants and isolated tools."""
import json
import os
from tests import historical_hosted_receipts as archived
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_wasm, cloud_inspection, cloud_learning, org_dispatch, org_grants
from studio import org_decisions, org_store as store
from tests import test_cloud_portal_requests as web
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

    def test_signed_review_is_scoped_to_the_assigned_member_and_keeps_reasons_private(self):
        from tests import test_peer_signoffs as signoffs
        case = self.fixture(signoffs.PeerReview)
        case.start(signed=True)
        manager = case.line[0]
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection executed a tool")):
            with case.w.db() as db, trace_statements() as queries:
                card, = cloud_inspection._tools(db, manager, case.w.now)
                self.assertEqual(card["reviewer_name"], store.member(db, manager)["name"])
                self.assertFalse(cloud_inspection._tools(db, case.w.members[0], case.w.now))
                self.assertFalse(cloud_inspection._tools(db, case.line[1], case.w.now))
            assert_read_only(queries)
            self.assertEqual((card["scope"], card["awaiting"], card["state"]), ("review", manager, "pending"))
            self.assertEqual(set(card), {"id", "version", "name", "state", "awaiting",
                                         "reviews_left", "scope", "reviewer_name"})
            request = signoffs.records(case.b.sync())[case.key]
            result = case.b.review_tool(request, grant=case.gb, operation="decline", decision="reject",
                                        reason="A private concern about the method.")
            self.assertEqual(result["state"], "rejected")
            with case.w.db() as db, trace_statements() as queries:
                self.assertFalse(cloud_inspection._tools(db, manager, case.w.now))
                decisions = cloud_inspection._decisions(db, manager)
            assert_read_only(queries)
            decision, = [d for d in decisions if d["kind"] == "tool"]
            self.assertEqual((decision["action"], decision["tool"]), ("reject", card["id"]))
            self.assertNotIn("private concern", str(decisions))

    def test_sdk_example_report_reaches_the_next_reviewer(self):
        self.sdk_review(use_examples=True)

    def test_sdk_independent_inspection_does_not_invent_example_counts(self):
        self.sdk_review(use_examples=False)

    def sdk_review(self, *, use_examples):
        from studio import agent_peer_review
        from tests import test_peer_signoffs as signoffs
        case = self.fixture(signoffs.PeerReview)
        case.start()
        reviewers = {c.work.sync()["actor"]: c.work for c in [case.w.founder, *case.w.leads.values()]}
        first, second = case.line[:2]
        work = reviewers[first]
        board = work.sync()
        card = signoffs.records(board)[case.key]
        selected = work.review_source(card, grant=board["grant"])
        if use_examples:
            report = agent_peer_review.report(selected, signoffs.CASES)
        else:
            report = agent_peer_review.assess(selected, summary="Compared input and output types.", ok=True)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("A report triggered a new run")):
            work.review_tool(card, grant=board["grant"], decision="evaluate", operation="check", report=report)
            board = work.sync()
            work.review_tool(signoffs.records(board)[case.key], grant=board["grant"],
                             decision="approve", operation="sign", reason="The proposed contract matches.")
            next_card = signoffs.records(reviewers[second].sync())[case.key]["review"]
            with case.w.db() as db:
                view, = cloud_inspection._tools(db, second, case.w.now)
        self.assertEqual(next_card["awaiting"], second)
        if use_examples:
            self.assertEqual(view["independent"], {"passed": 2, "tested": 2})
        else:
            self.assertEqual(next_card["evaluation"], {"summary": report["summary"], "ok": True})
            self.assertNotIn("independent", view)
            self.assertNotIn(report["summary"], str(view))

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
