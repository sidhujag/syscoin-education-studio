"""Current signed Meet/mail privacy and historical source rechecks, offline."""
import asyncio
from threading import Event
from unittest import TestCase

from studio import cloud_captions, cloud_meet, cloud_voice, org_knowledge, org_spoken, org_store as store
from studio import org_voice_recall
from tests import test_meet_receipts as live, test_independent_voice_mail as room
from tests import test_agent_memory_mail as mail
from tests.meet_legacy_fixture import seed


QUESTION="What do you think of the launch color?"
HUMAN="The launch color is dark green."
AGENT="That fits the current palette."
MORE="Maybe a brighter launch shade?"


def say(service,ticket,*parts):
    lines=[dict(id="part_"+str(ms),role=role,text=text,**{"from":ms,"to":ms+750})
           for ms,role,text in parts]
    return cloud_voice.process(service,ticket,dict(lines=lines),meeting=True)["saved"]


class SignedMeetDialogue(TestCase):
    def setUp(self):
        self.v=room.VoiceMail()
        self.addCleanup(self.v.doCleanups)
        self.v.setUp()
        self.ticket=self.v.join()
        self.p=self.v.p
        self.p.now+=2
        self.assertEqual(say(self.v.service,self.ticket,(0,"user",HUMAN),(900,"assistant",AGENT)),0)

    def ask(self,during=None,question=QUESTION):
        key=self.v.dm(question)
        self.v.pump()
        if during:
            def answer(*args,**kwargs):
                during()
                return mail.offer("That seems appropriate.")
            self.v.model.side_effect=answer
        else:
            self.v.model.side_effect=None
            self.v.model.return_value=mail.offer("That seems appropriate.")
        self.v.worker.wake()
        self.assertEqual(self.v.chat()["items"][-1]["answers"],[key])
        packet=self.v.worker.packet()
        for text in (HUMAN,AGENT,MORE):
            self.assertNotIn(text,str(packet))
        return packet

    def no_speech(self):
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def more(self):
        self.p.now+=3
        self.assertEqual(say(self.v.service,self.ticket,(2100,"user",MORE)),0)

    def test_voice_continues_while_replying_on_same_topic(self):
        self.ask(self.more)
        self.ask(question="What did they say about the launch?")
        self.no_speech()
        self.assertEqual(self.v.model.call_count,2)

    def test_context_survives_many_new_results(self):
        def burst():
            self.p.now+=4
            for i in range(4):
                batch=[(2100+20*(i*20+j),"user","Copper sample number "+str(i*20+j)) for j in range(20)]
                self.assertEqual(say(self.v.service,self.ticket,*batch),0)
        packet=self.ask(burst,question="Which copper sample?")
        self.assertNotIn("Copper sample number",str(packet))
        self.no_speech()

    def test_chat_burst_keeps_current_explicit_exchange(self):
        for i in range(12):
            key=self.v.worker.ask("Private note "+str(i))
            # Previously consumed typed records; no model calls just to seed history.
            with self.p.db() as db:
                db.execute("UPDATE org_events SET unread=0 WHERE id=%s",(key,))
        packet=self.ask()
        self.assertIn(QUESTION,str(packet))
        self.no_speech()

    def test_real_relay_holds_partial_then_replies_without_new_speech_history(self):
        packets=[]
        ready=Event()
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
            self.p.now+=1
            terminal=batch.pop("terminal",False)
            self.assertNotIn("lines",batch)
            receipt=cloud_voice.process(self.v.service,self.ticket,batch,meeting=True,terminal=terminal)
            if "seconds" in batch:
                page=self.v.f.a.history("Choose dark green",transport=self.p.exchange)["studio"]
                packets.append(page)
                ready.set()
            return receipt
        asyncio.run(cloud_meet.relay(live.Peer(),events(),"test",self.v.actor,cloud_meet.Floor(),save))
        first,second=packets
        self.assertNotIn("Choose dark",str(first))
        for text in ("Choose dark green.","Agreed.",HUMAN,AGENT):
            self.assertNotIn(text,str(second))
        self.no_speech()

    def test_rejoin_reveals_no_prior_or_new_visit_speech(self):
        cloud_voice.end(self.v.service,self.ticket,departed=True)
        self.p.now+=960
        self.ticket=self.v.join()
        self.assertEqual(say(self.v.service,self.ticket,(0,"user",MORE)),0)
        self.ask()
        self.no_speech()

    def test_restricted_history_does_not_add_transcript(self):
        key=self.v.dm(QUESTION)
        packet=dict(messages=[dict(id=key,body=QUESTION)])
        trace=[]
        with self.p.db() as db:
            org_spoken.attach(db,store.member(db,self.v.actor),self.p.now,packet,trace,include_history=False)
        self.assertNotIn("recent_dialogue",packet)
        self.assertFalse(trace)

    def test_other_signed_actor_has_no_transcript(self):
        self.ask()
        own=self.v.f.a.history("launch color",transport=self.p.exchange)["studio"]
        other=self.p.agent.history("launch color",transport=self.p.exchange)["studio"]
        for text in (HUMAN,AGENT):
            self.assertNotIn(text,str((own,other)))
        self.no_speech()

    def legacy(self):
        lines=[dict(id=str(ms),role=role,text=body,**{"from":ms,"to":ms+750})
               for ms,role,body in ((0,"user",HUMAN),(900,"assistant",AGENT))]
        self.assertEqual(seed(self.v.service,self.ticket,lines,now=self.p.now),2)
        with self.p.db() as db:
            return org_voice_recall.rows(db,self.v.actor,self.p.now)

    def test_legacy_speaker_correction_invalidates_only_original_read(self):
        track=cloud_captions.Captions(None,"test",0)
        self.legacy()
        track.spacing([dict(id="0",role="user",text=HUMAN,**{"from":0,"to":750})])
        def identify(name):
            track.ingest([dict(speaker_uuid="a",speaker_name=name,timestamp_ms=0,duration_ms=750,
                               transcription=dict(transcript=HUMAN))],[],self.p.now)
            self.assertTrue(track.reconcile(self.p.service.swarm.db_path,self.ticket))
        identify("Blair")
        with self.p.db() as db:
            old=org_voice_recall.rows(db,self.v.actor,self.p.now)
            self.assertTrue(org_voice_recall.current(db,self.v.actor,old,self.p.now))
        identify("Jordan")
        with self.p.db() as db:
            self.assertFalse(org_voice_recall.current(db,self.v.actor,old,self.p.now))

    def test_legacy_withdrawn_line_invalidates_original_read(self):
        old=self.legacy()
        with self.p.db() as db:
            self.assertTrue(org_voice_recall.current(db,self.v.actor,old,self.p.now))
            note=db.execute("SELECT note FROM org_spoken WHERE speaker='user'").fetchone()[0]
            org_knowledge.withdraw(db,note,now=self.p.now)
            self.assertFalse(org_voice_recall.current(db,self.v.actor,old,self.p.now))
