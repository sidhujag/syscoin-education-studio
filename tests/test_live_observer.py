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

    async def finish(self,interleave,serials,*,closed):
        self.interleave=interleave
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),"s1",worker=object())
        await relay.terminal(terminal(7))
        await relay.finish_observer()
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
            rows=db.execute("SELECT role,body FROM agent_private_captions ORDER BY rowid")
            self.assertEqual(list(map(tuple,rows)),[("user","Question")]+([("draft","Answer")] if closed else []))

    async def test_ordinary(self):
        await self.finish(lambda reply:None,[10],closed=True)

    async def test_simultaneous_status_read(self):
        entered,release=Event(),Event()
        def hold(reply):
            if len(self.requests)==1:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("Signed response not released")
        observer=asyncio.create_task(self.finish(hold,[10,11,11],closed=True))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,3))
            status=await asyncio.to_thread(wire.voice,self.agent,self.send)
            self.assertTrue(status["enabled"])
        finally:
            release.set()
            await observer

    async def test_continuous_supersession_stops_after_three_reads(self):
        await self.finish(lambda reply:wire.voice(self.agent,self.send),[10,11,11,12,12,13],closed=False)

    async def test_withdrawal_and_renewal_never_rearm_the_ticket(self):
        def renew(reply):
            wire.voice(self.agent,self.send,enabled=False)
            wire.voice(self.agent,self.send,enabled=True)
        await self.finish(renew,[10,11,12,13,14],closed=False)
        self.assertTrue(self.enabled)
        self.assertEqual(self.revision,3)

    async def test_lost_withdrawal_ack_requires_a_fresh_decision(self):
        def lose(request):
            result=self.exchange(request)
            if request["data"].get("enabled") is False:
                raise OSError("Lost withdrawal acknowledgment")
            return result
        def withdraw(reply):
            if len(self.requests)==1:
                try:
                    wire.voice(self.agent,lose,enabled=False)
                except OSError:
                    pass
        await self.finish(withdraw,[10,11,12,12],closed=False)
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
        from studio.agent_postgres import StoreError
        with patch.object(agent_live.Grant,"_check",side_effect=StoreError("Unavailable local snapshot")) as check:
            await self.finish(lambda reply:None,[],closed=False)
        check.assert_called_once()

    async def test_invalid_signature_is_final(self):
        def corrupt(reply):
            reply["signature"]="0"*128
        await self.finish(corrupt,[10],closed=False)
