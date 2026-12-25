"""Exact current rolling activity reports need not rescan the most recent hour."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from studio.agent import Agent
from studio import agent_usage as usage


NOW = 1700000000
HIGH = 2**53 - 1


class RollingUsage(TestCase):
    @staticmethod
    def reference(rows, actor):
        def total(values):
            known = [v for v in values if v is not None]
            return sum(known) if known else None

        def window(seconds):
            selected = [r for r in rows if r[0] == actor and NOW-seconds < r[2] <= NOW]
            n = len(selected)
            sends = sum(r[4] for r in selected)
            return dict(requests=n, dispatches=sends, retries=sends-n,
                        pending=sum(r[3] == "unknown" for r in selected),
                        missing_tokens=sum(r[5] is None or r[6] is None for r in selected),
                        missing_prices=sum(r[7] is None for r in selected),
                        input_tokens=total(r[5] for r in selected), output_tokens=total(r[6] for r in selected),
                        known_micros=total(r[7] for r in selected))

        return dict(hour=window(3600), day=window(86400))

    def _exercise(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "worker"
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        agent = Agent.create(path, "Synthetic rolling report")
        actor = agent.actor
        insert = """INSERT INTO agent_model_runs(actor,request_id,started,state,dispatches,inputs,outputs,cost,
                   payer,ended,kind,objective,route,usage_ref)
                   VALUES(?,?,?,?,?,?,?,?,'fictional-payer',?,'ordinary','synthetic-topic','route-marker',?)"""

        def save(rows):
            with agent.store(write=True) as db:
                db.executemany(insert, ((*r, NOW, "receipt-" + r[1]) for r in rows))

        def read(rows):
            count = []
            with agent.store() as db:
                db.set_progress_handler(lambda: count.append(1) or 0, 100)
                try:
                    result = usage.snapshot(db, actor, NOW)
                finally:
                    db.set_progress_handler(None, 0)
                self.assertEqual(json.dumps(result), json.dumps(self.reference(rows, actor)))
            return len(count)

        read([])
        # An hour containing only unresolved/unknown values and an earlier
        # settled zero must stay distinct from an entirely unknown day.
        early = [(actor, "pending", NOW, "unknown", 1, None, None, None)]
        save(early)
        read(early)
        early.append((actor, "free", NOW-3600, "completed", 1, 0, 0, 0))
        save(early[-1:])
        read(early)
        ordinary = []
        for i in range(2400):
            state = "unknown" if i % 7 == 0 else "failed" if i % 11 == 0 else "completed"
            value = None if state == "unknown" else HIGH if i % 5 == 0 else i
            ordinary.append((actor, f"sample-{i}", NOW-i%3599, state, 1+i%2, value, value, value))
        ordinary.extend((a, key, NOW-age, "completed", 1, 7, 0, 9) for a, key, age in (
            (actor, "boundary-in-hour", 3599), (actor, "boundary-in-day", 3600),
            (actor, "boundary-outside-day", 86400), (actor, "future", -1), ("other-synthetic-actor", "other", 0)))
        save(ordinary)
        rows = early + ordinary
        recent = read(rows)
        # Move the same synthetic distribution into the earlier partition.
        # Mixed windows must keep exact totals even above SQLite's integer cap.
        samples = [r[1] for r in ordinary if r[1].startswith("sample-")]
        older = rows
        for keys in (samples[::2], samples[1::2]):
            with agent.store(write=True) as db:
                db.executemany("UPDATE agent_model_runs SET started=started-3600 WHERE actor=? AND request_id=?",
                               ((actor, key) for key in keys))
            changed = set(keys)
            older = [(r[0], r[1], r[2]-3600, *r[3:]) if r[1] in changed else r for r in older]
            earlier = read(older)
        # No more than one scan of the dense day is needed.
        self.assertLess(recent, earlier * 1.25, (recent, earlier))

    def test_disjoint_report_ranges(self):
        self._exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Disposable PostgreSQL")
    def test_disjoint_report_ranges_postgres(self):
        self._exercise(postgres=True)
