"""Exact provider exposure of explicit actor-owned memory selection."""
import asyncio
import json
import time
from threading import Event
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields

from studio import (agent_arrival, agent_call_memory, agent_inference, agent_live, agent_live_sdk,
                    agent_messages, agent_models, agent_observation_turn as attention, agent_store, client_live)
from tests.borrowed_fixture import setup_fixture
from tests import test_live_context_private as fixture


def request(args):
    return SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",
        item=dict(type="function_call",name="local_recall",call_id="ask",arguments=args)))


def recall_stream(test, grant, args):
    captured=[]
    processed=asyncio.Event()
    class Socket:
        ended=False
        async def send(self,packet):
            captured.append(packet)
            test.assertFalse(self.ended, "Cannot write to a disconnected peer")
        async def __aiter__(self):
            yield request(args)
            # The usage notice follows the entire tool decision in wire order.
            # Wait for it even when the relay correctly withholds all output.
            yield SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=1))
            await asyncio.wait_for(processed.wait(), 5)
            self.ended=True
    async def notice(packet):
        test.assertEqual(packet,dict(type="session.usage.updated",usage=dict(seconds=1)))
        processed.set()
    async def run():
        stopped=asyncio.Event()
        worker=None if grant.context=="meet" else SimpleNamespace(stop_output=stopped.set)
        relay=agent_live_sdk._Relay(grant,Socket(),notice,{"local_recall"},"fixture",worker=worker)
        with test.assertRaisesRegex(RuntimeError,"Missing Live receipt"):
            await relay.outgoing()
        # EOF stops local output without a close write or final receipt.
        if worker is not None:
            test.assertTrue(stopped.is_set())
        test.assertFalse(relay.closed)
    asyncio.run(run())
    test.assertTrue(processed.is_set())
    return captured


class RecallSources(TestCase):
    def setUp(self):
        fixture.Context.setUp(self)
        self.grant.media=None
        self.grant.worker_media=True
        self.grant._anam=None
        self.grant.settle=lambda usage,final:None
        for name in ("context_access","context_fresh","live_context","local_recall_allowed","local_recall","current_recall","recall_current","live_tool"):
            setattr(self.grant,name,MethodType(getattr(agent_live.Grant,name),self.grant))
        self.signed=[]
        def transport(packet):
            self.signed.append(packet)
            return self.f.team.exchange(packet)
        self.enterContext(patch.object(agent_arrival,"https",return_value=transport))

    def recall(self,*,ids=(),query="",after=None,expect_none=False):
        args=json.dumps(dict(query=query,cursor="",open=list(ids)))
        read=self.grant.live_tool
        def tool(*args):
            result=read(*args)
            if after:
                after()
            return result
        with patch.object(self.grant,"live_tool",side_effect=tool):
            captured=recall_stream(self,self.grant,args)
        # The peer ended the stream. Only packets sent before EOF are valid.
        if expect_none:
            self.assertEqual(captured,[])
            return
        item,continuation=captured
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

    def test_corrected_local_source_withheld_preserves_unrelated_current(self):
        room,event,key,other=self.shared()
        def correction():
            self.f.act("group_message",group_id=room,revision=1,
                       body="Amended shared source.",supersedes=event)
            agent_messages.catch_up(self.agent,self.f.team.exchange)
        result=self.recall(ids=[key,other],after=correction)
        self.assertNotIn("Original private group source.",str(result))
        self.assertIn("Independent current private owner source.",str(result))
        self.assertIn("Amended shared source.",str(self.recall(query="Amended shared")))

    def test_explicit_live_local_recall_keeps_lowercase_words_and_current_pins(self):
        key=self.agent.remember("The IT budget uses HTTP.")
        self.agent.remember("Budget update, unrelated garden.")
        event=self.f.dm("HTTP support thread.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        with self.agent.store() as db:
            shared=next(x["id"] for x in attention.observations(db,self.agent,["studio_chat"])
                        if x["source_id"]==event)
        found=self.recall(query="http")
        self.assertCountEqual([x["id"] for x in found["items"]],[key,shared])
        self.assertEqual([x["id"] for x in self.recall(query="it")["items"]],[key])
        self.assertEqual([x["id"] for x in self.recall(query="the")["items"]],[key])
        mixed=self.recall(query="it budget")
        self.assertEqual(mixed["items"][0]["id"],key)
        self.assertEqual(self.recall(query="HTTPS")["items"],[])
        self.assertEqual([x["id"] for x in self.recall(ids=[key,shared])["items"]],[key,shared])

    def test_voice_revoke_before_local_recall_admission_never_delivers(self):
        _,_,key,other=self.shared()
        sent,room,settled,completed=[],[],[],[]
        self.grant.settle=lambda usage,final:settled.append((usage,final))
        original=asyncio.to_thread
        async def held(fn,*args,**kwargs):
            result=await original(fn,*args,**kwargs)
            if getattr(fn,"__func__",None) is agent_live.Grant.current_recall:
                self.assertIn("Original private group source.",str(result))
                completed.append(result)
                self.grant.current=lambda db=None:False
            return result
        async def run():
            discarded=asyncio.Event()
            class Socket:
                def discard_tool(self,call):
                    self_outer.assertEqual(call,"ask")
                    discarded.set()
                async def __aiter__(self):
                    yield request(json.dumps(dict(query="",cursor="",open=[key,other])))
                    await asyncio.wait_for(discarded.wait(),3)
                    yield SimpleNamespace(type="session.closed",reason="remote_hangup",
                                          session=SimpleNamespace(id="fixture"),usage=SimpleNamespace(seconds=1))
                async def send(self,packet):
                    sent.append(packet)
            self_outer=self
            async def notice(event):
                room.append(event)
            relay=agent_live_sdk._Relay(self.grant,Socket(),notice,{"local_recall"},"fixture")
            with patch.object(asyncio,"to_thread",side_effect=held):
                await asyncio.wait_for(relay.outgoing(),5)
        asyncio.run(run())
        self.assertEqual(len(completed),1)
        self.assertFalse(self.grant.current())
        self.assertEqual(sent,[])
        self.assertEqual([event["type"] for event in room],["session.closed"])
        self.assertEqual(settled,[({"seconds":1},True)])

    def assert_owner_only(self,live,key,other):
        projected,_,admit=live.private_input_context("",set())
        for text in (projected,admit()[0]):
            self.assertNotIn("Original private group source.",text)
            self.assertNotIn(key,text)
            self.assertEqual(text.count("Independent current private owner source."),1)
            self.assertEqual(text.count(other),1)

    def test_packed_excerpt_follows_its_source_through_late_withdrawal(self):
        from studio.agent_context import HISTORY_HINT
        room=self.f.room()
        self.f.dm("Independent current private owner source.")
        self.f.post(room,"Shipping note. "+"確認申請。"*211+" Confirm the destination.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        pins=agent_call_memory.ContextPins()
        current=agent_call_memory.live_context(self.grant,seen=pins)
        owner,group=pins.bodies
        self.assertFalse(owner.get("excerpt"))
        self.assertTrue(group["excerpt"])
        parts=list(pins.native_parts(current))
        self.assertEqual(["".join(text for text,_,keys in parts if row["id"] in keys).count(HISTORY_HINT)
                          for row in pins.bodies],[0,1])
        self.grant.media=True
        live=SimpleNamespace(private_input_context=None)
        relay=agent_live_sdk._Relay(self.grant,live,None,set(),"fixture",worker=object())
        asyncio.run(relay.refresh_context())
        initial=live.private_input_context("",set())[0]
        self.assertIn("Shipping note.",initial)
        self.assertEqual(initial.count(HISTORY_HINT),1)
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        self.assert_owner_only(live,group["id"],owner["id"])
        final=live.private_input_context("",set())[0]
        self.assertNotIn("Shipping note.",final)
        self.assertNotIn(HISTORY_HINT,final)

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
        self.assert_owner_only(live,key,other)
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
        self.assert_owner_only(live,key,other)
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
            insight="I prefer a morning garden walk.",summary="",importance="normal",feeling="")))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(response,(4,2))):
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


class HistoricalRecall(TestCase):
    """The ordinary pooled private model and Live use a genuine native actor slot."""
    shared=RecallSources.shared
    recall=RecallSources.recall

    def setUp(self):
        from studio import agent_cloud,agent_store
        from studio.agent import Agent
        from tests.agent_fixture import operator_directory
        from tests.test_peer_placement import Placement

        fleet=agent_cloud.Fleet(operator_directory(self), b"r"*32)
        create,submit=Agent.create,Placement.submit
        def native_submit(placement,name):
            # Only replace the actor's local store. The real invitation,
            # signing, placement, current grant and group event path is unchanged.
            with patch.object(Agent,"create",side_effect=lambda _path,*args,**kw:
                              create(fleet.slot("ria"),*args,**kw)):
                return submit(placement,name)
        with patch.object(Placement,"submit",native_submit):
            RecallSources.setUp(self)
        self.assertIsInstance(self.agent.path,agent_store.Slot)
        with self.agent.store() as db:
            row,keys=agent_live._source(db,self.agent,self.grant._cfg)
            self.assertIn(self.grant.api_key,keys)
            self.assertEqual(row["route"],self.route)

    def test_removed_group_retains_prior_local_memory_but_not_fresh_access(self):
        from studio import agent_recall,cloud_usage
        room,event,key,other=self.shared()
        self.agent.consume_observations([key,other],retain=True)
        self.assertIn("Original private group source.",str(self.recall(ids=[key,other])))
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        hidden=self.f.act("group_message",group_id=room,revision=2,
                          body="New text only for remaining participants.")["event_id"]
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        fresh=agent_messages.events(self.agent,self.f.team.exchange,after=event-1)
        self.assertNotIn(event,[item["id"] for item in fresh["events"]])
        self.assertNotIn(hidden,[item["id"] for item in fresh["events"]])
        selector=dict(query="",cursor="",open=[key,other])
        with self.agent.store() as db:
            ordinary=agent_recall.model_page(db,self.agent,selector)
        self.assertIn("Original private group source.",str(ordinary))
        self.assertNotIn("New text only for remaining participants.",str(self.agent.history("New text")))
        # The actual ordinary private model route uses the same actor-local
        # historical page, not a fresh read of the group.
        prompts=[]
        def choose(route,prompt,**kw):
            self.assertEqual(route,self.route)
            kw["before_post"]()  # The actual signed reservation is still current at dispatch.
            data=json.loads(prompt)
            prompts.append(data)
            value=(dict(action="reconsider",text=selector,next="keep") if len(prompts)==1 else
                   dict(action="answer",text="I remember the prior source.",next="keep"))
            props=(kw.get("schema") or {}).get("properties",{})
            if "reflection" in props:
                fields=props["reflection"]["properties"]
                blank=dict(topic="",insight="",summary="",importance="normal",
                           feeling="",performance=None,replaces=0,used=[])
                value["reflection"]={k:blank[k] for k in fields if k in blank}
            # Paid external routes need a confirmed cost, not merely token counts.
            return json.dumps(value),cloud_usage.Usage((30,8),{},cost_micros=1)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            goal=self.agent.goal("Review the prior local observation.",loop=dict(
                route=self.route,effort="low",steps=2,budget_micros=5000))
            first=self.agent.run(goal=goal,steps=1)
            self.assertEqual((first["state"],first["remaining_steps"]),("ready",1),first)
            result=self.agent.run(goal=goal,steps=1)
            self.assertEqual(result["state"],"completed",result)
        self.assertEqual(len(prompts),2)
        # Ordinary reflection frames move the exact selected records into
        # source-labelled reminders; the page metadata stays in local_history.
        last=prompts[-1]
        self.assertEqual(last["local_history"],{k:v for k,v in ordinary.items() if k!="items"})
        history=[card["record"] for card in last["your_memory"]["reminders"] if card["kind"]=="history"]
        self.assertEqual(history,ordinary["items"])
        self.signed.clear()
        self.assertEqual(self.recall(ids=[key,other]),ordinary)
        self.assertEqual(self.signed,[])  # No historical group re-fetch.
        # A real local disregard still invalidates the original source.
        self.agent.consume_observations([key],retain=False)
        self.assertEqual([r["id"] for r in self.recall(ids=[key,other])["items"]],[other])
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,self.route)
        self.assertFalse(self.grant.local_recall_allowed())

class RemoteConsent(TestCase):
    def fixture(self,channel="Studio call"):
        from studio import org_store,organization,org_arrivals,org_arrival_mail
        from tests.test_agent_live import Live
        f=setup_fixture(self,Live())
        f.agent.memory(enabled=True)
        if channel=="Meet":
            self.assertTrue(agent_arrival.voice(f.agent,f.f.send,enabled=True,worker=True,meet=True)["enabled"])
        grant=f.open(channel)
        f.outside(grant.ticket,state="live",seconds=0)
        if channel=="Meet":
            with f.f.db() as db:
                db.execute("UPDATE org_calls SET channel='Meet' WHERE ticket=%s",(grant.ticket,))
        self.requests=[]
        def send(packet):
            self.requests.append(packet)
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
        self.action,self.room=action,room
        action("group_message",group_id=room,revision=1,body="Group source with remote voice authority.")
        agent_messages.catch_up(f.agent,send)
        self.requests.clear()
        original=agent_call_memory.shared_context_plan
        def after(call,pins):
            plan=original(call,pins)
            # Only a current visit is proved for an actor-local recall.
            has_sources=any(pins) if isinstance(pins,list) else bool(pins)
            if has_sources:
                self.assertTrue(plan[0])
            else:
                self.assertEqual(plan,({},{}))
            self.withdraw_voice(grant,send)
            return plan
        return grant,send,after

    def withdraw_voice(self,grant,send):
        def lost(packet):
            reply=send(packet)
            if packet["action"]=="voice" and packet["data"].get("enabled") is False:
                raise OSError("Synthetic lost acknowledgement")
            return reply
        lost.studio_origin=send.studio_origin
        with self.assertRaises(OSError):
            agent_arrival.voice(grant._agent,lost,enabled=False)
        # The original worker has no acknowledged local withdrawal.
        self.assertTrue(grant.current())

    def initial_recall(self,channel,*,visit_current):
        grant,send,_=self.fixture(channel)
        args=json.dumps(dict(query="Group source",cursor="",open=[]))
        with patch.object(agent_arrival,"https",return_value=send):
            self.assertTrue(grant.observer_current())
            if visit_current:
                grant._agent.memory(enabled=False)
                self.assertFalse(grant.local_recall_allowed())
            else:
                self.withdraw_voice(grant,send)
                self.assertTrue(grant.local_recall_allowed())
            self.assertTrue(grant.current())
            self.assertEqual(grant.observer_current(),visit_current)
            self.requests.clear()
            output=recall_stream(self,grant,args)
        # A denied visit is not the same as a disabled local memory tool.
        # Both have exactly the original initial signed observer check.
        self.assertEqual([p["data"] for p in self.requests],[dict(ticket=grant.ticket,observer=True)])
        self.assertNotIn("Group source with remote voice authority.",str(output))
        expected=[dict(type="response.item.create",item=dict(type="function_call_output",
                  call_id="ask",output="Local memory is not available under the current grant.")),
                  dict(type="response.create")] if visit_current else []
        self.assertEqual(output,expected)

    def test_initial_private_recall_memory_disabled_on_current_visit(self):
        self.initial_recall("Studio call",visit_current=True)

    def test_initial_private_recall_denied_visit_does_not_continue_provider(self):
        self.initial_recall("Studio call",visit_current=False)

    def test_initial_meet_recall_memory_disabled_on_current_visit(self):
        self.initial_recall("Meet",visit_current=True)

    def test_initial_meet_recall_denied_visit_does_not_continue_provider(self):
        self.initial_recall("Meet",visit_current=False)

    def test_lost_remote_voice_withdrawal_after_shared_read_stops_actual_tool_output(self):
        grant,send,after=self.fixture()
        args=json.dumps(dict(query="Group source",cursor="",open=[]))
        with patch.object(agent_arrival,"https",return_value=send):
            self.assertTrue(grant.observer_current())
            with patch.object(agent_call_memory,"shared_context_plan",side_effect=after) as plan:
                output=recall_stream(self,grant,args)
            plan.assert_called_once()
            self.assertFalse(grant.observer_current())
        self.assertEqual(output,[])
        self.assertEqual(sum(p["data"].get("enabled") is False for p in self.requests),1)
        self.assertEqual(sum("sources" in p["data"] for p in self.requests),1)

    def test_current_signed_voice_and_source_deliver_one_recall(self):
        grant,send,_=self.fixture()
        args=json.dumps(dict(query="Group source",cursor="",open=[]))
        with patch.object(agent_arrival,"https",return_value=send):
            item,continuation=recall_stream(self,grant,args)
        self.assertEqual((item["type"],item["item"]["call_id"]),("response.item.create","ask"))
        self.assertIn("Group source with remote voice authority.",item["item"]["output"])
        self.assertEqual(continuation,{"type":"response.create"})
        self.assertEqual([set(p["data"]) for p in self.requests],
                         [{"ticket","observer"},{"ticket","observer","sources"}])
        self.assertEqual(self.requests[1]["data"]["sources"],dict(events=[],authored=[],native=[]))
        for packet in self.requests:
            self.assertTrue(agent_arrival.host_probe(packet["action"],packet["data"]))
            self.assertEqual(packet["data"]["ticket"],grant.ticket)
        self.assertEqual(self.requests[0]["serial"],self.requests[1]["serial"])
        self.assertNotEqual(self.requests[0]["nonce"],self.requests[1]["nonce"])

    def test_meet_current_signed_voice_and_source_deliver_privately(self):
        grant,send,_=self.fixture("Meet")
        args=json.dumps(dict(query="Group source",cursor="",open=[]))
        with patch.object(agent_arrival,"https",return_value=send):
            item,continuation=recall_stream(self,grant,args)
        self.assertIn("Group source with remote voice authority.",item["item"]["output"])
        self.assertEqual(continuation,{"type":"response.create"})
        self.assertEqual([set(p["data"]) for p in self.requests],
                         [{"ticket","observer"},{"ticket","observer","sources"}])
        self.assertEqual(self.requests[1]["data"]["sources"],dict(events=[],authored=[],native=[]))
        for p in self.requests:
            self.assertTrue(agent_arrival.host_probe(p["action"],p["data"]))
            self.assertEqual(p["data"]["ticket"],grant.ticket)
            self.assertNotIn("Group source",str(p))

    def test_recent_meet_history_pages_keep_dm_and_group_audiences(self):
        grant,send,_=self.fixture("Meet")
        for i in range(8):
            if i%2:
                self.action("message",member_id="coordinator",body=f"Private update {i}.")
            else:
                self.action("group_message",group_id=self.room,revision=1,body=f"Workshop update {i}.")
        self.assertEqual(agent_messages.catch_up(grant._agent,send),"caught_up")
        self.requests.clear()

        def recent(cursor=""):
            args=json.dumps(dict(query="",cursor=cursor,open=[]))
            with patch.object(agent_arrival,"https",return_value=send):
                item,continuation=recall_stream(self,grant,args)
            self.assertEqual(continuation,{"type":"response.create"})
            return json.loads(item["item"]["output"])

        first=recent()
        second=recent(first["cursor"])
        rows=first["items"]+second["items"]
        self.assertEqual(len(first["items"]),6)
        self.assertEqual(len({row["id"] for row in rows}),len(rows))
        for i,row in zip(reversed(range(8)),rows[:8],strict=True):
            self.assertEqual(row["source"],"studio_chat")
            self.assertEqual(row["audience"],"direct" if i%2 else "group")
            self.assertEqual(row["direction"],"incoming")
            self.assertIn(f"update {i}.",row["text"])
        self.assertEqual([row["at"] for row in rows],sorted((row["at"] for row in rows),reverse=True))
        self.assertEqual(recent(),first)
        self.assertNotIn("Private update",str(self.requests))
        self.assertNotIn("Workshop update",str(self.requests))

    def test_meet_lost_remote_withdrawal_during_signed_read_never_delivers(self):
        grant,send,after=self.fixture("Meet")
        args=json.dumps(dict(query="Group source",cursor="",open=[]))
        with patch.object(agent_arrival,"https",return_value=send):
            self.assertTrue(grant.observer_current())
            with patch.object(agent_call_memory,"shared_context_plan",side_effect=after) as plan:
                output=recall_stream(self,grant,args)
            plan.assert_called_once()
            self.assertFalse(grant.observer_current())
        self.assertEqual(output,[])

    def test_private_withdrawal_after_final_executor_result_does_not_append(self):
        self.native_admission("Studio call")

    def test_meet_withdrawal_after_final_executor_result_does_not_append(self):
        self.native_admission("Meet")

    def native_admission(self,channel):
        grant,send,_=self.fixture(channel)
        agent=grant._agent
        with agent.store() as db:
            original=next(row for row in attention.observations(db,agent,["studio_chat"])
                          if row["body"].get("text")=="Group source with remote voice authority.")
        frames=[]
        async def append(event):
            frames.append(event["content"])
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=append),None,{"local_recall"},"fixture")
        execute=asyncio.to_thread
        withdrawn=[]
        async def after_current(fn,*args,**kwargs):
            proven=fresh.called
            before=current.call_count
            result=await execute(fn,*args,**kwargs)
            # Withdraw after the queued call check following the signed
            # source proof, before the result reaches the sending coroutine.
            if proven and current.call_count>before and not withdrawn:
                self.assertTrue(result)
                agent.consume_observations([original["id"]],retain=False)
                withdrawn.append(len(self.requests))
            return result
        with patch.object(agent_arrival,"https",return_value=send):
            with (patch.object(type(grant),"context_fresh",wraps=grant.context_fresh) as fresh,
                  patch.object(relay,"_current",wraps=relay._current) as current,
                  patch.object(asyncio,"to_thread",after_current)):
                asyncio.run(relay.refresh_context())
            self.assertEqual(withdrawn,[len(self.requests)])
            self.assertFalse(grant.context_access({"studio_chat"},pins={original["id"]:original["body_stamp"]}))
            from studio import agent_context
            # Status is independently authorized private context; the
            # withdrawn source and all its frames must still be absent.
            status=agent_context.activity_change(grant.self_status())
            self.assertTrue(status)
            self.assertEqual("".join(frames),status)
            self.assertEqual(relay.context_seen,{})
            # The refusal cannot poison a new independent observation.
            self.action("message",member_id="coordinator",body="The new date is Thursday.")
            asyncio.run(relay.refresh_context())
            asyncio.run(relay.refresh_context())
            self.assertEqual("".join(frames).count("The new date is Thursday."),1)
            self.assertNotIn(original["body"]["text"],"".join(frames))

    def test_meet_resumes_the_dm_after_group_withdrawal_and_new_input(self):
        self.interrupted_dm(replace_dm=False)

    def test_meet_drops_the_remaining_dm_when_its_replacement_arrives(self):
        self.interrupted_dm(replace_dm=True)

    def interrupted_dm(self,*,replace_dm):
        grant,send,_=self.fixture("Meet")
        direct="Start of the review. "+("日期🙂"*45)+" End of the review."
        newer="Next meeting on Friday."
        event=self.action("message",member_id="coordinator",body=direct)["event_id"]
        frames=[]
        async def append(event):
            self.assertEqual(event["type"],"session.thinking.append")
            frames.append(event["content"])
        async def room(_):
            self.fail("A private observation reached the room")
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=append),room,{"local_recall"},"fixture")

        def lost(request):
            reply=send(request)
            if (request["action"]=="voice" and "sources" in request["data"]
                    and "Start of the review." in "".join(frames)):
                raise OSError("Lost the proof for the next part of the DM")
            return reply
        lost.studio_origin=send.studio_origin
        with patch.object(agent_arrival,"https",return_value=lost):
            asyncio.run(relay.refresh_context())
        prefix="".join(frames)
        group="Group source with remote voice authority."
        self.assertIn(group,prefix)
        self.assertIn("Start of the review.",prefix)
        self.assertNotIn("End of the review.",prefix)
        group_id,direct_id=relay.context_seen
        if replace_dm:
            self.action("message",member_id="coordinator",body=newer,supersedes=event)
        else:
            self.action("remove_group",members=["coordinator"],group_id=self.room,revision=1)
            self.action("message",member_id="coordinator",body=newer)
        with patch.object(agent_arrival,"https",return_value=send):
            asyncio.run(relay.refresh_context())
            delivered="".join(frames)
            asyncio.run(relay.refresh_context())
        self.assertEqual(delivered,"".join(frames))
        self.assertEqual(relay.context_seen[direct_id if replace_dm else group_id],"withdrawn")
        for token in (group,"Start of the review.",newer):
            self.assertEqual(delivered.count(token),1)
        if replace_dm:
            self.assertNotIn("日期",delivered[len(prefix):])
            self.assertNotIn("End of the review.",delivered)
        else:
            self.assertEqual(delivered.count(direct),1)
            self.assertLess(delivered.index(direct),delivered.index(newer))

    def test_meet_receives_a_labelled_burst_from_the_existing_wake_without_lookup(self):
        from studio import agent_context,agent_stream
        from tests.test_meet_local_recall import packet
        grant,send,_=self.fixture("Meet")
        _,names=agent_live_sdk._profile(grant,packet(),True)
        async def run():
            wake=asyncio.Event()
            refreshed=asyncio.Event()
            frames=[]
            async def append(event):
                self.assertEqual(event["type"],"session.thinking.append")
                frames.append(event["content"])
            async def room(_):
                self.fail("A private observation reached the room")
            relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=append),room,names,"fixture")
            refresh=relay.refresh_context
            async def completed():
                await refresh()
                refreshed.set()
            # Observe completion only. The real watchdog and signed worker do
            # the selection and delivery, with the interval wake out of reach.
            relay.refresh_context=completed
            with patch.object(agent_stream,"context_changed",return_value=wake), \
                 patch.object(agent_live_sdk,"_CONTEXT_INTERVAL",3600):
                watching=asyncio.create_task(relay.authorized())
                try:
                    await asyncio.wait_for(refreshed.wait(),8)
                    self.assertIn("Group source with remote voice authority.","".join(frames))
                    frames.clear()
                    # One group update followed by a burst of DMs. A global
                    # last-six list would lose the group before the next turn.
                    self.action("group_message",group_id=self.room,revision=1,body="Move the review to Tuesday.")
                    for i in range(11):
                        self.action("message",member_id="coordinator",body=f"Agenda update {i}.")
                    refreshed.clear()
                    wake.set()
                    await asyncio.wait_for(refreshed.wait(),8)
                    delivered="".join(frames)
                    self.assertIn(agent_context.HISTORY_HINT,delivered)
                    rows=json.loads(delivered[delivered.index("[{"):])
                    self.assertEqual(rows[0]["text"],"Move the review to Tuesday.")
                    self.assertEqual(rows[0]["audience"],"group")
                    self.assertEqual(rows[-1]["text"],"Agenda update 10.")
                    self.assertEqual(rows[-1]["audience"],"direct")
                    self.assertLessEqual(len(agent_store.encode(rows).encode()),3600)
                    self.assertEqual(len({row["id"] for row in rows}),len(rows))
                    self.assertNotIn("Group source with remote voice authority.",delivered)
                    self.assertNotIn("Agenda update",str(self.requests))
                finally:
                    watching.cancel()
                    await asyncio.gather(watching,return_exceptions=True)
        with patch.object(agent_arrival,"https",return_value=send):
            asyncio.run(run())

    def test_meet_native_current_working_memory(self):
        self.meet_working_memory(renderer=False)

    def test_meet_renderer_current_working_memory(self):
        self.meet_working_memory(renderer=True)

    def meet_working_memory(self,*,renderer):
        from tests.test_meet_local_recall import packet
        grant,send,_=self.fixture("Meet")
        opening,names=agent_live_sdk._profile(grant,packet(),True)
        self.assertIn("local_recall",names)
        self.assertEqual(opening["input"],[])
        group="Group source with remote voice authority."
        direct="Move the launch review to Thursday."
        amended="Move the launch review to Friday."
        room,frames=[],[]
        async def publish(event):
            room.append(event)
        async def append(event):
            self.assertEqual(event["type"],"session.thinking.append")
            frames.append(event["content"])
        live=SimpleNamespace(send=append,private_input_context=None)
        # As in the renderer withdrawal case, change only the provider-facing
        # adapter. The actual worker grant owns every signed read and proof.
        endpoint=grant
        if renderer:
            endpoint=SimpleNamespace(media=True,context=grant.context,api_key=grant.api_key,
                current=grant.current,observer_current=grant.observer_current,
                context_access=grant.context_access,live_context=grant.live_context,
                source_snapshot=grant.source_snapshot,_agent=grant._agent,_cfg=grant._cfg)
        relay=agent_live_sdk._Relay(endpoint,live,publish,names,"fixture")

        def read():
            if renderer:
                self.assertEqual(frames,[])
                _,_,admit=live.private_input_context("",set())
                text,tools=admit()
                self.assertFalse(tools)
            else:
                text="".join(frames)
                frames.clear()
            return json.loads(text[text.index("[{"):]) if text else []

        def message(rows,text,audience):
            row,=[r for r in rows if r.get("text")==text]
            self.assertEqual((row["source"],row["direction"],row["audience"]),
                             ("studio_chat","incoming",audience))
            return row["id"]

        async def run():
            await relay.prime_context()
            await relay._opening_context
            initial=read()
            group_key=message(initial,group,"group")
            await relay.refresh_context()
            self.assertEqual(read(),initial if renderer else [])
            event=self.action("message",member_id="coordinator",body=direct)["event_id"]

            # Lose an actual signed observation receipt before the new DM
            # is admitted. A later ordinary refresh must recover the DM.
            def lost(request):
                reply=send(request)
                if request["action"]=="voice" and request["data"].get("observer"):
                    raise OSError("Synthetic lost visit proof")
                return reply
            lost.studio_origin=send.studio_origin
            with patch.object(agent_arrival,"https",return_value=lost):
                await relay.refresh_context()
            self.assertNotIn(direct,str(read()))
            await relay.refresh_context()
            updated=read()
            dm_key=message(updated,direct,"direct")
            if renderer:
                self.assertEqual(message(updated,group,"group"),group_key)
            else:
                self.assertNotIn(group,str(updated))
            await relay.refresh_context()
            self.assertEqual(read(),updated if renderer else [])

            self.action("message",member_id="coordinator",body=amended,supersedes=event)
            if renderer:
                self.assertNotIn(direct,str(read()))
            await relay.refresh_context()
            changed=read()
            self.assertNotIn(direct,str(changed))
            self.assertNotEqual(message(changed,amended,"direct"),dm_key)
            if not renderer:
                self.assertTrue(any(dm_key in row.get("unavailable",[]) for row in changed))
            self.assertEqual(room,[])

        with patch.object(agent_arrival,"https",return_value=send):
            asyncio.run(run())
        proofs=[p for p in self.requests if p["action"]=="voice" and "sources" in p["data"]]
        self.assertTrue(proofs)
        self.assertTrue(all(p["data"]["ticket"]==grant.ticket for p in proofs))
        for text in (group,direct,amended):
            self.assertNotIn(text,str((opening,room,self.requests)))

    def test_eof_during_signed_source_read_never_delivers_late_recall(self):
        self.close_during_read(local=False)

    def test_local_close_during_signed_source_read_sends_only_close(self):
        self.close_during_read(local=True)

    def close_during_read(self, *, local):
        grant,send,_=self.fixture()
        entered,release,returned=Event(),Event(),Event()
        output=[]
        expected=[{"type":"session.close"}] if local else []
        closing=asyncio.Event()
        def hold(packet):
            reply=send(packet)
            if "sources" in packet["data"]:
                entered.set()
                self.assertTrue(release.wait(5), "Output did not stop during source read")
                self.assertEqual(output,expected)
                returned.set()
            return reply
        hold.studio_origin=send.studio_origin
        class Socket:
            async def send(self,packet):
                output.append(packet)
                if packet["type"]=="session.close":
                    closing.set()
                    release.set()
            async def __aiter__(self):
                yield request(json.dumps(dict(query="Group source",cursor="",open=[])))
                if not await asyncio.to_thread(entered.wait,3):
                    raise TimeoutError("No signed source read")
                if local:
                    # The peer stays connected until it receives our close.
                    await asyncio.wait_for(closing.wait(),3)
                # Disconnect without a terminal while the authorized read is blocked.
        async def run():
            # Passive EOF retires output without sending a close. Release the
            # blocked source only once the relay has observed the disconnect.
            worker=object() if local else SimpleNamespace(stop_output=release.set)
            relay=agent_live_sdk._Relay(grant,Socket(),None,{"local_recall"},"fixture",worker=worker)
            reader=asyncio.create_task(relay.outgoing())
            try:
                if local:
                    self.assertTrue(await asyncio.to_thread(entered.wait,3))
                    relay._request_close()
                with self.assertRaisesRegex(RuntimeError,"Missing Live receipt"):
                    await reader
                self.assertFalse(relay.closed)
                self.assertTrue(returned.is_set(), "Reader left the source check running")
            finally:
                release.set()
                reader.cancel()
                await asyncio.gather(reader,return_exceptions=True)
        with patch.object(agent_arrival,"https",return_value=hold):
            asyncio.run(run())
        self.assertEqual(output,expected)
        self.assertEqual([set(p["data"]) for p in self.requests],
                         [{"ticket","observer"},{"ticket","observer","sources"}])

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
