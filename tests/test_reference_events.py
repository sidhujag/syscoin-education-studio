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
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],0)
        with patch.object(agent_messages,"_acknowledge_events",side_effect=RuntimeError("Local rollback")):
            with self.assertRaises(RuntimeError):
                agent_messages.catch_up(self.agent,self.team.exchange)
        self.assertEqual(agent_messages.observations(self.agent)["items"],[])
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        restarted=type(self.agent)(self.agent.path)
        first=agent_messages.observations(restarted)
        second=agent_messages.observations(restarted, after=first["items"][-1]["id"])
        self.assertEqual([e["id"] for e in first["items"]+second["items"]],ids)
        self.assertEqual((first["pending"],first["acknowledged"]),(len(ids),ids[-1]))
        self.assertEqual(agent_messages.catch_up(restarted,self.team.exchange),"caught_up")
        self.assertEqual(agent_messages.observations(restarted)["pending"],len(ids))
        history=restarted.history("Workshop summary")
        self.assertTrue(any(e["source"]=="studio_chat" for e in history["personal"]["items"]))
        with restarted.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations").fetchone()[0],len(ids))
            self.assertEqual(db.execute("SELECT count(*) FROM memories").fetchone()[0],0)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=? AND kind='message' AND unread=1",
                                        (self.actor,)).fetchone()[0],22)

    def test_paused_work_still_replays_current_conversations_and_resumes_without_loss(self):
        room=self.room()
        before=self.dm("Before work pauses.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.team.share(False)
        paused_dm=self.dm("We can still discuss the plan.")
        paused_group=self.post(room,"A message while work is paused.")
        # The owner can speak with another audience; the placed agent must
        # never receive those messages just because it can read while paused.
        hidden=self.act("message",member_id="coordinator",body="Only for the coordinator.")["event_id"]
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        paused=agent_messages.observations(self.agent)
        self.assertEqual([i["id"] for i in paused["items"]],[before,paused_dm,paused_group])
        self.assertNotIn(hidden,[i["id"] for i in paused["items"]])
        self.assertEqual(agent_messages.poll(self.agent,self.team.exchange)["result"]["messages"],[])
        # Passive read cannot authorize an outbound action or imply a new
        # paid turn when the owner has stopped shared work.
        with self.assertRaises(ValueError):
            agent_arrival.call(self.agent,"post",dict(to="coordinator",subject="Update",body="Not while paused",
                needs_reply=False,operation="paused-write"),self.team.exchange)
        self.team.share(True)
        resumed=self.post(room,"Work resumed.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        all_items=agent_messages.observations(self.agent)
        self.assertEqual([i["id"] for i in all_items["items"]],[before,paused_dm,paused_group,resumed])
        self.assertEqual(all_items["acknowledged"],resumed)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(paused_dm,)).fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Not while paused'").fetchone())

    def test_pause_does_not_widen_group_audience_or_rejoin_history(self):
        other=self.team.submit("Ana")
        self.team.call(self.team.decision(operation="place-ana"))
        other_id=agent_arrival.call(other,"status",{},self.team.exchange)["member"]
        room=self.act("create_group",title="Separate audience",members=["coordinator",self.actor,other_id])["group_id"]
        before=self.post(room,"Original participant message.")
        self.team.share(False)
        self.act("remove_group",group_id=room,revision=1,members=[self.actor])
        hidden=self.act("group_message",group_id=room,revision=2,body="Private to remaining participants.")["event_id"]
        own=self.dm("Private message for the removed participant.")
        page=agent_messages.events(self.agent,self.team.exchange,after=before-1)
        ids=[e["id"] for e in page["events"]]
        self.assertIn(own,ids)
        self.assertNotIn(before,ids)
        self.assertNotIn(hidden,ids)
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.act("add_group",group_id=room,revision=2,members=[self.actor])
        new=self.act("group_message",group_id=room,revision=3,body="Current participants again.")["event_id"]
        self.team.share(True)
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.assertEqual([i["id"] for i in agent_messages.observations(self.agent)["items"]],[own,new])
        page=agent_messages.events(self.agent,self.team.exchange,after=before-1)
        ids=[e["id"] for e in page["events"]]
        self.assertIn(new,ids)
        self.assertNotIn(before,ids)
        self.assertNotIn(hidden,ids)

    def test_signed_external_history_matches_current_authored_replay(self):
        from studio import sdk, org_arrivals
        from tests.test_peer_placement import PROFILE
        with self.team.db() as db:
            token = org_arrivals.invite(db, self.team.now, batch=self.team.batch)
        client = sdk.Client.create(self.team.root/"external", self.team.exchange)
        client.join(token, dict(PROFILE, name="External"))
        self.team.call(self.team.decision(operation="place-external"))
        recipient = client.status()["member"]
        visible = self.act("message", member_id=recipient,
                           body="Review Project #123 tomorrow.")["event_id"]
        hidden = self.dm("Review Project #123 for a separate recipient.")
        with self.assertRaises(ValueError):
            self.act("message", member_id=recipient, body="api_key="+"x"*32)
        page = client.history("Project #123", person="owner")
        self.assertEqual([r["id"] for r in page["items"]], [visible])
        self.assertNotIn(hidden, [r["id"] for r in client.events(after=0)["events"]])
        self.assertIn(visible, [r["id"] for r in client.events(after=0)["events"]])

    def test_full_backlog_pauses_replay_without_discard_and_explicit_retention(self):
        ids=[self.dm(f"Number {i}?") for i in range(5)]
        with patch.object(agent_messages,"_OBSERVATION_BACKLOG",3):
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"full")
            page=agent_messages.observations(self.agent)
            self.assertTrue(page["full"])
            self.assertEqual([i["id"] for i in page["items"]],ids[:3])
            self.assertEqual(page["acknowledged"],ids[2])
            self.assertEqual(agent_messages.consume_observations(self.agent, [ids[0]]),dict(pending=2,retained=True))
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"full")
            self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],ids[3])
            agent_messages.consume_observations(self.agent, [ids[1]],retain=False)
            self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
            self.assertEqual([i["id"] for i in agent_messages.observations(self.agent)["items"]],ids[2:])
            retained=[i["id"] for i in agent_messages.observations(self.agent, pending=False)["items"]]
            self.assertEqual(retained,[ids[0],*ids[2:]])
            # A repeated current inbox poll cannot undo explicit local discard.
            agent_messages.poll(self.agent,self.team.exchange,observe=True)
            self.assertNotIn(ids[1],[i["id"] for i in agent_messages.observations(self.agent, pending=False)["items"]])

    def test_current_private_message_keeps_exact_raw_replay_after_reply(self):
        key=self.dm("Private owner question?")
        receipt=agent_messages.poll(self.agent,self.team.exchange,observe=True)
        msg,=receipt["result"]["messages"]
        self.assertEqual(msg["id"],key)
        self.assertEqual([e["text"] for e in agent_messages.observations(self.agent)["items"]],["Private owner question?"])
        agent_messages.deliver(self.agent,key,"Checked.",self.team.exchange,source=msg["source"])
        self.assertIn(key,[e["id"] for e in agent_messages.events(self.agent,self.team.exchange)["events"]])
        from studio import org_agent_history
        with self.team.db() as db:
            self.assertNotIn(key,[e["id"] for e in org_agent_history.page(db,self.team.now,self.actor,"")["items"]])
        agent_messages.catch_up(self.agent,self.team.exchange)
        copies=[e for e in agent_messages.observations(self.agent, pending=False)["items"] if e["id"]==key]
        self.assertEqual(len(copies),1)
        self.assertEqual(copies[0]["text"],"Private owner question?")
        self.assertEqual(agent_messages.consume_observations(self.agent, [key],retain=False)["retained"],False)

    def test_timed_poll_and_startup_hook_catch_up_without_paid_turn(self):
        key=self.dm("Observe while away.")
        class Fleet(agent_cloud.Fleet):
            def slot(_,name): return self.agent.path
        fleet=Fleet(None,None)
        def local_run(*args, **kwargs):
            self.assertEqual(agent_messages.observations(self.agent)["items"], [])
            return {"state": "working"}

        with patch.object(type(self.agent),"run",side_effect=local_run) as run, \
                patch.object(agent_cloud,"_studio_turn",side_effect=AssertionError("No Studio turn")):
            self.assertEqual(fleet.tick(["Ria"],mail=True,peers={"Ria":self.team.exchange}),{"Ria":"working"})
            run.assert_called_once()
        self.assertEqual(agent_messages.observations(self.agent)["items"][0]["id"],key)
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
        self.assertEqual(agent_messages.observations(self.agent)["items"],[])
        self.assertFalse(any(packet["action"]=="deliver" for packet in self.team.sent))
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(key,)).fetchone()[0],1)
        # The original message remains eligible for a new local capture.
        agent_messages.poll(self.agent,self.team.exchange,observe=True)
        self.assertEqual(agent_messages.observations(self.agent)["items"][0]["id"],key)
