"""No network, provider credentials, posts, people or real Studio data."""
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import audience, capabilities, media, postmill
from studio.__main__ import Studio


def channel(platform="reddit", account=1, **metrics):
    return {"platform": platform, "account": account, "metrics": metrics}


def observed(key, total, **extra):
    return {"metric": key, "total": total, "label": "@untrusted", **extra}


def provider_channel(platform, ident, *metrics):
    return {"integrationId": ident, "identifier": platform, "name": "@untrusted", "kpis": list(metrics)}


class AudienceReportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"POSTMILL_URL": "https://fixture.invalid",
                                                "POSTMILL_API_KEY": "fixture"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.api = self.enterContext(patch.object(postmill, "_request"))
        self.clock = self.enterContext(patch.object(postmill, "datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2025, 12, 8, 7, tzinfo=timezone.utc)
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.swarm = Studio(self.data, 1).swarm
        self.path = self.swarm.db_path
        self.file = self.data / "week.json"

    def capture(self, *channels):
        self.api.return_value = {"kpis": [observed("views", 99999)], "byChannel": list(channels)}
        capabilities.sync_audience(self.path)

    def report(self, *channels, start="2025-12-01", end="2025-12-07"):
        self.file.write_text(json.dumps({"from": start, "to": end, "channels": channels}))
        return audience.import_file(self.path, self.file)

    def rows(self):
        return audience.state(self.swarm)["channels"]

    def test_legacy_or_aggregate_only_data_never_becomes_a_weekly_channel(self):
        self.assertEqual(self.rows(), [])
        self.assertIn("No completed weekly", audience.answer(self.swarm, "Weekly readers on Reddit?"))
        self.api.assert_not_called()
        self.api.return_value = {"kpis": [], "byChannel": [
            provider_channel("x", "private-id", observed("unique_readers", 12))]}
        old = postmill.analytics()
        self.assertEqual((old["from"], old["to"]), ("2025-11-25", "2025-12-08"))
        with patch.object(postmill, "analytics", return_value=old):
            capabilities.sync_audience(self.path)
        self.assertEqual(self.rows(), [])
        self.capture()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.api.call_count, 2)

    def test_existing_call_captures_completed_week_and_prioritizes_late_reader_fields(self):
        # Include the exact seventh-position case as well as a long provider list.
        fields = [observed("replies", 19), observed("views", 80), observed("impressions", 7700),
                  observed("likes", 24), observed("reposts", 18), observed("followers", 710, previousTotal=711),
                  observed("returning_readers", 35, previousTotal=34, percentageChange=999)]
        for order in (fields, fields[5:]+fields[:5], [observed("untrusted", i) for i in range(12)]+fields):
            self.capture(provider_channel("twitter", "private-id", *order))
            rows = self.rows()
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]["platform"], rows[0]["source"], rows[0]["account"]), ("x", "Postmill", 1))
            metrics = {m["key"]: m for m in rows[0]["metrics"]}
            self.assertEqual(metrics["returning_readers"]["delta"], 1)
            self.assertEqual(metrics["followers"]["delta"], -1)
            note = capabilities.learning_state(self.path)["notes"][0]["body"]
            self.assertIn("Returning readers: 35", note)
            self.assertIn("Followers: 710", note)
            for secret in ("untrusted", "private-id", "fixture.invalid"):
                self.assertNotIn(secret, json.dumps(rows) + note)
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(parse_qs(urlsplit(self.api.call_args.args[0]).query),
                         {"from": ["2025-12-01"], "to": ["2025-12-07"], "compare": ["true"]})
        self.assertNotIn("99999", json.dumps(self.rows()))
        with closing(capabilities.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audience_weeks").fetchone()[0], 1)

    def test_read_only_scope_overrides_distribution_and_never_grants_a_route(self):
        self.capture(provider_channel("x", "studio-x", observed("followers", 711)),
                     provider_channel("reddit", "forum", observed("returning_readers", 35)))
        desk = "core-watch"
        drafts = self.data / "draft-routes.json"
        scopes = self.data / "audience-routes.json"
        def feedback():
            return capabilities.planning_context(self.path, "openai", "readers", persona_id=desk)["feedback"]
        scopes.write_text(json.dumps({desk: {"reddit": "forum"}}))
        self.assertIn("Returning readers: 35", feedback()[0]["note"])
        self.assertEqual(media._routes(drafts, desk), {})
        drafts.write_text(json.dumps({desk: {"x": "studio-x"}}))
        self.assertNotIn("Followers: 711", feedback()[0]["note"])
        for invalid in ("{", "{}", json.dumps({desk: {"x": {"account": "studio-x", "action": "publish"}}})):
            scopes.write_text(invalid)
            self.assertEqual(feedback(), [])
        self.assertEqual(media._routes(drafts, desk), {"x": "studio-x"})

    def test_only_exact_previous_week_of_same_account_and_source_can_supply_baseline(self):
        self.report(channel("x", 1, unique_readers={"total": 0}), channel("x", 2, unique_readers={"total": 15}))
        self.capture(provider_channel("x", "first", observed("unique_readers", 20)))
        self.report(channel("x", 1, unique_readers={"total": 111}), channel("x", 3, unique_readers={"total": 12}),
                    start="2025-12-07", end="2025-12-13")
        self.report(channel("x", 1, unique_readers={"total": 17}), channel("x", 2, unique_readers={"total": 16}),
                    channel("x", 3, unique_readers={"total": 99}), start="2025-12-08", end="2025-12-14")
        self.report(channel("x", 2, unique_readers={"total": 14}), start="2025-12-08", end="2025-12-14")
        values = {(c["source"], c["account"]): (c["metrics"][0]["total"], c["metrics"][0]["delta"])
                  for c in self.rows()}
        self.assertEqual(values, {("Owner import", 1): (17, 17), ("Owner import", 2): (14, -1),
                                  ("Owner import", 3): (99, None), ("Postmill", 1): (20, None)})
        self.assertIn("(+17 from 0)", audience.answer(self.swarm, "Unique readers on X?"))

    def test_provider_account_identity_survives_order_changes_and_service_switches(self):
        first = provider_channel("x", "private-a", observed("readers", 23))
        second = provider_channel("twitter", "private-b", observed("readers", 78))
        self.capture(second, first)
        self.clock.now.return_value = datetime(2025, 12, 15, tzinfo=timezone.utc)
        self.capture(first, second)
        with patch.dict(os.environ, {"POSTMILL_URL": "https://other.invalid"}):
            self.capture(first)
        self.assertEqual([(c["account"], c["metrics"][0]["previous"]) for c in self.rows()],
                         [(1, 23), (2, 78), (3, None)])

    def test_ambiguous_integrations_and_duplicate_measures_are_withheld(self):
        self.capture(provider_channel("twitter", "duplicate", observed("readers", 11)),
                     provider_channel("x", "duplicate", observed("readers", 22)),
                     provider_channel("reddit", "forum", observed("new_readers", 31),
                                      observed("newReaders", 32), observed("followers", 99)))
        self.assertEqual([c["platform"] for c in self.rows()], ["reddit"])
        self.assertEqual([m["key"] for m in self.rows()[0]["metrics"]], ["followers"])
        note = capabilities.learning_state(self.path)["notes"][0]["body"]
        self.assertNotIn("readers", note.lower())
        self.assertIn("Followers: 99", note)

    def test_no_reader_estimate_from_activity_or_labels_and_no_cross_channel_answer(self):
        self.capture(provider_channel("x", "private-id", observed("views", 320, label="Unique readers"),
                                      observed("followers", 17), observed("new_readers", 23.1),
                                      observed("returning_readers", -2), observed("private_key", 22)),
                     provider_channel("reddit", "forum", observed("uniqueReaders", 111, previousTotal=0)))
        answer = audience.answer(self.swarm, "Unique readers for each author on Twitter?")
        self.assertIn("unique readers unavailable", answer)
        self.assertIn("No per-author", answer)
        self.assertNotIn("Reddit", answer)
        self.assertNotIn("320", answer)
        self.assertIn("reader counts unavailable", audience.answer(self.swarm, "Readership on X?"))
        both = audience.answer(self.swarm, "How many unique readers on Reddit and Instagram?")
        self.assertIn("Instagram", both)
        self.assertIn("111 unique readers (+111 from 0)", both)
        self.assertIn("2025-12-01 to 2025-12-07", both)
        self.assertNotIn("X account", both)
        self.api.assert_called_once()

    def test_unknown_channels_mixed_scope_and_acquisitions_do_not_inherit_account_totals(self):
        self.report(channel("x", followers={"total": 215, "previous": 230}, subscribers={"total": 32}),
                    channel("reddit", followers={"total": 150, "previous": 145}))
        for question in ("How many followers did we gain on Discord?", "How many readers did Telegram have?",
                         "How many new readers did we attract on aMissingPlatform?"):
            answer = audience.answer(self.swarm, question)
            self.assertIn("No completed weekly measurements", answer)
            self.assertNotIn("account", answer)
        both = audience.answer(self.swarm, "How many followers did we gain on X and Discord?")
        self.assertIn("Discord", both)
        self.assertIn("new followers unavailable", both)
        self.assertIn("215 followers (net -15 from 230)", both)
        self.assertNotIn("Reddit", both)
        gain = audience.answer(self.swarm, "How many new followers did we gain on Reddit?")
        self.assertIn("new followers unavailable", gain)
        self.assertIn("150 followers (net +5 from 145)", gain)
        self.assertIn("new subscribers unavailable", audience.answer(self.swarm, "How many subscribers did we get on X?"))
        self.report(channel("reddit", followers={"total": 150, "previous": 145}, new_followers={"total": 14}))
        measured = audience.answer(self.swarm, "How many new followers did we gain on Reddit?")
        self.assertIn("14 new followers", measured)
        self.assertIn("net +5", measured)
        self.api.assert_not_called()

    def test_cli_round_trip_rejects_invalid_fields_without_partial_writes_or_echoing_private_text(self):
        form = {"from": "2025-12-01", "to": "2025-12-07", "channels": [channel(views={"total": 13})]}
        args = ["import", str(self.file), "--data", str(self.data)]
        self.file.write_text(json.dumps(form))
        with redirect_stdout(StringIO()):
            self.assertEqual(audience.main(args), 0)
        before = self.rows()
        self.assertEqual(before[0]["metrics"][0]["total"], 13)
        invalid = [json.dumps({**form, "channels": [channel("x", views={"total": 23}), item]})
                   for item in [channel("x", views={"total": 2}), channel(account=True, views={"total": 3}),
                                channel("private", views={"total": 2}), channel(private={"total": 9}),
                                channel(views={"total": 1, "label": "@private"}),
                                *(channel(views={"total": x}) for x in (True, 1.2, -1, 2**53, None))]]
        invalid.extend([json.dumps({**form, "to": "2025-12-14"}),
                        json.dumps({**form, "from": "2999-01-01", "to": "2999-01-07"}),
                        json.dumps(form).replace('"total": 13', '"total": 11, "total": 13'),
                        " " * 131073])
        for data in invalid:
            self.file.write_text(data)
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(audience.main(args), 1)
            self.assertNotIn("private", errors.getvalue())
            self.assertEqual(self.rows(), before)
        self.api.assert_not_called()
