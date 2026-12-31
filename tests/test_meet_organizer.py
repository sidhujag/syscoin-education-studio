"""Synthetic Calendar reader, public Meet events and a private invitation to speak."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from studio import cloud_calendar, cloud_captions, cloud_invitation_reader, cloud_live_chat, cloud_meet
from tests import calendar_event_fixture as fixtures


OWNER="studio@example.invalid"
READER="meet-reader@fixture-workspace.iam.gserviceaccount.com"
NAME="Renée Stone"


def edge(uid,name=NAME,kind="join",at=1000,host=False):
    return dict(participant_uuid=uid,participant_name=name,event_type=kind,timestamp_ms=at,
                participant_is_host=host,participant_user_uuid=None)


class Organizer(IsolatedAsyncioTestCase):
    def setUp(self):
        self.room=cloud_captions.Captions(None,"bot_synthetic",0)

    def test_hosted_calendar_checks_owner_not_impersonated_reader(self):
        from tests.meet_fixtures import signed_workspace, verified_guest
        f,member=signed_workspace(self,child=True)
        f.now=fixtures.NOW
        f.service.config.owner=OWNER
        with f.db() as db:
            verified_guest(db,f.service,member,fixtures.guest(member)["email"])
        reader=cloud_invitation_reader.Reader(f.service,READER,"provider")
        with patch.object(cloud_invitation_reader,"_session") as issue:
            calendar=cloud_calendar.Calendar(OWNER,f.path,reader=reader,config=f.service.config)
        issue.assert_called_once_with(READER,"provider")
        request=calendar.session.get
        request.return_value.status_code=200
        page=dict(kind="calendar#events",accessRole="reader")
        request.return_value.json.return_value=page

        def poll(address,**extra):
            page["items"]=[fixtures.event(organizer=dict(email=address,**extra),attendees=[fixtures.guest(member)])]
            return calendar.poll(f.now)
        invite=poll(OWNER.upper(),displayName=NAME)[member]
        self.assertEqual(invite.organizer,NAME)
        args,kw=request.call_args
        self.assertTrue(args[0].endswith("/calendars/studio%40example.invalid/events"))
        self.assertIn("organizer(email,displayName)",kw["params"]["fields"])
        self.assertNotIn(NAME,repr(invite))
        unnamed=poll(OWNER)[member]
        self.assertEqual(unnamed.organizer,"")
        self.assertEqual((invite,invite.binding,invite.ticket),(unnamed,unnamed.binding,unnamed.ticket))
        for other in (READER,"guest@example.invalid","ſtudio@example.invalid","studio+x@example.invalid"):
            with self.subTest(other=other):
                self.assertFalse(poll(other,displayName=NAME,self=True))

    def test_only_unique_live_full_label_counts(self):
        self.room.ingest([],[edge("a","Renée",host=True),edge("b","Rene\u0301e Stone")],1100)
        self.assertEqual(self.room.present(NAME.upper()),NAME)
        self.room.ingest([],[edge("a",NAME.upper(),"update",1200,True)],1300)
        self.assertEqual(self.room.present(NAME),"")
        self.room.ingest([],[edge("b",kind="leave",at=1400)],1500)
        self.assertEqual(self.room.present(NAME),NAME.upper())
        self.room.ingest([],[edge("a",kind="leave",at=1600),edge("a",kind="update",at=1700)],1800)
        self.assertEqual(self.room.present(NAME),"")

    async def test_one_admission_tracks_verified_label_changes_and_removal(self):
        loop=asyncio.get_running_loop()
        stop=asyncio.Event()
        invite=cloud_calendar.Invitation("member","room","link",1,2**40,"guest@example.invalid",organizer=NAME)
        admitted=[]
        labels=[]
        async def visit(_service,_api,_lobby,original,floor):
            admitted.append((original,floor))
            await asyncio.Future()
        def poll(*_):
            if not admitted:
                return {invite.actor:invite}
            original,floor=admitted[0]
            labels.append(floor.organizer(original))
            if len(labels)>=3:
                loop.call_soon_threadsafe(stop.set)
            return {invite.actor:replace(invite,organizer="Other Name" if len(labels)==1 else "")}
        with patch.object(cloud_meet,"_poll",poll):
            async with asyncio.timeout(3):
                await cloud_meet.watch(None,None,None,None,stop,interval=.01,attend=visit)
        self.assertEqual(len(admitted),1)
        self.assertEqual(labels,[NAME,"Other Name",""])

    def test_leave_wins_same_millisecond_in_either_order(self):
        events=[edge("a"),edge("a",kind="leave")]
        for order in (events,events[::-1]):
            room=cloud_captions.Captions(None,"bot_synthetic",0)
            room.ingest([],order,1200)
            self.assertEqual(room.present(NAME),"")

    def test_no_fallback_to_email_host_or_privileged_label(self):
        self.room.ingest([],[edge("guest","Other Guest",host=True)],1000)
        for value in (None,"",NAME,"Owner","System",OWNER,"Name\nExtra","Name: extra"):
            self.room.ingest([],[edge("a",value if value!=NAME else "Renée")],1200)
            self.assertEqual(self.room.present(value),"")

    async def cue(self):
        guidance=cloud_live_chat.Guidance(None,None,None,None,lambda:self.room.present(NAME))
        private="bring me into convo"
        guidance._claim=Mock(return_value=(123,2**40))
        guidance._current=Mock(return_value=("owner",private))
        sent=asyncio.Event()
        packets=[]
        async def send(event):
            packets.append(event)
            sent.set()
        guidance.ready.set()
        task=asyncio.create_task(guidance.run(SimpleNamespace(send=send),lambda:True))
        try:
            await asyncio.wait_for(sent.wait(),1)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        cue,=packets
        self.assertEqual(cue["type"],"session.thinking.append")
        self.assertTrue(cue["content"].endswith(private))
        for hidden in (OWNER,READER):
            self.assertNotIn(hidden,str(cue))
        return cue["content"]

    async def test_only_public_match_labels_the_private_message(self):
        self.room.ingest([],[edge("a"),edge("b","Other Guest",host=True)],1100)
        self.assertIn(NAME,await self.cue())

    async def test_absent_organizer_gets_no_private_or_guessed_name(self):
        self.room.ingest([],[edge("b","Other Guest",host=True)],1100)
        cue=await self.cue()
        self.assertIn("meeting organizer",cue)
        self.assertNotIn(NAME,cue)
        self.assertNotIn("Other Guest",cue)
