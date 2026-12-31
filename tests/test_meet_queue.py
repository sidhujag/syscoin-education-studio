"""New owner DMs are private context for the original admitted visit.

Each correction is another DM in order. Delivery acknowledges the context
only. It never stands in for a chat answer, a spoken line or a Meet action.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from importlib.util import find_spec
import json
from threading import Barrier
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase

from studio import cloud_briefing, cloud_live_chat, cloud_live_screen, cloud_meet, cloud_voice, org_attendance as attendance
from studio import org_meet_chat as queue, org_store as store
from tests.borrowed_fixture import drain_fixture_executor, setup_fixture
from tests.signed_service_fixture import SignedServiceHistory
from studio import agent_arrival_mail as mail
from tests.meet_fixtures import event
from tests.native_pg_metrics import trace_statements

REQUEST="BRING ME INTO CONVO NOW!"


class MeetQueue(TestCase):
    def setUp(self):
        self.f=f=SignedServiceHistory(self)
        self.actor,self.peer=f.actor,f.peer
        self.service=f.service

    def db(self,write=False):
        return store.database(self.f.path,write=write)

    def join(self,actor=None,*,invite=None):
        actor=actor or self.actor
        if not invite:
            invite=event(actor,self.f.now)
            self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'test',%s)""",actor,actor,invite.address,self.f.now)
        from tests.meet_fixtures import choose_join
        choose_join(self.service, invite)
        cloud_voice.reserve(self.service,actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_meet._name(self.service,invite)
        cloud_meet._bot(self.service,invite.ticket,"bot_"+actor)
        cloud_voice.mark_live(self.service,invite.ticket,"live_"+invite.ticket)
        return invite

    def ref(self,actor=None):
        actor=actor or self.actor
        with self.db() as db:
            return attendance.view(db,actor,self.f.now)["reference"]

    def send(self,actor=None,*,reference=None,body=REQUEST,**extra):
        actor=actor or self.actor
        return self.f.owner_action("message",member_id=actor,body=body,
            meet_reference=self.ref(actor) if reference is None else reference,**extra)["event_id"]

    def claim(self,visit,*,bot=None,deployment=None,revision=1):
        with self.db(True) as db:
            return queue.claim(db,self.f.now,visit,bot or "bot_"+visit.actor,deployment or self.service.config.deployment,revision)

    def current(self,visit,message):
        with self.db() as db:
            return queue.current(db,visit,message,self.f.now)

    def acknowledge(self,visit,message):
        with self.db(True) as db:
            queue.received(db,visit.ticket,message,self.f.now)

    def deliver(self,visit,message,text,*,sender="owner"):
        claim=self.claim(visit)
        self.assertIsNotNone(claim)
        self.assertEqual(claim[0],message)
        self.assertEqual(self.current(visit,message),(sender,text))
        self.acknowledge(visit,message)
        self.assertFalse(self.current(visit,message))

    def deliver_reply(self,visit,message,text):
        report,=self.f.one("SELECT report FROM org_chat_answers WHERE message=%s",message)
        self.deliver(visit,report,text,sender=visit.actor)
        self.assertIsNone(self.claim(visit))

    def deliveries(self,actor=None):
        actor=actor or self.actor
        page=cloud_briefing.conversation(self.f.swarm,"dm:"+actor,None)
        return {m["id"]:m.get("meet_delivery") for m in page["items"]}

    def test_owner_routes_replay_original_save_and_keep_read_separate_from_ack(self):
        if not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool")):
            self.skipTest("Install the hosted dependencies to exercise the owner API.")
        from studio import cloud

        def media(sql,params):
            self.assertIn("FROM studio_media",sql)
            return []
        self.service.pool=SimpleNamespace(connection=lambda:nullcontext(SimpleNamespace(execute=media)))
        def request(op,member=self.actor,**data):
            result=cloud.Service.owner_action(self.service,op,data,member)
            self.assertEqual(result.status_code,200)
            return json.loads(result.body)
        visit=self.join()
        fields=dict(member_id=self.actor,body=REQUEST,request_id="owner-save",version=self.f.one(
            "SELECT version FROM org_control")[0],meet_reference=request("messages")["meet"]["reference"])
        saved=request("message",**fields)
        message=saved["event_id"]
        def check(state):
            for page in (request("messages"),request("conversation","dm:"+self.actor)):
                item,=page["items"]
                self.assertEqual((item["id"],item["body"],item["meet_delivery"]),(message,REQUEST,state))
        request("seen",thread="dm:"+self.actor,through=message)
        self.acknowledge(visit,message)
        check("pending")
        self.assertFalse(self.current(visit,message))
        self.assertEqual(self.claim(visit),(message,self.f.now+45))
        self.assertEqual(self.current(visit,message),("owner",REQUEST))
        self.f.restart()
        self.service.swarm=self.f.swarm
        self.assertEqual(request("message",**fields),saved)
        with self.assertRaises(store.Conflict):
            request("message",**dict(fields,meet_reference="1"*20))
        self.assertIsNone(self.claim(visit))
        self.f.now+=5
        check("pending")
        self.f.now+=1
        check("unconfirmed")
        self.acknowledge(visit,message)
        self.f.now+=1
        self.acknowledge(visit,message)
        check("received")
        self.assertEqual(self.f.one("SELECT received FROM org_meet_chat")[0],self.f.now-1)
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=%s",message)[0],1)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_chat_answers WHERE message=%s",message))

    def test_same_meet_other_member_cannot_claim_or_confirm(self):
        visit=self.join()
        other=self.join(self.peer)
        with self.assertRaises(store.Conflict):
            self.send(self.peer,reference=self.ref())
        stale=self.f.owner_action("message",member_id=self.peer,body=REQUEST)["event_id"]
        message=self.send()
        self.assertIsNone(self.claim(other))
        self.assertIsNone(self.claim(visit,bot="bot_"+self.peer))
        self.assertIsNone(self.claim(visit,deployment="new"))
        self.assertIsNone(self.claim(visit,revision=2))
        self.assertIsNone(self.claim(replace(visit,link=visit.link+"changed")))
        self.assertEqual(self.claim(visit)[0],message)
        self.assertFalse(self.current(other,message))
        self.assertEqual(self.current(visit,message),("owner",REQUEST))
        self.acknowledge(other,message)
        self.acknowledge(other,stale)
        self.assertEqual(self.deliveries(self.peer),{stale:None})
        self.assertEqual(self.deliveries(),{message:"pending"})
        self.acknowledge(visit,message)
        self.assertEqual(self.deliveries(),{message:"received"})

    def test_mixed_request_and_ordinary_question_reach_only_the_bound_visit(self):
        visit=self.join()
        unbound=self.f.owner_action("message",member_id=self.actor,body=REQUEST)["event_id"]
        mixed=REQUEST+" Keep the budget in this chat."
        question="When is our demo?"
        first=self.send(body=mixed)
        second=self.send(body=question)
        self.assertEqual(self.deliveries(),{unbound:None,first:"pending",second:"pending"})
        with self.db() as db:
            self.assertTrue(queue.pending(db,visit.ticket,self.f.now))
        self.deliver(visit,first,mixed)
        self.deliver(visit,second,question)
        with self.db() as db:
            self.assertFalse(queue.pending(db,visit.ticket,self.f.now))
        self.assertIsNone(self.claim(visit))

    def test_stale_visit_is_rejected_and_plain_dm_remains_available(self):
        with self.assertRaises(store.Conflict):
            self.send(reference="1"*20)
        self.assertEqual(self.deliveries(),{})
        message=self.f.owner_action("message",member_id=self.actor,body=REQUEST)["event_id"]
        self.assertEqual(self.deliveries(),{message:None})
        self.assertIsNone(self.claim(self.join()))

    def worker_answer(self,message,answer,*,during=None):
        """A real external signature replies to exactly one captured private source."""
        agent=self.f.team.agent
        packet=mail.poll(agent,self.f.team.exchange)["result"]
        msg,=[m for m in packet["messages"] if m["id"]==message]
        if during:
            during()
        result=mail.deliver(agent,message,answer,self.f.team.exchange,source=msg["source"],delivery=msg.get("reply_audience"))["result"]
        self.assertEqual(result["state"],"delivered")
        row=self.f.one("""SELECT e.body FROM org_events e JOIN org_chat_answers a ON a.report=e.id
                          WHERE a.message=%s""",message)
        self.assertEqual(row[0],answer)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))
        return result

    def test_a_text_answer_before_live_delivery_preserves_the_original_dm(self):
        visit=self.join("coordinator")
        text="Frank has made his case. Would you ask me for my side now?"
        message=self.send("coordinator",body=text)
        self.assertEqual(self.deliveries("coordinator")[message],"pending")
        self.worker_answer(message,"I understand you want to respond to Frank.")
        self.assertEqual(self.deliveries("coordinator")[message],"pending")
        self.deliver(visit,message,text)
        self.deliver_reply(visit,message,"I understand you want to respond to Frank.")

    def test_correction_during_text_inference_is_a_second_private_message(self):
        visit=self.join("coordinator")
        text="Can you ask for my view in the discussion?"
        correction="Wait, don't ask me."
        first=self.send("coordinator",body=text)
        later=[]
        self.worker_answer(first,"I understand the request.",
                           during=lambda:later.append(self.send("coordinator",body=correction)))
        second,=later
        self.deliver(visit,first,text)
        self.deliver(visit,second,correction)
        self.deliver_reply(visit,first,"I understand the request.")
        self.assertEqual(self.f.one("SELECT id FROM org_events WHERE member_id='owner' AND unread=1")[0],second)

    def test_a_live_ack_does_not_replace_the_text_answer(self):
        visit=self.join("coordinator")
        text="you can bring me into convo on call now"
        first=self.send("coordinator",body=text)
        self.deliver(visit,first,text)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_chat_answers WHERE message=%s",first))
        self.worker_answer(first,"I saw your message here in chat.")
        self.assertEqual(self.deliveries("coordinator")[first],"received")
        self.deliver_reply(visit,first,"I saw your message here in chat.")

    def test_combined_status_and_question_keep_both_private_answers(self):
        visit=self.join("coordinator")
        text="Are you connected to Meet? When is the demo?"
        message=self.send("coordinator",body=text)
        self.deliver(visit,message,text)
        answer="Our demo starts at 6 pm."
        self.worker_answer(message,"I am connected. "+answer)
        body,=self.f.one("""SELECT e.body FROM org_events e JOIN org_chat_answers a ON a.report=e.id
                           WHERE a.message=%s""",message)
        self.assertIn("connected",body)
        self.assertEqual(body.count(answer),1)
        self.assertEqual(self.deliveries("coordinator")[message],"received")
        self.deliver_reply(visit,message,body)

    def test_worker_does_not_receive_meet_transcript_but_distinct_receipts_for_two_dms(self):
        visit=self.join("coordinator")
        self.f.now+=2
        spoken="The demo moved to the Jade room."
        line={"id":"topic","role":"user","text":spoken,"from":100,"to":1500}
        saved=cloud_voice.process(self.service,visit.ticket,dict(lines=[line]),meeting=True)
        self.assertEqual(saved["saved"],0)
        text="Which room did we just discuss in Meet?"
        first=self.send("coordinator",body=text)
        self.deliver(visit,first,text)
        question="Do you know the demo time?"
        second=self.send("coordinator",body=question)
        packet=mail.poll(self.f.team.agent,self.f.team.exchange)["result"]
        self.assertNotIn(spoken,str(packet))
        self.assertEqual({m["id"] for m in packet["messages"]},{first,second})
        self.worker_answer(first,"I only know my own local call context.")
        self.worker_answer(second,"I have not heard a time.")
        self.deliver(visit,second,question)
        for event,answer in ((first,"I only know my own local call context."),(second,"I have not heard a time.")):
            report,=self.f.one("SELECT report FROM org_chat_answers WHERE message=%s",event)
            self.deliver(visit,report,answer,sender=visit.actor)
        self.assertIsNone(self.claim(visit))

    def test_reply_to_earlier_chat_only_question_stays_out_of_meet(self):
        previous=self.f.ask("coordinator","What is the private project nickname?")
        visit=self.join("coordinator")
        message=self.send("coordinator",body="What time is the demo?")
        self.worker_answer(previous,"Project Fox.")
        self.worker_answer(message,"6 pm.")
        self.deliver(visit,message,"What time is the demo?")
        self.deliver_reply(visit,message,"6 pm.")
        self.assertIsNone(self.claim(visit))

    def test_a_follow_up_never_deletes_earlier_private_context(self):
        visit=self.join()
        message=self.send()
        text="Wait, don’t call on me."
        correction=self.send(body=text)
        self.assertEqual(self.deliveries(),{message:"pending",correction:"pending"})
        self.deliver(visit,message,REQUEST)
        self.deliver(visit,correction,text)
        self.assertEqual(self.deliveries(),{message:"received",correction:"received"})

    def test_unbound_dm_cannot_be_promoted_by_the_text_worker(self):
        visit=self.join("coordinator")
        message=self.f.ask("coordinator","Private owner question")
        self.worker_answer(message,"Private reply")
        self.assertIsNone(self.claim(visit))

    def test_questions_quotes_negations_and_other_languages_are_data_in_order(self):
        visit=self.join()
        reference=self.ref()
        texts=("He said ‘call on me’.","Don’t bring me into this discussion.",
               "Did you call on me?","Please call me privately.","Try a call on Meet.",
               "Call on me after I message again.","If I ask, let me weigh in.",
               "Don't call on me!", "What did she mean by 'ask me to speak'?",
               "Cancel today's demo, keep tomorrow's.","El informe está en español.","金額は0.05です。")
        messages=[self.send(body=text) for text in texts]
        for message,text in zip(messages,texts):
            self.deliver(visit,message,text)
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),dict.fromkeys(messages,"received"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_voice_tools"))
        self.assertEqual(self.ref(),reference)

    def test_concurrent_claims_stop_at_one_even_without_ack(self):
        visit=self.join()
        message=self.send()
        ready=Barrier(2)
        def claim(_):
            ready.wait(timeout=3)
            return self.claim(visit)
        with ThreadPoolExecutor(2) as workers:
            results=list(workers.map(claim,range(2)))
        self.assertCountEqual(results,[None,(message,self.f.now+45)])
        with self.db() as db:
            self.assertFalse(queue.pending(db,visit.ticket,self.f.now))
        self.f.now+=6
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"unconfirmed"})

    def test_deadline_is_exclusive_even_with_a_fresh_heartbeat(self):
        visit=self.join()
        first,second=self.send(),self.send()
        self.f.now+=44
        cloud_voice.process(self.service,visit.ticket,{},meeting=True)
        self.assertEqual(self.claim(visit),(first,self.f.now+1))
        with self.db() as db:
            self.assertTrue(queue.pending(db,visit.ticket,self.f.now))
            self.assertFalse(queue.pending(db,visit.ticket,self.f.now+1))
        self.f.now+=1
        self.assertIsNone(self.claim(visit))
        self.assertFalse(self.current(visit,first))
        self.assertEqual(self.deliveries(),{first:"unconfirmed",second:"missed"})

    def test_late_heartbeat_blocks_sending_without_a_false_missed_notice(self):
        visit=self.join()
        message=self.send()
        self.f.now+=41
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"pending"})
        self.f.now+=1
        cloud_voice.process(self.service,visit.ticket,{},meeting=True)
        self.assertEqual(self.claim(visit),(message,self.f.now+3))
        self.acknowledge(visit,message)
        self.assertEqual(self.deliveries(),{message:"received"})

    def test_displayed_visit_can_queue_corrections_while_waiting_for_heartbeat(self):
        visit=self.join()
        self.f.now+=40
        ref=self.ref()
        message=self.send()
        self.f.now+=1
        correction="Wait, don't call on me."
        second=self.send(body=correction,reference=ref)
        self.assertIsNone(self.claim(visit))
        self.f.now+=9
        third=self.send(body="The slides just changed.",reference=ref)
        self.assertEqual(self.deliveries(),{message:"pending",second:"pending",third:"pending"})
        self.assertIsNone(self.claim(visit))
        self.f.now+=1
        late=self.send(body="Use page three.",reference=ref)
        cloud_voice.process(self.service,visit.ticket,{},meeting=True)
        self.deliver(visit,message,REQUEST)
        self.deliver(visit,second,correction)
        self.deliver(visit,third,"The slides just changed.")
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"received",second:"received",third:"received",late:"missed"})

    def test_calendar_cancel_prevents_claim(self):
        visit=self.join()
        message=self.send()
        with self.db(True) as db:
            attendance.sync(db,{},self.f.now)
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"missed"})

    def test_actor_leave_and_return_cannot_transfer_request(self):
        visit=self.join()
        message=self.send()
        def act(intent):
            ref=self.ref()
            with self.db(True) as db:
                self.assertTrue(attendance.request(db,self.actor,self.f.now,ref,intent)["accepted"])
        act("leave")
        self.assertIsNone(self.claim(visit))
        cloud_voice.end(self.service,visit.ticket,departed=True)
        act("join")
        with self.db(True) as db:
            newer=attendance.sync(db,{self.actor:visit},self.f.now)[self.actor]
        self.assertNotEqual(visit.ticket,newer.ticket)
        self.join(invite=newer)
        self.assertIsNone(self.claim(newer))
        fresh=self.send()
        self.assertEqual(self.claim(newer)[0],fresh)
        self.acknowledge(visit,fresh)
        self.assertEqual(self.deliveries(),{message:"missed",fresh:"pending"})

    def test_retired_direct_model_flag_is_rejected_and_bound_dm_still_works(self):
        visit=self.join("coordinator")
        with self.assertRaises(ValueError):
            self.send("coordinator",body="Retired direct mode",direct=True)
        first=self.send("coordinator",body="The demo changed to tomorrow.")
        self.deliver(visit,first,"The demo changed to tomorrow.")
        self.worker_answer(first,"Confirmed.")
        self.deliver_reply(visit,first,"Confirmed.")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))


class GuidanceTiming(IsolatedAsyncioTestCase):
    def setUp(self):
        self.q=q=setup_fixture(self,MeetQueue())
        self.visit=q.join()
        self.guide=cloud_live_chat.Guidance(q.service,self.visit,"bot_"+self.q.actor,lambda:True,lambda:"")
        self.sent=[]
        self.frames=[]
        self.addAsyncCleanup(drain_fixture_executor)

    def ack(self,key):
        self.guide.observe(SimpleNamespace(type="session.thinking.appended",client_event_id=key))

    async def pump(self,submit=None):
        # Finish just one dispatch attempt, including any receipt write.
        idle=asyncio.Event()
        class Signal(asyncio.Event):
            async def wait(self):
                if not self.is_set():
                    idle.set()
                await super().wait()
        async def send(payload):
            self.frames.append(payload)
            key=payload["event_id"]
            self.sent.append(key)
            if submit:
                await submit(key)
            else:
                self.ack(key)
        self.guide.ready=Signal()
        self.guide.ready.set()
        task=asyncio.create_task(self.guide.run(SimpleNamespace(send=send),lambda:True))
        try:
            await asyncio.wait_for(idle.wait(),2)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.assertEqual([p["type"] for p in self.frames],["session.thinking.append"]*len(self.sent))
        self.assertEqual(len(set(self.sent)),len(self.sent))

    async def test_first_guided_context_uses_only_the_existing_delivery_receipt(self):
        message=self.q.send()
        with trace_statements() as statements:
            await self.pump()
            await self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertIn(REQUEST,self.frames[0]["content"])
        self.assertEqual(self.q.deliveries(),{message:"received"})
        self.assertEqual(self.q.f.one("SELECT dm_cursor FROM org_calls WHERE ticket=%s",self.visit.ticket)[0],message)
        self.assertFalse(any("SELECT id,dm_cursor FROM org_calls" in q for q in statements))
        self.assertFalse(self.q.f.rows("SELECT 1 FROM org_spoken"))

    async def test_correction_after_claim_follows_original_as_private_context(self):
        message=self.q.send()
        text="Wait, don't ask me."
        later=[]
        def check():
            if not later:
                later.append(self.q.send(body=text))
            return True
        self.guide.authorized=check
        await self.pump()
        await self.pump()
        first,second=self.frames
        self.assertIn(REQUEST,first["content"])
        self.assertNotIn(text,first["content"])
        self.assertIn(text,second["content"])
        self.assertNotIn(REQUEST,second["content"])
        self.assertEqual(self.q.deliveries(),{message:"received",later[0]:"received"})

    async def test_actual_leave_after_claim_blocks_send(self):
        message=self.q.send(body="The slides are ready.")
        def leave():
            ref=self.q.ref()
            with self.q.db(True) as db:
                self.assertTrue(attendance.request(db,self.q.actor,self.q.f.now,ref,"leave")["accepted"])
            return True
        self.guide.authorized=leave
        await self.pump()
        self.assertEqual(self.sent,[])
        self.assertEqual(self.q.deliveries()[message],"missed")

    async def test_private_reply_does_not_forward_history_or_dispatch_actions(self):
        previous="The earlier headcount was 185."
        quoted=self.q.f.ask(self.q.actor,previous)
        text="Please send the revised count to the team."
        message=self.q.send(body=text,reply_to=quoted)
        await self.pump()
        await self.pump()
        frame,=self.frames
        self.assertIn(text,frame["content"])
        self.assertNotIn(previous,str(frame))
        self.assertEqual(self.q.deliveries(),{quoted:None,message:"received"})
        self.assertFalse(self.q.f.rows("SELECT 1 FROM org_voice_tools"))
        self.assertFalse(self.q.f.rows("SELECT 1 FROM org_events WHERE kind IN ('group','handoff')"))
        self.assertFalse(self.q.f.rows("SELECT 1 FROM org_turns"))

    def answer(self,message,text,*,isolated=False):
        from studio import org_chat,org_personal
        with self.q.db(True) as db:
            report=store.event(db,self.q.f.now,self.q.actor,"owner","Private reply",text,reply_to=message)
            owner=dict(id=message,kind="message",sender="owner",body="Which design?")
            org_chat.answer(db,self.q.actor,report,[owner],mirror=True)
            if isolated:
                org_personal.isolate(db,report,dict(messages=[owner]))
            return report

    async def test_voice_remembers_its_own_new_reply_without_replaying_the_question(self):
        question="Which design?"
        message=self.q.send(body=question)
        text="I like the third sketch."
        self.answer(message,text)
        await self.pump()
        await self.pump()
        await self.pump()
        first,second=self.frames
        self.assertIn(question,first["content"])
        self.assertIn("already sent",second["content"])
        self.assertTrue(second["content"].endswith(text))
        self.assertNotIn(question,second["content"])
        self.assertEqual(second["type"],"session.thinking.append")
        self.assertEqual(self.q.deliveries()[message],"received")

    async def test_private_account_result_never_follows_a_bound_dm(self):
        message=self.q.send(body="Which design?")
        await self.pump()
        self.answer(message,"Isolated personal result",isolated=True)
        await self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Isolated personal result",str(self.frames))

    async def test_chat_only_quote_does_not_enter_live_in_the_answer(self):
        previous=self.q.f.ask(self.q.actor,"The old badge is lilac.")
        question=self.q.send(body="Remind me which color?",reply_to=previous)
        self.answer(question,"The old badge was lilac.")
        await self.pump()
        await self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertIn("Remind me which color?",self.frames[0]["content"])
        self.assertNotIn("lilac",str(self.frames))
        self.assertEqual(self.q.deliveries()[question],"received")

    async def test_quote_of_same_visit_dm_can_still_get_a_live_answer(self):
        previous=self.q.send(body="Please use slide eight.")
        question=self.q.send(body="Which slide?",reply_to=previous)
        self.answer(question,"Eight.")
        for _ in range(3):
            await self.pump()
        self.assertEqual([p["content"].partition("\n")[2] for p in self.frames],
                         ["Please use slide eight.","Which slide?","Eight."])

    async def test_quote_of_same_visit_isolated_reply_stays_in_private_chat(self):
        previous=self.q.send(body="Look up my label.")
        answer=self.answer(previous,"The private label is magenta.",isolated=True)
        question=self.q.send(body="Repeat the label.",reply_to=answer)
        self.answer(question,"It was magenta.")
        for _ in range(4):
            await self.pump()
        self.assertEqual([p["content"].partition("\n")[2] for p in self.frames],
                         ["Look up my label.","Repeat the label."])

    async def test_authority_lost_before_send_never_reaches_the_socket(self):
        message=self.q.send(body="New notes arrived.")
        self.guide.authorized=lambda:False
        await self.pump()
        self.guide.authorized=lambda:True
        await self.pump()
        self.assertEqual(self.frames,[])
        self.assertEqual(self.q.deliveries()[message],"missed")

    async def test_only_a_matching_private_context_ack_counts(self):
        message=self.q.send(body="What time in Montréal?")
        async def observe(key):
            self.guide.observe(SimpleNamespace(type="session.commentary.appended",client_event_id=key))
            self.ack("wrong_id")
            await self.guide.flush()
            self.during=self.q.deliveries()
            self.ack(key)
        await self.pump(observe)
        self.assertEqual(self.during,{message:"pending"})
        self.assertEqual(self.q.deliveries(),{message:"received"})
        self.assertIn("What time in Montréal?",self.frames[0]["content"])

    async def test_utf8_context_requires_all_parts(self):
        text="A"+"🌿"*1198+"Z"
        message=self.q.send(body=text)
        states=[]
        first=None
        async def observe(key):
            nonlocal first
            self.ack(key)
            await self.guide.flush()
            # Use the same receipt projection as the owner conversation on
            # every part, and read the complete page on the first and last.
            item=dict(id=message,member_id="owner")
            with self.q.db() as db:
                queue.annotate(db,self.q.f.now,self.q.actor,[item])
            states.append(item["meet_delivery"])
            if len(states)==1:
                first=self.q.deliveries()
        await self.pump(observe)
        self.assertGreater(len(self.frames),1)
        self.assertTrue(all(len(p["content"].encode())<=500 for p in self.frames))
        self.assertEqual("".join(p["content"].partition("\n")[2] for p in self.frames),text)
        self.assertEqual(len(states),len(self.frames))
        self.assertEqual(states[:-1],["pending"]*(len(self.frames)-1))
        self.assertEqual(first,{message:states[0]})
        self.assertEqual(states[-1],"received")
        self.assertEqual(self.q.deliveries(),{message:"received"})

    async def test_leave_after_first_part_blocks_remaining_text_and_full_receipt(self):
        message=self.q.send(body="🌿"*760+"Private tail")
        async def leave_after_first(key):
            if len(self.sent)==1:
                ref=self.q.ref()
                with self.q.db(True) as db:
                    self.assertTrue(attendance.request(db,self.q.actor,self.q.f.now,ref,"leave")["accepted"])
            self.ack(key)
        await self.pump(leave_after_first)
        await self.pump()
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Private tail",self.frames[0]["content"])
        self.assertEqual(self.q.deliveries(),{message:"unconfirmed"})

    async def test_amendment_after_first_part_stops_original_without_full_receipt(self):
        message=self.q.send(body="🌿"*760+"Withdrawn tail")
        async def amend(key):
            self.ack(key)
            self.q.f.owner_action("message",member_id=self.q.actor,body="Use the revised draft.",supersedes=message)
        await self.pump(amend)
        await self.pump()
        self.q.f.now+=6
        self.assertEqual(len(self.frames),1)
        self.assertNotIn("Withdrawn tail",str(self.frames))
        self.assertEqual(self.q.deliveries()[message],"unconfirmed")
        self.assertEqual(self.q.f.one("SELECT target FROM org_chat_corrections")[0],message)

    async def test_first_dm_can_finish_in_reverse_after_immediate_correction(self):
        first=self.q.send(body="One moment. "+"Á"*850)
        async def no_ack(_):
            pass
        await self.pump(no_ack)
        keys=list(self.sent)
        self.assertGreater(len(keys),2)
        second=self.q.send(body="Wait, the new time is 6 pm.")
        # No advance to the clock or acknowledgement of the first DM.
        await self.pump()
        self.assertEqual(len(self.sent),len(keys)+1)
        self.assertIn("Wait, the new time is 6 pm.",self.frames[-1]["content"])
        self.assertEqual(self.q.deliveries(),{first:"pending",second:"received"})
        for key in reversed(keys[1:]):
            self.ack(key)
            self.ack(key)
        await self.guide.flush()
        self.q.f.now+=6
        self.assertEqual(self.q.deliveries(),{first:"unconfirmed",second:"received"})
        self.ack(keys[0])
        await self.guide.flush()
        self.assertEqual(self.q.deliveries(),{first:"received",second:"received"})

    async def test_expiry_while_resolving_host_status_is_known_unsent(self):
        message=self.q.send()
        def check():
            self.q.f.now+=45
            cloud_voice.process(self.q.service,self.visit.ticket,{},meeting=True)
            return True
        self.guide.authorized=check
        await self.pump()
        self.assertEqual(self.sent,[])
        self.assertEqual(self.q.deliveries()[message],"missed")

    async def test_only_provably_unsent_transient_status_can_retry(self):
        message=self.q.send()
        def timeout():
            raise cloud_live_screen.StatusUnavailable
        self.guide.authorized=timeout
        await self.pump()
        self.assertEqual(self.sent,[])
        self.assertEqual(self.q.deliveries()[message],"pending")
        self.guide.authorized=lambda:True
        await self.pump()
        await self.pump()
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.q.deliveries()[message],"received")

    async def test_delayed_heartbeat_after_claim_keeps_order_and_deadline(self):
        self.q.f.now+=40
        first=self.q.send(body="Walk us through the design.")
        second=self.q.send(body="Actually, start with the fee estimate.")
        deadline=self.q.f.now+queue.LIFETIME
        def check():
            self.q.f.now+=1
            return True
        self.guide.authorized=check
        await self.pump()
        await self.pump()
        self.assertFalse(self.sent)
        self.assertEqual(self.q.deliveries(),{first:"pending",second:"pending"})
        self.assertEqual(tuple(self.q.f.one("SELECT deadline,sent FROM org_meet_chat WHERE message=%s",first)),
                         (deadline,None))
        self.q.f.now+=1
        cloud_voice.process(self.q.service,self.visit.ticket,{},meeting=True)
        await self.pump()
        await self.pump()
        await self.pump()
        self.assertEqual([p["content"].partition("\n")[2] for p in self.frames],
                         ["Walk us through the design.","Actually, start with the fee estimate."])
        self.assertEqual(self.q.deliveries(),{first:"received",second:"received"})

    async def test_heartbeat_gap_mid_message_does_not_resend_partial_text(self):
        self.q.f.now+=40
        message=self.q.send(body="🌿"*740)
        async def delay(key):
            self.q.f.now+=1
            self.ack(key)
        await self.pump(delay)
        cloud_voice.process(self.q.service,self.visit.ticket,{},meeting=True)
        self.q.f.now+=6
        await self.pump()
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.q.deliveries(),{message:"unconfirmed"})

    async def test_lost_response_then_late_ack_during_second_request(self):
        first=self.q.send()
        async def lost(_):
            raise TimeoutError
        await self.pump(lost)
        self.q.f.now+=6
        self.assertEqual(self.q.deliveries()[first],"unconfirmed")
        second=self.q.send()
        async def later(key):
            self.ack(self.sent[0])
            await self.guide.flush()
            self.during=self.q.deliveries()
            self.ack(key)
        await self.pump(later)
        self.assertEqual(self.during,{first:"received",second:"pending"})
        self.assertEqual(self.q.deliveries(),{first:"received",second:"received"})
        self.assertEqual(len(set(self.sent)),2)
