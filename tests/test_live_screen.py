"""An in-call screen lookup exercises the same authority as this participant's voice."""
import asyncio
from base64 import b64encode
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from studio import cloud_calendar, cloud_live_screen, cloud_meet, cloud_presentation, cloud_voice
from studio import org_attendance, org_store as store
from tests.test_cloud_presentation import ACTIVE, BOT, OTHER, PHOTO, URL, edge, grey, packet
from tests.test_meet_receipts import FRAME, Peer
from tests.meet_fixtures import signed_workspace


class ScreenLookup(IsolatedAsyncioTestCase):
    def setUp(self):
        now=self.now=1800000000
        self.enterContext(patch("time.time",return_value=now))
        self.team,actor=signed_workspace(self,child=True)
        self.team.now=now
        self.path=self.team.path
        invite=self.invite=cloud_calendar.Invitation(actor,"demo","https://meet.google.com/abc-defg-hij",
                                                     now-10,now+180,"member@example.invalid")
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES(%s,'email','agentmail','member',%s,'test',%s)""",(invite.actor,invite.address,now))
        self.service=self.team.service
        self.revision=1
        # Exact signed route replacement invalidates a pinned call.
        from studio import cloud_operator_live
        self.enterContext(patch.object(cloud_operator_live,"route",side_effect=lambda:
            "synthetic-paired-operator" if self.revision==1 else "replacement-operator"))
        from tests.meet_fixtures import choose_join
        choose_join(self.service, invite)
        cloud_voice.reserve(self.service,invite.actor,invite.ticket,room=invite.room,invitation=invite)
        cloud_meet._name(self.service,invite)
        cloud_meet._bot(self.service,invite.ticket,BOT)
        cloud_voice.preflight(self.service,invite.ticket,address=invite.address,admitted=True)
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
        self.status=Mock(side_effect=lambda path,timeout:dict(state=self.state))
        self.new_screens=lambda:cloud_live_screen.Screens(self.display,refresh,lambda:cloud_meet._can_view(
            self.service,self.status,self.invite,self.bot,authorize))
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

    async def relay_view(self,when=None,*,continuing=False,picture=False):
        sent=[]
        settled=asyncio.Event()
        def revoke():
            with store.database(self.path,write=True) as db:
                org_attendance.leaving(db,self.invite.ticket,self.now)
        async def refresh():
            if when=="refresh":
                revoke()
        self.screens.refresh=refresh
        async def send(event):
            sent.append(event["type"])
            if event["type"]=="response.item.create":
                self.assertEqual(isinstance(event["item"]["output"],list),picture)
                if when=="send":
                    revoke()
            if event["type"] in ("session.close","response.create"):
                settled.set()
        class Live:
            async def __aiter__(peer):
                item=dict(type="function_call",name="view_screen",call_id="first",arguments='{"screen":0}')
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",item=item))
                await settled.wait()
                if "response.create" in sent:
                    yield SimpleNamespace(type="session.output_audio.delta",delta=FRAME)
                yield SimpleNamespace(type="session.closed",usage=SimpleNamespace(seconds=5))
        def record(batch):
            terminal=batch.pop("terminal",False)
            return cloud_voice.process(self.service,self.invite.ticket,batch,meeting=True,terminal=terminal)
        live=Live()
        live.send=send
        peer=Peer()
        async with asyncio.timeout(4):
            await cloud_meet.relay(peer,live,BOT,self.invite.actor,cloud_meet.Floor(),record,screens=self.screens)
        self.assertEqual(peer.frames,[FRAME] if continuing else [])
        self.assertEqual(self.screens.ended,not continuing)
        self.assertFalse(self.display.available())
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT live_seconds,usage_final FROM org_calls").fetchone()),(5,1))
        return sent

    async def test_owner_leave_during_lookup_sends_only_close(self):
        self.assertEqual(await self.relay_view("refresh"),["session.close"])

    async def test_owner_leave_during_tool_delivery_cannot_start_another_response(self):
        self.assertEqual(await self.relay_view("send",picture=True),["response.item.create","session.close"])

    async def test_status_timeout_withholds_picture_without_closing_voice(self):
        self.status.side_effect=[TimeoutError(),dict(state=self.state)]
        self.assertEqual(await self.relay_view(continuing=True),["response.item.create","response.create"])
        self.assertEqual(self.status.call_count,2)

    async def test_timeout_after_authorized_image_does_not_repeat_it_or_stop_voice(self):
        self.status.side_effect=[dict(state=self.state),TimeoutError()]
        self.assertEqual(await self.relay_view(continuing=True,picture=True),
                         ["response.item.create","response.create"])

    async def test_both_optional_reads_unavailable_keep_only_voice(self):
        self.status.side_effect=RuntimeError("Local participant service returned 503")
        self.assertEqual(await self.relay_view(continuing=True),["response.item.create","response.create"])
        self.assertEqual(self.status.call_count,2)

    async def test_verified_departure_after_timeout_stops_response(self):
        self.status.side_effect=[TimeoutError(),dict(state="ended")]
        self.assertEqual(await self.relay_view(),["response.item.create","session.close"])

    async def test_leave_during_failed_status_read_blocks_image_and_response(self):
        def timeout(path,timeout):
            with store.database(self.path,write=True) as db:
                org_attendance.leaving(db,self.invite.ticket,self.now)
            raise TimeoutError()
        self.status.side_effect=timeout
        self.assertEqual(await self.relay_view(),["session.close"])

    async def test_retirement_during_failed_status_read_still_closes_voice(self):
        def timeout(path,timeout):
            with store.database(self.path,write=True) as db:
                store.retire(db,self.now,store.member(db,self.invite.actor),"Role ended",True,owner=True)
            raise TimeoutError()
        self.status.side_effect=timeout
        self.assertEqual(await self.relay_view(),["session.close"])

    async def test_calendar_cancel_during_second_failed_read_blocks_response(self):
        def timeout(path,timeout):
            if self.status.call_count==2:
                with store.database(self.path,write=True) as db:
                    org_attendance.sync(db,{},self.now)
            raise TimeoutError()
        self.status.side_effect=timeout
        self.assertEqual(await self.relay_view(),["response.item.create","session.close"])

    async def test_invalid_arguments_cannot_select_a_screen(self):
        for args in ('{}','[]','{"screen":-1}','{"screen":true}','{"screen":0,"screen":1}',
                     '{"screen":1,"url":"https://example.invalid"}','{"screen":"1"}'):
            await self.unavailable(self.screens.request(dict(call_id="look",arguments=args)))
        self.assertIsNone(self.screens.request(dict(call_id=" ",arguments='{"screen":0}')))
