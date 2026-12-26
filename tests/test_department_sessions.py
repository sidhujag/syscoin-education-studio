"""Read prior departmental reservations without creating new hosted model permissions."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase

from studio import org_sessions, org_store as store
from tests import test_session_budgets as budgets
from tests.native_pg_fixture import native_workspace
FIELD=budgets.FIELD


class DepartmentPortal(TestCase):
    def test_native_overview_without_archived_policy_is_read_only(self):
        workspace=self.enterContext(native_workspace())
        revision=workspace.revision()
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertFalse(db.table_exists("org_session_policy"))
            plan=historical_sessions.overview(db,0)
            self.assertEqual(plan["daily"],0)
            self.assertEqual(set(plan["teams"]),set(historical_sessions.TEAMS))
            self.assertFalse(db.table_exists("org_session_policy"))
        self.assertEqual(workspace.revision(),revision)

    def test_archived_allowance_does_not_fund_a_new_department(self):
        fixture=budgets.HistoricalBudgets()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.seed()
        fixture.update("UPDATE org_members SET sector=%s WHERE sector='marketing'",FIELD)
        revision=fixture.path.revision()
        for _ in range(2):
            fixture.restart()
            with store.database(fixture.path) as db:
                view=historical_sessions.overview(db,fixture.now)
                self.assertEqual(view["teams"][FIELD]["remaining"],0)
                self.assertEqual(view["teams"]["engineering"]["remaining"],80)
            self.assertEqual(fixture.path.revision(),revision)
