"""Offline Meet receipts. Real relay and visit, in-process queues, disposable PostgreSQL only."""
import asyncio
from base64 import b64decode, b64encode
from contextlib import asynccontextmanager
import json
import threading
import time
from types import SimpleNamespace as Item
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_meet as meet, cloud_usage, cloud_voice, cloud_operator_live
from studio import cloud_captions, org_improve, org_knowledge, org_spoken, org_store, org_voice_recall
from tests.borrowed_fixture import drain_fixture_executor
from tests import meet_fixtures
from tests.native_pg_fixture import native_workspace


def words(text, start, end, who="output"):
    return Item(type=f"session.{who}_transcript.delta",event_id="event_"+str(start),
                delta=text,start_ms=start,end_ms=end)


FRAME=b64encode(b"\1\2"*480).decode()


def signed_meet(case,*,child=False,worker=False,now=None,room="fixture"):
    now=int(time.time()) if now is None else now
    team,actor=meet_fixtures.signed_workspace(case,child=child,worker=worker)
    team.now=now
    email="invited@example.invalid"
    with org_store.database(team.path,write=True) as db:
        db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,
                   key_ref,checked_at) VALUES(%s,'email','agentmail','member',%s,'fixture',%s)""",(actor,email,now))
    invite=cloud_calendar.Invitation(actor,room,"https://meet.google.com/abc-defg-hij",now-10,now+120,email)
    return team.path,team.service,invite,now


class Peer:
    def __init__(self):
        self.frames=[]
        self.done=asyncio.Event()
        self.received=asyncio.Event()

    async def send(self,data):
        self.frames.append(json.loads(data)["data"]["chunk"])
        self.received.set()

    async def wait_frames(self, count=1):
        while len(self.frames)<count:
            self.received.clear()
            await self.received.wait()

    async def __aiter__(self):
        await self.done.wait()
        if self.bad_audio:
            yield '{"trigger":"realtime_audio.mixed","bot_id":"bot_other"}'

    bad_audio=False


class Output(IsolatedAsyncioTestCase):
    async def transcript(self,events):
        heard=[]
        def save(batch):
            self.assertNotIn("lines",batch)
            return {"events":[],"relay_until":86400000}
        floor=meet.Floor()
        peer=Peer()
        self.feedback=[]
        feedback=self.feedback
        class Live:
            def __aiter__(self):
                return events(floor)

            async def send(self,event):
                feedback.append(event)
        await meet.relay(peer,Live(),"bot_one","a",floor,save,observe=heard.extend)
        self.chunks=peer.frames
        return len(peer.frames),[line["text"] for line in heard]

    async def test_short_replies_cannot_change_a_previous_number(self):
        for gap,one,two in ((50,"Pali shows 0.5 SYS"," No."),(80,"My test was 2.","3, en realidad.")):
            async def events(_):
                yield words(one,100,710,"input")
                yield words(two,710+gap,1500,"input")
            with self.subTest(gap=gap):
                self.assertEqual(await self.transcript(events),(0,[one,two]))

    async def test_touching_turns_need_matching_caption_evidence_on_both_sides(self):
        path,service,invite,now=signed_meet(self)
        ticket=invite.ticket
        from tests.meet_fixtures import choose_join
        choose_join(service, invite)
        cloud_voice.reserve(service,invite.actor,ticket,room=invite.room,expiry=invite.end,invitation=invite)
        meet._name(service,invite)
        meet._bot(service,ticket,"bot_test")
        cloud_voice.preflight(service,ticket,address=invite.address,admitted=True)
        cloud_voice.mark_live(service,ticket,"fixture")
        track=cloud_captions.Captions(None,"test",0,transient=True)
        first,last="Does the preview show the fee","sí, antes de confirmar"
        async def events():
            yield words(first,100,900,"input")
            yield words(last,900,2100,"input")
        def save(batch):
            self.assertNotIn("lines",batch)
            return cloud_voice.process(service,ticket,batch,meeting=True)
        await meet.relay(Peer(),events(),"bot_test","a",meet.Floor(),save,boundary=track.boundary,observe=track.observe)
        def caption(uid,name,at,length,text):
            track.ingest([dict(speaker_uuid=uid,speaker_name=name,timestamp_ms=at,
                              duration_ms=length,transcription=dict(transcript=text))],[],2200)
            return track.reconcile_live()
        self.assertEqual([line["text"] for line in track.live_lines],[first+last])
        self.assertFalse(caption("a","Ana",100,800,first))
        self.assertFalse(caption("b","Luz",900,1200,"unrelated"))
        self.assertEqual(caption("b","Luz",900,1200,last),
                         [dict(display="Ana",heard=first),dict(display="Luz",heard=last)])
        self.assertEqual(caption("a","Ana",100,801,first),
                         [dict(display="unknown",heard=first),dict(display="unknown",heard=last)])
        # Matching labels never produces a Studio note, history or shared event.
        with org_store.database(path) as db:
            self.assertFalse(org_spoken.history(db,"coordinator",int(time.time())+10))
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(org_voice_recall.rows(db,"coordinator",int(time.time())+10))

    async def test_muted_transcript_immediate_and_after_release(self):
        for late in (False,True):
            async def events(floor):
                self.assertTrue(floor.claim("b",FRAME))
                for _ in range(20):
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                if late:
                    floor.until=0
                yield words("Suppressed",0,400)
                yield words("Question",410,600,"input")
            with self.subTest(late=late):
                self.assertEqual(await self.transcript(events),(0,["Question"]))
                notice,=self.feedback
                self.assertEqual(notice["type"],"session.thinking.append")
                self.assertIn("not sent",notice["content"])
                self.assertNotIn("Suppressed",notice["content"])

    async def test_sent_words_arrive_during_someone_elses_reply(self):
        async def events(floor):
            for _ in range(20):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            floor.until=0
            self.assertTrue(floor.claim("b",FRAME))
            yield words("Delivered",0,400)
        self.assertEqual(await self.transcript(events),(20,["Delivered"]))

    async def test_delayed_loss_cannot_attach_to_next_reply(self):
        clock=0
        async def events(floor):
            nonlocal clock
            self.assertTrue(floor.claim("b",FRAME))
            for _ in range(20):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            floor.until=0
            clock=1.0
            for _ in range(20):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Suppressed",0,400)
            yield words("Delivered",1000,1300)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(20,["Delivered"]))

    async def test_overlapping_negation_does_not_become_a_positive_tail(self):
        clock=0
        async def events(floor):
            nonlocal clock
            self.assertTrue(floor.claim("b",FRAME))
            for index,token in enumerate(("I"," don't"," approve"," this"," release.")):
                clock=index*.12
                yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words(token,index*120,index*120+15)
            clock=1.4
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Fresh reply",1400,1415)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(1,["Fresh reply"]))

    async def test_participant_can_end_without_waiting_for_host_or_another_turn(self):
        closing=asyncio.Event()
        class Voice:
            async def __aiter__(self):
                yield Item(type="response.event",event={"type":"response.output_item.done",
                    "item":{"type":"function_call","call_id":"bye","name":"leave_call","arguments":"{}"}})
                await closing.wait()
                yield Item(type="session.closed",usage=Item(seconds=7))
            async def send(self,data):
                if data["type"]=="session.close":
                    closing.set()
        batches=[]
        def record(batch):
            batches.append(batch)
            return {"events":[],"leaving":bool(batch.get("tools"))}
        floor=meet.Floor()
        other=floor.listeners["other"]=[]
        await asyncio.wait_for(meet.relay(Peer(),Voice(),"bot_one","a",floor,record),3)
        self.assertTrue(closing.is_set())
        self.assertEqual(floor.listeners,{"other":other})
        self.assertEqual(batches[-1]["seconds"],7)

    async def test_late_primary_audio_after_a_new_question_in_either_order(self):
        for arrival in (.55,.80,1.20):
            for first_wins in (True,False):
                clock=0
                async def events(floor):
                    nonlocal clock
                    for i,win in enumerate((first_wins,not first_wins)):
                        clock=arrival if i else 0
                        if not win:
                            self.assertTrue(floor.claim("b",FRAME))
                        for _ in range(5):
                            yield Item(type="session.output_audio.delta",delta=FRAME)
                        if not i:
                            yield words("First",0,100)
                            yield words("Next?",320,400,"input")
                    clock=1.70
                    yield words("Second",650,750)
                with self.subTest(arrival=arrival,first=first_wins),patch.object(
                        meet,"time",Item(monotonic=lambda:clock)):
                    expected=["First","Next?"] if first_wins else ["Next?","Second"]
                    self.assertEqual(await self.transcript(events),(5,expected))

    async def test_withheld_burst_uses_its_first_caption_even_after_thinking_time(self):
        for next_start,expected in ((1160,(0,["Ready?"])),(1630,(1,["Ready?","New turn."]))):
            clock=0
            async def events(floor):
                nonlocal clock
                yield words("Ready?",0,200,"input")
                clock=.95
                self.assertTrue(floor.claim("b",FRAME))
                clock=.98
                yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*4320).decode())
                yield words("Don't",980,1160)
                clock=1.63
                yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words("New turn." if next_start==1630 else " go.",next_start,next_start+20)
            with self.subTest(start=next_start),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),expected)

    async def test_unplayed_text_cannot_displace_part_of_a_later_utterance(self):
        for split in (True,False):
            clock=0
            async def events(_):
                nonlocal clock
                yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words("One.",0,20)
                yield words("Unused.",20,40)
                clock=1.
                for _ in range(3):
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                if split:
                    yield words("Two",1000,1020)
                    yield words(" more.",1020,1060)
                else:
                    yield words("Two more.",1000,1060)
            with self.subTest(split=split),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),(4,["One.","Two more."]))

    async def test_late_caption_stays_with_the_pcm_before_the_interruption(self):
        async def events(_):
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Wait.",90,250,"input")
            yield words("Earlier.",10,30)
            yield words("Orphan.",30,50)
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Later.",320,340)
        self.assertEqual(await self.transcript(events),(2,["Wait.","Earlier.","Later."]))

    async def test_a_voice_draft_cannot_become_a_peer_caption(self):
        heard, saved = [], []
        floor=meet.Floor()
        floor.listeners["peer"]=heard
        floor.admitted["peer"]=0
        def record(batch):
            self.assertNotIn("lines",batch)
            return dict(events=[],relay_until=86400000)
        async def events():
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=0,end_ms=20)
            draft=Item(type="session.output_draft.delta",event_id="draft",delta="Proposed.",start_ms=0,end_ms=20)
            yield draft
            yield draft
            yield Item(type=draft.type,event_id="absent",delta="Unplayed.",start_ms=20,end_ms=60)
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=20,end_ms=40)
            yield words("Confirmed.",20,40)
        await meet.relay(Peer(),events(),"bot_one","a",floor,record,name="Member",
                         observe=lambda lines:saved.extend((line["role"],line["text"]) for line in lines))
        self.assertEqual(saved,[("assistant","Confirmed.")])
        self.assertEqual([msg["said"] for msg in heard],["Confirmed."])

    async def test_delayed_offsets_cannot_move_a_frame_across_admission(self):
        for timed in (False,True):
            clock=0
            floor=meet.Floor()
            heard=[]
            def packet(start):
                timecodes=dict(start_ms=start,end_ms=start+20) if timed else {}
                return Item(type="session.output_audio.delta",delta=FRAME,**timecodes)
            async def events():
                nonlocal clock
                yield packet(900)
                clock=.55
                floor.listeners["late"]=heard
                floor.admitted["late"]=clock
                clock=.8
                yield packet(1800)
                yield words("Earlier.",900,920)
                yield words("Current.",1800,1820)
            with self.subTest(timed=timed),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                await meet.relay(Peer(),events(),"bot_one","a",floor,
                                 lambda batch:dict(events=[],relay_until=86400000),name="Member")
                self.assertEqual([line["said"] for line in heard],["Current."])

    async def test_equal_pcm_duration_with_different_packet_boundaries(self):
        for size in (6144,1024,512,256):
            async def events(_):
                for _ in range(6144//size):
                    yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*size).decode())
                yield words("Complete.",0,256)
                yield words("No samples.",256,257)
            with self.subTest(size=size):
                self.assertEqual(await self.transcript(events),(6144//size,["Complete."]))

    async def test_suppressed_tail_and_packet_size_do_not_change_a_fresh_reply(self):
        for size in (20,80):
            for late in (True,False):
                clock=0
                async def events(floor):
                    nonlocal clock
                    self.assertTrue(floor.claim("b",FRAME))
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words("Withheld.",0,20)
                    clock=.65
                    yield words("Again?",400,650,"input")
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    clock=1.
                    for _ in range(800//size):
                        yield Item(type="session.output_audio.delta",
                                   delta=b64encode(b"\3\4"*(24*size)).decode())
                    if late:
                        yield words("Tail.",20,40)
                    yield words("Fresh.",1000,1800)
                with self.subTest(size=size,late=late),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                    self.assertEqual(await self.transcript(events),(800//size,["Again?","Fresh."]))

    async def test_resume_trims_the_suppressed_samples_even_inside_a_packet(self):
        stale=b"\5\6"*480
        fresh=b"\3\4"*(24*800)
        for size in (len(stale),1600,len(stale+fresh)):
            async def events(floor):
                nonlocal clock
                self.assertTrue(floor.claim("b",FRAME))
                yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words("Withheld.",0,20)
                clock=.65
                yield words("Again?",400,650,"input")
                clock=1.
                samples=stale+fresh
                for i in range(0,len(samples),size):
                    yield Item(type="session.output_audio.delta",delta=b64encode(samples[i:i+size]).decode())
                yield words("Tail.",20,40)
                yield words("Fresh.",1000,1800)
            clock=0
            with self.subTest(packet_bytes=size),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                _,lines=await self.transcript(events)
                self.assertEqual(lines,["Again?","Fresh."])
                self.assertEqual(b"".join(map(b64decode,self.chunks)),fresh)

    async def test_a_late_caption_cannot_release_the_tail_of_a_truncated_reply(self):
        clock=0
        async def events(floor):
            nonlocal clock
            self.assertTrue(floor.claim("b",FRAME))
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Withheld.",0,20)
            clock=.65
            yield words("Again?",400,650,"input")
            clock=1.
            for _ in range(60):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Do not continue.",1000,2200)
            clock=3.
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=3000,end_ms=3020)
            yield words("Hello.",3000,3020)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(1,["Again?","Hello."]))

    async def test_caption_without_pcm_cannot_borrow_the_next_untimed_burst(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("One.",0,20)
            yield words("Unplayed.",20,40)
            clock=1.
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Two.",1000,1020)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["One.","Two."]))

    async def test_incoming_speech_cannot_release_a_stalled_outgoing_fragment(self):
        for timed in (True,False):
            for start in (120,850):
                clock=0
                def packet(offset):
                    return Item(type="session.output_audio.delta",delta=FRAME,
                                **({"start_ms":offset,"end_ms":offset+20} if timed else {}))
                async def events(floor):
                    nonlocal clock
                    self.assertTrue(floor.claim("b",FRAME))
                    yield packet(100)
                    yield words("First",100,120)
                    clock=.5
                    yield words("Interruption",220,400,"input")
                    clock=.85
                    yield packet(start)
                    yield words("Last",start,start+20)
                with self.subTest(timed=timed,start=start),patch.object(
                        meet,"time",Item(monotonic=lambda:clock)):
                    expected=(1,["Interruption","Last"]) if start==850 else (0,["Interruption"])
                    self.assertEqual(await self.transcript(events),expected)

    async def test_no_sample_can_back_two_independent_captions(self):
        for pause in (.23,.83):
            for missing in (True,False):
                clock=0
                async def events(_):
                    nonlocal clock
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words("First.",0,20)
                    clock=pause-.10
                    if missing:
                        yield words("Missing.",20,40)
                    clock=pause
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words("Last.",int(pause*1000),int(pause*1000)+20)
                with self.subTest(pause=pause,missing=missing),patch.object(
                        meet,"time",Item(monotonic=lambda:clock)):
                    self.assertEqual(await self.transcript(events),(2,["First.","Last."]))

    async def test_later_timed_caption_keeps_its_untimed_packet_in_a_burst(self):
        # Transport buffering can deliver two separate replies at once.
        async def events(_):
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("First.",0,20)
            yield words("Unplayed.",20,40)
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Later.",1000,1020)
        with patch.object(meet,"time",Item(monotonic=lambda:0)):
            self.assertEqual(await self.transcript(events),(2,["First.","Later."]))

    async def test_continuation_can_follow_a_stalled_packet_across_both_clocks(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Hold",0,20)
            clock=.8
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words(" on.",20,40)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["Hold on."]))

    async def test_each_burst_has_its_own_lower_bound_even_after_a_question(self):
        for question in (False, True):
            clock=0
            async def events(_):
                nonlocal clock
                yield Item(type="session.output_audio.delta",delta=FRAME)
                clock=1.
                yield Item(type="session.output_audio.delta",delta=FRAME)
                if question:
                    yield words("Again?",1060,1090,"input")
                yield words("First.",0,20)
                yield words("Missing.",80,100)
                yield words("Next.",1000,1020)
            with self.subTest(question=question),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                count,lines=await self.transcript(events)
                self.assertEqual((count,[x for x in lines if x!="Again?"]),(2,["First.","Next."]))

    async def test_end_of_stream_does_not_relabel_already_played_sound(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("First.",0,20)
            clock=1.
            yield Item(type="session.output_audio.delta",delta=FRAME)
            clock=1.1
            yield words("Missing.",20,40)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["First."]))

    async def test_pause_and_split_packet_preserve_the_whole_phrase(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield words("Next?",0,150,"input")
            clock=.3
            yield words("Both",300,320)
            clock=.33
            yield Item(type="session.output_audio.delta",delta=FRAME)
            clock=.38
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words(" pieces.",350,390)
            clock=.4
            yield Item(type="session.output_audio.delta",delta=FRAME)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(3,["Next?","Both pieces."]))

    async def test_later_timestamp_can_disambiguate_a_stalled_reply(self):
        for question in (False,True):
            for gap in (0,90):
                clock=0
                async def events(_):
                    nonlocal clock
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words("First.",0,20)
                    clock=.91
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    if question:
                        yield words("Who?",950,1010,"input")
                    yield words("Discarded.",20+gap,40+gap)
                    yield Item(type="session.usage.updated",usage=Item(seconds=1))
                    yield words("Last.",910,930)
                with self.subTest(question=question,gap=gap),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                    count,lines=await self.transcript(events)
                    self.assertEqual((count,[x for x in lines if x!="Who?"]),(2,["First.","Last."]))

    async def test_pause_preserves_each_spoken_range_without_spending_silence(self):
        for gap in (17,53,107):
            for pcm in (False,True):
                clock=0
                async def events(_):
                    nonlocal clock
                    yield words("Next?",0,125,"input")
                    clock=.23
                    yield words("Keep",230,250)
                    clock=.28
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    if pcm:
                        clock+=.02
                        yield Item(type="session.output_audio.delta",delta=b64encode(bytes(48*gap)).decode())
                    clock=.3+gap/1000
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words(" both.",250+gap,270+gap)
                with self.subTest(gap=gap,pcm=pcm),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                    self.assertEqual(await self.transcript(events),(2,["Next?","Keep both."]))

    async def test_meter_does_not_spend_the_first_packet_after_a_gap_on_earlier_words(self):
        # The intervening usage report counts time. It does not identify
        # which reply the new sample belongs to, even when the buffer fills.
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("First.",0,20)
            yield words("Unplayed.",20,60)
            clock=1.
            for _ in range(2):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            yield Item(type="session.usage.updated",usage=Item(seconds=1))
            yield words("Later.",1000,1040)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(3,["First.","Later."]))

    async def test_backlogged_audio_cannot_prove_a_future_caption_across_a_gap(self):
        async def events(_):
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("First.",0,20)
            yield words("Unplayed.",210,230)
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Next.",20,40)
        with patch.object(meet,"time",Item(monotonic=lambda:0)):
            self.assertEqual(await self.transcript(events),(2,["First.","Next."]))

    async def test_leading_delta_waits_for_the_rest_of_the_timed_sentence(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield words("Which day?",0,170,"input")
            clock=.20
            yield words("Only",200,370)
            clock=.54
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\\1\\2"*24*170).decode())
            clock+=.17
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\\3\\4"*24*280).decode())
            yield words(" Thursday.",370,650)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["Which day?","Only Thursday."]))

    async def test_a_short_second_label_must_not_take_audio_from_the_leading_word(self):
        async def events(_):
            nonlocal clock
            yield words("Ready?",0,190,"input")
            clock=.30
            yield words("Never",300,300+first)
            clock=.67
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*cut).decode())
            yield words(" book.",300+first,720)
            clock+=cut/1000
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\3\4"*24*(420-cut)).decode())
        for first in (60,190,280,350):
            for cut in (20,180,400):
                clock=0
                with self.subTest(first=first,cut=cut), patch.object(meet,"time",Item(monotonic=lambda:clock)):
                    self.assertEqual(await self.transcript(events),(2,["Ready?","Never book."]))

    async def test_partial_delayed_audio_cannot_skip_to_a_shorter_suffix(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield words("A",300,520)
            clock=.67
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*200).decode())
            yield words("B",520,680)
            yield words("C",680,720)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(1,[]))

    async def test_split_caption_cannot_preempt_the_label_of_a_later_burst(self):
        async def events(_):
            nonlocal clock
            yield words("When?", 0, 120, "input")
            clock = .2
            yield words("Next", 200, 300)
            clock = 1.
            for size in packets:
                yield Item(type="session.output_audio.delta", delta=b64encode(bytes([1, 2])*24*size).decode())
                clock += size/1000
            yield words(" week.", 300, 500)
            yield Item(type="session.usage.updated", usage=Item(seconds=1))
            if replacement:
                yield words("Today.", 1000, 1300)
        for packets in ((300,), (100, 200), (150, 150)):
            for replacement in (False, True):
                clock = 0
                with self.subTest(packets=packets, replacement=replacement), patch.object(
                        meet, "time", Item(monotonic=lambda: clock)):
                    expected = "Today." if replacement else "Next week."
                    self.assertEqual(await self.transcript(events), (len(packets), ["When?", expected]))

    async def test_an_earlier_transport_delay_cannot_confirm_an_unplayed_continuation(self):
        def sound(ms):
            return Item(type="session.output_audio.delta", delta=b64encode(b"\1\2"*24*ms).decode())

        async def events(_):
            nonlocal clock
            clock = .53
            yield sound(310)
            yield words("First.", 140, 450)
            clock = .57
            yield words("Next", 470, 590)
            clock = 1.
            yield sound(280)
            yield words(" week.", 590, 750)
            yield Item(type="session.usage.updated", usage=Item(seconds=1))
            if replacement:
                yield words("Today.", 1000, 1280)

        for replacement in (False, True):
            clock = 0
            with self.subTest(replacement=replacement), patch.object(meet, "time", Item(monotonic=lambda:clock)):
                expected = "Today." if replacement else "Next week."
                self.assertEqual(await self.transcript(events), (2, ["First.", expected]))

    async def test_a_pause_does_not_anchor_an_older_same_length_caption(self):
        def sound(ms):
            return Item(type="session.output_audio.delta", delta=b64encode(b"\1\2"*24*ms).decode())

        async def events(_):
            nonlocal clock
            yield words("Which one?", 0, 150, "input")
            clock = .88
            yield sound(300)
            yield words("Monday.", 240, 540)
            clock += .3 + pause/1000
            yield sound(400)
            if replacement:
                yield words("Tuesday.", 880, 1180)
            yield words("At midday.", 1180+pause, 1580+pause)

        for pause in (0, 130):
            for replacement in (False, True):
                clock = 0
                with self.subTest(pause=pause, replacement=replacement), patch.object(
                        meet, "time", Item(monotonic=lambda: clock)):
                    day = "Tuesday." if replacement else "Monday."
                    self.assertEqual(await self.transcript(events), (2, ["Which one?", day, "At midday."]))

    async def test_confirmed_audio_cannot_also_back_a_competing_partial_caption(self):
        def sound(ms):
            return Item(type="session.output_audio.delta", delta=b64encode(b"\1\2"*24*ms).decode())

        async def events(_):
            nonlocal clock
            clock = .56
            yield sound(480)
            yield words("Notice.", 180, 660)
            clock = 1.17
            yield sound(320)
            yield words("Up.", 680, 840)
            yield sound(160)
            yield words("Go", 1170, 1170+split)
            yield words(" down.", 1170+split, 1650)

        for split in (300, 320):
            clock = 0
            with self.subTest(split=split), patch.object(meet, "time", Item(monotonic=lambda: clock)):
                self.assertEqual(await self.transcript(events), (3, ["Notice.", "Go down."]))

    async def test_a_packet_cut_cannot_confirm_an_older_caption(self):
        def sound(ms):
            return Item(type="session.output_audio.delta", delta=b64encode(b"\1\2"*24*ms).decode())

        async def events(_):
            nonlocal clock
            clock = .8
            yield sound(first)
            yield words("Earlier.", 180, 380)
            clock += first/1000
            yield sound(350-first)
            if labels == "both":
                yield words("Latest.", 1000, 1150)
            elif labels == "whole":
                yield words("Current.", 800, 1150)
            elif labels == "split":
                yield words("Cur", 800, 900)
                yield words("rent.", 900, 1150)

        cases = {"whole": ["Current."], "split": ["Current."],
                 "missing": [], "both": ["Earlier.", "Latest."]}
        for first in (175, 200, 225):
            for labels, expected in cases.items():
                clock = 0
                with self.subTest(first=first, labels=labels), patch.object(meet, "time", Item(monotonic=lambda:clock)):
                    self.assertEqual(await self.transcript(events), (2, expected))

    async def test_two_delayed_labels_cannot_spend_one_packet_twice(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield words("Next?",0,140,"input")
            clock=1.2
            yield Item(type="session.output_audio.delta",delta=b64encode(b"\\1\\2"*24*280).decode())
            clock=1.48
            yield words("Monday.",230,510)
            yield words("Friday.",1200,1480)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(1,["Next?","Friday."]))

    async def test_old_tail_cannot_bridge_silence_into_the_next_burst(self):
        for interrupted in (True,False):
            clock=0
            async def events(_):
                nonlocal clock
                yield Item(type="session.output_audio.delta",delta=FRAME)
                clock=1.
                yield Item(type="session.output_audio.delta",delta=FRAME)
                if interrupted:
                    yield words("Who?",1040,1100,"input")
                yield words("Ready.",0,17)
                yield words("Not delivered.",400,420)
                yield words("Here.",1000,1020)
            with self.subTest(interrupted=interrupted),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                before=["Who?"] if interrupted else []
                self.assertEqual(await self.transcript(events),(2,before+["Ready.","Here."]))

    async def test_new_sentence_cannot_be_assumed_to_continue_during_playout(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Done.",0,20)
            clock=1.
            yield Item(type="session.output_audio.delta",delta=FRAME)
            clock+=.005
            yield words("Unrelated.",20,40)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["Done."]))

    async def test_leading_words_survive_a_pause_and_the_next_queued_sentence(self):
        for delay,ahead in ((0,True),(.1,True),(0,False),(.1,False)):
            clock=0
            async def events(_):
                nonlocal clock
                yield words("Skip",0,20)
                for position in (0,.04,.06):
                    clock=delay+position
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                clock=delay+.081
                if ahead:
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words(" this.",40,80)
                if not ahead:
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words("Next.",80,100)
            with self.subTest(delay=delay,ahead=ahead),patch.object(meet,"time",Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),(4,["Skip this.","Next."]))

    async def test_a_packet_stall_does_not_delete_samples_from_a_single_caption(self):
        clock=0
        async def events(_):
            nonlocal clock
            yield Item(type="session.output_audio.delta",delta=FRAME)
            clock=.9
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Complete.",50,90)
        with patch.object(meet,"time",Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events),(2,["Complete."]))

    async def test_unplayed_suffix_does_not_survive_into_the_next_turn(self):
        async def events(floor):
            yield words("Start",20,730,"input")
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Unplayed",850,1400)
            yield words("Again?",1450,1800,"input")
            for _ in range(28):
                yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Now",1900,2450)
        self.assertEqual(await self.transcript(events),(29,["Start","Again?","Now"]))

    async def test_interrupt_then_resume_preserves_each_delivered_sample(self):
        def packet(mark, duration):
            return Item(type="session.output_audio.delta", delta=b64encode(bytes([mark])*48*duration).decode())
        for order in ("all", "each", "interleaved", "replayed", "pause", "ahead"):
            clock = 0
            async def events(floor):
                nonlocal clock
                yield words("First?", 0, 200, "input")
                clock = .50
                self.assertTrue(floor.claim("b", FRAME))
                clock = .53
                yield packet(5, 200)
                yield words("Muted.", 530, 730)
                clock = 1.07
                yield words("Again?", 900, 1070, "input")
                clock = 1.43
                yield packet(31, 300)
                if order == "each":
                    yield words("Do not", 1430, 1730)
                clock = 1.73
                gap = 40 if order == "pause" else 0
                if gap:
                    yield packet(0, gap)
                    clock += gap / 1000
                yield packet(32, 300)
                if order in ("interleaved", "ahead"):
                    yield words("Do not", 1430, 1730)
                if order == "ahead":
                    yield words(" release yet.", 1730, 2230)
                if order == "each":
                    yield words(" release", 1730, 2030)
                clock += .30
                yield packet(33, 200)
                if order == "ahead":
                    return
                if order in ("all", "pause", "replayed"):
                    yield words("Do not", 1430, 1730)
                if order == "replayed":
                    yield words("Do not", 1430, 1730)
                if order != "each":
                    yield words(" release", 1730+gap, 2030+gap)
                yield words(" yet.", 2030+gap, 2230+gap)
            with self.subTest(order=order), patch.object(meet, "time", Item(monotonic=lambda:clock)):
                _, lines = await self.transcript(events)
                self.assertEqual(self.chunks, [packet(k, d).delta for k,d in ((31,300),(32,300),(33,200))])
                self.assertEqual("".join(lines), "First?Again?Do not release yet.")

    async def test_segmenting_the_question_cannot_erase_an_earlier_reply(self):
        for split in (True,False):
            clock = 0
            async def events(_):
                nonlocal clock
                yield Item(type="session.output_audio.delta", delta=FRAME)
                clock = .70
                if split:
                    yield words("Why",440,580,"input")
                    yield words(" now?",580,700,"input")
                else:
                    yield words("Why now?",440,700,"input")
                yield words("Wait.",0,20)
                clock = 1.06
                yield Item(type="session.output_audio.delta", delta=FRAME)
                yield words("Later.",1060,1080)
            with self.subTest(split=split), patch.object(meet, "time", Item(monotonic=lambda:clock)):
                frames, lines = await self.transcript(events)
                self.assertEqual(frames, 2)
                self.assertEqual(sorted(line.strip() for line in lines if line.strip().endswith(".")), ["Later.", "Wait."])

    async def test_contested_labels_need_both_playout_boundaries(self):
        # A late packet can have several plausible captions of equal duration.
        # Check a partial overlap, a gap and a match, then a separate reply.
        for candidate,expected in ((640,[]),(800,["Second."]),(1170,["First."])):
            for cut in (80,200,320):
                clock=0
                async def events(_):
                    nonlocal clock
                    for offset,size in ((0,cut),(cut,320-cut)):
                        if not size:
                            continue
                        clock=(800+offset)/1000
                        yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*size).decode())
                        if not offset:
                            yield words("First.",120,440)
                    clock=1.7
                    yield Item(type="session.output_audio.delta",delta=FRAME)
                    yield words("Sec",candidate,candidate+90)
                    yield words("ond.",candidate+90,candidate+320)
                    yield words("Done.",1700,1720)
                with self.subTest(candidate=candidate, cut=cut), patch.object(
                        meet,"time",Item(monotonic=lambda:clock)):
                    _,lines=await self.transcript(events)
                    self.assertEqual(lines,expected+["Done."])

    async def test_disputed_audio_keeps_only_supported_phrases(self):
        def packet(ms):
            return Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*ms).decode())

        for size,expected in ((240,[]),(220,["Yellow."])):
            clock=0
            async def events(_):
                nonlocal clock
                # An earlier, measured network delay cannot identify an
                # unrelated later phrase when the clock has changed.
                clock=.25
                greeting=packet(40)
                greeting.start_ms,greeting.end_ms=0,40
                yield greeting
                yield words("Welcome.",0,40)
                clock=.89
                yield packet(240)
                yield words("Yellow.",100,340)
                clock=1.4
                yield packet(360)
                yield words("Green.",430,430+size)
                yield words("Call me.",1400,1760)
            with self.subTest(size=size), patch.object(meet,"time",Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),(3,["Welcome."]+expected+["Call me."]))

    async def test_competing_labels_on_opposite_sides_of_an_audible_word(self):
        for cut in (80,160,230):
            clock=0
            async def events(_):
                nonlocal clock
                clock=.83
                yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*320).decode())
                yield words("Friday.",90,230)
                clock=1.7
                yield Item(type="session.output_audio.delta",delta=FRAME)
                yield words("Sat",830,830+cut)
                yield words("urday.",830+cut,1150)
                yield words("Sunday.",1200,1380)
                yield words("OK.",1700,1720)
            with self.subTest(cut=cut), patch.object(meet,"time",Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),(2,["Saturday.","OK."]))

    async def test_a_delayed_reply_cannot_prove_an_unsent_caption_of_equal_length(self):
        clock = 0
        async def events(_):
            nonlocal clock
            yield words("Ready?", 0, 220, "input")
            clock = .28
            yield words("Proceed.",280,600)
            clock = 1.36
            yield Item(type="session.output_audio.delta", delta=b64encode(b"\1\2"*24*320).decode())
            # Let the periodic write run between the sound and its transcript.
            await asyncio.sleep(.26)
            clock = 1.68
            yield words("Not yet.",1360,1680)
        with patch.object(meet, "time", Item(monotonic=lambda:clock)):
            self.assertEqual(await self.transcript(events), (1, ["Ready?", "Not yet."]))

    async def test_a_later_question_or_close_cannot_validate_an_unheard_caption(self):
        for question in (False, True):
            clock = 0
            async def events(_):
                nonlocal clock
                yield words("Ready?",0,220,"input")
                clock = .28
                yield words("Proceed.",280,600)
                clock = 1.36
                yield Item(type="session.output_audio.delta",delta=b64encode(b"\1\2"*24*320).decode())
                if question:
                    clock = 1.78
                    yield words("Why?",1710,1780,"input")
                    yield words("Not yet.",1360,1680)
            with self.subTest(question=question), patch.object(meet, "time", Item(monotonic=lambda:clock)):
                self.assertEqual(await self.transcript(events),
                                 (1, ["Ready?", "Why?", "Not yet."] if question else ["Ready?"]))

    async def test_pending_first_caption_needs_its_own_duration(self):
        for frames in (1,2):
            async def events(_):
                yield words("Hello.",850,890)
                for _ in range(frames):
                    yield Item(type="session.output_audio.delta",delta=FRAME)
            with self.subTest(frames=frames):
                self.assertEqual(await self.transcript(events),(frames,["Hello."] if frames==2 else []))

    async def test_an_interruption_cannot_give_old_pcm_a_new_caption(self):
        async def events(_):
            yield Item(type="session.output_audio.delta",delta=FRAME)
            yield words("Wait.",110,290,"input")
            yield words("Proceed.",370,390)
        self.assertEqual(await self.transcript(events),(1,["Wait."]))

    async def test_audio_metadata_cannot_extend_the_recorded_duration(self):
        async def events(_):
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=300,end_ms=600)
            yield words("Hold.",300,320)
            yield words("Proceed.",320,600)
        self.assertEqual(await self.transcript(events),(1,["Hold."]))

    async def test_no_audio_is_not_a_spoken_answer(self):
        async def events(floor):
            yield words("No corresponding audio",0,120)
            yield Item(type="session.output_audio.delta",delta="AAA=")
            yield words("Silence",150,200)
        self.assertEqual(await self.transcript(events),(0,[]))

    async def test_timed_frames_do_not_credit_gaps_or_partial_delivery(self):
        async def events(floor):
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=500,end_ms=520)
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=560,end_ms=580)
            yield words("Partly missing",500,580)
            yield words("Gap",520,560)
            yield words("Forwarded",560,580)
        self.assertEqual(await self.transcript(events),(2,["Forwarded"]))


class Departures(IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        # A canceled watcher can leave its native poll running in the loop's
        # executor. All watcher tasks have settled before schema cleanup.
        await drain_fixture_executor()

    async def simulate(self,exit_kind,*,seconds=13,reason="close_requested",provisional=8):
        path,service,invite,now=signed_meet(self,child=exit_kind=="retire")
        meet_fixtures.preload_sdk()
        actor=invite.actor
        peer=Peer()
        loop=asyncio.get_running_loop()
        closed,started,stop=asyncio.Event(),asyncio.Event(),asyncio.Event()
        if exit_kind=="settling":
            ending,release=asyncio.Event(),threading.Event()
            finish=cloud_voice.end
            def hold_end(*args,**kwargs):
                loop.call_soon_threadsafe(ending.set)
                if not release.wait(3):
                    raise AssertionError("Timed out waiting for final accounting.")
                return finish(*args,**kwargs)
            self.enterContext(patch.object(cloud_voice,"end",side_effect=hold_end))
        leaves=[]
        class Live:
            handoffs=displays=True
            async def recv(self):
                return Item(type="session.started",session=Item(id="live_test"))
            async def send(self,event):
                if event["type"]=="session.close":
                    closed.set()
            async def __aiter__(self):
                yield Item(type="session.usage.updated",usage=Item(seconds=provisional))
                started.set()
                await closed.wait()
                yield words("Last words",500,800,"input")
                if exit_kind=="shorten":
                    yield words("Late words",11900,12080,"input")
                if exit_kind=="lost receipt":
                    return
                yield Item(type="session.closed",reason=reason,
                           usage=Item(seconds=seconds) if seconds is not None else None)

        @asynccontextmanager
        async def connect(binding,*,authorize=None):
            self.assertIsInstance(binding,cloud_operator_live.Binding)
            self.assertEqual(binding,cloud_voice.preflight(service,binding.ticket,address=binding.address))
            yield Live()
        self.enterContext(patch.object(cloud_operator_live,"meeting",connect))
        @asynccontextmanager
        async def slot():
            f=loop.create_future()
            f.set_result(peer)
            yield "wss://voice.invalid/trial",f
        def api(url,body=None):
            if not url:
                return {"id":"bot_one"}
            if url.endswith("/leave"):
                leaves.append(url)
                return {}
            return {"state":"joined_not_recording"}
        async def attend(*args):
            try:
                await meet.visit(*args)
            finally:
                stop.set()

        events={actor:invite}
        def poll(stamp, *, replies):
            if not events:
                if stamp<at:
                    return {actor:invite}  # poll started before the simulated edit
                if exit_kind=="calendar outage":
                    raise OSError("fixture")
            return dict(events)
        meet_fixtures.choose_join(service,invite)
        async with asyncio.timeout(5):
            watcher=asyncio.create_task(meet.watch(service,Item(poll=poll),api,
                                                  Item(slot=slot),stop,interval=.01,attend=attend))
            try:
                await started.wait()
                if exit_kind=="stop":
                    stop.set()
                elif exit_kind=="retire":
                    with org_store.database(path,write=True) as db:
                        org_store.retire(db,int(time.time()),org_store.member(db,actor),"Seat changed.",True,owner=True)
                        self.assertEqual(db.execute("SELECT state FROM org_attendance").fetchone()[0],"held")
                elif exit_kind in ("withdraw","calendar outage"):
                    # The buffered 500–800 ms words precede a withdrawal at
                    # nine seconds. A real withdrawal at t=0 keeps no speech.
                    with org_store.database(path) as db:
                        at=db.execute("SELECT start+9 FROM org_calls").fetchone()[0]
                    self.enterContext(patch("time.time",return_value=at))
                    events.clear()
                elif exit_kind=="shorten":
                    from dataclasses import replace
                    with org_store.database(path) as db:
                        start=db.execute("SELECT start FROM org_calls").fetchone()[0]
                    events[actor]=replace(invite,end=start+12)
                    while True:
                        with org_store.database(path) as db:
                            if db.execute("SELECT expires-start FROM org_calls").fetchone()[0]==12:
                                break
                        await asyncio.sleep(.01)
                    stop.set()
                elif exit_kind=="watcher lost":
                    watcher.cancel()
                else:
                    peer.bad_audio=exit_kind=="wrong bot"
                    peer.done.set()
                if exit_kind=="settling":
                    await ending.wait()
                    watcher.cancel()
                    try:
                        await asyncio.wait([watcher],timeout=.04)
                        self.assertFalse(watcher.done(),"Watcher left before the call receipt committed.")
                    finally:
                        release.set()
                if exit_kind in ("watcher lost","settling"):
                    with self.assertRaises(asyncio.CancelledError):
                        await watcher
                else:
                    await watcher
            finally:
                if not watcher.done():
                    watcher.cancel()
                    await asyncio.gather(watcher,return_exceptions=True)
        self.assertEqual(leaves,["/bot_one/leave"])
        self.assertTrue(closed.is_set())
        self.assertEqual(peer.frames,[])
        with org_store.database(path) as db:
            # Final receipts survive any exit; private last words never
            # cross into the shared Studio transcript.
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
            status,finished=db.execute("SELECT status,finished FROM org_calls").fetchone()
            # The simulated withdrawal advances nine seconds and can cross
            # a UTC hour boundary. Report the bucket containing the outcome.
            usage=cloud_usage.summary(db,finished)
            failures=org_improve.voice_signals(db,finished)["recent"]["counts"].get("delivery_failed",0)
            return status,usage["voice_seconds"],usage["voice_unreported"],failures

    async def test_cancellation_waits_for_final_database_commit(self):
        self.assertEqual(await self.simulate("settling",seconds=11),("ended",11,0,0))

    async def test_delivery_failure_over_an_hour_boundary(self):
        self.enterContext(patch("time.time",return_value=1800003599))
        self.assertEqual(await self.simulate("calendar outage"),("interrupted",13,0,1))

    async def test_retiring_an_active_member_closes_the_relay_and_only_settles_usage(self):
        self.assertEqual(await self.simulate("retire",seconds=11),("ended",11,0,0))

    async def test_calendar_shortening_limits_buffered_words_but_keeps_receipt(self):
        self.assertEqual(await self.simulate("shorten",seconds=12),("ended",12,0,0))

    async def test_final_usage_on_normal_and_intentional_exits(self):
        for kind in ("eof","withdraw","stop"):
            with self.subTest(exit=kind):
                self.assertEqual(await self.simulate(kind),("ended",13,0,0))

    async def test_provisional_usage_cannot_confirm_a_clean_exit(self):
        for kind in ("eof","withdraw","stop"):
            with self.subTest(exit=kind):
                self.assertEqual(await self.simulate(kind,seconds=None),("ended",8,1,0))

    async def test_delivery_failure_is_independent_of_a_final_receipt(self):
        self.assertEqual(await self.simulate("wrong bot"),("interrupted",13,0,1))
        self.assertEqual(await self.simulate("calendar outage"),("interrupted",13,0,1))
        self.assertEqual(await self.simulate("watcher lost"),("interrupted",13,0,1))
        self.assertEqual(await self.simulate("eof",reason="connection_lost"),("interrupted",13,0,1))
        self.assertEqual(await self.simulate("lost receipt"),("interrupted",8,1,1))

    async def test_cumulative_receipt_never_moves_backwards_and_zero_is_valid(self):
        self.assertEqual(await self.simulate("withdraw",seconds=3),("ended",8,1,0))
        self.assertEqual(await self.simulate("stop",seconds=0,provisional=0),("ended",0,0,0))

    async def test_stop_during_reservation_does_not_create_an_outage(self):
        path,service,invite,now=signed_meet(self)
        meet_fixtures.preload_sdk()
        stop=asyncio.Event()
        release=threading.Event()
        loop=asyncio.get_running_loop()
        original=cloud_voice.reserve
        active=[]
        def reserve(*args,**kw):
            result=original(*args,**kw)
            loop.call_soon_threadsafe(stop.set)
            if not release.wait(3):
                raise TimeoutError("Reservation was never released.")
            return result
        async def attend(*args):
            active.append(asyncio.current_task())
            await meet.visit(*args)
        meet_fixtures.choose_join(service,invite)
        with patch.object(cloud_voice,"reserve",reserve):
            async with asyncio.timeout(5):
                watcher=asyncio.create_task(meet.watch(service,Item(poll=lambda _, *, replies:{invite.actor:invite}),
                                                     None,None,stop,attend=attend))
                try:
                    await stop.wait()
                    while not active[0].cancelling():
                        await asyncio.sleep(0)
                finally:
                    release.set()
                    await watcher
        self.assertTrue(active[0].cancelled())
        with org_store.database(path) as db:
            self.assertEqual(tuple(db.execute("SELECT status,remote FROM org_calls").fetchone()),("ended",""))
            self.assertEqual(org_improve.voice_signals(db,now)["recent"]["counts"].get("unavailable",0),0)

    def test_legacy_calls_and_private_voice_keep_their_usage_semantics(self):
        path,service,invite,now=signed_meet(self,worker=True)
        with org_store.database(path,write=True) as db:
            org_spoken.install(db)
            # The current schema represents an absent final receipt as NULL;
            # the older interrupted row below deliberately omits usage_final.
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                remote,deployment,live_seconds) VALUES ('old','coordinator','Meet','team',%s,%s,
                'interrupted',1,'prior','test',7)""",(now-10,now))
            self.assertIsNone(db.execute("SELECT usage_final FROM org_calls WHERE ticket='old'").fetchone()[0])
            self.assertEqual(cloud_usage.summary(db,now)["voice_unreported"],1)
        for failed in (False,True):
            ticket="private_fixture_ticket_"+str(failed)
            cloud_voice.reserve(service,"coordinator",ticket)
            cloud_voice.mark_live(service,ticket,ticket)
            cloud_voice.process(service,ticket,dict(seconds=3))
            with self.assertRaises(ValueError):
                cloud_voice.process(service,ticket,dict(seconds=3,terminal=True))
            cloud_voice.end(service,ticket,failed=failed)
        with org_store.database(path) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT usage_final FROM org_calls")],
                             [None,None,None])
            usage=cloud_usage.summary(db,now)
            self.assertEqual((usage["voice_seconds"],usage["voice_unreported"]),(13,2))


class ReturnWatch(IsolatedAsyncioTestCase):
    """Real connector, tools and call receipts. No socket, microphone or online account."""
    async def asyncSetUp(self):
        # A real signed attendee and separately placed founder. Test the
        # supported built-in static portraits, not a fabricated renderer.
        self.enterContext(patch.dict("os.environ",STUDIO_CANONICAL_APPEARANCE="0"))
        team,self.actor=meet_fixtures.signed_workspace(self,child=True)
        meet_fixtures.preload_sdk()
        self.path,self.service=team.path,team.service
        self.now=int(time.time())
        email="member@example.invalid"
        self.invite=cloud_calendar.Invitation(self.actor,"abc","https://meet.google.com/abc-defg-hij",
                                               self.now-15,self.now+420,email)
        with org_store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,
                   key_ref,checked_at) VALUES(%s,'email','agentmail','member',%s,'fixture',%s)""",
                   (self.actor,email,self.now))
        self.stop=asyncio.Event()
        self.calendar=Item(poll=lambda _, *, replies:{self.actor:self.invite})
        self.visits=[]
        self.leaves=[]
        self.states={}
        self.started=asyncio.Queue()
        self.delay=False
        self.addAsyncCleanup(drain_fixture_executor)

    def api(self,path,body=None):
        if not path:
            self.visits.append(body)
            bot="bot_"+str(len(self.visits))
            self.states["/"+bot]="joined_not_recording"
            return dict(id=bot)
        if path.endswith("/leave"):
            self.leaves.append(path)
            self.states[path[:-6]]="leaving" if self.delay else "ended"
        return {"state":self.states[path.removesuffix("/leave")]}

    @asynccontextmanager
    async def slot(self):
        self.peer=Peer()
        ready=asyncio.get_running_loop().create_future()
        ready.set_result(self.peer)
        yield "wss://voice.invalid/test",ready

    @asynccontextmanager
    async def connect(self,binding,*,authorize=None):
        self.assertIsInstance(binding,cloud_operator_live.Binding)
        self.assertEqual(binding,cloud_voice.preflight(self.service,binding.ticket,address=binding.address))
        q=asyncio.Queue()
        class Live:
            handoffs=displays=True
            async def recv(inner):
                if getattr(self,"withdraw_start",False):
                    self.change(await self.wait("connecting"),"leave")
                return Item(type="session.started",session=Item(id="live_test"))
            async def send(inner,event):
                if event["type"]=="session.close":
                    await asyncio.sleep(getattr(self,"close_delay",0))
                    await q.put(Item(type="session.closed",reason="close_requested",usage=Item(seconds=7)))
            async def __aiter__(inner):
                self.started.put_nowait(q)
                while True:
                    yield await q.get()
        yield Live()

    @asynccontextmanager
    async def worker(self):
        self.stop.clear()
        with patch.object(cloud_operator_live,"meeting",side_effect=self.connect):
            task=asyncio.create_task(meet.watch(self.service,self.calendar,self.api,self,self.stop,interval=.03))
            try:
                async with asyncio.timeout(6):
                    if not self.visits:
                        # First synthetic visit chooses the actual offered
                        # occurrence. A second watcher never re-chooses it.
                        reference=await self.wait("offered")
                        self.assertEqual(self.visits,[])
                        self.change(reference,"join")
                    yield
            finally:
                self.stop.set()
                await asyncio.wait_for(task,2)

    async def wait(self,state):
        from studio import org_attendance
        while True:
            with org_store.database(self.path) as db:
                view=org_attendance.view(db,self.actor,int(time.time()))
            if view and view["state"]==state:
                return view["reference"]
            await asyncio.sleep(.015)

    def change(self,reference,intent):
        from studio import org_attendance
        with org_store.database(self.path,write=True) as db:
            result=org_attendance.request(db,self.actor,int(time.time()),reference,intent)
            self.assertTrue(result["accepted"],result)
            return result

    async def test_start_acknowledged_during_withdrawal_only_keeps_receipts(self):
        self.withdraw_start=True
        async with self.worker():
            await self.wait("staying out")
        with org_store.database(self.path) as db:
            row=db.execute("SELECT remote,live_seconds,usage_final,status FROM org_calls").fetchone()
            self.assertEqual(tuple(row),("live_test",7,1,"interrupted"))
            self.assertEqual(cloud_usage.summary(db,self.now)["voice_seconds"],7)
        self.assertEqual(self.leaves,["/bot_1/leave"])

    async def test_slow_poll_and_health_write_do_not_use_up_the_exit_grace(self):
        clock=[self.now]
        observed=[]
        def deleted(_, *, replies):
            clock[0]+=6
            return {}
        def observe(ok):
            if self.leaves and self.calendar.poll==deleted:
                with org_store.database(self.path) as db:
                    observed.append(tuple(db.execute("SELECT live_seconds,usage_final,status FROM org_calls").fetchone()))
                clock[0]+=2
                self.calendar.poll=lambda _, *, replies:{}
        self.service.calendar_checked=observe
        with patch("time.time",side_effect=lambda:clock[0]):
            async with self.worker():
                await self.started.get()
                self.calendar.poll=deleted
                while not observed:
                    await asyncio.sleep(.015)
        self.assertEqual(observed,[(7,1,"ended")])
        self.assertEqual(len(self.leaves),1)

    async def test_pending_status_does_not_block_next_calendar_withdrawal(self):
        busy=threading.Event()
        done=threading.Event()
        def observe(ok):
            busy.set()
            done.wait(4)
        async with self.worker():
            await self.started.get()
            self.service.calendar_checked=observe
            try:
                self.assertTrue(await asyncio.to_thread(busy.wait,1))
                self.calendar.poll=lambda _, *, replies:{}
                async with asyncio.timeout(2):
                    while not self.leaves:
                        await asyncio.sleep(.01)
                self.assertEqual(len(self.leaves),1)
                with org_store.database(self.path) as db:
                    self.assertEqual(db.execute("SELECT state FROM org_attendance").fetchone()[0],"held")
            finally:
                done.set()

    async def test_poll_during_member_departure_does_not_cancel_final_usage(self):
        self.close_delay=.15
        async with self.worker():
            q=await self.started.get()
            await q.put(Item(type="response.event",event={"type":"response.output_item.done",
                              "item":dict(type="function_call",name="leave_call",call_id="bye",arguments="{}")}))
            await self.wait("staying out")
        with org_store.database(self.path) as db:
            row=db.execute("SELECT status,live_seconds,usage_final FROM org_calls").fetchone()
            self.assertEqual(tuple(row),("ended",7,1))

    async def test_link_drop_choices_delayed_bot_exit_and_intentional_voice_exit(self):
        async with self.worker():
            await self.started.get()
            self.delay=True
            self.peer.done.set()
            await self.wait("dropped")
            self.assertEqual(len(self.visits),1)
            self.states["/bot_1"]="ended"
            reference=await self.wait("decide")
            await asyncio.sleep(.12)
            self.assertEqual(len(self.visits),1)
            self.delay=False
            self.change(reference,"rejoin")
            q=await self.started.get()
            await q.put(Item(type="response.event",event={"type":"response.output_item.done",
                             "item":dict(type="function_call",name="leave_call",call_id="bye",arguments="{}")}))
            await self.wait("staying out")
        async with self.worker():
            await asyncio.sleep(.14)
        self.assertEqual(len(self.visits),2)
        self.assertEqual(self.leaves,["/bot_1/leave","/bot_2/leave"])
        self.assertNotEqual(*[v["deduplication_key"] for v in self.visits])
        with org_store.database(self.path) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT live_seconds,usage_final FROM org_calls")],
                             [(7,1),(7,1)])

    async def test_voice_reconnect_then_actor_privacy_while_rejoining(self):
        async with self.worker():
            q=await self.started.get()
            self.delay=True
            await q.put(Item(type="response.event",event={"type":"response.output_item.done",
                   "item":dict(type="function_call",name="meet_attendance",call_id="audio",
                               arguments='{"action":"rejoin","reference":"here"}')}))
            ref=await self.wait("departure unconfirmed")
            self.change(ref,"leave")
            self.states["/bot_1"]="ended"
            ref=await self.wait("staying out")
            await asyncio.sleep(.12)
            self.assertEqual(len(self.visits),1)
            self.delay=False
            self.change(ref,"join")
            await self.started.get()
            self.change(await self.wait("connected"),"leave")
            await self.wait("staying out")
            self.assertEqual(len(self.visits),2)

    async def test_host_departure_is_not_a_reconnect_opportunity(self):
        async with self.worker():
            await self.started.get()
            self.states["/bot_1"]="ended"
            self.peer.done.set()
            await self.wait("out")
            self.assertEqual(len(self.visits),1)


class CaptionParts(TestCase):
    ticket="meet_pali_test_000000000"
    first="The Pali amount is 0."
    last="0025 SYS, not 25."

    def setUp(self):
        now=int(time.time())
        self.path=self.enterContext(native_workspace("demo",now=now))
        self.now=now+10
        with org_store.database(self.path,write=True) as db:
            org_spoken.install(db)
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment,room)
                        VALUES(%s,'coordinator','Meet','studio',%s,%s,'live',1,'historical','pali')""",
                       (self.ticket,now,now+120))
        self.track=cloud_captions.Captions(None,"test",0)
        lines=[{"id":"one","role":"user","from":200,"to":710,"text":self.first},
               {"id":"two","role":"user","from":955,"to":1550,"text":self.last}]
        self.track.spacing(lines)
        with org_store.database(self.path,write=True) as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(self.ticket,)).fetchone()
            org_spoken.write(db,call,org_store.member(db,"coordinator"),lines,self.now)
            # Seed historical notes only: new Meet receipts never write speech.

    def evidence(self,text,*,end=1550):
        self.track.ingest([dict(speaker_uuid="a",timestamp_ms=200,duration_ms=end-200,
                          speaker_name="Mark",transcription=dict(transcript=text))],[],self.now)
        return self.track.reconcile(self.path,self.ticket)

    def history(self):
        with org_store.database(self.path) as db:
            return [(r.get("display_name"),r["text"]) for r in
                    org_spoken.history(db,"coordinator",self.now,include_text=False)]

    def test_long_speaker_updates_and_revocations_preserve_the_entire_correction(self):
        first=("To make sure everyone understands the Pali fee before we publish the updated wallet example, "
               "the only value we should use in that screenshot is 0.0025 SYS, not 0.025 SYS")
        second="Revisemos el importe. "*8+"−0,0025 SYS"
        line=dict(id="three",role="user",text=first+" "+second)
        line.update({"from":2200,"to":5200})
        with org_store.database(self.path,write=True) as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(self.ticket,)).fetchone()
            org_spoken.write(db,call,org_store.member(db,"coordinator"),[line],self.now)
        def caption(uid,name,start,end,text):
            return dict(speaker_uuid=uid,timestamp_ms=start,duration_ms=end-start,
                        speaker_name=name,transcription=dict(transcript=text))
        def update(*rows):
            self.track.ingest(rows,[],self.now)
            return self.track.reconcile(self.path,self.ticket)
        self.assertEqual(update(caption("a","Ana",2200,5200,line["text"])),
                         [dict(display="Ana",heard=line["text"])])
        self.assertEqual(update(caption("a","Ana",2200,5200,"")),
                         [dict(display="unknown",heard=line["text"])])
        self.track.boundary("three",len(first),4100)
        self.assertEqual(update(caption("a","Ana",2200,4100,first),caption("b","Luis",4100,5200,second)),
                         [dict(display="Ana",heard=first),dict(display="Luis",heard=second)])
        self.assertEqual(self.history()[-2:],[("Ana",first),("Luis",second)])

    def test_chat_during_call_rechecks_the_speaker_before_sending_and_saving(self):
        from studio import org_lineage
        self.evidence(self.first+self.last)
        with org_store.database(self.path) as db:
            lines=org_spoken.history(db,"coordinator",self.now,include_text=False)
            self.assertEqual(lines[0]["display_name"],"Mark")
            prior=org_lineage.Inputs()
            prior.prepare(db,self.now,{"recent_dialogue":lines,"messages":[],"you":{"id":"coordinator"},
                                      "contacts":[],"memory":[]},[])
            self.assertTrue(prior.current(db,self.now))
        self.evidence("A different sentence.")
        with org_store.database(self.path) as db:
            self.assertFalse(prior.current(db,self.now))
            self.assertTrue(all("display_name" not in line for line in
                org_spoken.history(db,"coordinator",self.now,include_text=False)))

    def test_one_caption_links_immutable_notes_until_correction(self):
        separate=[(None,self.first),(None,self.last)]
        whole=self.first+self.last
        self.assertEqual(self.history(),separate)
        self.assertFalse(self.evidence(whole,end=710))
        self.assertFalse(self.evidence(whole.replace("0.0025","-0.0025")))
        self.assertEqual(self.evidence(whole),[dict(display="Mark",heard=whole)])
        self.assertEqual(self.history(),[("Mark",whole)])
        with org_store.database(self.path) as db:
            saved=org_voice_recall.rows(db,"coordinator",self.now)
            self.assertTrue(org_voice_recall.current(db,"coordinator",saved,self.now))
            self.assertEqual([r["text"] for r in saved],[whole])
            self.assertFalse(org_knowledge.search(db,"Pali",sector="studio",member_id="coordinator"))
            self.assertEqual([r[0] for r in db.execute("SELECT body FROM org_notes ORDER BY id")],
                             [self.first,self.last])
        self.assertEqual(self.evidence(""),[dict(display="unknown",heard=whole)])
        self.assertEqual(self.history(),separate)
        with org_store.database(self.path) as db:
            self.assertFalse(org_voice_recall.current(db,"coordinator",saved,self.now))

    def test_withdrawing_the_tail_hides_the_join_and_never_replays_it(self):
        whole=self.first+self.last
        self.evidence(whole)
        with org_store.database(self.path,write=True) as db:
            tail=db.execute("SELECT note FROM org_spoken WHERE event='two'").fetchone()[0]
            org_knowledge.withdraw(db,tail,now=self.now)
        self.assertEqual(self.history(),[])
        self.assertFalse(self.evidence(whole))
        self.assertEqual(self.history(),[(None,self.first)])
