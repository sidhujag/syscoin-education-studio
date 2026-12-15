"""One-shot standup replies with scripted calls, synthetic clocks and a local SQLite fixture."""
from datetime import datetime
import json
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from studio import organization, org_knowledge, org_room, org_runtime, org_store as store
from tests import test_org_runtime as scripted


ACTOR = "auxpow"
READER = "spanish-glossary"
QUESTION = "Which label is unclear?"
ANSWER = "The amber label needs a date."


class StandupTests(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.request.side_effect = self.provider
        self.enterContext(patch("studio.org_transcribe.available", return_value=False))
        speech = self.enterContext(patch("studio.org_voice.speak", side_effect=AssertionError("No playback")))
        self.addCleanup(speech.assert_not_called)
        self.serial = 0
        self.act("stop")

    def provider(self, name, model, context, spec, instructions, *, before_send, **options):
        self.assertEqual((name, model), ("organization_reply", "gpt-6.3-astra"))
        expected = {"type": "string"}
        if context["you"]["id"] == "coordinator":
            expected = {"anyOf": [expected, {"type": "object", "required": ["text","language"],
                        "additionalProperties": False, "properties": {"text":{"type":"string"},
                        "language":{"type":"string","enum":["en-US","es-ES","es-419"]}}}]}
        self.assertEqual(spec, {"type": "object", "required": ["answer"], "additionalProperties": False,
                                "properties": {"answer": expected}})
        self.assertIn(options["effort"], ("low", "medium", "high", "xhigh"))
        if self.f.before:
            self.f.before()
        before_send()
        self.f.sent.append(context)
        if self.f.during:
            self.f.during()
        return self.f.answer or {"answer": ANSWER}, scripted.USAGE

    def version(self):
        return self.f.one("SELECT version FROM org_control")[0]

    def act(self, action, **options):
        self.serial += 1
        data = {"action": action, "request_id": f"one-question-{self.serial}", "version": self.version(), **options}
        return organization.act(self.f.swarm, data, now=self.f.now)

    def ask(self, member=ACTOR, text=QUESTION, **options):
        return self.act("ask", member_id=member, body=text, **options)["item_id"]

    def room(self):
        return organization.read(self.f.swarm, "room", now=self.f.now)

    def stage(self, item):
        return organization.read(self.f.swarm, "stage", {"item": str(item)}, now=self.f.now)

    def test_aster_replays_her_selected_dialect_after_restart_without_spoken_metadata(self):
        item = self.ask("coordinator", "Repite la frase en español de España.")
        line = "El plazo vence el viernes."
        self.assertTrue(self.f.tick(answer={"text":line,"language":"es-ES"}))
        self.f.restart()
        self.assertEqual(self.stage(item)["answer"],line)
        self.assertEqual(self.stage(item)["language"],"es-ES")
        with patch("studio.org_voice.speak",return_value=b"offline") as speak:
            self.assertEqual(organization.read(self.f.swarm,"voice",{"item":str(item)},now=self.f.now),b"offline")
            speak.assert_called_once_with("coordinator",line,language="es-ES")
        self.assertNotIn("es-ES",self.room()["items"][0]["answer"])

    def test_stopped_reply_has_no_background_actions_or_inbox_acknowledgement(self):
        f = self.f
        queued = f.ask(ACTOR, "Private unopened workshop message")
        f.update("UPDATE org_minds SET next_at=?,focus='Check the diagram' WHERE id=?", f.now + 999, ACTOR)
        before = tuple(f.one("SELECT * FROM org_control"))
        item = self.ask()
        with self.assertRaises(ValueError):
            self.stage(item)
        f.restart()
        self.assertTrue(f.tick())
        self.assertFalse(f.tick(after=3600))
        self.assertEqual(self.stage(item)["answer"], ANSWER)
        row, = self.room()["items"]
        self.assertEqual((row["member_id"], row["status"], row["answer"]), (ACTOR, "answered", ANSWER))
        self.assertTrue(row["voice"])
        ctx, = f.sent
        self.assertEqual(ctx["messages"], [{"sender": "owner", "body": QUESTION}])
        self.assertNotIn("Private unopened", json.dumps(ctx))
        for key in ("charter", "direction", "team", "overview"):
            self.assertNotIn(key, ctx)
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?", queued)[0], 1)
        self.assertEqual(tuple(f.one("SELECT * FROM org_control")), before)
        self.assertEqual(tuple(f.one("SELECT next_at,focus,turns FROM org_minds WHERE id=?", ACTOR)),
                         (scripted.NOW + 999, "Check the diagram", 1))
        for table in ("org_work", "org_notes", "org_projects", "org_agenda", "org_reactions", "org_traits"):
            self.assertFalse(f.rows(f"SELECT 1 FROM {table}"))
        self.assertNotIn(ANSWER, json.dumps(organization.read(f.swarm, now=f.now)))
        self.assertEqual(f.usage()["calls"], 1)

    def test_enabled_scheduler_delivers_the_separate_inbox_only_on_an_ordinary_turn(self):
        f = self.f
        self.act("start")
        queued = f.ask("coordinator", "Review the caption workshop.")
        self.ask("coordinator")
        self.assertTrue(f.tick())
        self.assertTrue(self.room()["enabled"])
        self.assertNotIn("caption workshop", json.dumps(f.sent[-1]))
        f.request.side_effect = f.provider
        self.assertTrue(f.tick(after=5))
        self.assertIn(queued, [message["id"] for message in f.sent[-1]["messages"]])
        self.assertNotIn(ANSWER, json.dumps(f.sent[-1]))
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?", queued)[0], 0)
        self.assertEqual(f.usage()["calls"], 2)

    def test_owner_retries_stale_versions_and_only_one_pending_question(self):
        original = dict(request_id="same-question", version=self.version())
        item = self.ask(**original)
        self.assertFalse(self.room()["can_ask"])
        self.assertTrue(self.room()["reason"])
        self.assertEqual(self.ask(**original), item)
        for action, fields in (("ask", dict(member_id="marketing", body="Any changes?")),
                               ("ask", dict(member_id=ACTOR, body="Different", **original)),
                               ("cancel_ask", dict(item_id=item + 1)), ("start", {}), ("configure", {})):
            with self.assertRaises(store.Conflict):
                self.act(action, **fields)
        self.act("stop")
        self.assertEqual(self.room()["items"][0]["status"], "cancelled")
        with self.assertRaises(store.Conflict):
            self.ask(version=original["version"])
        self.assertEqual(self.ask(**original), item)
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()

    def test_exact_cancel_survives_unrelated_staffing_change_and_restart(self):
        version = self.version()
        item = self.ask(request_id="first")
        self.assertEqual(self.room()["items"][0]["request_id"], "first")
        with store.database(self.f.path,write=True) as db:
            store.hire(db,self.f.now,store.member(db,"protocol"),"staff",role="Protocol editor",owner=True)
        self.f.restart()
        self.assertGreater(self.version(),version)
        self.act("cancel_ask",item_id=item,version=version)
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()
        second = self.ask(request_id="second")
        with self.assertRaises(store.Conflict):
            self.act("cancel_ask",item_id=item,version=version)
        self.assertTrue(self.f.tick())
        self.assertNotIn("request_id",self.stage(second))
        self.assertEqual(self.f.usage()["calls"],1)

    def test_expiry_without_switching_providers_for_a_pending_reply(self):
        self.ask()
        self.f.swarm.model_provider = "api"
        self.assertFalse(self.f.tick(after=org_room.MAX_QUEUE+1))
        self.assertEqual(self.room()["items"][0]["status"],"cancelled")
        self.f.request.assert_not_called()
        self.assertEqual(self.f.usage()["calls"],0)
        self.act("configure",budget=3)

    def test_cancelled_unspent_reservation_clears_limit_after_restart(self):
        f = self.f
        self.act("configure",budget=1)
        self.ask()
        def busy(*args,before_send,**kwargs):
            before_send()
            self.act("stop")
            self.act("start")
            self.assertFalse(f.process())
            self.assertIn("Daily limit",f.one("SELECT issue FROM org_control")[0])
            raise scripted.StepError("No call was made",unspent=True)
        f.request.side_effect = busy
        self.assertTrue(f.tick())
        f.restart()
        self.assertEqual(f.usage()["calls"],0)
        self.assertEqual(f.one("SELECT issue FROM org_control")[0],"")
        self.assertEqual(self.room()["items"][0]["status"],"cancelled")
        self.act("stop")

    def test_cancel_before_send_costs_nothing_and_stale_cancel_cannot_reach_successor(self):
        item = self.ask()
        self.assertTrue(self.f.tick(before=lambda: self.act("cancel_ask", item_id=item)))
        self.assertEqual(self.f.usage()["calls"], 0)
        self.assertFalse(self.f.sent)
        second = self.ask()
        with self.assertRaises(store.Conflict):
            self.act("cancel_ask", item_id=item)
        self.assertTrue(self.f.tick())
        self.assertEqual(self.stage(second)["answer"], ANSWER)
        with self.assertRaises(ValueError):
            self.stage(item)

    def test_cancel_during_reply_discards_text_and_accounts_for_exactly_one_call(self):
        f = self.f
        item = self.ask()
        self.assertTrue(f.tick(during=lambda: self.act("cancel_ask", item_id=item)))
        f.restart()
        self.assertFalse(f.tick(after=org_runtime.LEASE))
        row, = self.room()["items"]
        self.assertEqual((row["status"], row["answer"]), ("cancelled", ""))
        key, status = f.one("SELECT id,status FROM org_turns")
        self.assertEqual(status, "interrupted")
        with store.database(f.path, write=True) as db:
            org_runtime._receipt(db, key, f.now, (999, 999), "completed")
        usage = f.usage()
        self.assertEqual((usage["calls"], usage["input_tokens"], usage["output_tokens"]), (1, *scripted.USAGE))
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='standup'"))

    def test_replaced_note_cancels_stale_reply_and_only_counts_a_started_call(self):
        f = self.f
        note = self.act("remember", member_id=ACTOR, scope="personal", kind="note",
                        title="Workshop label", body="The workshop label is amber.", source="Owner")["note_id"]
        for phase, color, calls in (("before", "blue", 0), ("during", "green", 1)):
            with self.subTest(phase=phase):
                previous = note
                def replace():
                    nonlocal note
                    with store.database(f.path, write=True) as db:
                        note = org_knowledge.supersede(db, previous, title="Workshop label",
                            body=f"The workshop label is {color}.", source="Owner", now=f.now)
                item = self.ask(text="What color is the workshop label?")
                self.assertTrue(f.tick(after=5, **{phase:replace}))
                row = f.one("SELECT status,answer FROM org_questions WHERE id=?", item)
                self.assertEqual(tuple(row), ("cancelled", ""))
                self.assertEqual((len(f.sent), f.usage()["calls"]), (calls, calls))
                self.assertFalse(f.rows("SELECT 1 FROM org_recalled WHERE family='note' AND ref=?", previous))
        f.restart()
        item = self.ask(text="What color is the workshop label?")
        self.assertTrue(f.tick(after=5, answer="Green."))
        self.assertIn("green", str(f.sent[-1]["memory"]))
        self.assertEqual(self.stage(item)["answer"], "Green.")

    def test_retirement_during_answer_cancels_only_the_old_members_question(self):
        f = self.f
        answered = self.ask()
        self.assertTrue(f.tick())
        interrupted = self.ask(text="A second question")
        successor = []

        def replace():
            result = self.act("retire", member_id=ACTOR, replace=True, body="The work has changed.")
            successor.append(result["member_id"])

        self.assertTrue(f.tick(during=replace))
        f.restart()
        self.assertEqual(self.stage(answered)["answer"], ANSWER)
        with self.assertRaises(ValueError):
            self.stage(interrupted)
        self.assertEqual(f.usage()["calls"], 2)
        self.ask(successor[0])
        self.assertTrue(f.tick())
        self.assertEqual(f.sent[-1]["earlier"], [])

    def test_provider_errors_have_no_retries_no_error_text_and_no_background_backoff(self):
        f = self.f
        before = tuple(f.one("SELECT * FROM org_control"))
        for unspent in (True, False):
            def fail():
                raise scripted.StepError("Private provider detail", unspent=unspent, wait=12,
                                         usage=None if unspent else scripted.USAGE)

            self.ask()
            self.assertTrue(f.tick(during=fail))
            f.restart()
            self.assertFalse(f.tick(after=300))
            row = self.room()["items"][0]
            self.assertEqual(row["status"], "cancelled")
            self.assertNotIn("Private provider detail", json.dumps(row))
        self.assertEqual((f.usage()["calls"], f.request.call_count), (1, 2))
        self.assertEqual(tuple(f.one("SELECT * FROM org_control")), before)

    def test_invalid_model_action_cannot_delegate_or_replace_the_answer(self):
        self.ask()
        with self.assertLogs(org_runtime.LOG, "WARNING"):
            self.f.tick(answer=ANSWER, messages=[scripted.mail("protocol")], read="activity")
        row, = self.room()["items"]
        self.assertEqual((row["status"], row["answer"]), ("cancelled", ""))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind IN ('handoff','reading','standup')"))
        self.assertEqual(self.f.usage()["calls"], 1)

    def test_studio_queue_expires_unclaimed_question_without_charging(self):
        f = self.f
        with patch.object(f.swarm, "model_configured", return_value=True):
            run = f.swarm.create_run("Compare two mining examples", 2, "openai")
        self.ask()
        self.assertFalse(f.tick(after=org_room.MAX_QUEUE - 1))
        self.assertEqual(self.room()["items"][0]["status"], "pending")
        f.restart()
        self.assertFalse(f.tick(after=1))
        self.assertEqual(self.room()["items"][0]["status"], "cancelled")
        f.update("UPDATE runs SET status='cancelled' WHERE id=?", run)
        self.assertFalse(f.tick())
        f.request.assert_not_called()
        self.assertFalse(f.rows("SELECT 1 FROM org_turns"))

    def test_expired_reply_cannot_publish_when_a_late_receipt_arrives(self):
        f = self.f
        self.ask()

        def expire():
            f.now += org_runtime.LEASE
            f.restart()
            self.assertFalse(f.process())

        self.assertTrue(f.tick(during=expire))
        self.assertEqual(f.one("SELECT status FROM org_turns")[0], "expired")
        self.assertEqual(self.room()["items"][0]["status"], "cancelled")
        self.assertEqual((f.usage()["calls"], f.usage()["awaiting"]), (1, 0))

    def test_provider_and_rolling_capacity_apply_even_when_stopped(self):
        f = self.f
        f.swarm.model_provider = "api"
        with self.assertRaises(store.Conflict):
            self.ask()
        f.swarm.model_provider = "codex"
        self.act("configure", budget=1)
        self.ask()
        f.tick()
        f.restart()
        f.now += store.DAY - 1
        self.assertFalse(self.room()["can_ask"])
        with self.assertRaises(store.Conflict):
            self.ask("engineering")
        f.now += 1
        self.assertTrue(self.room()["can_ask"])
        self.ask("engineering")
        self.assertTrue(f.tick())
        self.assertEqual(f.usage()["calls"], 1)

    def test_capacity_is_rechecked_before_send_if_allowance_changes_during_preparation(self):
        f = self.f
        self.act("configure", budget=2)
        self.ask()
        self.assertTrue(f.tick())
        self.ask()
        self.assertTrue(f.tick(before=lambda: f.update("UPDATE org_control SET budget=1")))
        self.assertEqual(self.room()["items"][0]["status"], "cancelled")
        self.assertEqual((len(f.sent), f.usage()["calls"]), (1, 1))

    def test_followups_are_scoped_to_three_completed_replies_from_the_same_member(self):
        f = self.f
        for i in range(4):
            self.ask(text=f"Question {i}")
            self.assertTrue(f.tick(answer=f"Example {i}."))
        self.act("cancel_ask", item_id=self.ask(text="Unfinished"))
        self.ask("coordinator")
        f.tick(answer="Coordinator detail.")
        manager = f.sent[-1]
        self.assertIn("team", manager)
        self.assertIn("overview", manager)
        self.assertEqual(manager["earlier"], [])
        f.restart()
        self.ask(text="Which one?")
        f.tick()
        ctx = f.sent[-1]
        self.assertEqual([m["question"] for m in ctx["earlier"]], ["Question 3", "Question 2", "Question 1"])
        self.assertNotIn("Coordinator detail.", json.dumps(ctx))

    def test_simulated_reader_sees_no_manager_direction_or_unopened_mail(self):
        f = self.f
        f.update("UPDATE org_control SET goal='Hidden organization objective'")
        f.update("UPDATE org_minds SET focus='Promote a marketing campaign.' WHERE id=?", READER)
        queued = f.ask(READER, "Hidden previous request")
        self.ask(READER)
        self.assertTrue(f.tick())
        ctx, = f.sent
        self.assertTrue(ctx["simulation"])
        self.assertEqual(ctx["you"]["id"], READER)
        for marker in ("Hidden", "marketing campaign", "charter", "direction", "projects", "overview"):
            self.assertNotIn(marker, json.dumps(ctx))
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?", queued)[0], 1)
        self.assertFalse(f.rows("SELECT 1 FROM org_reactions"))

    def test_simulated_testimony_cannot_become_a_playable_answer(self):
        item = self.ask(READER)
        with self.assertLogs(org_runtime.LOG, "WARNING"):
            self.f.tick(answer="As a real user I recommend buying Syscoin.")
        self.assertEqual(self.room()["items"][0]["status"], "cancelled")
        with self.assertRaises(ValueError):
            self.stage(item)

    def test_weekday_meeting_keeps_vancouver_wall_time_after_the_weekend(self):
        zone = ZoneInfo("America/Vancouver")
        for start, end in (((3, 6), (3, 9)), ((10, 30), (11, 2))):
            friday = int(datetime(2026, *start, 11, tzinfo=zone).timestamp())
            monday = int(datetime(2026, *end, 11, tzinfo=zone).timestamp())
            self.assertEqual(org_room.next_meeting(friday - 1), friday)
            self.assertEqual(org_room.next_meeting(friday), monday)
