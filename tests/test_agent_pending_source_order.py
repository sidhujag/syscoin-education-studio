"""Signed local inbox streams chronological source pages without sorting the backlog."""
from itertools import islice
import json
from unittest import TestCase

from studio import agent_messages, agent_observation_turn as attention, agent_store
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_unified_experience as experience


class PendingSourceOrder(TestCase):
    def test_dense_and_sparse_pending_sources_preserve_exact_scope_and_order(self):
        f=setup_fixture(self,experience.UnifiedExperience())
        dm,original,amended=f.seed_shared()
        f.seed_callback()
        with f.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            chat=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(dm,)).fetchone()[0])
            callback=json.loads(db.execute("""SELECT payload FROM arrival_observations WHERE
                workspace=? AND reference=? AND member=? AND """+agent_messages.OBSERVATION_CARD,scope).fetchone()[0])
            # Keep the actual signed originals and amendment relation. Add
            # durable local copies matching the same source envelopes, with
            # reverse event/time ordering, ties, and scarce callbacks.
            for i in range(6000):
                key=10000+i
                payload=dict(chat,id=key,at=1800000000+(6000-i)//3,
                    text="Synthetic queued observation "+str(i))
                if i%19==0:
                    payload.pop("at",None)
                db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,?)",
                    (*scope,key,agent_store.encode(payload),1800000200+i%2,1))
            for i in range(23):
                key=20000+i
                payload=dict(callback,id=key,at=1800000000+(i//3))
                db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,?)",
                    (*scope,key,agent_store.encode(payload),1800000200+i%2,1))
            db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,1)",
                ("other-workspace",*scope[1:],30000,agent_store.encode(dict(chat,id=30000,at=1)),1))
            db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,1)",
                (*scope,30001,None,1))
            db.execute("ANALYZE")

        def page(db, config):
            changes=db.total_changes
            ticks=[]
            db.set_progress_handler(lambda:ticks.append(1) or 0,100)
            try:
                stream=attention._pending_items(db,f.agent,config)
                try:
                    rows=list(islice(stream,20))
                finally:
                    stream.close()
            finally:
                db.set_progress_handler(None,0)
            self.assertEqual(db.total_changes,changes)
            return rows,len(ticks)

        def compare(*, dense):
            with f.agent.store() as db:
                for approved in (["studio_chat","studio_callbacks"],["studio_chat"],["studio_callbacks"]):
                    config=dict(observation_sources=approved)
                    whole=sorted(attention._items(db,f.agent,config),key=attention._chronological)
                    actual,ticks=page(db,config)
                    self.assertEqual(actual,whole[:20])
                    self.assertEqual(attention._pending_count(db,f.agent,config),len(whole))
                    self.assertEqual(attention._pending_exists(db,f.agent,config),bool(whole))
                    self.assertNotIn(30000,[i["source_id"] for i in actual])
                    self.assertNotIn(30001,[i["source_id"] for i in actual])
                    if dense:
                        # The first bounded body page should not sort all
                        # unprocessed rows even when only callbacks are approved.
                        self.assertLessEqual(ticks,120,(approved,ticks))
                    if len(approved)==2:
                        both=whole
                return both

        dense=compare(dense=True)
        self.assertGreater(len(dense),6000)
        self.assertCountEqual({i["source"] for i in dense},["studio_chat","studio_callbacks"])
        # Exact identity and withdrawal of a pending record are unchanged.
        retired=dense[0]
        self.assertFalse(f.agent.consume_observations([retired["id"]],retain=False)["retained"])
        self.assertEqual(f.agent.open_observations([retired["id"]])["items"],[])
        self.assertEqual(len(compare(dense=True)),len(dense)-1)
        with f.agent.store(write=True) as db:
            # Retain thousands of already considered copies; only the same
            # exact newest subset remains pending in this placement.
            db.execute("""UPDATE arrival_observations SET pending=0 WHERE workspace=? AND reference=? AND member=?
                AND event BETWEEN 10000 AND 15970""",scope)
            db.execute("ANALYZE")
        sparse=compare(dense=False)
        self.assertLess(len(sparse),100)
        self.assertFalse(any(i["id"]==retired["id"] for i in sparse))
        with f.agent.store() as db:
            rows=list(attention.iter_observations(db,f.agent,["studio_chat"]))
            self.assertTrue(any(i["source_id"]==amended for i in rows))
            old=next(i for i in rows if i["source_id"]==original)
            self.assertTrue(old["body"].get("superseded"))
