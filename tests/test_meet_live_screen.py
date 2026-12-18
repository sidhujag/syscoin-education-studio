"""Real Live SDK and Lobby on loopback, synthetic Attendee and a disposable notebook."""
import asyncio
from base64 import b64encode
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, SkipTest
from unittest.mock import patch

from studio import cloud_calendar, cloud_meet, cloud_presentation, org_spoken, org_store as store
from tests.test_cloud_presentation import ACTIVE, PHOTO, URL, grey, packet

try:
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve
except ImportError:
    raise SkipTest("Install the voice worker SDK to exercise loopback streaming.")


NOW=1800000000
HOST="127.0.0.1"
BOT="bot_one"


class Attendee:
    supports_roster=True
    supports_presentations=True

    def __init__(self):
        self.loop=asyncio.get_running_loop()
        self.plans=asyncio.Queue()
        self.calls=[]

    def __call__(self,path,body=None,*,timeout=None):
        path=path.partition("?")[0]
        self.calls.append((path,timeout))
        if not path:
            self.loop.call_soon_threadsafe(self.plans.put_nowait,body)
            return {"id":BOT}
        if path=="/bot_one":
            return {"state":"joined_not_recording"}
        if path=="/bot_one/transcript":
            return []
        if path=="/bot_one/participant_events":
            return {"results":ACTIVE,"next":None}
        if path=="/bot_one/leave":
            return {"state":"ended"}
        raise AssertionError(path)


class LiveScreen(IsolatedAsyncioTestCase):
    async def test_current_presentation_on_request_only_with_uninterrupted_audio(self):
        # Keep timestamps deterministic without changing asyncio's timeout clock.
        self.enterContext(patch("time.time",return_value=NOW))
        self.enterContext(patch.object(cloud_presentation,"time",
                          SimpleNamespace(time=lambda:NOW,monotonic=lambda:100)))
        path=Path(self.enterContext(TemporaryDirectory()))/"meeting.db"
        store.init(path,now=NOW)
        invite=cloud_calendar.Invitation("coordinator","demo","https://meet.google.com/abc-defg-hij",
                                         NOW-30,NOW+900,"aster@example.invalid")
        with store.database(path,write=True) as db:
            db.execute("""INSERT INTO org_accounts
                (member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(?,'email','agentmail','example',?,'test',?)""",(invite.actor,invite.address,NOW))
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=path),
            config=SimpleNamespace(deployment="offline",model="fixture"),
            vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1),for_sector=lambda _:"test"))
        api=Attendee()
        lobby=cloud_meet.Lobby("ws://"+HOST)
        sessions=asyncio.Queue()

        async def provider(socket):
            await sessions.put(socket)
            await socket.wait_closed()

        async with serve(provider,HOST,0) as upstream,serve(lobby.accept,HOST,0,origins=[None]) as listener:
            lobby.origin+=f":{listener.sockets[0].getsockname()[1]}"
            endpoint=f"http://{HOST}:{upstream.sockets[0].getsockname()[1]}/v1"

            @asynccontextmanager
            async def client(key):
                http=DefaultAsyncHttpxClient(trust_env=False,follow_redirects=False)
                async with AsyncOpenAI(api_key=key,base_url=endpoint,http_client=http) as sdk:
                    async with sdk.live.connect(max_retries=0,websocket_connection_options={"proxy":None}) as live:
                        yield live

            async with asyncio.timeout(15),asyncio.TaskGroup() as group:
                visit=group.create_task(cloud_meet.visit(service,api,lobby,invite,cloud_meet.Floor(),connect=client))
                plan=await api.plans.get()
                settings=plan["websocket_settings"]
                audio=settings["audio"]["url"]
                video=settings["per_participant_video"]["url"]
                self.assertEqual(settings["per_participant_video"],
                                 dict(url=video,webcam_resolution="none",screenshare_resolution="720p"))
                self.assertNotEqual(audio,video)
                for url in (audio,video):
                    self.assertTrue(url.startswith(lobby.origin+"/"))
                async with connect(audio,proxy=None) as participant:
                    live=await sessions.get()
                    await self.exchange(live,participant,video)
                    await visit
        self.assertTrue(sessions.empty())
        self.assertFalse(lobby.slots)
        self.assertEqual(sum(path=="/bot_one/leave" for path,_ in api.calls),1)
        self.assertEqual(api.calls.count(("/bot_one",.8)),1)
        self.assertGreaterEqual(sum(path=="/bot_one/participant_events" for path,_ in api.calls),2)
        with store.database(path) as db:
            call=db.execute("SELECT status,usage_final,live_seconds FROM org_calls").fetchone()
            self.assertEqual(tuple(call),("ended",1,4))
            history=org_spoken.history(db,invite.actor,NOW+5)
            self.assertEqual([(r["role"],r["text"]) for r in history],
                             [("user","Can you see the slide?"),("assistant","I see a grey slide.")])
            self.assertFalse(org_spoken.history(db,"engineering",NOW+5))
            # Check every table including tool receipts, notes and any future caches.
            dump="\n".join(db.iterdump())
            self.assertNotIn(URL,dump)
            self.assertNotIn(PHOTO,dump)
            self.assertNotIn(grey().hex(),dump.lower())

    async def exchange(self,live,audio,video):
        self.assertEqual(live.request.path,"/v1/live/sessions")
        start=json.loads(await live.recv())
        self.assertEqual(start["type"],"session.start")
        config=start["session"]
        self.assertEqual(config["model"],"gpt-live-1.2")
        self.assertEqual(config["speech_eagerness"],"low")
        self.assertIs(config["store"],False)
        self.assertEqual(config["audio"]["format"],dict(type="audio/pcm",rate=24000))
        tools=config["delegation"]["responses"]["tools"]
        screen,=[t for t in tools if t.get("name")=="view_screen"]
        self.assertEqual(screen["parameters"]["properties"]["screen"]["type"],"integer")
        self.assertNotIn(URL,str(start))
        info=dict(id="live_fixture",model=config["model"],status="active",expires_at=NOW+120)
        await live.send(json.dumps(dict(type="session.started",session=info,event_id="ok")))

        async def read():
            while True:
                message=json.loads(await live.recv())
                if message["type"]!="session.thinking.append":
                    return message
                self.assertNotIn(URL,str(message))

        async def speak(sample):
            chunk=b64encode(sample*480).decode()
            await audio.send(json.dumps(dict(trigger="realtime_audio.mixed",bot_id=BOT,
                                            data=dict(chunk=chunk,sample_rate=24000))))
            self.assertEqual(await read(),dict(type="session.input_audio.append",audio=chunk))

        await speak(b"\x0b\x07")  # The video socket has not opened yet.
        await live.send(json.dumps(dict(type="session.input_transcript.delta",delta="Can you see the slide?",
                                        start_ms=20,end_ms=730,event_id="question")))
        async with connect(video,proxy=None) as display:
            # The first frame may predate the first roster poll. Keep the
            # presentation running until the actual session announces a view.
            while True:
                await display.send(packet(bot=BOT))
                try:
                    message=json.loads(await asyncio.wait_for(live.recv(),.2))
                except TimeoutError:
                    continue
                self.assertEqual(message["type"],"session.thinking.append")
                self.assertNotIn(URL,str(message))
                if "view_screen" in message["content"]:
                    break
            item=dict(type="function_call",call_id="one_view",name="view_screen",arguments='{"screen":0}')
            for event in ("request","repeat"):
                await live.send(json.dumps(dict(type="response.event",event_id=event,
                    event=dict(type="response.output_item.done",item=item))))
            created=await read()
            self.assertEqual(created["type"],"response.item.create")
            result=created["item"]
            self.assertEqual((result["type"],result["call_id"]),("function_call_output","one_view"))
            text,image=result["output"]
            self.assertEqual(text["type"],"input_text")
            self.assertTrue(text["text"])
            self.assertEqual(image["type"],"input_image")
            self.assertEqual(image["image_url"],URL+PHOTO)
            self.assertEqual(await read(),{"type":"response.create"})
        # A video disconnect cannot close audio or replay the tool.
        await speak(b"\x1a\x07")
        answer=b64encode(b"\x19\x04"*480).decode()
        await live.send(json.dumps(dict(type="session.output_audio.delta",delta=answer)))
        heard=json.loads(await audio.recv())
        self.assertEqual(heard["trigger"],"realtime_audio.bot_output")
        self.assertEqual(heard["data"]["chunk"],answer)
        await live.send(json.dumps(dict(type="session.output_transcript.delta",delta="I see a grey slide.",
                                        start_ms=850,end_ms=1400,event_id="answer")))
        await live.send(json.dumps(dict(type="session.closed",reason="close_requested",
                                        usage=dict(seconds=4),event_id="last",session=info)))
        async for message in live:
            self.assertEqual(json.loads(message)["type"],"session.thinking.append")
            self.assertNotIn(URL,message)
