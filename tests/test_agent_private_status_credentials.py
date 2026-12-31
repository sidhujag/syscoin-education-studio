"""An approved actor's private status and local timer contracts must not carry keys."""
import asyncio
from functools import partial
import json
import os
from pathlib import Path
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from studio import (agent_cloud, agent_context, agent_inference, agent_live,
                    agent_live_sdk, agent_models, agent_reminders, client_json, client_live)
from studio.agent import Agent

ROUTE = "openai:synthetic-private-live"
ESCAPED = 'fictional-provider"opaque\\value'
PLAIN = "fictional-provider-opaque-value"
OTHER = "fictional-other-account-value"


class PrivateStatusCredentials(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo", "socket.create_connection"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.now = int(time.time())

    def actor(self, key, *, other_grant=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        pool = "synthetic-review-pool"
        pools={pool:dict(provider="openai",accounts=["PERSONAL_FIXTURE_A","PERSONAL_FIXTURE_B"])}
        if other_grant:
            pools["independent-review-pool"]=dict(provider="anthropic",accounts=["PERSONAL_FIXTURE_OTHER"])
        self.enterContext(patch.dict(os.environ, dict(
            AGENT_MODEL_POOLS=json.dumps(pools),
            PERSONAL_FIXTURE_A=PLAIN if other_grant else key, PERSONAL_FIXTURE_B=OTHER,
            PERSONAL_FIXTURE_OTHER=key,
            OPENAI_ORG_ID="", OPENAI_PROJECT_ID="", OPENAI_CUSTOM_HEADERS="")))
        actor = Agent.create(agent_cloud.Fleet(root,b"a"*32).slot("worker"),"Synthetic reviewer")
        agent_cloud.grant_pool(actor,pool,route=ROUTE,private=True,
            provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
        if other_grant:
            route="anthropic:claude-sonnet-5-5"
            agent_cloud.grant_pool(actor,"independent-review-pool",route=route,private=True,
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
            with actor.store() as db:
                row=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(route,)).fetchone()
                keys,pin=agent_inference._credentials(db,row["key_env"],route)
                self.assertEqual((keys,pin),((key,),row["pin"]))
        return actor

    @staticmethod
    def ordinary(actor, goal):
        calls=[]
        def complete(route,prompt,**kw):
            if kw.get("before_post"):
                kw["before_post"]()
            calls.append((prompt,{k:kw.get(k) for k in ("instructions","functions","schema")}))
            answer=agent_models.NativeTurn("The separate result is ready.") if kw.get("functions") else "The separate result is ready."
            return answer,(30,8)
        with patch.object(agent_models,"complete",side_effect=complete):
            result=actor.run(goal=goal,route=ROUTE)
        return result,calls

    def test_status_stream_and_final_renderer_admission_omit_configured_key(self):
        for key,unsafe,other in ((ESCAPED,False,False),(PLAIN,True,False),(ESCAPED,True,False),
                                 (ESCAPED,False,True),(ESCAPED,True,True)):
            with self.subTest(escaped=key==ESCAPED,unsafe=unsafe,other_grant=other):
                actor=self.actor(key,other_grant=other)
                objective="Compare "+key if unsafe else "Continue independent build review"
                goal=actor.goal(objective)
                cfg=SimpleNamespace(voice=True,live_route=ROUTE)
                with actor.store(write=True) as db:
                    db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                        ("fixture-active-lease",self.now+600,goal))
                    _,keys=agent_live._source(db,actor,cfg)
                    self.assertEqual(key in keys,not other)  # Actual selected pinned pool.
                    self.assertEqual(agent_context.self_status(db,actor.actor,self.now)["active_objectives"],
                        [{"text":objective}])
                grant=SimpleNamespace(_agent=actor,context="meet",media=None,_cfg=cfg,
                    _anam=None,current=lambda db=None:True,api_key=OTHER)
                grant.self_status=partial(agent_live.Grant.self_status,grant)
                live=SimpleNamespace(send=AsyncMock(return_value=None))
                room=AsyncMock(side_effect=AssertionError("No room transport."))
                relay=agent_live_sdk._Relay(grant,live,room,set(),"synthetic-local-session")
                expected=agent_context.activity_change(grant.self_status())
                asyncio.run(relay._refresh_self())
                packets=[c.args[0] for c in live.send.call_args_list]
                content="".join(packet["content"] for packet in packets)
                self.assertEqual(content,expected)
                self.assertEqual(len({packet["event_id"] for packet in packets}),len(packets))
                for packet in packets:
                    self.assertEqual(set(packet),{"type","delegation_id","event_id","content"})
                    self.assertEqual(packet["type"],"session.thinking.append")
                    self.assertIsNone(packet["delegation_id"])
                    self.assertRegex(packet["event_id"],r"^hint-[0-9a-f]{32}$")
                    self.assertGreater(len(packet["content"]),0)
                    self.assertLessEqual(len(packet["content"].encode()),client_live.HINT_BYTES)
                grant.media={"fixture":True}
                _,_,admit=relay._renderer_context("",set())
                rendered,_=admit()
                grant.context="private"
                grant.context_access=lambda *args,**kwargs:True
                ambient="Independent fictional ambient context."
                relay.renderer_context=(ambient,set(),{}, {})
                _,_,admit=relay._renderer_context("",set())
                final,_=admit()  # Same actor-local snapshot, own(db).
                result,calls=self.ordinary(actor,actor.goal("A separate ordinary task"))
                # R10 places current private status before the retained
                # observation packet, keeping the exact ambient suffix.
                self.assertTrue(final.endswith(ambient))
                if unsafe:
                    self.assertEqual(final,ambient)
                room.assert_not_called()
                self.assertEqual((bool(packets),bool(rendered),result["state"],len(calls)),
                    (False,False,"held",0) if unsafe else (True,True,"completed",1))
                self.assertEqual(rendered,expected)
                self.assertFalse(client_json.contains_key((content,rendered,final,calls),[key]))
                if not unsafe:
                    self.assertIn(objective,content)
                    self.assertIn(objective,rendered)
                    self.assertIn(objective,final)
                    self.assertIn(objective,calls[0][1]["instructions"])

    def test_prior_local_timer_description_has_same_credential_fence(self):
        for key,unsafe,other in ((ESCAPED,True,False),(PLAIN,True,False),(ESCAPED,False,False),
                                 (ESCAPED,True,True),(ESCAPED,False,True)):
            with self.subTest(escaped=key==ESCAPED,unsafe=unsafe,other_grant=other):
                actor=self.actor(key,other_grant=other)
                other=actor.goal("Unrelated ordinary work before standing approval")
                with actor.store(write=True) as db:
                    agent_inference.grant(db,actor.actor,route="llama:timer-review",private=True,calls=20)
                actor.continuation(dict(route="llama:timer-review",effort="low",steps=4,budget_micros=0))
                with actor.store(write=True) as db:
                    generation,_=agent_reminders.approval(db,actor.actor)
                    reason="Compare "+key if unsafe else "Review the independent scheduled result"
                    self.assertTrue(agent_reminders.schedule(db,actor.actor,generation,"prior-timer",
                        dict(at=self.now+900,reason=reason),now=self.now))
                result,calls=self.ordinary(actor,other)
                self.assertEqual((result["state"],len(calls)),("held",0) if unsafe else ("completed",1))
                self.assertFalse(client_json.contains_key(calls,[key]))
                if not unsafe:
                    self.assertIn(reason,str(calls[0][1]["functions"]))

    def test_cross_grant_status_is_private_in_both_memory_modes_and_cold_replay(self):
        for enabled in (False,True):
            with self.subTest(memory=enabled):
                actor=self.actor(ESCAPED,other_grant=True)
                actor.memory(enabled=enabled)
                active=actor.goal("Compare "+ESCAPED)
                with actor.store(write=True) as db:
                    db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                               ("fixture-active-lease",self.now+600,active))
                result,calls=self.ordinary(actor,actor.goal("A separate safe task"))
                self.assertEqual((result["state"],calls),("held",[]))
                with actor.store(write=True) as db:
                    self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
                    db.execute("UPDATE goals SET lease='',deadline=0 WHERE id=?",(active,))
                healthy=actor.goal("Another safe task")
                result,calls=self.ordinary(actor,healthy)
                self.assertEqual((result["state"],len(calls)),("completed",1))
                self.assertFalse(client_json.contains_key(calls,[ESCAPED,PLAIN,OTHER]))
                self.assertIn(ROUTE,calls[0][1]["instructions"])
                with actor.store() as db:
                    original=[tuple(row) for row in db.execute(
                        "SELECT request_id,route,state,reserve,dispatches FROM agent_model_runs")]
                self.assertEqual(len(original),1)
                self.assertEqual((original[0][1],original[0][2],original[0][4]),(ROUTE,"completed",1))
                cold=Agent(actor.path)
                result,calls=self.ordinary(cold,healthy)
                self.assertEqual((result["state"],calls),("completed",[]))
                with cold.store() as db:
                    self.assertEqual([tuple(row) for row in db.execute(
                        "SELECT request_id,route,state,reserve,dispatches FROM agent_model_runs")],original)
