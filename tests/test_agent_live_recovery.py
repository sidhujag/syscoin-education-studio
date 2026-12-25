"""A lost Meet opening needs both a trusted charge receipt and an expired ticket."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_inference as ai, agent_live as live, client_expenses, client_live
from studio.agent import Agent
from tests import test_agent_live as fixture


class Recovery(TestCase):
    def setUp(self):
        t = self.t = fixture.Live()
        self.addCleanup(t.doCleanups)
        t.setUp()

    def lost(self, channel="Meet"):
        self.call = self.t.reserve(channel)
        self.call.dispatch()
        [self.original] = self.t.rows()
        fleet = agent_cloud.Fleet(self.t.f.personal, self.t.f.key)
        self.cold = Agent(fleet.slot(self.t.cfg.parent))
        self.t.f.sent.clear()

    def receipt(self, amount=7):
        with self.cold.store(write=True) as db:
            return ai.reconcile(db, self.cold.actor, self.original["request"], now=self.t.now,
                                evidence="synthetic-bill", spent_micros=amount)

    def check(self):
        return live.reconcile(self.cold, self.t.f.send)

    def blocked(self):
        for channel in ("Studio call", "Meet"):
            with self.assertRaises(ValueError):
                self.t.reserve(channel)

    def test_cold_settlement_counts_once_and_retains_the_original_charge(self):
        self.lost()
        self.t.now += 7200
        self.assertEqual(self.check(), 0)
        self.blocked()
        [pending] = self.cold.inspect()["unreconciled"]
        self.assertEqual(pending["request_id"], self.original["request"])
        self.assertEqual(self.receipt()["state"], "failed")  # billed, no usable answer
        self.assertFalse(self.cold.inspect()["unreconciled"])
        [run] = self.t.rows("agent_model_runs")
        self.assertEqual((run["cost"], run["dispatches"]), (7, 1))
        self.assertEqual(self.check(), 1)
        self.receipt()
        self.assertEqual(self.check(), 0)
        self.assertEqual(self.t.rows(), [dict(self.original, state="expired")])
        self.assertEqual(self.t.f.sent, [])
        with self.assertRaises(ValueError):
            self.call.settle(dict(session_id="late"), final=False)
        with self.assertRaises(ValueError):
            self.t.reserve(ticket=self.call.ticket)
        self.assertTrue(self.t.reserve().current())
        self.assertEqual(self.t.rows("agent_model_runs"), [run])
        [bill] = self.t.rows("org_cost_receipts")
        self.assertEqual((bill["charge_ref"], bill["cost_micros"]), (run["usage_ref"], 7))

    def test_new_opening_can_precede_poll_but_never_the_end_of_grace(self):
        self.lost()
        self.receipt(0)
        self.t.now = self.original["expires"] + live._GRACE
        self.assertEqual(self.check(), 0)
        self.blocked()
        self.t.now += 1
        second = self.t.reserve("Meet")
        self.assertTrue(second.current())
        self.assertEqual(self.check(), 0)
        self.assertEqual([c["state"] for c in self.t.rows()], ["expired", "ready"])
        self.assertEqual(len(self.t.rows("agent_model_runs")), 1)
        self.blocked()

    def test_session_identified_during_grace_keeps_its_actual_meter(self):
        self.lost()
        self.receipt()
        self.t.now = self.original["expires"] + live._GRACE
        self.call.settle(dict(session_id="known"), final=False)
        self.blocked()
        self.call.settle(dict(seconds=13), final=True)
        self.t.now += 1
        self.assertEqual(self.check(), 0)
        self.assertTrue(self.t.reserve("Meet").current())
        first = self.t.rows()[0]
        self.assertEqual((first["state"], first["seconds"], first["final"]), ("ended", 13, 1))

    def test_failed_import_and_elapsed_time_alone_do_not_qualify(self):
        self.lost()
        self.t.now += 86401
        with self.assertRaises(ValueError):
            self.receipt(-1)
        self.assertEqual(self.check(), 0)
        self.blocked()
        self.assertEqual(self.t.rows(), [self.original])

    def test_conflicting_expense_caught_inside_importer_stays_held(self):
        self.lost()
        self.t.now += 7200
        [run] = self.t.rows("agent_model_runs")
        with self.cold.store(write=True) as db:
            client_expenses.settle(db, self.t.now, run["usage_ref"], 5)
            with self.assertRaises(ValueError):
                ai.reconcile(db, self.cold.actor, run["request_id"], now=self.t.now,
                             evidence="conflicting-bill", spent_micros=7)
        self.assertEqual(self.check(), 0)
        self.blocked()
        self.assertEqual(self.t.rows(), [self.original])

    def test_settlement_cannot_restore_a_grant_or_reset_the_limit(self):
        self.t.grant(calls=1)
        self.lost()
        self.t.now += 7200
        self.receipt()
        agent_cloud.forget_pool(self.cold, fixture.TERMS["pool"])
        self.assertEqual(self.check(), 1)
        self.blocked()
        self.t.grant(calls=1)
        self.blocked()
        self.t.now += 86401
        self.assertTrue(self.t.reserve("Meet").current())

    def test_overlapping_new_openings_share_one_admission(self):
        self.lost()
        self.t.now += 7200
        self.receipt()
        records = [self.t.record(channel=channel) for channel in ("Studio call", "Meet")]

        def attempt(record):
            try:
                return live.reserve(self.t.f.fleet, self.t.cfg, record)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            [fresh] = [grant for grant in executor.map(attempt, records) if grant]
        self.assertTrue(fresh.current())
        with self.assertRaises(ValueError):
            self.call.dispatch()
        self.blocked()
        self.assertEqual(len(self.t.rows("agent_account_sends")), 1)
        self.assertEqual(self.t.rows()[0], dict(self.original, state="expired"))

    def test_private_dispatch_still_waits_for_its_signed_receipt(self):
        self.lost("Studio call")
        self.t.now += 7200
        self.receipt()
        self.blocked()
        self.t.outside(self.call.ticket)
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.t.rows()[0]["state"], "ended")
        self.assertEqual([p["data"] for p in self.t.f.sent], [dict(ticket=self.call.ticket)])

    def test_cold_poll_seeks_recoverable_tickets_not_retained_history(self):
        self.lost()
        self.t.now += 7200
        limit=client_live.LENGTH//30+4
        with self.cold.store(write=True) as db:
            db.execute("DROP INDEX agent_live_active_poll")
            # Retained signed-ticket shapes. None of these older tickets
            # qualifies for another call or a trusted settlement.
            fields=list(self.original)
            for group,updates in enumerate((
                dict(channel="Studio call",state="ended"),
                dict(channel="Studio call",state="open",polls=limit),
                dict(channel="Studio call",state="open",seat="former-seat"),
                dict(channel="Studio call",state="open",poll=self.t.now+1000),
                dict(channel="Meet",state="expired"))):
                rows=[]
                for i in range(2400):
                    ref=f"archive-{group}-{i}"
                    row=dict(self.original,ticket=ref,request="request-"+ref,
                        session=None if group==4 else "session-"+ref,expires=self.t.now-100000,
                        poll=0,polls=0)
                    row.update(updates)
                    rows.append(tuple(row[k] for k in fields))
                db.executemany(f"INSERT INTO agent_live_calls({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",rows)

        def indexed():
            with self.cold.store() as db:
                return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_live_active_poll'").fetchone())

        def poll():
            ticks=[]
            original=Agent.store
            @contextmanager
            def counted(agent,write=False):
                with original(agent,write=write) as db:
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
            with patch.object(Agent,"store",counted):
                self.assertEqual(self.check(),0)
            return len(ticks)

        before=poll()
        self.assertGreater(before,400)
        self.assertFalse(indexed())  # A legacy cold read is not a writer.
        self.assertEqual(self.t.f.sent,[])
        self.assertEqual(self.receipt()["state"],"failed")
        self.assertEqual(self.check(),1)
        self.assertFalse(indexed())
        self.assertEqual(self.t.f.sent,[])
        # A failed admission must roll back its schema change too.
        with patch.object(live,"_plan",side_effect=RuntimeError("Rollback admission")),self.assertRaisesRegex(RuntimeError,"Rollback admission"):
            self.t.reserve("Studio call")
        self.assertFalse(indexed())
        current=self.t.open("Studio call")
        self.assertTrue(indexed())
        self.t.outside(current.ticket)
        self.t.f.sent.clear()
        self.assertEqual(self.check(),1)
        self.assertEqual([packet["data"] for packet in self.t.f.sent],[dict(ticket=current.ticket)])
        self.t.f.sent.clear()
        self.assertLess(poll(),before//20)
        self.assertEqual(self.t.f.sent,[])
        with self.cold.store() as db:
            self.assertEqual(live._row(db,self.original["ticket"])["state"],"expired")
            self.assertEqual(live._row(db,current.ticket)["state"],"ended")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresHistoryPolling(TestCase):
    def test_cold_poll_seeks_recoverable_tickets_not_retained_history(self):
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        class FixturePool:
            db=SimpleNamespace(close=lambda:None)
            connection=pool.connection
        test=Recovery("test_cold_poll_seeks_recoverable_tickets_not_retained_history")
        self.addCleanup(test.doCleanups)
        with patch("tests.test_agent_hiring._Pool",return_value=FixturePool()):
            test.setUp()
        test.test_cold_poll_seeks_recoverable_tickets_not_retained_history()
