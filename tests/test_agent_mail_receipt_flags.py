"""An exact previously sent mail receipt settles independently of optional read flags."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_cloud, agent_local, agent_memory_mail, agent_models
from studio.agent import Agent
from tests import test_agent_worker_mail, test_agent_memory_mail


ANSWER = "The build can be reviewed."
LESSON = "Review the local compiler report."


class ReceiptChecks:
    def setUp(self):
        f = self.f = test_agent_worker_mail.IndependentMail()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.backend()
        f.fleet = self.fleet()
        f.place()
        f.private_model()
        agent_arrival.call(f.a, "status", {}, f.p.exchange)
        self.model = self.enterContext(patch.object(agent_models, "complete",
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

    def assert_settled(self,event,*,lesson=True):
        reply = self.f.history()[-1]["id"]
        self.assertGreater(reply,event)
        self.assertEqual(self.saved(), ((event,reply), [], [""]))
        self.assertEqual([r["insight"] for r in self.f.a.reflections()], [LESSON] if lesson else [])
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
        self.f.a.memory(enabled=False)
        self.assertEqual(self.wake(mail=False,decide=False), "idle")
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        self.assertFalse(self.receipts())
        # The actor may settle an existing delivery even after shared work
        # stops. A plain-mail turn does not reopen the old optional reads.
        self.f.p.share(False)
        self.assertEqual(self.wake(decide=False), "idle")
        self.assert_settled(event,lesson=False)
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
        self.assertEqual(self.wake(decide=False), "held")
        self.assertEqual(self.saved(), ((event,None), [(event,1)], [ANSWER]))
        self.assertEqual([r["receipt"] for r in self.receipts()], [event])
        self.assertFalse(self.f.a.reflections())
        self.assertFalse(any(r["action"]=="deliver" for r in self.f.p.sent))
        self.model.assert_called_once()
        # Returning to the original opt-in permits only the saved answer,
        # never a new model call or a different signed payload.
        self.assertEqual(self.wake(tools=True), "completed")
        self.assertEqual([r["data"] for r in self.f.p.sent if r["action"]=="deliver"],attempted)
        self.assert_settled(event)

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


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresReceipts(ReceiptChecks,TestCase):
    def backend(self):
        from tests.pg_fixture import pg_pool
        self.pool=self.enterContext(pg_pool())
        self.key=os.urandom(32)

    def fleet(self):
        return agent_cloud.Fleet(self.pool,self.key)
