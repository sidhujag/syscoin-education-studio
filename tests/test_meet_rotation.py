"""An admitted Meet can settle its Live receipt after a vault change, nothing else."""
import asyncio
import json
from types import SimpleNamespace as Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_calendar, cloud_meet, cloud_usage, cloud_voice as voice, org_store as store
from tests import test_live_screen
from tests.test_meet_receipts import Peer, words


class Rotation(IsolatedAsyncioTestCase):
    setUp=test_live_screen.ScreenLookup.setUp
    asyncSetUp=test_live_screen.ScreenLookup.asyncSetUp

    def record(self,**batch):
        terminal=batch.pop("terminal",False)
        return voice.process(self.service,self.invite.ticket,batch,meeting=True,terminal=terminal)

    async def test_rotation_during_lookup_drains_only_receipts(self):
        closed,confirmed=asyncio.Event(),asyncio.Event()
        sent,observed=[],[]
        async def rotate():
            self.revision+=1
            self.enterContext(patch("time.time",return_value=self.now+6))
        self.screens.refresh=rotate
        class Live:
            async def send(_,message):
                sent.append(message["type"])
                if message["type"]=="session.close":
                    closed.set()

            async def __aiter__(_):
                yield Event(type="session.usage.updated",usage=Event(seconds=4))
                yield words("Before.",100,800,"input")
                item=dict(type="function_call",name="view_screen",call_id="view",arguments='{"screen":0}')
                yield Event(type="response.event",event=dict(type="response.output_item.done",item=item))
                await closed.wait()
                yield words("After.",1200,1500,"input")
                response=dict(id="meter",usage=dict(input_tokens=3,output_tokens=2))
                yield Event(type="response.event",event=dict(type="response.completed",response=response))
                yield Event(type="session.closed",reason="remote_hangup",usage=Event(seconds=7))
        async with asyncio.timeout(4):
            await cloud_meet.relay(Peer(),Live(),self.bot,self.invite.actor,cloud_meet.Floor(),
                                   lambda batch:self.record(**batch),confirmed=confirmed,screens=self.screens,
                                   observe=observed.extend)
        self.assertTrue(confirmed.is_set())
        self.assertEqual(sent,["session.close"])
        self.assertFalse(self.display.available())
        voice.end(self.service,self.invite.ticket,departed=True)
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT status,last_ping,live_seconds,usage_final FROM org_calls")
                                   .fetchone()),("ended",self.now,7,1))
            self.assertEqual([r[0] for r in db.execute("SELECT event FROM org_spoken")],[])
            self.assertEqual([line["text"] for line in observed],["Before."])
            usage=cloud_usage.summary(db,self.now+7)
            self.assertEqual((usage["voice_seconds"],usage["voice_unreported"],usage["inputs"],usage["outputs"]),
                             (7,0,3,2))

    def test_revoked_batches_cannot_act_or_extend_the_visit(self):
        self.record(seconds=4)
        self.revision+=1
        with patch("time.time",return_value=self.now+5), patch.object(voice,"_tool") as tool:
            for batch in ({},dict(seconds=6),dict(tools=[dict(name="studio_status")],speaking=True),
                          dict(seconds=3,terminal=True)):
                self.assertEqual(self.record(**batch),dict(saved=0,events=[],leaving=True))
            with store.database(self.path) as db:
                self.assertEqual(tuple(db.execute("SELECT last_ping,live_seconds,usage_final FROM org_calls").fetchone()),
                                 (self.now,4,0))
                with self.assertRaises(store.Conflict):
                    voice.current(db,self.service,self.invite.ticket,self.now+5,revision=self.revision)
            self.record(seconds=7,terminal=True,tools=[dict(name="studio_status")],lines=[dict(text="Late")])
            self.record(seconds=9,terminal=True)
            tool.assert_not_called()
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT last_ping,live_seconds,usage_final FROM org_calls").fetchone()),
                             (self.now,7,1))
            self.assertIsNone(db.execute("SELECT 1 FROM org_spoken").fetchone())

    def test_browser_and_other_tickets_have_no_settlement_path(self):
        self.assertTrue(agent_arrival.voice(self.team.agent,self.team.exchange,enabled=True,worker=True,meet=True)["enabled"])
        private="private_in_another_call"
        voice.reserve(self.service,"coordinator",private)
        voice.mark_live(self.service,private,"other_live")
        # A real separate placed attendee, not the retired hosted roster.
        candidate=self.team.submit("Pending attendee")
        self.team.call(self.team.decision(operation="pending-visit"))
        actor=agent_arrival.call(candidate,"status",{},self.team.exchange)["member"]
        self.assertTrue(agent_arrival.voice(candidate,self.team.exchange,enabled=True,approver=self.team.agent)["enabled"])
        email="pending@example.invalid"
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,
                       key_ref,checked_at) VALUES(?,'email','agentmail','pending-member',?,'fixture',?)""",
                       (actor,email,self.now))
        invite=cloud_calendar.Invitation(actor,"elsewhere","https://meet.google.com/xyz-efgh-hij",
                                         self.now-10,self.now+120,email)
        opening=invite.ticket
        voice.reserve(self.service,actor,opening,room=invite.room,invitation=invite)
        self.revision+=1
        with self.assertRaises(store.Conflict):
            voice.route(self.service,dict(action="update",ticket=self.invite.ticket,payload='{"seconds":7}'))
        # The same private ticket may still drain cumulative usage, without
        # refreshing its heartbeat or accepting actions, at unchanged receipt
        # revision. That is not a path to finalize any Meet receipt.
        with patch.object(voice,"_tool") as tool:
            result=voice.route(self.service,dict(action="update",ticket=private,
                payload=json.dumps(dict(seconds=3,tools=[dict(name="studio_status")]))))
            self.assertEqual(result,dict(saved=0,events=[],leaving=True))
            tool.assert_not_called()
        with patch.object(self.service.vault,"metadata",return_value=dict(configured=False,revision=2)):
            with self.assertRaises(store.Conflict):
                voice.route(self.service,dict(action="update",ticket=private,payload='{"seconds":7}'))
        for ticket in (self.invite.ticket,private):
            for field in ("terminal","meeting"):
                with self.assertRaisesRegex(ValueError,"Invalid call update"):
                    payload=json.dumps({"seconds":7,field:True})
                    voice.route(self.service,dict(action="update",ticket=ticket,payload=payload))
        for ticket in (private,opening,"unknown"):
            with self.assertRaises(store.Conflict):
                voice.process(self.service,ticket,dict(seconds=7),meeting=True,terminal=True)
        with patch.object(self.service.config,"deployment","other"),self.assertRaises(store.Conflict):
            self.record(seconds=7,terminal=True)
        voice.end(self.service,self.invite.ticket)
        with self.assertRaises(store.Conflict):
            self.record(seconds=7,terminal=True)
        with store.database(self.path) as db:
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT ticket,live_seconds,usage_final FROM org_calls WHERE live_seconds IS NOT NULL")],
                [(private,3,None)])

    def test_invalid_receipts_and_expired_grace_still_fail(self):
        self.revision+=1
        for batch in (dict(seconds=-1),dict(seconds=True),dict(seconds=7,responses=[dict(id="meter",outputs=-1)])):
            with self.assertRaisesRegex(ValueError,"Invalid (call duration|token usage)"):
                self.record(terminal=True,**batch)
        voice.shorten(self.service,self.invite.ticket,self.now)
        with patch("time.time",return_value=self.now+voice.FINAL_RECEIPT_GRACE),self.assertRaises(store.Conflict):
            self.record(seconds=7,terminal=True)
        with store.database(self.path) as db:
            self.assertIsNone(db.execute("SELECT live_seconds FROM org_calls").fetchone()[0])
        with patch("time.time",return_value=self.now+voice.FINAL_RECEIPT_GRACE-1):
            self.record(seconds=0,terminal=True)
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT live_seconds,usage_final FROM org_calls").fetchone()),(0,1))
