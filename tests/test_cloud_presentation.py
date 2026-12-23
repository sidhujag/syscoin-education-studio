"""Pinned Attendee event shapes and synthetic in-memory frames. No host or model."""
import asyncio
from base64 import b64encode
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import cloud_presentation as video
from studio.cloud_captions import Captions


def grey(quantizer=8):
    """A uniform baseline JPEG with 80x45 4:2:0 units, no imaging library."""
    def segment(code,payload):
        return bytes([255,code])+(len(payload)+2).to_bytes(2,"big")+payload
    # Each of the six blocks in a unit has zero DC delta and no AC terms.
    # Each symbol is coded as a single zero bit with these two Huffman tables.
    table=b"\x01"+bytes(16)
    return (b"\xff\xd8"+segment(0xe0,b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0")
            +segment(0xdb,b"\0"+bytes([quantizer])*64)
            +segment(0xc0,bytes.fromhex("08 02d0 0500 03 01 22 00 02 11 00 03 11 00"))
            +segment(0xc4,b"\0"+table+b"\x10"+table)
            +segment(0xda,bytes.fromhex("03 01 00 02 00 03 00 00 3f 00"))
            +bytes(80*45*6*2//8)+b"\xff\xd9")


PHOTO=b64encode(grey()).decode()
URL="data:image/jpeg;base64,"
BOT="bot_first"
USER="spaces/fixture/devices/alpha"
OTHER="spaces/fixture/devices/beta"


def edge(kind,stamp,uid=USER,name="Demo Speaker"):
    return dict(participant_uuid=uid,event_type=kind,timestamp_ms=stamp,participant_name=name)


ACTIVE=[edge("join",1000),edge("screenshare_start",1050)]


def packet(bot=BOT,trigger="realtime_video.per_participant",**data):
    return json.dumps(dict(bot_id=bot,trigger=trigger,data={
        "source":"screenshare","format":"jpeg","participant_uuid":USER,"frame":PHOTO,**data}))


class Presentation(IsolatedAsyncioTestCase):
    def setUp(self):
        self.now=100
        clock=SimpleNamespace(monotonic=lambda:self.now,time=lambda:1800000000+self.now)
        self.enterContext(patch.object(video,"time",clock))
        self.p=video.Presentation(BOT)

    async def asyncSetUp(self):
        self.queue=asyncio.Queue(maxsize=1)
        async def socket():
            while True:
                message=await self.queue.get()
                try:
                    if message is None:
                        return
                    if isinstance(message,Exception):
                        raise message
                    yield message
                finally:
                    self.queue.task_done()
        self.reader=asyncio.create_task(self.p.receive(socket()))

    async def asyncTearDown(self):
        if not self.reader.done():
            await self.send(None)
        await asyncio.gather(self.reader,return_exceptions=True)

    async def send(self,message):
        async with asyncio.timeout(1):
            await self.queue.put(message)
            await self.queue.join()

    async def start(self):
        self.p.roster(ACTIVE)
        await self.send(packet())
        self.assertEqual(self.p.image(),URL+PHOTO)
        self.assertIsNotNone(self.p.pin())
        return self.p.pin()

    def empty(self):
        self.assertIsNone(self.p.image())
        self.assertIsNone(self.p.pin())
        self.assertIsNone(self.p.presenter())

    def test_only_presentation_requested(self):
        url="wss://studio-voice.internal:8443/studio-audio/example"
        self.assertEqual(video.settings(url),dict(url=url,webcam_resolution="none",
                                                  screenshare_resolution="720p"))
        self.assertEqual(video.MAX_PACKET,1024*1024)

    async def test_full_caption_history_and_revised_slide(self):
        captions=Captions(None,BOT,0)
        captions.ingest([],ACTIVE[::-1]+[edge("speech_start",1100)],1200)
        self.p.roster(captions.events.values())
        await self.send(packet())
        self.assertEqual(self.p.image(),URL+PHOTO)
        self.assertEqual(self.p.presenter(),"Demo Speaker")
        pin=self.p.pin()
        next_slide=b64encode(grey(16)).decode()
        self.now+=1
        captions.ingest([],ACTIVE+[edge("speech_stop",1500)],1900)
        self.p.roster(captions.events.values())
        await self.send(packet(frame=next_slide).encode())
        self.assertEqual(self.p.image(),URL+next_slide)
        self.assertIs(self.p.pin(),pin)
        captions.ingest([],[edge("screenshare_stop",2000)],2100)
        self.p.roster(captions.events.values())
        self.empty()

    async def test_only_changes_in_availability_wake_the_agent(self):
        await self.send(packet())
        self.assertFalse(self.p.changed.is_set())
        await self.start()
        self.assertTrue(self.p.changed.is_set())
        self.p.changed.clear()
        await self.send(packet(frame=b64encode(grey(16)).decode()))
        self.assertFalse(self.p.changed.is_set())
        self.p.roster(ACTIVE+[edge("screenshare_stop",2000)])
        self.assertTrue(self.p.changed.is_set())
        self.empty()

    async def test_early_frame_and_missing_membership(self):
        await self.send(packet())
        self.p.roster(ACTIVE)
        self.empty()
        for events in ([],ACTIVE[:1],ACTIVE[1:],[edge("join",1000,OTHER),ACTIVE[1]],
                       [edge("join",2500),ACTIVE[1]],ACTIVE+[edge("leave",1050)],
                       ACTIVE+[edge("screenshare_stop",1050)],ACTIVE+[edge("leave",1010)]):
            with self.subTest(events=events):
                self.p.roster(events)
                await self.send(packet())
                self.empty()

    async def test_initial_join_host_receipt_can_follow_browser_start_slightly(self):
        self.p.roster([edge("join",1100),edge("screenshare_start",1080,name="Owner")])
        await self.send(packet())
        self.assertEqual(self.p.image(),URL+PHOTO)
        self.assertIsNone(self.p.presenter())

    async def test_handoff_requires_one_presenter_and_a_new_frame(self):
        pin=await self.start()
        both=ACTIVE+[edge("join",1080,OTHER),edge("screenshare_start",1250,OTHER)]
        self.p.roster(both)
        for uid in (OTHER,USER):
            await self.send(packet(participant_uuid=uid))
            self.empty()
        self.p.roster([edge("screenshare_stop",1300)]+both[::-1])
        await self.send(packet())
        self.empty()
        await self.send(packet(participant_uuid=OTHER))
        self.assertEqual(self.p.image(),URL+PHOTO)
        self.assertIsNot(self.p.pin(),pin)

    async def test_concurrent_presentations_use_distinct_refs_even_for_the_same_name(self):
        first=await self.start()
        both=ACTIVE+[edge("join",1080,OTHER),edge("screenshare_start",1250,OTHER)]
        self.p.roster(both)
        self.empty()
        self.assertEqual(self.p.available(),{1:"Demo Speaker"})
        different=b64encode(grey(12)).decode()
        await self.send(packet(participant_uuid=OTHER,frame=different))
        self.empty()
        self.assertEqual(self.p.available(),{1:"Demo Speaker",2:"Demo Speaker"})
        self.assertEqual(self.p.image(1),URL+PHOTO)
        self.assertIs(self.p.pin(1),first)
        self.assertEqual(self.p.image(2),URL+different)
        second=self.p.pin(2)
        self.assertIsNotNone(second)
        self.assertIsNot(first,second)
        for key in (True,1.0,"1",0,3,USER):
            self.assertIsNone(self.p.image(key))
            self.assertIsNone(self.p.pin(key))
        self.p.roster(reversed(both))
        self.assertIs(self.p.pin(2),second)
        self.p.roster(both+[edge("screenshare_stop",1300)])
        self.assertIsNone(self.p.image(1))
        self.assertEqual(self.p.image(),URL+different)
        self.assertIs(self.p.pin(),second)
        self.p.roster(both+[edge("screenshare_stop",1300),edge("screenshare_start",1500)])
        await self.send(packet())
        self.assertIsNone(self.p.image(1))
        self.assertEqual(self.p.image(3),URL+PHOTO)
        self.assertIsNot(self.p.pin(3),first)
        self.assertIs(self.p.pin(2),second)

    async def test_all_ten_meet_presentations_and_no_reuse_after_revocation(self):
        rows=[edge(kind,at,str(i),"Owner") for i in range(11)
              for kind,at in (("join",1000),("screenshare_start",1200))]
        self.p.roster(rows)
        for i in range(11):
            await self.send(packet(participant_uuid=str(i),frame=b64encode(grey(i+1)).decode()))
        self.assertEqual(self.p.available(),{i:f"Presenter {i}" for i in range(1,11)})
        for ref in range(1,11):
            self.assertEqual(self.p.image(ref),URL+b64encode(grey(ref)).decode())
        self.empty()
        self.p.roster(rows+[edge("leave",1800,"0")])
        self.assertIsNone(self.p.image(1))
        self.assertIsNone(self.p.image(11))
        await self.send(packet(participant_uuid="10"))
        self.assertEqual(self.p.image(11),URL+PHOTO)
        self.p.clear()
        self.assertEqual(self.p.available(),{})
        self.p.roster(ACTIVE)
        await self.send(packet())
        self.assertEqual(self.p.available(),{12:"Demo Speaker"})
        self.assertIsNone(self.p.image(11))

    async def test_each_presenter_has_independent_expiry(self):
        self.p.roster(ACTIVE+[edge("join",1080,OTHER),edge("screenshare_start",1250,OTHER)])
        await self.send(packet())
        self.now+=2
        await self.send(packet(participant_uuid=OTHER))
        self.now+=1
        self.assertEqual(self.p.available(),{2:"Demo Speaker"})
        self.assertIsNone(self.p.image(1))
        self.assertEqual(self.p.image(2),URL+PHOTO)
        self.empty()

    async def test_leave_rejoin_and_late_self_restart(self):
        pin=await self.start()
        events=ACTIVE+[edge("leave",1200),edge("join",1300)]
        self.p.roster(events)
        await self.send(packet())
        self.empty()
        events.append(edge("screenshare_start",1500))
        self.p.roster(events)
        self.empty()
        await self.send(packet())
        self.assertIsNotNone(self.p.pin())
        self.assertIsNot(self.p.pin(),pin)
        self.p.roster(events+[edge("screenshare_stop",1600),edge("screenshare_start",1700)])
        self.empty()

    async def test_invalid_source_or_identity_discards_previous_frame(self):
        for message in (packet(bot="bot_another"),packet(trigger="realtime_audio.mixed"),
                        packet(source="webcam"),packet(source="Screenshare"),packet(format="png"),
                        packet(participant_uuid=OTHER),packet(timestamp_ms=1),packet(frame=None),
                        packet().replace('"source":','"source":"webcam","source":'),
                        "[]","{",b"\xff",b" "*video.MAX_PACKET+packet().encode()):
            pin=await self.start()
            await self.send(message)
            self.empty()
            self.assertFalse(self.reader.done())
            await self.send(packet())
            self.assertEqual(self.p.image(),URL+PHOTO)
            self.assertIsNot(self.p.pin(),pin)

    async def test_bad_jpeg_is_not_forwarded(self):
        raw=grey()
        for data in (b"not jpeg",b"\xff\xd8\xff\xd9",raw[:-2],raw+b"\0",raw+raw,
                     raw.replace(b"\x02\xd0\x05\x00",b"\xff\xff\xff\xff"),
                     raw.replace(b"\xff\xc0",b"\xff\xc2"),raw[:300]+b"\xff\xd9",
                     raw.replace(b"\xff\xdb",b"\xff\xe1")):
            await self.start()
            await self.send(packet(frame=b64encode(data).decode()))
            self.empty()
        await self.send(packet(frame=PHOTO+"%"))
        self.empty()

    async def test_fresh_roster_cannot_revive_expired_frame(self):
        pin=await self.start()
        self.now+=3
        self.p.roster(ACTIVE)
        self.empty()
        await self.send(packet())
        self.assertIsNotNone(self.p.pin())
        self.assertIsNot(pin,self.p.pin())

    async def test_silent_socket_releases_unread_pixels(self):
        with patch.object(video,"_FRAME_SECONDS",.01):
            await self.start()
            await asyncio.sleep(.03)
        self.assertIsNone(self.p._shares[USER].frame)
        self.assertIsNone(self.p._shares[USER].expiry)
        self.assertFalse(self.reader.done())

    async def test_new_frames_cannot_refresh_stale_roster(self):
        await self.start()
        for _ in range(5):
            self.now+=1
            await self.send(packet())
        self.empty()
        self.p.roster(ACTIVE)
        self.empty()

    async def test_omitted_or_invalid_roster_and_revocation(self):
        for bad in ([],ACTIVE+[None],ACTIVE+[edge("screenshare_start",True,OTHER)],
                    ACTIVE+[edge("screenshare_stop",9999999999999)],ACTIVE+[edge("join",1000,"")]):
            await self.start()
            self.p.roster(bad)
            self.empty()
        await self.start()
        self.p.clear()
        await self.send(packet())
        self.empty()

    async def test_eof(self):
        await self.start()
        share=self.p._shares[USER]
        await self.send(None)
        await self.reader
        self.empty()
        self.assertIsNone(share.expiry)
        self.assertIsNone(share.frame)
        self.assertFalse(self.p._shares)

    async def test_transport_error(self):
        await self.start()
        await self.send(OSError("offline"))
        await self.reader
        self.empty()

    async def test_cancel(self):
        await self.start()
        self.reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.reader
        self.empty()
