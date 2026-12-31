"""Real OpenAI SDK against local sockets. No microphones, model jobs or online meetings."""
import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest import TestCase, IsolatedAsyncioTestCase, SkipTest
from unittest.mock import Mock, patch

from tests.independent_voice_pg_fixture import paired
from studio import cloud_calendar, cloud_meet, cloud_operator_live, cloud_voice, org_spoken, org_store as store

try:
    from openai import AsyncOpenAI
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect
except ImportError:
    raise SkipTest("Install the voice worker SDK to exercise loopback streaming.")

OWNER="owner@example.invalid"
NAMES={"coordinator":"aster@example.invalid","engineering":"engineer@example.invalid"}
LINK="https://meet.google.com/abc-defg-hij"


def event(now,**fields):
    def at(value):
        return dict(dateTime=datetime.fromtimestamp(value,timezone.utc).isoformat())
    row=dict(id="occurrence1",start=at(now-30),end=at(now+3600),hangoutLink=LINK,status="confirmed",
             organizer=dict(email=OWNER),attendees=[dict(email=email,responseStatus="needsAction")
                                                    for email in NAMES.values()])
    return dict(row,**fields)


class Calendar(TestCase):
    def test_competing_invites_only_hold_the_affected_member(self):
        now=1800000000
        first=event(now)
        second=event(now,id="another",attendees=first["attendees"][:1])
        invitations=cloud_calendar.invitations([first,second],OWNER,NAMES,now)
        self.assertEqual(list(invitations),["engineering"])
        self.assertEqual(invitations["engineering"].end,now+3600)

    def test_selected_people_and_reused_calendar_series(self):
        now=1800000000
        meeting=event(now)
        selected=cloud_calendar.invitations([meeting],OWNER,NAMES,now)
        self.assertEqual(len({x.ticket for x in selected.values()}),2)
        self.assertEqual(len({x.room for x in selected.values()}),1)
        meeting["attendees"][1]["responseStatus"]="declined"
        self.assertEqual(list(cloud_calendar.invitations([meeting],OWNER,NAMES,now)),["coordinator"])
        self.assertFalse(cloud_calendar.invitations([meeting],OWNER,NAMES,now-31))
        for offset in (1770, 1771, 3599):
            self.assertEqual(cloud_calendar.invitations([meeting],OWNER,NAMES,now+offset),
                             {"coordinator": selected["coordinator"]})
        self.assertFalse(cloud_calendar.invitations([meeting],OWNER,NAMES,now+3600))

    def test_no_signup_or_link_guessing(self):
        now=1800000000
        for change in (dict(status="cancelled"),dict(attendeesOmitted=True),dict(organizer=dict(email="other@example.invalid")),
            dict(hangoutLink=LINK+".invalid"),dict(hangoutLink="",description=LINK),dict(attendees=[])):
            with self.subTest(change=change):
                self.assertEqual(cloud_calendar.invitations([event(now,**change)],OWNER,NAMES,now),{})


class Stream(IsolatedAsyncioTestCase):
    async def test_participant_eof_drains_final_events_without_new_audio_or_tools(self):
        ready=asyncio.Event()
        closing=asyncio.Event()
        confirmed=asyncio.Event()
        sent,saved=[],[]
        class Peer:
            async def __aiter__(self):
                await ready.wait()
                return
                yield
        class Live:
            async def __aiter__(self):
                yield SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=8))
                ready.set()
                await closing.wait()
                yield SimpleNamespace(type="session.output_audio.delta",delta="AQE=")
                yield SimpleNamespace(type="response.event",event={"type":"response.output_item.done",
                    "item":{"type":"function_call","call_id":"late"}})
                yield SimpleNamespace(type="session.input_transcript.delta",event_id="last",
                    delta="Last words",start_ms=12000,end_ms=12700)
                yield SimpleNamespace(type="session.closed",usage=SimpleNamespace(seconds=13))
            async def send(self,data):
                sent.append(data["type"])
                closing.set()
        def record(batch):
            saved.append(batch)
            return {"events":[]}
        await cloud_meet.relay(Peer(),Live(),"bot","lead",cloud_meet.Floor(),record,confirmed=confirmed)
        self.assertTrue(confirmed.is_set())
        self.assertEqual(sent,["session.close"])
        self.assertEqual([r["seconds"] for r in saved],[8,13])
        self.assertTrue(all("lines" not in r for r in saved))
        self.assertFalse(any(r["tools"] for r in saved))

    def setUp(self):
        self.f,self.route=paired(self)
        f=self.f
        self.engineer=f.members["engineering"]
        self.marketing=f.members["marketing"]
        self.names={"coordinator":NAMES["coordinator"],self.engineer:NAMES["engineering"]}
        self.service=f.worker
        self.invites=cloud_calendar.invitations([event(f.now)],OWNER,self.names,f.now)
        self.invite=self.invites["coordinator"]
        with store.database(self.service.swarm.db_path,write=True) as db:
            db.executemany("""INSERT INTO org_accounts
                (member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'agentmail',%s)""",
                [(actor,actor,email,f.now) for actor,email in self.names.items()])
        self.frames=[]
        self.errors=[]
        self.addCleanup(self.assertEqual,self.errors,[])

    def test_connector_rechecks_active_addresses_on_every_poll(self):
        service=self.service
        calendar=object.__new__(cloud_calendar.Calendar)
        calendar.workspace=service.swarm.db_path
        calendar.owner=OWNER
        calendar.session=Mock()
        reply=calendar.session.get.return_value
        reply.status_code=200
        now=self.f.now
        reply.json.return_value={"items":[event(now,attendees=[
            dict(email="ETHEL@EXAMPLE.INVALID",responseStatus="accepted"),
            dict(email="engineering@example.invalid",responseStatus="needsAction")])]}
        with store.database(calendar.workspace,write=True) as db:
            db.execute("DELETE FROM org_accounts")
        self.assertEqual(calendar.poll(now),{})
        with store.database(calendar.workspace,write=True) as db:
            db.executemany("""INSERT INTO org_accounts
                (member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'agentmail',%s)""",[
                     (self.marketing,"one","ethel@example.invalid",now),
                     (self.engineer,"two","engineering@example.invalid",None)])
        self.assertEqual(set(calendar.poll(now+20)),{self.marketing})
        with store.database(calendar.workspace,write=True) as db:
            db.execute("UPDATE org_accounts SET checked_at=%s",(now+30,))
        self.assertEqual(set(calendar.poll(now+40)),{self.engineer,self.marketing})
        with store.database(calendar.workspace,write=True) as db:
            db.execute("UPDATE org_accounts SET issue='Invalid address' WHERE member_id=%s",(self.engineer,))
            store.retire(db,now+50,store.member(db,self.marketing),"Role ended",False,owner=True)
        self.assertEqual(calendar.poll(now+60),{})
        self.assertEqual(calendar.session.get.call_count,4)
        self.assertNotIn("ethel",str(calendar.session.mock_calls))

    def test_competing_audio_and_wrong_participant(self):
        voice=base64.b64encode(b"\1\2"*480).decode()
        floor=cloud_meet.Floor()
        self.assertTrue(floor.claim("a",voice))
        self.assertFalse(floor.claim("b",voice))
        floor.until=0
        self.assertTrue(floor.claim("b",voice))
        for key,rate in (("bot_wrong",24000),("bot_one",16000)):
            with self.assertRaises(ValueError):
                cloud_meet.audio(dict(bot_id=key,trigger="realtime_audio.mixed",
                                data=dict(chunk=voice,sample_rate=rate)),"bot_one")

    async def test_stale_address_prevents_attendee_and_late_reassignment_stops_voice(self):
        with store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("UPDATE org_accounts SET issue='Address unavailable' WHERE member_id=%s",(self.engineer,))
        api=Mock()
        with self.assertRaises(store.Conflict):
            await cloud_meet.visit(self.service,api,cloud_meet.Lobby("ws://127.0.0.1:8164"),
                                   self.invites[self.engineer],cloud_meet.Floor())
        api.assert_not_called()
        invite=self.invite
        from tests.meet_fixtures import choose_join
        choose_join(self.service,invite)
        cloud_voice.reserve(self.service,invite.actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_voice.preflight(self.service,invite.ticket,address=invite.address)
        with store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("UPDATE org_accounts SET handle='changed@example.invalid' WHERE member_id='coordinator'")
        with self.assertRaises(store.Conflict):
            cloud_voice.preflight(self.service,invite.ticket,address=invite.address,admitted=True)

    async def test_admission_before_inference_and_distinct_attendees(self):
        sent=[]
        for invite in self.invites.values():
            from tests.meet_fixtures import choose_join
            choose_join(self.service,invite)
            def api(url,body=None):
                if not url:
                    sent.append(body)
                    return dict(id="bot_studio")
                if not url.endswith("leave"):
                    return dict(state="ended")
            client=self.enterContext(patch.object(cloud_operator_live,"meeting",side_effect=AssertionError("An empty waiting room cannot start voice.")))
            await cloud_meet.visit(self.service,api,cloud_meet.Lobby("ws://127.0.0.1:8164"),invite,
                                   cloud_meet.Floor())
            client.assert_not_called()
        for key in ("bot_name","deduplication_key"):
            self.assertEqual(len({s[key] for s in sent}),2)
        self.assertEqual(sent[0]["recording_settings"],{"format":"none"})

    async def test_revoked_invitation_cancels_active_attendee(self):
        stop=asyncio.Event()
        seen=[]
        async def attend(*args):
            seen.append("joined")
            try:
                await asyncio.Event().wait()
            finally:
                seen.append("left")
                stop.set()
        from tests.meet_fixtures import choose_join
        choose_join(self.service,self.invite)
        calendar=Mock()
        calendar.poll.side_effect=[{"coordinator":self.invite},{}]
        await asyncio.wait_for(cloud_meet.watch(self.service,calendar,None,None,stop,interval=.02,attend=attend),2)
        self.assertEqual(seen,["joined","left"])

    async def test_end_edits_keep_the_same_connection_until_the_earliest_end(self):
        from unittest.mock import patch
        for original,edited in ((600,400),(400,600)):
            with self.subTest(original=original),patch.object(cloud_meet,"time") as clock:
                now=self.f.now
                clock.time.return_value=now
                seen=[]
                stop=asyncio.Event()
                first=replace(self.invite,end=now+original)
                from tests.meet_fixtures import choose_join
                choose_join(self.service,first)
                changed=replace(first,end=now+edited)
                def poll(_, *, replies):
                    turn=calendar.poll.call_count
                    if turn==3:
                        clock.time.return_value=now+400
                    if turn==5:
                        loop.call_soon_threadsafe(stop.set)
                    return {"coordinator":first if turn==1 else changed}
                loop=asyncio.get_running_loop()
                calendar=Mock()
                calendar.poll.side_effect=poll
                async def attend(*args):
                    seen.append(("start",calendar.poll.call_count))
                    try:
                        await asyncio.Event().wait()
                    finally:
                        seen.append(("leave",calendar.poll.call_count))
                await asyncio.wait_for(cloud_meet.watch(self.service,calendar,None,None,stop,
                    interval=.01,attend=attend),2)
                self.assertEqual(seen,[("start",1),("leave",3)])

    async def test_without_calling_google_real_sdk_relays_audio_tools_and_cold_history(self):
        loop=asyncio.get_running_loop()
        staged=asyncio.Queue()
        input_frame=base64.b64encode(b"\x0b\x07"*480).decode()
        # The full 850–1400 ms caption must have corresponding audio.
        answer_frame=base64.b64encode(b"\x19\x04"*(24*550)).decode()
        profile=[]
        control=[]
        tools=[]
        async def provider(socket):
            try:
                self.assertEqual(socket.request.path,"/v1/live/sessions")
                begin=json.loads(await socket.recv())
                self.assertEqual(begin["type"],"session.start")
                profile.append(begin["session"])
                self.assertEqual(begin["session"]["audio"]["format"],dict(type="audio/pcm",rate=24000))
                self.assertNotIn("private phrase",str(begin))
                info=dict(id="live_fake",model=cloud_voice.MODEL,status="active",expires_at=self.f.now+120)
                await socket.send(json.dumps(dict(type="session.started",session=info,event_id="ok")))
                packet=json.loads(await socket.recv())
                self.assertEqual(packet,dict(type="session.input_audio.append",audio=input_frame))
                await socket.send(json.dumps(dict(type="session.input_transcript.delta",delta="Try the Bogotá demo first.",
                                                  start_ms=20,end_ms=730,event_id="line_one")))
                await socket.send(json.dumps(dict(type="session.output_audio.delta",delta=answer_frame)))
                await socket.send(json.dumps(dict(type="session.output_transcript.delta",delta="Buena idea.",
                                                  start_ms=850,end_ms=1400,event_id="line_two")))
                await socket.send(json.dumps(dict(type="session.input_transcript.delta",delta="Then Lima.",
                                                  start_ms=1450,end_ms=1800,event_id="line_three")))
                item=dict(type="function_call",call_id="call_1",arguments='{"query":"Lantern"}',name="search_studio")
                for i in range(2):
                    await socket.send(json.dumps(dict(type="response.event",event_id="event_"+str(i),
                        event=dict(type="response.output_item.done",item=item))))
                tools.extend([json.loads(await socket.recv()),json.loads(await socket.recv())])
                await socket.send(json.dumps(dict(type="session.closed",reason="close_requested",
                                usage=dict(seconds=2),event_id="last",session=info)))
                await socket.wait_closed()
            except Exception as exc:
                self.errors.append(str(exc))
        def api(path,body=None):
            control.append(path)
            if not path:
                loop.call_soon_threadsafe(staged.put_nowait,body["websocket_settings"]["audio"]["url"])
                return {"id":"bot_one"}
            return dict(state="joined_not_recording")
        with store.database(self.service.swarm.db_path,write=True) as db:
            a=store.member(db,"coordinator")
            store.remember(db,self.f.now,"owner","personal",a,"note","Lantern","A private phrase.","Owner")
            store.remember(db,self.f.now,"owner","shared",a,"lesson","Lantern","Use a clear diagram.","Owner")
        async with serve(provider,"127.0.0.1",0) as upstream:
            port=upstream.sockets[0].getsockname()[1]
            @asynccontextmanager
            async def client(key,*,authorize=None):
                self.assertIsInstance(key,cloud_operator_live.Binding)
                self.assertEqual(key,cloud_voice.preflight(self.service,self.invite.ticket,address=self.invite.address))
                async with AsyncOpenAI(api_key="test",base_url=f"http://127.0.0.1:{port}/v1") as sdk:
                    async with sdk.live.connect(max_retries=0,websocket_connection_options={"proxy":None}) as live:
                        yield live
            self.enterContext(patch.object(cloud_operator_live,"meeting",client))
            lobby=cloud_meet.Lobby("ws://127.0.0.1")
            async with serve(lobby.accept,"127.0.0.1",0,origins=[None]) as listener:
                lobby.origin+=f":{listener.sockets[0].getsockname()[1]}"
                async def participant():
                    url=await staged.get()
                    async with connect(url,proxy=None) as ws:
                        await ws.send(json.dumps(dict(trigger="realtime_audio.mixed",bot_id="bot_one",
                            data=dict(chunk=input_frame,sample_rate=24000))))
                        self.frames.append(json.loads(await ws.recv()))
                        await ws.wait_closed()
                async with asyncio.timeout(8):
                    async with asyncio.TaskGroup() as tasks:
                        tasks.create_task(participant())
                        from tests.meet_fixtures import choose_join
                        choose_join(self.service,self.invite)
                        tasks.create_task(cloud_meet.visit(self.service,api,lobby,self.invite,
                                                          cloud_meet.Floor()))
        self.assertEqual(self.frames[0]["data"]["chunk"],answer_frame)
        self.assertEqual(self.frames[0]["trigger"],"realtime_audio.bot_output")
        self.assertEqual(len(profile),1)
        self.assertEqual([t["type"] for t in tools],["response.item.create","response.create"])
        self.assertIn("clear diagram",str(tools))
        self.assertNotIn("private phrase",str(tools))
        self.assertEqual(control.count("/bot_one/leave"),1)
        with store.database(self.f.cold().swarm.db_path) as db:
            heard=org_spoken.history(db,"coordinator",self.f.now)
            self.assertFalse(heard)
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertTrue(db.execute("SELECT 1 FROM org_calls WHERE actor='coordinator' AND channel='Meet'").fetchone())
            self.assertFalse(org_spoken.history(db,self.engineer,self.f.now))

    async def test_invite_revoked_while_admission_posts_does_not_leave_an_orphan(self):
        import threading
        posting, release=threading.Event(),threading.Event()
        log=[]
        def api(url,body=None):
            log.append(url)
            if not url:
                posting.set()
                release.wait(2)
                return {"id":"bot_waiting"}
            if url.endswith("/leave"):
                return {}
            raise AssertionError("Cancelled before admission")
        client=self.enterContext(patch.object(cloud_operator_live,"meeting",side_effect=AssertionError("No paid audio without admission.")))
        from tests.meet_fixtures import choose_join
        choose_join(self.service,self.invite)
        visit=asyncio.create_task(cloud_meet.visit(self.service,api,cloud_meet.Lobby("ws://127.0.0.1:8164"),
            self.invite,cloud_meet.Floor()))
        self.assertTrue(await asyncio.to_thread(posting.wait,2))
        visit.cancel()
        await asyncio.sleep(0)
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await visit
        self.assertEqual(log,["","/bot_waiting/leave"])
        self.assertEqual(self.f.rows(self.service,"SELECT status FROM org_calls"),[("interrupted",)])
        client.assert_not_called()
