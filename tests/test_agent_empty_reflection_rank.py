"""No retired receipt scan when private reflection ranking has no rows."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_memory, agent_store
from studio.agent import Agent


class EmptyReflectionRank(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker", "Local reader")
        self.agent.memory(enabled=True)

    def model(self, key, *, retired, actor=None):
        source = dict(own_context={})
        if retired:
            source["own_retired"] = 1
        return (actor or self.agent.actor, key, "Local check", "ordinary", "private", 0,
                100, "completed", "Synthetic words.", agent_store.encode(source),
                "usage-"+(actor or self.agent.actor)+"-"+key, "[]")

    def models(self, db, records):
        agent_inference.install(db)
        db.executemany("""INSERT INTO agent_model_runs(actor,request_id,objective,kind,scope,delegate,
            started,state,text,proposed,usage_ref,tools) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", records)

    def read(self, db, mode):
        before=db.total_changes
        sql=[]
        db.set_trace_callback(sql.append)
        try:
            with patch.object(agent_memory,"digest",wraps=agent_memory.digest) as hashed:
                if mode=="review":
                    ids=[row["id"] for row in agent_memory.review(db,"review")]
                else:
                    context=agent_memory.profile(db,1000,[{"title":"review"}])
                    ids=context.perspectives()
                count=sum(isinstance(c.args[0],list) and len(c.args[0])==2 and c.args[0][0]=="reflection"
                          for c in hashed.call_args_list)
        finally:
            db.set_trace_callback(None)
        self.assertEqual(db.total_changes,before)
        return ids,count,sum("own_retired" in statement for statement in sql)

    def test_empty_review_and_automatic_profile_do_not_scan_retired_receipts(self):
        with self.agent.store(write=True) as db:
            self.models(db,(self.model("archive-"+str(i),retired=True) for i in range(6000)))
            db.execute("ANALYZE")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_insights").fetchone()[0],0)
        with self.agent.store() as db:
            for mode in ("review","profile"):
                with self.subTest(mode=mode):
                    self.assertEqual(self.read(db,mode),([],0,0))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],6000)

    def test_nonempty_ranking_still_checks_exact_retired_producer_and_actor(self):
        active=agent_memory.digest(["reflection","active"])
        retired=agent_memory.digest(["reflection","retired"])
        with self.agent.store(write=True) as db:
            self.models(db,[self.model("active",retired=False),
                            self.model("active",retired=True,actor="other"),
                            self.model("retired",retired=True)])
            # Retaining a projected lesson cannot revive its retired paid
            # producer, nor can a different actor's same request retire ours.
            for key,body in ((active,"Review the current evidence."),(retired,"Review the withdrawn evidence.")):
                tags=agent_store.encode(sorted(agent_memory._terms("review "+body)))
                db.execute("""INSERT INTO agent_insights
                    VALUES(?, 'personal','review',?,'',1,100,100,0,0,'{}','[]',?,'',0)""",(key,body,tags))
        with self.agent.store() as db:
            for mode in ("review","profile"):
                with self.subTest(mode=mode):
                    ids,hashes,queries=self.read(db,mode)
                    self.assertEqual(ids,[active])
                    self.assertEqual((hashes,queries),(1,1))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_insights").fetchone()[0],2)
