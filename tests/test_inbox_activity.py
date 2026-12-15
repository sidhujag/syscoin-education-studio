"""Synthetic review-command archives and fresh private intake, without a provider."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import attention, community, manager, manager_admin, operations, triage


def event(ident, *, repo="syscoin/syscoin", user="reader", pr=14, text="@codex review"):
    when = 1_798_000_000 + ident
    feed = community.Feed("github:" + repo + ":discussion", "github", repo, "issues/comments",
                          repo + " discussion", 1800)
    return community._github_entry(feed, {
        "id": ident, "created_at": community._iso(when), "body": text,
        "user": {"type": "User", "login": user},
        "html_url": f"https://github.com/{repo}/pull/{pr}#issuecomment-{ident}",
    }, when)


def seed_archive(path):
    """153 immutable legacy receipts across four repositories and 61 PRs."""
    attention.init(path)
    with triage._connection(path) as db, db:
        ident = 0
        for repo, size, pulls in zip(community.REPOS, (78, 64, 10, 1), (32, 23, 5, 1)):
            for index in range(size):
                ident += 1
                entry = event(ident, repo=repo, pr=index % pulls + 1)
                db.execute("""INSERT INTO owner_attention
                    (id,event_key,title,body,origin,speaker,speaker_role,source_ids,refs,mode,
                     status,category,reason,receipt,unread,created_at,updated_at,code_state)
                    VALUES (:id,:event_key,:title,:body,:origin,:speaker,:speaker_role,'[]',:refs,:mode,
                     'open','owner_question','Original reason',:receipt,1,:id,:id,'complete')""",
                    {**entry, "id": ident, "refs": json.dumps(entry["refs"]),
                     "receipt": json.dumps({"method": "codex", "input_tokens": ident, "output_tokens": 5})})
                db.execute("INSERT INTO attention_changes(item_id,created_at) VALUES(?,?)", (ident, ident))


class InboxActivity(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path, catalog={}, model_available=lambda: False)
        self.resolve = self.enterContext(patch("studio.code_refs.resolve", return_value={}))

    def page(self, view="open", **query):
        return attention.inbox_page(self.path, {"view": [view], **{k: [str(v)] for k, v in query.items()}})

    def stored(self):
        with triage._connection(self.path) as db:
            return [list(map(tuple, db.execute(f"SELECT * FROM {table} ORDER BY id")))
                    for table in ("owner_attention", "owner_actions", "attention_changes", "private_triage")]

    def test_legacy_projection_counts_and_every_receipt_survive_restart(self):
        seed_archive(self.path)
        for n in range(11):
            ident = attention.enqueue(self.path, event_key=f"decision-{n}", title="Private question",
                                      body=f"Owner decision number {n}", require_owner=True)
            if n < 2:
                attention.act(self.path, ident, "acknowledge", note="Keep my note.")
        before = self.stored()
        self.assertEqual(attention.inbox_overview(self.path), {"open": 11, "unread": 9, "activity": 153})
        self.assertEqual(attention.summary(self.path), {"open": 11, "unread": 9, "revision": 164})
        self.assertEqual(manager_admin._inbox_counts(self.path), {"open": 11, "unread": 9})
        snapshot = manager._inbox_snapshot(self.path, items=True)
        self.assertEqual((snapshot["open"], snapshot["unread"]), (11, 9))
        self.assertTrue(all(entry["id"] > 153 for entry in snapshot["items"]))
        self.assertIn("(activity)", manager._inbox_reply(self.path, "Show inbox item #7")["text"])
        self.assertEqual(self.page()["page"]["total"], 11)
        groups = self.page("activity")
        self.assertEqual(groups["page"]["total"], 4)
        self.assertEqual(groups["page"]["counts"]["all"], 164)
        self.assertEqual(groups["page"]["counts"]["activity"], 153)
        self.assertEqual([row["review_activity"]["count"] for row in groups["items"]], [1, 10, 64, 78])
        observed = []
        for group in groups["items"]:
            args = {"history": group["id"]}
            self.assertNotIn("body", group)
            self.assertNotIn("receipt", group)
            for start in range(0, group["review_activity"]["count"], attention.INBOX_LIMIT):
                page = self.page("activity", offset=start, **args)
                args["snapshot"] = page["page"]["snapshot"]
                observed.extend(i["id"] for i in page["items"])
        self.assertEqual(sorted(observed), list(range(1, 154)))
        self.assertEqual(self.page("activity", q="syscoin/syscoin#32")["items"][0]["review_activity"]["count"], 2)
        self.assertEqual(self.page(selected=2)["page"]["view"], "all")
        attention.init(self.path)
        row = attention.get_item(self.path, 2)
        self.assertEqual(row["status"], "activity")
        self.assertEqual(row["review_activity"]["original"], {
            "status": "open", "unread": True, "category": "owner_question", "reason": "Original reason"})
        self.assertEqual(row["receipt"], {"method": "codex", "input_tokens": 2, "output_tokens": 5})
        self.assertEqual(attention.peek(self.path, 2)["receipt"], row["receipt"])
        self.assertEqual(before, self.stored())

    def test_exact_new_and_pending_commands_cost_nothing_and_never_wake(self):
        self.swarm.model_available = lambda: self.fail("Unexpected model check")
        first = attention.enqueue(self.path, **event(1))
        self.assertEqual(first, attention.enqueue(self.path, **event(1)))
        second = attention.enqueue(self.path, **event(2))
        with triage._connection(self.path) as db, db:
            db.execute("""UPDATE owner_attention SET status='pending',code_state='pending',reason=NULL,
                        receipt='{}' WHERE id=?""", (second,))
        self.assertTrue(attention.process_one(self.swarm))
        self.assertFalse(attention.process_one(self.swarm))
        self.resolve.assert_not_called()
        self.assertEqual(attention.summary(self.path), {"open": 0, "unread": 0, "revision": 0})
        for ident in (first, second):
            row = attention.get_item(self.path, ident)
            self.assertEqual(row["receipt"], {"method": "github_review_request", "input_tokens": 0, "output_tokens": 0})
            self.assertEqual(row["status"], "activity")
            self.assertEqual(row["refs"][0], event(ident)["refs"][0])
            self.assertNotIn("original", row["review_activity"])

    def test_extra_words_and_changed_content_are_new_actionable_events(self):
        first = attention.enqueue(self.path, **event(1))
        reply = event(1, text="@codex review\nPlease explain the new behavior.")
        changed = attention.enqueue(self.path, **reply)
        self.assertNotEqual(first, changed)
        self.assertTrue(attention.process_one(self.swarm))
        self.assertEqual(attention.summary(self.path), {"open": 1, "unread": 1, "revision": 1})
        attention.act(self.path, changed, "resolve")
        self.assertEqual(attention.enqueue(self.path, **reply), changed)
        another = attention.enqueue(self.path, **event(2, text="@codex review\nPlease explain the new behavior."))
        self.assertTrue(attention.process_one(self.swarm))
        self.assertEqual([item["id"] for item in self.page()["items"]], [another])
        self.assertEqual(attention.summary(self.path), {"open": 1, "unread": 1, "revision": 2})
        self.assertEqual(self.page("activity")["page"]["counts"]["activity"], 1)

    def test_interrupted_command_expires_without_wake_or_inventing_a_receipt(self):
        self.swarm.model_available = lambda: self.fail("Unexpected model check")
        ident = attention.enqueue(self.path, **event(1))
        with triage._connection(self.path) as db, db:
            db.execute("""UPDATE owner_attention SET status='processing',token='legacy',deadline=200,
                          code_state='pending',receipt='{}',reason=NULL WHERE id=?""", (ident,))
        with patch("studio.attention.time.time", return_value=199) as clock:
            before = self.stored()
            attention.process_one(self.swarm)
            self.assertEqual(self.stored(), before)
            clock.return_value = 200
            attention.process_one(self.swarm)
            attention.process_one(self.swarm)
        self.assertEqual(attention.summary(self.path), {"open": 0, "unread": 0, "revision": 0})
        self.resolve.assert_not_called()
        with triage._connection(self.path) as db:
            row = db.execute("SELECT status,token,deadline,receipt FROM owner_attention WHERE id=?", (ident,)).fetchone()
            self.assertEqual(tuple(row), ("activity", None, 0, "{}"))
        real = attention.enqueue(self.path, **event(2, text="@codex review\nPlease explain the change."))
        with triage._connection(self.path) as db, db:
            db.execute("UPDATE owner_attention SET status='processing',token='old',deadline=200 WHERE id=?", (real,))
        attention.process_one(self.swarm)
        self.assertEqual(attention.summary(self.path), {"open": 1, "unread": 1, "revision": 1})
        self.assertEqual(attention.get_item(self.path, real)["status"], "open")
        self.resolve.assert_called_once()

    def test_unfinished_legacy_metadata_never_calls_or_blocks_real_followup(self):
        seed_archive(self.path)
        with triage._connection(self.path) as db, db:
            db.execute("UPDATE owner_attention SET code_state='pending' WHERE id=1")
            db.execute("""UPDATE owner_attention SET code_state='processing',
                          code_deadline=200,code_token='old' WHERE id=2""")
        before = self.stored()
        self.assertFalse(attention.process_one(self.swarm))
        self.resolve.assert_not_called()
        self.assertEqual(before, self.stored())
        new = event(700, text="Please clarify this revision before release.")
        attention.enqueue(self.path, **new, require_owner=True)
        self.assertTrue(attention.process_one(self.swarm))
        self.resolve.assert_called_once()
        self.assertIn(new["refs"][0], self.resolve.call_args.kwargs["links"])
        self.assertFalse(attention.process_one(self.swarm))
        self.assertEqual(attention.get_item(self.path, 1)["receipt"]["input_tokens"], 1)

    def test_resemblance_or_shared_title_never_overrides_owner_or_triage(self):
        for ident, overrides in enumerate((
            {"origin": "operator"}, {"speaker": "@other"}, {"speaker_role": "claimed_expert"},
            {"title": "Another discussion"}, {"refs": []}, {"refs": event(99)["refs"]},
            {"event_key": "community:github:unverified"}, {"run_id": "a"*32},
            {"source_ids": ["auxpow-core"]}, {"require_owner": True}, {"category": "personal_voice"},
            {"category": "security"}, {"category": "release_authority"}, {"body": "@codex review"},
        ), 1):
            with self.subTest(ident=ident):
                row = {**event(ident), **overrides}
                ident = attention.enqueue(self.path, **row)
                self.assertNotIn("review_activity", attention.get_item(self.path, ident))
        issue = event(90)
        issue["refs"] = [issue["refs"][0].replace("/pull/", "/issues/"), issue["refs"][1]]
        attention.enqueue(self.path, **issue)
        self.assertEqual(self.page("activity")["page"]["total"], 0)
        self.assertEqual(len(self.page()["items"]), 15)
        self.assertEqual(len(triage.list_items(self.path)), 1)

    def test_history_is_scoped_by_author_repository_mode_and_has_snapshot_guards(self):
        seed_archive(self.path)
        attention.enqueue(self.path, **event(320, user="other"))
        attention.enqueue(self.path, **{**event(321), "mode": "demo"})
        self.assertEqual(self.page("activity")["page"]["total"], 6)
        self.assertEqual(self.page("activity", history=1)["page"]["total"], 78)
        self.assertEqual(self.page("activity", history=155)["page"]["total"], 1)
        self.assertIn("sample review", attention.get_item(self.path, 155)["reason"])
        previous = self.page("activity", history=1)["page"]["snapshot"]
        attention.enqueue(self.path, **event(322))
        with self.assertRaises(attention.InboxChanged):
            self.page("activity", history=1, offset=36, snapshot=previous)
        for view, history in (("open", 1), ("activity", 0), ("activity", ""), ("activity", "abc")):
            with self.assertRaises(ValueError):
                self.page(view, history=history)

    def test_promoting_a_single_item_preserves_its_history_and_other_owner_choices(self):
        seed_archive(self.path)
        previous = self.page("activity", history=1)["page"]["snapshot"]
        attention.act(self.path, 1, "open_activity", note="Keep this one open.")
        attention.act(self.path, 2, "acknowledge")
        attention.act(self.path, 3, "resolve")
        attention.act(self.path, 4, "security")
        for ident in (1, 2, 3, 4):
            with self.assertRaisesRegex(ValueError, "moved out"):
                attention.act(self.path, ident, "open_activity")
        with self.assertRaises(attention.InboxChanged):
            self.page("activity", history=1, snapshot=previous)
        self.assertIsNone(self.page("activity", history=1)["page"]["history"])
        self.assertEqual(attention.summary(self.path), {"open": 3, "unread": 2, "revision": 155})
        self.assertEqual(attention.inbox_overview(self.path)["activity"], 149)
        self.assertEqual(attention.get_item(self.path, 1)["actions"][0]["note"], "Keep this one open.")
        self.assertEqual(attention.get_item(self.path, 2)["status"], "acknowledged")
        self.assertEqual(attention.get_item(self.path, 3)["status"], "resolved")
        self.assertIsNotNone(attention.get_item(self.path, 4)["triage_id"])
        self.assertEqual(attention.get_item(self.path, 5)["status"], "activity")

    def test_read_only_counts_and_direct_holds_never_create_or_mutate_an_inbox(self):
        self.assertEqual(attention.inbox_overview(self.path), {"open": 0, "unread": 0, "activity": 0})
        self.assertEqual(attention.held_runs(self.path), set())
        self.assertFalse(triage._file(self.path).exists())
        rid, other = "1"*32, "2"*32
        triage.flag(self.path, "Private observation", "Needs a maintainer decision.", origin=other)
        self.assertEqual(attention.held_runs(self.path), {other})
        self.assertEqual(attention.inbox_overview(self.path)["open"], 0)
        ident = attention.enqueue(self.path, event_key="hold", title="Owner needed", body="Check the wording.",
                                  run_id=rid, category="personal_voice")
        before = self.stored()
        with patch.object(triage, "_connection", side_effect=AssertionError("Opened as a writer")):
            self.assertEqual(attention.held_runs(self.path), {rid, other})
            self.assertEqual(attention.inbox_overview(self.path)["open"], 0)
        self.assertEqual(before, self.stored())
        attention.act(self.path, ident, "acknowledge")
        self.assertEqual(attention.held_runs(self.path), {rid, other})
        attention.act(self.path, ident, "resolve")
        self.assertEqual(attention.held_runs(self.path), {other})

    def test_manager_filters_before_limit_and_explicit_ids_still_open_resolved_entries(self):
        ident = attention.enqueue(self.path, event_key="network:123:core_node", title="Monitor alert",
                                  body="Private reading", origin="system", require_owner=True)
        attention.act(self.path, ident, "acknowledge")
        for n in range(8):
            other = attention.enqueue(self.path, event_key=f"item:{n}", title=f"Newer item {n}",
                                      body="Private notes", require_owner=True)
            attention.act(self.path, other, "resolve")
        before = self.stored()
        answer = manager._inbox_reply(self.path, "Show me my open inbox items")["text"]
        self.assertIn(f"#{ident} Monitor alert (acknowledged)", answer)
        self.assertNotIn("Newer item", answer)
        self.assertNotIn("Private reading", answer)
        self.assertIn("Monitor alert", manager._inbox_reply(self.path, "Show me my inbox")["text"])
        self.assertNotIn("Monitor alert", manager._inbox_reply(self.path, "List unread inbox items")["text"])
        self.assertIn("Newer item 7", manager._inbox_reply(self.path, f"Open my inbox item #{other}")["text"])
        self.assertEqual(before, self.stored())

    def test_legacy_pause_notice_requires_matching_monitor_keys_and_reports(self):
        inbound = "Sepolia to Tanenbaum pause flags"
        outbound = "Tanenbaum to Sepolia pause flags"
        stamp = "2026-01-01 10:11 UTC. Three distinct readings need a look.\n"
        body = stamp + inbound + " — USDC paused · tSYS paused · latest block 999"
        def report(index, keys, message, **options):
            record = dict(event_key=f"network:{index}:{keys}", title="Review " + inbound, body=message,
                          speaker="Network monitor", origin="system", mode="openai", require_owner=True)
            return attention.enqueue(self.path, **{**record, **options})

        ident = report(1, "bridge_routes", body)
        attention.act(self.path, ident, "acknowledge", note="Checked the earlier report.")
        pair = report(2, "bridge_reverse,bridge_routes", body + "\n" + outbound + " — Reading unavailable."
                      "\nSee Network & development for the latest readings.", title="Review 2 network checks")
        before = self.stored()
        alert = attention.get_item(self.path, ident)
        self.assertEqual((alert["status"], alert["unread"], alert["body"]), ("acknowledged", False, body))
        self.assertIn(operations.BRIDGE_DEPLOYMENT, alert["network_notice"])
        self.assertIn("historical", attention.peek(self.path, pair)["network_notice"])
        self.assertIn("historical", manager._inbox_reply(self.path, "Show me my open inbox items")["text"])
        self.assertIn("historical", manager._inbox_reply(self.path, f"Read inbox item #{ident}")["text"])
        self.assertEqual(before, self.stored())
        current = stamp + operations.CHECKS["bridge_routes"][0] + " — USDC paused · tSYS paused"
        controls = [
            report(3, operations.sample_id("bridge_routes"), current),
            report(4, "bridge_routes", current),
            report(5, "bridge_routes", body, origin="operator"),
            report(6, "bridge_routes", body, mode="demo"),
            report(7, "bridge_reverse", body),
            report(8, "core_node", body),
            report(9, "bridge_routes", body, speaker="A reader"),
            report(10, "bridge_routes", "Historical? " + body),
        ]
        for key in controls:
            self.assertNotIn("network_notice", attention.get_item(self.path, key))
