"""Exact provider exposure of explicit actor-owned memory selection."""
import asyncio
import json
import time
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (agent_arrival, agent_call_memory, agent_inference, agent_live, agent_live_sdk,
                    agent_messages, agent_models, agent_observation_turn as attention, agent_store, client_live)
from tests.borrowed_fixture import setup_fixture
from tests import test_live_context_private as fixture


class RecallSources(TestCase):
    def setUp(self):
        fixture.Context.setUp(self)
        self.grant.media=None
        self.grant.worker_media=True
        self.grant._anam=None
        for name in ("context_access","context_fresh","live_context","local_recall_allowed","local_recall","current_recall","recall_current","live_tool"):
            setattr(self.grant,name,MethodType(getattr(agent_live.Grant,name),self.grant))
        self.signed=[]
        def transport(packet):
            self.signed.append(packet)
            return self.f.team.exchange(packet)
        self.enterContext(patch.object(agent_arrival,"https",return_value=transport))

    def recall(self,*,ids=(),query="",after=None,expect_none=False):
        captured=[]
        args=json.dumps(dict(query=query,cursor="",open=list(ids)))
        read=self.grant.live_tool
        def tool(*args):
            result=read(*args)
            if after:
                after()
            return result
        class Socket:
            async def send(self,packet):
                captured.append(packet)
            async def __aiter__(self):
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="local_recall",call_id="ask",arguments=args)))
        async def run():
            relay=agent_live_sdk._Relay(self.grant,Socket(),None,{"local_recall"},"fixture",worker=object())
            with self.assertRaisesRegex(RuntimeError,"Missing Live receipt"):
                await relay.outgoing()
        with patch.object(self.grant,"live_tool",side_effect=tool):
            asyncio.run(run())
        # This iterator ends without a receipt. The relay attempts one close
        # even if it had to withhold the entire recall and its continuation.
        if expect_none:
            self.assertEqual(captured,[{"type":"session.close"}])
            return
        item,continuation,close=captured
        self.assertEqual(close,{"type":"session.close"})
        self.assertEqual(continuation,{"type":"response.create"})
        self.assertEqual(item["type"],"response.item.create")
        self.assertEqual(set(item["item"]),{"type","call_id","output"})
        self.assertEqual(item["item"]["type"],"function_call_output")
        self.assertEqual(item["item"]["call_id"],"ask")
        return json.loads(item["item"]["output"])

    def shared(self):
        room=self.f.room()
        event=self.f.post(room,"Original private group source.")
        other=self.f.dm("Independent current private owner source.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        with self.agent.store() as db:
            ids={i["source_id"]:i["id"] for i in attention.observations(db,self.agent,["studio_chat"])}
        return room,event,ids[event],ids[other]

    def test_removed_shared_source_withheld_only_at_live_provider_boundary(self):
        room,event,key,other=self.shared()
        self.assertIn("Original private group source.",str(self.recall(ids=[key,other])))
        self.signed.clear()
        result=self.recall(ids=[key,other],after=lambda:self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1))
        self.assertNotIn("Original private group source.",str(result))
        self.assertIn("Independent current private owner source.",str(result))
        self.assertEqual([p["action"] for p in self.signed],["events"])
        # Agent's historical local copy is not silently deleted.
        self.assertIn("Original private group source.",str(self.agent.history("Original private")))
        self.assertNotIn("Original private group source.",str(self.recall(ids=[key])))

    def test_corrected_shared_source_withheld_preserves_unrelated_current(self):
        room,event,key,other=self.shared()
        result=self.recall(ids=[key,other],after=lambda:self.f.act("group_message",group_id=room,revision=1,
                                    body="Amended shared source.",supersedes=event))
        self.assertNotIn("Original private group source.",str(result))
        self.assertIn("Independent current private owner source.",str(result))
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        self.assertIn("Amended shared source.",str(self.recall(query="Amended shared")))

    def test_voice_revoke_during_shared_read_never_delivers(self):
        _,_,key,other=self.shared()
        def revoke(packet):
            result=self.f.team.exchange(packet)
            self.grant.current=lambda:False
            return result
        with patch.object(agent_arrival,"https",return_value=revoke):
            self.recall(ids=[key,other],expect_none=True)

    def test_renderer_cache_rechecks_group_at_each_actual_provider_turn(self):
        room,event,key,other=self.shared()
        self.grant.media=True
        live=SimpleNamespace(private_input_context=None)
        relay=agent_live_sdk._Relay(self.grant,live,None,set(),"fixture",worker=object())
        asyncio.run(relay.refresh_context())
        self.signed.clear()
        self.assertIn("Original private group source.",live.private_input_context("",set())[0])
        self.assertEqual([p["action"] for p in self.signed],["events"])
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        self.assertEqual(live.private_input_context("",set())[0],"")
        asyncio.run(relay.refresh_context())
        self.assertIn("Independent current private owner source.",live.private_input_context("",set())[0])
        self.assertNotIn("Original private group source.",live.private_input_context("",set())[0])

    def test_renderer_cache_source_withdrawn_during_final_voice_observer(self):
        room,event,key,other=self.shared()
        self.grant.media=True
        live=SimpleNamespace(private_input_context=None)
        relay=agent_live_sdk._Relay(self.grant,live,None,set(),"fixture",worker=object())
        asyncio.run(relay.refresh_context())
        self.assertIn("Original private group source.",live.private_input_context("",set())[0])
        def observer():
            self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
            return True
        self.grant.observer_current=observer
        self.assertEqual(live.private_input_context("",set())[0],"")
        self.grant.observer_current=lambda:True
        asyncio.run(relay.refresh_context())
        self.assertIn("Independent current private owner source.",live.private_input_context("",set())[0])
        self.assertNotIn("Original private group source.",live.private_input_context("",set())[0])

    def test_own_speech_note_and_local_discard_need_no_shared_rpc(self):
        now=int(time.time())
        self.agent.remember("Personal garden note.")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route="llama:local-test",private=True)
        goal=self.agent.goal("Garden insight",text="Consider the garden experience.",context="private")
        response=json.dumps(dict(text="I inspected the garden.",reflection=dict(topic="Garden",
            insight="I prefer a morning garden walk.",summary="",importance="normal",aspect="lesson",feeling="")))
        with patch.object(agent_models,"complete",return_value=(response,(4,2))):
            self.assertEqual(self.agent.run(goal=goal,route="llama:local-test")["state"],"completed")
        self.signed.clear()
        with self.agent.store(write=True) as db:
            seat=agent_live._seat(db,self.agent)
            record=dict(seat,channel="Studio call",ticket="own-prior-call")
            session="own-prior-session"
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(record["ticket"],"request",agent_store.digest(record),agent_store.digest(seat),
                 "approval",record["channel"],client_live.MODEL,now+100,"open",agent_store.digest(session)))
            agent_call_memory.begin_direct(db,record,session)
            agent_call_memory.remember(db,record,session,[dict(type="session.input_transcript.delta",
                    event_id="my-speech",start_ms=1,end_ms=2,delta="Personal heard garden speech.")],now=now,keys=())
            own,=attention.observations(db,self.agent,["studio_calls"])
        result=self.recall(query="garden")
        self.assertIn("Personal garden note.",str(result))
        self.assertIn("Personal heard garden speech.",str(result))
        self.assertIn("I prefer a morning garden walk.",str(result))
        self.assertEqual(self.signed,[])
        self.grant.media=True
        live=SimpleNamespace(private_input_context=None)
        relay=agent_live_sdk._Relay(self.grant,live,None,set(),"fixture",worker=object())
        asyncio.run(relay.refresh_context())
        self.signed.clear()
        self.assertIn("Personal heard garden speech.",live.private_input_context("",set())[0])
        self.assertEqual(self.signed,[])
        self.grant.media=None
        result=self.recall(query="garden",after=lambda:self.agent.consume_observations([own["id"]],retain=False))
        self.assertNotIn("Personal heard garden speech.",str(result))
        self.assertIn("I prefer a morning garden walk.",str(result))
        self.assertIn("Personal garden note.",str(result))
        self.assertEqual(self.signed,[])


class RemoteConsent(TestCase):
    def fixture(self):
        from studio import org_store,organization,org_arrivals,org_arrival_mail
        from tests.test_agent_live import Live
        f=setup_fixture(self,Live())
        f.agent.memory(enabled=True)
        grant=f.open()
        f.outside(grant.ticket,state="live",seconds=0)
        def send(packet):
            from functools import partial
            service=SimpleNamespace(config=SimpleNamespace(deployment="test-build"))
            with f.f.db() as db:
                return org_arrivals.exchange(db,f.now,packet,
                    handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
        send.studio_origin=f.f.send.studio_origin
        def action(op,**fields):
            with f.f.db() as db:
                version=org_store.settings(db)["version"]
            f.now+=1
            return organization.act(SimpleNamespace(db_path=f.f.path,model_provider="local"),
                dict(action=op,version=version,request_id=f"source-{f.now}",**fields),now=f.now)
        room=action("create_group",title="Workshop",members=["coordinator"])["group_id"]
        action("group_message",group_id=room,revision=1,body="Group source with remote voice authority.")
        agent_messages.catch_up(f.agent,send)
        original=agent_call_memory.shared_context_plan
        def after(call,pins):
            plan=original(call,pins)
            self.assertTrue(plan[0])
            def lost(packet):
                reply=send(packet)
                if packet["action"]=="voice" and packet["data"].get("enabled") is False:
                    raise OSError("Synthetic lost acknowledgement")
                return reply
            lost.studio_origin=send.studio_origin
            with self.assertRaises(OSError):
                agent_arrival.voice(f.agent,lost,enabled=False)
            # The original worker has no acknowledged local withdrawal.
            self.assertTrue(grant.current())
            return plan
        return grant,send,after

    def test_lost_remote_voice_withdrawal_after_shared_read_stops_actual_tool_output(self):
        grant,send,after=self.fixture()
        output=[]
        class Socket:
            async def send(self,packet):
                output.append(packet)
            async def __aiter__(self):
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="local_recall",call_id="ask",
                    arguments=json.dumps(dict(query="Group source",cursor="",open=[])))))
        async def run():
            relay=agent_live_sdk._Relay(grant,Socket(),None,{"local_recall"},"fixture",worker=object())
            with self.assertRaisesRegex(RuntimeError,"Missing Live receipt"):
                await relay.outgoing()
        with patch.object(agent_arrival,"https",return_value=send):
            self.assertTrue(grant.observer_current())
            with patch.object(agent_call_memory,"shared_context_plan",side_effect=after):
                asyncio.run(run())
            self.assertFalse(grant.observer_current())
        self.assertEqual(output,[{"type":"session.close"}])


    def test_renderer_remote_voice_withdrawal_after_shared_read_stops_actual_reply(self):
        grant,send,after=self.fixture()
        # Exercise the renderer cache callback with genuine signed actor and
        # voice authority, without creating an actual Anam admission.
        render=SimpleNamespace(media=True,context=grant.context,api_key=grant.api_key,
            current=grant.current,observer_current=grant.observer_current,
            context_access=grant.context_access,context_fresh=grant.context_fresh,
            live_context=grant.live_context,source_snapshot=grant.source_snapshot,_agent=grant._agent,_cfg=grant._cfg)
        live=SimpleNamespace(private_input_context=None)
        relay=agent_live_sdk._Relay(render,live,None,set(),"fixture",worker=object())
        with patch.object(agent_arrival,"https",return_value=send):
            asyncio.run(relay.refresh_context())
            self.assertIn("Group source with remote voice authority.",live.private_input_context("",set())[0])
            with patch.object(agent_call_memory,"shared_context_plan",side_effect=after):
                with self.assertRaisesRegex(ValueError,"Check the current call authority"):
                    live.private_input_context("",set())[0]
            self.assertFalse(grant.observer_current())
