"""An in-call screen lookup exercises the same authority as this participant's voice."""
import asyncio
from base64 import b64encode
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_live_screen, cloud_meet, cloud_presentation, cloud_voice
from studio import org_attendance, org_store as store
from tests.test_cloud_presentation import ACTIVE, BOT, OTHER, PHOTO, URL, edge, grey, packet
from tests.test_meet_receipts import Peer


class ScreenLookup(IsolatedAsyncioTestCase):
    def setUp(self):
        now=self.now=1800000000
        self.enterContext(patch("time.time",return_value=now))
        self.path=Path(self.enterContext(TemporaryDirectory()))/"call.db"
        store.init(self.path,now=now)
        invite=self.invite=cloud_calendar.Invitation("auxpow","demo","https://meet.google.com/abc-defg-hij",
                                                     now-10,now+180,"member@example.invalid")
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES(?,'email','agentmail','member',?,'test',?)""",(invite.actor,invite.address,now))
        self.revision=1
        self.service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path),
            vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=self.revision)),
            config=SimpleNamespace(deployment="local",model="fixture"))
        cloud_voice.reserve(self.service,invite.actor,invite.ticket,room=invite.room,invitation=invite)
        cloud_meet._name(self.service,invite)
        cloud_meet._bot(self.service,invite.ticket,BOT)
        cloud_voice.mark_live(self.service,invite.ticket,"live")
        self.bot=BOT
        self.state="joined_not_recording"
        self.connected=True
        self.events=list(ACTIVE)
        self.display=cloud_presentation.Presentation(BOT)
        self.display.roster(self.events)
        self.addCleanup(self.display.clear)

        async def refresh():
            self.display.roster(self.events)

        def authorize():
            if not self.connected:
                raise RuntimeError("Lease ended")
        self.new_screens=lambda:cloud_live_screen.Screens(self.display,refresh,lambda:cloud_meet._can_view(
            self.service,lambda path,timeout:dict(state=self.state),self.invite,self.bot,authorize))
        self.screens=self.new_screens()

    async def asyncSetUp(self):
        self.display._accept(packet())

    def request(self,screen=0):
        return self.screens.request({"call_id":"look","arguments":json.dumps({"screen":screen})})

    async def output(self,request):
        return (await self.screens.answer(request))["item"]["output"]

    async def unavailable(self,request):
        self.assertIn("No current view",await self.output(request))

    async def test_same_presentation_returns_freshest_frame_without_repeating_notices(self):
        self.assertIn("view_screen",self.screens.notice())
        request=self.request()
        latest=b64encode(grey(12)).decode()
        self.display._accept(packet(frame=latest))
        self.assertIsNone(self.screens.notice())
        self.assertEqual((await self.output(request))[1]["image_url"],URL+latest)
        self.display.clear()
        self.assertIn("no current presentation",self.screens.notice())
        self.assertIsNone(self.screens.notice())

    async def test_select_each_concurrent_screen_and_revoke_the_whole_visit(self):
        self.events.extend([edge("join",1050,OTHER),edge("screenshare_start",1060,OTHER,"Other")])
        self.display.roster(self.events)
        other=b64encode(grey(9)).decode()
        self.display._accept(packet(participant_uuid=OTHER,frame=other))
        options=json.loads(await self.output(self.request()))
        self.assertEqual(options["presentations"],{"1":"Demo Speaker","2":"Other"})
        for ref,image in enumerate((PHOTO,other),1):
            self.assertEqual((await self.output(self.request(ref)))[1]["image_url"],URL+image)
        await self.unavailable(self.request(3))
        self.connected=False
        await self.unavailable(self.request())
        self.assertFalse(self.display.available())

    async def test_stopped_screen_while_waiting_for_tool(self):
        request=self.request()
        self.events.append(edge("screenshare_stop",1100))
        await self.unavailable(request)

    async def test_restarted_screen_cannot_answer_earlier_request(self):
        request=self.request()
        self.events.extend([edge("screenshare_stop",1100),edge("screenshare_start",1200)])
        self.display.roster(self.events)
        self.display._accept(packet())
        await self.unavailable(request)
        self.assertEqual((await self.output(self.request()))[1]["image_url"],URL+PHOTO)

    async def test_owner_leave_while_waiting_for_tool(self):
        request=self.request()
        with store.database(self.path,write=True) as db:
            org_attendance.leaving(db,self.invite.ticket,self.now)
        await self.unavailable(request)

    async def test_other_invitation_or_participant_has_no_view(self):
        original=self.invite
        for name in ("link","room","address","actor"):
            self.invite=replace(original,**{name:"changed"})
            await self.unavailable(self.request())
            self.assertTrue(self.screens.ended)
            self.screens=self.new_screens()
            self.display.roster(ACTIVE)
            self.display._accept(packet())
        self.invite=original
        self.bot="bot_other"
        await self.unavailable(self.request())

    async def test_missing_admission_or_changed_credential(self):
        for self.state in ("ended","waiting_room","leaving"):
            await self.unavailable(self.request())
            self.assertTrue(self.screens.ended)
            self.screens=self.new_screens()
            self.display.roster(ACTIVE)
            self.display._accept(packet())
        self.state="joined_not_recording"
        self.revision+=1
        await self.unavailable(self.request())
        self.assertTrue(self.screens.ended)

    async def hold_reply(self,when):
        sent=[]
        closed=asyncio.Event()
        def revoke():
            with store.database(self.path,write=True) as db:
                org_attendance.leaving(db,self.invite.ticket,self.now)
        async def refresh():
            if when=="refresh":
                revoke()
        self.screens.refresh=refresh
        async def send(event):
            sent.append(event["type"])
            if when=="send" and event["type"]=="response.item.create":
                revoke()
            if event["type"]=="session.close":
                closed.set()
        class Live:
            async def __aiter__(peer):
                item=dict(type="function_call",name="view_screen",call_id="first",arguments='{"screen":0}')
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",item=item))
                await closed.wait()
                yield SimpleNamespace(type="session.closed",usage=SimpleNamespace(seconds=5))
        def record(batch):
            terminal=batch.pop("terminal",False)
            return cloud_voice.process(self.service,self.invite.ticket,batch,meeting=True,terminal=terminal)
        live=Live()
        live.send=send
        peer=Peer()
        async with asyncio.timeout(4):
            await cloud_meet.relay(peer,live,BOT,self.invite.actor,cloud_meet.Floor(),record,screens=self.screens)
        self.assertFalse(peer.frames)
        self.assertTrue(self.screens.ended)
        self.assertFalse(self.display.available())
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT live_seconds,usage_final FROM org_calls").fetchone()),(5,1))
        return sent

    async def test_owner_leave_during_lookup_sends_only_close(self):
        self.assertEqual(await self.hold_reply("refresh"),["session.close"])

    async def test_owner_leave_during_tool_delivery_cannot_start_another_response(self):
        self.assertEqual(await self.hold_reply("send"),["response.item.create","session.close"])

    async def test_invalid_arguments_cannot_select_a_screen(self):
        for args in ('{}','[]','{"screen":-1}','{"screen":true}','{"screen":0,"screen":1}',
                     '{"screen":1,"url":"https://example.invalid"}','{"screen":"1"}'):
            await self.unavailable(self.screens.request(dict(call_id="look",arguments=args)))
        self.assertIsNone(self.screens.request(dict(call_id=" ",arguments='{"screen":0}')))
