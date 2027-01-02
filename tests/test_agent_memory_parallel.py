"""Cold operator slots, private reminders and scripted provider receipts only."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_cloud, agent_inference as ai, agent_local, agent_memory, agent_models, agent_parallel
from studio import agent_recall, agent_worker
from studio.agent import Agent
from tests import test_agent_operator_accounts as accounts, test_agent_personal_reflections as memory
from tests.test_agent_model_pool import MODEL, OTHER, PROMPT
from tests.provider_fixtures import reply, response


BRIEF = "Linking failed."
NOTE = "Compare both staging archives before the production review."


def answer():
    lesson = memory.lesson("Archive", "Check the linker first.",feeling="",performance=None)
    return reply(response(usage=accounts.USAGE,output=[
        dict(type="message",role="assistant",status="completed",phase="final_answer",
             content=[dict(type="output_text",text="Linking")]),
        dict(type="function_call",status="completed",call_id="archive",
             name="remember_reflection",arguments=json.dumps(lesson))]))


def bound(packet,names=("write_notepad","local_file","remember_reflection")):
    functions=packet.get("tools")
    assert [f["name"] for f in functions or ()]==list(names)
    return len(ai._json([packet["input"],packet.get("instructions",""),functions]).encode())+512


class ParallelMemory(TestCase):
    def setUp(self):
        f = self.f = accounts.Accounts()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.a, self.client, self.pool = f.a, f.client, f.f
        note = self.a.remember(NOTE)
        self.a.memory(enabled=True, profile=memory.PROFILE, core=[note])

    def grant(self, *, budget=25, payer="builds"):
        self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=budget)
        self.pool.grant(self.a,OTHER,private=True,payer=payer,budget_micros=budget)
        self.a.prefer(MODEL)

    def offer(self, **options):
        self.goal = self.a.goal(PROMPT,text=BRIEF,**options)
        with self.a.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
            original = agent_local._prompt(db,row)
            size = len(ai._json([original,"",None]).encode()) + 512
            plain = ai.choose(db,self.a.actor,context=row["context"],input_bound=size)
            self.assertEqual(plain["route"],MODEL)
            changes = db.total_changes
            with patch.object(agent_memory,"compact",side_effect=AssertionError("Preview must be read only.")):
                choice = agent_parallel._offer(db,self.a,row)
            self.assertEqual(db.total_changes,changes)
        self.client.request.assert_not_called()
        return choice

    def runs(self):
        with self.a.store() as db:
            return [dict(row) for row in db.execute("SELECT * FROM agent_model_runs")]

    def verify(self, option, route, dispatches):
        records = self.client.request.call_args_list
        self.assertEqual(len(records),dispatches)
        packet = json.loads(records[0].kwargs["body"])
        self.assertEqual(packet["model"],route.partition(":")[2])
        self.assertEqual(len({r.kwargs["body"] for r in records}),1)
        self.assertIn(memory.PROFILE,packet["input"])
        self.assertIn(NOTE,packet["input"])
        size = bound(packet)
        run, = self.runs()
        self.assertEqual((run["route"],run["payer"],run["cost"],run["dispatches"]),
                         (route,"builds",7,dispatches))
        with self.a.store() as db:
            rates = db.execute("SELECT * FROM agent_model_grants WHERE route=?",(route,)).fetchone()
            reserve = ai._price(rates,size,packet["max_output_tokens"])
            self.assertEqual(tuple(ai._window(db,"builds",agent_local.now())),(dispatches,7,0))
        self.assertEqual((option["reserve_micros"],run["reserve"]),(reserve,reserve))
        self.assertEqual(self.f.auth(),["Bearer "+key for key in accounts.KEYS[:dispatches]])
        cold = Agent(self.a.path)
        self.assertEqual(cold.run(goal=self.goal)["text"],"Linking")
        self.assertEqual(len(cold.reflections()),1)
        self.assertEqual(self.client.request.call_count,dispatches)

    def test_reflection_price_selects_the_cheaper_route_before_the_lease(self):
        self.grant()
        offered,option = self.offer()
        self.assertEqual(option["route"],OTHER)
        self.a.goal("Separate question",text=BRIEF)
        self.assertEqual(agent_parallel.choose(self.a,2),[offered])
        self.client.getresponse.return_value = answer()
        self.assertEqual(offered.run(),"completed")
        self.verify(option,OTHER,1)

    def test_affordable_preference_kept_with_actual_augmented_reserve(self):
        self.grant(budget=500)
        offered,option = self.offer()
        self.assertEqual(option["route"],MODEL)
        self.client.getresponse.return_value = answer()
        self.assertEqual(offered.run(),"completed")
        self.verify(option,MODEL,1)

    def test_exact_augmented_ceiling_fits_and_one_micro_less_replans(self):
        self.grant(budget=500)
        _,option = self.offer()
        price = option["reserve_micros"]
        for cap,expected in ((price,MODEL),(price-1,OTHER)):
            self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=cap)
            with self.a.store() as db:
                row = db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
                offered,option = agent_parallel._offer(db,self.a,row)
                self.assertEqual(option["route"],expected)
        self.client.getresponse.return_value = answer()
        self.assertEqual(offered.run(),"completed")
        self.verify(option,OTHER,1)

    def cold_wake_after_expiry(self):
        self.grant(budget=500)
        goal = self.a.goal("Archive",text=BRIEF)
        self.client.getresponse.side_effect = [answer(),answer()]
        self.assertEqual(self.a.run()["state"],"completed")
        lesson, = self.a.reflections()
        self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=self.runs()[0]["reserve"])
        self.a.goal("Archive",text=BRIEF)
        earlier, = agent_parallel.choose(self.a,2)
        future = lesson["last_used"] + 70 * agent_memory.DAY
        output = StringIO()
        with patch.object(agent_local,"now",return_value=future), patch.object(
                agent_cloud,"deployment",return_value=nullcontext(self.pool.fleet)), redirect_stdout(output):
            self.assertEqual(earlier.run(),"ready")
            self.assertEqual(agent_parallel.choose(self.a,2),[])
            self.assertEqual(self.a.reflections(),[lesson])
            self.assertEqual(agent_worker.main(["alpha","--parallel","2"]),0)
        self.assertEqual(json.loads(output.getvalue())["states"],["completed"])
        first,second = self.runs()
        self.assertEqual(self.client.request.call_count,2)
        self.assertEqual([(r["payer"],r["dispatches"],r["cost"]) for r in (first,second)],
                         [("builds",1,7),("builds",1,7)])
        packet = json.loads(self.client.request.call_args.kwargs["body"])
        self.assertNotIn("Check the linker first.",packet["input"])
        return goal,first,second,packet

    def test_expired_lesson_does_not_strand_a_goal_on_the_first_cold_wake(self):
        goal,first,second,packet = self.cold_wake_after_expiry()
        # The personal lesson expired. Its independently retained work still costs input.
        work, = json.loads(packet["input"])["your_memory"]["recent_observations"]
        self.assertEqual((work["source"],work["id"],work["audience"],work["text"]),
                         ("work",goal,"agent_private","Linking"))
        size = bound(packet)
        with self.a.store() as db:
            prices = {r["route"]:ai._price(r,size,packet["max_output_tokens"])
                      for r in db.execute("SELECT * FROM agent_model_grants WHERE payer='builds'")}
        self.assertGreater(prices[MODEL],first["reserve"])
        self.assertLessEqual(prices[OTHER],first["reserve"])
        self.assertEqual((second["route"],second["reserve"]),(OTHER,prices[OTHER]))

    def test_expired_lesson_without_recent_work_keeps_the_original_price(self):
        with patch.object(agent_recall,"recent_work",return_value=()):
            _,first,second,packet = self.cold_wake_after_expiry()
        self.assertNotIn("recent_observations",json.loads(packet["input"])["your_memory"])
        self.assertEqual((second["route"],second["reserve"]),(MODEL,first["reserve"]))

    def test_next_account_uses_the_same_model_prompt_and_reservation(self):
        self.grant()
        offered,option = self.offer()
        chosen, = agent_parallel.choose(self.a,2)
        self.assertEqual(chosen,offered)
        self.client.getresponse.side_effect = [reply(accounts.BUSY,503),answer()]
        self.assertEqual(chosen.run(),"completed")
        self.verify(option,OTHER,2)

    def test_another_payer_cannot_fund_an_unaffordable_reflection(self):
        self.grant(payer="separate")
        self.assertIsNone(self.offer())
        self.assertEqual(agent_parallel.choose(self.a,2),[])
        self.assertEqual(self.a.run(goal=self.goal)["state"],"held")
        self.client.request.assert_not_called()
        self.assertFalse(self.runs())

    def test_minimal_context_does_not_pay_for_a_reflection(self):
        self.check_plain("minimal")

    def test_disabled_memory_keeps_the_original_private_prompt_and_price(self):
        self.a.memory(enabled=False)
        self.check_plain("private")

    def check_plain(self, context):
        # Discover the actual private menu quote without changing the goal.
        # Minimal context still uses the original small ceiling.
        self.grant(budget=500 if context=="private" else 25)
        offered,option = self.offer(context=context)
        self.assertEqual(option["route"],MODEL)
        if context=="private":
            cap=option["reserve_micros"]
            self.assertGreater(cap,25)
            self.grant(budget=cap)
            with self.a.store() as db:
                row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
                offered,option=agent_parallel._offer(db,self.a,row)
            self.assertEqual(option["route"],MODEL)
            self.assertLessEqual(option["reserve_micros"],cap)
            self.client.request.assert_not_called()
            self.assertFalse(self.runs())
        self.client.getresponse.return_value = accounts.success()
        self.assertEqual(offered.run(),"completed")
        packet = json.loads(self.client.request.call_args.kwargs["body"])
        self.assertEqual(packet["input"],PROMPT+"\n"+BRIEF)
        self.assertNotIn("text",packet)
        size=bound(packet,("local_file",) if context=="private" else ())
        with self.a.store() as db:
            rates=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(MODEL,)).fetchone()
            self.assertEqual(option["reserve_micros"],ai._price(rates,size,packet["max_output_tokens"]))
        self.assertEqual(option["reserve_micros"],self.runs()[0]["reserve"])
        if context=="private":
            self.assertIn('"status":"working"',packet["instructions"])
            self.assertIn('"allowance"',packet["instructions"])
        else:
            self.assertNotIn('Current own local activity',packet.get("instructions",""))

    def test_disabled_private_quote_replans_at_the_actual_budget_edge(self):
        self.a.memory(enabled=False)
        self.grant()
        # Quote the full actual private menu before testing its exact edge.
        self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=500)
        _,full=self.offer()
        price=full["reserve_micros"]
        self.assertEqual(full["route"],MODEL)
        self.assertGreater(price,25)  # The former private budget now requires fallback.
        for cap in (16,17,20,25,price,price-1):
            self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=cap)
            with self.a.store() as db:
                row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
                self.assertEqual(row["lease"],"")
                offered,option=agent_parallel._offer(db,self.a,row)
                self.assertEqual(option["route"],MODEL if cap==price else OTHER)
                self.assertLessEqual(option["reserve_micros"],cap)
            self.assertFalse(self.runs())
            self.client.request.assert_not_called()
        self.client.getresponse.return_value=accounts.success()
        self.assertEqual(offered.run(),"completed")
        packet=json.loads(self.client.request.call_args.kwargs["body"])
        self.assertEqual(packet["model"],OTHER.partition(":")[2])
        self.assertEqual(packet["input"],PROMPT+"\n"+BRIEF)
        with self.a.store() as db:
            rates=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(OTHER,)).fetchone()
            reserve=ai._price(rates,bound(packet,("local_file",)),packet["max_output_tokens"])
        self.assertEqual((option["reserve_micros"],self.runs()[0]["reserve"]),(reserve,reserve))
        self.assertEqual(self.runs()[0]["dispatches"],1)
        self.client.request.assert_called_once()

    def check_selected_route_allowance(self,*,enabled,parallel,anchor_tighter=False):
        self.a.memory(enabled=enabled)
        self.pool.grant(self.a,MODEL,private=True,input_rate=20,budget_micros=18,
                        calls=4 if anchor_tighter else 23)
        self.pool.grant(self.a,OTHER,private=True,budget_micros=500 if anchor_tighter else 18,
                        calls=23 if anchor_tighter else 6)
        self.a.prefer(MODEL)
        self.goal=self.a.goal(PROMPT,text=BRIEF)
        with self.a.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
            offered,option=agent_parallel._offer(db,self.a,row)
            self.assertEqual(option["route"],OTHER)
            self.assertEqual(option["remaining_calls"],4 if anchor_tighter else 6)
        self.client.request.assert_not_called()
        self.client.getresponse.return_value=answer() if enabled else accounts.success()
        result=offered.run() if parallel else self.a.run(goal=self.goal)["state"]
        self.assertEqual(result,"completed")
        self.client.request.assert_called_once()
        packet=json.loads(self.client.request.call_args.kwargs["body"])
        self.assertEqual(packet["model"],OTHER.partition(":")[2])
        line=next(x for x in packet["instructions"].splitlines() if x.startswith("Current own local activity: "))
        status,_=json.JSONDecoder().raw_decode(line.removeprefix("Current own local activity: "))
        self.assertEqual(status["allowance"],{OTHER:dict(remaining_calls=4 if anchor_tighter else 6,
                                                        remaining_micros=18,state="ready")})
        self.assertEqual(status["status"],"working")
        self.assertEqual(NOTE in packet["input"],enabled)
        with self.a.store() as db:
            rates=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(OTHER,)).fetchone()
            reserve=ai._price(rates,bound(packet,("write_notepad","local_file","remember_reflection") if enabled else ("local_file",)),packet["max_output_tokens"])
        self.assertEqual((option["reserve_micros"],self.runs()[0]["reserve"]),(reserve,reserve))
        self.assertLessEqual(reserve,18)

    def test_selected_route_allowance_ordinary_memory_enabled(self):
        self.check_selected_route_allowance(enabled=True,parallel=False)

    def test_selected_route_allowance_ordinary_memory_disabled(self):
        self.check_selected_route_allowance(enabled=False,parallel=False)

    def test_selected_route_allowance_parallel_memory_enabled(self):
        self.check_selected_route_allowance(enabled=True,parallel=True)

    def test_selected_route_allowance_parallel_memory_disabled(self):
        self.check_selected_route_allowance(enabled=False,parallel=True)

    def test_selected_route_allowance_keeps_tighter_original_anchor(self):
        self.check_selected_route_allowance(enabled=True,parallel=True,anchor_tighter=True)

    def check_personal_replan_allowance(self,*,enabled,anchor_tighter=False):
        self.a.memory(enabled=enabled)
        self.pool.grant(self.a,MODEL,private=True,input_rate=1000,budget_micros=150,
                        calls=4 if anchor_tighter else 23)
        self.pool.grant(self.a,OTHER,private=True,budget_micros=1000 if anchor_tighter else 150,
                        calls=23 if anchor_tighter else 6)
        self.a.prefer(MODEL)
        self.goal=self.a.goal(PROMPT,text=BRIEF)
        self.client.request.assert_not_called()
        self.client.getresponse.return_value=accounts.success()
        result=self.a.run(goal=self.goal,decide=True)
        self.assertEqual(result["state"],"completed")
        self.client.request.assert_called_once()
        packet=json.loads(self.client.request.call_args.kwargs["body"])
        self.assertEqual(packet["model"],OTHER.partition(":")[2])
        line=next(x for x in packet["instructions"].splitlines() if x.startswith("Current own local activity: "))
        status,_=json.JSONDecoder().raw_decode(line.removeprefix("Current own local activity: "))
        self.assertEqual(status["allowance"],{OTHER:dict(remaining_calls=4 if anchor_tighter else 6,
                                                        remaining_micros=150,state="ready")})
        self.assertEqual(status["status"],"working")
        body=json.loads(packet["input"])
        self.assertEqual(body["affordable_now"],{MODEL:0,OTHER:1})
        self.assertEqual(body["price_rank"],{MODEL:2,OTHER:1})
        self.assertEqual(NOTE in packet["input"],enabled)
        names=("prefer_next_model","request_input","stop_goal")
        if enabled:names+=("write_notepad","local_file","remember_reflection")
        else:names+=("local_file",)
        with self.a.store() as db:
            rates=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(OTHER,)).fetchone()
            reserve=ai._price(rates,bound(packet,names),packet["max_output_tokens"])
        run,=self.runs()
        self.assertEqual((run["route"],run["reserve"],run["dispatches"]),(OTHER,reserve,1))
        self.assertLessEqual(reserve,150)
        self.assertEqual(Agent(self.a.path).run(goal=self.goal,decide=True)["state"],"completed")
        self.client.request.assert_called_once()

    def test_personal_replan_allowance_memory_enabled(self):
        self.check_personal_replan_allowance(enabled=True)

    def test_personal_replan_allowance_memory_disabled(self):
        self.check_personal_replan_allowance(enabled=False)

    def test_personal_replan_allowance_keeps_tighter_original_anchor(self):
        self.check_personal_replan_allowance(enabled=True,anchor_tighter=True)

    def test_actual_reminder_menu_and_other_own_lease_are_priced_before_dispatch(self):
        from studio import agent_reminders
        self.grant(budget=500)
        self.goal=self.a.goal(PROMPT,text=BRIEF)
        other=self.a.goal("Unrelated active verification",text="Fictional evidence")
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            self.a.continuation(dict(route=MODEL,effort="low",steps=4,budget_micros=500))
            with self.a.store(write=True) as db:
                db.execute("UPDATE goals SET lease='other-local-lease',deadline=? WHERE id=?",(now+300,other))
                generation,_=agent_reminders.approval(db,self.a.actor)
                timer=agent_reminders.schedule(db,self.a.actor,generation,"quote-fixture",dict(at=now+60,reason="Revisit this source"),now=now)
            with self.a.store() as db:
                row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
                self.assertEqual(row["lease"],"")
                before=db.total_changes
                offered,option=agent_parallel._offer(db,self.a,row)
                self.assertEqual(db.total_changes,before)
            self.client.request.assert_not_called()
            self.client.getresponse.return_value=answer()
            self.assertEqual(offered.run(),"completed")
        packet=json.loads(self.client.request.call_args.kwargs["body"])
        size=bound(packet,("schedule_reminder","cancel_reminder","write_notepad","local_file","remember_reflection"))
        cancellation=next(f for f in packet["tools"] if f["name"]=="cancel_reminder")
        self.assertIn(timer,cancellation["description"])
        self.assertIn('"active_objectives":[{"text":"Unrelated active verification"}]',packet["instructions"])
        self.assertIn('"status":"working"',packet["instructions"])
        self.assertIn('"allowance"',packet["instructions"])
        self.assertIn(NOTE,packet["input"])
        with self.a.store() as db:
            rates=db.execute("SELECT * FROM agent_model_grants WHERE route=?",(MODEL,)).fetchone()
            self.assertEqual(db.execute("SELECT lease FROM goals WHERE id=?",(other,)).fetchone()[0],"other-local-lease")
            self.assertEqual([r["id"] for r in agent_reminders.pending(db)],[timer])
            reserve=ai._price(rates,size,packet["max_output_tokens"])
        self.assertEqual((option["reserve_micros"],self.runs()[0]["reserve"]),(reserve,reserve))
        self.client.request.assert_called_once()

    def test_grant_turnover_or_pause_before_lease_never_inherits_an_offer(self):
        self.grant()
        self.a.goal(PROMPT,text=BRIEF)
        for route in (OTHER,MODEL):
            old, = agent_parallel.choose(self.a,2)
            self.pool.grant(self.a,route,private=True,input_rate=20 if route==MODEL else 2,budget_micros=25)
            self.assertEqual(old.run(),"ready")
        old, = agent_parallel.choose(self.a,2)
        self.a.pause()
        self.assertEqual(old.run(),"paused")
        self.a.resume()
        self.assertEqual(old.run(),"ready")
        self.client.request.assert_not_called()
        self.assertFalse(self.runs())

    def test_changed_memory_at_dispatch_cannot_quietly_switch_models(self):
        # Price both actual menus on the same goal; choose a ceiling that
        # affords plain private work but not the memory-enabled preference.
        self.a.memory(enabled=False)
        self.grant(budget=500)
        _,plain=self.offer()
        self.assertEqual(plain["route"],MODEL)
        cap=plain["reserve_micros"]
        self.a.memory(enabled=True)
        with self.a.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
            _,full=agent_parallel._offer(db,self.a,row)
        self.assertEqual(full["route"],MODEL)
        self.assertGreater(full["reserve_micros"],cap)
        self.a.memory(enabled=False)
        self.grant(budget=cap)
        with self.a.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
            _,affordable=agent_parallel._offer(db,self.a,row)
        self.assertEqual(affordable["route"],MODEL)
        self.assertLessEqual(affordable["reserve_micros"],cap)
        self.a.memory(enabled=True)
        with self.a.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
            old,option=agent_parallel._offer(db,self.a,row)
        self.assertEqual(option["route"],OTHER)
        self.assertEqual(agent_parallel.choose(self.a,2),[old])
        self.client.request.assert_not_called()
        self.assertFalse(self.runs())
        infer = ai.infer

        def withdraw(*args,**kwargs):
            self.a.memory(enabled=False)
            with self.a.store() as db:
                row = db.execute("SELECT * FROM goals WHERE id=?",(self.goal,)).fetchone()
                _,current = agent_parallel._offer(db,self.a,row,recheck=True)
                self.assertEqual(current["route"],MODEL)
            return infer(*args,**kwargs)

        with patch.object(ai,"infer",side_effect=withdraw) as dispatch:
            self.assertEqual(old.run(),"held")
        dispatch.assert_called_once()
        self.client.request.assert_not_called()
        self.assertFalse(self.runs())

    def cancelled_retry(self, change):
        self.grant()
        self.a.goal(PROMPT,text=BRIEF)
        selected, = agent_parallel.choose(self.a,2)

        def turnover():
            change()
            return reply(accounts.BUSY,503)

        self.client.getresponse.side_effect = turnover
        self.assertEqual(selected.run(),"failed")
        self.client.request.assert_called_once()
        run, = self.runs()
        self.assertEqual((run["route"],run["cost"],run["dispatches"]),(OTHER,0,1))

    def test_replacing_the_expensive_anchor_still_cancels_an_alternate(self):
        self.cancelled_retry(lambda: self.pool.grant(self.a,MODEL,private=True,budget_micros=25,input_rate=20))

    def test_withdrawing_memory_stops_an_alternate(self):
        self.cancelled_retry(lambda: self.a.memory(enabled=False))

    def test_pause_and_resume_stop_an_alternate(self):
        def change():
            self.a.pause()
            self.a.resume()
        self.cancelled_retry(change)

    def test_uncertain_alternate_route_is_never_sent_again(self):
        self.grant()
        self.goal = self.a.goal(PROMPT,text=BRIEF)
        self.client.getresponse.side_effect = TimeoutError()
        selected, = agent_parallel.choose(self.a,2)
        self.assertEqual(selected.run(),"unknown")
        self.assertEqual(Agent(self.a.path).run(goal=self.goal)["state"],"unknown")
        self.client.request.assert_called_once()
        run, = self.runs()
        self.assertEqual((run["route"],run["cost"],run["dispatches"]),(OTHER,None,1))
        with self.a.store() as db:
            self.assertEqual(tuple(ai._window(db,"builds",agent_local.now())),(1,run["reserve"],1))

    def test_local_model_gets_only_the_original_evidence(self):
        self.a.goal(PROMPT,text=BRIEF)
        selected, = agent_parallel.choose(self.a,2)
        with patch.object(agent_models,"_rank",wraps=agent_models._rank) as rank:
            self.assertEqual(selected.run(),"completed")
        self.assertEqual(rank.call_args.args[1],PROMPT+"\n"+BRIEF)
        self.assertFalse(self.a.reflections())
        self.client.request.assert_not_called()

    def test_local_winner_after_pricing_gets_no_private_envelope(self):
        self.grant(budget=500)
        local = agent_models.LOCAL[1]
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=local,payer="builds",private=True)
        self.a.prefer(MODEL,policy="economy")
        self.a.goal(PROMPT,text=BRIEF)

        def pick(db,actor,objective,candidates,anchor,policy,task,now):
            # Force just the policy result. Actual grants, pricing and local
            # selection still run through the ordinary dispatch path.
            self.assertIn(local,candidates)
            return (local if "reserve_micros" in candidates[anchor] else anchor),"Test policy."

        with patch.object(ai,"_pick",side_effect=pick), patch.object(
                agent_models,"_rank",wraps=agent_models._rank) as rank:
            selected, = agent_parallel.choose(self.a,2)
            self.assertEqual(selected.run(),"completed")
        rank.assert_called_once_with(local,PROMPT+"\n"+BRIEF,"low")
        self.client.request.assert_not_called()
        self.assertFalse(self.a.reflections())
