"""An approved actor's private status and local timer contracts must not carry keys."""
from tests.local_result_fixture import local_status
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


    def test_live_own_effects_use_all_pinned_actor_credentials(self):
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        cfg=SimpleNamespace(voice=True,live_route=ROUTE)
        renderer="fictional-renderer-opaque-value"
        from studio import agent_notepad
        request="live:cross-route-credential"
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route="llama:timer-review",private=True,calls=20)
        actor.continuation(dict(route="llama:timer-review",effort="low",steps=4,budget_micros=0))
        with actor.store(write=True) as db:
            generation,_=agent_reminders.approval(db,actor.actor)
            tools=agent_reminders.contract(db,actor.actor,self.now,include_cancel=True)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?,'live','private',?,'completed')""",(actor.actor,request,self.now))
            row,keys=agent_live._source(db,actor,cfg)
            self.assertNotIn(ESCAPED,keys)
            self.assertIn(ESCAPED,agent_inference._disclosure_keys(db,row,keys))
        grant=SimpleNamespace(_agent=actor,_reminder_generation=generation,_reminder_tools=tools,
            ticket="synthetic-voice",context="meet",current=lambda db=None:True,
            _cfg=cfg,_anam=SimpleNamespace(key=renderer),context_access=lambda db=None:True,
            observer_current=lambda:True,local_recall_allowed=lambda:True)
        receipt=dict(request=request,state="open",session="admitted-local-session")
        with patch("studio.agent_live.time.time",return_value=self.now),patch(
                "studio.agent_live._row",return_value=receipt),patch.object(
                agent_reminders,"settle",wraps=agent_reminders.settle) as settle,patch.object(
                agent_notepad,"write",wraps=agent_notepad.write) as write:
            for i,secret in enumerate((ESCAPED,PLAIN,renderer)):
                for j,form in enumerate((secret,json.dumps(secret)[1:-1])):
                    with self.subTest(form=form):
                        reason="Review "+form
                        result=agent_live.Grant.local_reminder(grant,"schedule_reminder",f"timer-{i}-{j}",
                            json.dumps(dict(at=self.now+60,reason=reason)))["result"]
                        note=agent_live.Grant.local_notepad(grant,f"note-{i}-{j}",json.dumps(dict(text=reason)))["result"]
                        self.assertIn("error",result)
                        self.assertIn("error",note)
            settle.assert_not_called()
            write.assert_not_called()
            ordinary="Review fictional-provider without any credential."
            result=agent_live.Grant.local_reminder(grant,"schedule_reminder","valid",
                json.dumps(dict(at=self.now+60,reason=ordinary)))["result"]
            self.assertIn("id",result)
            self.assertIn("id",agent_live.Grant.local_notepad(grant,"valid-note",json.dumps(dict(text=ordinary)))["result"])
            self.assertEqual((settle.call_count,write.call_count),(1,1))


    def test_live_private_read_uses_all_pinned_actor_credentials(self):
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        cfg=SimpleNamespace(voice=True,live_route=ROUTE)
        grant=SimpleNamespace(_agent=actor,context="meet",current=lambda db=None:True,
            _cfg=cfg,_anam=None,observer_current=lambda:True,local_recall_allowed=lambda:True)
        healthy=actor.remember("An independent synthetic note remains readable.")
        unsafe=actor.remember("Stored historical synthetic input "+ESCAPED)
        def read(key):
            return agent_live.Grant.local_recall(grant,json.dumps(dict(query="",cursor="",open=[key])))
        self.assertEqual(read(healthy)["result"]["items"][0]["id"],healthy)
        with self.assertRaises(ValueError):
            read(unsafe)
        actor.memory(core=[healthy])
        frame,_=agent_live.Grant.turn_reminders(grant,"independent synthetic note",set())
        self.assertIn("independent synthetic note",json.dumps(frame.projection()))
        actor.memory(core=[unsafe])
        self.assertIsNone(agent_live.Grant.turn_reminders(grant,"historical synthetic input",set()))


    def test_ordinary_optional_effects_do_not_store_sibling_route_credentials(self):
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        goal=actor.goal("Complete unrelated work")
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route="llama:timer-review",private=True,calls=20)
        actor.continuation(dict(route="llama:timer-review",effort="low",steps=4,budget_micros=0))
        answer=agent_models.NativeTurn("The unrelated analysis is complete.",(
            dict(id="timer",name="schedule_reminder",arguments=dict(at=self.now+60,reason="Review "+ESCAPED)),
            dict(id="note",name="write_notepad",arguments=dict(text="Healthy working note."))))
        with patch.object(agent_models,"complete",return_value=(answer,(30,8))) as model:
            result=actor.run(goal=goal,route=ROUTE)
        model.assert_called_once()
        self.assertEqual((result["state"],result.get("text","")),("failed",""))
        self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
        with actor.store() as db:
            self.assertEqual(agent_reminders.pending(db),[])
            note=db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()
            self.assertEqual(note[0],"Healthy working note.")


    def test_live_queued_read_and_recent_work_recheck_current_pinned_credentials(self):
        from studio import agent_call_memory
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        second="anthropic:claude-sonnet-5-5"
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,second)
        # At the earlier local stage this synthetic string was not a current
        # credential. Its actual historical source must not be rewritten.
        historical="Earlier synthetic result "+ESCAPED
        goal=actor.goal("Earlier independent source")
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn(historical),(30,8))):
            self.assertEqual(actor.run(goal=goal,route=ROUTE)["state"],"completed")
        healthy_work="Healthy independent recent work."
        sibling=actor.goal("Separate recent local task")
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn(healthy_work),(30,8))):
            self.assertEqual(actor.run(goal=sibling,route=ROUTE)["state"],"completed")
        safe=actor.remember("Healthy independent observation.")
        unsafe=actor.remember(historical)
        cfg=SimpleNamespace(voice=True,live_route=ROUTE)
        grant=SimpleNamespace(_agent=actor,context="private",current=lambda db=None:True,
            _cfg=cfg,_anam=None,api_key=OTHER,observer_current=lambda:True,
            local_recall_allowed=lambda:True,_record={})
        offered=agent_live.Grant.local_recall(grant,json.dumps(dict(query="",cursor="",open=[unsafe,safe])))
        self.assertEqual({item["id"] for item in offered["result"]["items"]},{unsafe,safe})
        seen=agent_call_memory.ContextPins()
        before=agent_call_memory.live_context(grant,seen=seen)
        self.assertTrue(client_json.contains_key(before,[ESCAPED]))
        self.assertIn(healthy_work,before)
        protected_id,=[body["id"] for body in seen.bodies if client_json.contains_key(body,[ESCAPED])]
        healthy_id,=[body["id"] for body in seen.bodies if healthy_work in body["text"]]
        grant.context_access=partial(agent_live.Grant.context_access,grant)
        grant.private_keys=partial(agent_live.Grant.private_keys,grant)
        provider=SimpleNamespace(send=AsyncMock(return_value=True))
        relay=agent_live_sdk._Relay(grant,provider,None,set(),"synthetic-queued-source")
        relay.renderer_context=seen.renderer_view(before)
        initial,_,admit=relay._renderer_context("",set())
        self.assertTrue(client_json.contains_key(initial,[ESCAPED]))
        native=tuple(seen.native_parts(before))
        window={key:stamp for key,stamp in seen.items() if stamp not in (None,"withdrawn")}
        positive=SimpleNamespace(send=AsyncMock(return_value=True))
        positive_relay=agent_live_sdk._Relay(grant,positive,None,set(),"synthetic-before-grant")
        asyncio.run(positive_relay._append_context(native,window,agent_context.families(window)))
        self.assertTrue(client_json.contains_key([c.args[0] for c in positive.send.call_args_list],[ESCAPED]))
        # The source was selected before the new pin. Change the sibling
        # during the actual awaited admission, before any provider bytes.
        original_access=grant.context_access
        pinned=[]
        def regrant(*args,**kw):
            if not pinned:
                agent_cloud.grant_pool(actor,"independent-review-pool",route=second,private=True,
                    provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
                pinned.append(True)
            return original_access(*args,**kw)
        late=SimpleNamespace(send=AsyncMock(return_value=True))
        late_relay=agent_live_sdk._Relay(grant,late,None,set(),"synthetic-during-admission")
        grant.context_access=regrant
        asyncio.run(late_relay._append_context(native,window,agent_context.families(window)))
        grant.context_access=original_access
        self.assertEqual(pinned,[True])
        late.send.assert_not_awaited()
        self.assertFalse(late_relay.context_seen)
        page=agent_live.Grant.recall_current(grant,offered["result"],offered["pins"],{})
        self.assertEqual([item["id"] for item in page["items"]],[safe])
        fresh=agent_call_memory.ContextPins()
        context=agent_call_memory.live_context(grant,seen=fresh)
        self.assertIn(healthy_work,context)
        self.assertFalse(client_json.contains_key(context,[ESCAPED]))
        self.assertNotIn(protected_id,fresh)
        self.assertEqual(fresh[healthy_id],seen[healthy_id])
        admitted,_=admit()
        self.assertIn(healthy_work,admitted)
        asyncio.run(relay._append_context(native,window,agent_context.families(window)))
        output=[c.args[0] for c in provider.send.call_args_list]
        self.assertFalse(client_json.contains_key((admitted,output),[ESCAPED]))
        self.assertTrue(any(historical in row["text"] for row in actor.history("Earlier synthetic result")["personal"]["items"]))

    def test_later_pinned_credential_does_not_settle_optional_note(self):
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        second="anthropic:claude-sonnet-5-5"
        goal=actor.goal("Complete unrelated work")
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,second)
            agent_inference.grant(db,actor.actor,route="llama:timer-review",private=True,calls=20)
        actor.continuation(dict(route="llama:timer-review",effort="low",steps=4,budget_micros=0))
        def complete(route,prompt,**kw):
            agent_cloud.grant_pool(actor,"independent-review-pool",route=second,private=True,
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
            return agent_models.NativeTurn("The unrelated analysis is complete.",(
                dict(id="timer",name="schedule_reminder",arguments=dict(at=self.now+60,reason="Healthy timer")),
                dict(id="note",name="write_notepad",arguments=dict(text="Review "+json.dumps(ESCAPED)[1:-1])))),(30,8)
        with patch.object(agent_models,"complete",side_effect=complete) as model:
            result=actor.run(goal=goal,route=ROUTE)
        model.assert_called_once()
        self.assertEqual((result["state"],result.get("text","")),("failed",""))
        self.assertEqual(local_status(result["local_results"]),dict(schedule_reminder=dict(ok=True),write_notepad=dict(ok=False)))
        with actor.store() as db:
            self.assertEqual([r["reason"] for r in agent_reminders.pending(db)],["Healthy timer"])
            self.assertFalse(db.execute("SELECT 1 FROM memories WHERE id='working-notepad'").fetchone())


    def test_ordinary_post_admission_rechecks_later_pinned_credential(self):
        actor=self.actor(ESCAPED,other_grant=True)
        actor.memory(enabled=True)
        second="anthropic:claude-sonnet-5-5"
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,second)
        goal=actor.goal("Earlier local input "+ESCAPED)
        sent=[]
        def complete(route,prompt,**kw):
            agent_cloud.grant_pool(actor,"independent-review-pool",route=second,private=True,
                provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
            kw["before_post"]()
            sent.append(True)
            return agent_models.NativeTurn("No request should have left the worker."),(30,8)
        with patch.object(agent_models,"complete",side_effect=complete) as model:
            result=actor.run(goal=goal,route=ROUTE)
        model.assert_called_once()
        self.assertFalse(sent)
        self.assertNotEqual(result["state"],"completed")
        with actor.store() as db:
            row,=db.execute("SELECT state,cost FROM agent_model_runs").fetchall()
            self.assertEqual((row["state"],row["cost"]),("failed",0))


    def test_late_protected_room_profile_keeps_healthy_selected_note(self):
        actor=self.actor(ESCAPED,other_grant=True)
        second="anthropic:claude-sonnet-5-5"
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,second)
        healthy="Healthy independent profile note"
        safe=actor.remember(healthy)
        actor.memory(enabled=True,profile="Earlier ordinary profile "+ESCAPED,core=[safe])
        grant=SimpleNamespace(_agent=actor,context="meet",current=lambda db=None:True,
            _cfg=SimpleNamespace(voice=True,live_route=ROUTE),_anam=None,api_key=OTHER,
            observer_current=lambda:True,local_recall_allowed=lambda:True,_record={},
            source_snapshot=lambda batch,checks:({},set()))
        grant.private_keys=partial(agent_live.Grant.private_keys,grant)
        grant.turn_reminders=partial(agent_live.Grant.turn_reminders,grant)
        grant.context_access=partial(agent_live.Grant.context_access,grant)
        relay=agent_live_sdk._Relay(grant,None,None,set(),"synthetic-queued-profile")
        initial,_,admit=relay._renderer_context(healthy,set())
        self.assertIn(healthy,initial)
        self.assertTrue(client_json.contains_key(initial,[ESCAPED]))
        agent_cloud.grant_pool(actor,"independent-review-pool",route=second,private=True,
            provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])
        final,_=admit()
        self.assertFalse(client_json.contains_key(final,[ESCAPED]))
        self.assertIn(healthy,final)
        self.assertIn(safe,final)

    def _review_grant(self, actor, *, context="private"):
        grant=SimpleNamespace(_agent=actor,context=context,current=lambda db=None:True,
            _cfg=SimpleNamespace(voice=True,live_route=ROUTE),_anam=None,api_key=OTHER,
            observer_current=lambda:True,local_recall_allowed=lambda:True,_record={},
            source_snapshot=lambda batch,checks:({},set()))
        for name in ("context_access","private_keys","local_recall","recall_current","live_context","turn_reminders"):
            setattr(grant,name,partial(getattr(agent_live.Grant,name),grant))
        return grant

    def _regrant(self,actor):
        agent_cloud.grant_pool(actor,"independent-review-pool",route="anthropic:claude-sonnet-5-5",
            private=True,provider_managed=True,input_rate=1,output_rate=2,efforts=["low"])

    def test_status_refresh_rechecks_current_keys_before_every_frame(self):
        for regrant_after_first in (False, True):
            with self.subTest(regrant_after_first=regrant_after_first):
                actor=self.actor(ESCAPED,other_grant=True)
                with actor.store(write=True) as db:
                    agent_inference.revoke(db,actor.actor,"anthropic:claude-sonnet-5-5")
                goal=actor.goal("Continue the independent fictional work. "+("context "*48)+ESCAPED)
                with actor.store(write=True) as db:
                    db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                               ("fixture-active-lease",self.now+600,goal))
                grant=self._review_grant(actor)
                grant.media=None
                grant.self_status=partial(agent_live.Grant.self_status,grant)
                initial=grant.self_status()
                self.assertTrue(client_json.contains_key(initial,[ESCAPED]))
                first=initial.encode()[:client_live.HINT_BYTES].decode(errors="ignore")
                self.assertFalse(client_json.contains_key(first,[ESCAPED]))
                self.assertTrue(client_json.contains_key(initial[len(first):],[ESCAPED]))
                sent=[]
                async def send(packet):
                    sent.append(packet["content"])
                    if regrant_after_first and len(sent)==1:
                        self._regrant(actor)
                        self.assertEqual(grant.self_status(),"")
                relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"fixture")
                if not regrant_after_first:
                    def current():
                        relay._current=lambda:True
                        self._regrant(actor)
                        self.assertEqual(grant.self_status(),"")
                        return True
                    relay._current=current
                asyncio.run(relay._refresh_self())
                self.assertEqual(sent,[first] if regrant_after_first else [])
                self.assertFalse(client_json.contains_key("".join(sent),[ESCAPED]))
                # A later genuinely changed healthy active objective still
                # uses the same status channel and current authorization.
                healthy=actor.goal("Continue healthy independent work.")
                with actor.store(write=True) as db:
                    db.execute("UPDATE goals SET deadline=? WHERE id=?",(self.now-1,goal))
                    db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                               ("fixture-healthy-lease",self.now+600,healthy))
                expected=grant.self_status()
                self.assertIn("Continue healthy independent work.",expected)
                self.assertFalse(client_json.contains_key(expected,[ESCAPED]))
                past=len(sent)
                asyncio.run(relay._refresh_self())
                self.assertEqual("".join(sent[past:]),expected)

    def test_fresh_renderer_excludes_exact_previously_admitted_tool_output_after_new_pin(self):
        from collections import deque
        from studio import agent_anam, agent_store
        actor=self.actor(ESCAPED,other_grant=True)
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,"anthropic:claude-sonnet-5-5")
        actor.memory(enabled=True)
        grant=self._review_grant(actor)
        safe=actor.remember("Healthy separate recalled source.")
        old=actor.remember("Earlier ordinary source "+ESCAPED)
        captured=[]
        class Stream:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def __aiter__(self): return self
            async def __anext__(self):
                return SimpleNamespace(type="response.completed",response=SimpleNamespace(id="fixture",usage=None))
        async def create(**kwargs):
            captured.append(kwargs)
            return Stream()
        live=object.__new__(agent_anam.Conversation)
        live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
        live.config=dict(input=[],instructions="Identity",delegation=dict(responses=dict(model="synthetic",instructions="Guide")))
        live.history=deque(maxlen=96)
        live.turn=0; live.closing=False; live.speaker=None; live.image=None
        live.directed=False; live.runtime="fixture"; live.private_tools={"old","safe"}
        live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
        live.calls={}; live._enqueue=AsyncMock(); live._history_cut=False; live._request=None
        live.question="Check separate observations."
        relay=agent_live_sdk._Relay(grant,live,None,set(),"fixture")
        live.private_input_context=relay.current_renderer_context
        for name,key in (("old",old),("safe",safe)):
            raw=grant.local_recall(json.dumps(dict(query="",cursor="",open=[key])))
            value=raw["result"]
            self.assertEqual(value,grant.recall_current(value,raw["pins"],{}))
            relay.remember_recall(name,value,raw)
            live.history.append([dict(type="function_call_output",call_id=name,output=agent_store.encode(value))])
        self.assertNotIn(ESCAPED,str(relay.recall_results))
        asyncio.run(live._reply(0))
        self.assertTrue(client_json.contains_key(captured[-1]["input"],[ESCAPED]))
        self.assertIn("Healthy separate recalled source.",str(captured[-1]["input"]))
        self._regrant(actor)
        asyncio.run(live._reply(0))
        self.assertEqual(len(captured),2)
        self.assertFalse(client_json.contains_key(captured[-1]["input"],[ESCAPED]))
        self.assertIn("Healthy separate recalled source.",str(captured[-1]["input"]))
        self.assertIn("Original private tool result is no longer available.",str(captured[-1]["input"]))

    def test_prepack_filters_known_protected_recent_rows_without_hiding_older_healthy_source(self):
        from studio import agent_call_memory
        actor=self.actor(ESCAPED,other_grant=True)
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,"anthropic:claude-sonnet-5-5")
        actor.memory(enabled=True)
        healthy="Healthy separate older work result."
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from studio import agent_arrival as wire,agent_messages,agent_store
        signer=Ed25519PrivateKey.generate()
        with actor.store(write=True) as db:
            device=wire.seed(db)
            db.execute("UPDATE arrival_link SET workspace=?,reference=?,serial=10,id=1,state='placed',member='worker'",
                       (wire._public(signer),"a"*32))
        items=[dict(id=i,kind="group",thread="group:4",name="Coordinator",sender="coordinator",
                    title="Current discussion",text=body,at=self.now+i)
               for i,body in enumerate([healthy,*[f"Earlier ordinary result {i} "+ESCAPED for i in range(8)]],1)]
        def transport(request):
            wire._verify(device,b"request",request)
            self.assertEqual(request["action"],"events")
            after=request["data"]["after"]
            selected=[item for item in items if item["id"]>after]
            cursor=agent_messages.issue_event_cursor(signer,"a"*32,"worker",after,selected[-1]["id"] if selected else after,selected)
            return wire._signed(signer,b"reply",dict(request=agent_store.digest(request),id=1,
                state="placed",member="worker",result=dict(events=selected,cursor=cursor,more=False)))
        self.enterContext(patch.object(wire,"https",return_value=transport))
        self.assertEqual(agent_messages.catch_up(actor,transport),"caught_up")
        grant=self._review_grant(actor)
        grant._cfg.origin=""
        grant.source_snapshot=lambda batch,checks:(batch,set())
        before=agent_call_memory.ContextPins()
        text=agent_call_memory.live_context(grant,seen=before)
        self.assertTrue(client_json.contains_key(text,[ESCAPED]))
        self.assertNotIn(healthy,text)
        self._regrant(actor)
        seen=agent_call_memory.ContextPins()
        current=agent_call_memory.live_context(grant,seen=seen)
        self.assertIn(healthy,current)
        self.assertNotIn(ESCAPED,current)
        self.assertTrue(all(not client_json.contains_key(row,[ESCAPED]) for row in seen.bodies))

    def test_deferred_native_tail_cannot_complete_newly_protected_split_source(self):
        from studio import agent_call_memory
        actor=self.actor(ESCAPED,other_grant=True)
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,"anthropic:claude-sonnet-5-5")
        actor.memory(enabled=True)
        body="Earlier ordinary result "+ESCAPED+" and valid trailing material."
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn(body),(30,8))):
            self.assertEqual(actor.run(goal=actor.goal("Independent source"),route=ROUTE)["state"],"completed")
        grant=self._review_grant(actor,context="meet")
        seen=agent_call_memory.ContextPins()
        text=agent_call_memory.live_context(grant,seen=seen)
        self.assertTrue(client_json.contains_key(text,[ESCAPED]))
        # The original bounded record is genuine; vary only neutral header
        # padding so the actual native 400-byte divider crosses the marker.
        original="".join(p for p,_,_ in seen.native_parts(text))
        marker=json.dumps(ESCAPED)[1:-1]
        index=original.index(marker)
        seen.header+=" "*((client_live.HINT_BYTES-10-index%client_live.HINT_BYTES)%client_live.HINT_BYTES)
        parts=tuple(seen.native_parts(text))
        raw="".join(p for p,_,_ in parts)
        index=raw.index(marker)
        cut=index//client_live.HINT_BYTES+1
        self.assertTrue(0<cut<len(parts))
        self.assertFalse(client_json.contains_key("".join(p for p,_,_ in parts[:cut]),[ESCAPED]))
        self.assertFalse(client_json.contains_key("".join(p for p,_,_ in parts[cut:]),[ESCAPED]))
        self.assertTrue(client_json.contains_key(raw,[ESCAPED]))
        frames=[]
        async def send(packet):
            frames.append(packet["content"])
            return True
        obstacle=[True]
        grant.context_fresh=lambda pins:None if obstacle[0] and len(frames)==cut else True
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"fixture")
        window=dict(seen)
        async def run():
            await relay._append_context(parts,window,agent_context.families(window))
            self.assertEqual(len(frames),cut)
            self.assertIsNotNone(relay._context_tail)
            self._regrant(actor)
            obstacle[0]=False
            await relay.refresh_context()
            self.assertFalse(client_json.contains_key("".join(frames),[ESCAPED]))
            self.assertEqual(len(frames),cut)
        asyncio.run(run())

    def _captured_core_renderer(self, actor, query, context, *, route=ROUTE, actual_grant=None, rejected=False):
        """Actual bounded Conversation request on the existing private local grant."""
        from collections import deque
        from studio import agent_anam
        if actual_grant is None:
            grant=self._review_grant(actor,context=context)
            grant._cfg.live_route=route
        else:
            grant=actual_grant
        captured=[]
        class Stream:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def __aiter__(self): return self
            async def __anext__(self):
                return SimpleNamespace(type="response.completed",response=SimpleNamespace(id="fixture",usage=None))
        async def create(**kwargs):
            captured.append(kwargs)
            return Stream()
        with actor.store() as db:
            opening=(grant.instructions if actual_grant is not None else agent_live._private(db)) if context=="private" else ""
        live=object.__new__(agent_anam.Conversation)
        live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
        live.config=dict(input=[],instructions="Identity\n"+opening,delegation=dict(responses=dict(model="synthetic",instructions="Guide")))
        live.history=deque(maxlen=96)
        live.turn=0;live.closing=False;live.speaker=None;live.image=None
        live.directed=False;live.runtime="fixture";live.private_tools=set()
        live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
        live.calls={};live._enqueue=AsyncMock();live._history_cut=False;live._request=None
        live.question=query
        relay=agent_live_sdk._Relay(grant,live,None,set(),"fixture")
        live.private_input_context=relay.current_renderer_context
        if rejected:
            with self.assertRaisesRegex(ValueError,"Check the current call authority"):
                asyncio.run(live._reply(0))
            self.assertEqual(captured,[])
            return opening,None
        asyncio.run(live._reply(0))
        self.assertEqual(len(captured),1)
        return opening,captured[0]["instructions"]

    def test_private_renderer_query_ranked_core_extends_actual_opening(self):
        from studio import agent_memory
        from tests import test_agent_live
        from tests.borrowed_fixture import setup_fixture
        placed=setup_fixture(self,test_agent_live.Live())
        actor,route=placed.agent,test_agent_live.ROUTE
        long_marker="crimson-orbit-291"
        fifth_marker="violet-compass-741"
        first=actor.remember("Gamma anchor answer is "+long_marker+". "+("Ordinary neutral sentence about formatting. "*40))
        fillers=[actor.remember("Opening reference "+str(i)+" is independently established.") for i in range(3)]
        fifth=actor.remember("Orchard compass answer is "+fifth_marker+".")
        actor.memory(enabled=True,core=[first,*fillers,fifth])
        with actor.store() as db:
            opening=agent_live._private(db)
            self.assertNotIn(fifth_marker,opening)
            self.assertNotIn(long_marker,opening)
        for query,marker,key in (("Orchard compass",fifth_marker,fifth),("Gamma anchor",long_marker,first)):
            with self.subTest(query=query):
                with actor.store() as db:
                    context=agent_memory.conversation_query(db,query,self.now)
                    self.assertTrue(any(c["view"]["source_id"]==key and marker in c["view"]["thought"] for c in context.cards))
                calls=[]
                def complete(selected,prompt,**kw):
                    if kw.get("before_post"): kw["before_post"]()
                    calls.append((prompt,kw.get("instructions")))
                    return agent_models.NativeTurn("The separate result is ready."),(30,8)
                with patch.object(agent_models,"complete",side_effect=complete):
                    result=actor.run(goal=actor.goal(query),route=route)
                self.assertEqual(result["state"],"completed")
                self.assertEqual(len(calls),1)
                self.assertIn(marker,json.dumps(calls))
                _,meet=self._captured_core_renderer(actor,query,"meet",route=route)
                actual_opening,private=self._captured_core_renderer(actor,query,"private",route=route)
                self.assertEqual(actual_opening,opening)
                self.assertIn(marker,meet)
                print("CORE_QUERY_ROUTE_PARITY",json.dumps(dict(query=query,ordinary=True,meet=marker in meet,private=marker in private,opening=marker in opening)))
                self.assertIn(marker,private)
                # The exact unchanged short notes already present in the
                # opening do not need a second projection in this request.
                self.assertEqual(private.count("Opening reference 0 is independently established."),1)

    def test_private_renderer_current_key_retires_later_core_excerpt(self):
        actor=self.actor(ESCAPED,other_grant=True)
        with actor.store(write=True) as db:
            agent_inference.revoke(db,actor.actor,"anthropic:claude-sonnet-5-5")
        first=[actor.remember("Ordinary opening marker "+str(i)+".") for i in range(4)]
        sensitive=actor.remember("Protected orchid note "+ESCAPED)
        healthy=actor.remember("Independent healthy harbor note jade-602.")
        actor.memory(enabled=True,core=[*first,sensitive,healthy])
        opening,before=self._captured_core_renderer(actor,"Protected orchid note","private")
        self.assertFalse(client_json.contains_key(opening,[ESCAPED]))
        self.assertTrue(client_json.contains_key(before,[ESCAPED]))
        self._regrant(actor)
        _,after=self._captured_core_renderer(actor,"Protected orchid note","private")
        self.assertFalse(client_json.contains_key(after,[ESCAPED]))
        _,separate=self._captured_core_renderer(actor,"Independent healthy harbor","private")
        self.assertIn("jade-602",separate)
        self.assertFalse(client_json.contains_key(separate,[ESCAPED]))

    def test_actual_private_opening_pin_and_current_core_reselection(self):
        from tests import test_agent_live
        from tests.borrowed_fixture import setup_fixture
        placed=setup_fixture(self,test_agent_live.Live())
        actor=placed.agent
        first=[actor.remember("Opening stable record "+str(i)+".") for i in range(4)]
        old=actor.remember("Orchard review marker previous-842.")
        new=actor.remember("Orchard review marker current-953.")
        other=actor.remember("Changed opening record.")
        actor.memory(enabled=True,core=[*first,old])
        grant=placed.open()
        self.assertTrue(grant.current())
        opening=grant.instructions
        self.assertIn("Opening stable record 0.",opening)
        self.assertNotIn("previous-842",opening)
        held=agent_live_sdk._Relay(grant,None,None,set(),"fixture")
        initial,_,admit=held._renderer_context("Orchard review marker",set())
        self.assertIn("previous-842",initial)
        actor.memory(core=[*first,new])
        with actor.store() as db:
            self.assertEqual(agent_live._private(db),opening)
            self.assertTrue(grant.current(db))
        # An already qualified prior source cannot turn into the new
        # selection in the same outstanding renderer request.
        old_admitted,_=admit()
        self.assertNotIn("previous-842",old_admitted)
        self.assertNotIn("current-953",old_admitted)
        actual_opening,current=self._captured_core_renderer(actor,"Orchard review marker","private",actual_grant=grant)
        self.assertEqual(actual_opening,opening)
        self.assertIn("current-953",current)
        self.assertNotIn("previous-842",current)
        self.assertEqual(current.count("Opening stable record 0."),1)
        held=agent_live_sdk._Relay(grant,None,None,set(),"fixture")
        _,_,admit=held._renderer_context("Orchard review marker",set())
        actor.memory(core=[other,*first[1:],new])
        with actor.store() as db:
            self.assertNotEqual(agent_live._private(db),opening)
            self.assertFalse(grant.current(db))
        with self.assertRaisesRegex(ValueError,"Check the current call authority"):
            admit()
        self._captured_core_renderer(actor,"Orchard review marker","private",actual_grant=grant,rejected=True)
