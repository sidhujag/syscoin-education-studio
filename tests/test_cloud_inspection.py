"""On-demand profile projection from real local workers, grants and isolated tools."""
import json
from unittest import TestCase
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_tools, cloud_inspection, cloud_learning, org_dispatch, org_grants
from studio import org_decisions, org_enrollment_signup, org_store as store
from tests import test_agent_tools as tools, test_cloud_portal_requests as web
from tests import test_org_grants as grants, test_org_learning as studies, test_org_primary as primary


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

    def test_real_worker_cold_choice_differs_from_previous_call_and_unavailable_never_substitutes(self):
        case = self.fixture(primary.Primary)
        case.j.start(primary.ALT, budget=6)
        case.counts["cost_micros"] = 0
        case.answer = dict(primary.worker.END, next_inference=primary.choice(primary.BASE, scope="next"))
        self.assertEqual(case.send()["status"], "completed")
        store.init(case.f.path, case.f.f.now)
        view = self.read(case.s, "coordinator", case.f.f.now)
        self.assertEqual(view["mode"], "running")
        self.assertEqual(view["model"]["route"], primary.BASE)
        self.assertEqual(view["model"]["context"], "current")
        self.assertEqual(view["model"]["choices"], [primary.ALT.id])
        self.assertEqual(view["model"]["tools"], [])
        self.assertEqual(view["decisions"][0]["action"], "next")
        last, = view["model"]["recent"]
        self.assertEqual((last["route"], last["input_tokens"], last["output_tokens"], last["cost_micros"]),
                         (primary.ALT.id, 47, 32, 0))
        self.assertNotIn("private draft", json.dumps(view))
        self.assertFalse(self.read(case.s, "engineering", case.f.f.now)["model"]["recent"])
        case.prefer(primary.ALT.id, scope="next")
        case.j.online = False
        unavailable = self.read(case.s, "coordinator", case.f.f.now)
        self.assertEqual(unavailable["model"]["route"], primary.ALT.id)
        self.assertFalse(unavailable["model"]["available"])
        self.assertIn("Model unavailable", str(unavailable["attention"]))
        self.assertEqual(len(case.calls), 1)

    def test_three_calls_have_distinct_models_missing_prices_and_two_accounting_categories(self):
        case = self.fixture(primary.Primary)
        case.j.start(primary.ALT, budget=3)
        case.prefer(primary.BASE, effort="medium", lookup=True, delegate=True)
        case.j.send(primary.ALT)
        view = self.read(case.s, "coordinator", case.f.f.now)
        self.assertEqual([row["route"] for row in view["model"]["recent"]],
                         [primary.BASE, primary.ALT.id, primary.BASE])
        self.assertEqual([(row["kind"], row["attempts"], row["reported_micros"]) for row in view["usage"]],
                         [("helper", 1, None), ("ordinary", 2, None)])
        self.assertEqual([r["step"] for r in view["model"]["recent"]], ["continuation", "child", "primary"])
        self.assertNotIn(primary.worker.PRIVATE, str(view))
        self.assertEqual(view["model"]["shared"], dict(calls=3, limit=3))
        self.assertIn("Shared call limit", str(view["attention"]))
        # Other members see only the shared limit, never a colleague's receipts.
        peer = self.read(case.s, "rpc", case.f.f.now)
        self.assertEqual(peer["model"]["shared"], view["model"]["shared"])
        self.assertFalse(peer["usage"])
        self.assertFalse(peer["model"]["recent"])
        later = self.read(case.s, "rpc", case.f.f.now + store.DAY)
        self.assertEqual(later["model"]["shared"]["calls"], 0)
        self.assertNotIn("Shared call limit", str(later["attention"]))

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
        store.init(swarm.db_path, tools.NOW + 1)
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

    def test_held_turn_has_an_action_but_no_answer_or_reason_and_remains_held(self):
        f = self.fixture(web.PortalRequests)
        s = f.service.swarm
        with store.database(s.db_path, write=True) as db:
            org_dispatch.install(db)
            key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,result,charged) VALUES('rpc',1,10,30,'test-chat','expired',11,31,'Private input',1)""").lastrowid
            db.execute("INSERT INTO org_reasoning VALUES(?,?,?)", (key, "low", "Private reasoning"))
            org_dispatch.bind(db,"rpc",key)
        data = self.read(s, "rpc")
        self.assertIn("Resume", str(data["attention"]))
        self.assertNotIn("Private", str(data))
        self.assertFalse(self.read(s, "marketing")["attention"])
        with store.database(s.db_path) as db:
            self.assertEqual(org_dispatch.blocked(db), {"rpc"})

    def test_unknown_registration_and_pending_decision_give_actions_without_private_text(self):
        s = self.fixture(web.PortalRequests).service.swarm
        with store.database(s.db_path, write=True) as db:
            org_enrollment_signup.install(db)
            db.execute("""INSERT INTO org_agent_signup(actor,revision,status,username,path,approved_at,
                expires_at,epoch,deployment,receipt) VALUES('rpc',1,'unknown','private-alias','private-path',
                1,2,1,'private-deploy','private-receipt')""")
            question = "Should we invite private-party to the next review?"
            key = store.event(db, grants.NOW, "rpc", "owner", "private-subject", question, attention=True)
            org_decisions.direct(db, grants.NOW, key, {"messages": []}, dict(report=question, signal="owner"))
        view = self.read(s, "rpc")
        self.assertIn("Resources", str(view["attention"]))
        self.assertIn("Open Work", str(view["attention"]))
        self.assertNotIn("private-", json.dumps(view))
        self.assertFalse(self.read(s, "auxpow")["attention"])
        with store.database(s.db_path, write=True) as db:
            db.execute("UPDATE org_events SET resolved_at=? WHERE id=?", (grants.NOW + 1, key))
            db.execute("UPDATE org_agent_signup SET status='verified' WHERE actor='rpc'")
        self.assertFalse(self.read(s, "rpc", grants.NOW + 1)["attention"])

    def test_current_team_allowance_and_no_simulated_or_former_profiles(self):
        f = self.fixture(web.PortalRequests)
        f.post("control", f.start)
        f.post("sessions", f.allow)
        before = f.state()
        url = web.API+"member-inspection&member="
        self.assertEqual(f.client.get(url+"rpc").json()["managed_cents"], 201)
        self.assertEqual(f.client.get(url+"marketing").json()["managed_cents"], 0)
        self.assertEqual(f.state(), before)
        with store.database(f.service.swarm.db_path, write=True) as db:
            db.execute("INSERT INTO org_reading VALUES('rpc',NULL)")
            store.retire(db, grants.NOW, store.member(db, "auxpow"), "Replacement.", True, owner=True)
        for actor in ("auxpow", "rpc"):
            self.assertEqual(f.client.get(url+actor).status_code, 409)
