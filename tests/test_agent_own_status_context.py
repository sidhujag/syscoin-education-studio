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


    def test_paused_work_context_preserves_bounded_objectives_without_rewriting_own_words(self):
        from studio import agent_context, agent_models, agent_inference, agent_local
        route="llama:objective-context"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=12,payer="own")
        self.agent.prefer(route)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=route,effort="low",steps=5,budget_micros=0))
        objective="Verify the unique release checksum after the meeting"
        second="Investigate the unrelated server build"
        first=self.agent.goal(objective)
        sibling=self.agent.goal(second)
        def pause(goal,text,key):
            with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn(text,
                dict(id=key,name="work_tool",arguments=dict(choice="pause",text="Continue later.",next="keep"))),(30,8))) as mocked:
                self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
            mocked.assert_called_once()
        pause(first,"I will continue after the interruption.","first")
        pause(sibling,"Resume the separate check later.","second")
        pause(first,"I have preserved the progress.","third")
        duplicate="Check the local build metadata"
        third=self.agent.goal(duplicate)
        pause(third,duplicate,"fourth")
        cold=Agent(self.agent.path)
        from studio import agent_recall
        key=agent_recall.work_observation_id(first,0)
        with cold.store() as db:
            self.assertEqual(agent_context.self_status(db,cold.actor,agent_local.now())["status"],"waiting")
            exact=agent_recall.exact_record(db,key,cold)
            original=agent_recall.record_pin(db,key,cold)
            self.assertIn(objective,exact["text"])
            self.assertIn("I will continue after the interruption.",exact["text"])
            items,more=agent_context.recent(db,cold,("work",))
            views=[agent_context.payload(i) for i in items]
            self.assertEqual([r["objective"] for r in views if r.get("objective")==objective],[objective,objective])
            self.assertEqual([r["objective"] for r in views if r.get("objective")==second],[second])
            self.assertEqual({r["text"] for r in views},{"I will continue after the interruption.",
                "Resume the separate check later.","I have preserved the progress.",duplicate})
            self.assertEqual([r.get("objective") for r in views if r["text"]==duplicate],[duplicate])
            selected,_=agent_context.pack([(i,agent_context.payload(i)) for i in items])
            self.assertLessEqual(len(json.dumps([r for _,r in selected],separators=(",",":"),ensure_ascii=False).encode()),3600)
            self.assertEqual(agent_recall.record_pin(db,key,cold),original)
            self.assertEqual(agent_recall.exact_record(db,key,cold),exact)
            self.assertFalse(agent_context.recent(db,cold,("reflection",))[0])
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn("Final comparison finished."),(30,8))):
            self.assertEqual(cold.run(goal=first)["state"],"completed")
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(sibling,)).fetchone()[0],"loop_ready")
            self.assertEqual(agent_recall.exact_record(db,key,cold),exact)


    def test_tight_private_context_keeps_objective_on_each_selectable_work_source(self):
        from studio import agent_inference, agent_models
        route="llama:packed-objective"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=5,payer="own")
        self.agent.prefer(route)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0))
        objective="Verify the unique release checksum following the interruption"
        goal=self.agent.goal(objective)
        for key,text in (("short","Pause for now."),("long","This is another detailed note about progress. "*24)):
            reply=agent_models.NativeTurn(text,dict(id=key,name="work_tool",
                arguments=dict(choice="pause",text="Continue later.",next="keep")))
            with patch.object(agent_models,"complete",return_value=(reply,(30,8))) as model:
                self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
            model.assert_called_once()
        cold=Agent(self.agent.path)
        with cold.store() as db:
            rows,_=agent_context.recent(db,cold,("work",))
            entries=[(r,agent_context.payload(r)) for r in rows]
            self.assertEqual(len(entries),2)
            for budget in (400,500,600,700):
                with self.subTest(budget=budget):
                    selected,omitted=agent_context.pack(entries,budget=budget)
                    self.assertTrue(omitted)
                    (_,record),=selected
                    self.assertEqual((record["text"],record.get("objective")),("Pause for now.",objective))
                    self.assertLessEqual(len(json.dumps([record],ensure_ascii=False,separators=(",",":")).encode()),budget)
            # A prior small context item reduces the remaining room before
            # the two work sources compete, without changing either source.
            prefix=dict(source="reflection",text="Prior bounded context.")
            selected,omitted=agent_context.pack([("earlier",prefix),*entries],budget=500)
            self.assertTrue(omitted)
            self.assertEqual(selected[0],("earlier",prefix))
            self.assertEqual(selected[1][1].get("objective"),objective)
            self.assertEqual(selected[1][1]["text"],"Pause for now.")
            from studio import agent_recall
            for row,record in entries:
                exact=agent_recall.exact_record(db,row["id"],cold)
                self.assertIn(objective,exact["text"])
                self.assertIn(record["text"],exact["text"])


    def test_work_objective_is_independent_of_response_and_private_text(self):
        from studio import agent_recall
        meta=dict(goal="work-id",source_kind="clarification")
        for objective,private,answer in (("sync","Keep this note","Continue asynchronously."),
                                          ("art","Restart after lunch.","Is the draft ready?"),
                                          ("Measure latency","Measure latency","Measure latency")):
            with self.subTest(objective=objective):
                view=agent_recall.work_text((objective,private,answer),meta)
                self.assertEqual(view,dict(objective=objective,own_private_text=private,text=answer))

    def test_work_objective_survives_a_later_excerpt_of_authored_prose(self):
        from studio import agent_inference, agent_models, agent_recall
        route="llama:objective-middle"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=6,payer="own")
        self.agent.prefer(route)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0))
        objective="Verify the unique release checksum after the meeting"
        middle="Earlier detail. "*25+objective+". "+"Later detail. "*24
        edge=objective+". "+"Later detail. "*48
        for tag,prose,needs_field in (("middle",middle,True),("edge",edge,False)):
            with self.subTest(tag=tag):
                goal=self.agent.goal(objective)
                reply=agent_models.NativeTurn(prose,dict(id=tag,name="work_tool",
                    arguments=dict(choice="pause",text="Continue later.",next="keep")))
                with patch.object(agent_models,"complete",return_value=(reply,(30,8))) as model:
                    self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
                model.assert_called_once()
                key=agent_recall.work_observation_id(goal,0)
                with self.agent.store() as db:
                    rows,_=agent_context.recent(db,self.agent,("work",))
                    row,=[r for r in rows if r["id"]==key]
                    view=agent_context.payload(row)
                    self.assertEqual(view["text"],prose)
                    self.assertEqual(objective in agent_context._excerpt(view["text"]),not needs_field)
                    selected,omitted=agent_context.pack([(row,view)],budget=875)
                    (_,packed),=selected
                    self.assertTrue(omitted)
                    self.assertTrue(packed["excerpt"])
                    self.assertEqual(packed.get("objective"),objective)
                    self.assertTrue(objective in packed["text"] or packed.get("objective")==objective)
                    exact=agent_recall.exact_record(db,key,self.agent)
                    self.assertIn(prose,exact["text"])
                    self.assertIn(objective,exact["text"])
                    self.assertEqual(agent_recall.record_pin(db,key,self.agent),row["body_stamp"].stamp)


    def test_short_objective_remains_labelled_independent_of_own_words(self):
        from studio import agent_inference, agent_models, agent_recall
        route="llama:objective-whole"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=6,payer="own")
        self.agent.prefer(route)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0))
        for objective,prose,expected in (("art","Restart after lunch.","art"),
                ("sync","Continue asynchronously.","sync"),("Exact next step","Exact next step","Exact next step")):
            with self.subTest(objective=objective):
                goal=self.agent.goal(objective)
                reply=agent_models.NativeTurn(prose,dict(id="pause",name="work_tool",
                    arguments=dict(choice="pause",text="Continue later.",next="keep")))
                with patch.object(agent_models,"complete",return_value=(reply,(30,8))) as model:
                    self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
                model.assert_called_once()
                cold=Agent(self.agent.path)
                key=agent_recall.work_observation_id(goal,0)
                with cold.store() as db:
                    rows,_=agent_context.recent(db,cold,("work",))
                    row,=[r for r in rows if r["id"]==key]
                    view=agent_context.payload(row)
                    self.assertEqual(view["text"],prose)
                    self.assertEqual(view.get("objective"),expected)
                    selected,_=agent_context.pack([(row,view)],budget=500)
                    (_,packed),=selected
                    self.assertEqual(packed["text"],prose)
                    self.assertEqual(packed.get("objective"),expected)
                    exact=agent_recall.exact_record(db,key,cold)
                    self.assertIn("Work objective\n"+objective,exact["text"])
                    self.assertEqual(agent_recall.record_pin(db,key,cold),row["body_stamp"].stamp)

    def test_active_and_saved_objectives_share_a_bounded_source_label(self):
        from studio import agent_recall
        for value in ("a"*512,"b"*513,"棚卸記録"*43,"🔭"*151,"Check the invoice. "*50):
            with self.subTest(size=len(value.encode())):
                with self.agent.store(write=True) as db:
                    db.execute("UPDATE goals SET objective=? WHERE id=?",(value,self.current))
                active,=self.view()["active_objectives"]
                saved=agent_recall.work_text((value,value,"Continue later."),dict(goal=self.current,source_kind="proposal"))
                label=saved["objective"]
                self.assertEqual(active["text"],label)
                self.assertLessEqual(len(label.encode()),512)
                self.assertEqual(saved["text"],"Continue later.")
                for record in (active,saved):
                    self.assertEqual(record.get("excerpt",False),len(value.encode())>512)
                if len(value.encode())>512:
                    start,end=label.split(" … ")
                    self.assertTrue(start and end and " ".join(value.split()).startswith(start) and " ".join(value.split()).endswith(end))
                else:
                    self.assertEqual(label,value)

    def test_padded_legal_objective_keeps_its_content_and_exact_source(self):
        from studio import agent_inference, agent_models, agent_recall
        route="llama:padded-objective"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
            db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(self.current,))
        self.agent.prefer(route)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0))
        for value,label in ((" "*260+"Review checksum"+" "*260,"Review checksum"),
                            ("　"*100+"棚卸記録"+"　"*100,"棚卸記録"),
                            ("A"+" "*260+"Review checksum"+" "*260+"Z","A Review checksum Z"),
                            ("A"+"\n"*260+"Review checksum"+"\n"*260+"Z","A Review checksum Z"),
                            ("A"+"\u00a0"*140+"Review checksum"+"\u00a0"*140+"Z","A Review checksum Z"),
                            ("A"+"　"*100+"棚卸記録"+"　"*100+"Z","A 棚卸記録 Z"),
                            (" Short exact label "," Short exact label ")):
            with self.subTest(size=len(value.encode())):
                goal=self.agent.goal(value)
                with self.agent.store(write=True) as db:
                    self.assertEqual(db.execute("SELECT objective FROM goals WHERE id=?",(goal,)).fetchone()[0],value)
                observed=[]
                reply=agent_models.NativeTurn("Continue later.",dict(id="pause",name="work_tool",
                    arguments=dict(choice="pause",text="Continue later.",next="keep")))
                def complete(*args,**kwargs):
                    observed.extend(self.view()["active_objectives"])
                    return reply,(30,8)
                with patch.object(agent_models,"complete",side_effect=complete) as model:
                    self.assertEqual(self.agent.run(goal=goal)["state"],"ready")
                model.assert_called_once()
                active,=observed
                self.assertEqual(active["text"],label)
                self.assertEqual(active.get("excerpt",False),label!=value)
                cold=Agent(self.agent.path)
                key=agent_recall.work_observation_id(goal,0)
                with cold.store() as db:
                    exact=agent_recall.exact_record(db,key,cold)
                    pin=agent_recall.record_pin(db,key,cold)
                    self.assertIn("Work objective\n"+value,exact["text"])
                    rows,_=agent_context.recent(db,cold,("work",))
                    row,=[r for r in rows if r["id"]==key]
                    view=agent_context.payload(row)
                    self.assertEqual((view["objective"],view["text"]),(label,"Continue later."))
                    self.assertEqual(view.get("excerpt",False),label!=value)
                    selected,_=agent_context.pack([(row,view)],budget=875)
                    (_,packed),=selected
                    self.assertEqual(packed["objective"],active["text"])
                    self.assertEqual(agent_recall.record_pin(db,key,cold),pin)
                    self.assertEqual(row["body_stamp"].stamp,pin)
                    self.assertEqual(agent_recall.exact_record(db,key,cold),exact)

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
