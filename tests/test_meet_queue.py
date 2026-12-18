"""An owner DM can cue only the original admitted Meet visit, once."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from importlib.util import find_spec
import json
from threading import Barrier
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import cloud_briefing, cloud_live_chat, cloud_live_screen, cloud_meet, cloud_voice, org_attendance as attendance
from studio import org_meet_chat as queue, org_store as store
from tests import test_org_runtime as scripted
from tests.test_org_attendance import ACTOR, PEER, event

REQUEST="BRING ME INTO CONVO NOW!"


class MeetQueue(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        self.service=SimpleNamespace(swarm=f.swarm,config=SimpleNamespace(deployment="local",model="fixture"),
            vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1)))

    def db(self,write=False):
        return store.database(self.f.path,write=write)

    def join(self,actor=ACTOR,*,invite=None):
        if not invite:
            invite=event(actor,self.f.now)
            self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(?,'email','agentmail',?,?,'test',?)""",actor,actor,invite.address,self.f.now)
        cloud_voice.reserve(self.service,actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_meet._name(self.service,invite)
        cloud_meet._bot(self.service,invite.ticket,"bot_"+actor)
        cloud_voice.mark_live(self.service,invite.ticket,"live_"+invite.ticket)
        return invite

    def ref(self,actor=ACTOR):
        with self.db() as db:
            return attendance.view(db,actor,self.f.now)["reference"]

    def send(self,actor=ACTOR,*,reference=None,body=REQUEST,**extra):
        return self.f.owner_action("message",member_id=actor,body=body,
            meet_reference=self.ref(actor) if reference is None else reference,**extra)["event_id"]

    def claim(self,visit,*,bot=None,deployment="local",revision=1):
        with self.db(True) as db:
            return queue.claim(db,self.f.now,visit,bot or "bot_"+visit.actor,deployment,revision)

    def acknowledge(self,visit,message):
        with self.db(True) as db:
            queue.received(db,visit.ticket,message,self.f.now)

    def deliveries(self,actor=ACTOR):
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
        def request(op,member=ACTOR,**data):
            result=cloud.Service.owner_action(self.service,op,data,member)
            self.assertEqual(result.status_code,200)
            return json.loads(result.body)
        visit=self.join()
        fields=dict(member_id=ACTOR,body=REQUEST,request_id="owner-save",version=self.f.one(
            "SELECT version FROM org_control")[0],meet_reference=request("messages")["meet"]["reference"])
        saved=request("message",**fields)
        message=saved["event_id"]
        def check(state):
            for page in (request("messages"),request("conversation","dm:"+ACTOR)):
                item,=page["items"]
                self.assertEqual((item["id"],item["body"],item["meet_delivery"]),(message,REQUEST,state))
        request("seen",thread="dm:"+ACTOR,through=message)
        self.acknowledge(visit,message)
        check("pending")
        self.assertEqual(self.claim(visit),(message,self.f.now+45))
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
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",message)[0],1)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message))

    def test_same_meet_other_member_cannot_claim_or_confirm(self):
        visit=self.join()
        other=self.join(PEER)
        stale=self.send(PEER,reference=self.ref())
        message=self.send()
        self.assertIsNone(self.claim(other))
        self.assertIsNone(self.claim(visit,bot="bot_"+PEER))
        self.assertIsNone(self.claim(visit,deployment="new"))
        self.assertIsNone(self.claim(visit,revision=2))
        self.assertIsNone(self.claim(replace(visit,link=visit.link+"changed")))
        self.assertEqual(self.claim(visit)[0],message)
        self.acknowledge(other,message)
        self.acknowledge(other,stale)
        self.assertEqual(self.deliveries(PEER),{stale:"missed"})
        self.assertEqual(self.deliveries(),{message:"pending"})
        self.acknowledge(visit,message)
        self.assertEqual(self.deliveries(),{message:"received"})

    def test_only_explicit_standalone_request_is_queued(self):
        visit=self.join()
        self.f.owner_action("message",member_id=ACTOR,body=REQUEST)
        self.send(body=REQUEST+" Keep the budget in this chat.")
        self.send(body="When is our demo?")
        self.assertEqual(list(self.deliveries().values()),[None]*3)
        with self.db() as db:
            self.assertFalse(queue.pending(db,visit.ticket,self.f.now))
        self.assertIsNone(self.claim(visit))

    def test_stale_visit_before_first_call_still_saves_the_dm(self):
        message=self.send(reference="1"*20)
        self.assertEqual(self.deliveries(),{message:"missed"})
        self.assertIsNone(self.claim(self.join()))

    def test_a_natural_request_uses_the_same_connection_and_no_room_message(self):
        visit=self.join("coordinator")
        message=self.send("coordinator",body="Frank has made his case. Would you ask me for my side now?")
        self.assertIsNone(self.claim(visit))
        self.assertTrue(self.f.tick(after=2,meet_action="call_on_owner",meet_status=False,other_answer="",
                                    report="I already spoke to everyone."))
        self.assertEqual(self.f.sent[-1]["meet"]["call_on_owner_for"],message)
        row=self.f.one("""SELECT e.body FROM org_events e JOIN org_chat_answers a ON a.report=e.id
                          WHERE a.message=?""",message)
        self.assertIn("queued",row[0])
        self.assertNotIn("already spoke",row[0])
        self.assertEqual(self.claim(visit)[0],message)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind IN ('handoff','group')"))
        self.assertEqual(self.f.usage()["calls"],1)

    def test_a_correction_in_flight_prevents_a_late_prompt(self):
        visit=self.join("coordinator")
        first=self.send("coordinator",body="Can you ask for my view in the discussion?")
        self.assertTrue(self.f.tick(after=2,meet_action="call_on_owner",meet_status=False,other_answer="",
                                    during=lambda:self.send("coordinator",body="Wait, don't ask me.")))
        self.assertEqual(self.f.sent[-1]["meet"]["call_on_owner_for"],first)
        self.assertIsNone(self.claim(visit))
        self.assertIsNone(self.deliveries("coordinator")[first])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE member_id='owner' AND unread")[0],1)

    def test_an_immediate_request_does_not_depend_on_a_text_reply(self):
        visit=self.join("coordinator")
        first=self.send("coordinator",body="you can bring me into convo on call now")
        self.assertEqual(self.claim(visit)[0],first)
        self.acknowledge(visit,first)
        self.assertTrue(self.f.tick(after=2,meet_action="none",meet_status=True,other_answer=""))
        info=self.f.sent[-1]["meet"]
        self.assertEqual(info["floor_requests"],[first])
        self.assertNotIn("call_on_owner_for",info)
        row=self.f.one("""SELECT e.body FROM org_events e JOIN org_chat_answers a ON a.report=e.id
                          WHERE a.message=?""",first)
        self.assertIn("received your request",row[0])
        self.assertNotIn("Meet status",row[0])
        self.assertIsNone(self.claim(visit))

    def test_owner_can_cancel_an_unsent_request(self):
        visit=self.join()
        message=self.send()
        correction=self.send(body="Wait, don’t call on me.")
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"missed",correction:None})

    def test_chat_with_no_live_visit_cannot_choose_a_spoken_action(self):
        visit=self.join("coordinator")
        self.f.ask("coordinator","Call on me.")
        self.assertTrue(self.f.tick(after=1,meet_action="none",meet_status=False))
        self.assertNotIn("call_on_owner_for",self.f.sent[-1]["meet"])
        self.assertIsNone(self.claim(visit))

    def test_similar_private_words_and_negations_never_automatically_cue(self):
        visit=self.join()
        for text in ("He said ‘call on me’.","Don’t bring me into this discussion.",
                     "Did you call on me?","Please call me privately.","Try a call on Meet.",
                     "Call on me after I message again.","If I ask, let me weigh in.",
                     "Don't call on me!", "What did she mean by 'ask me to speak'?"):
            self.send(body=text)
        self.assertIsNone(self.claim(visit))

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

    def test_owner_hold_survives_temporary_loss_of_heartbeat(self):
        visit=self.join()
        self.f.now+=40
        ref=self.ref()
        message=self.send()
        self.f.now+=1
        self.send(body="Wait, don't call on me.",reference=ref)
        self.f.now+=1
        cloud_voice.process(self.service,visit.ticket,{},meeting=True)
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries()[message],"missed")

    def test_calendar_cancel_prevents_claim(self):
        visit=self.join()
        message=self.send()
        with self.db(True) as db:
            attendance.sync(db,{},self.f.now)
        self.assertIsNone(self.claim(visit))
        self.assertEqual(self.deliveries(),{message:"missed"})

    def test_owner_leave_and_return_cannot_transfer_request(self):
        visit=self.join()
        message=self.send()
        def act(intent):
            cloud_voice.route(self.service,dict(action="meet",member=ACTOR,reference=self.ref(),intent=intent))
        act("leave")
        self.assertIsNone(self.claim(visit))
        cloud_voice.end(self.service,visit.ticket,departed=True)
        act("join")
        with self.db(True) as db:
            newer=attendance.sync(db,{ACTOR:visit},self.f.now)[ACTOR]
        self.assertNotEqual(visit.ticket,newer.ticket)
        self.join(invite=newer)
        self.assertIsNone(self.claim(newer))
        fresh=self.send()
        self.assertEqual(self.claim(newer)[0],fresh)
        self.acknowledge(visit,fresh)
        self.assertEqual(self.deliveries(),{message:"missed",fresh:"pending"})

    def test_stopped_direct_dm_keeps_its_separate_private_reply(self):
        visit=self.join()
        self.f.owner_action("stop")
        message=self.send(direct=True)
        self.assertEqual(self.claim(visit)[0],message)
        self.acknowledge(visit,message)
        self.assertEqual(self.deliveries(),{message:"received"})
        self.assertEqual(tuple(self.f.one("SELECT message,turn_id FROM org_direct_replies")),(message,None))
        self.assertEqual(self.f.one("SELECT enabled FROM org_control")[0],0)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))


class GuidanceTiming(IsolatedAsyncioTestCase):
    def setUp(self):
        self.q=q=MeetQueue()
        self.addCleanup(q.doCleanups)
        q.setUp()
        self.visit=q.join()
        self.guide=cloud_live_chat.Guidance(q.service,self.visit,"bot_"+ACTOR,lambda:True,lambda:"")
        self.sent=[]

    def ack(self,key):
        self.guide.observe(SimpleNamespace(type="session.commentary.appended",client_event_id=key))

    async def pump(self,submit=None):
        # Finish just one dispatch attempt, including any receipt write.
        idle=asyncio.Event()
        class Signal(asyncio.Event):
            async def wait(self):
                if not self.is_set():
                    idle.set()
                await super().wait()
        async def send(payload):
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

    async def test_owner_corrects_after_commit_before_send(self):
        message=self.q.send()
        def check():
            self.q.send(body="Wait, don't ask me.")
            return True
        self.guide.authorized=check
        await self.pump()
        self.assertEqual(self.sent,[])
        self.assertEqual(self.q.deliveries()[message],"missed")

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
