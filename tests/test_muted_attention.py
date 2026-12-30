"""Private recipient notification preferences, not filters on agent cognition."""
import os
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_chat, agent_messages, agent_models, agent_iterative
from studio import agent_observation_turn as attention
from studio.agent import Agent
from tests import test_agent_unified_experience as fixture
from tests.native_work_fixture import NativeMemoryFixture


class Cases:
    def setup(self, cls):
        self.f=f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.agent=f.agent
        self.chat=agent_chat.Client(self.agent,f.transport)
        self.peer=f.team.invite(f.team.load())
        f.team.place()
        self.member=agent_arrival.call(self.peer,"status",{},f.transport)["member"]
        self.contact=next(c for c in self.chat.contacts()["items"] if c["id"]==self.member)
        self.agent.continuation(dict(route=fixture.ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        f.catch()
        with self.agent.store() as db:
            prior=[i["id"] for i in attention.iter_observations(db,self.agent,["studio_chat"]) if i["pending"]]
        if prior:
            attention.consume(self.agent,prior,retain=True)

    def post(self,text,key,*,request=False):
        reply=agent_messages.post(self.peer,"coordinator",text,self.f.transport,operation=key,needs_reply=request)
        return reply["result"]["event"]

    def pending(self):
        with self.agent.store() as db:
            return {i["source_id"]:i for i in attention.iter_observations(db,self.agent,["studio_chat"]) if i["pending"]}

    def test_muted_offline_backlog_and_old_receipt_do_not_wake_after_unmute(self):
        self.chat.preference(self.contact,"muted",operation="mute")
        first=self.post("A quiet FYI.","quiet-fyi")
        second=self.post("A quiet question.","quiet-question",request=True)
        msg=next(m for m in agent_messages.poll(self.agent,self.f.transport)["result"]["messages"] if m["id"]==second)
        self.assertTrue(msg["manual_only"])
        self.assertFalse(any("quiet" in e for e in agent_messages.events(self.peer,self.f.transport,after=0)["events"]))
        self.chat.preference(self.contact,"normal",operation="unmute")
        msg=next(m for m in agent_messages.poll(self.agent,self.f.transport)["result"]["messages"] if m["id"]==second)
        self.assertTrue(msg["manual_only"])  # No retroactive automatic reply.
        # Same historical receipt, no change to current setting.
        self.assertEqual(self.chat.receipt("mute"),dict(member=self.member,preference="muted"))
        self.f.catch()
        self.agent=Agent(self.agent.path)
        self.assertEqual(set(self.pending()),{first,second})
        self.assertTrue(all(i.get("quiet") for i in self.pending().values()))
        self.assertIn("quiet FYI",str(self.agent.history("quiet FYI")))
        with patch.object(agent_models,"complete") as model:
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()
        newest=self.f.owner("message",member_id="coordinator",body="A new ordinary project update.")["event_id"]
        self.f.catch()
        self.assertNotIn("quiet",self.pending()[newest])
        # Retry the old mute with the same exact original request.
        self.chat.preference(self.contact,"muted",operation="mute")
        self.assertNotIn("preference",next(c for c in self.chat.contacts()["items"] if c["id"]==self.member))
        self.assertNotIn("quiet",self.pending()[newest])
        self.assertEqual(attention.wake(self.agent),"ready")
        def consider(route,prompt,**kw):
            items=json.loads(prompt)["local_observations"]
            self.assertEqual({i["text"] for i in items},
                {"A quiet FYI.","A quiet question.","A new ordinary project update."})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True) for item in items])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            self.assertEqual(self.agent.run()["state"],"completed")
            model.assert_called_once()
        self.assertEqual(attention.wake(self.agent),"idle")
        # Clear one ordinary unread slot by a deliberate acknowledgement.
        agent_messages.poll(self.agent,self.f.transport)
        agent_messages.deliver(self.agent,first,"",self.f.transport)
        newer=self.post("New from the unmuted colleague.","normal-peer",request=True)
        msg=next(m for m in agent_messages.poll(self.agent,self.f.transport)["result"]["messages"] if m["id"]==newer)
        self.assertTrue(msg["can_reply"])
        self.assertFalse(msg.get("manual_only"))
        self.f.catch()
        self.assertNotIn("quiet",self.pending()[newer])
        self.assertEqual(self.chat.receipt("mute"),dict(member=self.member,preference="muted"))
        self.assertNotIn("quiet",self.pending()[newer])
        self.assertEqual(attention.wake(self.agent),"ready")

    def test_mute_existing_pending_cancels_only_unspent_automatic_trigger(self):
        event=self.post("An originally ordinary pending message.","normal-pending")
        self.f.catch()
        old=self.pending()[event]
        self.assertEqual(attention.wake(self.agent),"ready")
        self.chat.preference(self.contact,"muted",operation="mute-pending")
        self.agent=Agent(self.agent.path)
        fresh=self.pending()[event]
        self.assertTrue(fresh["quiet"])
        self.assertEqual(attention.pin_item(old),attention.pin_item(fresh))
        self.assertEqual(old["body"],fresh["body"])
        with patch.object(agent_models,"complete") as model:
            self.assertEqual(self.agent.run()["state"],"help")
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()
        # The current agent can explicitly consider the same page.
        with self.agent.store(write=True) as db:
            policy=agent_iterative._standing(db)
            base=json.loads(policy["config"])
            plan=attention.plan(db,self.agent,fixture.ROUTE,base["routes"][fixture.ROUTE])
            self.assertTrue(plan)
            goal=attention.queue(db,self.agent,dict(attention=plan,route=fixture.ROUTE,effort="low",
                generation=base["routes"][fixture.ROUTE]),"deliberate-review")
            self.assertTrue(goal)
        def consider(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertEqual(item["text"],"An originally ordinary pending message.")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            result=self.agent.run(goal=goal)
            self.assertEqual(result["state"],"completed")
            model.assert_called_once()
        self.assertIn("originally ordinary",str(self.agent.history("originally ordinary")))

    def test_lost_preference_ack_recovers_current_quiet_without_reexecution(self):
        event=self.post("Pending ordinary delivery.","before-mute")
        self.f.catch()
        self.assertNotIn("quiet",self.pending()[event])
        def lose(packet):
            result=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost preference acknowledgment.")
            return result
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="mute-lost")
        self.agent=Agent(self.agent.path)
        chat=agent_chat.Client(self.agent,self.f.transport)
        self.assertEqual(attention.wake(self.agent),"idle")
        self.assertEqual(chat.receipt("mute-lost"),dict(member=self.member,preference="muted"))
        self.assertTrue(self.pending()[event]["quiet"])
        with patch.object(agent_models,"complete") as model:
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()

    def _old_replay_preference(self, *, after_dispatch):
        def lose(packet):
            result=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost signed preference response.")
            return result
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="replay-mute")
        with self.agent.store() as db:
            stamp=agent_messages.replay_binding(db,self.agent)
            self.assertIn(self.member,agent_messages._quiet_intents(db,agent_messages._scope(db)))
        reads=[]
        original=agent_chat.Client.__init__

        def retire():
            self.agent.pause()
            self.agent.resume()

        def init(client,*args,**kwargs):
            if not after_dispatch:
                retire()
            original(client,*args,**kwargs)

        def send(packet):
            reads.append((packet["action"],packet["data"].get("action")))
            result=self.f.transport(packet)
            if after_dispatch and reads[-1]==("chat","contacts"):
                retire()
            return result
        send.studio_origin=self.f.transport.studio_origin
        with patch.object(agent_chat.Client,"__init__",init):
            with self.assertRaises(ValueError):
                agent_messages.catch_up(self.agent,send,expected=stamp)
        self.assertEqual(reads,[("chat","contacts")] if after_dispatch else [])
        with self.agent.store() as db:
            self.assertIn(self.member,agent_messages._quiet_intents(db,agent_messages._scope(db)))
        # Fresh ordinary catch-up may still settle the original signed mute.
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.transport),"caught_up")
        with self.agent.store() as db:
            self.assertNotIn(self.member,agent_messages._quiet_intents(db,agent_messages._scope(db)))

    def test_old_replay_cannot_open_contacts_after_epoch_changes(self):
        self._old_replay_preference(after_dispatch=False)

    def test_old_replay_cannot_apply_contacts_after_epoch_changes(self):
        self._old_replay_preference(after_dispatch=True)

    def test_lost_mute_ack_fences_old_automatic_goal_before_and_after_normal_catchup(self):
        event=self.post("An already pending ordinary message.","pending-old-goal")
        self.f.catch()
        original=attention.queue
        # This is the original automatic allocator's exact deterministic
        # operation, without an explicit attention_automatic config flag.
        with patch.object(attention,"queue",side_effect=lambda db,agent,run,key,**kw:
                          original(db,agent,run,key)):
            self.assertEqual(attention.wake(self.agent),"ready")
        with self.agent.store() as db:
            row=db.execute("""SELECT g.id,l.config FROM goals g JOIN agent_goal_loops l ON l.goal=g.id
                WHERE g.state='loop_ready'""").fetchone()
            goal=row["id"]
            self.assertNotIn("attention_automatic",json.loads(row["config"]))
        def lose(packet):
            reply=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost signed mute response.")
            return reply
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="mute-before-old-goal")
        self.agent=Agent(self.agent.path)
        with patch.object(agent_models,"complete") as model:
            result=self.agent.run(goal=goal)
            model.assert_not_called()
            self.assertEqual(result["state"],"ready")
            self.assertEqual(attention.wake(self.agent),"idle")
        newer=self.post("New quiet delivery before catchup.","quiet-before-catch")
        self.f.catch()
        self.assertTrue(self.pending()[event]["quiet"])
        self.assertTrue(self.pending()[newer]["quiet"])
        from studio import agent_local
        with patch.object(agent_local,"now",return_value=agent_local.now()+31),patch.object(agent_models,"complete") as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"help")
            model.assert_not_called()
            self.assertEqual(attention.wake(self.agent),"idle")
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))

    def test_rejected_mute_intent_clears_only_after_newer_signed_current_contacts(self):
        event=self.post("An ordinary update before a rejected mute.","before-rejected-mute")
        self.f.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        with self.agent.store() as db:
            goal=db.execute("SELECT id FROM goals WHERE state='loop_ready'").fetchone()[0]
        def reject(packet):
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Synthetic connection interruption before submit.")
            return self.f.transport(packet)
        reject.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,reject).preference(self.contact,"muted",operation="unsubmitted-mute")
        self.agent=Agent(self.agent.path)
        with patch.object(agent_models,"complete") as model:
            result=self.agent.run(goal=goal)
            model.assert_not_called()
            self.assertEqual(result["state"],"ready")
        # A definitive server rejection (stale exact seat) likewise cannot
        # silently turn into a standing mute.
        with self.assertRaises(ValueError):
            agent_chat.Client(self.agent,self.f.transport).preference(dict(self.contact,seat="0"*64),
                        "muted",operation="stale-seat-mute")
        contacts=agent_chat.Client(self.agent,self.f.transport).contacts()
        self.assertNotIn("current_preferences",contacts)
        self.assertNotIn("preference",next(c for c in contacts["items"] if c["id"]==self.member))
        self.assertNotIn("quiet",self.pending()[event])
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))
        def consider(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertEqual(item["text"],"An ordinary update before a rejected mute.")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        from studio import agent_local
        with patch.object(agent_local,"now",return_value=agent_local.now()+31),patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            model.assert_called_once()

    def test_retired_contact_does_not_reopen_its_pending_quiet_backlog(self):
        event=self.post("A colleague's last message.","last-before-retire")
        self.f.catch()
        def lose(packet):
            reply=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost mute acknowledgement.")
            return reply
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="last-mute")
        agent_arrival.call(self.peer,"leave",{},self.f.transport)
        self.f.catch()
        self.assertTrue(self.pending()[event]["quiet"])
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_unresolved_mute_does_not_block_other_sources_or_cognition(self):
        self.post("The muted colleague's update.","unknown-mute-mixed")
        self.f.owner("message",member_id="coordinator",body="An independent owner cue.")
        self.f.catch()
        def lose(packet):
            reply=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost mute acknowledgment.")
            return reply
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="mixed-mute-lost")
        self.agent=Agent(self.agent.path)
        self.assertEqual(attention.wake(self.agent),"ready")
        def consider(route,prompt,**kw):
            items=json.loads(prompt)["local_observations"]
            self.assertEqual({i["text"] for i in items},{"The muted colleague's update.","An independent owner cue."})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True) for item in items])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            self.assertEqual(self.agent.run()["state"],"completed")
            model.assert_called_once()

    def test_large_contact_recovery_reopens_only_exact_unresolved_peer(self):
        from studio import org_arrival_mail
        first=self.post("Pending ordinary delivery.","large-pending")
        self.f.catch()
        requests=[]
        def lost(packet):
            requests.append(packet)
            reply=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost committed preference receipt.")
            return reply
        lost.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lost).preference(self.contact,"muted",operation="large-mute")
        with self.f.team.db() as db:
            sample=db.execute("SELECT batch,placed,expires FROM org_arrivals WHERE member=%s",(self.member,)).fetchone()
            n=1800
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,personality,interests,active,created_at)
                VALUES(%s,'coordinator','studio','staff',%s,'Developer','Global','','',1,%s)""",
                ((f"scale-peer-{i:04}",f"Scale colleague {i:04}",sample["placed"]) for i in range(n)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key,placed)
                VALUES(%s,'placed',%s,%s,%s,%s,%s,%s,%s)""",
                ((sample["batch"],f"scale-peer-{i:04}",f"scale-ref-{i:04}","synthetic",sample["expires"],
                    f"{i+1:032x}",f"{i+1:064x}",sample["placed"]) for i in range(n)))
        fresh=self.f.owner("message",member_id="coordinator",body="Independent owner cue after restart.")["event_id"]
        self.agent=Agent(self.agent.path)
        with patch.object(org_arrival_mail,"_contact_roster",wraps=org_arrival_mail._contact_roster) as roster:
            self.assertEqual(agent_messages.catch_up(self.agent,lost),"caught_up")
        self.assertEqual([call.kwargs.get("ids") for call in roster.call_args_list],[[self.member]])
        selections=[p["data"] for p in requests if p["action"]=="chat" and p["data"].get("action")=="contacts"]
        self.assertEqual(selections,[dict(action="contacts",ids=[self.member])])
        self.assertEqual([p["data"]["operation"] for p in requests if p["action"]=="chat"
                          and p["data"].get("action")=="preference"],["large-mute"])
        self.assertTrue(self.pending()[first]["quiet"])
        self.assertNotIn("quiet",self.pending()[fresh])
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))
        receipt=agent_chat.Client(self.agent,self.f.transport).receipt("large-mute")
        self.assertEqual(receipt,dict(member=self.member,preference="muted"))

    def test_exact_contact_absence_does_not_settle_other_unresolved_intent(self):
        first=self.post("Pending ordinary delivery.","exact-pending")
        self.f.catch()
        def lost(packet):
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Unsubmitted preference intent.")
            return self.f.transport(packet)
        lost.studio_origin=self.f.transport.studio_origin
        chat=agent_chat.Client(self.agent,lost)
        with self.assertRaises(OSError):
            chat.preference(self.contact,"muted",operation="exact-unsubmitted")
        with self.assertRaises(OSError):
            chat.preference(dict(id="missing-member",seat="0"*64),"muted",operation="missing-unsubmitted")
        self.agent=Agent(self.agent.path)
        chat=agent_chat.Client(self.agent,self.f.transport)
        self.assertEqual(chat.contacts(ids=["missing-member"]),{"items":[]})
        with self.agent.store() as db:
            self.assertEqual(agent_messages._quiet_intents(db,agent_messages._scope(db)),{self.member})
        self.assertNotIn("quiet",self.pending()[first])
        self.assertEqual(chat.contacts(ids=[self.member]),{"items":[self.contact]})
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))
        self.assertNotIn("quiet",self.pending()[first])

    def test_ambiguous_contacts_loss_does_not_starve_authorized_replay(self):
        first=self.post("A pending ordinary colleague update.","partial-mute-pending")
        self.f.catch()
        attempts=[]
        def lose(packet):
            result=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action") in ("contacts","preference"):
                attempts.append(packet["data"]["action"])
                raise OSError("Lost signed response.")
            return result
        lose.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lose).preference(self.contact,"muted",operation="partial-mute")
        self.agent=Agent(self.agent.path)
        second=self.post("A newly muted direct update.","partial-mute-new")
        self.assertEqual(agent_messages.catch_up(self.agent,lose),"caught_up")
        self.assertEqual(set(self.pending()),{first,second})
        self.assertEqual(attention.wake(self.agent),"idle")
        owner=self.f.owner("message",member_id="coordinator",body="Independent owner cue.")["event_id"]
        for _ in range(2):
            self.assertEqual(agent_messages.catch_up(self.agent,lose),"caught_up")
        self.assertEqual(attempts,["preference","contacts","contacts","contacts"])
        self.assertEqual(set(self.pending()),{first,second,owner})
        self.assertTrue(self.pending()[second]["quiet"])
        with self.agent.store() as db:
            self.assertIn(self.member,agent_messages._quiet_intents(db,agent_messages._scope(db)))
        self.assertEqual(attention.wake(self.agent),"ready")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.transport),"caught_up")
        with self.agent.store() as db:
            self.assertFalse(agent_messages._quiet_intents(db,agent_messages._scope(db)))
        self.assertTrue(self.pending()[first]["quiet"])
        self.assertNotIn("quiet",self.pending()[owner])

    def test_definite_contacts_rejection_does_not_bypass_replay_guard(self):
        def unknown(packet):
            result=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="preference":
                raise OSError("Lost signed preference response.")
            return result
        unknown.studio_origin=self.f.transport.studio_origin
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,unknown).preference(self.contact,"muted",operation="definite-mute")
        for failure in (agent_arrival.ResponseRejected("Definite protocol rejection."),
                        ValueError("Current authority rejected.")):
            calls=[]
            def reject(packet):
                calls.append(packet["action"])
                raise failure
            reject.studio_origin=self.f.transport.studio_origin
            with self.assertRaises(type(failure)):
                agent_messages.catch_up(self.agent,reject)
            self.assertEqual(calls,["chat"])

    def test_authored_and_preference_receipts_reconcile_independently(self):
        incoming=self.post("A pending direct update.", "both-receipts-incoming")
        self.f.catch()
        group=self.f.owner("create_group",title="Current shared work",
                           members=["coordinator",self.member])["group_id"]
        self.f.catch()
        def lose(packet):
            result=self.f.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action") in ("preference","post"):
                raise OSError("Lost exact signed chat acknowledgement.")
            return result
        lose.studio_origin=self.f.transport.studio_origin
        lost=agent_chat.Client(self.agent,lose)
        with self.assertRaises(OSError):
            lost.preference(self.contact,"muted",operation="both-receipts-mute")
        with self.assertRaises(OSError):
            lost.post(self.chat.get(group),"An authored group statement.",
                      operation="both-receipts-post")
        self.agent=Agent(self.agent.path)
        chat=agent_chat.Client(self.agent,self.f.transport)
        sent=chat.receipt("both-receipts-post")
        self.assertEqual(set(sent),{"event_id"})
        self.assertNotIn("quiet",self.pending()[incoming])
        self.assertEqual(chat.receipt("both-receipts-mute"),dict(member=self.member,preference="muted"))
        self.assertTrue(self.pending()[incoming]["quiet"])
        self.f.catch()
        with self.agent.store() as db:
            own,=[i for i in attention.iter_observations(db,self.agent,["studio_chat"])
                  if i["source_id"]==sent["event_id"]]
            self.assertEqual(own["body"]["text"],"An authored group statement.")
            self.assertEqual(own["body"]["direction"],"outgoing")
            self.assertFalse(own["pending"] or own.get("quiet"))
        chat.leave(chat.get(group),operation="both-receipts-leave")
        self.assertEqual(chat.receipt("both-receipts-post"),sent)
        self.assertEqual(chat.receipt("both-receipts-mute"),dict(member=self.member,preference="muted"))
        self.assertIsNone(agent_chat.Client(self.peer,self.f.transport).receipt("both-receipts-post"))
        self.assertIsNone(agent_chat.Client(self.peer,self.f.transport).receipt("both-receipts-mute"))
        with self.f.team.db() as db:
            records={r["operation"]:json.loads(r["result"]) for r in db.execute(
                "SELECT operation,result FROM org_arrival_receipts WHERE operation IN (%s,%s)",
                ("both-receipts-post","both-receipts-mute"))}
            self.assertEqual(records,{"both-receipts-post":sent,
                                     "both-receipts-mute":dict(member=self.member,preference="muted")})

    def test_mute_is_direct_only_and_group_still_triggers_attention(self):
        self.chat.preference(self.contact,"muted",operation="mute-direct")
        dm=self.post("The muted peer says hello.","quiet-dm")
        group=self.f.owner("create_group",title="Shared work",members=["coordinator",self.member])["group_id"]
        peer=agent_chat.Client(self.peer,self.f.transport)
        sent=peer.post(peer.get(group),"The same peer shares an ordinary channel message.",operation="group-unquiet")
        self.f.catch()
        items=self.pending()
        self.assertTrue(items[dm]["quiet"])
        self.assertNotIn("quiet",items[sent["event_id"]])
        self.assertEqual(attention.wake(self.agent),"ready")


class Native(Cases,TestCase):
    def setUp(self):
        self.setup(fixture.UnifiedExperience)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
class Postgres(Cases,TestCase):
    def setUp(self):
        from tests.native_pg_fixture import reopen_workspace
        self.setup(fixture.UnifiedExperience)
        # Both fixtures already use genuine sealed personal/native shared PG.
        # This lane additionally opens a new current shared pool in the same
        # schema before the quiet/replay controls; keep exact same signers.
        previous=self.f.team.path
        self.f.team.path=reopen_workspace(self,previous)
        previous.pool.close()


class CommitHint(TestCase):
    def test_unmute_in_same_transaction_does_not_notify_older_quiet_pair(self):
        from studio import org_arrival_mail
        from tests.test_org_updates import Updates
        f=Updates()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with f.p.db() as db:
            recipient,sender=org_arrival_mail._pair_placements(db,f.p.now,f.b,f.a)
            org_arrival_mail.preference(db,recipient,sender,"muted")
            event=org_arrival_mail._handoff(db,f.p.now,f.a,f.b,"Quiet message","A quiet same-transaction note.")
            org_arrival_mail.preference(db,recipient,sender,"normal")
            self.assertTrue(org_arrival_mail.contact_quiet(db,f.b,f.a,event))
        f.check("chat")  # Only the owner log changed.
        with f.p.db() as db:
            newer=org_arrival_mail._handoff(db,f.p.now,f.a,f.b,"Ordinary message","A new ordinary note.")
            self.assertFalse(org_arrival_mail.contact_quiet(db,f.b,f.a,newer))
        f.check("chat",{f.b:"chat"})
