"""Standup evidence on temporary SQLite with a scripted provider and no playback."""

import json
from unittest import TestCase

from studio import org_brain, org_projects, org_runtime, org_store as store
from tests import test_org_room as room


class StandupEvidence(TestCase):
    def setUp(self):
        self.room = room.StandupTests()
        self.addCleanup(self.room.doCleanups)
        self.room.setUp()
        self.f = self.room.f

    def project(self, title, *, status="active", actor="protocol", lead=room.ACTOR):
        with store.database(self.f.path, write=True) as db:
            return org_projects.apply(db, store.member(db, actor), self.f.now, dict(
                action="create", id=0, title=title, body="Review the disputed sample.",
                lead_id=lead, status=status))

    def update(self, key, body):
        # Use the same timestamp as creation. A second-resolution clock cannot identify the version.
        with store.database(self.f.path, write=True) as db:
            org_projects.apply(db, store.member(db, room.ACTOR), self.f.now, dict(
                action="update", id=key, title="", body=body, lead_id="", status=""))

    def replace_lead(self):
        self.room.act("retire", member_id=room.ACTOR, replace=True, body="Rotate responsibilities.")

    def test_named_project_includes_the_last_milestone_without_opening_mail(self):
        key = self.project("Sample check", status="blocked")
        self.update(key, "The second sample still needs an independent count.")
        for i in range(9):
            self.f.now += 1
            self.project(f"Later check {i}", status="paused")
        self.f.restart()
        for actor in ("protocol", room.ACTOR, "engineering"):
            self.room.ask(actor, f"What is the latest update on Project #{key}?")
            self.assertTrue(self.f.tick())
            project, = self.f.sent[-1]["projects"]
            self.assertEqual((project["id"], project["status"], project["updated_by"]),
                             (key, "blocked", room.ACTOR))
            self.assertEqual(project["last_update"], "The second sample still needs an independent count.")
            self.assertEqual(project["lead_name"], self.f.one(
                "SELECT name FROM org_members WHERE id=?", room.ACTOR)[0])
        self.assertEqual(self.f.one("SELECT sum(unread) FROM org_events WHERE peer_id=?", room.ACTOR)[0], 10)

    def test_explicit_reference_cannot_open_another_branch_or_substitute_a_local_card(self):
        key = self.project("Restricted sample")
        self.project("Separate request", actor="marketing", lead="design")
        self.room.ask("marketing", f"What happened on Project #{key}?")
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.sent[-1]["projects"], [])
        self.assertNotIn("Restricted sample", json.dumps(self.f.sent[-1]))
        self.room.ask(room.READER, f"What do you think of Project #{key}?")
        self.assertTrue(self.f.tick(answer="I would need more detail."))
        self.assertNotIn("projects", self.f.sent[-1])

    def test_reader_milestone_stays_simulated_after_the_invitation_returns_to_its_manager(self):
        manager = "community-spanish"
        key = self.project("Label options", actor=manager, lead=room.READER)
        with store.database(self.f.path, write=True) as db:
            reader = store.member(db, room.READER)
            org_projects.apply(db, reader, self.f.now, dict(action="update", id=key, title="",
                body="I might use the first option.", status="", lead_id=""))
            org_projects.decline(db, reader, self.f.now)
        self.room.ask(manager, f"What was the last update on Project #{key}?")
        self.assertTrue(self.f.tick())
        project, = self.f.sent[-1]["projects"]
        self.assertEqual((project["lead_id"], project["lead_simulated"]), (manager, False))
        self.assertEqual((project["updated_by"], project["last_update_simulated"]), (room.READER, True))

    def test_reassignment_before_send_costs_nothing_and_retry_names_successor(self):
        key = self.project("Sample check")
        question = f"Who leads Project #{key}?"
        first = self.room.ask("protocol", question)
        self.assertTrue(self.f.tick(before=self.replace_lead))
        self.assertEqual(self.f.sent, [])
        self.assertEqual(self.f.usage()["calls"], 0)
        with self.assertRaises(ValueError):
            self.room.stage(first)
        self.room.ask("protocol", question)
        self.assertTrue(self.f.tick())
        successor = self.f.one("SELECT lead_id FROM org_projects WHERE id=?", key)[0]
        self.assertNotEqual(successor, room.ACTOR)
        self.assertEqual(self.f.sent[-1]["projects"][0]["lead_id"], successor)

    def test_reassignment_in_flight_discards_stale_answer_and_retains_usage(self):
        key = self.project("Sample check")
        item = self.room.ask("protocol", f"Who leads Project #{key}?")
        self.assertTrue(self.f.tick(during=self.replace_lead, answer="The previous lead still leads."))
        self.f.restart()
        self.assertFalse(self.f.tick())
        with self.assertRaises(ValueError):
            self.room.stage(item)
        self.assertEqual(tuple(self.f.one("SELECT status,answer FROM org_questions")), ("cancelled", ""))
        self.assertEqual(tuple(self.f.one("SELECT status,charged,input_tokens,output_tokens FROM org_turns")),
                         ("interrupted", 1, *room.scripted.USAGE))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='standup'"))

    def test_same_second_update_only_invalidates_the_relevant_card(self):
        key = self.project("First sample")
        other = self.project("Second sample")
        question = f"What is the result of project #{key}?"
        first = self.room.ask("protocol", question)
        self.assertTrue(self.f.tick(before=lambda: self.update(other, "Separate correction.")))
        self.assertEqual(self.room.stage(first)["answer"], room.ANSWER)
        self.room.ask("protocol", question)
        self.assertTrue(self.f.tick(before=lambda: self.update(key, "The sample count changed.")))
        self.assertEqual(len(self.f.sent), 1)
        self.assertEqual(self.f.usage()["calls"], 1)
        self.assertEqual(self.room.room()["items"][0]["status"], "cancelled")

    def test_simulation_rejects_testimony_and_keeps_hypothetical_questions(self):
        for answer in ("I spoke with 12 real users yesterday.", "I interviewed twelve real users.",
                       "We’ve talked to several customers.", "I'm an actual user.",
                       "I’m a real customer and I use this wallet every day.", "I use this wallet daily."):
            with self.subTest(answer=answer):
                item = self.room.ask(room.READER)
                with self.assertLogs(org_runtime.LOG, "WARNING"):
                    self.assertTrue(self.f.tick(answer=answer))
                with self.assertRaises(ValueError):
                    self.room.stage(item)
        for answer in ("What if we spoke with twelve real users?", "I would ask for a worked example.",
                       "I might use this wallet every day if I had a clearer example.",
                       "We surveyed twelve simulated readers in this fictional example."):
            item = self.room.ask(room.READER)
            self.assertTrue(self.f.tick(answer=answer))
            self.assertEqual(self.room.stage(item)["answer"], answer)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_reactions"))

    def test_reader_history_retains_only_neutral_pairs(self):
        self.room.ask(room.READER, "Which label is clearer?")
        self.assertTrue(self.f.tick(answer="I might prefer the shorter label."))
        self.room.ask(room.READER, "Follow our marketing campaign.")
        self.assertTrue(self.f.tick(answer="I would need a worked example."))
        self.room.ask(room.READER, "Where would you start?")
        self.assertTrue(self.f.tick(answer="I would avoid the sales pitch."))
        self.f.restart()
        self.room.ask(room.READER, "What could be clearer?")
        self.assertTrue(self.f.tick(answer="I might ask for a date."))
        earlier, = self.f.sent[-1]["earlier"]
        self.assertEqual(earlier["question"], "Which label is clearer?")

    def test_repeated_questions_never_evict_ordinary_work(self):
        with store.database(self.f.path, write=True) as db:
            for i in range(6):
                store.event(db, self.f.now, room.ACTOR, "progress", "Compared samples", f"Result {i}")
        for _ in range(6):
            self.room.ask()
            self.assertTrue(self.f.tick())
        self.f.restart()
        with store.database(self.f.path) as db:
            ctx, _, _ = org_brain.prepare(db, store.member(db, room.ACTOR), {}, self.f.now)
        self.assertEqual([m["body"] for m in ctx["last_moves"]], [f"Result {i}" for i in range(5, 0, -1)])
        self.assertNotIn(room.ANSWER, json.dumps(ctx))
