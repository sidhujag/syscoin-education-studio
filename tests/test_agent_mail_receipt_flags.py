"""An exact previously sent mail receipt settles independently of optional read flags."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_cloud, agent_local, agent_memory_mail, agent_models
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.activity_fixture import track_activity_reporters
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_worker_mail, test_agent_memory_mail
from tests.test_agent_mail_context import decision
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


ANSWER = "The build can be reviewed."
LESSON = "Review the local compiler report."


class ReceiptChecks:
    def setUp(self):
        f = self.f = setup_fixture(self,test_agent_worker_mail.IndependentMail())
        self.backend()
        f.fleet = self.fleet()
        f.place()
        # This fixture deliberately replaces IndependentMail's personal
        # store. Own the actual replacement slot, including cold reopens.
        slot=f.a.path
        file=getattr(slot,"file",slot)
        f.activity=track_activity_reporters(self,owns=lambda agent:
            getattr(agent.path,"file",agent.path)==file)
        f.private_model()
        agent_arrival.call(f.a, "status", {}, f.p.exchange)
        self.model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
            return_value=test_agent_memory_mail.offer(ANSWER, lesson=LESSON)))

    def cold(self):
        self.f.fleet = self.fleet()
        self.f.a = Agent(self.f.fleet.slot("agent"))

    def wake(self, *, mail=True, tools=False, decide=True, send=None):
        self.cold()
        f = self.f
        return f.fleet.tick(["agent"], peers={"agent":send or f.p.exchange},
                            mail=mail, mail_tools=tools, decide=decide)["agent"]

    def enable_memory(self):
        self.f.a.memory(enabled=True, profile="Prefer concrete examples.",
                        core=[self.f.a.remember("Check the relevant build record.")])

    def lose(self, *, tools=False):
        self.enable_memory()
        event = self.f.owner(body="Can the build be confirmed?")["event_id"]
        def lost(packet):
            result = self.f.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError("Lost after the signed commit.")
            return result
        self.assertEqual(self.wake(tools=tools, send=lost), "check slot")
        self.assertEqual(self.f.history()[-1]["body"], ANSWER)
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        return event

    def saved(self):
        with self.f.a.store() as db:
            outgoing = tuple(db.execute("SELECT event,reply FROM arrival_outgoing").fetchone())
            pending = [tuple(r) for r in db.execute(
                "SELECT event,checksum!='' FROM agent_pending_insights")]
            text = [r[0] for r in db.execute("SELECT text FROM agent_model_runs")]
        return outgoing,pending,text

    def receipts(self):
        return [r["data"] for r in self.f.p.sent if r["action"]=="poll"
                and ("receipt" in r["data"] or "delivered" in r["data"])]

    def private_lesson(self, event):
        lesson, = self.f.a.reflections()
        self.assertEqual((lesson["insight"], lesson["audience"], lesson["events"]),
                         (LESSON, "agent_private", [event]))
        self.assertNotIn(LESSON, str(self.f.p.sent))
        return lesson

    def assert_settled(self,event):
        reply = self.f.history()[-1]["id"]
        self.assertGreater(reply,event)
        self.assertEqual(self.saved(), ((event,reply), [], [""]))
        self.private_lesson(event)
        self.assertEqual(len([r for r in self.f.p.sent if r["action"]=="deliver"]),1)
        self.model.assert_called_once()

    def test_plain_mail_without_memory_has_no_extra_store_read(self):
        a = self.f.a
        with patch.object(a,"store",wraps=a.store) as opened, \
                patch.object(agent_arrival_mail,"run_one",return_value=dict(state="idle")), \
                patch.object(agent_memory_mail,"reconcile",wraps=agent_memory_mail.reconcile) as reconcile:
            self.assertEqual(agent_arrival_mail.idle(a,self.f.p.exchange),"idle")
            opened.assert_called_once_with()
            reconcile.assert_not_called()
        self.model.assert_not_called()

    def test_receipt_for_decided_plain_mail_survives_cold_same_flags(self):
        event = self.lose()
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.wake(), "idle")
        self.assert_settled(event)
        self.assertEqual([r["receipt"] for r in self.receipts()], [event])

    def test_receipt_survives_retiring_optional_read_mode_and_memory(self):
        event = self.lose(tools=True)
        learned = self.private_lesson(event)
        self.f.a.memory(enabled=False)
        self.assertEqual(self.wake(mail=False,decide=False), "idle")
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        self.assertFalse(self.receipts())
        # The actor may settle an existing delivery even after shared work
        # stops. A plain-mail turn does not reopen the old optional reads.
        self.f.p.share(False)
        self.assertEqual(self.wake(decide=False), "idle")
        self.assert_settled(event)
        self.assertFalse(self.f.a.memory()["enabled"])
        self.assertEqual(self.private_lesson(event), learned)
        self.assertFalse(self.optional_lookups())
        self.assertEqual([r["receipt"] for r in self.receipts()], [event])

    def test_signed_noncommit_does_not_reenable_retired_read_mode(self):
        self.enable_memory()
        event = self.f.owner(body="Can the build be confirmed?")["event_id"]
        attempted = []
        def drop(packet):
            if packet["action"] == "deliver":
                attempted.append(packet["data"])
                raise TimeoutError("Lost before delivery.")
            return self.f.p.exchange(packet)
        self.assertEqual(self.wake(tools=True, send=drop), "check slot")
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        self.assertEqual(len(self.f.history()),1)
        # The completed private inference already learned from the signed
        # question. Retrying the reply must neither lose nor repeat it.
        learned = self.private_lesson(event)
        self.assertEqual(self.wake(decide=False), "held")
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        self.assertEqual([r["receipt"] for r in self.receipts()], [event])
        self.assertEqual(self.private_lesson(event), learned)
        self.assertFalse(self.optional_lookups())
        self.assertFalse(any(r["action"]=="deliver" for r in self.f.p.sent))
        self.model.assert_called_once()
        # Returning to the original opt-in permits only the saved answer,
        # never a new model call or a different signed payload.
        self.assertEqual(self.wake(tools=True), "completed")
        self.assertEqual([r["data"] for r in self.f.p.sent if r["action"]=="deliver"],attempted)
        self.assert_settled(event)
        self.assertEqual(self.private_lesson(event), learned)

    def interrupted_draft(self, *, lookup=False):
        self.enable_memory()
        event = self.f.owner(body="Can the build be confirmed?")["event_id"]
        if lookup:
            self.model.return_value = test_agent_memory_mail.offer("", action="worklog")
            self.assertEqual(self.wake(tools=True), "ready")
            self.model.return_value = decision("answer", ANSWER)
        attempts = []
        def drop(packet):
            if packet["action"] == "deliver":
                attempts.append(packet["data"])
                raise TimeoutError("Interrupted before delivery.")
            return self.f.p.exchange(packet)

        self.assertEqual(self.wake(tools=True, send=drop), "check slot")
        self.assertEqual([a["event"] for a in attempts], [event])
        return attempts[0]

    def assert_pending_draft(self, data):
        from studio.agent_store import digest
        with self.f.a.store() as db:
            row = db.execute("SELECT source,checksum,reply FROM arrival_outgoing WHERE event=?",
                             (data["event"],)).fetchone()
        self.assertEqual(tuple(row), (data["source"], digest(data), None))

    def test_locally_blocked_draft_leaves_the_next_request_available(self):
        draft = self.interrupted_draft()
        self.f.a.memory(enabled=True, profile="Prefer short answers.")
        second = self.f.owner(body="What is today's schedule?")["event_id"]
        self.model.return_value = test_agent_memory_mail.offer("Today is the review.")
        self.assertEqual([self.wake(tools=True) for _ in range(3)], ["held","completed","held"])
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"]=="deliver"], [second])
        self.assert_pending_draft(draft)

    def test_retired_mode_leaves_the_next_request_available_and_the_draft_recoverable(self):
        draft = self.interrupted_draft()
        second = self.f.owner(body="What is today's schedule?")["event_id"]
        self.model.return_value = "A review.", (4,3)
        self.assertEqual(self.wake(decide=False), "completed")
        self.assertEqual(self.wake(decide=False), "held")
        self.assert_pending_draft(draft)
        self.assertEqual(self.wake(tools=True), "completed")
        sent = [p["data"] for p in self.f.p.sent if p["action"]=="deliver"]
        self.assertEqual([m["event"] for m in sent], [second,draft["event"]])
        self.assertEqual(sent[-1], draft)
        self.assertEqual(self.model.call_count, 2)

    def test_staged_shared_lookup_can_yield_without_reopening_the_retired_read(self):
        draft = self.interrupted_draft(lookup=True)
        second = self.f.owner(body="What is today's schedule?")["event_id"]
        previous = self.optional_lookups()
        self.model.return_value = test_agent_memory_mail.offer("Today is the review.")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.optional_lookups(), previous)
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"]=="deliver"], [second])
        self.assertEqual(self.model.call_count, 3)
        self.assert_pending_draft(draft)

    def optional_lookups(self):
        return [r["data"]["lookup"] for r in self.f.p.sent
                if r["action"]=="poll" and "lookup" in r["data"]]

    def intercept_lookup(self,attempts,packet):
        if packet["action"]=="poll" and "lookup" in packet["data"]:
            attempts.append(packet["data"]["lookup"])
            raise OSError("Synthetic fixture kept the optional read local.")
        return self.f.p.exchange(packet)

    def test_plain_decided_memory_cannot_select_shared_worklog(self):
        self.enable_memory()
        self.f.owner(body="Which current shared tasks are assigned?")
        self.model.return_value=test_agent_memory_mail.offer("",action="worklog")
        attempted=[]
        result=self.wake(send=lambda packet:self.intercept_lookup(attempted,packet))
        self.assertEqual(result,"failed")
        functions=actual_functions(self.model.call_args.kwargs)
        self.assertFalse({"read_worklog","read_task","search_conversations","read_conversation",
                          "list_resources","search_apps","read_studio_history"} & functions.keys())
        self.assertIn("local_recall",functions)  # typed local memory, not a Studio read
        self.assertFalse(attempted)
        self.assertFalse(self.optional_lookups())
        self.assertFalse(any(r["action"]=="deliver" for r in self.f.p.sent))
        self.model.assert_called_once()

    def test_plain_decided_memory_still_opens_typed_local_history(self):
        self.enable_memory()
        self.f.owner(body="Check the build record.")
        selector=dict(query="build record",cursor="",open=[])
        self.model.return_value=test_agent_memory_mail.offer(selector,action="history")
        self.assertEqual(self.wake(),"ready")
        with self.f.a.store() as db:
            self.assertTrue(db.execute("SELECT evidence FROM arrival_reads").fetchone()[0].startswith("local1|"))
        self.model.return_value=decision("answer",ANSWER)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.f.history()[-1]["body"],ANSWER)
        self.assertFalse(self.optional_lookups())
        self.assertEqual(self.model.call_count,2)

    def test_shared_lookup_receipt_holds_without_flag_and_recovers_exact_page(self):
        self.enable_memory()
        self.f.owner(body="Which current shared tasks are assigned?")
        self.model.return_value=test_agent_memory_mail.offer("",action="worklog")
        self.assertEqual(self.wake(tools=True),"ready")
        first=self.optional_lookups()
        self.assertEqual(first,[{"action":"worklog"}])
        self.model.return_value=decision("answer",ANSWER)
        attempted=[]
        self.assertEqual(self.wake(send=lambda packet:self.intercept_lookup(attempted,packet)),"held")
        self.assertFalse(attempted)
        self.assertEqual(self.optional_lookups(),first)
        self.model.assert_called_once()
        self.assertEqual(self.wake(tools=True),"completed")
        self.assertEqual(self.f.history()[-1]["body"],ANSWER)
        self.assertEqual(self.model.call_count,2)
        self.assertTrue(all(item==first[0] for item in self.optional_lookups()))
        self.assertEqual(len([r for r in self.f.p.sent if r["action"]=="deliver"]),1)

    def test_saved_shared_lookup_choice_cannot_send_until_flag_returns(self):
        self.enable_memory()
        self.f.owner(body="Which current shared tasks are assigned?")
        self.model.return_value=test_agent_memory_mail.offer("",action="worklog")
        initial=[]
        self.assertEqual(self.wake(tools=True,send=lambda packet:self.intercept_lookup(initial,packet)),"check slot")
        self.assertEqual(initial,[{"action":"worklog"}])
        self.model.assert_called_once()
        held=[]
        self.assertEqual(self.wake(send=lambda packet:self.intercept_lookup(held,packet)),"held")
        self.assertFalse(held)
        self.assertFalse(self.optional_lookups())
        self.model.assert_called_once()
        self.assertEqual(self.wake(tools=True),"ready")
        self.assertEqual(self.optional_lookups(),initial)
        self.model.assert_called_once()
        self.model.return_value=decision("answer",ANSWER)
        self.assertEqual(self.wake(tools=True),"completed")
        self.assertEqual(self.f.history()[-1]["body"],ANSWER)
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len([r for r in self.f.p.sent if r["action"]=="deliver"]),1)

    def test_unknown_shared_answer_stays_unknown_without_new_read_or_charge(self):
        self.enable_memory()
        self.f.owner(body="Which current shared tasks are assigned?")
        self.model.return_value=test_agent_memory_mail.offer("",action="worklog")
        self.assertEqual(self.wake(tools=True),"ready")
        self.model.side_effect=TimeoutError("Synthetic provider lost its answer.")
        self.assertEqual(self.wake(tools=True),"unknown")
        first=self.optional_lookups()
        attempted=[]
        self.assertEqual(self.wake(send=lambda packet:self.intercept_lookup(attempted,packet)),"unknown")
        self.assertFalse(attempted)
        self.assertEqual(self.optional_lookups(),first)
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(any(r["action"]=="deliver" for r in self.f.p.sent))
        self.assertCountEqual([r["state"] for r in self.f.runs()],["completed","unknown"])

    def test_held_shared_lookup_does_not_block_ordinary_later_mail(self):
        self.enable_memory()
        self.f.owner(body="Which current shared tasks are assigned?")
        self.model.return_value=test_agent_memory_mail.offer("",action="worklog")
        self.assertEqual(self.wake(tools=True),"ready")
        first=self.optional_lookups()
        later=self.f.owner(body="Please confirm the local answer.")["event_id"]
        self.model.return_value=test_agent_memory_mail.offer(ANSWER)
        attempted=[]
        self.assertEqual(self.wake(send=lambda packet:self.intercept_lookup(attempted,packet)),"completed")
        self.assertFalse(attempted)
        self.assertEqual(self.optional_lookups(),first)
        self.assertEqual(self.model.call_count,2)
        delivered,=[r["data"] for r in self.f.p.sent if r["action"]=="deliver"]
        self.assertEqual(delivered["event"],later)

    def test_unavailable_receipt_stays_held_until_exact_signed_confirmation(self):
        event = self.lose()
        self.f.a.pause()
        self.assertEqual(self.wake(), "paused")
        self.assertFalse(self.receipts())
        self.f.a.resume()
        attempted = []
        def unavailable(packet):
            if packet["action"]=="poll" and "receipt" in packet["data"]:
                attempted.append(packet["data"])
                raise OSError("Receipt unavailable.")
            return self.f.p.exchange(packet)
        with patch.object(agent_local,"now",return_value=1800000000):
            self.assertEqual(self.wake(send=unavailable), "idle")
            self.assertEqual(self.wake(send=unavailable), "idle")
        self.assertEqual(len(attempted),1)
        self.assertEqual(attempted[0]["receipt"],event)
        self.assertEqual(self.saved(),((event,None),[(event,1)],[ANSWER]))
        self.model.assert_called_once()
        # Reconcile the original checksum once its retry interval has passed.
        with patch.object(agent_local,"now",return_value=1800003601):
            self.assertEqual(self.wake(), "idle")
        self.assert_settled(event)


class SQLiteReceipts(ReceiptChecks,TestCase):
    def backend(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))

    def fleet(self):
        fleet=agent_cloud.Fleet(None,None)
        fleet.slot=lambda name:self.root/name
        return fleet


class HostedReceipts(ReceiptChecks,TestCase):
    def backend(self):
        self.directory=operator_directory(self)
        self.key=os.urandom(32)

    def fleet(self):
        return agent_cloud.Fleet(self.directory,self.key)
