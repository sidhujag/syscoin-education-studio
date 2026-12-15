"""Offline checks of claim scope, including previously reviewed and held copy."""
import json
import unittest
from unittest.mock import patch

from studio import channel_profiles, investigation, manager, operations, outreach
from tests import test_outreach as fixtures


class RolloutTests(unittest.TestCase):
    def setUp(self):
        self.packet = {
            "sources": [{"id": "pull-core-9", "status": "Public PR · merged",
                         "url": "https://github.com/syscoin/syscoin/pull/9"}],
            "evidence": [{"id": "E1", "source_id": "pull-core-9", "quote": "Change merged."}]}

    def piece(self, body):
        return outreach._piece("x", dict(fixtures.draft("x"), body=body), self.packet, 1)

    def test_merge_does_not_establish_activation(self):
        for body in ("Syscoin mainnet now uses the new formatting.",
                     "This patch is already running on Syscoin mainnet.",
                     "Production now enforces the new policy.",
                     "This change is now live.",
                     "A merge cannot prove activation, but the change is live on mainnet.",
                     "The merge cannot prove activation and mainnet now uses the patch.",
                     "Mainnet now applies the new rules. A merge alone cannot prove deployment."):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "deployment"):
                self.piece(body)
        for body in ("A merged pull request does not mean the change is live on mainnet.",
                     "This merge alone cannot prove that mainnet uses the new formatting.",
                     "We don't yet know whether the change is live on mainnet.",
                     "The change is not yet active on mainnet. Check the deployment record."):
            with self.subTest(body=body):
                self.piece(body)

    def test_deployment_support_must_be_in_the_unit_that_makes_the_claim(self):
        self.packet["sources"].append({"id": "network-status", "status": "deployment status",
                                       "url": "https://docs.syscoin.org/docs/intro/status"})
        self.packet["evidence"].append({"id": "E2", "source_id": "network-status",
                                        "quote": "Syscoin mainnet now uses the new formatting."})
        copy = fixtures.draft("instagram")
        copy["evidence_ids"].append("E2")
        slide = copy["slides"][1]
        slide["title"] = "Mainnet now uses the new formatting"
        with self.assertRaisesRegex(ValueError, "deployment"):
            outreach._piece("instagram", copy, self.packet, 1)
        slide["evidence_ids"].append("E2")
        outreach._piece("instagram", copy, self.packet, 1)
        for quote in ("This patch is deployed on testnet.", "This patch is not active on mainnet."):
            self.packet["evidence"][1]["quote"] = quote
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError, "deployment"):
                outreach._piece("instagram", copy, self.packet, 1)


class ReadingTests(unittest.TestCase):
    seed = fixtures.OutreachTests.seed
    submit = fixtures.OutreachTests.submit
    current = fixtures.OutreachTests.current
    update = fixtures.OutreachTests.update
    settle = fixtures.OutreachTests.settle
    present = "Inbound testnet USDC is currently paused. Check the public flag again."

    def setUp(self):
        self.now = 1_797_300_037
        self.enterContext(patch("time.time", side_effect=lambda: self.now))
        self.enterContext(patch.dict("os.environ", {"STUDIO_MONITOR": "1"}))
        fixtures.OutreachTests.setUp(self)
        operations.init(self.path)
        self.sample()
        key = "observation-bridge-routes"
        source = investigation.scope_sources(self.path, "Why is the inbound bridge paused?", {})[key]
        self.day = source["status"].split(" · ")[1].split()[0]
        self.answer["sources"] = [{k: source[k] for k in ("id", "title", "url", "status", "source_pin")}]
        self.answer["evidence"][0].update(source_id=key, quote=source["summary"])
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET catalog=?, result=? WHERE id=?",
                       (json.dumps({key: source}), json.dumps(self.answer), self.run))
        self.body = self.present

    def sample(self, flag="paused", block=9900, latency=19):
        # The other route stays paused so recovery need not change the aggregate status.
        detail = (f"USDC {flag} · tSYS paused · latest block {block:,} · "
                  f"finalized reading agrees at block {block - 1:,} · {latency} ms from this host")
        with self.swarm._connection(write=True) as db:
            db.execute("""INSERT INTO operations_samples(check_id,at,observed_at,status,detail,head)
                          VALUES(?,?,?,'warning',?,?)""",
                       (operations.sample_id("bridge_routes"), self.now, self.now, detail, block))

    def infer(self, name, *args, **kwargs):
        draft, usage = fixtures.OutreachTests.infer(self, name, *args, **kwargs)
        if name == "outreach_draft":
            draft["body"] = self.body
        return draft, usage

    def review(self):
        key = self.submit()
        self.settle()
        self.assertEqual(self.current()["status"], "review", self.current()["error"])
        return key

    def test_recovery_while_on_hold_cannot_restore_approved_copy(self):
        def approved():
            return next(p["approved"] for p in channel_profiles.state(self.swarm)["profiles"] if p["channel"] == "x")

        key = self.review()
        self.update(key, "approve", channel="x", revision=1)
        self.assertEqual(self.current()["status"], "approved")
        self.assertEqual(approved(), 1)
        with patch.object(outreach.editorial, "_held", return_value=True):
            self.assertEqual(self.current()["error"], "")
            self.now += 60
            self.sample("unpaused", 9904)
        card = outreach.state(self.swarm, set_id=key)["campaigns"][0]
        self.assertEqual(card["status"], "blocked")
        self.assertEqual(approved(), 0)
        self.assertRegex(card["error"], "observation")
        self.assertNotIn(self.present, json.dumps(card))
        with self.assertRaisesRegex(ValueError, "observation"):
            self.submit()
        with self.swarm._connection() as db:
            self.assertFalse(manager._draft_set_reply(db, self.path, key)["links"])
            row = db.execute("SELECT id,run_id,version FROM outreach_campaigns WHERE id=?", (key,)).fetchone()
            self.assertFalse(outreach._fresh(db, self.path, row))

    def test_expiry_uses_original_second_even_if_new_samples_agree(self):
        key = self.review()
        self.now += 60
        self.sample(block=9901, latency=50)
        self.now += operations.STALE_AFTER - 60
        self.assertEqual(self.current()["status"], "review")
        self.now += 1
        self.assertEqual(self.current()["status"], "blocked")
        self.assertEqual(outreach.state(self.swarm, self.run)["runs"][0]["outreach_status"], "")
        with self.swarm._connection() as db:
            self.assertEqual(outreach.counts(db, "[]"), {"active": 0, "review": 0})
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)

    def test_disabling_observations_or_return_to_the_original_flag_does_not_grant_approval(self):
        key = self.review()
        with patch.dict("os.environ", {"STUDIO_MONITOR": "0"}):
            self.assertEqual(self.current()["status"], "blocked")
        self.now += 60
        self.sample("unpaused", 9904)
        self.now += 60
        self.sample("paused", 9907)
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)
        self.assertEqual(self.current()["status"], "blocked")

    def test_dated_history_survives_expiry_and_does_not_authorize_a_current_edit(self):
        self.body = f"On {self.day}, the inbound USDC flag was paused."
        key = self.review()
        self.now += 3600
        self.sample("unpaused", 9910)
        self.update(key, "approve", channel="x", revision=1)
        for addition in (self.present, "The bridge is paused.", f"USDC is paused since {self.day}."):
            with self.subTest(addition=addition), self.assertRaisesRegex(ValueError, "observation"):
                self.update(key, "edit", channel="x", revision=1,
                            **dict(fixtures.draft("x"), body=self.body + " " + addition))
        self.assertEqual(self.current()["pieces"][0]["body"], self.body)

    def test_a_quoted_block_identifies_a_historical_reading(self):
        self.now += 3600
        self.body = "At block 9,900, the inbound USDC flag was paused."
        key = self.review()
        with self.assertRaisesRegex(ValueError, "observation"):
            self.update(key, "edit", channel="x", revision=1,
                        **dict(fixtures.draft("x"), body=self.body.replace("9,900", "9,999")))

    def test_recovery_during_generation_discards_response_before_review(self):
        def recover(*args, **kwargs):
            self.now += 60
            self.sample("unpaused", 9904)
            return self.infer(*args, **kwargs)

        self.submit()
        self.swarm._request.side_effect = recover
        self.settle()
        card = self.current()
        self.assertEqual(card["status"], "failed")
        self.assertEqual(card["calls"], 1)
        self.assertEqual(card["pieces"], [])
        self.assertIn("observation", card["error"])
