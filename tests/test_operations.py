import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import operations as ops


NOW = 1_798_000_000


class OperationsTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "studio.sqlite"
        self.report = self.path.parent / ops.OPERATOR_FILE
        self.swarm = SimpleNamespace(db_path=self.path)
        self.env = patch.dict(os.environ, {"STUDIO_MONITOR": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.responses = {}
        for key, (_, host, chain) in {**ops.RPC, "bridge_reverse": ops.SEPOLIA}.items():
            results = [hex(chain), {"number": "0x64", "timestamp": hex(NOW)}]
            if key == "zksys_rpc":
                results += [False, {"number": "0x62"}]
            elif key in ops.ROUTE_READS:
                values = ["0x" + "0" * 64, "0x" + "0" * 64]
                results += [*values, {"number": "0x62", "timestamp": hex(NOW-900)}, *values]
            self.responses[host] = [{"id": n, "jsonrpc": "2.0", "result": result}
                                    for n, result in enumerate(results, 1)]
        for _, host, coin, chain in ops.BLOCKBOOK.values():
            self.responses[host] = {"blockbook": {"coin": coin, "bestHeight": 9000, "inSync": True},
                                    "backend": {"chain": chain, "blocks": 9000, "headers": 9000}}
        for _, host, _ in ops.EXPLORERS.values():
            self.responses[host] = {"jsonrpc": "2.0", "id": "1", "result": "0x64"}
        self.genesis = self.responses["rpc-zk.tanenbaum.io"]

    def lookup(self, host, calls=None):
        return self.responses[host]

    def poll(self, timestamp=NOW):
        with patch.object(ops, "_request", side_effect=self.lookup):
            return ops.poll(self.swarm, now=timestamp)

    def checks(self, timestamp=NOW):
        return {c["id"]: c for c in ops.state(self.path, now=timestamp)["checks"]}

    def write_report(self, **values):
        self.report.write_text(json.dumps({"observed_at": NOW, "chain_id": 57057, **values}))

    def reply(self, question, timestamp=NOW):
        with patch.object(ops.time, "time", return_value=timestamp):
            return ops.answer(self.path, question)

    def headline(self, question, timestamp=NOW):
        # Match the disclosure contract shared by the dashboard and manager.
        answer = self.reply(question, timestamp)
        match = re.fullmatch(r"(.+)\n\nLast check at (\d{4}-\d\d-\d\d \d\d:\d\d UTC)\.\n([\s\S]+)", answer)
        self.assertIsNotNone(match, answer)
        return match[1]

    def test_disabled_and_answers_never_use_network_or_reveal_previous_readings(self):
        with patch.object(ops, "_request") as request:
            self.assertIn("first", ops.answer(self.path, "How is zkSYS doing?"))
            self.assertFalse(self.path.exists())
            os.environ.pop("STUDIO_MONITOR")
            self.assertFalse(ops.poll(self.swarm))
            self.assertFalse(self.path.exists())
            self.assertIn("off", ops.answer(self.path, "Are our RPCs up?"))
            self.assertEqual({"disabled"}, {row["status"] for row in self.checks().values()})
            request.assert_not_called()

    def test_public_receipts_distinguish_rpc_head_and_private_service(self):
        self.genesis.reverse()
        self.assertTrue(self.poll())
        first = self.checks()
        self.assertEqual(first["zksys_rpc"]["status"], "healthy")
        self.assertIn("finalized 98", first["zksys_rpc"]["detail"])
        self.assertEqual(first["zksys_head"]["status"], "waiting")
        self.assertIsNone(first["zksys_head"]["delta"])
        self.genesis[2]["result"]["number"] = "0x66"
        self.assertTrue(self.poll(NOW + 60))
        rows = self.checks(NOW + 60)
        self.assertEqual(rows["zksys_head"]["status"], "healthy")
        self.assertEqual(rows["zksys_head"]["delta"], 2)
        self.assertEqual([r["head"] for r in rows["zksys_head"]["history"]], [100, 102])
        for key in ops.OPERATOR:
            self.assertEqual(rows[key]["status"], "unavailable")
        self.assertIn("3 of 3", ops.state(self.path, now=NOW+60)["summary"])
        self.assertTrue(self.poll(NOW+120))
        self.assertIn("unchanged for 60s", self.checks(NOW+120)["zksys_head"]["detail"])
        self.genesis[2]["result"]["number"] = "0x65"
        self.poll(NOW+180)
        self.assertEqual(self.checks(NOW+180)["zksys_head"]["status"], "warning")

    def test_no_false_outage_on_idle_genesis_or_misleading_growth_while_syncing(self):
        self.genesis[1]["result"]["timestamp"] = hex(NOW-86400)
        self.poll()
        self.poll(NOW+60)
        rows = self.checks(NOW+60)
        self.assertEqual(rows["zksys_rpc"]["status"], "healthy")
        self.assertEqual(rows["zksys_head"]["status"], "waiting")
        self.assertIn("24h", rows["zksys_head"]["detail"])
        self.genesis[1]["result"] = {"number": "0x65", "timestamp": hex(NOW+120)}
        self.genesis[2]["result"] = {"currentBlock": "0x65"}
        self.genesis[3] = {"jsonrpc": "2.0", "id": 4, "error": {"message": "private-text"}}
        self.poll(NOW+120)
        changed = self.checks(NOW+120)
        self.assertEqual(changed["zksys_head"]["status"], "waiting")
        self.assertEqual(changed["zksys_rpc"]["status"], "warning")
        self.assertIn("finality unknown", changed["zksys_rpc"]["detail"])
        self.assertNotIn("private-text", json.dumps(changed))

    def test_idle_requires_a_fresh_explicit_sequencer_report(self):
        self.genesis[1]["result"]["timestamp"] = hex(NOW - 21 * 3600)
        self.poll()
        self.assertEqual(self.checks()["sequencer"]["status"], "unavailable")
        self.write_report(sequencer="healthy", observed_at=NOW + 60)
        self.poll(NOW + 60)
        with patch.object(ops.time, "time", return_value=NOW + 60):
            answer = ops.answer(self.path, "Is zkSYS idle?")
            self.assertIn("on demand", answer)
            self.assertIn("cannot show pending transactions", answer)
            self.assertNotIn("Operator reports idle", answer)
            self.assertIn("No fresh operator report confirms", answer)
        self.write_report(sequencer="idle", servers="idle", validators="idle", bridge="idle",
                          observed_at=NOW + 120)
        self.poll(NOW + 120)
        rows = self.checks(NOW + 120)
        self.assertEqual(rows["zksys_head"]["status"], "waiting")
        self.assertEqual(rows["sequencer"]["status"], "healthy")
        self.assertEqual(rows["sequencer"]["detail"], "Operator reports idle, waiting for transactions.")
        for key in ("servers", "validators", "bridge"):
            self.assertEqual(rows[key]["status"], "unavailable")
        with patch.object(ops.time, "time", return_value=NOW + 120):
            for prompt in ("Is Genesis running on-demand?", "Is zkSYS waiting for a transaction?",
                           "Is the sequencer waiting for transactions?", "Is zkSYS waiting on the next tx?"):
                self.assertIn("Operator reports idle", ops.answer(self.path, prompt))
        self.poll(NOW + 120 + ops.REPORT_TTL + 1)
        self.assertEqual(self.checks(NOW + 120 + ops.REPORT_TTL + 1)["sequencer"]["status"], "stale")

    def test_gateway_only_and_mixed_sequencer_queries_distinguish_coverage(self):
        self.write_report(sequencer="healthy")
        self.poll()
        with patch.object(ops.time, "time", return_value=NOW):
            for prompt in ("Is the Gateway healthy?", "Is the zkSYS Gateway sequencer down?"):
                answer = ops.answer(self.path, prompt)
                self.assertIn("Gateway health is unknown", answer)
                self.assertNotIn("Genesis", answer)
                self.assertNotIn("Operator reports", answer)
            for prompt in ("Are the Gateway and zkSYS sequencers healthy?",
                           "Are the Genesis and Gateway sequencers up?"):
                answer = ops.answer(self.path, prompt)
                headline = self.headline(prompt)
                self.assertIn("Gateway health is unknown", headline)
                self.assertIn("Genesis", headline)
                self.assertIn("Operator reports healthy", answer)
            self.assertIn("limited to", self.headline("Are both sequencers healthy?"))

    def test_sequencer_headline_never_infers_idle_from_health_or_an_old_block(self):
        question = "Is zkSYS waiting for a transaction?"
        self.genesis[1]["result"]["timestamp"] = hex(NOW - 86400)
        self.poll()
        unknown = self.headline(question)
        self.assertIn("block 100", unknown)
        self.assertIn("on demand", unknown)
        self.assertIn("idle or stalled", unknown)
        for n, condition in enumerate(("healthy", "idle", "down"), 1):
            at = NOW + 60 * n
            self.write_report(sequencer=condition, observed_at=at)
            self.poll(at)
            lead = self.headline(question, at)
            self.assertIn("operator reports", lead)
            self.assertIn(condition, lead)
            if condition == "idle":
                self.assertIn("waiting for transactions", lead)
            else:
                self.assertNotIn("waiting for transactions", lead)
                if condition == "healthy":
                    self.assertIn("doesn’t say whether", lead)

    def test_sequencer_headline_handles_expiry_progress_and_conflicting_public_checks(self):
        question = "Is the zkSYS sequencer idle?"
        self.write_report(sequencer="idle", observed_at=NOW - ops.REPORT_TTL)
        self.poll()
        self.assertIn("waiting for transactions", self.headline(question))
        expired = self.headline(question, NOW+1)
        self.assertIn("expired", expired)
        self.assertNotIn("waiting for transactions", expired)
        self.genesis[1]["result"]["number"] = hex(101)
        self.poll(NOW+60)
        lead = self.headline(question, NOW+60)
        self.assertIn("advanced to block 101", lead)
        self.assertIn("can’t confirm", lead)
        self.genesis[1]["result"]["number"] = hex(100)
        self.poll(NOW+120)
        regression = self.reply(question, NOW+120)
        self.assertNotIn("\n\nLast check at ", regression)
        self.assertIn("warning", regression)
        self.genesis[2]["result"] = True
        self.poll(NOW+180)
        self.assertNotIn("\n\nLast check at ", self.reply(question, NOW+180))
        self.genesis[2]["result"] = False
        self.genesis[1]["result"] = {"number": "0x65", "timestamp": hex(NOW - 86400)}
        self.poll(NOW+240)
        # A node catching up on old blocks does not establish current production.
        self.assertNotIn("\n\nLast check at ", self.reply(question, NOW+240))
        self.genesis[3]["result"] = None
        self.poll(NOW+300)
        self.assertNotIn("\n\nLast check at ", self.reply(question, NOW+300))

    def test_simple_sync_and_mainnet_rpc_followups_are_scoped_status_reads(self):
        self.poll()
        with patch.object(ops.time, "time", return_value=NOW), patch.object(ops, "_request") as request:
            answer = ops.answer(self.path, "Are our explorers in sync?")
            self.assertIn("matches RPC height", answer)
            self.assertIn("in sync", answer)
            mainnet = ops.answer(self.path, "What about the mainnet RPCs?")
            self.assertIn("Syscoin NEVM mainnet RPC", mainnet)
            self.assertNotIn("testnet", mainnet)
            for prompt in ("How do explorers stay in sync?", "What does it mean for explorers to be in sync?",
                           "What about the mainnet RPCs for developing an application?"):
                self.assertIsNone(ops.answer(self.path, prompt))
            request.assert_not_called()
        self.genesis[0]["result"] = "0x1"
        self.poll(NOW + 60)
        explorer = self.checks(NOW + 60)["zksys_explorer"]
        self.assertEqual(explorer["status"], "waiting")
        self.assertIn("comparison unavailable", explorer["detail"])

    def test_bad_chain_wrong_id_and_incomplete_data_do_not_resurrect_a_valid_head(self):
        self.poll()
        self.genesis[0]["result"] = "0x39"
        self.responses["rpc.tanenbaum.io"][0]["id"] = 2
        self.responses["rpc.syscoin.org"][1]["result"] = None
        self.poll(NOW+60)
        rows = self.checks(NOW+60)
        for key in [*ops.RPC, "zksys_head"]:
            self.assertEqual(rows[key]["status"], "unavailable")
            self.assertIsNone(rows[key]["head"])
        self.assertIn("57057", rows["zksys_rpc"]["detail"])
        self.genesis[0]["result"] = hex(57057)
        self.poll(NOW+120)
        self.assertIsNone(self.checks(NOW+120)["zksys_head"]["delta"])

    def test_blockbook_network_index_and_backend_are_distinct(self):
        core = self.responses["blockbook.syscoin.org"]
        test = self.responses["blockbook-dev.syscoin.org"]
        core["blockbook"]["inSync"] = False
        test["backend"]["headers"] += 40
        self.poll()
        rows = self.checks()
        self.assertEqual(rows["core_node"]["status"], "healthy")
        self.assertEqual(rows["core_explorer"]["status"], "warning")
        self.assertEqual(rows["testnet_explorer"]["status"], "healthy")
        self.assertEqual(rows["testnet_node"]["status"], "warning")
        test["backend"]["chain"] = "main"
        self.poll(NOW+60)
        self.assertEqual(self.checks(NOW+60)["testnet_node"]["status"], "unavailable")

    def test_explorer_height_checked_separately_and_compared_to_its_chain(self):
        self.responses["explorer-zk.tanenbaum.io"]["result"] = "0x5e"
        self.poll()
        rows = self.checks()
        self.assertEqual(rows["zksys_explorer"]["status"], "warning")
        self.assertIn("-6 vs RPC", rows["zksys_explorer"]["detail"])
        self.assertEqual(rows["tanenbaum_explorer"]["status"], "healthy")
        self.assertIn("ms from this host", rows["zksys_rpc"]["detail"])
        self.responses["explorer-zk.tanenbaum.io"]["id"] = True
        self.poll(NOW+60)
        rows = self.checks(NOW+60)
        self.assertEqual(rows["zksys_explorer"]["status"], "unavailable")
        self.assertEqual(rows["zksys_rpc"]["status"], "healthy")

    def test_inbound_flags_are_strict_and_independent_of_operator_health(self):
        inbound = self.responses["rpc.tanenbaum.io"]
        self.write_report(bridge="healthy")
        inbound[2]["result"] = "0x" + "0" * 63 + "1"
        self.poll()
        rows = self.checks()
        self.assertEqual(rows["bridge_routes"]["status"], "warning")
        self.assertIn("USDC paused", rows["bridge_routes"]["detail"])
        self.assertIn("tSYS unpaused", rows["bridge_routes"]["detail"])
        self.assertIn("Inbound USDC paused", ops.state(self.path, now=NOW)["summary"])
        self.assertEqual(rows["bridge"]["status"], "healthy")
        self.assertEqual(rows["validators"]["status"], "unavailable")
        with patch.object(ops.time, "time", return_value=NOW):
            reply = ops.answer(self.path, "Is the bridge OK?")
        self.assertIn("cannot confirm delivery or validator health", reply)
        self.assertIn("USDC paused", reply)
        inbound[2]["result"] = "0x0"
        self.poll(NOW+60)
        rows = self.checks(NOW+60)
        self.assertEqual(rows["bridge_routes"]["status"], "unavailable")
        self.assertEqual(rows["tanenbaum_rpc"]["status"], "healthy")
        inbound[0]["result"] = "0x39"
        self.poll(NOW+120)
        self.assertEqual(self.checks(NOW+120)["bridge_routes"]["status"], "unavailable")

    def test_both_directions_and_finalized_agreement(self):
        for host in ("rpc.tanenbaum.io", "ethereum-sepolia-rpc.publicnode.com"):
            for index in (2, 3, 5, 6):
                self.responses[host][index]["result"] = "0x" + "0" * 63 + "1"
            self.responses[host].reverse()
        self.poll()
        rows = self.checks()
        self.assertIn("USDC and tSYS paused both ways", ops.state(self.path, now=NOW)["summary"])
        for key in ("bridge_routes", "bridge_reverse"):
            self.assertEqual(rows[key]["status"], "warning")
            self.assertIn("finalized reading agrees", rows[key]["detail"])
        self.assertEqual(rows["bridge_reverse"]["source"], "ethereum-sepolia-rpc.publicnode.com")
        self.assertEqual(rows["validators"]["status"], "unavailable")
        headline = self.headline("Is the bridge paused?")
        self.assertIn("USDC and tSYS are paused in both directions", headline)
        self.assertIn("testnet", headline)
        self.assertIn("Validator health is unknown", headline)
        self.assertIn("transfer", headline)
        for route, direction in (("inbound", "from Sepolia to Tanenbaum"), ("outbound", "from Tanenbaum to Sepolia")):
            lead = self.headline(f"Is the {route} bridge paused?")
            self.assertIn("paused " + direction, lead)
            self.assertNotIn("both directions", lead)
        with patch.object(ops.time, "time", return_value=NOW):
            reply = ops.answer(self.path, "Are the reverse routes to Sepolia paused?")
            self.assertIn("USDC paused", ops.answer(self.path, "Is USDC paused both ways?"))
        self.assertIn("Tanenbaum to Sepolia", reply)
        self.assertIn("cannot confirm delivery or validator health", reply)

    def test_unpaused_route_summary_includes_operator_warnings_and_expiration(self):
        self.write_report(bridge="degraded", validators="down", observed_at=NOW - ops.REPORT_TTL)
        self.poll()
        question = "Is the bridge healthy?"
        lead = self.headline(question)
        self.assertIn("unpaused in both directions", lead)
        self.assertIn("transfer", lead)
        self.assertIn("bridge is degraded", lead)
        self.assertIn("validators are down", lead)
        expired = self.headline(question, NOW+1)
        self.assertIn("no current bridge operator report", expired)
        self.assertIn("Validator health is unknown", expired)
        self.assertNotIn("validators are down", expired)
        stale = self.reply(question, NOW + ops.STALE_AFTER + 1)
        self.assertIn("readings are stale", stale)
        self.assertNotIn("unpaused", stale)
        self.assertNotIn("\n\nLast check at ", stale)

    def test_mixed_or_incomplete_pause_settings_keep_the_readings_visible(self):
        reverse = self.responses[ops.SEPOLIA[1]]
        for n, (bits, expected) in enumerate((
                ((1, 1, 1, 1), "USDC paused"),  # directions differ
                ((1, 0, 1, 0), "tSYS unpaused"),  # assets differ
                ((0, 0, 1, 1), "finalized reading shows USDC paused"),
                ((None, 0, 0, 0), "USDC unknown"))):
            at = NOW + 60 * n
            for index, bit in zip((2, 3, 5, 6), bits):
                reverse[index]["result"] = "0x" if bit is None else f"0x{bit:064x}"
            self.poll(at)
            reply = self.reply("Is the bridge paused?", at)
            self.assertIn(expected, reply)
            self.assertNotIn("\n\nLast check at ", reply)
            # Outbound uncertainty must not obscure complete inbound evidence.
            self.assertIn("unpaused from Sepolia to Tanenbaum", self.headline("Is the inbound bridge OK?", at))

    def test_missing_or_disagreeing_finalized_flags_never_look_healthy(self):
        reverse = self.responses[ops.SEPOLIA[1]]
        reverse[6]["result"] = "0x" + "0" * 63 + "1"
        self.poll()
        row = self.checks()["bridge_reverse"]
        self.assertEqual(row["status"], "warning")
        self.assertIn("tSYS unpaused", row["detail"])
        self.assertIn("finalized reading shows USDC unpaused, tSYS paused", row["detail"])
        reverse[4]["result"] = None
        self.poll(NOW + 60)
        row = self.checks(NOW + 60)["bridge_reverse"]
        self.assertEqual(row["status"], "waiting")
        self.assertIn("finalized state unavailable", row["detail"])
        self.assertNotIn("\n\nLast check at ", self.reply("Is the outbound bridge OK?", NOW+60))
        reverse[4]["result"] = {"number": "0x62", "timestamp": hex(NOW - 7200)}
        self.poll(NOW + 120)
        self.assertEqual(self.checks(NOW + 120)["bridge_reverse"]["status"], "waiting")
        self.poll(NOW + 240)
        self.assertEqual(self.checks(NOW + 240)["bridge_reverse"]["status"], "stale")

    def test_sepolia_read_failure_cannot_affect_syscoin_or_reuse_a_flag(self):
        self.poll()
        self.assertEqual(self.checks()["bridge_reverse"]["status"], "healthy")
        reverse = self.responses[ops.SEPOLIA[1]]
        reverse[0]["result"] = "0x1"
        self.poll(NOW+60)
        rows = self.checks(NOW+60)
        self.assertEqual(rows["bridge_routes"]["status"], "healthy")
        self.assertEqual(rows["bridge_reverse"]["status"], "unavailable")
        self.assertIn("11155111", rows["bridge_reverse"]["detail"])
        reverse[0]["result"] = hex(11155111)
        reverse[2]["result"] = "0x"
        self.poll(NOW+120)
        rows = self.checks(NOW+120)
        self.assertEqual(rows["bridge_reverse"]["status"], "unavailable")
        self.assertIn("USDC unknown", rows["bridge_reverse"]["detail"])

    def test_old_or_regressed_outbound_head_withholds_flags_and_preserves_the_observation(self):
        reverse = self.responses[ops.SEPOLIA[1]]
        reverse[1]["result"]["timestamp"] = hex(NOW - 900)
        reverse[2]["result"] = "0x" + "0"*63 + "1"
        self.write_report(observed_at=NOW-ops.REPORT_TTL-1, bridge="healthy", validators="healthy")
        self.poll()
        row = self.checks()["bridge_reverse"]
        self.assertEqual((row["status"], row["head"], row["observed_at"]), ("stale", 100, NOW))
        self.assertIn("15m old", row["detail"])
        self.assertIn("unknown", row["detail"])
        self.assertNotIn("paused", row["detail"])
        self.assertIn("Outbound pause settings unavailable", ops.state(self.path, now=NOW)["summary"])
        with patch.object(ops.time, "time", return_value=NOW):
            reply = ops.answer(self.path, "Is the outbound Sepolia bridge stalled?")
        self.assertIn("Tanenbaum to Sepolia", reply)
        self.assertNotIn("Sepolia to Tanenbaum", reply)
        self.assertNotIn("USDC unpaused", reply)
        self.assertNotIn("\n\nLast check at ", reply)
        reverse[1]["result"] = {"number": "0x63", "timestamp": hex(NOW + 60)}
        self.poll(NOW + 60)
        regressed = self.checks(NOW + 60)["bridge_reverse"]
        self.assertIn("height fell by 1", regressed["detail"])
        self.assertEqual(ops.signal_status("bridge_reverse", regressed), "unavailable")
        expired = self.checks(NOW + 60 + ops.STALE_AFTER + 1)["bridge_reverse"]
        self.assertIsNone(expired["head"])
        self.assertEqual(ops.signal_status("bridge_reverse", expired), "stale")

    def test_operator_report_expires_from_its_own_timestamp(self):
        self.write_report(observed_at=NOW-250, bridge="paused", validators="down",
                          sequencer="healthy", servers="unknown")
        self.poll()
        rows = self.checks()
        self.assertEqual(rows["bridge"]["status"], "warning")
        self.assertIn("paused", rows["bridge"]["detail"])
        self.assertEqual(rows["validators"]["observed_at"], NOW-250)
        self.assertEqual(rows["sequencer"]["status"], "healthy")
        self.assertEqual(rows["servers"]["status"], "unavailable")
        self.assertEqual(self.checks(NOW+51)["sequencer"]["status"], "stale")
        self.poll(NOW+60)
        self.assertEqual(self.checks(NOW+60)["sequencer"]["status"], "stale")
        history = self.checks(NOW+60)["bridge"]["history"]
        self.assertEqual([h["at"] for h in history], [NOW, NOW+60])
        self.assertEqual([h["observed_at"] for h in history], [NOW-250, NOW-250])
        self.assertEqual(self.checks(NOW+60)["nevm_rpc"]["status"], "healthy")

    def test_report_age_boundary_cannot_be_refreshed_by_rereading_or_touching_file(self):
        self.write_report(observed_at=NOW-ops.REPORT_TTL, sequencer="healthy")
        self.poll()
        self.assertEqual(self.checks()["sequencer"]["status"], "healthy")
        self.report.touch()
        self.assertEqual(self.checks(NOW+1)["sequencer"]["status"], "stale")
        self.poll(NOW+60)
        self.assertEqual(self.checks(NOW+60)["sequencer"]["status"], "stale")
        self.report.write_text('{"chain_id":57057,"observed_at":1,"observed_at":%d,"servers":"healthy"}' % NOW)
        self.assertEqual(ops._operator(self.path, NOW)["servers"]["status"], "unavailable")

    def test_watcher_input_is_strict_local_and_never_echoed(self):
        invalid = [{"chain_id": 57}, {"observed_at": NOW+1}, {"observed_at": True},
                   {"operator": "private-text"}, {"bridge": "private-text"}]
        for n, overrides in enumerate(invalid):
            with self.subTest(n=n):
                self.write_report(**{"bridge": "healthy", **overrides})
                item = ops._operator(self.path, NOW)
                self.assertEqual(item["bridge"]["status"], "unavailable")
                self.assertNotIn("private-text", json.dumps(item))
        self.write_report(bridge="healthy")
        target = self.report.rename(self.report.with_suffix(".other"))
        self.report.symlink_to(target)
        self.assertEqual(ops._operator(self.path, NOW)["bridge"]["status"], "unavailable")

    def test_stale_views_recovery_history_and_retention(self):
        self.poll()
        expired = ops.state(self.path, now=NOW+ops.STALE_AFTER+1)
        self.assertEqual({"stale"}, {row["status"] for row in expired["checks"]})
        self.assertIn("unknown", expired["summary"])
        self.genesis[1]["result"]["number"] = "0x67"
        self.poll(NOW+240)
        self.assertIsNone(self.checks(NOW+240)["zksys_head"]["delta"])
        for n in range(1, 14):
            self.poll(NOW+240+n*60)
        rows = self.checks(NOW+240+13*60)
        self.assertEqual(len(rows["zksys_head"]["history"]), ops.HISTORY)
        self.poll(NOW+ops.KEEP+1800)
        self.assertEqual(len(self.checks(NOW+ops.KEEP+1800)["core_node"]["history"]), 1)

    def test_rate_limit_and_isolated_retry(self):
        attempts = []
        def read(host, calls):
            if host == "rpc.syscoin.org":
                attempts.append(host)
                if len(attempts) == 1:
                    self.assertFalse(ops.poll(self.swarm, now=NOW+1))
                raise TimeoutError("private-text")
            return self.lookup(host, calls)
        with patch.object(ops, "_request", side_effect=read) as req, patch.object(ops.time, "sleep"):
            self.assertTrue(ops.poll(self.swarm, now=NOW))
            self.assertFalse(ops.poll(self.swarm, now=NOW+59))
            self.assertEqual(req.call_count, 9)
            self.assertEqual(sum(call.args[0] == ops.SEPOLIA[1] for call in req.call_args_list), 1)
        rows = self.checks()
        self.assertEqual(rows["nevm_rpc"]["status"], "unavailable")
        self.assertEqual(rows["tanenbaum_rpc"]["status"], "healthy")
        self.assertNotIn("private-text", json.dumps(rows))

    def test_http_requests_are_bounded_fixed_and_read_only(self):
        with patch.object(ops, "HTTPSConnection") as factory:
            with self.assertRaises(ops._Unavailable):
                ops._request("other.example", [("eth_chainId", [])])
            factory.assert_not_called()
            client = factory.return_value
            response = client.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps(self.genesis).encode()
            ops._public("zksys_rpc", {}, NOW)
            factory.assert_called_once_with("rpc-zk.tanenbaum.io", timeout=4)
            method, path, raw, headers = client.request.call_args.args
            self.assertEqual((method, path), ("POST", "/"))
            self.assertNotIn("Authorization", headers)
            self.assertEqual([(entry["method"],entry["params"]) for entry in json.loads(raw)],
                             [("eth_chainId", []), ("eth_getBlockByNumber", ["latest", False]),
                              ("eth_syncing", []), ("eth_getBlockByNumber", ["finalized", False])])
            response.read.assert_called_once_with(ops.MAX_REPLY+1)
            response.status = 302
            failed = ops._public("testnet", {}, NOW)
            self.assertEqual(client.request.call_args.args, ("GET", "/api/v2"))
            self.assertEqual(client.request.call_count, 2)
            self.assertEqual(failed["testnet_node"]["status"], "unavailable")
            ops._public("zksys_explorer", {}, NOW)
            self.assertEqual(client.request.call_args.args, ("GET", ops.EXPLORER_PATH))
            for key, routes in ops.ROUTE_READS.items():
                ops._public(key, {}, NOW)
                reads = json.loads(client.request.call_args.args[2])
                self.assertEqual([r["method"] for r in reads], [
                    "eth_chainId", "eth_getBlockByNumber", "eth_call", "eth_call",
                    "eth_getBlockByNumber", "eth_call", "eth_call"])
                for offset, tag in ((1, "latest"), (4, "finalized")):
                    self.assertEqual(reads[offset]["params"], [tag, False])
                    self.assertEqual([r["params"] for r in reads[offset+1:offset+3]], [
                        [{"to": address, "data": "0x5c975abb"}, tag] for address in routes.values()])

    def test_manager_operations_reads_only_and_does_not_claim_private_service_health(self):
        self.poll()
        with patch.object(ops.time, "time", return_value=NOW), patch.object(ops, "_request") as request:
            for text in ("Explain how a sequencer works", "Create a video on network status",
                         "How do bridge validators work?", "What about it?", "Research the latest zkSYS design",
                         "latest zkSYS releases?", "what's happening in sys and zkSYS?", "latest Syscoin roadmap?",
                         "What's happening in Syscoin?", "How are the upstream PRs doing?",
                         "What is the current Syscoin network capacity?", "What is the current zkSYS throughput?"):
                self.assertIsNone(ops.answer(self.path, text))
            self.assertIn("production unconfirmed", ops.answer(self.path, "Is zkSYS sequencing?"))
            self.assertIn("No operator report", ops.answer(self.path, "Are bridge validators down?"))
            self.assertIn("Chain 57", ops.answer(self.path, "How are the RPCs?"))
            self.assertIn("only", ops.answer(self.path, "Is zkSYS mainnet healthy?"))
            self.assertLess(len(ops.answer(self.path, "Show network health")), 1200)
            testnet = ops.answer(self.path, "Show testnet health")
            self.assertIn("Blockbook", testnet)
            self.assertNotIn("mainnet", testnet)
            request.assert_not_called()
