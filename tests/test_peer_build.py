"""Exercise actual cold personal workers, signed board requests, Wasm, make and cc."""
import json
from shutil import which
from unittest import TestCase, skipUnless
from unittest.mock import patch

from scripts import peer_build as pilot
from studio import agent_peer_tools, agent_wasm
from tests.peer_workspace import PeerWorkspace, peer_workspace


@skipUnless(which("make") and which("cc"), "Requires GNU make and cc.")
class PeerBuild(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))

    def test_judge_does_not_fill_in_missing_or_wrong_answers(self):
        cases = [pilot._sample(), pilot._sample(compound=True), pilot._sample()]
        answer = cases[0]["output"]
        self.assertEqual(pilot._verify(cases, {"0": answer, "1": answer}), [True, False, False])

    @skipUnless(agent_wasm.engine_path(), "Requires the tools extra.")
    def test_same_reader_with_and_without_an_independently_checked_method(self):
        approve = self.enterContext(patch.object(pilot.work, "approve", wraps=pilot.work.approve))
        build = self.enterContext(patch.object(pilot, "_build", wraps=pilot._build))
        sandbox = self.enterContext(patch.object(agent_wasm, "run", wraps=agent_wasm.run))
        transport = PeerWorkspace.transport
        board = []

        def observe(team, request):
            reply = transport(team, request)
            if request["action"] == "board":
                board.append(json.dumps([request, reply]))
            return reply

        with patch.object(PeerWorkspace, "transport", observe):
            result = pilot.run()
        self.assertEqual(result["storage"],"postgres")
        orders = {c.kwargs["operation"]: c for c in approve.call_args_list}
        self.assertEqual(list(orders), ["alone", "author", "visible", "checked"])
        same_reader = [orders[k] for k in ("alone", "visible", "checked")]
        self.assertEqual(len({c.args[0].identity for c in same_reader}), 1)
        self.assertNotEqual(same_reader[0].args[0].identity, orders["author"].args[0].identity)
        self.assertEqual([c.kwargs["share"] for c in same_reader], [False, True, True])
        self.assertEqual({(c.kwargs["calls"], c.kwargs["batches"]) for c in orders.values()}, {(4, 6)})
        alone, visible, checked = [c.kwargs for c in same_reader]
        self.assertTrue(alone["cases"] == visible["cases"] == checked["cases"])
        self.assertTrue(alone["checks"] == checked["checks"] and visible["checks"] is None)
        maker = orders["author"].kwargs
        facts = maker["examples"] + maker["cases"] + checked["checks"] + checked["cases"]
        self.assertEqual(len({case["output"] for case in facts}), 9)
        self.assertTrue(board)
        exported = json.dumps(result) + "".join(board)
        self.assertFalse(any(case["output"] in exported for case in facts))

        self.assertEqual(result["review"], dict(simulated_signatures=True, tool_calls=1, executions=2))
        self.assertEqual(build.call_count, 13)
        self.assertEqual(result["hosted_setup"]["model_calls"], 0)
        self.assertEqual(result["hosted_calls_after_placement"], 0)
        self.assertTrue(result["author"]["first_answer_missed"])
        self.assertEqual(result["author"]["verified"], 1)
        self.assertEqual(result["evidence"], dict(version=1, checks=1, users=1, fresh_uses=3,
                                                  recommended=True))
        for name, arm in result["reader"].items():
            self.assertEqual((arm["verified"], arm["cases"], arm["model_calls"], arm["tool_calls"]),
                             (4, 4, 2, 4) if name == "validated" else (1, 4, 4, 0))
            self.assertGreater(arm["elapsed_ns"], 0)
            direct = arm["direct"]
            self.assertEqual((direct["verified"], direct["model_calls"], direct["tool_calls"]), (True, 1, 0))
        self.assertEqual(result["reader"]["visible_without_checks"]["state"], "waiting")
        method = result["method"]
        self.assertEqual({k: v["executions"] for k, v in method.items()},
                         dict(create=3, own=1, check=2, first_use=1, later_uses=2))
        self.assertGreater(method["later_uses"]["receipt_ns"], 0)
        joint = result["author_plus_validated"]
        self.assertTrue(joint["fits_one_reference_budget"])
        self.assertEqual((joint["model_calls"], joint["tool_calls"]), (3, 6))
        total = result["all_personal_attempts"]
        self.assertEqual((total["model_calls"], total["tool_calls"], total["executions"]), (11, 6, 9))
        self.assertEqual((total["reported_micros"], total["unpriced_calls"], total["cost_micros"]), (0, 6, None))
        self.assertEqual(sandbox.call_count, total["tool_calls"] + result["review"]["tool_calls"])
        inputs = [value for c in sandbox.call_args_list for value in c.args[2]]
        self.assertEqual(len(inputs), total["executions"] + result["review"]["executions"])
        self.assertNotIn(checked["cases"][0]["input"], inputs)

    @skipUnless(agent_wasm.engine_path(), "Requires the tools extra.")
    def test_stale_diagnostic_breaks_reuse_and_retires_the_recommendation(self):
        team = self.enterContext(peer_workspace())
        pilot._arm(team, 0, "maker", [pilot._sample()], share=True,
                   examples=[pilot._sample(), pilot._sample(compound=True)])
        pilot._review(team, pilot.work.report(team.reopen(0), "maker")["posted"])
        pilot._arm(team, 1, "good", [pilot._sample()], share=True,
                   checks=[pilot._sample(), pilot._sample(compound=True)])
        self.assertTrue(pilot._evidence(team)["recommended"])

        # The learned extractor uses the first failure, which is no longer current.
        old, current = pilot._sample(), pilot._sample()
        current["input"] = "Previous build (resolved)\n" + old["input"] + "\nCurrent build\n" + current["input"]
        missed, attempts = pilot._arm(team, 1, "mixed", [current], share=True)
        self.assertEqual((missed["verified"], missed["tool_calls"]), (0, 1))
        reader = team.reopen(1)
        with reader.store() as db:
            answer = agent_peer_tools.receipt(db, reader.actor, attempts[-1]["receipt"])["value"]
        self.assertTrue(answer == old["output"])
        self.assertEqual(pilot._verify([current], {"0": answer}), [False])
        board = pilot._evidence(team)
        self.assertEqual((board["recommended"], board["users"], board["fresh_uses"]), (False, 0, 1))
        later, _ = pilot._arm(team, 1, "later", [pilot._sample()], share=True)
        self.assertEqual(later["tool_calls"], 0)
