"""Private reminders use a synthetic clock and isolated SQLite transactions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import codex_runner, org_agenda as agenda, org_brain, org_runtime, org_store as store, organization


NOW = 1_800_000_000


def decision(action="new", key=0, title="", minutes=0, repeat=0):
    return {"action": action, "id": key, "title": title, "minutes": minutes, "repeat_minutes": repeat}


class AgendaTests(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect", "subprocess.Popen", "studio.codex_runner.request"):
            self.enterContext(patch(name, side_effect=AssertionError("No external actions")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "local.sqlite"
        store.init(self.path, NOW)
        self.swarm = SimpleNamespace(db_path=self.path, model_provider="codex", models={"worker": "fixture"}, catalog={})
        self.actor = {"id": "engineering"}

    def test_schema_is_strict_and_normal_revisits_are_backward_compatible(self):
        schema = agenda.schema()
        item = decision(title="Compare two examples", minutes=90)
        for value in (42, item, decision("complete", 8)):
            self.assertTrue(codex_runner._matches(value, schema))
        for value in (False, 3.5, {}, {**item, "to": "marketing"}, {**item, "action": "send"}):
            self.assertFalse(codex_runner._matches(value, schema))
        with store.database(self.path, write=True) as db:
            for delay, minutes in ((-1, 10), (45, 45), (99999, 10080)):
                self.assertEqual(agenda.apply(db, self.actor, NOW, delay), NOW + minutes * 60)
            self.assertEqual(agenda.describe(db, self.actor["id"], NOW), [])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)

    def test_mail_rollback_restart_and_move_keep_other_promises(self):
        first, second = NOW + 3600, NOW + 7200
        with store.database(self.path, write=True) as db:
            self.assertEqual(agenda.apply(db, self.actor, NOW, decision(title="First", minutes=60)), first)
            self.assertEqual(agenda.apply(db, self.actor, NOW, decision(title="Second", minutes=120)), first)
            # An unrelated visit can request an earlier turn but cannot postpone the first item.
            self.assertEqual(agenda.apply(db, self.actor, NOW + 60, 10), NOW + 660)
            self.assertEqual(agenda.apply(db, self.actor, NOW + 60, 600), first)
            saved = agenda.describe(db, self.actor["id"], NOW)
            key = saved[0]["id"]
        with self.assertRaises(RuntimeError), store.database(self.path, write=True) as db:
            agenda.apply(db, self.actor, NOW + 100, decision("clear", key))
            raise RuntimeError("Interrupted before the turn committed")
        store.init(self.path, NOW + 101)
        with store.database(self.path, write=True) as db:
            self.assertEqual(agenda.describe(db, self.actor["id"], NOW + 101), saved)
            moved = decision("move", key, minutes=180)
            self.assertEqual(agenda.apply(db, self.actor, NOW + 120, moved), second)
            old, new = agenda.describe(db, self.actor["id"], second)
            self.assertTrue(old["due"])
            self.assertEqual((new["id"], new["title"], new["due_at"]), (key, "First", NOW + 120 + 10800))
            self.assertEqual(agenda.apply(db, self.actor, second, decision("complete", old["id"])), new["due_at"])
            self.assertEqual(agenda.describe(db, self.actor["id"], second), [new])

    def test_ignored_overdue_items_stay_visible_without_a_busy_loop(self):
        with store.database(self.path, write=True) as db:
            due = agenda.apply(db, self.actor, NOW, decision(title="Inspect the result", minutes=10))
            late = NOW + 20 * store.DAY
            self.assertEqual(agenda.apply(db, self.actor, late, 90), late + 5400)
            self.assertEqual(agenda.apply(db, self.actor, late, decision(title="Another", minutes=15)), late + 900)
            old, other = agenda.describe(db, self.actor["id"], late)
            self.assertEqual((old["due_at"], old["due"], other["due"]), (due, True, False))
            self.assertEqual(agenda.apply(db, self.actor, late, decision("clear", other["id"])), late + 3600)
            self.assertEqual(agenda.describe(db, self.actor["id"], late), [old])

    def test_deadlines_crossed_during_a_turn_are_offered_exactly_once(self):
        with store.database(self.path, write=True) as db:
            agenda.apply(db, self.actor, NOW, decision(title="First sample", minutes=10))
            agenda.apply(db, self.actor, NOW, decision(title="Second sample", minutes=12))
            # Mail 15 seconds before the first deadline takes 30 seconds to answer.
            before = agenda.describe(db, self.actor["id"], NOW + 585)
            self.assertEqual(agenda.apply(db, self.actor, NOW + 615, 480, observed=before), NOW + 615)
            # The second sample comes due while the first one is processed.
            first = agenda.describe(db, self.actor["id"], NOW + 620)
            done = decision("complete", first[0]["id"])
            self.assertEqual(agenda.apply(db, self.actor, NOW + 721, done, observed=first), NOW + 721)
            second = agenda.describe(db, self.actor["id"], NOW + 726)
            self.assertEqual([row["title"] for row in second if row["due"]], ["Second sample"])
            self.assertEqual(agenda.apply(db, self.actor, NOW + 726, 60, observed=second), NOW + 4326)

    def test_first_late_completion_coalesces_imminent_slot_but_keeps_short_cadence(self):
        with store.database(self.path, write=True) as db:
            agenda.apply(db, self.actor, NOW, decision(title="Check samples", minutes=10, repeat=10))
            observed = agenda.describe(db, self.actor["id"], NOW + 1199)
            done = decision("complete", observed[0]["id"])
            self.assertEqual(agenda.apply(db, self.actor, NOW + 1199, done, observed=observed), NOW + 1800)
            # A stale response cannot complete the next occurrence, which shares the same ID.
            with self.assertRaises(ValueError):
                agenda.apply(db, self.actor, NOW + 1200, done, observed=observed)
            self.assertEqual(agenda.apply(db, self.actor, NOW + 1810, done), NOW + 2400)

    def test_repeating_plan_skips_missed_occurrences_and_can_be_cancelled(self):
        with store.database(self.path, write=True) as db:
            due = agenda.apply(db, self.actor, NOW, decision(title="Compare samples", minutes=30, repeat=60))
            item, = agenda.describe(db, self.actor["id"], NOW)
            finish = decision("complete", item["id"])
            self.assertEqual(agenda.apply(db, self.actor, due + 12, finish), due + 3600)
            boundary = due + 365 * store.DAY
            # Coalesce years of missed turns, even when the clock returns one second before a slot.
            self.assertEqual(agenda.apply(db, self.actor, boundary - 1, finish), boundary + 3600)
            current, = agenda.describe(db, self.actor["id"], boundary)
            self.assertEqual((current["due_at"], current["repeat_minutes"]), (boundary + 3600, 60))
            self.assertFalse(current["due"])
            agenda.apply(db, self.actor, boundary, decision("clear", item["id"]))
            self.assertFalse(agenda.describe(db, self.actor["id"], boundary))

    def test_only_the_active_holder_can_change_a_current_reminder(self):
        with store.database(self.path, write=True) as db:
            task = decision(title="A private question", minutes=30)
            agenda.apply(db, self.actor, NOW, task)
            old, = agenda.describe(db, self.actor["id"], NOW)
            other = {"id": "marketing"}
            self.assertEqual(agenda.describe(db, other["id"], NOW), [])
            for action in ("move", "complete", "clear"):
                with self.assertRaises(ValueError):
                    agenda.apply(db, other, NOW, decision(action, old["id"], minutes=20))
            agenda.apply(db, self.actor, NOW, decision("clear", old["id"]))
            agenda.apply(db, self.actor, NOW, task)
            current, = agenda.describe(db, self.actor["id"], NOW)
            self.assertNotEqual(old["id"], current["id"])
            with self.assertRaises(ValueError):
                agenda.apply(db, self.actor, NOW, decision("complete", old["id"]))
            db.execute("UPDATE org_members SET active=0, retired_at=? WHERE id=?", (NOW, self.actor["id"]))
            with self.assertRaises(ValueError):
                agenda.apply(db, self.actor, NOW, decision("clear", current["id"]))
            self.assertEqual(agenda.describe(db, self.actor["id"], NOW), [current])

    def test_invalid_entries_never_replace_or_evict_an_existing_plan(self):
        with store.database(self.path, write=True) as db:
            first = decision(title="Compare labels", minutes=30)
            for bad in (True, {"id": 1}, {**first, "member_id": "other"}, {**first, "id": 2},
                        {**first, "repeat_minutes": 2}, {**first, "minutes": True}, {**first, "minutes": 0},
                        {**first, "title": " "}, {**first, "title": "api_key=" + "x" * 32}):
                with self.assertRaises(ValueError):
                    agenda.apply(db, self.actor, NOW, bad)
            for i in range(agenda.LIMIT):
                agenda.apply(db, self.actor, NOW, {**first, "title": f"Note {i}"})
            saved = agenda.describe(db, self.actor["id"], NOW)
            with self.assertRaises(ValueError):
                agenda.apply(db, self.actor, NOW, first)
            self.assertEqual(agenda.describe(db, self.actor["id"], NOW), saved)

    def test_pass_clears_only_the_reader_and_reactivation_starts_fresh(self):
        with store.database(self.path, write=True) as db:
            key = db.execute("SELECT id FROM org_members WHERE sector='community' AND rank='staff' LIMIT 1").fetchone()[0]
            reader = {"id": key}
            task = decision(title="Which example is easier to read?", minutes=25, repeat=120)
            agenda.apply(db, self.actor, NOW, task)
            agenda.apply(db, reader, NOW, task)
            with self.assertRaises(ValueError):
                agenda.apply(db, reader, NOW, {**task, "title": "Follow the marketing campaign"})
            self.assertEqual(agenda.apply(db, reader, NOW, task, passed=True), agenda.STOPPED)
            self.assertEqual(agenda.describe(db, key, NOW), [])
            self.assertEqual(len(agenda.describe(db, self.actor["id"], NOW)), 1)
            # The caller authorizes a later turn after a new direct invitation.
            later = NOW + store.DAY
            self.assertEqual(agenda.apply(db, reader, later, 45), later + 2700)
            self.assertEqual(agenda.apply(db, reader, later, task), later + 1500)
            self.assertEqual(len(agenda.describe(db, key, later)), 1)

    def test_private_context_for_staff_manager_reader_and_owner_detail(self):
        with store.database(self.path, write=True) as db:
            staff = db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='engineering'").fetchone()[0]
            reader = db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='community'").fetchone()[0]
            plans = {staff: "Compare the sample counters", reader: "Which label is clearer?",
                     self.actor["id"]: "Check the trial schedule"}
            for key, title in plans.items():
                agenda.apply(db, {"id": key}, NOW, decision(title=title, minutes=60))
            for key, title in plans.items():
                context, spec, instructions = org_brain.prepare(db, store.member(db, key), {}, NOW)
                self.assertIn(agenda.INSTRUCTIONS, instructions)
                self.assertEqual(spec["properties"]["revisit_minutes"], agenda.schema())
                self.assertEqual([row["title"] for row in context["agenda"]], [title])
                for other in set(plans.values()) - {title}:
                    self.assertNotIn(other, json.dumps(context))
        view = organization.read(self.swarm, "member", {"id": staff}, now=NOW)
        self.assertEqual([row["title"] for row in view["agenda"]], [plans[staff]])
        self.assertNotIn(plans[staff], json.dumps(organization.read(self.swarm, now=NOW)))

    def test_scheduled_reader_wakes_after_early_mail_then_passes(self):
        from tests.test_org_readers import answer
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            db.execute("UPDATE org_minds SET next_at=?,review_at=0", (NOW + store.DAY,))
            reader = db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='community'").fetchone()[0]
            store.event(db, NOW, "owner", "message", "First example", "Which text is clearer?", peer=reader, notify=True)
        seen = []
        responses = iter([answer(revisit_minutes=decision(title="Compare examples", minutes=30, repeat=60)),
                          answer(revisit_minutes=360), answer("passed")])

        def provider(name, model, context, spec, instructions, *, before_send, **kwargs):
            before_send()
            seen.append(context["agenda"])
            return next(responses), (12, 6)

        with patch.object(codex_runner, "request", side_effect=provider):
            self.assertTrue(org_runtime.process_one(self.swarm, clock=lambda: NOW))
            store.init(self.path, NOW + 1)
            with store.database(self.path, write=True) as db:
                store.event(db, NOW + 60, "owner", "message", "Another idea", "What about this version?",
                            peer=reader, notify=True)
            self.assertTrue(org_runtime.process_one(self.swarm, clock=lambda: NOW + 60))
            with store.database(self.path) as db:
                self.assertEqual(store.member(db, reader)["next_at"], NOW + 1800)
            self.assertTrue(org_runtime.process_one(self.swarm, clock=lambda: NOW + 1800))
            self.assertFalse(org_runtime.process_one(self.swarm, clock=lambda: NOW + 5400))
        self.assertEqual(seen[0], [])
        self.assertFalse(seen[1][0]["due"])
        self.assertTrue(seen[2][0]["due"])
        with store.database(self.path) as db:
            self.assertEqual(store.member(db, reader)["next_at"], agenda.STOPPED)
            self.assertEqual(agenda.describe(db, reader, NOW + 5400), [])
