"""Exact independent identity reads never classify a retired actor as hosted."""
from contextlib import nullcontext
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless

from studio import agent_arrival, agent_messages, cloud_view, org_arrival_mail, org_store, org_voice_access, organization
from tests.peer_workspace import peer_workspace
from tests.test_event_replay_scale import instruction_count


class ExternalIdentity(TestCase):
    def test_current_snapshot_and_owner_message_skip_retired_roster(self):
        self._exact(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_snapshot_and_owner_message_postgres(self):
        self._exact(postgres=True)

    def _exact(self, *, postgres):
        w=self.enterContext(peer_workspace(postgres=postgres))
        actor,retired=w.members
        agent_arrival.call(w.agents[1],"leave",{},w.transport)
        def sample(db):
            # Actual owner-side message route, with the test's write rolled
            # back so the same original response can be compared exactly.
            def dm():
                sequence,called=db.execute("SELECT last_value,is_called FROM org_events_id_seq").fetchone()
                db.execute("SAVEPOINT exact_message")
                try:
                    return organization._modify(db,org_store.settings(db),dict(action="message",member_id=actor,
                        body="Check the exact independent receiver."),w.now)
                finally:
                    db.execute("ROLLBACK TO exact_message")
                    db.execute("RELEASE exact_message")
                    # Same counterfactual sample identity, not production rollback semantics.
                    db.execute("SELECT setval('org_events_id_seq',%s,%s)",(sequence,called))
            message,work=instruction_count(db,dm)
            swarm=SimpleNamespace(db_path=SimpleNamespace(org_database=lambda write=False:nullcontext(db)))
            snapshot,ticks=instruction_count(db,lambda:cloud_view.snapshot(swarm,w.now,owner=True))
            return (message,snapshot),work,ticks
        with w.db(write=True) as db:
            self.assertEqual(org_arrival_mail.external(db,[actor,retired,"unknown"]),{actor,retired})
            self.assertTrue(org_arrival_mail.any_external(db))
            call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                VALUES('retired-call',%s,'Meet','engineering',%s,%s,'ended',1,'fixture') RETURNING *""",
                (retired,w.now-120,w.now-60)).fetchone()
            self.assertFalse(org_voice_access.current(db,call,"fixture"))
            baseline,dm_small,snapshot_small=sample(db)
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Former role','Global','','',0,1,2)""",
                ((f"archive-{i}","coordinator",f"Archived agent {i}") for i in range(12000)))
            self.assertEqual(org_arrival_mail.external(db,[actor,retired,"archive-11999","unknown"]),
                             {actor,retired,"archive-11999"})
            self.assertEqual(org_arrival_mail.external(db,[]),set())
            current,dm_large,snapshot_large=sample(db)
            self.assertEqual(current,baseline)
            self.assertLess(dm_large,dm_small+50)
            self.assertLess(snapshot_large,snapshot_small+100)
            # The old read-only schema must still classify the same identities.
            db.execute("DROP INDEX org_active_role")
            self.assertEqual(sample(db)[0],baseline)
        with w.db() as db:
            version=org_store.settings(db)["version"]
        event=organization.act(w.service.swarm,dict(action="message",request_id="exact-current-dm",version=version,
            member_id=actor,body="Check the exact independent receiver."),now=w.now)["event_id"]
        replay=agent_messages.events(w.agents[0],w.transport,after=0)
        self.assertEqual([m["text"] for m in replay["events"] if m["id"]==event],
                         ["Check the exact independent receiver."])
