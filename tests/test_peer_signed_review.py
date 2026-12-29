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
    def test_only_peer_claims_discard_execution_telemetry(self):
        from studio.org_peer_methods import _record
        db, inputs, request = Mock(), ["input digest"], ("ref","signature","goal")
        result = dict(id="tool",version=1,ok=False,calls=1,executions=1,fuel=74,elapsed_ns=85)
        for phase in ("regression","transfer","baseline","review","run"):
            trial = dict(result,fresh_ok=True) if phase=="review" else result
            with self.subTest(phase=phase), patch.object(org_expenses,"record") as bill:
                receipt = _record(db,"reviewer",7,request,phase,inputs,trial)
                self.assertEqual(receipt,dict(trial,usage_ref="ref"))
                self.assertEqual(json.loads(db.execute.call_args.args[1][7]),receipt)
                bill.assert_called_once_with(db,7,objective="goal",kind="tools",usage_ref="ref",
                                             actor="reviewer",state="completed" if phase=="review" else "failed")
        with patch.object(org_expenses,"record") as bill:
            receipt = _record(db,"reviewer",7,request,"peer_review",inputs,result)
            bill.assert_not_called()
            self.assertEqual(receipt,dict(result,usage_ref="ref",inputs_sha256=agent_wasm.digest(inputs),
                                          calls=0,executions=0,fuel=0,elapsed_ns=0))


class PrivateExamples(TestCase):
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
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Studio must never run a review.")):
            for i,change in enumerate(bad):
                with self.subTest(change=change), self.assertRaises(self.denied):
                    p.b.write(dict(request,operation=f"invalid-{i}",report=dict(report,**change)))
            with self.assertRaises(self.denied):
                p.b.write(dict(request,operation="old-wire",cases=[]))
            with self.assertRaises(ValueError):
                p.b.review_tool(self.card,grant=p.gb,operation="private-fields",decision="evaluate",
                                report=dict(report,cases=CASES))
            with p.w.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='peer_review'").fetchone())
            self.assertEqual(p.b.review_tool(self.card,grant=p.gb,operation="exact",decision="evaluate",
                                             report=report)["state"],"checked")

    def test_unavailable_private_runner_cannot_approve_or_reject(self):
        p = self.peer
        args = dict(grant=p.gb,operation="try-local",decision="evaluate",cases=CASES)
        with patch.object(agent_wasm,"engine_path",return_value=None), self.assertRaises(agent_wasm.RunnerUnavailable):
            p.b.review_tool(self.card,**args)
        self.assertEqual(p.b.review_tool(self.card,**args)["state"],"checked")
