"""Offline lexical history over an actor's own placement-scoped receipts."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import agent_messages as events, agent_observation_turn as attention, agent_recall
from studio.agent import Agent


class HistoryCorrections(TestCase):
    scope=("studio","reference","coordinator")

    def setUp(self):
        home=Path(self.enterContext(TemporaryDirectory()))
        self.agent=Agent.create(home/"worker","Reviewer")
        self.db=self.enterContext(self.agent.store(write=True))
        self.db.execute("CREATE TABLE arrival_link(singleton,origin,workspace,reference,member,state)")
        self.db.execute("INSERT INTO arrival_link VALUES(1,'test',?,?,?,'placed')",self.scope)

    @staticmethod
    def event(key,kind="progress",thread="dm:coordinator",**fields):
        return dict(id=key,at=key,name="Coordinator",sender="coordinator",title="Schedule",thread=thread,
                    kind=kind,text=f"Workshop update {key}.",**fields)

    def lookup(self):
        statements=[]
        self.db.set_trace_callback(statements.append)
        try:
            rows=attention.observations(self.db,self.agent,["studio_chat","studio_callbacks"],query="Workshop")
        finally:
            self.db.set_trace_callback(None)
        return rows,len(statements)

    def test_reply_count_does_not_multiply_history_queries(self):
        db=self.db
        events._store_observations(db,self.scope,[self.event(1,kind="message")]+
                                  [self.event(k) for k in range(2,1001)])
        plain,baseline=self.lookup()
        db.execute("UPDATE arrival_observations SET payload=json_set(payload,'$.reply_to',1) WHERE event>1")
        answers,queries=self.lookup()
        self.assertEqual([r["body"] for r in answers],[r["body"] for r in plain])
        self.assertEqual(queries,baseline)
        old=attention.pin_item(answers[0])
        events._store_observations(db,self.scope,[self.event(1001,kind="message",supersedes=1)])
        self.assertIsNone(attention.open_observation(db,self.agent,old))
        corrected,queries=self.lookup()
        self.assertEqual(queries,baseline)
        self.assertTrue(all(r["body"]["superseded_sources"]==[1] for r in corrected[1:]))
        db.execute("UPDATE arrival_observations SET payload=NULL WHERE event=1")
        recovered,queries=self.lookup()
        self.assertEqual(recovered,corrected)
        self.assertEqual(queries,baseline)
        page=agent_recall.page(db,"Workshop",agent=self.agent,limit=2)
        self.assertEqual(page["items"][1]["superseded_sources"],[1])

    def test_only_own_room_answers_have_correction_provenance(self):
        db=self.db
        room="group:5"
        events._store_observations(db,self.scope,[self.event(1,"group",room,superseded=True),
                                                 self.event(2,"group",room,reply_to=1)])
        db.execute("UPDATE arrival_observations SET payload=NULL WHERE event=1")
        # Older stores have no parent column. Passive quotes are never answers.
        db.execute("""CREATE TABLE arrival_observation_receipts(workspace,reference,member,event,
                    PRIMARY KEY(workspace,reference,member,event))""")
        _,baseline=self.lookup()
        events._store_observations(db,self.scope,[self.event(k,"group",room,reply_to=1) for k in range(3,1001)])
        quotes,queries=self.lookup()
        self.assertEqual(queries,baseline)
        self.assertTrue(all("superseded_sources" not in r["body"] for r in quotes))
        events._reply_receipt(db,self.scope,1000,parent=1,checksum="a"*64)
        answers,queries=self.lookup()
        self.assertEqual(queries,baseline)
        self.assertEqual(answers[0]["body"]["superseded_sources"],[1])
        self.assertEqual(answers[1:],quotes[1:])

    def test_failed_amendment_rolls_back_then_replay_invalidates_only_earlier_answers(self):
        db=self.db
        original=self.event(1,"message")
        answer=self.event(2,reply_to=1)
        changed=self.event(3,"message",supersedes=1)
        later=self.event(4,reply_to=1)
        unrelated=self.event(5,"handoff","pair:coordinator:peer",reply_to=1)
        events._store_observations(db,self.scope,[original,answer,later,unrelated])
        events._store_observations(db,("other",*self.scope[1:]),[original,changed])
        before,_=self.lookup()
        self.assertTrue(all("superseded_sources" not in r["body"] for r in before))
        selector=dict(query="Workshop",cursor="",open=[])
        page,pin=agent_recall.capture_page(db,self.agent,selector)
        db.execute("SAVEPOINT amendments")
        try:
            with self.assertRaisesRegex(ValueError,"original local correction changed"):
                events._store_observations(db,self.scope,[changed,dict(changed,id=6)])
        finally:
            db.execute("ROLLBACK TO amendments")
            db.execute("RELEASE amendments")
        self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),page)
        events._store_observations(db,self.scope,[changed],replay=True)
        with self.assertRaises(ValueError):
            agent_recall.restore_page(db,self.agent,selector,pin)
        fresh,_=self.lookup()
        self.assertEqual([(r["source_id"],r["body"]["superseded_sources"])
                          for r in fresh if "superseded_sources" in r["body"]],[(2,[1])])
        for row in fresh:
            self.assertEqual(attention.open_observation(db,self.agent,attention.pin_item(row)),row)
