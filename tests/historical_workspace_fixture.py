"""Offline fixtures for prior Studio records and today's pure coordination readers.

This fixture never opens a hosted model route. It is intentionally unable to
execute a model turn, schedule work, authorize a provider or create a new host.
Use a real independently signed fixture to test current agent actions.
"""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio import organization, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace

NOW = 1_800_000_000
USAGE = (23, 14)
BRIEF = dict(kind="brief", title="Mining diagram", body="Compare two independent checks.", code="private draft code")
HIRE = dict(action="hire", rank="staff", role="Glossary specialist", reason="Readers need consistent definitions.")


def mail(to, body="Please check this example."):
    return {"to": to, "subject": "Example for review", "body": body}


class History(TestCase):
    def setUp(self):
        self.now = NOW
        self.path = seeded_roster.init(self, now=self.now)
        self.sent = []
        self.request = Mock(side_effect=AssertionError("Historical readers may not dispatch a provider"))
        self.restart(cold=False)

    def restart(self, *, cold=True):
        if cold:
            self.path = reopen_workspace(self,self.path)
        self.swarm = SimpleNamespace(db_path=self.path,
            org_api_model="historical-fixture", org_shutdown=Event())

    def update(self, sql, *values):
        with store.database(self.path, write=True) as db:
            db.execute(sql, values)

    def rows(self, sql, *values):
        with store.database(self.path) as db:
            return db.execute(sql, values).fetchall()

    def one(self, sql, *values):
        row, = self.rows(sql, *values)
        return row

    def ask(self, recipient, body="Review the current example."):
        with store.database(self.path, write=True) as db:
            return store.event(db, self.now, "owner", "message", "Owner question", body, peer=recipient, notify=True)

    def stop(self):
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")

    def owner_action(self, action, **values):
        version = self.one("SELECT version FROM org_control")[0]
        request_id = str(self.one("SELECT count(*) FROM org_receipts")[0] + 1)
        return organization.act(self.swarm, dict(action=action, version=version,
                                request_id=request_id, **values), now=self.now)
