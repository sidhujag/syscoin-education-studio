"""Current own work is a local fact, not a second memory or a new decision."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from studio import agent_context, agent_live_sdk
from studio.agent import Agent


class OwnStatus(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Rowan")
        self.now=1700000000
        self.current=self.agent.goal("Current local work")
        self.sibling=self.agent.goal("Sibling report review")
        self.scheduled=self.agent.goal("Later local consideration")
        self.done=self.agent.goal("Already completed work")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                       ("fictional-current-token",self.now+300,self.current))
            db.execute("UPDATE goals SET deadline=? WHERE id=?",(self.now+900,self.scheduled))
            db.execute("UPDATE goals SET state='completed' WHERE id=?",(self.done,))
            db.execute("UPDATE goals SET brief=?,arguments=?,reason=?,result=? WHERE id=?",
                       ("private brief",'"private tool arguments"',"private reason","private result",self.sibling))

    def view(self,goal=""):
        with self.agent.store() as db:
            return agent_context.self_status(db,self.agent.actor,self.now,goal)

    def test_actual_active_work_switch_and_schedule_without_reporter_or_private_arguments(self):
        initial=self.view(self.current)
        self.assertEqual(initial,{"source":"actor_local_activity","status":"working"})
        self.assertIn("Current local work",str(self.view()["active_objectives"]))
        # Scheduled and merely queued goals are not a second task listing.
        self.assertNotIn("Later local consideration",str(self.view()))
        self.assertNotIn("Sibling report review",str(self.view()))
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                       ("fictional-sibling-token",self.now+300,self.sibling))
        both=self.view()
        self.assertEqual(both["status"],"working")
        self.assertCountEqual([r["text"] for r in both["active_objectives"]],
                              ["Current local work","Sibling report review"])
        self.assertEqual(self.view(self.current)["active_objectives"],[{"text":"Sibling report review"}])
        # Completing one worker's task never overwrites the independent sibling.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.current,))
        self.assertEqual(self.view()["active_objectives"],[{"text":"Sibling report review"}])
        # Another ordinary task starts while the older lease expires.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET deadline=? WHERE id=?",(self.now-1,self.sibling))
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",
                       ("fictional-new-token",self.now+300,self.scheduled))
        self.assertEqual(self.view()["active_objectives"],[{"text":"Later local consideration"}])
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.scheduled,))
        self.assertEqual(self.view(),{"source":"actor_local_activity","status":"waiting"})
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.sibling,))
        self.assertEqual(self.view(),{"source":"actor_local_activity","status":"idle"})
        with self.agent.store(write=True) as db:
            db.execute("UPDATE person SET paused=1")
        self.assertEqual(self.view(),{"source":"actor_local_activity","status":"paused"})
        for secret in ("fictional-current-token","fictional-sibling-token","private brief","private tool arguments","private reason","private result"):
            self.assertNotIn(secret,str(both))
        with self.agent.store() as db:
            self.assertIsNone(agent_context.self_status(db,"another-actor",self.now))

    def test_own_route_allowance_uses_actual_window_peer_reserve_and_no_private_payer_data(self):
        from studio import agent_inference as ai
        route="openai:synthetic-allowance"
        same="openai:synthetic-alternative"
        live="openai:synthetic-live"
        payer="other-private-payer-label"
        actor=self.agent.actor
        with patch.dict("os.environ",TEST_PERSONAL_MODEL="fictional-synthetic-key"):
            with self.agent.store(write=True) as db:
                for name in (route,same):
                    ai.grant(db,actor,route=name,payer=payer,private=True,calls=6,
                        budget_micros=100000,input_rate=1000,output_rate=1000,
                        peer_calls=3,peer_budget_micros=20000,key_env="TEST_PERSONAL_MODEL")
                ai.grant(db,actor,route=live,payer="private-live-payer",private=True,provider_managed=True,
                    input_rate=1000,output_rate=1000,key_env="TEST_PERSONAL_MODEL")
                # Actual accounting shape: one peer charge, one other ordinary
                # charge on the same payer, and a much older settled charge.
                def add(request,who,payer,when,state,cost,reserve,peer=0):
                    db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,kind,started,ended,state,cost,reserve,peer_reply)
                        VALUES(?,?,?,'ordinary',?,?,?,?,?,?)""",
                        (who,request,payer,when,when if state!='unknown' else None,state,cost,reserve,peer))
                add("peer",actor,payer,self.now-10,"completed",1000,0,1)
                add("other","unrelated-actor",payer,self.now-9,"completed",2000,0)
                add("expired",actor,payer,self.now-86401,"completed",9000,0)
                add("separate","unrelated-actor","other-unrelated",self.now-1,"completed",8000,0)
                memo={}
                with patch.object(ai,"_window",wraps=ai._window) as windows:
                    own=ai.own_allowance(db,actor,self.now,route=route,peer_reply=True,cache=memo)
                    self.assertEqual(own,{route:dict(remaining_calls=2,remaining_micros=19000,state="ready")})
                    self.assertEqual(ai.own_allowance(db,actor,self.now,route=same,cache=memo),
                        {same:dict(remaining_calls=4,remaining_micros=97000,state="ready")})
                    selected=ai.choose(db,actor,route=route,context="private",peer_reply=True,
                        now=self.now,input_bound=100,_payer_windows=memo)
                    self.assertTrue(selected["available"])
                    self.assertEqual(selected["remaining_calls"],2)
                    self.assertEqual(windows.call_count,2)
                for hidden in (payer,"unrelated-actor","other-unrelated","fictional-synthetic-key"):
                    self.assertNotIn(hidden,str(own))
                self.assertEqual(ai.own_allowance(db,"unrelated-actor",self.now,route=route),{})
                add("old-unknown",actor,payer,self.now-90000,"unknown",None,500)
                held=ai.own_allowance(db,actor,self.now,route=route)[route]
                self.assertEqual(held,dict(remaining_calls=3,remaining_micros=96500,state="awaiting_receipt"))
                add("active-live",actor,"private-live-payer",self.now-1,"unknown",None,0)
                limits=ai.own_allowance(db,actor,self.now,route=route,live_route=live)
                self.assertEqual(limits[live],dict(remaining_calls=None,remaining_micros=None,state="awaiting_receipt"))
                self.assertEqual(limits[route],held)
                # The accepted handshake settles the provider-managed run,
                # without making another active opening eligible.
                from studio import agent_live
                agent_live._install(db)
                db.execute("UPDATE agent_model_runs SET state='completed',ended=? WHERE request_id=?",
                           (self.now,"active-live"))
                db.execute("INSERT INTO agent_live_calls(ticket,request,state,expires) VALUES(?,?,?,?)",
                           ("synthetic-ticket","active-live","open",self.now+60))
                def live_state():
                    return ai.own_allowance(db,actor,self.now,route=route,live_route=live)[live]["state"]
                self.assertEqual(live_state(),"active_session")
                db.execute("UPDATE agent_live_calls SET state='ready'")
                self.assertEqual(live_state(),"active_session")
                db.execute("UPDATE agent_live_calls SET state='unknown',expires=?",(self.now-90000,))
                self.assertEqual(live_state(),"active_session")
                db.execute("UPDATE agent_live_calls SET state='open'")
                self.assertEqual(live_state(),"ready")
                db.execute("UPDATE agent_live_calls SET state='ended',expires=?",(self.now+60,))
                self.assertEqual(live_state(),"ready")
                ai.grant(db,actor,route=route,payer=payer,private=True,calls=3,budget_micros=100000,
                    input_rate=1000,output_rate=1000,key_env="TEST_PERSONAL_MODEL")
                self.assertEqual(ai.own_allowance(db,actor,self.now,route=route)[route]["state"],"exhausted")
                ai.revoke(db,actor,route)
                self.assertEqual(ai.own_allowance(db,actor,self.now,route=route),{route:{"state":"unavailable"}})

    def test_fresh_idle_is_implicit_but_working_to_idle_is_a_real_update(self):
        def status():
            with self.agent.store() as db:
                return agent_context.self_status_text(db,self.agent.actor,self.now)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed',lease='',deadline=0")
        self.assertEqual(status(),agent_context.IDLE_ACTIVITY)
        live=SimpleNamespace(send=AsyncMock(return_value=None))
        outside=AsyncMock(side_effect=AssertionError("Private status sent to the room"))
        relay=agent_live_sdk._Relay(SimpleNamespace(context="private",media=None,self_status=status,
            current=lambda:True),live,outside,set(),"synthetic-local-session")
        async def exercise():
            await relay._refresh_self()
            live.send.assert_not_called()
            self.assertEqual(agent_context.activity_change(status()),"")
            with self.agent.store(write=True) as db:
                db.execute("UPDATE goals SET state='ready',lease=?,deadline=? WHERE id=?",
                    ("synthetic-current",self.now+60,self.current))
            working=status()
            self.assertIn('"status":"working"',working)
            self.assertEqual(agent_context.activity_change(working),working)
            await relay._refresh_self()
            self.assertEqual(live.send.call_count,1)
            with self.agent.store(write=True) as db:
                db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.current,))
            self.assertEqual(status(),agent_context.IDLE_ACTIVITY)
            await relay._refresh_self()
            self.assertEqual(live.send.call_count,2)
            self.assertEqual(live.send.call_args.args[0]["content"],agent_context.IDLE_ACTIVITY)
            await relay._refresh_self()
            self.assertEqual(live.send.call_count,2)
        asyncio.run(exercise())
        outside.assert_not_called()

    def test_native_stream_only_updates_changed_private_status_without_a_response(self):
        def status():
            with self.agent.store() as db:
                return agent_context.self_status_text(db,self.agent.actor,self.now)
        current=[True]
        live=SimpleNamespace(send=AsyncMock(return_value=None))
        outside=AsyncMock(side_effect=AssertionError("Private status sent to the room"))
        grant=SimpleNamespace(context="private",media=None,self_status=status,current=lambda:current[0])
        relay=agent_live_sdk._Relay(grant,live,outside,set(),"synthetic-local-session")
        async def exercise():
            await relay._refresh_self()
            first=len(live.send.call_args_list)
            self.assertGreater(first,0)
            await relay._refresh_self()
            self.assertEqual(len(live.send.call_args_list),first)
            with self.agent.store(write=True) as db:
                db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.current,))
            await relay._refresh_self()
            self.assertGreater(len(live.send.call_args_list),first)
            after=len(live.send.call_args_list)
            current[0]=False
            with self.agent.store(write=True) as db:
                db.execute("UPDATE goals SET state='completed' WHERE id=?",(self.sibling,))
            await relay._refresh_self()
            self.assertEqual(len(live.send.call_args_list),after)
        asyncio.run(exercise())
        frames=[call.args[0] for call in live.send.call_args_list]
        self.assertTrue(all(frame["type"]=="session.thinking.append" and frame["event_id"].startswith("hint-") for frame in frames))
        self.assertNotIn("fictional-current-token",str(frames))
        outside.assert_not_called()
