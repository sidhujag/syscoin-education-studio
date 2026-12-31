"""One actor's in-progress local call and ordinary signed communication turns."""
import asyncio
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_anam_account, agent_arrival_mail, agent_call_memory as calls
from studio import agent_live, agent_live_sdk, agent_models, client_live
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests.test_agent_anam_account import profile
from tests import test_agent_unified_experience as experience


class ActiveCallContext(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,experience.UnifiedExperience())
        self.agent=self.f.agent

    def meeting(self,check_allowance=False):
        media=profile(0)
        agent_anam_account.configure(self.agent,"renderer","test-org",value="synthetic-local-renderer-key",media=media)
        packet=dict(type="session.start",session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=self.f.live.record(channel="Meet",content=digest(packet))
        call=agent_live.reserve(self.f.team.fleet,self.f.live.cfg,record,packet=packet)
        call.dispatch()
        if check_allowance:
            from studio import agent_inference, agent_local
            with self.agent.store() as db:
                receipt=db.execute("""SELECT r.state,r.cost,c.state FROM agent_live_calls c
                    JOIN agent_model_runs r ON r.request_id=c.request WHERE c.ticket=?""",
                    (call.ticket,)).fetchone()
                self.assertEqual(tuple(receipt),("unknown",None,"unknown"))
                limits=agent_inference.own_allowance(db,self.agent.actor,agent_local.now(),
                                                     live_route=call._cfg.live_route)
                self.assertEqual(limits[call._cfg.live_route]["state"],"awaiting_receipt")
        call.settle({"session_id":"active-meeting"},final=False)
        return call


    def test_active_ordinary_dm_status_and_cold_unknown_keep_distinct_meaning(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from studio import agent_activity,agent_context,agent_local
        from studio.agent import Agent
        from tests.activity_fixture import track_activity_reporters
        tracker=track_activity_reporters(self,owns=lambda agent:agent.path==self.agent.path)
        call=self.meeting()
        self.f.owner("message",member_id="coordinator",body="Review the ordinary private receipt.")
        entered,release=threading.Event(),threading.Event()
        def answer(*args,**kwargs):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Synthetic provider was not released.")
            return agent_models.NativeTurn("Receipt reviewed."),(30,8)
        def dispatch():
            track=agent_activity.begin(self.agent,self.f.transport)
            result="unknown"
            try:
                result=agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True)
                return result
            finally:
                track.finish(result)
        def status():
            marker="Current own local activity: "
            text=call.self_status()
            return json.JSONDecoder().raw_decode(text.split(marker,1)[1])[0]
        try:
            with patch.object(agent_models,"complete",side_effect=answer) as model,ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(dispatch)
                try:
                    self.assertTrue(entered.wait(10),"Actual ordinary model dispatch did not begin.")
                    with self.agent.store() as db:
                        self.assertFalse(db.execute("SELECT 1 FROM goals WHERE lease!=''").fetchone())
                        pending=db.execute("SELECT request_id FROM agent_model_runs WHERE kind='ordinary' AND state='unknown' AND ended IS NULL").fetchall()
                        self.assertEqual(len(pending),1)
                        local=agent_context.self_status(db,self.agent.actor,agent_local.now())
                    with agent_activity._changed:
                        self.assertEqual(len(tracker.reporters),1)
                        self.assertIn("working",tracker.reporters[0].sessions.values())
                    active=status()
                    self.assertEqual(active["local_live_session"],dict(channel="Meet",state="open"))
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=10),"completed")
                model.assert_called_once()
            tracker.drain()
            self.f.owner("message",member_id="coordinator",body="Consider another ordinary receipt.")
            with patch.object(agent_models,"complete",side_effect=OSError("Synthetic connection interrupted.")) as model:
                result=dispatch()
                model.assert_called_once()
            tracker.drain()
            cold=Agent(self.agent.path)
            with cold.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM goals WHERE lease!=''").fetchone())
                self.assertTrue(db.execute("SELECT 1 FROM agent_model_runs WHERE kind='ordinary' AND state='unknown'").fetchone())
                waiting=agent_context.self_status(db,cold.actor,agent_local.now())
            cold_meet=status()
            print("ACTUAL_ORDINARY_ACTIVITY",local["status"],active["status"],waiting["status"],cold_meet["status"],result,flush=True)
            self.assertEqual(waiting["status"],"waiting")
            self.assertEqual(cold_meet["status"],"waiting")
            self.assertEqual((local["status"],active["status"]),("working","working"))
        finally:
            call.settle({"seconds":1},final=True)


    def test_ordinary_dm_completion_retains_meet_and_separate_process_reports_only_known_activity(self):
        import base64,os,subprocess,sys,threading
        from concurrent.futures import ThreadPoolExecutor
        from studio import agent_activity
        from tests.activity_fixture import track_activity_reporters
        tracker=track_activity_reporters(self,owns=lambda agent:agent.path==self.agent.path)
        call=self.meeting()
        meet=dict(channel="Meet",state="open")
        def status(text):
            marker="Current own local activity: "
            return json.JSONDecoder().raw_decode(text.split(marker,1)[1])[0]
        def other_process():
            # Same operator-owned slot and synthetic key, separate interpreter
            # just as the supported SSH Live command uses. No provider or Studio I/O.
            code="""import json,sys
from studio import agent_cloud,agent_context
from studio.agent import Agent
with agent_cloud.deployment() as fleet:
    agent=Agent(fleet.slot(sys.argv[1]))
    with agent.store() as db:
        print(json.dumps(agent_context.self_status(db,agent.actor,int(sys.argv[2]))))
"""
            env=dict(os.environ,AGENT_DATA_DIR=str(self.f.team.personal),
                     AGENT_KEY=base64.b64encode(self.f.team.key).decode("ascii"))
            result=subprocess.run([sys.executable,"-B","-c",code,self.agent.path.name,str(self.f.live.now)],
                         env=env,capture_output=True,text=True,check=True,timeout=10)
            return json.loads(result.stdout)
        def dispatch():
            track=agent_activity.begin(self.agent,self.f.transport)
            result="unknown"
            try:
                result=agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True)
                return result
            finally:
                track.finish(result)
        entered,release=threading.Event(),threading.Event()
        def answer(*args,**kwargs):
            entered.set()
            if not release.wait(10): raise AssertionError("Synthetic provider was not released.")
            return agent_models.NativeTurn("Reviewed."),(30,8)
        try:
            self.f.owner("message",member_id="coordinator",body="Review this ordinary private receipt.")
            with patch.object(agent_models,"complete",side_effect=answer) as model,ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(dispatch)
                try:
                    self.assertTrue(entered.wait(10))
                    same=status(call.self_status())
                    separate=other_process()
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=10),"completed")
                model.assert_called_once()
            tracker.drain()
            after=status(call.self_status()); separate_after=other_process()
            self.f.owner("message",member_id="coordinator",body="Review another ordinary receipt.")
            def next_turn(*args,**kwargs):
                view=status(kwargs["instructions"])
                self.assertEqual(view["status"],"idle")
                self.assertEqual(view["local_live_session"],meet)
                return agent_models.NativeTurn("Reviewed the second receipt."),(30,8)
            with patch.object(agent_models,"complete",side_effect=next_turn) as model:
                self.assertEqual(dispatch(),"completed")
                model.assert_called_once()
            tracker.drain()
            final=status(call.self_status())
            for view in (same,separate,after,separate_after,final):
                self.assertEqual(view["local_live_session"],meet)
            self.assertTrue(call.current())
            supported=(sys.platform=="linux" and os.uname().machine in ("x86_64","aarch64")
                       and sys.maxsize>2**32)
            self.assertEqual((after["status"],separate_after["status"],final["status"]),("idle","idle","idle"))
            # A status mechanism failure is never an inference refusal.
            self.f.owner("message",member_id="coordinator",body="Review with unavailable activity observation.")
            with patch.object(agent_activity,"_ofd",return_value=None,create=True),patch.object(
                    agent_models,"complete",return_value=(agent_models.NativeTurn("Reviewed."),(30,8))) as model:
                self.assertEqual(dispatch(),"completed")
                model.assert_called_once()
            tracker.drain()
            self.f.owner("message",member_id="coordinator",body="Review an interrupted private receipt.")
            with patch.object(agent_models,"complete",side_effect=OSError("Synthetic connection interrupted.")) as model:
                self.assertEqual(dispatch(),"unknown")
                model.assert_called_once()
            tracker.drain()
            cold=status(call.self_status());separate_cold=other_process()
            for view in (cold,separate_cold):
                self.assertEqual(view["status"],"waiting")
                self.assertEqual(view["local_live_session"],meet)
            print("ACTUAL_CROSS_PROCESS_STATUS",same["status"],separate["status"],after["status"],
                  separate_after["status"],final["status"],cold["status"],separate_cold["status"],"Meet open",flush=True)
            self.assertEqual((same["status"],separate["status"]),("working","working" if supported else "waiting"))
        finally:
            call.settle({"seconds":1},final=True)

    def test_completed_phrase_and_interrupted_draft_reach_next_dm_group_and_private_work(self):
        from studio import agent_inference
        cap=9371
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=experience.ROUTE,private=True,calls=cap,payer="own")
        call=self.meeting(check_allowance=True)
        sid="active-meeting"
        call.begin_observer(sid)
        phrase="The lilac shipment will arrive Friday."
        draft="I can check the delivery time."
        async def capture():
            relay=agent_live_sdk._Relay(call,None,None,set(),sid)
            for kind,event,text in ((calls.INPUT_PARTIAL,"phrase","The lilac"),
                                    (calls.INPUT_COMPLETE,"phrase",phrase),
                                    (calls.OUTPUT_PROVIDER,"reply",draft),
                                    (calls.OUTPUT_INTERRUPTED,"reply",draft)):
                await relay._caption(dict(type=kind,event_id=event,start_ms=0,end_ms=0,delta=text))
            await relay.captions.put(None)
            await relay._remember()
        asyncio.run(capture())

        # An actual actor-local goal is already held by another work visit.
        # No provider, status reporter or external lookup is needed to know it.
        from studio import agent_local
        sibling=self.agent.goal("Prepare the private lilac invoice.")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                       ("synthetic-sibling-lease",agent_local.now()+300,sibling))
        def status(instructions):
            marker="Current own local activity: "
            return json.JSONDecoder().raw_decode(instructions.split(marker,1)[1])[0]
        relay=agent_live_sdk._Relay(call,None,None,set(),sid)
        _,_,admit=relay._renderer_context("",set())
        private_status,unused=admit()
        self.assertFalse(unused)
        view=status(private_status)
        self.assertEqual(view["status"],"working")
        self.assertEqual(view["local_live_session"],dict(channel="Meet",state="open"))
        self.assertEqual(view["allowance"][experience.ROUTE]["remaining_calls"],cap)
        live_route=call._cfg.live_route
        # A known accepted provider-managed session consumes its rolling call
        # but does not leave an unknown model receipt. A second opening is
        # nevertheless excluded while the actual ticket remains active.
        with self.agent.store() as db:
            receipt=db.execute("""SELECT r.state,r.cost,c.state FROM agent_live_calls c
                JOIN agent_model_runs r ON r.request_id=c.request WHERE c.ticket=?""",
                (call.ticket,)).fetchone()
            self.assertEqual(tuple(receipt),("completed",None,"open"))
            self.assertTrue(agent_live.active_call(db,agent_local.now()))
        self.assertEqual(view["allowance"][live_route]["state"],"active_session")
        self.assertNotIn(call.api_key,private_status)
        self.assertIn("Prepare the private lilac invoice.",str(view["active_objectives"]))
        self.assertNotIn("synthetic-sibling-lease",private_status)

        def decide(route,prompt,**kwargs):
            self.assertTrue(call.current())
            body=json.loads(prompt)
            present=status(kwargs["instructions"])
            self.assertEqual(present["status"],"working")
            self.assertEqual(present["local_live_session"],dict(channel="Meet",state="open"))
            self.assertEqual(present["allowance"],{experience.ROUTE:dict(
                remaining_calls=cap-model.call_count+1,remaining_micros=None,state="ready")})
            self.assertIn("Prepare the private lilac invoice.",str(present["active_objectives"]))
            self.assertNotIn("synthetic-sibling-lease",kwargs["instructions"])
            if body.get("objective")=="Review the order.":
                self.assertNotIn("Review the order.",str(present.get("active_objectives",())))
            records=[r for r in body["your_memory"]["recent_observations"] if r["source"]=="meet_calls"]
            self.assertEqual([r["text"] for r in records],[phrase,draft])
            received,spoken=records
            self.assertEqual((received["audience"],received["direction"],received["speech"]),
                             ("meeting","incoming","complete"))
            self.assertEqual((spoken["direction"],spoken["speech"],spoken["delivery"]),
                             ("outgoing","playback_unconfirmed","interrupted"))
            self.assertNotIn(call.ticket,prompt)
            self.assertNotIn(sid,prompt)
            result=dict(action="answer",text="I will review it.")
            if "next" in (kwargs.get("schema") or {}).get("properties",{}):
                result["next"]="keep"
            return json.dumps(result),(40,12)

        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.f.owner("message",member_id="coordinator",body="Can you review the receipt?")
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True),"completed")
            room=self.f.owner("create_group",title="Logistics",members=["coordinator"])["group_id"]
            self.f.owner("group_message",group_id=room,revision=1,body=f"@{self.agent.name} Can you review the order?")
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True),"completed")
            goal=self.agent.goal("Review the order.",loop=dict(route=experience.ROUTE,effort="low",steps=2,budget_micros=0))
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            self.assertEqual(model.call_count,3)
        self.assertFalse(any(s in str(self.f.team.sent) for s in (phrase,draft,sid,"Prepare the private lilac invoice.",
            "synthetic-sibling-lease","remaining_calls","remaining_micros")))
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)


    def test_paused_objective_crosses_private_meet_and_dm_without_external_disclosure(self):
        from studio import agent_context, agent_recall
        from studio.agent import Agent
        self.agent.continuation(dict(route=experience.ROUTE,effort="low",steps=5,budget_micros=0))
        objective="Verify the private September release checksum"
        other="Measure the independent archive readiness"
        first=self.agent.goal(objective)
        second=self.agent.goal(other)
        words="I will continue after this interruption."
        other_words="I have kept the other check open."
        for goal,prose in ((first,words),(second,other_words)):
            reply=agent_models.NativeTurn(prose,dict(id="pause",name="work_tool",
                arguments=dict(choice="pause",text="Continue on a later poll.",next="keep")))
            with patch.object(agent_models,"complete",return_value=(reply,(30,8))) as model:
                self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
            model.assert_called_once()
        cold=Agent(self.agent.path)
        key=agent_recall.work_observation_id(first,0)
        with cold.store() as db:
            original=agent_recall.record_pin(db,key,cold)
            exact=agent_recall.exact_record(db,key,cold)
            self.assertIn(objective,exact["text"])
            self.assertIn(words,exact["text"])
        call=self.meeting()
        sid="active-meeting"
        call.begin_observer(sid)
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.transport):
            seen={}
            context=call.live_context("",seen)
            self.assertEqual(context.count(objective),1)
            self.assertEqual(context.count(other),1)
            self.assertIn(words,context)
            self.assertIn(other_words,context)
            self.assertIn(key,seen)
            self.assertEqual(call.live_context("",seen),"")
        def dm(route,prompt,**kwargs):
            self.assertTrue(call.current())
            body=json.loads(prompt)
            work=[r for r in body["your_memory"]["recent_observations"] if r["source"]=="work"]
            self.assertEqual([r["objective"] for r in work if r.get("objective")==objective],[objective])
            self.assertEqual([r["objective"] for r in work if r.get("objective")==other],[other])
            self.assertIn(words,[r["text"] for r in work])
            self.assertIn(other_words,[r["text"] for r in work])
            return json.dumps(dict(action="answer",text="I will check that separately.")),(30,8)
        self.f.owner("message",member_id="coordinator",body="Can you consider this independent question?")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=dm) as model:
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.f.transport,mail_tools=True),"completed")
        model.assert_called_once()
        self.assertNotIn(objective,str(self.f.team.sent))
        self.assertNotIn(other,str(self.f.team.sent))
        self.assertNotIn(words,str(self.f.team.sent))
        call.settle({"seconds":1},final=True)
        call.end_observer(sid,closed=True)
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("Checksum verified."),(30,8))):
            self.assertEqual(cold.run(goal=first)["state"],"completed")
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(second,)).fetchone()[0],"loop_ready")
            self.assertEqual(agent_recall.record_pin(db,key,cold),original)
            self.assertEqual(agent_recall.exact_record(db,key,cold),exact)

    def test_full_window_carries_a_private_cross_source_reflection_on_the_same_paid_turn(self):
        from studio import agent_context, agent_observation_turn, agent_store
        from studio.agent import Agent
        from tests.test_agent_personal_reflections import lesson
        call=self.meeting()
        sid="active-meeting"
        call.begin_observer(sid)
        phrases=[f"Request {i}. "+"Résumé. "*135+f" Deadline {i}." for i in range(3)]
        call.remember_captions(sid,[dict(type=calls.INPUT_COMPLETE,event_id=f"hint{i}",
            start_ms=i*10+1,end_ms=i*10+5,delta=text) for i,text in enumerate(phrases)])
        self.f.owner("message",member_id="coordinator",body="Please check shipping by Friday.")
        self.f.catch()
        goal=self.agent.goal("Review this order.")
        insight="Check the three delivery dates before the Friday dispatch."
        def decide(route,prompt,**kwargs):
            self.assertIn(agent_context.CONTINUATION,kwargs["instructions"])
            rows=json.loads(prompt)["your_memory"]["recent_observations"]
            self.assertLessEqual(len(agent_store.encode(rows).encode()),3600)
            self.assertIn("Please check shipping by Friday.",str(rows))
            meeting=[r for r in rows if r["source"]=="meet_calls"]
            self.assertEqual(len(meeting),3)
            self.assertTrue(any(r.get("excerpt") for r in meeting))
            for i,row in enumerate(meeting):
                self.assertTrue(row["text"].startswith(f"Request {i}."))
                self.assertTrue(row["text"].endswith(f"Deadline {i}."))
            return json.dumps(dict(text="Order reviewed.",reflection=lesson("Dispatch",insight))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            result=self.agent.run(goal=goal,route=experience.ROUTE)
            self.assertEqual(result["state"],"completed")
            self.assertNotIn(insight,str(result))
            self.assertEqual(model.call_count,1)
        fresh=Agent(self.agent.path)
        with fresh.store() as db:
            history=agent_observation_turn.observations(db,fresh,["meet_calls"],limit=8)
        self.assertCountEqual([item["body"]["text"] for item in history],phrases)
        def reply(route,prompt,**kwargs):
            self.assertIn(insight,prompt)
            return json.dumps(dict(action="answer",text="I will check.")),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=reply) as model:
            self.assertEqual(agent_arrival_mail.idle(fresh,self.f.transport,mail_tools=True),"completed")
            self.assertEqual(model.call_count,1)
        self.assertNotIn(insight,str(self.f.team.sent))
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
