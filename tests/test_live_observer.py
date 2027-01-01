"""Signed voice reads against a local SQLite worker and a synthetic workspace."""
import asyncio
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_hiring, agent_inference, agent_live, agent_live_sdk
from studio import agent_model_pool, client_live, client_stream
from studio.agent import Agent
from studio.agent_store import digest
from tests.test_live_worker_shutdown import terminal


class EndedObserver(IsolatedAsyncioTestCase):
    def setUp(self):
        cfg=agent_hiring.Settings("test","https://studio.invalid:443",1,voice=True,live_route="openai:test-chat",voice_socket=True)
        pool=json.dumps({"fixture":dict(provider="openai",accounts=["FIXTURE_PROJECT"])})
        agent=self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent.sqlite","Lena River")
        self.enterContext(patch.dict(os.environ,clear=True,AGENT_MODEL_POOLS=pool,FIXTURE_PROJECT="synthetic-project"))
        self.workspace=wire.Ed25519PrivateKey.generate()
        with agent.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=10,id=1,
                          state='placed',member='coordinator'""",(wire._public(self.workspace),"f"*32,cfg.origin))
            agent_inference.grant(db,agent.actor,route=cfg.live_route,key_env=agent_model_pool.reference("fixture"),
                                  private=True,input_rate=2,output_rate=4,provider_managed=True,efforts=["low"])
            seat=agent_live._seat(db,agent)
            del seat["origin"]
        agent.memory(enabled=True,profile="Private call context")
        record=dict(seat,channel="Studio call",ticket="t"*32,expires=int(time.time())+300,
                    nonce="a"*64,content=digest({}))
        # Only the hosted parent-slot lookup is replaced. Keep the local
        # grant, provider dispatch ledger, signing and consent checks real.
        with patch.object(agent_hiring,"_parent"):
            self.grant=agent_live.reserve(SimpleNamespace(slot=lambda name:agent.path),cfg,record,
                                          binding=(cfg.parent,client_stream.snapshot(agent)))
        self.grant.dispatch()
        self.grant.settle({"session_id":"s1"},final=False)
        self.grant.begin_observer("s1")
        self.grant.remember_captions("s1",[
            dict(type="session.input_transcript.delta",event_id="in",start_ms=1,end_ms=2,delta="Question"),
            dict(type=client_live.OUTPUT_DRAFT,event_id="out",start_ms=2,end_ms=3,delta="Answer")])
        self.requests=[]
        self.enabled=True
        self.revision=1
        self.send=partial(self.exchange)
        self.send.studio_origin=cfg.origin
        self.enterContext(patch.object(wire,"https",return_value=self.send))

    def exchange(self,request):
        self.requests.append(request)
        data=request["data"]
        if data.get("observer"):
            result=dict(state="ended",seconds=7,final=True,authorized=self.enabled and self.revision==1)
        else:
            if "enabled" in data:
                self.enabled=data["enabled"]
                self.revision+=1
            result=dict(state="enabled" if self.enabled else "off",enabled=self.enabled,
                        scope="synthetic",available=True,revision=self.revision)
        reply=wire._signed(self.workspace,b"reply",dict(request=digest(request),id=1,state="placed",
                                                       member="coordinator",result=result))
        if data.get("observer"):
            self.interleave(reply)
        return reply

    async def finish(self,interleave,serials,*,closed,revoked=False):
        self.interleave=interleave
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        await relay.terminal(terminal(7))
        await relay.finish_observer()
        self.assert_finished(serials,closed=closed,revoked=revoked)

    def assert_finished(self,serials,*,closed,revoked=False):
        # Assert outside the optional read, whose failures are deliberately suppressed.
        self.assertEqual([p["serial"] for p in self.requests],serials)
        self.assertEqual(len({p["nonce"] for p in self.requests}),len(serials))
        for request in self.requests:
            wire._verify(self.grant._record["public_key"],b"request",request)
            self.assertEqual(request["action"],"voice")
            if request["data"].get("observer"):
                self.assertEqual(request["data"],dict(ticket=self.grant.ticket,observer=True))
        with Agent(self.agent.path).store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,seconds,final FROM agent_live_calls").fetchone()),("ended",7,1))
            self.assertEqual([r[0] for r in db.execute("SELECT dispatches FROM agent_model_runs")],[1])
            state="closed" if closed else "unknown"
            self.assertEqual(tuple(db.execute("SELECT ticket,session,state FROM agent_direct_observers").fetchone()),
                             (self.grant.ticket,digest("s1"),state))
            self.assertEqual(agent_live._revoked(db,db.execute("SELECT * FROM agent_live_calls").fetchone()),revoked)
            rows=db.execute("SELECT role,body FROM agent_private_captions ORDER BY rowid")
            self.assertEqual(list(map(tuple,rows)),[("user","Question"),("draft","Answer")])

    async def test_own_activity_distinguishes_current_open_receipt_from_work_and_settlement(self):
        from studio import agent_context,agent_local,agent_models,agent_notepad,agent_recall
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only.")))
        route="llama:synthetic-ordinary"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=5,payer="ordinary")
            agent_notepad.write(db,self.agent.actor,dict(text="Healthy separate working note."),now=agent_local.now())
        self.agent.prefer(route)
        def current(now=None):
            with self.agent.store() as db:
                return agent_context.self_status(db,self.agent.actor,now if now is not None else agent_local.now())
        def receipt(channel): return dict(channel=channel,state="open")
        self.assertTrue(self.grant.current())
        self.assertEqual(current(),dict(source="actor_local_activity",status="idle",
                                        local_live_session=receipt("Studio call")))
        self.assertNotIn("local_live_session",current(self.grant._record["expires"]))
        with self.agent.store() as db:
            self.assertIsNone(agent_context.self_status(db,"another-actor",agent_local.now()))
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1")
        def status(instructions):
            return json.JSONDecoder().raw_decode(instructions.split("Current own local activity: ",1)[1])[0]
        _,_,admit=relay._renderer_context("",set())
        rendered,_=admit()
        self.assertEqual(status(rendered)["local_live_session"],receipt("Studio call"))
        seen=[]
        def fake(model,prompt,**kwargs):
            view=status(kwargs["instructions"])
            self.assertEqual(view["status"],"working")
            self.assertNotIn(self.grant.ticket,kwargs["instructions"])
            self.assertNotIn(self.grant.api_key,kwargs["instructions"])
            seen.append(view.get("local_live_session"))
            return agent_models.NativeTurn("I considered the separate work."),(30,8)
        with patch.object(agent_models,"complete",side_effect=fake) as model:
            for i in range(2):
                goal=self.agent.goal("Consider a separate local task.")
                self.assertEqual(self.agent.run(goal=goal,route=route)["state"],"completed")
                if not i:
                    self.assertTrue(self.grant.current())
                    self.grant.settle({"seconds":1},final=True)
                    self.grant.end_observer("s1",closed=True)
                    self.assertNotIn("local_live_session",current())
            self.assertEqual(model.call_count,2)
        self.assertEqual(seen,[receipt("Studio call"),None])
        cfg=self.grant._cfg
        record=dict(self.grant._record,channel="Meet",ticket="n"*32,nonce="b"*64,
                    expires=agent_local.now()+300)
        with patch.object(agent_hiring,"_parent"):
            second=agent_live.reserve(SimpleNamespace(slot=lambda name:self.agent.path),cfg,record)
        self.assertNotIn("local_live_session",current())  # ready, not a session
        second.dispatch()
        self.assertNotIn("local_live_session",current())  # unknown, not a receipt
        second.settle({"session_id":"s2"},final=False)
        self.assertTrue(second.current())
        self.assertEqual(current()["local_live_session"],receipt("Meet"))
        sibling=self.agent.goal("Healthy independent active objective.")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                ("synthetic-sibling-lease",agent_local.now()+300,sibling))
        view=current()
        self.assertEqual(view["status"],"working")
        self.assertEqual(view["active_objectives"],[dict(text="Healthy independent active objective.")])
        self.assertEqual(view["local_live_session"],receipt("Meet"))
        wire.voice(self.agent,self.send,enabled=False)
        self.assertFalse(second.current())
        self.assertNotIn("local_live_session",current())
        self.assertEqual(current()["active_objectives"],view["active_objectives"])
        with self.agent.store() as db:
            row,=agent_recall.model_page(db,self.agent,dict(query="",cursor="",open=[agent_notepad.ID]))["items"]
            self.assertEqual(row["text"],"Healthy separate working note.")

    async def test_own_open_session_cannot_survive_changed_local_model_grant(self):
        from studio import agent_context,agent_local
        route=self.grant._cfg.live_route
        def current():
            with self.agent.store() as db:
                return agent_context.self_status(db,self.agent.actor,agent_local.now())
        self.assertTrue(self.grant.current())
        self.assertEqual(current()["local_live_session"],dict(channel="Studio call",state="open"))
        with self.agent.store(write=True) as db:
            row=db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?",(self.agent.actor,route)).fetchone()
            agent_inference.revoke(db,self.agent.actor,route)
        self.assertFalse(self.grant.current())
        self.assertNotIn("local_live_session",current())
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,key_env=row["key_env"],private=True,
                input_rate=2,output_rate=4,provider_managed=True,efforts=["low"])
        self.assertFalse(self.grant.current())
        self.assertNotIn("local_live_session",current())
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_live_calls").fetchone()[0],"open")

    async def test_known_open_session_lookup_stays_bounded_by_current_receipts(self):
        from studio import agent_local
        now=agent_local.now()
        expires=self.grant._record["expires"]
        with self.agent.store(write=True) as db:
            call=dict(db.execute("SELECT * FROM agent_live_calls").fetchone())
            run=dict(db.execute("SELECT * FROM agent_model_runs").fetchone())
            results={}
            def measured(at):
                count=0
                def step():
                    nonlocal count
                    count+=1
                    return 0
                db.set_progress_handler(step,1)
                try:
                    value=agent_live.known_open_session(db,self.agent.actor,at)
                finally:
                    db.set_progress_handler(None,0)
                return value,count
            for analyzed in (False,True):
                rows=[]
                previous=0
                for density in (10,100,1000):
                    writes=0
                    def write_step():
                        nonlocal writes
                        writes+=1
                        return 0
                    db.set_progress_handler(write_step,1)
                    try:
                        for i in range(previous,density):
                            ident=f"settled-fixture-{i}"
                            closed=dict(call,ticket=ident,request=ident,session=ident,
                                        state="ended",seconds=1,final=1,ended=now)
                            recorded=dict(run,request_id=ident,usage_ref=ident,state="completed",ended=now)
                            db.execute(f"INSERT INTO agent_live_calls({','.join(closed)}) VALUES({','.join('?' for _ in closed)})",tuple(closed.values()))
                            db.execute(f"INSERT INTO agent_model_runs({','.join(recorded)}) VALUES({','.join('?' for _ in recorded)})",tuple(recorded.values()))
                    finally:
                        db.set_progress_handler(None,0)
                    if analyzed:
                        db.execute("ANALYZE")
                    current,current_ops=measured(now)
                    expired,expired_ops=measured(expires)
                    self.assertEqual(current,dict(channel="Studio call",state="open"))
                    self.assertIsNone(expired)
                    rows.append((density,current_ops,expired_ops,writes//(density-previous)))
                    previous=density
                results["analyzed" if analyzed else "fresh"]=rows
                db.execute("DELETE FROM agent_live_calls WHERE ticket LIKE 'settled-fixture-%'")
                db.execute("DELETE FROM agent_model_runs WHERE request_id LIKE 'settled-fixture-%'")
            print("LOCAL_OPEN_RECEIPT_VM",json.dumps(results),flush=True)
            for rows in results.values():
                for _,current_ops,expired_ops,_ in rows[1:]:
                    self.assertLessEqual(current_ops,rows[0][1]+500)
                    self.assertLessEqual(expired_ops,rows[0][2]+500)

    async def test_base_package_can_reopen_store_with_open_and_settled_live_receipts(self):
        from tests.test_agent_base_context import base_actor_run
        # A previous SDK-enabled actor can keep the local receipt while its
        # ordinary base package is opened without the optional signing SDK.
        self.grant.settle({"seconds":1},final=True)
        self.grant.end_observer("s1",closed=True)
        self.agent.memory(enabled=False)
        cfg=self.grant._cfg
        record=dict(self.grant._record,ticket="n"*32,nonce="b"*64,
                    expires=int(time.time())+300)
        with patch.object(agent_hiring,"_parent"):
            call=agent_live.reserve(SimpleNamespace(slot=lambda name:self.agent.path),cfg,record,
                                    binding=(cfg.parent,client_stream.snapshot(self.agent)))
        call.dispatch()
        call.settle({"session_id":"s2"},final=False)
        self.assertTrue(call.current())
        for state in ("open","ended"):
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT state FROM agent_live_calls WHERE ticket=?",(call.ticket,)).fetchone()[0],state)
            result=base_actor_run(self.agent.path)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn("BASE_ONLY_STATUS",result.stdout)
            if state=="open":
                self.assertTrue(call.current())
                call.settle({"seconds":1},final=True)

    async def test_queued_voice_keeps_its_place_when_the_caption_writer_runs_later(self):
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        events=[dict(type="session.input_transcript.delta",event_id=f"piece-{i}",start_ms=i,
                     end_ms=i+1,delta=f"Early words {i}") for i in range(12)]
        for event in events:
            await relay._caption(event)
        self.agent.remember("Later note")
        relay.captions.put_nowait(None)
        await relay._remember()

        def positions():
            with self.agent.store() as db:
                note=db.execute("SELECT position FROM memories WHERE text='Later note'").fetchone()[0]
                order=[tuple(row) for row in db.execute("""SELECT event,position FROM agent_private_captions
                                  WHERE event LIKE 'piece-%' ORDER BY position""")]
            return order,note

        order,note=positions()
        self.assertEqual([key for key,_ in order],[e["event_id"] for e in events])
        self.assertLess(order[-1][1],note)
        for i in (9,1,11):
            await relay._caption(events[i])
        relay.captions.put_nowait(None)
        await relay._remember()
        self.assertEqual(positions(),(order,note))

    async def test_ordinary(self):
        await self.finish(lambda reply:None,[10],closed=True)

    async def cancel_ended_check(self,*,withdraw):
        entered,release=Event(),Event()
        def hold(reply):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Signed response not released")
        self.interleave=hold
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        await relay.terminal(terminal(7))
        task=asyncio.create_task(relay.finish_observer())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,3))
            task.cancel()  # Hangup followed by a second stream shutdown.
            await asyncio.sleep(0)
            task.cancel()
            if withdraw:
                self.agent.pause()
                self.agent.resume()
            await asyncio.wait([task],timeout=.1)
            self.assertFalse(task.done())
        finally:
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task,3)
        self.assert_finished([10],closed=not withdraw)

    async def test_cancellation_joins_the_signed_ended_check(self):
        await self.cancel_ended_check(withdraw=False)

    async def test_cancelled_ended_check_still_honors_withdrawal(self):
        await self.cancel_ended_check(withdraw=True)

    async def test_simultaneous_status_read(self):
        entered,release=Event(),Event()
        def hold(reply):
            if len(self.requests)==1:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("Signed response not released")
        observer=asyncio.create_task(self.finish(hold,[10,10],closed=True))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,3))
            status=await asyncio.to_thread(wire.voice,self.agent,self.send)
            self.assertTrue(status["enabled"])
        finally:
            release.set()
            await observer

    async def test_continuous_supersession_stops_after_three_reads(self):
        # A lost work poll allocates a new serial. Status reads leave it alone.
        await self.finish(lambda reply:wire._request(self.agent,"poll",{},""),[10,11,12],closed=False)

    async def test_withdrawal_and_renewal_never_rearm_the_ticket(self):
        def renew(reply):
            wire.voice(self.agent,self.send,enabled=False)
            wire.voice(self.agent,self.send,enabled=True)
        await self.finish(renew,[10,10,11,11,12],closed=False,revoked=True)
        self.assertTrue(self.enabled)
        self.assertEqual(self.revision,3)

    async def test_lost_withdrawal_ack_requires_a_fresh_decision(self):
        def lose(request):
            result=self.exchange(request)
            if request["data"].get("enabled") is False:
                raise OSError("Lost withdrawal acknowledgment")
            return result
        lose.studio_origin=self.send.studio_origin
        def withdraw(reply):
            if len(self.requests)==1:
                try:
                    wire.voice(self.agent,lose,enabled=False)
                except OSError:
                    pass
        await self.finish(withdraw,[10,10,11,11],closed=False)
        self.assertFalse(self.enabled)

    async def test_pause_and_resume_while_authorized_reply_is_in_flight(self):
        def resume(reply):
            self.agent.pause()
            self.agent.resume()
        await self.finish(resume,[10],closed=False)

    async def test_lost_response_only_repeats_the_observer(self):
        def lose(reply):
            if len(self.requests)==1:
                raise OSError("Lost observer response")
        await self.finish(lose,[10,10],closed=True)

    async def test_failed_local_read_does_not_authorize_a_retry(self):
        from studio.agent_store import StoreError
        with patch.object(agent_live.Grant,"_check",side_effect=StoreError("Unavailable local snapshot")) as check:
            await self.finish(lambda reply:None,[],closed=False)
        check.assert_called_once()

    async def test_invalid_signature_is_final(self):
        def corrupt(reply):
            reply["signature"]="0"*128
        await self.finish(corrupt,[10],closed=False)

    async def test_expired_unsettled_call_cannot_acquire_another_serial(self):
        cfg=self.grant._cfg
        expires=self.grant._record["expires"]
        actor=self.grant._agent
        with patch.object(agent_live.time,"time",return_value=expires):
            with self.assertRaises(ValueError):
                wire._request(actor,"poll",{},"",cfg.origin)
        now=expires+agent_live._GRACE+1
        record=dict(self.grant._record,ticket="n"*32,nonce="b"*64,expires=now+300)
        with patch.object(agent_live.time,"time",return_value=now):
            with patch.object(agent_hiring,"_parent"):
                second=agent_live.reserve(SimpleNamespace(slot=lambda name:self.agent.path),cfg,record,
                                          binding=(cfg.parent,client_stream.snapshot(self.agent)))
            second.dispatch()
            second.settle({"session_id":"s2"},final=False)
            with self.assertRaises(ValueError):
                wire._request(actor,"poll",{},"",cfg.origin)
            self.assertTrue(second.live_tool("studio_status","two",'{"refresh_servers":false}')["enabled"])
            self.assertTrue(wire.voice(self.agent,self.send)["enabled"])
        with self.agent.store() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT state FROM agent_live_calls ORDER BY rowid")],
                             ["open","open"])
            self.assertEqual(wire._link(db)["serial"],11)
        self.assertEqual([p["serial"] for p in self.requests],[11,11])
        self.assertEqual(self.requests[0]["data"]["ticket"],second.ticket)

    async def test_withheld_discovery_requires_a_new_authorized_read(self):
        from studio import agent_apps
        self.agent.continuation(dict(route=self.grant._cfg.live_route,effort="low",steps=5,
                                     budget_micros=100000,studio_actions=["apps"]))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        native=self.grant.native_reader()
        client=self.enterContext(patch.object(agent_apps,"Client")).return_value
        def page(name):
            return dict(items=[dict(id=name,revision=1,name=name,description=name,
                                    native=True,enabled=True,permissions=dict(invoke=True))])
        client.catalog.side_effect=[page("withdrawn"),page("current")]
        arrived,release=Event(),Event()
        def snapshot(*args):
            arrived.set()
            self.assertTrue(release.wait(3))
            return {},set()
        native.snapshot=snapshot
        events=[]
        async def send(event):
            events.append(event)
        live=SimpleNamespace(send=send,tool_current=lambda call:call!="first" or not arrived.is_set())
        relay=agent_live_sdk._Relay(self.grant,live,None,{"studio_native"},"s1",worker=object(),native=native)
        async def ask(key):
            await relay._native_read(dict(call_id=key,arguments='{"choice":"catalog","arguments":""}'))
        first=asyncio.create_task(ask("first"))
        try:
            self.assertTrue(await asyncio.to_thread(arrived.wait,2))
        finally:
            release.set()
            await first
        self.assertFalse(events)
        self.assertEqual(client.catalog.call_count,1)
        await ask("second")
        self.assertEqual([e["type"] for e in events],["response.item.create","response.create"])
        reply=json.loads(events[0]["item"]["output"])
        self.assertEqual(reply["state"],"read")
        self.assertEqual(reply["observations"][0]["result"]["items"][0]["name"],"current")
        self.assertNotIn("withdrawn",str(reply))
        self.assertEqual([r["call_id"] for r in native.records],["first","second"])
        self.assertEqual(set(native.selected_results({"first","second"})),{"second"})
        self.assertFalse(native._menu())  # Both allowed reads were used.
        self.assertEqual(client.catalog.call_count,2)

    async def test_catalog_cannot_supersede_the_next_call_after_hangup(self):
        await self.catalog_hangup()

    async def test_private_redial_while_a_stopped_catalog_is_still_signing(self):
        await self.catalog_hangup("Studio call")

    async def test_meet_redial_while_a_stopped_catalog_is_still_signing(self):
        await self.catalog_hangup("Meet")

    async def catalog_hangup(self,redial=None):
        self.agent.continuation(dict(route=self.grant._cfg.live_route,effort="low",steps=9,
                                     budget_micros=100000,studio_actions=["apps"]))
        entered,release=Event(),Event()
        notified=asyncio.Event()
        allocations,notices,sent=[],[],[]
        finished=Event()
        request=wire._request
        def hold(agent,action,data,*args,**kwargs):
            if action=="apps":
                entered.set()  # Admitted by the relay, before allocating a serial.
                if not release.wait(5):
                    raise TimeoutError("Catalog read not released")
            try:
                packet=request(agent,action,data,*args,**kwargs)
                if action in ("apps","poll") or "tool" in data:
                    allocations.append((action,packet["serial"]))
                return packet
            finally:
                if action=="apps":
                    finished.set()
        self.enterContext(patch.object(wire,"_request",hold))
        def exchange(packet):
            self.requests.append(packet)
            wire._verify(self.grant._record["public_key"],b"request",packet)
            if packet["action"]=="poll":
                result=dict(messages=[])
            elif "tool" in packet["data"]:
                self.assertEqual(packet["data"]["ticket"],second.ticket)
                # The new tool has allocated its serial and awaits a reply.
                release.set()
                if not finished.wait(5):
                    raise TimeoutError("Catalog allocation did not finish")
                result=dict(result="Current status")
            else:
                self.assertEqual(packet["action"],"voice")
                self.assertEqual(packet["data"],dict(ticket=self.grant.ticket,observer=True))
                result=dict(state="ended" if notified.is_set() else "open",authorized=True)
            return wire._signed(self.workspace,b"reply",dict(request=digest(packet),id=1,state="placed",
                                                           member="coordinator",result=result))
        exchange.studio_origin=self.grant._cfg.origin
        self.enterContext(patch.object(wire,"https",return_value=exchange))
        native=self.grant.native_reader()
        self.assertIsNotNone(native)
        class Socket:
            async def __aiter__(inner):
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="studio_native",call_id="read",arguments='{"choice":"catalog","arguments":""}')))
                self.assertTrue(await asyncio.to_thread(entered.wait,2))
                yield SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=3))
                yield terminal(7)
            async def send(inner,event):
                sent.append(event)
        async def notify(event):
            notices.append(event)
            if event["type"]=="session.closed":
                notified.set()
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,{"studio_native"},"s1",worker=object(),native=native)
        async def owner():
            try:
                await relay.outgoing()
            finally:
                await relay.finish_observer()
        task=asyncio.create_task(owner())
        try:
            await asyncio.wait_for(notified.wait(),3)
            self.assertEqual(notices,[dict(type="session.usage.updated",usage=dict(seconds=3)),
                                      dict(type="session.closed",reason="remote_hangup",usage=dict(seconds=7))])
            self.assertTrue(native.stopped.is_set())
            with self.agent.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,seconds,final FROM agent_live_calls").fetchone()),("ended",7,1))
            await asyncio.wait([task],timeout=.15)
            self.assertFalse(task.done())
            if redial:
                cfg=self.grant._cfg
                record=dict(self.grant._record,channel=redial,ticket="n"*32,nonce="b"*64)
                binding=(cfg.parent,client_stream.snapshot(self.agent)) if redial=="Studio call" else None
                with patch.object(agent_hiring,"_parent"):
                    second=agent_live.reserve(SimpleNamespace(slot=lambda name:self.agent.path),cfg,record,binding=binding)
                second.dispatch()
                second.settle({"session_id":"s2"},final=False)
                second.begin_observer("s2")
                reply=await asyncio.to_thread(second.live_tool,"studio_status","two",'{"refresh_servers":false}')
                self.assertEqual(reply,dict(result="Current status"))
        finally:
            release.set()
            await asyncio.wait_for(task,3)
        allocated=[("voice",11)] if redial else []
        self.assertEqual(allocations,allocated)
        with self.agent.store() as db:
            self.assertEqual(wire._link(db)["serial"],10+len(allocated))
        reply=await asyncio.to_thread(wire.call,self.agent,"poll",{},exchange)
        self.assertEqual(reply["result"],dict(messages=[]))
        serial=10+len(allocated)
        self.assertEqual(allocations,[*allocated,("poll",serial+1)])
        self.assertEqual([(r["action"],r["serial"]) for r in self.requests],
                         [("voice",10),*allocated,("voice",serial),("poll",serial+1)])
        self.assertEqual(sent,[])

    def _caption_sibling_key(self):
        key='synthetic-sibling"fixture\\credential'
        pools=json.loads(os.environ["AGENT_MODEL_POOLS"])
        pools["caption-sibling"]=dict(provider="anthropic",accounts=["FIXTURE_CAPTION_SIBLING"])
        self.enterContext(patch.dict(os.environ,AGENT_MODEL_POOLS=json.dumps(pools),FIXTURE_CAPTION_SIBLING=key))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route="anthropic:claude-sonnet-5-5",
                private=True,key_env=agent_model_pool.reference("caption-sibling"),
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
        self.assertIn(key,self.grant.private_keys())
        return key

    def _assert_caption_keys(self, ticket, key, healthy, *, actor=None):
        from studio.client_json import contains_key
        actor=actor or self.agent
        with actor.store() as db:
            rows=[tuple(r) for r in db.execute("""SELECT event,role,body FROM agent_private_captions
                WHERE ticket=? AND event NOT IN ('in','out') ORDER BY event""",(ticket,))]
        leaked=[event for event,role,body in rows if contains_key(body,(key,))]
        items=Agent(actor.path).history("Zircon")["personal"]["items"]
        recalled=[item["id"] for item in items if contains_key(item,(key,))]
        self.assertTrue(all(any(body in json.dumps(item) for item in items) for _,_,body in healthy),items)
        self.assertEqual((leaked,recalled,rows),([],[],sorted(healthy)))

    async def test_current_direct_caption_memory_excludes_sibling_credentials(self):
        key=self._caption_sibling_key()
        escaped=json.dumps(key)[1:-1]
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        records=[("raw",client_live.OUTPUT_DRAFT,"Zircon raw "+key),
                 ("escaped",client_live.OUTPUT_DRAFT,"Zircon escaped "+escaped),
                 ("healthy-output",client_live.OUTPUT_DRAFT,"Zircon healthy output"),
                 ("healthy-input","session.input_transcript.delta","Zircon healthy input")]
        events=[relay._transcript(SimpleNamespace(type=kind,event_id=event,start_ms=3,end_ms=4,delta=body))
                for event,kind,body in records]
        self.grant.remember_captions("s1",events,admitted=True,observed_times=[int(time.time())]*len(events))
        self._assert_caption_keys(self.grant.ticket,key,[("healthy-output","draft","Zircon healthy output"),
                                                        ("healthy-input","user","Zircon healthy input")])

    async def test_ended_admitted_caption_tail_excludes_current_sibling_credentials(self):
        # The relay accepted these original source values before the later
        # actor-local grant; known credential screening happens at retention.
        key='synthetic-sibling"fixture\\credential'
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        events=[relay._transcript(SimpleNamespace(type=client_live.OUTPUT_DRAFT,event_id=event,
                    start_ms=3,end_ms=4,delta=body)) for event,body in [
                        ("late-raw","Zircon local tail "+key),("late-escaped","Zircon escaped tail "+json.dumps(key)[1:-1]),
                        ("healthy-late","Zircon healthy late tail")]]
        self.assertEqual(key,self._caption_sibling_key())
        self.grant.settle({"seconds":1},final=True)
        self.grant.end_observer("s1",closed=True)
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,self.grant._cfg.live_route)
        self.assertFalse(self.grant.current())
        self.grant.remember_captions("s1",events,admitted=True,observed_times=[int(time.time())]*len(events))
        self._assert_caption_keys(self.grant.ticket,key,[("healthy-late","draft","Zircon healthy late tail")])

    def _renderer_observer(self,channel):
        from studio import agent_anam_account,agent_cloud
        key=self._caption_sibling_key()
        cfg=self.grant._cfg
        root=Path(self.enterContext(TemporaryDirectory()))
        actor=Agent.create(agent_cloud.Fleet(root,b"a"*32).slot("worker"),"Synthetic meeting reviewer")
        with actor.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=10,id=1,
                          state='placed',member='coordinator'""",(wire._public(self.workspace),"e"*32,cfg.origin))
            agent_inference.grant(db,actor.actor,route=cfg.live_route,key_env=agent_model_pool.reference("fixture"),
                private=True,input_rate=2,output_rate=4,provider_managed=True,efforts=["low"])
            agent_inference.grant(db,actor.actor,route="anthropic:claude-sonnet-5-5",
                private=True,key_env=agent_model_pool.reference("caption-sibling"),
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
            seat=agent_live._seat(db,actor)
            del seat["origin"]
        actor.memory(enabled=True,profile="Private meeting context")
        media=dict(avatar_id="avatar-0",voice_id="voice-0",appearance_digest=f"{1:064x}",appearance_revision="1")
        agent_anam_account.configure(actor,"renderer","test-org",value="synthetic-local-renderer-key",media=media)
        packet=dict(type="session.start",session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=dict(seat,channel=channel,ticket="m"*32,nonce="b"*64,
                    content=digest(packet),expires=int(time.time())+300)
        with patch.object(agent_hiring,"_parent"):
            grant=agent_live.reserve(SimpleNamespace(slot=lambda name:actor.path),cfg,record,packet=packet)
        self.assertIn(key,grant.private_keys())
        grant.dispatch()
        grant.settle({"session_id":"meet-captions"},final=False)
        grant.begin_observer("meet-captions")
        return actor,grant,key

    def test_private_work_rechecks_revised_and_discarded_captions(self):
        for channel in ("Studio call","Meet"):
            for mode in ("recent","matched","retained","discard"):
                with self.subTest(channel=channel,mode=mode):
                    self._work_during_caption_change(channel,mode)

    def _work_during_caption_change(self,channel,mode):
        from studio import agent_call_memory as calls,agent_models,agent_outcomes,client_json
        actor,grant,key=self._renderer_observer(channel)
        route="llama:synthetic-ordinary"
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route=route,private=True,calls=3,payer="ordinary")
        partial=dict(type=calls.OUTPUT_PARTIAL,event_id="own",start_ms=0,end_ms=0,delta="Amber delivery")
        grant.remember_captions("meet-captions",[partial])
        item,=actor.observations()["items"]
        if mode=="retained":
            actor.consume_observations([item["id"]],retain=True)
        goal=actor.goal("Review the shipment." if mode in ("recent","discard") else "Where is the Amber delivery?")
        prompts=[]
        def complete(model,prompt,**kwargs):
            prompts.append((prompt,kwargs["instructions"]))
            if len(prompts)==1:
                if mode=="discard":
                    actor.consume_observations([item["id"]],retain=False)
                grant.remember_captions("meet-captions",[dict(partial,type=calls.OUTPUT_INTERRUPTED)])
                return agent_models.NativeTurn("Discarded conclusion."),(20,4)
            return agent_models.NativeTurn("Reviewed."),(20,4)
        with patch.object(agent_models,"complete",side_effect=complete):
            result=actor.run(goal=goal,route=route)
            self.assertIn(partial["delta"],prompts[0][0])
            self.assertEqual(result["state"],"failed")
            self.assertEqual(result["reason"],"Personal context changed before completion.")
            actor=Agent(actor.path)
            self.assertEqual(actor.run()["state"],"idle")
            self.assertEqual(actor.run(goal=goal,route=route)["state"],"failed")
            self.assertEqual(actor.retry(goal)["state"],"ready")
            self.assertEqual(len(prompts),1)
            self.assertEqual(actor.run(route=route)["text"],"Reviewed.")
        self.assertEqual(len(prompts),2)
        self.assertFalse(client_json.contains_key(prompts,(key,)))
        self.assertNotIn("Discarded conclusion.",str((prompts[1],actor.inspect())))
        reopened=actor.open_observations([item["id"]])["items"]
        if mode=="discard":
            self.assertFalse(reopened)
            self.assertNotIn(partial["delta"],str((prompts[1],actor.history("Amber"))))
        else:
            self.assertEqual(reopened[0]["delivery"],"interrupted")
            self.assertIn(partial["delta"],prompts[1][0])
            self.assertIn("interrupted",prompts[1][0])
        with actor.store() as db:
            first,last=agent_outcomes.deliveries(db,actor.actor,goal)
            self.assertFalse(first["eligible"])
            self.assertTrue(last["delivered"])

    async def test_meet_renderer_caption_memory_excludes_sibling_credentials(self):
        from studio import agent_call_memory
        actor,grant,key=self._renderer_observer("Meet")
        partial=agent_call_memory.INPUT_PARTIAL
        complete=agent_call_memory.INPUT_COMPLETE
        forwarded=agent_call_memory.MEET_TEXT
        def event(kind,ident,body,start=0,end=0):
            return dict(type=kind,event_id=ident,start_ms=start,end_ms=end,delta=body)
        events=[event(partial,"healthy-speech","Zircon healthy"),event(complete,"healthy-speech","Zircon healthy speech",1,3),
                event(partial,"protected-speech","Zircon raw "+key),
                event(complete,"protected-speech","Zircon raw "+key+" complete",1,3),
                event(forwarded,"protected-forward","Zircon escaped "+json.dumps(key)[1:-1]),
                event(forwarded,"healthy-forward","Zircon healthy forwarded context")]
        grant.remember_captions("meet-captions",events,admitted=True,observed_times=[int(time.time())]*len(events))
        grant.settle({"seconds":1},final=True)
        grant.end_observer("meet-captions",closed=True)
        self._assert_caption_keys(grant.ticket,key,[("healthy-speech","user_complete","Zircon healthy speech"),
                                                   ("text:healthy-forward","room_input","Zircon healthy forwarded context")],actor=actor)

    async def test_prior_native_read_regrant(self):
        from collections import deque
        from unittest.mock import AsyncMock
        from studio import agent_anam, agent_store, client_json
        MARKER = 'fictional-native-provider"new\\pin'
        HEALTHY = "Independent healthy native result."
        APP, REVISION = "studio.measurement", "a"*64
        SCHEMA = dict(type="object", properties={}, required=[], additionalProperties=False)
        for method in ("socket.socket.connect", "socket.getaddrinfo", "socket.create_connection"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        pools = json.loads(os.environ["AGENT_MODEL_POOLS"])
        pools["independent-review-pool"] = dict(provider="anthropic", accounts=["FIXTURE_REGRANTED"])
        self.enterContext(patch.dict(os.environ, AGENT_MODEL_POOLS=json.dumps(pools), FIXTURE_REGRANTED=MARKER))
        self.agent.continuation(dict(route=self.grant._cfg.live_route, effort="low", steps=15,
                                     budget_micros=100000, studio_actions=["apps"]))
        self.assertFalse(client_json.contains_key(MARKER, self.grant.private_keys()))
        app = dict(id=APP, revision=REVISION, native=True, enabled=True,
                   name="Measurement", description="Neutral bounded reads.", permissions=dict(invoke=True))
        tools = {name:dict(name=name, title=name, description="Read an exact measurement.",
                           version=agent_store.digest(name), inputSchema=SCHEMA, effect="read",
                           fresh=False, protocol={}, native=True, source_check=True)
                 for name in ("measure", "safe_measure")}
        receipts, effects, proofs = {}, [], []
        def exchange(request):
            wire._verify(self.grant._record["public_key"], b"request", request)
            data = request["data"]
            if request["action"] == "voice":
                self.assertTrue(data["observer"])
                self.assertEqual(data["ticket"], self.grant.ticket)
                result = dict(state="open", seconds=0, final=False, authorized=True)
                if "sources" in data:
                    checks = data["sources"]
                    self.assertEqual(checks["events"], [])
                    self.assertEqual(checks["authored"], [])
                    valid = []
                    for check in checks["native"]:
                        prior = receipts[check["request_id"]]
                        self.assertEqual(check, {k:prior[k] for k in
                            ("app","revision","tool","version","request_id","source_stamp")})
                        valid.append(check["request_id"])
                    proofs.append(tuple(valid))
                    result["sources"] = dict(events={}, authored={}, native=valid)
            else:
                self.assertEqual(request["action"], "apps")
                action = data["action"]
                if action == "catalog":
                    result = dict(items=[app], next=None)
                elif action == "tools":
                    self.assertEqual((data["app"],data["revision"]), (APP,REVISION))
                    result = dict(items=list(tools.values()), next=None)
                elif action == "describe":
                    self.assertIs(data["source_check"], True)
                    result = dict(item=tools[data["tool"]])
                elif action == "call":
                    self.assertIs(data["source_check"], True)
                    self.assertEqual(data["arguments"], {})
                    name = data["tool"]
                    self.assertNotIn(name,effects)
                    effects.append(name)
                    body = dict(reading="Previously ordinary native value " + MARKER if name=="measure" else HEALTHY)
                    value = dict(app=APP,revision=REVISION,tool=name,version=tools[name]["version"],
                                 request_id=data["request_id"],state="succeeded",summary="Measurement ready.",
                                 data=body,source_stamp=agent_store.digest(body))
                    receipts[value["request_id"]] = value
                    result=dict(item=value)
                elif action == "receipt":
                    result=dict(item=receipts[data["request_id"]])
                elif action == "check_source":
                    self.assertEqual(data["source_stamp"],receipts[data["request_id"]]["source_stamp"])
                    result=dict(current=True)
                else:
                    self.fail("Unexpected synthetic workspace action: "+action)
            return wire._signed(self.workspace,b"reply",dict(request=agent_store.digest(request),id=1,
                                     state="placed",member="coordinator",result=result))
        exchange.studio_origin=self.grant._cfg.origin
        self.enterContext(patch.object(wire,"https",return_value=exchange))
        self.assertTrue(self.grant.current())
        native=self.grant.native_reader()
        self.assertIsNotNone(native)
        captured=[]
        class Stream:
            async def __aenter__(inner): return inner
            async def __aexit__(inner,*args): pass
            def __aiter__(inner): return inner
            async def __anext__(inner):
                return SimpleNamespace(type="response.completed",response=SimpleNamespace(id="fixture",usage=None))
        async def create(**kwargs):
            captured.append(kwargs)
            return Stream()
        live=object.__new__(agent_anam.Conversation)
        live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
        live.config=dict(input=[],instructions="Identity",delegation=dict(responses=dict(model="synthetic",instructions="Guide")))
        live.history=deque(maxlen=96)
        live.turn=0; live.closing=False; live.speaker=None; live.image=None
        live.directed=False; live.runtime="fixture"; live.private_tools=set()
        live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
        live.calls={}; live._enqueue=AsyncMock(); live._history_cut=False; live._request=None
        live.question=""
        # Schedule the actual bounded provider call explicitly below; the real
        # send_current_tool, history pairing, and renderer admission all run.
        live.answer=lambda:None
        relay=agent_live_sdk._Relay(self.grant,live,None,{"studio_native"},"s1",native=native)
        live.private_input_context=relay.current_renderer_context
        async def ask(choice,call):
            raw=json.dumps(dict(choice=choice,arguments=""))
            item=dict(type="function_call",name="studio_native",call_id=call,arguments=raw)
            live.calls[call]=(live.turn,item)
            await relay._native_read(item)
            self.assertIn(call,live.private_tools)
            output=next(r["output"] for group in live.history for r in group if r.get("type")=="function_call_output" and r["call_id"]==call)
            value=json.loads(output)
            self.assertEqual(value["state"],"read",value)
            return value
        def choice(value,name,operation=None):
            names=[c["id"] for c in value["choices"] if c["name"]==name and
                   (operation is None or c.get("operation")==operation)]
            self.assertEqual(len(names),1,(name,operation,value["choices"]))
            return names[0]
        catalog=await ask("catalog","catalog")
        described=await ask(choice(catalog,"inspect_app"),"tools")
        contract=await ask(choice(described,"inspect_operation","measure"),"schema")
        first=await ask(choice(contract,"measure"),"old")
        self.assertTrue(client_json.contains_key(first,[MARKER]))
        safe_contract=await ask(choice(first,"inspect_operation","safe_measure"),"safe-schema")
        safe=await ask(choice(safe_contract,"safe_measure"),"safe")
        self.assertIn(HEALTHY,str(safe))
        self.assertEqual(effects,["measure","safe_measure"])
        self.assertEqual(native.current_results({"old","safe"}),{"old","safe"})
        await live._reply(0)
        self.assertTrue(client_json.contains_key(captured[-1]["input"],[MARKER]))
        self.assertIn(HEALTHY,str(captured[-1]["input"]))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route="anthropic:claude-sonnet-5-5",
                key_env=agent_model_pool.reference("independent-review-pool"),private=True,
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
        self.assertTrue(self.grant.current())
        self.assertTrue(client_json.contains_key(MARKER,self.grant.private_keys()))
        # Native source and standing permission stay valid. Only the newly
        # known actor-local credential must suppress the old raw output.
        self.assertEqual(native.current_results({"old","safe"}),{"old","safe"})
        await live._reply(0)
        self.assertEqual(len(captured),2)
        self.assertEqual(effects,["measure","safe_measure"])
        self.assertIn(HEALTHY,str(captured[-1]["input"]))
        leaked=client_json.contains_key(captured[-1]["input"],[MARKER])
        print("NATIVE_REGRANT",json.dumps(dict(initial=True,after=leaked,healthy=True,
            signed_native_proofs=len(proofs),effects=len(effects))))
        self.assertFalse(leaked,"Previously ordinary native read output became a protected actor-local credential.")
        # The initial signed proof can complete before a newly protected key
        # is admitted. The exact final local snapshot must screen it again.
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,"anthropic:claude-sonnet-5-5")
        self.assertFalse(client_json.contains_key(MARKER,self.grant.private_keys()))
        def late(*args,**kwargs):
            result=relay.current_renderer_context(*args,**kwargs)
            self.assertIn("old",result[1])
            with self.agent.store(write=True) as db:
                agent_inference.grant(db,self.agent.actor,route="anthropic:claude-sonnet-5-5",
                    key_env=agent_model_pool.reference("independent-review-pool"),private=True,
                    provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
            return result
        live.private_input_context=late
        await live._reply(0)
        self.assertEqual(len(captured),3)
        self.assertEqual(effects,["measure","safe_measure"])
        self.assertIn(HEALTHY,str(captured[-1]["input"]))
        self.assertFalse(client_json.contains_key(captured[-1]["input"],[MARKER]))
        print("NATIVE_REGRANT_LATE",json.dumps(dict(after=False,healthy=True,signed_native_proofs=len(proofs),effects=len(effects))))
