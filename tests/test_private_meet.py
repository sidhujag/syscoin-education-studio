"""External meetings keep words with attendees, not in Studio receipts."""
import asyncio
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as Item
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import cloud_meet, cloud_voice, org_spoken, org_store, org_voice_access
from tests.test_meet_receipts import Peer, words, FRAME


class Privacy(IsolatedAsyncioTestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"private-meet.db"
        org_store.init(self.path)
        self.service=Item(vault=Item(metadata=lambda:dict(configured=True,revision=1)),
                          swarm=Item(db_path=self.path,org_index=Item(query=lambda _:None)),
                          config=Item(deployment="local",model="fixture"))
        self.ticket="private_external_meet_001"
        self.actor="coordinator"
        with org_store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES(?,'email','agentmail','fixture','owner@example.invalid','fixture',?)""",
                       (self.actor,int(time.time())))
        cloud_voice.reserve(self.service,self.actor,self.ticket,room="offline")
        self.profile=cloud_voice.preflight(self.service,self.ticket,address="owner@example.invalid",admitted=True)
        cloud_voice.mark_live(self.service,self.ticket,"live-fixture")

    async def test_played_caption_reaches_current_peer_without_any_shared_transcript(self):
        floor=cloud_meet.Floor()
        peer=Peer()
        heard=[]
        floor.listeners["listener"]=heard
        floor.admitted["listener"]=0
        floor.appointments[self.actor]=floor.appointments["listener"]="same-appointment"
        records=[]
        async def events():
            yield words("private input test",100,160,"input")
            yield Item(type="session.output_audio.delta",delta=FRAME,start_ms=160,end_ms=180)
            yield words("Actually played.",160,180)
            yield Item(type="session.output_draft.delta",event_id="draft",
                       delta="not a confirmed word",start_ms=160,end_ms=180)
            yield Item(type="session.closed",usage=Item(seconds=4))
        class Live:
            def __aiter__(self):
                return events()
            async def send(self,data):
                pass
        def record(batch):
            records.append(dict(batch))
            terminal=batch.pop("terminal",False)
            return cloud_voice.process(self.service,self.ticket,batch,meeting=True,terminal=terminal)
        with patch.object(org_spoken,"write",side_effect=AssertionError("No Meet transcript persistence")),                patch.object(org_spoken,"history",side_effect=AssertionError("No prior speech replay")):
            await cloud_meet.relay(peer,Live(),"bot_test",self.actor,floor,record,name="Member")
        self.assertEqual([msg["said"] for msg in heard],["Actually played."])
        self.assertTrue(records)
        self.assertTrue(all("lines" not in batch for batch in records))
        self.assertNotIn("private input test",str(records))
        self.assertNotIn("Actually played.",str(records))
        self.assertNotIn("not a confirmed word",str(records))
        with org_store.database(self.path) as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=?",(self.ticket,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
            self.assertEqual((call["live_seconds"],call["usage_final"]),(4,1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(org_spoken.history(db,self.actor,int(time.time())+10))

    def test_forged_meet_transcript_and_work_cannot_create_central_memory(self):
        tool_names={row.get("name") for row in self.profile["delegation"]["responses"]["tools"]}
        self.assertNotIn("studio_work",tool_names)
        self.assertNotIn("remember_next",tool_names)
        forged={"id":"forged","role":"user","from":0,"to":20,"text":"private-utterance-marker"}
        tools=[dict(name="studio_work",call_id="forged-work",arguments='{"request":"private-utterance-marker"}'),
               dict(name="remember_next",call_id="forged-memory",arguments='{"thought":"private-utterance-marker","feeling":"warm"}')]
        with patch.object(org_spoken,"write",side_effect=AssertionError("No Meet speech")),                patch.object(org_spoken,"history",side_effect=AssertionError("No central recall")):
            response=cloud_voice.process(self.service,self.ticket,dict(lines=[forged],tools=tools,seconds=1),meeting=True)
        self.assertEqual(response["saved"],0)
        self.assertIn("own worker",str(response["events"]))
        self.assertIsInstance(response["relay_until"],int)
        with org_store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%private-utterance-marker%'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE '%private-utterance-marker%'").fetchone())
        # A closed meeting cannot use stale payload to reopen speech or
        # inherit a shared history policy.
        cloud_voice.end(self.service,self.ticket)
        with self.assertRaises(org_store.Conflict):
            cloud_voice.process(self.service,self.ticket,dict(lines=[forged]),meeting=True)
