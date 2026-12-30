"""Local progress in private signed owner prompts, using isolated synthetic workers."""
from tests.provide_fixture import current_question
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_memory, org_arrival_mail, org_arrivals
from studio.agent import Agent
from studio.agent_models import complete
from tests import test_agent_memory_mail as mail
from tests.test_agent_mail_context import decision
from tests.test_peer_placement import PROFILE


FIELD = "local_goal_progress"


@patch("studio.agent_models.complete", complete)
def finish(case, actor, text="The compiler output is coral quartz."):
    key = actor.goal("What is the private basalt result?", text=text)
    result = actor.run(goal=key, route="local:extractive")
    case.assertEqual(result["state"], "completed")
    return key


class Progress(TestCase):
    def setUp(self):
        self.w = mail.OwnerMemory()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()
        self.f, self.c, self.model = self.w.f, self.w.c, self.w.model
        self.a = self.c.actor

    def ask(self):
        self.w.ask("Where are things at?")
        self.model.return_value = mail.offer("I can check that.")
        self.w.wake()
        return self.w.packet().get("your_memory", {}).get(FIELD)

    def test_cold_summary_is_exact_and_does_not_copy_goals(self):
        completed = finish(self, self.a)
        held = self.a.goal("Hidden work instruction.")
        self.assertEqual(self.a.run(goal=held, route="local:extractive")["state"], "help")
        status = self.ask()
        self.assertEqual(status["counts"], {"completed":1,"help":1})
        self.assertEqual(status["latest"]["state"], "help")
        self.assertEqual(status["latest"]["phase"], "answer")
        self.assertEqual(status["latest"]["step"], 0)
        self.assertIsNone(status["latest"]["last_checkpoint"])
        self.a.provide(held, "Source-only canary X, with someone else's quote.", question_id=current_question(self.a, held))
        with patch("studio.agent_models.complete", complete):
            self.assertEqual(self.a.run(goal=held, route="local:extractive")["state"], "completed")
        status = self.ask()
        self.assertEqual(status["counts"], {"completed":2})
        with self.a.store() as db:
            at, created = db.execute("""SELECT c.recorded,g.created FROM checkpoints c
                JOIN goals g ON g.id=c.goal WHERE g.id=?""", (held,)).fetchone()
        self.assertEqual(status["latest"], dict(state="completed",phase="done",step=1,
                                                last_checkpoint=at,created=created))
        self.assertIn(self.w.secret, str(self.w.packet()))
        for private in (completed, held, "basalt", "coral quartz", "Hidden work", "canary X"):
            self.assertNotIn(private, str(self.model.call_args_list))
        self.assertNotIn(FIELD, str(self.w.p.sent))
        self.assertNotIn(FIELD, str(self.a.reflections()))
        self.assertEqual(self.model.call_count, 2)

    def test_empty_and_legacy_unbound_goals_have_no_summary(self):
        self.assertIsNone(self.ask())
        self.a.memory(enabled=False)
        finish(self, self.a)
        self.a.memory(enabled=True)
        self.assertIsNone(self.ask())

    def test_progress_without_optional_loop_table_is_read_only(self):
        finish(self,self.a)
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone())
            version=db.execute("PRAGMA schema_version").fetchone()[0]
            db.execute("PRAGMA query_only=ON")
            view=agent_memory.progress(db,agent_memory.owner(db))
            self.assertEqual(view["counts"],{"completed":1})
            self.assertEqual(set(view["latest"]),{"state","phase","step","created","last_checkpoint"})
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)

    def test_opt_out_suppresses_an_already_bound_goal(self):
        finish(self, self.a)
        self.a.memory(enabled=False)
        self.model.return_value = decision("answer","No personal context.")
        self.w.ask("What is next?")
        self.w.wake()
        self.assertNotIn(FIELD, str(self.model.call_args))

    def test_old_server_without_text_audience_signal_is_private_by_default(self):
        finish(self, self.a)
        with patch.object(org_arrival_mail, "_private_text", return_value=[]):
            self.assertIsNone(self.ask())
        self.assertEqual(self.ask()["counts"], {"completed":1})

    def test_shared_actor_name_does_not_join_distinct_encrypted_slots(self):
        other = Agent.create(self.f.fleet.slot("neighbour"), self.a.name)
        other.memory(enabled=True)
        finish(self, other)
        self.assertIsNone(self.ask())
        finish(self, self.a)
        with self.a.store() as db:
            self.assertEqual(agent_memory.progress(db,"owner:unrelated"), {})
        self.assertEqual(self.ask()["counts"], {"completed":1})

    def test_same_signer_and_owner_after_a_new_placement_start_fresh(self):
        p = self.w.p
        finish(self, self.a)
        self.assertEqual(self.ask()["counts"], {"completed":1})
        self.assertEqual(agent_arrival.call(self.a,"leave",{},p.exchange)["state"], "left")
        with p.db() as db:
            token = org_arrivals.invite(db, p.now, batch=p.batch)
        agent_arrival.join(self.a, token, dict(PROFILE, name=self.a.name), p.exchange)
        self.assertEqual(p.call(p.decision(operation="again"))["placed"], 1)
        self.f.member = agent_arrival.call(self.a,"status",{},p.exchange)["member"]
        self.assertIsNone(self.ask())

    def test_a_mail_turn_never_becomes_a_personal_goal(self):
        finish(self, self.a)
        self.f.group_question()
        self.model.return_value = decision("answer", "Only this group answer.")
        self.w.wake()
        self.assertNotIn(FIELD, str(self.model.call_args))
        agent_arrival_mail.post(self.w.p.agent, self.f.member, "Is the group free?",
                                self.w.p.exchange, operation="progress", needs_reply=True)
        self.w.wake()
        self.assertNotIn(FIELD, str(self.model.call_args))
        self.assertEqual(self.ask()["counts"], {"completed":1})

    def test_progress_cannot_enter_the_studio_worklog_query(self):
        finish(self, self.a)
        self.w.ask("Can you check the task list?")
        self.model.side_effect = [mail.offer("",action="worklog"),
                                  decision("answer","I checked the list.")]
        self.w.wake("ready")
        first = self.w.packet()["your_memory"][FIELD]
        self.w.wake()
        self.assertEqual(self.w.packet()["your_memory"][FIELD], first)
        self.assertNotIn(FIELD, str(self.w.p.sent))
        self.assertNotIn(FIELD, str(self.w.packet()["page"]))
        self.assertEqual(self.model.call_count, 2)

    def _history_lookup(self, existing):
        self.w.ask()
        self.model.return_value = mail.offer()
        self.w.wake()
        self.w.ask("Find the compiler decision.")
        self.model.side_effect = [mail.offer("Magnolia",action="history"),
                                  decision("answer","The target was Magnolia.")]
        self.w.wake("ready")
        first = self.w.packet()["your_memory"].get(FIELD)
        self.assertEqual(bool(first), existing)
        if not existing:
            finish(self, self.a)
        self.w.wake()
        self.assertEqual(self.w.packet()["your_memory"].get(FIELD), first)
        self.assertNotIn(FIELD, str(self.w.packet()["page"]))
        self.assertNotIn(FIELD, str(self.w.p.sent))

    def test_history_lookup_keeps_private_progress(self):
        finish(self, self.a)
        self._history_lookup(existing=True)

    def test_history_lookup_cannot_introduce_unoffered_progress(self):
        self._history_lookup(existing=False)

    def test_local_change_while_model_is_running_cannot_publish_or_become_an_insight(self):
        finish(self, self.a)
        self.w.ask("What have you completed?")
        def change(*args, **kwargs):
            self.a.goal("New assignment.")
            return mail.offer("Only one goal.", lesson="Hold this stale count.")
        self.model.side_effect = change
        self.w.wake("failed")
        self.assertFalse(self.c.requests("deliver"))
        self.assertFalse(self.a.reflections())
        self.assertEqual(self.model.call_count, 1)

    def test_change_after_a_read_blocks_the_answer_without_another_inference(self):
        finish(self, self.a)
        self.w.ask("Do we have open tasks?")
        self.model.return_value = mail.offer("", action="worklog")
        self.w.wake("ready")
        finish(self, self.a)
        self.w.wake("held")
        self.assertFalse(self.c.requests("deliver"))
        self.assertEqual(self.model.call_count, 1)

    def test_cold_pre_delivery_retry_never_reuses_a_stale_progress_snapshot(self):
        finish(self, self.a)
        self.w.ask("Any local progress?")
        self.model.return_value = mail.offer("One goal.", lesson="This draft is obsolete.")
        def drop(packet):
            if packet["action"] == "deliver":
                raise TimeoutError
            return self.w.p.exchange(packet)
        self.w.wake("check slot", drop)
        self.assertEqual(self.w.packet()["your_memory"][FIELD]["counts"], {"completed":1})
        # The private observation already happened. Holding the stale answer
        # must neither forget it nor learn it a second time.
        learned = self.a.reflections()
        self.assertEqual([r["insight"] for r in learned], ["This draft is obsolete."])
        finish(self, self.a)
        self.w.wake("held")
        self.assertEqual(self.a.reflections(), learned)
        self.assertFalse(self.c.requests("deliver"))
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.ask()["counts"], {"completed":2})

    def test_receipt_loss_after_delivery_settles_once_despite_later_progress(self):
        finish(self, self.a)
        self.w.ask("Any local progress?")
        self.model.return_value = mail.offer("One goal.", lesson="Keep investigating warm starts.")
        def drop(packet):
            reply = self.w.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return reply
        self.w.wake("check slot", drop)
        finish(self, self.a)
        self.w.wake("idle")
        self.assertEqual(len(self.c.requests("deliver")), 1)
        self.assertEqual(len(self.a.reflections()), 1)
        self.assertNotIn(FIELD, str(self.a.reflections()))
        self.assertEqual(self.model.call_count, 1)


@skipUnless(find_spec("agents"), "Uses the synthetic voice harness.")
class Voice(TestCase):
    def test_meet_bound_dm_has_no_progress(self):
        from tests import test_independent_voice_mail as calls
        v = calls.VoiceMail()
        self.addCleanup(v.doCleanups)
        v.setUp()
        finish(self, v.f.a)
        v.join()
        v.dm("Please invite me to speak.")
        v.reply("I will ask at the next pause.")
        self.assertNotIn(FIELD, str(v.worker.packet()))

    def test_private_call_followup_and_typed_message_have_no_progress(self):
        from tests import test_voice_reminder_reply as calls
        for typed in (False, True):
            with self.subTest(typed=typed):
                v = calls.Reminder()
                try:
                    v.setUp()
                    finish(self, v.f.agent)
                    v.start()
                    v.work(typed=typed)
                    self.assertNotIn(FIELD, str(v.r.model.call_args))
                    self.assertEqual(v.r.model.call_count,2 if typed else 1)
                finally:
                    v.doCleanups()
