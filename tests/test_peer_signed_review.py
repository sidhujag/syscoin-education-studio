"""The reviewer works locally. Studio receives only the exact signed summary."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_peer_review as reviews, agent_peer_tools, agent_skill, agent_wasm, org_expenses
from studio.agent_peers import Client
from studio.agent_store import digest
from tests.borrowed_fixture import borrow_fixture
from tests.test_agent_peer_tools import echo


CASES = [dict(input=t, output=t) for t in ("private checker 1117", "private checker 2289")]


class ReceiptAccounting(TestCase):
    def test_recording_a_review_never_reports_hosted_execution(self):
        from studio.org_peer_methods import _record_review
        db = Mock()
        card = dict(id="peer-1", version=1, digest=digest("submission"))
        report = dict(stamp=digest(card), inputs=[digest("private input")], ok=False)
        with patch.object(org_expenses,"record") as bill:
            receipt = _record_review(db, "reviewer", 7, card, report)
            bill.assert_not_called()
        row = db.execute.call_args.args[1]
        self.assertEqual(row[:5], (receipt["usage_ref"], "reviewer", "peer-1", 1, "peer_review"))
        self.assertTrue(row[0].startswith("peer-review:"))
        self.assertEqual(json.loads(row[6]), report["inputs"])
        self.assertEqual(json.loads(row[7]), receipt)
        self.assertEqual(receipt["inputs_sha256"], agent_wasm.digest(report["inputs"]))
        self.assertNotIn("inputs",receipt)
        self.assertFalse(receipt["ok"])
        for field in ("calls","executions","fuel","elapsed_ns"):
            self.assertEqual(receipt[field], 0)


class PrivateExamples(TestCase):
    def test_text_limits_count_utf8_without_json_quotes_or_escapes(self):
        skill = agent_skill.compose(name="Inspect",purpose="Triage a log",instructions="Check the labels.")
        selected = dict(record=dict(review=dict(state="pending")),artifact=skill)
        cases = [dict(input="é"*16384,output='"'*4096,observed='"'*4096),
                 dict(input="other",output=1,observed=1)]
        self.assertTrue(reviews.report(selected,cases)["ok"])
        for key in cases[0]:
            larger = dict(cases[0])
            larger[key] += "x"
            with self.assertRaises(ValueError):
                reviews.report(selected,[larger,cases[1]])

    def test_json_examples_compare_canonical_values_without_the_guest_contract(self):
        skill = agent_skill.compose(name="Inspect",purpose="Triage a log",instructions="Check its labels.")
        selected = dict(record=dict(review=dict(state="pending")),artifact=skill)
        cases = [dict(input={"values":[1,2]},output={"a":1,"b":None},observed={"b":None,"a":1}),
                 dict(input=["private note",False],output=[True],observed=[1])]
        with patch.object(agent_wasm,"encode",side_effect=AssertionError("No guest encoding.")), \
                patch.dict(agent_wasm.LIMITS,cases=1,input_bytes=1,output_bytes=1):
            summary = reviews.report(selected,cases)
            self.assertEqual((summary["passed"],summary["total"],summary["ok"]),(1,2,False))
            self.assertNotIn("private note",json.dumps(summary))
            self.assertTrue(reviews.report(selected,[cases[0],dict(cases[1],observed=[True])])["ok"])
            for value in (float("nan"),{1:"number key"},("tuple",),{"password":"no"}):
                with self.assertRaises(ValueError):
                    reviews.report(selected,[cases[0],dict(cases[1],input=value)])

    def test_instructions_and_descriptive_tool_contracts_require_actual_observations(self):
        skill = agent_skill.compose(name="Inspect",purpose="Triage a log",instructions="Compare its two labels.")
        tool = dict(echo(),abi=agent_peer_tools.TOOL_ABI,runtime="Personal log reader",
                    contract=dict(input="One failed line",output="The matching label"))
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No automatic execution.")):
            for artifact in (skill,tool):
                selected = dict(record=dict(review=dict(state="pending")),artifact=artifact)
                cases = [dict(c,observed=c["output"]) for c in CASES]
                for bad in (CASES,cases[:1],cases[:1]*2,cases*4,
                            [cases[0],dict(cases[1],observed="x"*4097)]):
                    with self.assertRaises(ValueError):
                        reviews.report(selected,bad)
                passed = reviews.report(selected,cases)
                self.assertEqual((passed["assessment"],passed["passed"],passed["total"]),("examples",2,2))
                self.assertNotIn("module_sha256",passed)
                failed = reviews.report(selected,[cases[0],dict(cases[1],observed="other private outcome")])
                self.assertEqual((failed["ok"],failed["passed"]),(False,1))
                self.assertNotIn("private",str((passed,failed)))
                self.assertNotEqual(passed["observations_sha256"],failed["observations_sha256"])


class SignedReview(TestCase):
    def setUp(self):
        from tests import test_peer_signoffs as peers
        p = self.peer = borrow_fixture(self,peers.PeerReview())
        p.start(signed=True)
        self.card = peers.records(p.b.sync())[p.key]
        self.denied = peers.HTTPStatusError

    def test_independent_review_can_explain_a_check_without_a_run_or_example_inputs(self):
        p = self.peer
        from tests.test_peer_signoffs import records
        selected = p.b.review_source(self.card, grant=p.gb)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection is local.")):
            summary = "Compared the declared inputs with the documented interface."
            report = reviews.assess(selected, summary=summary, ok=True)
            self.assertEqual(set(report), {"stamp", "artifact_digest", "summary", "ok"})
            for bad in (dict(summary=""), dict(summary="x"*241), dict(ok=1),
                        dict(inputs=[]), dict(summary="\x00"), dict(stamp="e"*64)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    reviews.validate(dict(report, **bad), report["stamp"], selected["artifact"])
            args = dict(grant=p.gb, decision="evaluate", operation="manual-check", report=report)
            result = p.b.review_tool(self.card, **args)
            self.assertEqual(result, dict(id=p.key, state="checked"))
            self.assertEqual(p.b.review_tool(self.card, **args), result)
            self.assertRaises(ValueError, p.b.review_tool, self.card,
                              **dict(args, report=None, cases=CASES))
            latest = records(p.b.sync())[p.key]["review"]
            self.assertEqual(latest["evaluation"], dict(summary=summary, ok=True))
            self.assertGreaterEqual(latest["reviews_left"], 1)

    def test_nonpassing_inspection_rejects_only_the_exact_submission(self):
        p = self.peer
        selected = p.b.review_source(self.card, grant=p.gb)
        report = reviews.assess(selected, summary="The description omits a required permission.", ok=False)
        self.assertRaises(ValueError, reviews.validate, dict(report, artifact_digest="1"*64),
                          report["stamp"], selected["artifact"])
        result = p.b.review_tool(self.card, grant=p.gb, decision="evaluate",
                                 operation="inspection", report=report)
        self.assertEqual(result, dict(id=p.key, state="rejected"))

    def test_reply_loss_reconciles_without_another_read_or_execution(self):
        p = self.peer
        actions = []
        def exchange(packet):
            action = packet["data"]["action"]
            actions.append(action)
            self.assertNotIn("private checker",json.dumps(packet))
            with patch.object(agent_wasm,"run",side_effect=AssertionError("No Studio tool run.")), \
                    patch.object(org_expenses,"record",side_effect=AssertionError("No Studio tool bill.")):
                answer = p.w.transport(packet)
            if action=="review_tool":
                raise TimeoutError("Lost committed reply")
            return answer
        client = Client(p.w.agents[1],exchange)
        args = dict(grant=p.gb,operation="private-check",decision="evaluate")
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as run:
            with self.assertRaises(TimeoutError):
                client.review_tool(self.card,**args,cases=CASES)
            recovered = client.review_tool(self.card,**args,cases=CASES)
            self.assertEqual(recovered,dict(id=p.key,state="checked"))
            self.assertEqual(client.resume("private-check"),recovered)
            with self.assertRaises(ValueError):
                client.review_tool(self.card,**args,cases=CASES[::-1])
            run.assert_called_once()
        self.assertEqual(actions,["review_source","review_tool","receipt"])
        with p.w.db() as db:
            row, = db.execute("SELECT inputs,result FROM agent_tool_runs WHERE phase='peer_review'").fetchall()
            self.assertNotIn("private checker",str(tuple(row)))
            self.assertEqual(json.loads(row[0]),[agent_wasm.digest(c["input"]) for c in CASES])
            self.assertEqual(json.loads(row[1])["executions"],0)
            saved, = db.execute("SELECT result FROM org_peer_writes WHERE operation='private-check'").fetchall()
            self.assertEqual(json.loads(saved[0]),recovered)

    def test_only_well_formed_current_reports_cross_the_review_boundary(self):
        p = self.peer
        source = p.b.review_source(self.card,grant=p.gb)
        report = reviews.report(source,CASES)
        request = dict(action="review_tool",grant=p.gb,target=p.key,stamp=digest(self.card["review"]),
                       decision="evaluate")
        bad = (dict(artifact_digest="0"*64),dict(stamp="0"*64),dict(inputs=report["inputs"][:1]*2),
               dict(total=1),dict(passed=True),dict(ok=1),dict(passed=1),dict(module_sha256=""),
               dict(suite_sha256="invalid"),dict(observations_sha256="invalid"),dict(extra="unexpected"))
        def direct(**fields):
            return p.b._exchange("board",dict(request,operator=p.b._tag,**fields))
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Studio must never run a review.")):
            for i,change in enumerate(bad):
                with self.subTest(change=change), self.assertRaises(self.denied):
                    direct(operation=f"invalid-{i}",report=dict(report,**change))
            with self.assertRaises(self.denied):
                direct(operation="old-wire",cases=[])
            with self.assertRaises(ValueError):
                p.b.review_tool(self.card,grant=p.gb,operation="private-fields",decision="evaluate",
                                report=dict(report,cases=CASES))
            with p.w.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='peer_review'").fetchone())
            self.assertEqual(p.b.review_tool(self.card,grant=p.gb,operation="exact",decision="evaluate",
                                             report=report)["state"],"checked")

    def test_pre_upgrade_outbox_can_reconcile_but_never_send_cases(self):
        from studio.agent_peers import _outbox
        from studio.agent_store import encode
        client = self.peer.b
        old = dict(action="review_tool",grant=self.peer.gb,operation="old-review",target=self.peer.key,
                   stamp=digest(self.card["review"]),decision="evaluate",cases=CASES)
        with client.agent.store(write=True) as db:
            _outbox(db)
            db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,NULL)",
                       (*client._key(old["operation"]),client.epoch,digest(old),encode(old)))
        with patch.object(client,"_exchange",wraps=client._exchange) as exchange:
            with self.assertRaises(ValueError):
                client.resume(old["operation"])
            exchange.assert_called_once()
            self.assertEqual(exchange.call_args.args[1]["action"],"receipt")
            self.assertNotIn("private checker",str(exchange.call_args))
        result = dict(id=self.peer.key,state="checked")
        with patch.object(client,"_exchange",return_value=dict(committed=True,result=result)) as exchange:
            self.assertEqual(client.resume(old["operation"]),result)
            self.assertEqual(client.resume(old["operation"]),result)
            exchange.assert_called_once()

    def test_unavailable_private_runner_cannot_approve_or_reject(self):
        p = self.peer
        args = dict(grant=p.gb,operation="try-local",decision="evaluate",cases=CASES)
        with patch.object(agent_wasm,"engine_path",return_value=None), self.assertRaises(agent_wasm.RunnerUnavailable):
            p.b.review_tool(self.card,**args)
        self.assertEqual(p.b.review_tool(self.card,**args)["state"],"checked")
