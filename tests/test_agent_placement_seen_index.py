"""An ongoing placement review reads its exact seen floor without scanning history."""
from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_placement as placement


class PlacementSeenIndex(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.agent = SimpleNamespace(store=lambda **kwargs: nullcontext(self.db))
        self.objective = "Synthetic independent placement review"
        self.client = SimpleNamespace(workspace="workspace",reference="reference",
            placements=lambda **kwargs:dict(goal=placement.client_expenses.objective_id(self.objective),grant="fixture-grant"),
            _guard=lambda db:None)

    def approve(self, review=True):
        # The approved signed chart is pre-resolved entirely in this local
        # fixture. Exercise the actual approval's schema, not a remote call.
        with patch.object(placement.work,"_worker",return_value=self.client):
            return placement.approve(self.agent,operation="current",objective=self.objective,calls=5000,review=review)

    def fresh(self, notices, expected, *, operation="current",paged=False):
        work = 0

        def tick():
            nonlocal work
            work += 1
            return 0

        changes = self.db.total_changes
        self.db.set_progress_handler(tick,1)
        try:
            actual = placement._fresh(self.agent,operation,notices,paged=paged)
        finally:
            self.db.set_progress_handler(None,0)
        self.assertEqual(actual,expected)
        self.assertEqual(self.db.total_changes,changes)
        self.assertLessEqual(work,500)

    def test_complete_seen_floor_does_not_scan_retained_judgments(self):
        self.assertEqual(self.approve(),"current")
        self.assertEqual(self.approve(),"current")
        self.db.executemany("INSERT INTO peer_placement_seen VALUES(?,?,?)",
            (("current",f"seen-{n}",n+1) for n in range(5000)))
        self.db.executemany("INSERT INTO peer_placement_seen VALUES(?,?,?)",
            (("other",f"other-{n}",n+9000) for n in range(5000)))
        self.db.execute("INSERT INTO peer_placement_seen VALUES('current','null',NULL)")
        self.db.execute("ANALYZE")
        self.fresh([(5000,"unseen-at-floor")],False)
        self.fresh([(5001,"new")],True)
        self.fresh([(5001,"seen-0")],False)
        self.fresh([(1,"unseen-old")],False)
        self.fresh([(1,"unseen-old")],True,paged=True)
        self.fresh([(1,"seen-0")],False,paged=True)
        self.fresh([(1,"unseen-old"),(5001,"seen-0"),(5002,"newer")],True)
        self.fresh([],False)
        self.fresh([(1,"first")],True,operation="missing")
        # The existing exact seen upsert can advance the same marker's
        # event after a genuine review; duplicates never become new work.
        self.db.executemany("""INSERT INTO peer_placement_seen VALUES(?,?,?)
            ON CONFLICT(operation,marker) DO UPDATE SET event=max(event,excluded.event)""",
            [("current","seen-0",5003),("current","seen-0",3)])
        self.fresh([(5002,"newer")],False)
        self.fresh([(5002,"newer")],True,paged=True)
        self.fresh([(5004,"seen-0")],False)
        self.fresh([(5004,"newest")],True)

    def test_nonreview_approval_does_not_create_seen_history(self):
        self.assertEqual(self.approve(review=False),"current")
        self.assertEqual(self.db.execute("SELECT name FROM sqlite_master WHERE name='peer_placement_seen'").fetchone(),None)
