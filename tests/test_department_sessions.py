"""Read prior departmental reservations without creating new hosted model permissions."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase

from studio import org_sessions, org_store as store
from tests import test_session_budgets as budgets
FIELD=budgets.FIELD


class DepartmentPortal(TestCase):
    def test_overview_before_workspace_initialization_is_read_only(self):
        db=store.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("PRAGMA query_only=ON")
        plan=historical_sessions.overview(db,0)
        self.assertEqual(plan["daily"],0)
        self.assertEqual(set(plan["teams"]),set(historical_sessions.TEAMS))

    def test_legacy_allowance_rolls_forward_without_funding_a_new_department(self):
        fixture=budgets.HistoricalBudgets()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.seed()
        fixture.update("UPDATE org_members SET sector=? WHERE sector='marketing'",FIELD)
        fixture.update("ALTER TABLE org_session_policy DROP COLUMN team_caps")
        with store.database(fixture.path,write=True) as db:
            for _ in range(2):
                view=historical_sessions.overview(db,fixture.now)
                self.assertEqual(view["teams"][FIELD]["remaining"],0)
                self.assertEqual(view["teams"]["engineering"]["remaining"],80)
                historical_sessions.install(db)
