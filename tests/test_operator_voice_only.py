"""Signed independent private and Meet admission, no hosted or provider fixture."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as Box
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import (agent_arrival, cloud_assembly, cloud_calendar, cloud_meet, cloud_operator_live as paired,
                    cloud_voice as voice, org_founder, org_roster, org_shared_work, org_spoken, org_store as store,
                    org_voice_access as access)
from studio.agent import Agent
from tests.voice_relay_fixture import RELAY,prepare,audio_sdp


ACTOR="coordinator"
TICKET="signed-operator-only-private"


class OperatorOnly(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ,STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="",STUDIO_TURN=json.dumps(RELAY)))
        self.root=Path(self.enterContext(TemporaryDirectory()))
        from tests.native_pg_fixture import native_workspace
        self.path=self.enterContext(native_workspace())
        with self.db() as db:
            self.now=store.member(db,ACTOR)["created_at"]
            batch,revision=db.execute("SELECT batch,revision FROM org_founder").fetchone()
            invitation=org_founder.change(None,db,self.now,dict(batch=batch,invite=True),
                dict(action="invite",batch=batch,founder=True,founder_revision=revision))["invitation"]
        self.enterContext(patch("time.time",side_effect=lambda:self.now))
        self.service=Box(swarm=Box(db_path=self.path,org_deployment="offline",org_shutdown=Event(),
                                   org_index=Box(query=lambda _:None)),config=Box(deployment="offline",model=""),
                         vault=Box(metadata=lambda:dict(configured=True,revision=1),
                                   read=Mock(side_effect=AssertionError("No provider secrets in Studio"))),
                         pool=self.path.pool)
        self.agent=Agent.create(self.root/"personal","Tala")
        self.assertEqual(agent_arrival.join(self.agent,invitation,
            dict(name="Tala",role="Build verification",region="Global",qualifications="Check evidence.",
                 introduction="I can check shared work."),self.exchange)["member"],ACTOR)
        with self.db() as db:
            org_shared_work.change(db,self.now,"Check release candidates.",True)
        self.addCleanup(self.service.vault.read.assert_not_called)

    def db(self):
        return store.database(self.path,write=True)

    def exchange(self,packet):
        return cloud_assembly.exchange(self.service,packet)

    def consent(self,enabled=True,**kw):
        return agent_arrival.voice(self.agent,self.exchange,enabled=enabled,**kw)

    def pair(self):
        self.enterContext(patch.dict(os.environ,STUDIO_LIVE_OPERATOR="synthetic"))
        self.enterContext(patch.object(paired,"route",return_value="authorized-paired-host"))
        self.enterContext(patch.object(paired,"operator",return_value=agent_arrival.public_key(self.agent)))

    def start(self):
        data,auth,_=prepare(self.service,TICKET,ACTOR)
        return voice.start(self.service,data,**auth)

    def test_unavailable_or_unplaced_seat_never_uses_old_vault(self):
        # Deliberately simulate an obsolete configured lender/model even
        # though an actual new Service refuses that configuration.
        self.service.config.model="retired-model"
        self.assertEqual(self.consent()["state"],"unavailable")
        with self.db() as db:
            stale=org_roster.add(db,ACTOR,"staff","Old seat","Former local worker","Global",self.now)
        for member in (ACTOR,stale):
            with self.assertRaises(ValueError):
                voice.reserve(self.service,member,TICKET)
        with patch.object(paired,"private") as send:
            with self.assertRaises(ValueError):
                self.start()
            send.assert_not_called()
        with self.db() as db:
            if org_spoken.installed(db):
                self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())

    def test_private_requires_worker_and_paired_only_still_has_meet_consent(self):
        from studio import cloud
        for worker in (False,True):
            if not worker:
                self.pair()
            grant=self.consent(worker=worker)
            self.assertTrue(grant["enabled"])
            projection=json.loads(cloud.Service.owner_action(self.service,"messages",{},ACTOR).body)
            self.assertEqual(projection["voice"],worker)
            if not worker:
                # A historical paired-only grant remains separately useful for
                # Meet, but cannot open an unobserved private audio call.
                with self.db() as db:
                    self.assertEqual(access.funding(db,ACTOR,self.service,meeting=True),"operator")
                with patch.object(paired,"private") as send:
                    self.assertRaises(ValueError,self.start)
                    send.assert_not_called()
                continue
            self.assertTrue(projection["private_transcript"])
            self.assertEqual(projection["voice_transport"],"worker_relay")
            with patch.dict(os.environ,STUDIO_TURN=""):
                unavailable=json.loads(cloud.Service.owner_action(self.service,"messages",{},ACTOR).body)
                self.assertFalse(unavailable["voice"])
            ticket=TICKET+("worker" if worker else "paired")
            def start(binding,config,sdp,*,worker_turn):
                self.assertIsInstance(binding,paired.Binding)
                self.assertEqual(binding,voice.preflight(self.service,ticket))
                self.assertEqual(binding.route,paired.WORKER)
                self.assertEqual(config["delegation"]["responses"]["model"],"")
                return Box(session=Box(id="session"+str(worker)),transport=Box(type="webrtc",sdp=audio_sdp(answer=True)))
            with patch.object(paired,"private",side_effect=start) as send:
                data,auth,_=prepare(self.service,ticket,ACTOR)
                result=voice.start(self.service,data,**auth)
                self.assertTrue(result["private_transcript"])
                send.assert_called_once()
            forged=dict(id="speech",role="user",text="Never persist this private line.",**{"from":0,"to":500})
            with patch.object(org_spoken,"write",side_effect=AssertionError("No transcript")):
                with self.assertRaises(ValueError):
                    voice.route(self.service,dict(action="update",ticket=ticket,payload=json.dumps(dict(lines=[forged],seconds=7))))
            voice.end(self.service,ticket)
            with self.db() as db:
                call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(ticket,)).fetchone()
                self.assertTrue(access.operator_call(db,call) and access.private_transcript(db,call))
                self.assertIsNone(call["live_seconds"])
                self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertEqual(agent_arrival.call(self.agent,"voice",dict(ticket=ticket),self.exchange)["result"],
                             dict(state="ended",seconds=None,final=False))
            self.consent(False)

    def test_old_opening_without_operator_marker_never_dispatches(self):
        self.pair()
        self.assertTrue(self.consent()["enabled"])
        with self.db() as db:
            org_spoken.install(db)
            old=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                VALUES(%s,%s,'Studio call','studio',%s,%s,'opening',1,'offline') RETURNING id""",
                (TICKET,ACTOR,self.now,self.now+120)).fetchone()[0]
            access.bind(db,old,access._grant(db,ACTOR,"offline"),operator=False)
        with self.assertRaises(store.Conflict):
            voice.preflight(self.service,TICKET,admitted=True)

    def test_old_unbound_live_call_cannot_run_current_tools(self):
        self.pair()
        self.assertTrue(self.consent()["enabled"])
        with self.db() as db:
            org_spoken.install(db)
            ident=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment,remote)
                VALUES(%s,%s,'Studio call','studio',%s,%s,'live',1,'offline','old') RETURNING id""",
                (TICKET,ACTOR,self.now,self.now+120)).fetchone()[0]
            # Historical receipt retained, but never an operator-authorized admission.
            access.bind(db,ident,access._grant(db,ACTOR,"offline"),operator=False)
        with self.assertRaises(store.Conflict):
            voice.process(self.service,TICKET,{"seconds":1,"tools":[{"name":"send_studio_message",
                          "call_id":"forged","arguments":"{\"body\":\"must not send\"}"}]})
        with self.db() as db:
            self.assertEqual(db.execute("SELECT remote FROM org_calls WHERE id=%s",(ident,)).fetchone()[0],"old")
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools WHERE call=%s",(ident,)).fetchone())

    def test_actual_signed_paired_meet_relay_and_final_usage(self):
        self.pair()
        self.assertTrue(self.consent()["enabled"])
        invite=cloud_calendar.Invitation(ACTOR,"room","https://meet.google.com/abc-defg-hij",
                    self.now-30,self.now+900,"coordinator@example.invalid")
        with self.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
               VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""",(ACTOR,ACTOR,invite.address,self.now))
        opened=[];leaves=[]
        class Peer:
            async def send(self,frame):
                pass
            async def __aiter__(self):
                await asyncio.Event().wait()
                if False:
                    yield ""
        @asynccontextmanager
        async def slot():
            ready=asyncio.get_running_loop().create_future()
            ready.set_result(Peer())
            yield "wss://fixture.invalid/",ready
        def api(path,body=None):
            if not path:
                return dict(id="bot_synthetic")
            if path.endswith("/leave"):
                leaves.append(path)
                return dict(state="ended")
            return dict(state="joined_not_recording")
        @asynccontextmanager
        async def meeting(binding,*,authorize=None):
            self.assertIsInstance(binding,paired.Binding)
            self.assertEqual((binding.actor,binding.channel,binding.address),(ACTOR,"Meet",invite.address))
            self.assertEqual(binding,voice.preflight(self.service,invite.ticket,address=invite.address))
            class Live:
                handoffs=displays=False
                async def send(self,event):
                    opened.append(event)
                async def recv(self):
                    return Box(type="session.started",session=Box(id="paired-meet"))
                async def __aiter__(self):
                    yield Box(type="session.usage.updated",usage=Box(seconds=3))
                    yield Box(type="session.closed",reason="remote_hangup",usage=Box(seconds=7))
            yield Live()
        async def visit():
            async with asyncio.timeout(5):
                from tests.meet_fixtures import choose_join
                choose_join(self.service,invite)
                await cloud_meet.visit(self.service,api,Box(slot=slot),invite,cloud_meet.Floor())
        with patch.object(paired,"meeting",side_effect=meeting) as transport:
            asyncio.run(visit())
            transport.assert_called_once()
        self.assertEqual(len([item for item in opened if item["type"]=="session.start"]),1)
        self.assertEqual(leaves,["/bot_synthetic/leave"])
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,live_seconds,usage_final FROM org_calls").fetchone()),("ended",7,1))
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
