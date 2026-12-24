"""Reference-only local copies. No provider, forced reflection or semantic ack."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_cloud, agent_messages, agent_online, agent_arrival, org_store, organization
from tests import test_peer_placement


class LocalObservations(TestCase):
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.agent=t.submit("Ria")
        t.call(t.decision())
        self.actor=agent_arrival.call(self.agent,"status",{},t.exchange)["member"]
        t.service.swarm.model_provider="local"

    def act(self,action,**fields):
        self.team.now+=1
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        return organization.act(self.team.service.swarm,
            dict(action=action,version=version,request_id=f"event_{self.team.now}",**fields),
            now=self.team.now)

    def dm(self,text):
        return self.act("message",member_id=self.actor,body=text)["event_id"]

    def room(self):
        return self.act("create_group",title="Workshop",members=["coordinator",self.actor])["group_id"]

    def post(self,room,body):
        return self.act("group_message",group_id=room,revision=1,body=body)["event_id"]

    def test_restart_exact_local_copies_and_recall_without_semantic_ack(self):
        ids=[]
        room=self.room()
        for i in range(22):
            ids.append(self.dm(f"Relay question {i}?"))
            if i%5==0:
                ids.append(self.post(room,f"Workshop summary {i}."))
        def lost(packet):
            self.team.exchange(packet)
            raise TimeoutError("Lost page")
        with self.assertRaises(TimeoutError):
            agent_messages.catch_up(self.agent,lost)
        self.assertEqual(self.agent.observations()["acknowledged"],0)
        with patch.object(agent_messages,"_acknowledge_events",side_effect=RuntimeError("Local rollback")):
            with self.assertRaises(RuntimeError):
                agent_messages.catch_up(self.agent,self.team.exchange)
        self.assertEqual(self.agent.observations()["items"],[])
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        restarted=type(self.agent)(self.agent.path)
        first=restarted.observations()
        second=restarted.observations(after=first["items"][-1]["id"])
        self.assertEqual([e["id"] for e in first["items"]+second["items"]],ids)
        self.assertEqual((first["pending"],first["acknowledged"]),(len(ids),ids[-1]))
        self.assertEqual(agent_messages.catch_up(restarted,self.team.exchange),"caught_up")
        self.assertEqual(restarted.observations()["pending"],len(ids))
        history=restarted.history("Workshop summary")
        self.assertTrue(any(e["source"]=="studio observation" for e in history["personal"]["items"]))
        with restarted.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations").fetchone()[0],len(ids))
            self.assertEqual(db.execute("SELECT count(*) FROM memories").fetchone()[0],0)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=? AND kind='message' AND unread=1",
                                        (self.actor,)).fetchone()[0],22)

    def test_full_backlog_pauses_replay_without_discard_and_explicit_retention(self):
        ids=[self.dm(f"Number {i}?") for i in range(5)]
        with patch.object(agent_messages,"_OBSERVATION_BACKLOG",3):
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"full")
            page=self.agent.observations()
            self.assertTrue(page["full"])
            self.assertEqual([i["id"] for i in page["items"]],ids[:3])
            self.assertEqual(page["acknowledged"],ids[2])
            self.assertEqual(self.agent.consume_observations([ids[0]]),dict(pending=2,retained=True))
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"full")
            self.assertEqual(self.agent.observations()["acknowledged"],ids[3])
            self.agent.consume_observations([ids[1]],retain=False)
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
            self.assertEqual([i["id"] for i in self.agent.observations()["items"]],ids[2:])
            retained=[i["id"] for i in self.agent.observations(pending=False)["items"]]
            self.assertEqual(retained,[ids[0],*ids[2:]])
            # A repeated current inbox poll cannot undo explicit local discard.
            agent_messages.poll(self.agent,self.team.exchange,observe=True)
            self.assertNotIn(ids[1],[i["id"] for i in self.agent.observations(pending=False)["items"]])

    def test_current_private_message_keeps_exact_raw_replay_after_reply(self):
        key=self.dm("Private owner question?")
        receipt=agent_messages.poll(self.agent,self.team.exchange,observe=True)
        msg,=receipt["result"]["messages"]
        self.assertEqual(msg["id"],key)
        self.assertEqual([e["text"] for e in self.agent.observations()["items"]],["Private owner question?"])
        agent_messages.deliver(self.agent,key,"Checked.",self.team.exchange,source=msg["source"])
        self.assertIn(key,[e["id"] for e in agent_messages.events(self.agent,self.team.exchange)["events"]])
        from studio import org_agent_history
        with self.team.db() as db:
            self.assertNotIn(key,[e["id"] for e in org_agent_history.page(db,self.team.now,self.actor,"")["items"]])
        agent_messages.catch_up(self.agent,self.team.exchange)
        copies=[e for e in self.agent.observations(pending=False)["items"] if e["id"]==key]
        self.assertEqual(len(copies),1)
        self.assertEqual(copies[0]["text"],"Private owner question?")
        self.assertEqual(self.agent.consume_observations([key],retain=False)["retained"],False)

    def test_timed_poll_and_startup_hook_catch_up_without_paid_turn(self):
        key=self.dm("Observe while away.")
        class Fleet(agent_cloud.Fleet):
            def slot(_,name): return self.agent.path
        fleet=Fleet(None,None)
        def local_run(*args, **kwargs):
            self.assertEqual(self.agent.observations()["items"], [])
            return {"state": "working"}

        with patch.object(type(self.agent),"run",side_effect=local_run) as run, \
                patch.object(agent_cloud,"_studio_turn",side_effect=AssertionError("No Studio turn")):
            self.assertEqual(fleet.tick(["Ria"],mail=True,peers={"Ria":self.team.exchange}),{"Ria":"working"})
            run.assert_called_once()
        self.assertEqual(self.agent.observations()["items"][0]["id"],key)
        args=SimpleNamespace(mail=True,mail_tools=False,resources=False,participate=0,
                             allow_paid_participation=False,oversee_participation=False)
        with patch.object(agent_cloud,"_observe_mail",return_value="caught_up") as observe,              patch.object(agent_cloud,"_studio_turn",return_value="idle"):
            self.assertEqual(agent_online._answer(fleet,"Ria",None,"all",args,None),"idle")
            observe.assert_called_once()
            self.assertEqual(observe.call_args.args[0].identity,self.agent.identity)

    def test_uncommitted_inbox_copy_never_claims_receipt_or_sends_reply(self):
        from studio import agent_arrival_mail
        key=self.dm("Important current question?")
        with patch.object(agent_messages,"_store_observations",side_effect=RuntimeError("Disk failed")):
            with self.assertRaises(RuntimeError):
                agent_arrival_mail.run_one(self.agent,self.team.exchange,automatic=True)
        self.assertEqual(self.agent.observations()["items"],[])
        self.assertFalse(any(packet["action"]=="deliver" for packet in self.team.sent))
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(key,)).fetchone()[0],1)
        # The original message remains eligible for a new local capture.
        agent_messages.poll(self.agent,self.team.exchange,observe=True)
        self.assertEqual(self.agent.observations()["items"][0]["id"],key)
