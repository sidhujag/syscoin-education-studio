"""Offline fixtures for prior Studio records and today's pure coordination readers.

This fixture never opens a hosted model route. It is intentionally unable to
execute a model turn, schedule work, authorize a provider or create a new host.
Use a real independently signed fixture to test current agent actions.
"""
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio import organization, org_store as store, org_turn_history
from studio.catalog import _load_catalog
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace

NOW = 1_800_000_000
USAGE = (23, 14)
BRIEF = dict(kind="brief", title="Mining diagram", body="Compare two independent checks.", code="private draft code")
HIRE = dict(action="hire", rank="staff", role="Glossary specialist", reason="Readers need consistent definitions.")


def mail(to, body="Please check this example."):
    return {"to": to, "subject": "Example for review", "body": body}


def voice_note(db,call,who,now,request,body,feeling="",*,work=False):
    """Explicit archived central call receipt. Never dispatch or schedule work."""
    from hashlib import sha256
    fields=[body,"neutral","work"] if work else [body,feeling]
    note=store.remember(db,now,who["id"],"personal",who,"lesson","Voice follow-up",body,
                        f"{call['channel']} follow-up · {call['id']} · {request}")
    saved={"saved":True,"note":note,"status":"In your notebook"}
    if feeling:
        saved["feeling"]=feeling
    if work:
        saved.update(work=True,status="Queued for your next turn",after_event=db.execute(
            "SELECT coalesce(max(id),0) FROM org_events").fetchone()[0])
    db.execute("INSERT INTO org_voice_tools(call,request,digest,result) VALUES(%s,%s,%s,%s)",
               (call["id"],request,sha256(store.compact(fields).encode()).hexdigest(),store.compact(saved)))
    return note


def seed_influence(db, actor, turn, at, origin, step, lesson=None, work=None):
    """Archived explicit attribution, not a runnable hosted decision."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_influences(
        turn_id BIGINT PRIMARY KEY REFERENCES org_turns(id),
        member_id TEXT NOT NULL REFERENCES org_members(id), at BIGINT NOT NULL,
        origin BIGINT NOT NULL REFERENCES org_notes(id), step TEXT NOT NULL,
        lesson BIGINT REFERENCES org_notes(id), work BIGINT REFERENCES org_work(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_influence_origin ON org_influences(origin,turn_id DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS org_influence_member ON org_influences(member_id,turn_id DESC)")
    db.execute("INSERT INTO org_influences VALUES(%s,%s,%s,%s,%s,%s,%s)",
               (turn,actor,at,origin,step,lesson,work))


def seed_trait(db, member, turn, at, habit, why, outlook):
    """Explicit historical private trait/outlook records, never a hosted decision."""
    db.execute("INSERT INTO org_traits(id,member_id,kind,text,why,at) VALUES(%s,%s,'habit',%s,%s,%s)",
               (turn,member,habit,why,at))
    db.execute("INSERT INTO org_outlooks(id,member_id,body,created_at) VALUES(%s,%s,%s,%s)",
               (turn,member,outlook,at))


class History(TestCase):
    def setUp(self):
        self.now = NOW
        self.path = seeded_roster.init(self, now=self.now)
        self.sent = []
        self.request = Mock(side_effect=AssertionError("Historical readers may not dispatch a provider"))
        self.update("UPDATE org_control SET enabled=0,budget=96")
        self.restart(cold=False)

    def restart(self, *, cold=True):
        if cold:
            self.path = reopen_workspace(self,self.path)
        self.swarm = SimpleNamespace(db_path=self.path,
            catalog=_load_catalog(Path(__file__).resolve().parents[1] / "sources"),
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
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1,stopped_at=%s", (self.now,))
            store.interrupt(db, self.now)

    def usage(self):
        with store.database(self.path) as db:
            return org_turn_history.allowance(db, self.now)

    def owner_action(self, action, **values):
        version = self.one("SELECT version FROM org_control")[0]
        request_id = str(self.one("SELECT count(*) FROM org_receipts")[0] + 1)
        return organization.act(self.swarm, dict(action=action, version=version,
                                request_id=request_id, **values), now=self.now)
