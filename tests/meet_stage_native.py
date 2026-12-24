"""Run in the pinned Meet image with scripts/test_meet_stage.sh and no network."""
import asyncio
from base64 import b64encode
from dataclasses import replace
from itertools import chain
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import resource
import sys
import time
from unittest.mock import patch, AsyncMock
import unittest

from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription
import aioice.ice
import av
import cv2
import numpy as np

sys.path.insert(0, "/studio")
import renderer as server
import display
import paint


def check_staged_media(root):
    """Decode the actual public files with the codecs used for a call."""
    count = 0
    painter=display.Display(root)
    try:
        for key in ("p01","p02","p16"):
            picture=painter.render(display.Packet.accept(state(portrait=key,motion="portrait")))
            assert picture.shape==(720,1280,4)
    finally:
        painter.close()
    for path in sorted((root/"clips").glob("*.webm")):
        clip = display.Clip(path)
        try:
            total, last = 0, -1
            for frame in chain((clip.next,), clip.frames):
                if frame.time is None or frame.time <= last or not 0 <= frame.time < 80:
                    raise ValueError(f"Invalid frame time in {path.name}")
                last = frame.time
                total += 1
            if total < 2:
                raise ValueError(f"No motion in {path.name}")
            print("Verified silent video",path.name,total,flush=True)
            count += 1
        finally:
            clip.close()
    return count


def pattern(path, tones, frames=18):
    """Four easily distinguished moving test patches. No call content or devices."""
    path.parent.mkdir(exist_ok=True)
    with av.open(str(path), "w", format="webm") as output:
        stream = output.add_stream("libvpx", rate=12)
        stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
        stream.thread_count = 1
        for tick in range(frames):
            samples = np.empty((180,320,3), np.uint8)
            for i,tone in enumerate(tones):
                y,x = divmod(i,2)
                samples[y*90:(y+1)*90,x*160:(x+1)*160] = tone
                samples[y*90+20:y*90+40,x*160+(tick%18)*5:x*160+(tick%18)*5+25] = (70,120,180)
            for packet in stream.encode(av.VideoFrame.from_ndarray(samples, format="rgb24")):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)


def state(**changes):
    raw = dict(name="Juniper", motion=False, portrait="", camera_order=2, sequence=1,
               deck=None, expires=int(time.time()*1000)+3000)
    return dict(raw, **changes)


def jpeg(gray):
    pixels = np.full((720,1280,3), gray, np.uint8)
    ok, raw = cv2.imencode(".jpg", pixels)
    assert ok
    return b64encode(raw).decode("ascii")


def deck(title="Check the draft"):
    return {"title":title,"steps":[{"title":title, "text":"Review both lines.", "items":["A","B"]},
                     {"title":"Second step", "text":"Compare your notes."}]}


class Frames(unittest.TestCase):
    def setUp(self):
        self.output = display.Display(ROOT)
        self.addCleanup(self.output.close)

    def test_old_motion_or_speech_cues_are_rejected_not_rendered(self):
        initial = state(motion="portrait",portrait="p01")
        packet = display.Packet.accept(initial)
        display.Packet.accept(dict(initial,sequence=2),packet)
        for invalid in (dict(initial,gesture=2),dict(initial,levels=[]),
                        dict(initial,heard_at=1),dict(initial,speaking=False),
                        dict(initial,motion=True),dict(initial,motion="articulation")):
            with self.assertRaises(ValueError):
                display.Packet.accept(invalid,packet)

    def test_untrusted_or_unavailable_media_never_select_another_file(self):
        for value in ("bad/clip", "paper.mp4", "Paper", "x"*41, "/paper", "paper?query", "", "a_0"):
            with self.assertRaises(ValueError):
                display.Packet.accept(state(deck={"clip":value}))
        for key in ("p00","p17","P01","p01.webm","p01/../p02",""):
            with self.assertRaises(ValueError):
                display.Packet.accept(state(motion="portrait",portrait=key))
        with self.assertRaises(ValueError):
            self.output.render(display.Packet.accept(state(deck={"clip":"absent"})))
        with TemporaryDirectory() as missing:
            painter=display.Display(Path(missing))
            try:
                with self.assertRaises(ValueError):
                    painter.render(display.Packet.accept(state(motion="portrait",portrait="p16")))
            finally:
                painter.close()

    def test_replacement_withdrawal_and_late_packets(self):
        first = display.Packet.accept(state(deck=deck(),portrait="p01", motion="portrait"))
        repeat = display.Packet.accept(dict(first.data), first)
        self.assertEqual(first.deck_start, repeat.deck_start)
        for change in (dict(sequence=0),dict(camera_order=1),dict(deck=deck("Another")),
                       dict(portrait="p02"),dict(motion=True),dict(expires=0),dict(sequence=False)):
            with self.assertRaises(ValueError):
                display.Packet.accept(dict(first.data, **change),first)
        empty = display.Packet.accept(state(),first)
        with self.assertRaises(ValueError):
            display.Packet.accept(first.data,empty)
        self.output.render(empty)
        self.assertIsNone(self.output.portrait)
        with self.assertRaises(ValueError):
            display.Packet.accept(state(),replace(empty,deadline=time.monotonic()-1))
        with self.assertRaises(ValueError):
            self.output.render(replace(empty,data=state(expires=1)))

    def test_screen_replaces_pixels_in_place_and_forgets_the_last_frame(self):
        p = None
        for gray in (None, 210, 32, None):
            frame = jpeg(gray) if gray is not None else None
            p = display.Packet.accept(state(deck={"screen":True}, frame=frame), p)
            image = self.output.render(p)
            if frame is None:
                self.assertIsNone(self.output.slide)
            else:
                self.assertEqual(self.output.slide[0],frame)
                self.assertAlmostEqual(float(image[360,640,:3].mean()),gray,delta=3)
        with self.assertRaises(ValueError):
            display.Packet.accept(state(deck=deck(),frame=jpeg(40)))

    def test_camera_stream_is_independent_of_the_shared_screen(self):
        p = None
        for shade in (170, 103, None, 190):
            p = display.Packet.accept(state(motion="stream", camera=jpeg(shade) if shade else None,
                                            deck={"screen":True},frame=jpeg(49)), p)
            out = self.output.render(p)
            self.assertAlmostEqual(float(out[350,540,:3].mean()),49,delta=3)
            self.assertAlmostEqual(float(out[350,1190,:3].mean()),shade or 49,delta=3)
        for invalid in (state(motion="stream"),state(camera=jpeg(100)),
                        state(motion="stream",camera="x"*250000)):
            with self.assertRaises(ValueError):
                display.Packet.accept(invalid)

    def test_slide_progress_stop_and_camera_only(self):
        p = display.Packet.accept(state(deck=deck(),motion="portrait",portrait="p01"))
        image = self.output.render(p)
        self.assertEqual(image.shape,(720,1280,4))
        self.assertEqual(self.output.slide[:2],(0,0))
        self.assertIsNotNone(self.output.portrait)
        self.output.render(replace(p,deck_start=p.deck_start-5))
        self.assertEqual(self.output.slide[:2],(0,1))
        self.output.render(replace(p,deck_start=p.deck_start-8))
        self.assertEqual(self.output.slide[:2],(1,0))
        self.output.render(display.Packet.accept(dict(p.data,deck=None,sequence=2),p))
        self.assertIsNone(self.output.slide)
        self.assertIsNotNone(self.output.portrait)

    def test_static_faces_never_animate_or_borrow_a_neighbouring_tile(self):
        for key,tone in (("p01",26),("p02",35),("p03",220),("p16",75)):
            packet=display.Packet.accept(state(motion="portrait",portrait=key))
            first=self.output.render(packet)
            repeat=self.output.render(display.Packet.accept(dict(packet.data),packet))
            self.assertEqual(int(first[360,640,0]),tone)
            np.testing.assert_array_equal(first,repeat)
            self.assertEqual(self.output.portrait.shape[2],4)
            self.assertTrue(self.output.label[0][2])  # explicit audio-only caption

    def test_same_clip_does_not_rewind_on_repeated_updates(self):
        p = display.Packet.accept(state(deck={"clip":"paper"}))
        self.output.render(p)
        clip = self.output.clip
        near_end = replace(p,deck_start=p.deck_start-1.95)
        self.output.render(near_end)
        self.assertIsNone(clip.at(2))
        heartbeat = display.Packet.accept(dict(p.data),near_end)
        self.output.render(heartbeat)
        self.assertIs(self.output.clip,clip)
        self.assertIsNone(clip.at(2.1))
        self.output.render(display.Packet.accept(state(deck=deck(),sequence=2),heartbeat))
        self.assertIsNone(self.output.clip)
        self.assertTrue(clip.source.closed)

    def test_corrupt_and_stalled_files(self):
        invalid = ROOT / "bad.webm"
        invalid.write_bytes(b"invalid")
        with self.assertRaises((ValueError, av.error.FFmpegError)):
            display.Clip(invalid)
        clip = display.Clip(ROOT / "clips/paper.webm")
        self.addCleanup(clip.close)
        self.assertIsNotNone(clip.at(0))
        clip.next.pts += 50000
        with self.assertRaises(ValueError):
            clip.at(3)

    def test_language_and_long_text(self):
        for title in ("Empecemos","آلية العمل","यहाँ से शुरू करें","Përshëndetje","Français",
                      "汉字测试","東京都から開始","안녕하세요","🧾 Complete","שלום","Давайте начнем","การทำงาน","ਤਿੰਨ ਕਦਮ"):
            with self.subTest(title=title):
                content = {"title":title,"steps":[{"title":title,"text":title*3,"items":[title]*4}]*10}
                paint.validate(content)
                self.assertEqual(paint.slide(content,0,1).shape,(720,1280,4))
                self.assertEqual(paint.caption(title,280).shape,(76,280,4))


def summary(label):
    r=resource.getrusage(resource.RUSAGE_SELF)
    print(label,round(time.monotonic()-start,2),round(r.ru_utime+r.ru_stime,2),round(r.ru_maxrss/1024,1),flush=True)


class Channel:
    def __init__(self):
        self.packets=asyncio.Queue()
        self.acks=asyncio.Queue()
        self.closed=False

    def __aiter__(self):
        return self

    async def __anext__(self):
        value=await self.packets.get()
        if value is None:raise StopAsyncIteration
        return value

    async def close(self):
        self.closed=True

    async def send(self,status):
        self.acks.put_nowait(status)

    async def publish(self,data):
        self.packets.put_nowait(json.dumps(data))
        return await asyncio.wait_for(self.acks.get(),2)


class Playout(unittest.IsolatedAsyncioTestCase):
    async def test_control_can_overtake_a_slow_picture(self):
        from threading import Event
        loop = asyncio.get_running_loop()
        for action in ("withdraw", "refresh", "stop"):
            with self.subTest(action=action):
                video = server.video_track(display, ROOT)
                self.addCleanup(video.stop)
                data = state(deck={"screen":True}, frame=jpeg(113))
                video.packet = display.Packet.accept(data)
                started, release = asyncio.Event(), Event()

                def compose(packet):
                    loop.call_soon_threadsafe(started.set)
                    if not release.wait(2):
                        raise AssertionError("Drawing blocked call control")
                    return np.full((720,1280,4), 113, np.uint8)

                with patch.object(video.display, "render", compose):
                    task = asyncio.create_task(video.recv())
                    try:
                        await asyncio.wait_for(started.wait(), 2)
                        self.assertFalse(task.done())
                        if action=="stop":
                            video.stop()
                        else:
                            if action=="withdraw":
                                data = dict(data, frame=None)
                            video.packet = display.Packet.accept(dict(data),video.packet)
                    finally:
                        release.set()
                    frame = await task
                    self.assertFalse(video.failed)
                    self.assertEqual(video.painted is not None, action=="refresh")
                    pixels = frame.to_ndarray(format="yuv420p")[:720]
                    self.assertEqual(bool(pixels.max()>16), action=="refresh")

    async def test_renewal_cannot_resurrect_a_closed_peer(self):
        app = server.Renderer(display,ROOT)
        self.addAsyncCleanup(app.clear)
        feed = Channel()
        visit = app.visit = server.Visit(display,ROOT)
        with patch.object(server, "connect", AsyncMock(return_value=feed)):
            await visit.start({"url":"local"})
        await asyncio.sleep(0)
        await visit.pc.close()
        before = visit.until
        await app.request("/keepalive",{})
        self.assertLessEqual(visit.until, before)
        self.assertIsNone(app.visit)
        self.assertTrue(feed.closed)

async def exercise():
    server.preflight(display,ROOT)
    summary('Ready')
    app=server.Renderer(display,ROOT)
    feed=Channel()
    peer=RTCPeerConnection(RTCConfiguration(iceServers=[]))
    seen={'video':0,'audio':0,'black':0,'content':0}
    video=[]
    audio=[]
    now=time.monotonic
    async def read(track):
        from aiortc.mediastreams import MediaStreamError
        try:
            while True:
                data=await track.recv()
                seen[track.kind]+=1
                if track.kind=='audio':
                    audio.append((now(),int(abs(data.to_ndarray()).max())))
                else:
                    p=data.to_ndarray(format='yuv420p')[:720,:1280]
                    assert (data.width,data.height)==(1280,720)
                    tag='black' if p.max()<26 else 'content'
                    seen[tag]+=1
                    video.append((now(),tag,round(float(p[20:620:16,20:950:16].std()),1),
                           round(float(p[222:376:3,982:1254:3].std()),2),round(float(p[222:376:4,982:1254:4].mean()),1),
                           round(float(p[280:400:4,560:720:4].mean()),1)))
        except MediaStreamError:pass
    consumers=[]
    @peer.on('track')
    def received(track):consumers.append(asyncio.create_task(read(track)))
    peer.addTransceiver("video",direction="recvonly")
    pcm=AudioStreamTrack()
    peer.addTrack(pcm)
    try:
        assert await app.request('/keepalive',{})=={}
        offer=await peer.createOffer()
        await peer.setLocalDescription(offer)
        # Upstream Chrome returns its offer before gathering candidates.
        answer=await app.request('/offer',{'type':'offer','sdp':offer.sdp})
        assert answer['type']=='answer'
        assert answer['sdp'].count('a=sendonly')==2
        print('answer',answer['sdp'].count('a=candidate:'),flush=True)
        await peer.setRemoteDescription(RTCSessionDescription(**answer))
        with patch.object(server,'connect',AsyncMock(return_value=feed)):
            await app.request('/start_streaming',dict(url="https://studio-voice.internal:8443/studio-stage/"+'X'*43))
            for path,data in (('/offer',{'type':'offer','sdp':offer.sdp}),('/start_streaming',dict(url="https://studio-voice.internal:8443/studio-stage/"+'X'*43))):
                try:await app.request(path,data)
                except ValueError:pass
                else:raise AssertionError('accepted second '+path)
        wait=now()
        while peer.connectionState!='connected' and now()-wait<5:await asyncio.sleep(.05)
        print('peers',peer.connectionState,app.visit.pc.connectionState,flush=True)
        assert peer.connectionState=='connected'
        assert all(t.currentDirection=='recvonly' for t in peer.getTransceivers())
        assert all(t.currentDirection=='sendonly' for t in app.visit.pc.getTransceivers())
        summary('Connected')
        ms=lambda:round(time.time()*1000)
        def make(seq=0,order=0,deck=None,cam=False,ttl=1600):
            return dict(name="Juniper",camera_order=order,sequence=seq,portrait="p01" if cam else "",motion="portrait" if cam else False,deck=deck,expires=ms()+ttl)
        title=dict(title="Two easy folds",steps=[dict(title="Start at the center",text="Line up both edges, then check the fold.",items=["Left edge","Right edge"],visual="flow")])
        async def hold(tag,secs,*args,**extras):
            begin=now()
            acks=[]
            while now()-begin<secs:
                status=await feed.publish(dict(make(*args),**extras))
                acks.append(status)
                await asyncio.sleep(.08)
            print(tag,len(acks),acks[-1],len(video),video[-1][1:] if video else None,flush=True)
            assert 'rendered' in acks and not app.visit.video.failed
            assert await app.request('/keepalive',{})=={}
        await hold('Blank',1)
        await hold('Camera',1.4,0,1,None,True)
        await hold('Both',2.8,1,1,title,True)
        await hold('Tutorial',1.2,1,2,title,False)
        await hold('Clip',1.6,2,2,{'clip':'paper'},False)
        await hold('Clip ended',1.5,2,2,{'clip':'paper'},False)
        assert video[-1][2]<2
        stopped = video[-1][5]
        for gray in (210,118):
            await hold('Worker screen',1,3,2,{'screen':True},False,frame=jpeg(gray))
            assert abs(video[-1][5] - (16+gray*219/255)) < 8,video[-1]
        await hold('Screen stopped',.7,3,2,{'screen':True},False,frame=None)
        assert abs(video[-1][5] - stopped) < 8,video[-1]
        await hold('Second',1,4,2,title,False)
        assert video[-1][2]>8
        stamp=now()
        assert await feed.publish(make(4,2,title,False,500))=='rendered'
        await asyncio.sleep(1.35)
        print('Expiry', [r[1] for r in video[-6:]],len(audio),flush=True)
        assert video[-1][0] > stamp+.8 and all(x[1]=='black' for x in video[-3:])
        assert len(audio)>120 and max(t[1] for t in audio)<=4
        assert audio[-1][0]>stamp+1
        assert seen['content']>23 and seen['black']>2 and seen['audio']>220
        assert len(set(x[4] for x in video))>=4,video[-3:]
        assert app.visit.video.failed
        before=len(video)
        await feed.packets.put(json.dumps(make(5,3,title,True)))
        await asyncio.sleep(.6)
        assert feed.closed and len(video)>before and video[-1][1]=='black'
        summary("Muted sender, audio uninterrupted")
        print('counts',seen,'max sample',max(r[1] for r in audio),flush=True)
        print('RTC succeeded',flush=True)
    finally:
        await app.request('/shutdown',{})
        await peer.close()
        for task in consumers:
            task.cancel()
        await asyncio.gather(*consumers,return_exceptions=True)
    assert not app.visit
    summary('clean')


async def simultaneous_publishers(*, streams=False):
    """Two simultaneous outbound tracks, observed on separate decoding peers."""
    from aiortc.mediastreams import MediaStreamError
    clock = time.monotonic
    feeds = (Channel(), Channel())
    sinks = [RTCPeerConnection(RTCConfiguration(iceServers=[])) for _ in feeds]
    senders = [server.Renderer(display, ROOT) for _ in feeds]
    movies, sounds, readers = [[], []], [[], []], []

    async def observe(i, track):
        try:
            while True:
                frame = await track.recv()
                if track.kind == "audio":
                    sounds[i].append((clock(),int(abs(frame.to_ndarray()).max())))
                    continue
                assert (frame.width, frame.height) == (1280,720)
                y = frame.to_ndarray(format="yuv420p")[:720]
                # Test patches away from labels and the moving pattern.
                def value(x,y0):
                    return round(float(y[y0:y0+14,x:x+22].mean()))
                movies[i].append((clock(),value(320,123),value(1150,351),int(y.max())))
        except MediaStreamError:
            pass

    async def connect(i):
        peer, app = sinks[i], senders[i]
        @peer.on("track")
        def receive(track):
            readers.append(asyncio.create_task(observe(i,track)))
        peer.addTransceiver("video", direction="recvonly")
        peer.addTrack(AudioStreamTrack())
        offer = await peer.createOffer()
        await peer.setLocalDescription(offer)
        answer = await app.request("/offer", {"type":"offer","sdp":offer.sdp})
        assert answer["sdp"].count("a=sendonly") == 2
        await peer.setRemoteDescription(RTCSessionDescription(**answer))
        address = "https://studio-voice.internal:8443/studio-stage/" + ("A" if not i else "B")*43
        with patch.object(server, "connect", AsyncMock(return_value=feeds[i])):
            await app.request("/start_streaming", {"url":address})
        for _ in range(100):
            if peer.connectionState == "connected":
                break
            await asyncio.sleep(.05)
        assert peer.connectionState == "connected"

    orders = [[0,0], [0,0]]
    def packets(i, cam, show):
        if streams:
            return state(name=("Juniper","Sage")[i], camera_order=orders[i][0], sequence=orders[i][1],
                         **(dict(motion="stream",camera=jpeg((26,220)[i])) if cam else {}),
                         **(dict(deck={"screen":True},frame=jpeg((80,141)[i])) if show else {}))
        return state(name=("Juniper","Sage")[i], portrait=("p01","p03")[i] if cam else "",
                     motion="portrait" if cam else False, camera_order=orders[i][0],
                     sequence=orders[i][1], deck={"clip":("paper","markers")[i]} if show else None)

    previous = [(False,False),(False,False)]
    async def check(step, first, second, expect):
        # Both receive fresh updates before testing either remote picture.
        active = [i for i,x in enumerate((first,second)) if x]
        for i in active:
            choice = (first,second)[i]
            for channel in (0,1):
                if choice[channel] != previous[i][channel]:
                    orders[i][channel] += 1
            previous[i] = choice
        def matches(i, observation):
            _, field, side, peak = observation
            if expect[i] is None:
                return peak < 26
            target, inset = expect[i]
            return abs(field-target) < 10 and (inset is None or abs(side-inset) < 10)
        start = clock()
        sent = set()
        while clock()-start < 3:
            ack = await asyncio.gather(*(feeds[i].publish(packets(i,*(first,second)[i])) for i in active))
            sent.update(i for i,result in zip(active,ack) if result=="rendered")
            await asyncio.sleep(.1)
            if (len(sent)==len(active) and all(len(m)>=3 and m[-3][0] > start
                    and all(matches(i,f) for f in m[-3:]) for i,m in enumerate(movies))):
                break
        else:
            raise AssertionError((step,sent,[m[-3:] for m in movies]))
        assert abs(movies[0][-1][0]-movies[1][-1][0]) < .5
        assert all(not senders[i].visit.video.failed for i in active)
        print("Two publishers",step, [m[-1][1:] for m in movies], flush=True)

    try:
        await connect(0)
        await connect(1)
        # Video-range luma of each synthetic camera and presentation.
        await check(1,(True,False),(True,False),[(38,None),(205,None)])
        await check(2,(True,True),(True,False),[(85,38),(205,None)])
        await check(3,(True,True),(True,True),[(85,38),(137,205)])
        await check(4,(False,True),(True,True),[(85,None),(137,205)])
        await check(5,(True,False),(False,True),[(38,None),(137,None)])
        await check(6,(True,True),(True,True),[(85,38),(137,205)])
        await feeds[0].packets.put(None)
        await check(7,None,(True,True),[None,(137,205)])
        assert feeds[0].closed and not feeds[1].closed
        await check(8,None,(True,False),[None,(205,None)])
        for sound in sounds:
            assert sound and max(s[1] for s in sound) <= 4 and clock()-sound[-1][0] < .6
        print("Independent receiver frames", [len(m) for m in movies],
              "silent audio", [len(s) for s in sounds], flush=True)
    finally:
        for app in senders:
            await app.request("/shutdown",{})
        for peer in sinks:
            await peer.close()
        for task in readers:
            task.cancel()
        await asyncio.gather(*readers,return_exceptions=True)
    summary("Two publisher cleanup")


if __name__ == "__main__":
    assert not aioice.ice.get_host_addresses(use_ipv4=True,use_ipv6=False), "Use only the network-disabled test container."
    with TemporaryDirectory() as tmp:
        ROOT = Path(tmp)
        assert cv2.imwrite(str(ROOT/"p01.png"),np.full((1254,1254,3),26,np.uint8))
        atlas=np.full((1254,1254,3),75,np.uint8)
        atlas[:314,:314]=35
        atlas[:314,314:627]=220
        assert cv2.imwrite(str(ROOT/"team.png"),atlas)
        pattern(ROOT/"clips/paper.webm",(80,175,125,45))
        if display.ROOT.is_dir():
            print("Staged videos", check_staged_media(display.ROOT), flush=True)
        unittest.main(exit=False, verbosity=2).result.wasSuccessful() or sys.exit(1)
        start = time.monotonic()
        # The real ICE stack excludes localhost. Connect two fixture
        # peers on loopback within this isolated namespace.
        with patch.object(aioice.ice,"get_host_addresses",return_value=["127.0.0.1"]):
            asyncio.run(exercise())
            pattern(ROOT/"clips/paper.webm",(80,)*4, 300)
            pattern(ROOT/"clips/markers.webm",(141,)*4, 300)
            asyncio.run(simultaneous_publishers())
            asyncio.run(simultaneous_publishers(streams=True))
