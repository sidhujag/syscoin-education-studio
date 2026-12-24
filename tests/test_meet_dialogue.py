"""Private Meet speech stays off Studio; legacy historical corrections remain scoped."""
import asyncio
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_captions, cloud_meet, cloud_voice, org_attendance, org_knowledge, org_spoken
from studio import org_store as store
from tests import test_cloud_direct as stopped, test_meet_receipts as live, test_org_attendance as calls
from tests.test_cloud_provider import reply, response
from tests.meet_legacy_fixture import seed


QUESTION = "¿Qué opinas?"
HUMAN = "The mock-up has a copper stripe."
AGENT = "I prefer the teal version."
MORE = "We should set a date for the launch."


def say(service, ticket, *parts):
    lines = [dict(id=str(ms), role=role, text=text, **{"from": ms, "to": ms+750})
             for ms, role, text in parts]
    return cloud_voice.process(service, ticket, dict(lines=lines), meeting=True)["saved"]


class Stopped(TestCase):
    def setUp(self):
        self.d = d = stopped.Direct()
        self.addCleanup(d.doCleanups)
        d.setUp()
        d.s.config.deployment = "test"
        self.enterContext(patch("time.time", side_effect=lambda: d.now))
        actor = calls.PEER
        with store.database(d.path, write=True) as db:
            invite = org_attendance.sync(db, {actor:calls.event(actor,d.now)}, d.now)[actor]
        self.ticket = invite.ticket
        cloud_voice.reserve(d.s,actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_voice.mark_live(d.s,invite.ticket,"test")
        d.now += 2
        self.assertEqual(say(d.s,invite.ticket,(0,"user",HUMAN),(900,"assistant",AGENT)),0)

    def legacy(self):
        # Retained records from before the private Meet cutover, not new ingress.
        lines=[dict(id=str(ms),role=role,text=body,**{"from":ms,"to":ms+750})
               for ms,role,body in ((0,"user",HUMAN),(900,"assistant",AGENT))]
        self.assertEqual(seed(self.d.s,self.ticket,lines,now=self.d.now),2)

    def ask(self, during=None, question=QUESTION, expected="answered"):
        d = self.d
        data = d.post(question,calls.PEER)
        returned = []
        def result():
            if during:
                during()
            returned.append(True)
            return reply(response({"answer":"Me gusta el contraste.","meet_action":"none"}))
        d.transport.getresponse.side_effect = result
        receipt = d.ask(data)
        self.assertEqual(returned,[True])
        self.assertEqual(receipt["state"],expected)
        return json.loads(d.sent[-1]["input"])

    def more(self):
        self.d.now += 3
        self.assertEqual(say(self.d.s,self.ticket,(2100,"user",MORE)),0)

    def test_voice_continues_while_replying(self):
        packet = self.ask(self.more)
        for text in (HUMAN,AGENT,MORE):
            self.assertNotIn(text,str(packet))
        again=self.ask()
        self.assertNotIn(MORE,str(again))
        with store.database(self.d.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
        self.assertEqual(len(self.d.sent),2)

    def test_voice_continues_on_same_topic(self):
        self.ask(self.more,"What did they say about the launch?")

    def test_voice_continues_before_send(self):
        def preparing(*args):
            self.more()
            return []
        with patch("studio.cloud_media.previews",side_effect=preparing):
            self.assertNotIn(MORE,str(self.ask()))

    def test_context_survives_many_new_results(self):
        def burst():
            self.d.now += 4
            for i in range(4):
                batch = [(2100+20*(i*20+j),"user","Copper sample number "+str(i*20+j)) for j in range(20)]
                self.assertEqual(say(self.d.s,self.ticket,*batch),0)
        self.ask(burst,"Which copper sample?")

    def test_new_result_does_not_displace_personal_lookup(self):
        self.ask(self.more,"@personal")

    def test_chat_burst_keeps_current_exchange_within_window(self):
        for i in range(12):
            self.d.post("Private note "+str(i),calls.PEER)
        items = self.ask()["history"]
        self.assertEqual(len(items),10)
        self.assertFalse([i for i in items if i.get("current_visit")])
        self.assertNotIn(HUMAN,str(items))
        self.assertNotIn(AGENT,str(items))
        self.assertEqual(items[-1]["text"],"Private note 11")

    def test_stale_heartbeat_has_no_current_speech(self):
        self.d.now += 41
        packet = self.ask()
        self.assertEqual(packet["meet"]["state"],"connecting")
        self.assertFalse(any(i.get("current_visit") for i in packet["history"]))

    def test_real_relay_holds_partial_then_replies_before_departure(self):
        packets = []
        ready = Event()
        async def events():
            yield live.words("Choose dark",2100,2500,"input")
            yield live.Item(type="session.usage.updated",usage=live.Item(seconds=3))
            self.assertTrue(await asyncio.to_thread(ready.wait,3))
            ready.clear()
            yield live.words(" green.",2500,3000,"input")
            yield live.Item(type="session.output_audio.delta",delta=live.FRAME)
            yield live.words("Agreed.",3000,3020)
            yield live.Item(type="session.usage.updated",usage=live.Item(seconds=4))
            self.assertTrue(await asyncio.to_thread(ready.wait,3))
        def save(batch):
            self.d.now += 1
            terminal = batch.pop("terminal",False)
            receipt = cloud_voice.process(self.d.s,self.ticket,batch,meeting=True,terminal=terminal)
            if "seconds" in batch:
                packets.append(self.ask())
                ready.set()
            return receipt
        asyncio.run(cloud_meet.relay(live.Peer(),events(),"test",calls.PEER,cloud_meet.Floor(),save))
        first, second = packets
        self.assertNotIn("Choose dark",str(first))
        for text in ("Choose dark green.","Agreed.",HUMAN,AGENT):
            self.assertNotIn(text,str(second))
        with store.database(self.d.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def test_legacy_speaker_correction_still_cancels(self):
        self.legacy()
        track = cloud_captions.Captions(None,"test",0)
        def identify(name):
            track.ingest([dict(speaker_uuid="a",speaker_name=name,timestamp_ms=0,duration_ms=750,
                               transcription=dict(transcript=HUMAN))],[],self.d.now)
            self.assertTrue(track.reconcile(self.d.path,self.ticket))
        identify("Blair")
        packet = self.ask(lambda:identify("Jordan"),expected="unconfirmed")
        self.assertEqual(packet["history"][0]["display_name"],"Blair")

    def test_legacy_private_voice_correction_still_cancels(self):
        self.legacy()
        d = self.d
        def change():
            cloud_voice.end(d.s,self.ticket,departed=True)
            ticket = "private_session_00001"
            cloud_voice.reserve(d.s,calls.PEER,ticket)
            cloud_voice.mark_live(d.s,ticket,"private")
            line = {"id":"1","role":"user","from":0,"to":200,"text":"Actually use blue instead."}
            self.assertEqual(cloud_voice.process(d.s,ticket,dict(lines=[line]))["saved"],1)
        self.ask(change,expected="unconfirmed")

    def test_legacy_withdrawn_line_still_cancels(self):
        self.legacy()
        def change():
            with store.database(self.d.path,write=True) as db:
                note = db.execute("SELECT note FROM org_spoken WHERE speaker='user'").fetchone()[0]
                org_knowledge.withdraw(db,note,now=self.d.now)
        self.ask(change,expected="unconfirmed")


class Running(TestCase):
    def setUp(self):
        self.meet = meet = calls.Attendance()
        self.addCleanup(meet.doCleanups)
        meet.setUp()
        self.ticket = ticket = meet.join(calls.PEER)
        self.f = f = meet.f
        f.now += 2
        self.assertEqual(say(meet.service,ticket,(0,"user",HUMAN),(900,"assistant",AGENT)),0)

    def test_voice_continues_while_replying(self):
        f = self.f
        def more():
            self.assertEqual(say(self.meet.service,self.ticket,(2100,"user",MORE)),0)
        for visit in (more,None):
            event = f.owner_action("message",member_id=calls.PEER,body=QUESTION)["event_id"]
            self.assertTrue(f.tick(after=5,during=visit,meet_action="none",
                                   meet_status=False,other_answer="",report="Me gusta el contraste."))
            self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",event)[0],0)
        for packet in f.sent:
            self.assertNotIn("recent_dialogue",packet)
            for text in (HUMAN,AGENT,MORE):
                self.assertNotIn(text,str(packet))
        with self.meet.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
        self.assertEqual(len(f.sent),2)

    def test_rejoin_reveals_no_prior_or_new_visit_speech(self):
        f = self.f
        f.ask(calls.PEER,"Can you reconnect?")
        self.assertTrue(f.tick(meet_action="rejoin"))
        cloud_voice.end(self.meet.service,self.ticket,departed=True)
        ticket = self.meet.join(calls.PEER)
        self.assertEqual(say(self.meet.service,ticket,(0,"user",MORE)),0)
        f.ask(calls.PEER,QUESTION)
        self.assertTrue(f.tick(after=6,meet_action="none"))
        self.assertNotIn("recent_dialogue",f.sent[-1])
        for text in (HUMAN,AGENT,MORE):
            self.assertNotIn(text,str(f.sent[-1]))

    def test_no_other_member_speech(self):
        self.f.ask(calls.ACTOR,QUESTION)
        self.assertTrue(self.f.tick(after=5,meet_action="none"))
        self.assertNotIn(HUMAN,str(self.f.sent[-1]))
        self.assertNotIn(AGENT,str(self.f.sent[-1]))

    def test_restricted_history_does_not_add_transcript(self):
        key = self.f.ask(calls.PEER,QUESTION)
        packet = dict(messages=[dict(id=key,body=QUESTION)])
        trace = []
        with self.meet.db() as db:
            org_spoken.attach(db,store.member(db,calls.PEER),self.f.now,packet,trace,include_history=False)
        self.assertNotIn("recent_dialogue",packet)
        self.assertFalse(trace)

    def test_group_question_does_not_request_personal_dialogue(self):
        group = self.f.owner_action("create_group",title="Design",members=[calls.ACTOR,calls.PEER])["group_id"]
        self.f.owner_action("group_message",group_id=group,revision=1,body="@Mika "+QUESTION)
        self.assertTrue(self.f.tick(after=5,meet_action="none"))
        self.assertIn("group_request",self.f.sent[-1])
        self.assertNotIn("recent_dialogue",self.f.sent[-1])
