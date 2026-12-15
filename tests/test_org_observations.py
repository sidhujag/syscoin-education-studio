"""All readings and RPC replies here are disposable fixtures."""
from contextlib import closing
import json
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import operations as ops, org_observations as observation
from tests import test_operations as fixtures


NOW = fixtures.NOW
DIGEST = "0xba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
PAUSED = "0x" + "0"*63 + "1"


class Offline(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline fixture only")))

    def check_result(self, result):
        self.assertEqual(set(result), {"title", "body", "sources", "attention"})
        self.assertTrue(0 < len(result["title"]) <= 125)
        self.assertTrue(0 < len(result["body"]) <= 2200)
        self.assertIs(type(result["attention"]), bool)
        self.assertTrue(0 < len(result["sources"]) <= 8)
        for source in result["sources"]:
            self.assertEqual(set(source), {"title", "url"})
            self.assertTrue(source["url"].startswith("https://"))
        self.assertNotIn("excluded-text", json.dumps(result))


class EngineeringTests(Offline):
    def setUp(self):
        super().setUp()
        self.monitor = fixtures.OperationsTests()
        self.monitor.setUp()
        self.addCleanup(self.monitor.doCleanups)
        self.path = self.monitor.path

    def read(self, when=NOW, **options):
        with patch.object(ops, "_request", side_effect=AssertionError("The engineering desk is read-only")), \
                patch.object(ops, "_operator", side_effect=AssertionError("Use existing snapshots only")):
            report = observation.engineering(self.path, when, **options)
        self.check_result(report)
        return report

    def test_no_monitor_or_expired_check_never_claims_current_health(self):
        self.assertIn("first", self.read()["title"])
        self.assertFalse(self.path.exists())
        self.monitor.poll()
        with patch.dict(os.environ, {"STUDIO_MONITOR": "0"}):
            disabled = self.read()
            self.assertIn("off", disabled["title"])
            self.assertNotIn("block 100", disabled["body"])
        old = self.read(NOW + ops.STALE_AFTER + 1)
        self.assertTrue(old["attention"])
        self.assertIn("stale", old["title"])
        self.assertNotIn("unpaused", old["body"])
        self.assertNotIn("block 100", old["body"])

    def test_quiet_on_demand_chain_and_operator_confirmation_are_distinct(self):
        self.monitor.genesis[1]["result"]["timestamp"] = hex(NOW - 86400)
        self.monitor.poll()
        quiet = self.read()
        self.assertFalse(quiet["attention"])
        self.assertIn("on demand", quiet["body"])
        self.assertIn("sequencer unknown", quiet["body"])
        self.assertNotIn("waiting for transactions", quiet["body"])
        self.monitor.write_report(sequencer="idle", observed_at=NOW + 60 - ops.REPORT_TTL)
        self.monitor.poll(NOW+60)
        confirmed = self.read(NOW+60)
        self.assertIn("sequencer idle", confirmed["body"])
        self.assertFalse(confirmed["attention"])
        expired = self.read(NOW+61)
        self.assertIn("sequencer unknown", expired["body"])
        self.assertNotIn("waiting for transactions", expired["body"])

    def test_operator_labels_omitted_from_shareable_priority_and_copy(self):
        self.monitor.write_report(sequencer="down", validators="degraded")
        self.monitor.poll()
        owner = self.read()
        self.assertTrue(owner["attention"])
        self.assertIn("sequencer down", owner["title"])
        self.assertIn("validators degraded", owner["body"])
        shared = self.read(include_operator=False)
        self.assertFalse(shared["attention"])
        self.assertNotIn("degraded", json.dumps(shared))
        with closing(ops.connect(self.path)) as db, db:
            db.execute("UPDATE operations_samples SET detail='excluded-text' WHERE check_id='sequencer'")
        self.assertEqual(shared, self.read(include_operator=False))
        self.assertIn("sequencer unknown", self.read()["body"])
        with closing(ops.connect(self.path)) as db, db:
            db.execute("UPDATE operations_samples SET observed_at='invalid-time' WHERE check_id='sequencer'")
        self.assertEqual(shared, self.read(include_operator=False))
        public = ops.state(self.path, now=NOW, include_operator=False)
        self.assertTrue(set(ops.OPERATOR).isdisjoint(r["id"] for r in public["checks"]))
        self.assertNotIn("operator", public["summary"])

    def test_fresh_operator_heartbeat_cannot_renew_an_expired_public_reading(self):
        self.monitor.write_report(sequencer="idle")
        self.monitor.poll()
        later = NOW + ops.STALE_AFTER + 1
        with closing(ops.connect(self.path)) as db, db:
            db.execute("UPDATE operations_samples SET at=?,observed_at=? WHERE check_id='sequencer'",
                       (later, later))
        self.assertEqual(ops.state(self.path, now=later)["checked_at"], later)
        public = self.read(later, include_operator=False)
        self.assertIn("stale", public["title"])
        self.assertNotIn("idle", public["body"])
        self.assertNotIn("block 100", public["body"])

    def test_partial_public_checks_identify_the_affected_service(self):
        self.monitor.responses[ops.EXPLORERS["zksys_explorer"][1]]["result"] = None
        self.monitor.responses[ops.SEPOLIA[1]][2]["result"] = "0x"
        self.monitor.poll()
        check = self.read()
        self.assertTrue(check["attention"])
        self.assertIn("Genesis testnet explorer", check["body"])
        self.assertIn("USDC unknown", check["body"])
        self.assertIn("Sepolia → Tanenbaum — USDC and tSYS unpaused", check["body"])
        self.assertIn(ops.BRIDGE_SOURCE, [link["url"] for link in check["sources"]])

    def test_mainnet_cannot_refresh_testnet_in_existing_transaction(self):
        self.monitor.poll()
        later = NOW + ops.STALE_AFTER + 1
        with closing(ops.connect(self.path)) as db, db:
            db.execute("UPDATE operations_samples SET at=?,observed_at=? WHERE check_id='nevm_rpc'", (later, later))
            with patch.object(ops, "connect", side_effect=AssertionError("Reuse the caller's snapshot")):
                self.assertEqual(ops.state(self.path, now=later, db=db)["checked_at"], later)
                stale = self.read(later, include_operator=False, db=db)
                self.assertIn("stale", stale["title"])
                self.assertNotIn("unpaused", stale["body"])
                self.assertTrue(db.in_transaction)

    def test_bridge_disagreement_old_heads_and_incomplete_flags_are_actionable(self):
        reverse = self.monitor.responses[ops.SEPOLIA[1]]
        reverse[6]["result"] = PAUSED
        self.monitor.poll()
        check = self.read()
        self.assertTrue(check["attention"])
        self.assertIn("bridge", check["title"])
        self.assertIn("Tanenbaum → Sepolia — latest USDC and tSYS unpaused, finalized USDC unpaused, tSYS paused",
                      check["body"])
        self.assertIn("destination receipt", check["body"])
        reverse[1]["result"]["timestamp"] = hex(NOW - 900)
        self.monitor.poll(NOW+60)
        self.assertIn("Tanenbaum → Sepolia — pause settings unknown", self.read(NOW+60)["body"])
        with closing(ops.connect(self.path)) as db, db:
            db.execute("UPDATE operations_samples SET detail='excluded-text' WHERE check_id=?",
                       (ops.sample_id("bridge_routes"),))
        self.assertIn("Sepolia → Tanenbaum — pause settings unavailable", self.read(NOW+60)["body"])

    def test_head_movement_is_distinct_from_service_health(self):
        self.monitor.poll()
        self.monitor.genesis[1]["result"]["number"] = hex(102)
        self.monitor.poll(NOW+60)
        current = self.read(NOW+60)
        self.assertIn("advanced by 2 to block 102", current["body"])
        self.assertIn("sequencer unknown", current["body"])
        self.monitor.genesis[1]["result"]["number"] = hex(101)
        self.monitor.poll(NOW+120)
        down = self.read(NOW+120)
        self.assertTrue(down["attention"])
        self.assertIn("fell to block 101", down["body"])
        self.assertIn("explorer", down["body"])


def reply(ident, result):
    return {"jsonrpc": "2.0", "id": ident, "result": result}


class TestnetTests(Offline):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("time.time", return_value=NOW))
        self.block = {"number": "0x64", "timestamp": hex(NOW), "hash": "0x" + "bf"*32}

    def chain(self, expected=57057):
        return [reply(2, dict(self.block)), reply(1, hex(expected))]

    def run_fixture(self, responses, chain="zksys"):
        with patch.object(ops, "_request", side_effect=responses) as request:
            self.result = observation.testnet(chain)
        self.check_result(self.result)
        self.assertIn("No transaction was sent", self.result["body"])
        return [call.args for call in request.call_args_list]

    def test_both_networks_use_only_the_constant_zero_value_call_at_a_verified_height(self):
        for chain, host, expected in (("zksys", "rpc-zk.tanenbaum.io", 57057),
                                     ("tanenbaum", "rpc.tanenbaum.io", 5700)):
            with self.subTest(chain=chain):
                calls = self.run_fixture([self.chain(expected), [reply(1, DIGEST)], self.chain(expected)], chain)
                self.assertFalse(self.result["attention"])
                self.assertIn("passed", self.result["title"])
                self.assertIn(str(expected), self.result["body"])
                self.assertIn(self.block["hash"], self.result["body"])
                self.assertEqual(calls, [
                    (host, [("eth_chainId", []), ("eth_getBlockByNumber", ["latest", False])]),
                    (host, [("eth_call", [{"to": "0x0000000000000000000000000000000000000002",
                                           "value": "0x0", "data": "0x616263"}, "0x64"])]),
                    (host, [("eth_chainId", []), ("eth_getBlockByNumber", ["0x64", False])]),
                ])

    def test_selectors_are_exact_and_wrong_or_unconfirmed_network_stops_before_the_call(self):
        with patch.object(ops, "_request") as request:
            for bad in ("mainnet", "ZKSYS", "tanenbaum ", "https://rpc.syscoin.org", None, [], {"chain": "zksys"}):
                with self.assertRaises(ValueError):
                    observation.testnet(bad)
            request.assert_not_called()
        for initial in (self.chain(57), [], [reply(1, "0xdee1"), reply(2, None)],
                        [reply(1, "0xdee1"), reply(1, self.block)], [reply(True, "0xdee1"), reply(2, self.block)],
                        [reply(1, "0xdee1"), reply(2, dict(self.block, hash="excluded-text"))],
                        [reply(1, "0xdee1"), reply(2, dict(self.block, timestamp=hex(NOW+121)))]):
            self.assertEqual(len(self.run_fixture([initial])), 1)
            self.assertTrue(self.result["attention"])

    def test_old_tanenbaum_head_prevents_simulation_but_on_demand_genesis_is_explicit(self):
        self.block["timestamp"] = hex(NOW-86400)
        self.assertEqual(len(self.run_fixture([self.chain(5700)], "tanenbaum")), 1)
        self.assertTrue(self.result["attention"])
        self.assertIn("old", self.result["body"])
        self.run_fixture([self.chain(), [reply(1, DIGEST)], self.chain()])
        self.assertIn("on demand", self.result["body"])
        self.assertIn("old", self.result["body"])
        self.assertNotIn("healthy", self.result["body"])

    def test_empty_unsupported_wrong_or_unstable_execution_never_passes(self):
        moved = self.chain()
        moved[0]["result"]["hash"] = "0x" + "aa"*32
        error = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "excluded-text"}}
        for output, final, reason in ((reply(1, "0x"), self.chain(), "no digest"),
                                      (error, self.chain(), "rejected"),
                                      (reply(1, "excluded-text"), self.chain(), "invalid"),
                                      (reply(1, "0x" + "00"*32), self.chain(), "differed"),
                                      (reply(1, DIGEST), moved, "block changed"),
                                      (reply(1, DIGEST), self.chain(57), "wrong network")):
            self.run_fixture([self.chain(), [output], final])
            self.assertTrue(self.result["attention"])
            self.assertIn(reason, self.result["body"])

    def test_deadline_redirect_and_read_limit_do_not_retry_or_leak_errors(self):
        with patch("time.monotonic", side_effect=[0, 0, 13]):
            self.assertEqual(len(self.run_fixture([self.chain()])), 1)
        self.assertTrue(self.result["attention"])
        self.run_fixture([TimeoutError("excluded-text")])
        self.assertTrue(self.result["attention"])
        for status in (302, 200):
            response = MagicMock(status=status)
            response.read.return_value = b"x" * (ops.MAX_REPLY+1)
            with patch.object(ops, "HTTPSConnection") as client:
                client.return_value.getresponse.return_value.__enter__.return_value = response
                result = observation.testnet("zksys")
            self.check_result(result)
            self.assertTrue(result["attention"])
            client.assert_called_once_with("rpc-zk.tanenbaum.io", timeout=4)
            self.assertEqual(client.return_value.request.call_count, 1)
            method, route, body, headers = client.return_value.request.call_args.args
            self.assertEqual((method, route), ("POST", "/"))
            self.assertEqual(set(headers), {"Accept", "User-Agent", "Content-Type"})
            self.assertEqual([entry["method"] for entry in json.loads(body)], ["eth_chainId", "eth_getBlockByNumber"])
            if status == 302:
                response.read.assert_not_called()
            else:
                response.read.assert_called_once_with(ops.MAX_REPLY+1)
