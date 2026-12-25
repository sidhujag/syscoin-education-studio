"""Names-only call orientation with actual signed synthetic manager traffic."""
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import (agent_arrival, agent_messages, cloud_voice, org_appearance,
                    org_brain, org_directory, org_roster, org_spoken,
                    org_store as store, org_voice_access)
from tests import test_peer_tasks


class ContactOrientation(TestCase):
    def setUp(self):
        fixture = self.fixture = test_peer_tasks.Tasks()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.p = fixture.p
        self.ada, self.bob, self.cam = fixture.ada, fixture.bob, fixture.cam

    def use_postgres(self):
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        with patch.object(pg_workspace, "_initial_image", return_value=self.p.path.read_bytes()):
            self.p.path = self.p.service.swarm.db_path = pg_workspace.Workspace(pool, None)

    def open_call(self):
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_SHARED_VOICE":"1", "STUDIO_LIVE_OPERATOR":"",
            "STUDIO_ANAM":"", "STUDIO_CANONICAL_APPEARANCE":""}))
        self.actor = self.ada.sync()["actor"]
        self.report = self.bob.sync()["actor"]
        self.p.service.vault = SimpleNamespace(metadata=lambda:dict(revision=1))
        self.assertTrue(agent_arrival.voice(self.ada.agent,self.p.exchange,enabled=True,worker=True)["enabled"])
        ticket = "synthetic_orientation_ticket"
        with self.p.db() as db:
            who = store.member(db,self.actor)
            pin = org_voice_access.require(db,self.actor,self.p.service.config.deployment)
            org_spoken.install(db)
            row = db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
                revision,remote,deployment) VALUES(?,?,'Studio call',?,?,?,'live',1,'synthetic-session',?)""",
                (ticket,self.actor,who["sector"],self.p.now,self.p.now+3600,self.p.service.config.deployment))
            org_voice_access.bind(db,row.lastrowid,pin,operator=True,private_transcript=True)
            org_appearance.bind_call(db,row.lastrowid,self.actor)
            store.event(db,self.p.now-5000,self.actor,"coach","Prior review","Synthetic coaching.",peer=self.report)
            store.event(db,self.p.now-5000,self.report,"progress","Prior result","Synthetic progress.")
        self.task = dict(ticket=ticket,tool=dict(name="studio_status",call_id="synthetic-status",
                                                arguments='{"refresh_servers":false}'))

    def status(self, agent=None):
        return agent_arrival.call(agent or self.ada.agent,"voice",self.task,self.p.exchange)["result"]

    def setup(self, shared):
        with store.database(self.p.path) as db:
            return cloud_voice.setup(db,store.member(db,self.actor),self.p.now,"local:synthetic",shared=shared)

    def measured(self, call):
        ticks = []
        database = store.database
        @contextmanager
        def count_work(path, write=False):
            with database(path,write=write) as db:
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
        with patch.object(store,"database",count_work):
            result = call()
        return result,len(ticks)

    def archive(self, count):
        # Preserve genuine signed message row shapes in both directions.
        for agent,actor,peer,direction in ((self.ada.agent,self.actor,self.report,"out"),
                                           (self.bob.agent,self.report,self.actor,"in")):
            agent_messages.post(agent,peer,"Synthetic progress note.",self.p.exchange,operation="history-"+direction)
            with self.p.db() as db:
                row = dict(db.execute("""SELECT * FROM org_events WHERE member_id=? AND peer_id=?
                    ORDER BY id DESC LIMIT 1""",(actor,peer)).fetchone())
                log = db.execute("SELECT thread FROM org_chat_log WHERE event_id=?",(row["id"],)).fetchone()
                start = db.execute("SELECT max(id) FROM org_events").fetchone()[0]+1
                keys = range(start,start+count)
                fields = list(row)
                db.executemany(f"INSERT INTO org_events({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                    (tuple(dict(row,id=k,unread=0,created_at=self.p.now-1000)[field] for field in fields) for k in keys))
                if log:
                    db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",((k,log[0]) for k in keys))

    def check_orientation(self):
        self.open_call()
        initial,small = self.measured(self.status)
        configurations = [self.setup(shared) for shared in (True,False)]
        self.archive(12000)
        for analyze in (False,True):
            if analyze:
                with self.p.db() as db:
                    db.execute("ANALYZE")
            current,work = self.measured(self.status)
            self.assertEqual(current,initial)
            self.assertLessEqual(work,small+60)
            self.assertEqual([self.setup(shared) for shared in (True,False)],configurations)

        # Keep the full contact packet for callers that actually consume activity.
        # A roster-only legacy entry without a mind remains outside contacts.
        with self.p.db() as db:
            for key,name,mind in (("orientation-current","Extra report",True),
                                  ("orientation-legacy","Missing mind",False)):
                db.execute(org_roster._INSERT,(key,self.actor,"engineering","staff",name,
                    "Review","Global","Helpful","Build",self.p.now))
                if mind:
                    db.execute("INSERT INTO org_minds(id) VALUES(?)",(key,))
            db.execute("DROP INDEX org_member_children")
        for private in (False,True):
            with store.database(self.p.path) as db:
                who = store.member(db,self.actor)
                contacts = org_brain._contacts(db,who)
                full = contacts[self.report]
                self.assertEqual(full["coached_at"],self.p.now-5000)
                self.assertEqual(full["signal"],"progress")
                self.assertEqual(full["relation"],"direct report")
                self.assertIn("artifacts",full)
                self.assertIn("pending",full)
                self.assertIn("orientation-current",contacts)
                self.assertNotIn("orientation-legacy",contacts)
                person = {}
                org_directory.orient(db,who,person,private=private)
                self.assertEqual(person["contacts"],[r["name"] for r in contacts.values()])
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_member_children'").fetchone())

        with self.assertRaises(ValueError):
            self.status(self.cam.agent)
        agent_arrival.voice(self.ada.agent,self.p.exchange,enabled=False)
        with self.assertRaises(ValueError):
            self.status()

    def test_signed_orientation_ignores_contact_activity_archive(self):
        self.check_orientation()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires temporary local Postgres.")
    def test_signed_orientation_postgres(self):
        self.use_postgres()
        self.check_orientation()
