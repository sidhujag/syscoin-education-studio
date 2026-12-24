"""Fresh organization always has one unclaimed signed coordinator seat."""
import os
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_assembly, org_founder, org_store as store, pg_workspace, sdk
from tests import seeded_roster
from tests.independent_fixtures import _EmptyStore, current, place, defer
from tests.test_peer_placement import Placement, PROFILE


class Founder(TestCase):
    def pool(self):
        pool=_EmptyStore(sqlite3.connect(":memory:"))
        self.addCleanup(pool.db.close)
        return pool

    def test_retired_roster_setting_cannot_change_fresh_or_saved_team(self):
        for mode in (None,""," \t","independent","demo","founder","unknown"):
            env={} if mode is None else {"STUDIO_INITIAL_ROSTER":mode}
            pool=self.pool()
            with self.subTest(mode=mode),patch.dict(os.environ,env,clear=True):
                work=pg_workspace.Workspace(pool,None)
            with store.database(work) as db:
                self.assertTrue(org_founder.pending(db))
                self.assertEqual(list(map(tuple,db.execute("SELECT id,name FROM org_members"))),
                                 [("coordinator","Awaiting coordinator")])
                self.assertFalse(store.settings(db)["enabled"] or store.settings(db)["budget"])
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            with patch.dict(os.environ,STUDIO_INITIAL_ROSTER="demo"):
                reopened=pg_workspace.Workspace(pool,None)
            with store.database(reopened) as db:
                self.assertTrue(org_founder.pending(db))
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],1)
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_explicit_prior_roster_is_preserved_not_implicitly_reformed(self):
        pool=self.pool()
        with seeded_roster.workspace("demo"):
            prior=pg_workspace.Workspace(pool,None)
        with store.database(prior,write=True) as db:
            store.event(db,1800000000,"owner","message","Prior","Do not reassign",peer="coordinator")
        reopened=pg_workspace.Workspace(pool,None)
        with store.database(reopened) as db:
            self.assertFalse(org_founder.independent(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],42)
            self.assertEqual(db.execute("SELECT body FROM org_events").fetchone()[0],"Do not reassign")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_first_signed_leader_then_report_and_deferral_without_demo_formation(self):
        p=Placement(); self.addCleanup(p.doCleanups); p.setUp()
        a=p.submit("Sam Green")
        def first(packet):
            only,=packet["applications"]
            return dict(placements=[place(only["application"],sector="design",rank="manager",role="Exhibition director")])
        p.call(p.decision(policy=first))
        lead=agent_arrival.call(a,"status",{},p.exchange)["member"]
        b=p.submit("Rio Moon"); c=p.submit("Jo Birch")
        def second(packet):
            kept=list(current(packet).values())
            by={r["name"]:r["application"] for r in packet["applications"]}
            head=next(r["application"] for r in kept if r["rank"]=="manager")
            return dict(placements=kept+[place(by["Rio Moon"],head,"design",role="Sculptor"),defer(by["Jo Birch"])])
        p.call(p.decision("add-reports",policy=second))
        report=agent_arrival.call(b,"status",{},p.exchange)["member"]
        self.assertEqual(agent_arrival.call(c,"status",{},p.exchange)["state"],"declined")
        with p.db() as db:
            self.assertEqual(store.member(db,lead)["role"],"Exhibition director")
            self.assertEqual(store.member(db,report)["parent_id"],lead)
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],3)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(store.settings(db)["enabled"])
