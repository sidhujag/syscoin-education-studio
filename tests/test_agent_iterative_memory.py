"""Ordinary terminal iterative evidence and reflection use only existing local receipts."""
from tests.provide_fixture import current_question
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_iterative, agent_local, agent_memory, agent_recall
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_agent_iterative as loops, test_agent_personal_reflections as memories


from tests.native_work_fixture import actual_functions,NativeMemoryFixture


def receipt_scale(test, agent, goal):
    """Grow unrelated personal work without manufacturing provider receipts."""
    from studio import agent_discovery, agent_store
    from tests.test_event_replay_scale import instruction_count
    with agent.store(write=True) as db:
        def read():
            return agent_recall.iteration_receipt(db, goal)
        expected, small = instruction_count(db, read)
        test.assertTrue(expected)
        reflection="reflection:"+db.execute("SELECT id FROM agent_insights").fetchone()[0]
        def sources():
            return (agent_recall.exact_record(db,goal),agent_recall.exact_record(db,reflection),
                    agent_recall.record_pin(db,reflection))
        original,source_small=instruction_count(db,sources)
        test.assertTrue(all(original))
        row = dict(db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone())
        row.update(state="ready", phase="iterate")
        cols = list(row)
        ids = [f"archive-{i}" for i in range(12000)]
        db.executemany("INSERT INTO goals("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
            (tuple(key if c=="id" else row[c] for c in cols) for key in ids))
        db.executemany("INSERT INTO originated VALUES(?)", ((key,) for key in ids))
        actual, large = instruction_count(db, read)
        test.assertEqual(actual, expected)
        test.assertLess(large, small+100)
        current,source_large=instruction_count(db,sources)
        test.assertEqual(current,original)
        test.assertLess(source_large,source_small+100)
        # The exact set predicate must not relax any existing ownership or
        # exclusion, including optional stores absent from a fresh device.
        def excluded(sql, args, undo):
            db.execute(sql, args)
            test.assertIsNone(read())
            test.assertEqual(sources(),(None,None,None))
            db.execute(undo, (goal,))
            test.assertEqual(read(), expected)
            test.assertEqual(sources(),original)
        db.execute("DELETE FROM originated WHERE goal=?", (goal,))
        test.assertIsNone(read())
        test.assertEqual(sources(),(None,None,None))
        db.execute("INSERT INTO originated VALUES(?)", (goal,))
        agent_store.reserve_goal(db, goal)
        test.assertIsNone(read())
        test.assertEqual(sources(),(None,None,None))
        db.execute("DELETE FROM reserved_goals WHERE goal=?", (goal,))
        test.assertEqual(read(), expected)
        agent_discovery._install(db)
        excluded("INSERT INTO goal_collaboration VALUES(?,'foreign','actor',1,'[]',0)",
                 (goal,), "DELETE FROM goal_collaboration WHERE goal=?")
        db.execute("INSERT INTO goal_collaboration VALUES(?,'','actor',1,'[]',0)",(goal,))
        test.assertEqual(read(), expected)
        db.execute("DELETE FROM goal_collaboration WHERE goal=?", (goal,))
        db.execute("""CREATE TABLE IF NOT EXISTS goal_operations(operation TEXT PRIMARY KEY,
            signature TEXT NOT NULL, goal TEXT UNIQUE NOT NULL REFERENCES goals(id))""")
        excluded("INSERT INTO goal_operations VALUES('mail:fixture','signature',?)",
                 (goal,), "DELETE FROM goal_operations WHERE goal=?")
        db.execute("INSERT INTO goal_operations VALUES('ordinary:fixture','signature',?)",(goal,))
        test.assertEqual(read(), expected)
        excluded("INSERT INTO selected VALUES('fixture-selection','result',?,'digest','workspace',1,'withdrawing','',1)",
                 (goal,), "DELETE FROM selected WHERE ref=?")
        test.assertEqual(read(), expected)
    with agent.store() as db:
        test.assertEqual(agent_recall.iteration_receipt(db, goal), expected)


def progress_scale(test, agent, goal):
    """A current signed seat's status reads its scoped goals, not personal history."""
    from tests.test_event_replay_scale import instruction_count
    with agent.store(write=True) as db:
        scope=agent_memory.owner(db)
        test.assertTrue(scope)
        def read():
            return agent_memory.progress(db,scope)
        expected,small=instruction_count(db,read)
        test.assertEqual(expected["counts"],{"completed":1})
        db.execute("SAVEPOINT progress_scale")
        try:
            row=dict(db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone())
            row.update(state="ready",phase="iterate")
            cols=list(row)
            ids=[f"progress-archive-{i}" for i in range(12000)]
            db.executemany("INSERT INTO goals("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                (tuple(key if c=="id" else row[c] for c in cols) for key in ids))
            db.executemany("INSERT INTO originated VALUES(?)",((key,) for key in ids))
            db.execute("ANALYZE")
            current,large=instruction_count(db,read)
            test.assertEqual(current,expected)
            test.assertLess(large,small+100)
            # A dense current scope with many withdrawal receipts must remain a
            # set selection, not one scan of the receipt ledger per current goal.
            db.executemany("INSERT INTO agent_goal_scope VALUES(?,?)",((key,scope) for key in ids[:1000]))
            db.executemany("INSERT INTO selected VALUES(?,'result',?,'digest','workspace',1,'withdrawn','',1)",
                           ((f"progress-selected-{key}",key) for key in ids[:1000:2]))
            db.executemany("INSERT INTO agent_goal_scope VALUES(?,?)",
                           ((key,"owner:former-placement") for key in ids[1000:1100]))
            db.execute("ANALYZE")
            dense,ticks=instruction_count(db,read)
            test.assertEqual(dense["counts"],{"completed":1,"ready":500})
            test.assertLess(ticks,small+1500)
            test.assertFalse(any(key in str(dense) for key in (goal,ids[0],"Quartz")))
            # Fill the current placement with ordinary completed goals. The
            # actual terminal iteration still needs its exact receipt, while
            # a second loop-marked result without that receipt must not count.
            db.execute("UPDATE goals SET state='completed',phase='done',step=1 WHERE id LIKE 'progress-archive-%'")
            db.executemany("INSERT INTO agent_goal_scope VALUES(?,?)",((key,scope) for key in ids[1100:]))
            broken=ids[-1]
            db.execute("""INSERT INTO agent_goal_loops(goal,config,route,effort)
                SELECT ?,config,route,effort FROM agent_goal_loops WHERE goal=?""",(broken,goal))
            sql=[]
            db.set_trace_callback(sql.append)
            try:
                with patch.object(agent_recall,"iteration_receipt",wraps=agent_recall.iteration_receipt) as receipts:
                    completed,work=instruction_count(db,read)
            finally:
                db.set_trace_callback(None)
            test.assertEqual(completed["counts"],{"completed":11400})
            test.assertCountEqual([c.args[1] for c in receipts.call_args_list],[goal,broken])
            test.assertLess(len(sql),200)  # No per-ordinary-goal schema or loop query.
            test.assertFalse(any(key in completed["latest"] for key in ("id","iterative")))
        finally:
            db.execute("ROLLBACK TO progress_scale")
            db.execute("RELEASE progress_scale")
        test.assertEqual(read(),expected)


class IterativeMemory(TestCase):
    def setUp(self):
        f=self.f=loops.Loops()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.a=f.a
        self.provider=self.enterContext(patch("studio.agent_models.complete",new_callable=NativeMemoryFixture))
        self.a.memory(enabled=True,profile="I prefer verified observations.")

    def choice(self, action, body, reflection=None, next="keep"):
        return json.dumps(dict(action=action,text=body,next=next,
                       reflection=reflection or memories.lesson("",""))), (30,8)

    def pending(self):
        with self.a.store() as db:
            return db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0]

    def test_private_cognition_has_same_core_and_history_with_unused_capability(self):
        note="Workshop configuration: use Saffron hinge number 4713."
        key=self.a.remember(note)
        archive=self.a.remember("Archived inspection: Saffron hinge fits the frame.")
        self.a.memory(enabled=True,core=[key])
        seen=[]
        for owned in (True,False):
            self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0,
                                     **({"owned_actions":["image_edit"]} if owned else {})))
            goal=self.a.goal("Review the workshop configuration and choose the hinge.")
            def model(route,prompt,**kw):
                fields=actual_functions(kw)
                body=json.loads(prompt)
                self.assertFalse(any(k.startswith("act:") for k in body["methods"]))
                card,=[c for c in body["your_memory"]["reminders"] if c.get("source_id")==key]
                self.assertEqual((card["source_kind"],card["origin"],card["who"]),("note","internal","self"))
                self.assertIn(note,str(card))
                self.assertIn("remember_reflection",fields)
                seen.append((route,body["objective"],card["source_id"]))
                if len(seen)%2:
                    self.assertIn("query",str(fields["local_recall"]))
                    return self.choice("reconsider",dict(query="",cursor="",open=[archive]))
                selected,=[r for r in body["your_memory"]["reminders"]
                           if r["kind"]=="history" and r["source_id"]==archive]
                self.assertEqual((selected["source_kind"],selected["origin"]),("note","internal"))
                self.assertIn("Saffron hinge fits the frame.",str(selected))
                return self.choice("answer","Reviewed the configuration.",
                    memories.lesson("Workshop",f"Saffron hinge {len(seen)} checked."))
            self.provider.side_effect=model
            self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"completed")
            with self.a.store() as db:
                self.assertTrue(agent_recall.iteration_receipt(db,goal))
        self.assertEqual(seen,[seen[0]]*4)
        self.assertEqual(self.provider.call_count,4)
        self.assertEqual(len(self.a.reflections("Workshop")),2)

    def test_returned_responses_share_original_private_memory(self):
        from studio import agent_context,agent_outcomes,client_expenses
        observed={}
        for iterative in (True,False):
            actions=(("clarify","clarification"),("decline","declined"))
            for action,kind in actions:
                marker=f"Workshop calibration {action}, {'iterative' if iterative else 'ordinary'} Cedar-472811."
                goal=self.a.goal("Check the workshop calibration.",text="Private worksheet.",
                    **(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
                self.provider.return_value=self.choice(action,marker)
                response=self.a.run(goal=goal,**({} if iterative else dict(route=loops.A,decide=True)),steps=1)
                self.assertEqual((response["state"],response.get("text",response.get("reason"))),("help",marker))
                cold=Agent(self.f.path)
                replay=cold.run(goal=goal,steps=1)
                self.assertEqual(replay.get("text",replay.get("reason")),marker)
                key=f"work:{goal}:0"
                with cold.store() as db:
                    row=db.execute("SELECT state,phase,result FROM goals WHERE id=?",(goal,)).fetchone()
                    self.assertEqual((row["state"],row["result"]),("help",""))
                    checkpoint=db.execute("SELECT value,receipt,phase FROM checkpoints WHERE goal=? AND step=0",(goal,)).fetchone()
                    self.assertEqual(json.loads(checkpoint["value"])["text"],marker)
                    self.assertEqual(checkpoint["phase"],"iterate" if iterative else "decision")
                    self.assertIsNone(agent_recall.iteration_receipt(db,goal))  # not ordinary success evidence
                    attempt,=[a for _,a in agent_outcomes.attempts(db,cold.actor,
                        client_expenses.objective_id("Check the workshop calibration.")) if a.goal==goal]
                    self.assertFalse(attempt.delivered)
                    self.assertIsNone(agent_recall.exact_record(db,goal))
                    record=agent_recall.exact_record(db,key)
                    self.assertIsNotNone(record)
                    self.assertEqual((record["source_kind"],record["origin"],record["who"],record["audience"]),
                                     (kind,"internal","self","agent_private"))
                    self.assertIn(marker,record["text"])
                    self.assertNotIn("Private worksheet",record["text"])
                    pin=agent_recall.record_pin(db,key)
                    self.assertTrue(pin)
                    observed[key]=(goal,record,pin,marker,iterative)
                    selector=dict(query="",cursor="",open=[key])
                    page,stamp=agent_recall.capture_page(db,cold,selector)
                    self.assertEqual(agent_recall.restore_page(db,cold,selector,stamp),page)
        self.assertEqual(self.provider.call_count,4)
        recent=list(observed)[-4:]  # The existing bounded recent work window.
        cold=Agent(self.f.path)
        with cold.store() as db:
            rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            self.assertCountEqual([r["id"] for r in rows],recent)
            for row in rows:
                self.assertEqual(agent_context.payload(row)["text"],observed[row["id"]][3])
        later=cold.goal("What did I say about the workshop calibration?",
                        loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seen=[]
        def ask(route,prompt,**kw):
            body=json.loads(prompt)["your_memory"]
            seen.append(prompt)
            if len(seen)==1:
                self.assertCountEqual([r["id"] for r in body["recent_observations"]],recent)
                return self.choice("reconsider",dict(query="Workshop calibration",cursor="",open=[]))
            for key,(_,record,_,marker,_) in observed.items():
                entry,=[card for card in body["reminders"] if card.get("source_id")==key]
                self.assertEqual((entry["source_kind"],entry["origin"],entry["who"]),(record["source_kind"],"internal","self"))
                self.assertIn(marker,str(entry));self.assertEqual(prompt.count(marker),1)
            return self.choice("answer","I checked the earlier responses.")
        self.provider.side_effect=ask
        self.assertEqual(cold.run(goal=later,steps=1)["state"],"ready")
        self.assertEqual(Agent(self.f.path).run(goal=later,steps=1)["state"],"completed")
        # Ordinary help legitimately accepts new input and clears the mutable
        # reason. Its original authored checkpoint remains an earlier source.
        key,(goal,record,pin,marker,_)=next((k,v) for k,v in observed.items() if not v[4])
        cold.provide(goal,"New measurement after the clarification.", question_id=current_question(cold, goal))
        self.provider.side_effect=None
        self.provider.return_value=(json.dumps(dict(text="Verified the new measurement.",reflection=memories.lesson("",""))),(30,8))
        self.assertEqual(cold.run(goal=goal,route=loops.A)["text"],"Verified the new measurement.")
        with cold.store(write=True) as db:
            self.assertEqual(agent_recall.exact_record(db,key),record)
            self.assertEqual(agent_recall.record_pin(db,key),pin)
            self.assertIn(marker,str(cold.history("ordinary Cedar-472811")))
            self.assertIn(goal,[r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)])
            self.assertNotIn(key,[r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)])
            db.execute("INSERT INTO selected VALUES('response-withdrawal','result',?,'d','w',1,'withdrawing','',1)",(goal,))
            self.assertIsNone(agent_recall.exact_record(db,key))
        self.assertEqual(self.provider.call_count,7)

    def test_returned_response_forgetting_retires_current_memory_not_named_replay(self):
        from studio import agent_context
        for iterative,action in ((True,"clarify"),(True,"decline"),(False,"clarify"),
                                 (False,"decline"),(False,"decline")):
            with self.subTest(iterative=iterative,action=action):
                topic=f"Rare Juniper {action} {'loop' if iterative else 'direct'}"
                marker=f"{topic} fictional calibration tag 478201."
                seed=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Earlier unrelated answer.",memories.lesson(topic,marker))
                self.assertEqual(self.a.run(goal=seed)["state"],"completed")
                parent,=[r for r in self.a.reflections() if r["insight"]==marker]
                goal=self.a.goal(topic,**(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
                def respond(route,prompt,**kw):
                    self.assertIn(marker,prompt)  # The actual authored response repeats a remembered lesson.
                    return self.choice(action,marker)
                self.provider.side_effect=respond
                response=self.a.run(goal=goal,**({} if iterative else dict(route=loops.A,decide=True)),steps=1)
                self.assertEqual((response["state"],response.get("text",response.get("reason"))),("help",marker))
                cold=Agent(self.f.path)
                key=f"work:{goal}:0"
                selector=dict(query="",cursor="",open=[key])
                with cold.store() as db:
                    self.assertTrue(agent_recall.work_pin(db,key,cold,authored=True))
                    self.assertIn(key,[r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)])
                    page,stamp=agent_recall.capture_page(db,cold,selector)
                    self.assertEqual(agent_recall.restore_page(db,cold,selector,stamp),page)
                    if iterative:
                        self.assertIsNotNone(agent_memory.iteration_context(db,goal,1))
                self.assertEqual(cold.forget_reflection(parent["id"]),1)
                with cold.store() as db:
                    if iterative:
                        self.assertIsNone(agent_memory.iteration_context(db,goal,1))
                    self.assertIsNone(agent_recall.work_pin(db,key,cold,authored=True))
                    self.assertNotIn(key,[r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)])
                    self.assertIsNone(agent_recall.exact_record(db,key,cold))
                    with self.assertRaisesRegex(ValueError,"selected local memory changed"):
                        agent_recall.restore_page(db,cold,selector,stamp)
                    rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
                    self.assertNotIn(key,[r["id"] for r in rows])
                self.assertNotIn(marker,str(cold.history(topic)))
                calls=self.provider.call_count
                replay=cold.run(goal=goal,steps=1)
                self.assertEqual(replay.get("text",replay.get("reason")),marker)
                self.assertEqual(self.provider.call_count,calls)

    def test_learning_from_a_returned_response_preserves_forgotten_ancestor(self):
        from dataclasses import replace
        from studio import agent_reflection
        for iterative,action in ((True,"clarify"),(False,"decline")):
            with self.subTest(iterative=iterative):
                topic=f"Rare Juniper source {'loop' if iterative else 'direct'}"
                marker=f"{topic}: fictional Cedar-487100 retained reflection."
                seed=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Earlier answer.",memories.lesson(topic,marker))
                self.assertEqual(self.a.run(goal=seed)["state"],"completed")
                parent,=[r for r in self.a.reflections() if r["insight"]==marker]
                goal=self.a.goal(topic,**(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
                self.provider.return_value=self.choice(action,marker)
                self.assertEqual(self.a.run(goal=goal,**({} if iterative else dict(route=loops.A,decide=True)),steps=1)["state"],"help")
                key=f"work:{goal}:0"
                later=self.a.goal("Independent planning task",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
                seen=[]
                real=agent_memory.personal
                def only_selected(db,key,now):
                    frame=real(db,key,now)
                    return replace(frame,cards=()) if frame else frame
                def learn(route,prompt,**kw):
                    seen.append(prompt)
                    cards=json.loads(prompt)["your_memory"]["reminders"]
                    if len(seen)==1:
                        self.assertNotIn(marker,prompt)
                        return self.choice("reconsider",dict(query="",cursor="",open=[key]))
                    self.assertEqual([card["source_id"] for card in cards],[key])
                    self.assertIn(marker,prompt)
                    return self.choice("answer","Derived answer.",memories.lesson("Independent",f"Derived {topic} lesson.",used=[1]))
                self.provider.side_effect=learn
                # Isolate explicit response selection from the bounded recent
                # window; the real source page, inference and learning remain.
                with patch.object(agent_memory,"personal",side_effect=only_selected),patch.object(agent_reflection,"_recent",return_value=None):
                    self.assertEqual(self.a.run(goal=later,steps=1)["state"],"ready")
                    self.assertEqual(self.a.run(goal=later,steps=1)["state"],"completed")
                derived,=[r for r in self.a.reflections() if r["insight"]==f"Derived {topic} lesson."]
                with self.a.store() as db:
                    row=db.execute("SELECT origins FROM agent_insights WHERE id=?",(derived["id"],)).fetchone()
                    self.assertIn(key,json.loads(row[0])["local_records"])
                self.assertEqual(self.a.forget_reflection(parent["id"]),2)
                self.assertEqual(self.a.reflections(),[])
                with self.a.store() as db:
                    self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone())
                    self.assertIsNone(agent_recall.work_pin(db,key,self.a,authored=True))
                    self.assertIsNone(agent_recall.iteration_receipt(db,later))
                self.assertEqual(Agent(self.f.path).run(goal=later)["text"],"Derived answer.")

    def test_forgetting_planning_reminder_preserves_independent_tool_observation(self):
        from tests.test_agent_tools import module
        topic="Rare Quartz independent calibration"
        reminder="Fictional planning reminder for the Quartz workspace."
        observed="Measured Quartz tag Cedar-385117."
        independent=self.a.goal("Independent earlier question",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("clarify","Independent question, no Quartz premise.")
        self.assertEqual(self.a.run(goal=independent)["state"],"help")
        independent_key=f"work:{independent}:0"
        with self.a.store() as db:
            independent_pin=agent_recall.work_pin(db,independent_key,self.a,authored=True)
            self.assertTrue(independent_pin)
        seed=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("answer","Earlier plan.",memories.lesson(topic,reminder))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        tool=self.a.author(dict(name="calibration",purpose="Read the measured Quartz calibration tag.",
            contract=dict(input="string",output="string"),
            source=module(f"(i32.const {len(observed)})",before=f'(data (i32.const 32768) "{observed}")'),
            tests=[dict(input="plate A",output=observed),dict(input="plate B",output=observed)]),objective=topic)
        self.assertTrue(tool["ok"],tool)
        goal=self.a.goal(topic,args="Independent measurement input.",
                         loop=dict(route=loops.A,effort="low",steps=3,budget_micros=0))
        def choose(route,prompt,**kw):
            self.assertIn(reminder,prompt)
            action=next(k for k,v in json.loads(prompt)["methods"].items() if v["name"]=="calibration")
            return self.choice(action,"Read the actual measurement.")
        self.provider.side_effect=choose
        self.assertEqual(self.a.run(goal=goal,steps=2)["state"],"ready")
        key=f"work:{goal}:1"
        with self.a.store() as db:
            prior=agent_recall.exact_record(db,key)
            pin=agent_recall.work_pin(db,key,self.a,authored=True)
            self.assertTrue(pin)
            self.assertIn(observed,prior["text"])
            self.assertIsNotNone(agent_memory.iteration_context(db,goal,2))
        self.assertEqual(self.a.forget_reflection(parent["id"]),1)
        with self.a.store() as db:
            self.assertIsNone(agent_memory.iteration_context(db,goal,2))
            self.assertEqual(agent_recall.exact_record(db,key),prior)
            self.assertEqual(agent_recall.work_pin(db,key,self.a,authored=True),pin)
            self.assertEqual(agent_recall.work_pin(db,independent_key,self.a,authored=True),independent_pin)
            self.assertIn(key,[r["id"] for r,_ in agent_recall.recent_work(db,self.a,authored=True)])
        self.assertIn(observed,str(self.a.history("Cedar-385117")))

    def test_many_returned_responses_keep_only_immediate_memory_window(self):
        self.f.grant(loops.A,calls=200)
        lost,stored=[],[]
        for i in range(1,145):
            iterative,action=((False,"clarify"),(True,"decline"),(False,"decline"),(True,"clarify"))[(i-1)%4]
            goal=self.a.goal(f"Workshop worksheet {i:03d}",text="Review the independent worksheet.",
                **(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
            marker=f"Workshop calibrator Pigeon{i:03d} at the dock."
            def model(route,prompt,**kw):
                if i>1 and f"Pigeon{i-1:03d}" not in prompt:
                    lost.append(i)
                return self.choice(action,marker)
            self.provider.side_effect=model
            cold=Agent(self.f.path)
            reply=cold.run(goal=goal,steps=1,**({} if iterative else dict(route=loops.A,decide=True)))
            self.assertEqual((reply["state"],reply.get("text",reply.get("reason"))),("help",marker))
            if i in (16,32,64,96,129,133,144):
                with cold.store() as db:
                    raw=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=0",(goal,)).fetchone()
                    source=json.loads(raw[0]) if raw else {}
                    stored.append((len(source.get("local_records",{})),len(source.get("recent",{}))))
                    self.assertEqual(len(agent_recall.recent_work(db,cold,authored=True)),4)
        self.assertEqual(self.provider.call_count,144)
        self.assertEqual(lost,[])
        self.assertEqual(stored,[(0,4)]*7)

    def test_original_selected_and_passive_reflections_survive_response_window_hops(self):
        self._response_window_withdrawal(withdraw=False)

    def test_withdrawn_result_retires_selected_and_passive_response_hops(self):
        self._response_window_withdrawal(withdraw=True)

    def _response_window_withdrawal(self, *, withdraw):
        from dataclasses import replace
        from studio import agent_reflection
        self.f.grant(loops.A,calls=80)
        for passive in (False,True):
            with self.subTest(passive=passive):
                topic=f"Rare Juniper original {'passive' if passive else 'selected'} source"
                marker=f"{topic}: fictional Quartz note 771025."
                independent=None
                if withdraw:
                    before=self.a.goal("Independent blank worksheet",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
                    self.provider.side_effect=None
                    self.provider.return_value=self.choice("clarify","Independent fictional work Sparrow-3815.")
                    self.assertEqual(self.a.run(goal=before)["state"],"help")
                    independent=f"work:{before}:0"
                    with self.a.store() as db:
                        independent_pin=agent_recall.work_pin(db,independent,self.a,authored=True)
                        self.assertTrue(independent_pin)
                seed=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Independent earlier answer.",memories.lesson(topic,marker))
                self.assertEqual(self.a.run(goal=seed)["state"],"completed")
                parent,=[r for r in self.a.reflections() if r["insight"]==marker]
                parent_id="reflection:"+parent["id"]
                ids=[];previous=parent_id if passive else None
                real_recent,real_personal=agent_reflection._recent,agent_memory.personal
                def no_cards(db,key,now):
                    frame=real_personal(db,key,now)
                    return replace(frame,cards=()) if frame else frame
                def only_previous(*a,**kw):
                    result=real_recent(*a,**kw)
                    if not result:
                        return None
                    rows,pins,omitted=result
                    return (tuple(r for r in rows if r["id"]==previous),
                            {k:v for k,v in pins.items() if k==previous},omitted)
                for i in range(12):
                    iterative,action=((True,"clarify"),(False,"decline"),(True,"decline"),(False,"clarify"))[i%4]
                    goal=self.a.goal(topic if i==0 else f"Independent worksheet {i}",
                        **(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
                    key=f"work:{goal}:0"
                    def model(route,prompt,**kw):
                        body=json.loads(prompt)["your_memory"]
                        self.assertIn(marker,prompt)
                        if passive or i:
                            self.assertEqual([r["id"] for r in body["recent_observations"]],[previous])
                            self.assertFalse(body["reminders"])
                        else:
                            self.assertIn(parent_id,[r["source_id"] for r in body["reminders"]])
                        return self.choice(action,marker)
                    self.provider.side_effect=model
                    opts=dict(steps=1,**({} if iterative else dict(route=loops.A,decide=True)))
                    if passive or i:
                        with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_previous):
                            result=self.a.run(goal=goal,**opts)
                    else:
                        result=self.a.run(goal=goal,**opts)
                    self.assertEqual(result["state"],"help")
                    with self.a.store() as db:
                        source=json.loads(db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=0",(goal,)).fetchone()[0])
                        self.assertFalse(source.get("local_records"))
                        self.assertEqual(set(source["parents"]),{parent["id"]} if not passive and i==0 else set())
                        if passive or i:
                            self.assertEqual(set(source["recent"]),{previous})
                    ids.append(key);previous=key
                with self.a.store() as db:
                    self.assertTrue(all(agent_recall.work_pin(db,k,self.a,authored=True) for k in ids))
                # The next learned lesson selects only the last response,
                # not the original reflection or any earlier drafts.
                later=self.a.goal("Independent review",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
                seen=[]
                def learn(route,prompt,**kw):
                    seen.append(prompt)
                    if len(seen)==1:
                        self.assertNotIn(marker,prompt)
                        return self.choice("reconsider",dict(query="",cursor="",open=[previous]))
                    body=json.loads(prompt)["your_memory"]
                    self.assertEqual([r["source_id"] for r in body["reminders"]],[previous])
                    self.assertIn(marker,prompt)
                    return self.choice("answer","Derived answer.",memories.lesson(topic,"Derived lesson.",used=[1]))
                self.provider.side_effect=learn
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",return_value=None):
                    self.assertEqual(self.a.run(goal=later,steps=1)["state"],"ready")
                    self.assertEqual(self.a.run(goal=later,steps=1)["state"],"completed")
                derived,=[r for r in self.a.reflections() if r["insight"]=="Derived lesson."]
                selector=dict(query="",cursor="",open=[previous])
                with self.a.store() as db:
                    page,pin=agent_recall.capture_page(db,self.a,selector)
                    self.assertIn(marker,str(page))
                if withdraw:
                    from studio.agent_connector import Binding
                    from unittest.mock import Mock
                    self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
                    operation=self.a.share("result",seed)
                    cold=Agent(self.f.path)
                    cold._binding=self.a._binding
                    studio=Mock()
                    with patch.object(agent_memory,"withdraw_result",wraps=agent_memory.withdraw_result) as retirement:
                        if passive:
                            # Studio has already recorded the exact cancellation;
                            # the local sync acknowledges it once, without a send.
                            cold._studio=studio
                            studio.withdrawn.return_value=True
                        else:
                            self.assertFalse(cold.withdraw(operation))
                            cold._studio=studio
                            studio.withdraw.return_value=True
                        self.assertEqual(cold.sync(only=operation),[dict(operation=operation,state="withdrawn")])
                        self.assertEqual(cold.sync(only=operation),[])
                        self.assertEqual(retirement.call_count,1)
                        self.assertTrue(cold.withdraw(operation))
                        self.assertEqual(retirement.call_count,1)
                    studio.send.assert_not_called()
                    self.assertEqual(studio.withdrawn.call_count,int(passive))
                    self.assertEqual(studio.withdraw.call_count,int(not passive))
                    self.assertNotIn(derived["id"],{r["id"] for r in self.a.reflections()})
                else:
                    self.assertEqual(self.a.forget_reflection(parent["id"]),2)
                with self.a.store() as db:
                    self.assertTrue(all(agent_recall.work_pin(db,k,self.a,authored=True) is None for k in ids))
                    self.assertEqual(bool(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone()),withdraw)
                    self.assertIsNone(agent_recall.exact_record(db,previous,self.a))
                    with self.assertRaisesRegex(ValueError,"selected local memory changed"):
                        agent_recall.restore_page(db,self.a,selector,pin)
                    if independent:
                        self.assertEqual(agent_recall.work_pin(db,independent,self.a,authored=True),independent_pin)
                self.assertNotIn(marker,str(self.a.history(topic)))
                self.assertEqual(Agent(self.f.path).run(goal=later)["text"],"Derived answer.")

    def test_mixed_learning_and_responses_keep_direct_provenance_bounded(self):
        from studio import agent_context
        self.f.grant(loops.A,calls=200)
        lost,counts=[],[]
        for i in range(1,145):
            iterative=i%2==0
            action=("answer","clarify","answer","answer","decline","answer","answer","decline")[(i-1)%8]
            goal=self.a.goal(f"Workshop worksheet {i:03d}",text="Review the independent worksheet.",
                **(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if iterative else {}))
            marker=f"Workshop calibrator Pigeon{i:03d} at the dock."
            def model(route,prompt,**kw):
                if i>1 and f"Pigeon{i-1:03d}" not in prompt:
                    lost.append(i)
                reflection=(memories.lesson(f"Workshop routine {i:03d}",f"Revisit calibration worksheet {i:03d}.")
                            if action=="answer" else None)
                return self.choice(action,marker,reflection)
            self.provider.side_effect=model
            cold=Agent(self.f.path)
            result=cold.run(goal=goal,steps=1,**({} if iterative else dict(route=loops.A,decide=True)))
            self.assertEqual((result["state"],result.get("text",result.get("reason"))),
                             (("completed" if action=="answer" else "help"),marker))
            if i in (48,64,96,128,144):
                with cold.store() as db:
                    raw=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=0",(goal,)).fetchone()
                    source=json.loads(raw[0])
                    self.assertEqual(len(source["parents"]),7)
                    # Recent work and reflections have independent bounds.
                    # Explicitly selected parents do not occupy recent slots.
                    recent=source["recent"]
                    self.assertCountEqual(map(agent_context.source,recent),["work"]*4+["reflection"]*2)
                    self.assertTrue(set(recent).isdisjoint("reflection:"+key for key in source["parents"]))
                    self.assertFalse(source.get("local_records"))
                    self.assertTrue(all(len(json.loads(r[0]).get("work",()))==1 for r in db.execute("SELECT origins FROM agent_insights")))
                    ticks=[];db.set_trace_callback(ticks.append)
                    try:
                        self.assertEqual(len(agent_recall.recent_work(db,cold,authored=True)),4)
                    finally:
                        db.set_trace_callback(None)
                    counts.append(len(ticks))
        self.assertFalse(lost)
        self.assertEqual(self.provider.call_count,144)
        self.assertEqual(len(self.a.reflections(limit=128)),90)
        self.assertEqual(counts,[counts[0]]*5)  # Same bounded window, not a timing threshold.

    def test_explicit_result_withdrawal_traverses_arbitrary_completed_receipt_edges(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from unittest.mock import Mock
        from studio import agent_context,agent_call_memory as calls,agent_live,agent_model_pool,agent_reflection
        from studio.agent_connector import Binding
        from tests import test_agent_operator_accounts as accounts,test_agent_model_pool as pool
        from tests.anam_local import MEDIA
        from pathlib import Path
        self.f.grant(loops.A,calls=300)
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
            AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,key_env=agent_model_pool.reference(pool.LABEL),route=accounts.MODEL,
                     private=True,calls=6,input_rate=2,output_rate=4,efforts=["low"],provider_managed=True)
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",return_value=({},set())))
        cfg=SimpleNamespace(live_route=accounts.MODEL,origin="",voice=True)
        def grant(agent,mode):
            return agent_live.Grant(accounts.KEYS[0],"test-chat","",mode,"fixture",agent,agent,cfg,{},
                _media_json=json.dumps(MEDIA) if mode=="private" else "")
        real_recent,real_personal=agent_reflection._recent,agent_memory.personal
        def no_cards(db,key,now):
            frame=real_personal(db,key,now)
            return replace(frame,cards=()) if frame else frame
        for index,(typed,shape,depth) in enumerate(((False,"serial",1),(True,"serial",4),
                        (False,"fanout",4),(True,"fanout",4),(False,"serial",12),(True,"serial",32))):
            with self.subTest(typed=typed,shape=shape,depth=depth):
                marker=f"Fictional Juniper source marker Cedar-{553092+index}."
                unrelated=f"Independent Oriole knowledge {index}."
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Independent prior answer.",memories.lesson("Oriole",unrelated))
                independent=self.a.goal("Independent prior orchard worksheet")
                self.assertEqual(self.a.run(goal=independent,decide=True,route=loops.A)["state"],"completed")
                source=self.a.goal("Original fictional worksheet")
                self.provider.return_value=self.choice("clarify" if typed else "answer",marker)
                self.assertEqual(self.a.run(goal=source,route=loops.A,decide=True)["state"],"help" if typed else "completed")
                root=f"work:{source}:0" if typed else source
                selected={root}
                def only_selected(*args,**kw):
                    result=real_recent(*args,**kw)
                    if result:
                        rows,pins,omitted=result
                        return tuple(r for r in rows if r["id"] in selected),{k:v for k,v in pins.items() if k in selected},omitted
                def intermediate(route,prompt,**kw):
                    body=json.loads(prompt)["your_memory"]
                    self.assertFalse(body["reminders"])
                    self.assertEqual({r["id"] for r in body["recent_observations"]},selected)
                    self.assertIn(marker,prompt)
                    return self.choice("answer",marker)
                work=[]
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_selected):
                    self.provider.side_effect=intermediate
                    for i in range(depth):
                        goal=self.a.goal(f"Intermediate worksheet {i}")
                        self.assertEqual(self.a.run(goal=goal,decide=True,route=loops.A)["state"],"completed")
                        work.append(goal)
                        selected={goal if shape=="serial" else root}
                    selected=set(work[-4:])
                    def derive(route,prompt,**kw):
                        body=json.loads(prompt)["your_memory"]
                        self.assertFalse(body["reminders"])
                        self.assertEqual({r["id"] for r in body["recent_observations"]},selected)
                        self.assertIn(marker,prompt)
                        return self.choice("answer","Distinct derived answer.",memories.lesson("Bridge","Learned "+marker))
                    child=self.a.goal("Independent bridge worksheet")
                    self.provider.side_effect=derive
                    self.assertEqual(self.a.run(goal=child,decide=True,route=loops.A)["state"],"completed")
                derived,=[r for r in self.a.reflections() if r["insight"]=="Learned "+marker]
                if typed:
                    self.a.provide(source,"Requested independent evidence.", question_id=current_question(self.a, source))
                    self.provider.side_effect=None
                    self.provider.return_value=json.dumps(dict(text="Different completed answer.",reflection=memories.lesson("",""))),(30,8)
                    self.assertEqual(self.a.run(goal=source,route=loops.A)["text"],"Different completed answer.")
                warm=Agent(self.f.path)
                with warm.store() as db:
                    self.assertTrue(all(agent_recall.work_pin(db,g,warm,authored=True) for g in [*work,child]))
                    self.assertTrue(agent_recall.work_pin(db,root,warm,authored=True))
                    original={r[0]:r[1] for r in db.execute("SELECT goal,sources FROM agent_iteration_context WHERE retired=0") if r[0] in [*work,child]}
                    self.assertEqual(set(original),set([*work,child]))
                    rows,_=agent_context.recent(db,warm,agent_context.PRIVATE)
                    self.assertIn(marker,str(rows))
                # Actual worker-side private/Meet model context, no provider or room transmission.
                calls_open=[]
                if shape=="fanout":
                    for mode in ("private","meet"):
                        opened=grant(warm,mode);seen=calls.ContextPins()
                        self.assertIn(marker,calls.live_context(opened,seen=seen))
                        self.assertTrue(opened.context_access(agent_context.families(seen),pins=seen))
                        calls_open.append((mode,opened,seen))
                self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
                operation=self.a.share("result",source)
                cold=Agent(self.f.path);cold._binding=self.a._binding
                self.assertFalse(cold.withdraw(operation))
                for phase in ("pending","acknowledged"):
                    if phase=="acknowledged":
                        cold._studio=Mock();cold._studio.withdraw.return_value=True
                        self.assertEqual(cold.sync(only=operation),[dict(operation=operation,state="withdrawn")])
                        self.assertEqual(cold.sync(only=operation),[])
                        cold._studio.send.assert_not_called()
                    for worker in (warm,Agent(self.f.path)):
                        with worker.store() as db:
                            for goal in [*work,child]:
                                self.assertIsNone(agent_recall.work_pin(db,goal,worker,authored=True))
                                self.assertEqual(agent_recall.context_evidence(db,goal,worker,authored=True),(None,()))
                                # Ordinary named/historical audit is not a current qualified work pin.
                                self.assertTrue(agent_recall.record_pin(db,goal))
                                saved=db.execute("SELECT sources,retired FROM agent_iteration_context WHERE goal=?",(goal,)).fetchone()
                                self.assertEqual((saved["sources"],saved["retired"]),(original[goal],1))
                            self.assertIsNone(agent_recall.exact_record(db,root,worker))
                            self.assertTrue(agent_recall.work_pin(db,independent,worker,authored=True))
                            self.assertIsNone(agent_memory.open_reflection(db,"reflection:"+derived["id"]))
                            self.assertIsNotNone(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone())
                            rows,_=agent_context.recent(db,worker,agent_context.PRIVATE)
                            self.assertNotIn(marker,str(rows))
                        self.assertEqual(worker.run(goal=work[-1])["text"],marker)
                        self.assertEqual(worker.run(goal=child)["text"],"Distinct derived answer.")
                        self.assertTrue(any(r["insight"]==unrelated for r in worker.reflections()))
                    for mode,opened,seen in calls_open:
                        if phase=="pending":
                            self.assertFalse(opened.context_access(agent_context.families(seen),pins=seen))
                            self.assertIn("withdrawn",calls.live_context(opened,seen=seen))
                        self.assertNotIn(marker,calls.live_context(opened,seen=seen))
                        self.assertNotIn(marker,calls.live_context(grant(Agent(self.f.path),mode)))
                        self.assertEqual(calls.live_context(grant(Agent(self.f.path),"public")),"")
                if index==5:
                    # Portable transfers deliberately omit private brain and original local eligibility.
                    archive=Path(self.f.path).with_name("retirement-transfer.json")
                    cold.export(archive)
                    restored=Agent.restore(Path(self.f.path).with_name("retirement-restored"),archive)
                    restored.memory(enabled=True)
                    self.assertEqual(restored.run(goal=work[-1])["text"],marker)
                    self.assertEqual(restored.run(goal=child)["text"],"Distinct derived answer.")
                    with restored.store() as db:
                        self.assertIsNone(agent_recall.work_pin(db,work[-1],restored,authored=True))
                        self.assertIsNone(agent_recall.exact_record(db,work[-1],restored))
                        self.assertFalse(db.execute("SELECT 1 FROM originated").fetchone())
                    self.assertNotIn(marker,str(restored.history("Juniper")))

    def test_withdrawal_crosses_aged_producing_reflections(self):
        from dataclasses import replace
        from studio import agent_reflection
        from studio.agent_connector import Binding
        self.f.grant(loops.A,calls=120)
        clock=self.enterContext(patch.object(agent_local,"now"))
        review=self.enterContext(patch.object(agent_memory.time,"time"))
        real_recent,real_personal=agent_reflection._recent,agent_memory.personal
        def no_cards(db,key,now):
            frame=real_personal(db,key,now)
            return replace(frame,cards=()) if frame else frame
        for link in (False,True):
            with self.subTest(link=link):
                clock.return_value=review.return_value=memories.NOW+(60*agent_memory.DAY if link else 0)
                marker=f"Fictional aged {'linked' if link else 'passive'} calibration Cedar-312288."
                topic=f"Rare {'linked' if link else 'passive'} Juniper calibration"
                self.provider.side_effect=None
                independent=self.a.goal("Independent orchard measurement")
                self.provider.return_value=self.choice("answer","Independent orchard answer.",memories.lesson("Orchard","Oriole remains independent.",importance="high"))
                self.assertEqual(self.a.run(goal=independent,route=loops.A,decide=True)["state"],"completed")
                seed=self.a.goal(topic)
                self.provider.return_value=self.choice("answer",marker)
                self.assertEqual(self.a.run(goal=seed,route=loops.A,decide=True)["state"],"completed")
                selected={seed}
                def only_source(*args,**kw):
                    result=real_recent(*args,**kw)
                    if result:
                        rows,pins,omitted=result
                        return tuple(r for r in rows if r["id"] in selected),{k:v for k,v in pins.items() if k in selected},omitted
                def learn_first(route,prompt,**kw):
                    body=json.loads(prompt)["your_memory"]
                    self.assertEqual([r["id"] for r in body["recent_observations"]],[seed])
                    self.assertIn(marker,prompt)
                    return self.choice("answer","First bridge answer.",memories.lesson(topic,"First learned "+marker,importance="low"))
                first=self.a.goal(topic)
                self.provider.side_effect=learn_first
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_source):
                    self.assertEqual(self.a.run(goal=first,route=loops.A,decide=True)["state"],"completed")
                parent,=[r for r in self.a.reflections() if r["insight"]=="First learned "+marker]
                # Push the original goal completely out of the bounded recent-work tail.
                selected.clear()
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Independent filler answer.")
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",return_value=None):
                    for n in range(9):
                        filler=self.a.goal(f"Unrelated worksheet {n}")
                        self.assertEqual(self.a.run(goal=filler,route=loops.A,decide=True)["state"],"completed")
                def derive(prior,importance,label):
                    key="reflection:"+prior["id"]
                    goal=self.a.goal(topic,**(dict(loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0)) if link else {}))
                    seen=[]
                    selected.clear();selected.add(key)
                    def model(route,prompt,**kw):
                        seen.append(json.loads(prompt)["your_memory"])
                        if link and len(seen)==1:
                            self.assertNotIn(marker,prompt)
                            return self.choice("reconsider",dict(query="",cursor="",open=[key]))
                        if link:
                            self.assertEqual([r["source_id"] for r in seen[-1]["reminders"]],[key])
                        else:
                            self.assertEqual([r["id"] for r in seen[-1]["recent_observations"]],[key])
                        self.assertIn(marker,prompt)
                        return self.choice("answer",label+" answer.",memories.lesson(topic,label+" learned "+marker,importance=importance))
                    self.provider.side_effect=model
                    with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=(lambda *a,**kw:None) if link else only_source):
                        if link:
                            self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
                            self.assertEqual(Agent(self.f.path).run(goal=goal,steps=1)["state"],"completed")
                        else:
                            self.assertEqual(self.a.run(goal=goal,route=loops.A,decide=True)["state"],"completed")
                    return goal,next(r for r in self.a.reflections() if r["insight"]==label+" learned "+marker)
                second,middle=derive(parent,"low","Second")
                child,retained=derive(middle,"high","Third")
                clock.return_value+=30*agent_memory.DAY;review.return_value=clock.return_value
                with self.a.store(write=True) as db:
                    agent_memory.compact(db,clock.return_value)
                    self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id IN (?,?)",(parent["id"],middle["id"])).fetchone())
                    original=agent_recall.exact_record(db,"reflection:"+retained["id"])
                    self.assertIn(marker,original["text"])
                    self.assertTrue(agent_recall.work_pin(db,independent,self.a,authored=True))
                self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
                operation=self.a.share("result",seed)
                cold=Agent(self.f.path)
                self.assertFalse(cold.withdraw(operation))
                with cold.store() as db:
                    self.assertIsNone(agent_recall.work_pin(db,first,cold,authored=True))
                    self.assertIsNone(agent_recall.work_pin(db,second,cold,authored=True))
                    self.assertIsNone(agent_recall.work_pin(db,child,cold,authored=True))
                    self.assertIsNone(agent_recall.exact_record(db,"reflection:"+retained["id"]))
                    self.assertIsNotNone(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(retained["id"],)).fetchone())
                    self.assertTrue(agent_recall.work_pin(db,independent,cold,authored=True))
                self.assertEqual(cold.run(goal=child)["text"],"Third answer.")
                self.assertTrue(any(r["insight"]=="Oriole remains independent." for r in cold.reflections()))
                self.assertFalse(any(marker in r["insight"] for r in cold.reflections()))
                self.provider.side_effect=None
                seen=[]
                def next_turn(route,prompt,**kw):
                    seen.append(prompt)
                    return self.choice("answer","New unrelated answer.")
                self.provider.side_effect=next_turn
                self.assertEqual(cold.run(goal=cold.goal(topic),route=loops.A,decide=True)["state"],"completed")
                self.assertNotIn(marker,seen[0])

    def test_reflection_forget_does_not_accept_a_work_or_unknown_source_id(self):
        from dataclasses import replace
        from studio import agent_reflection
        self.f.grant(loops.A,calls=50)
        for clarified in (False,True):
            with self.subTest(clarified=clarified):
                marker=f"Independent fictional calibration {'clarified' if clarified else 'ordinary'} Cedar-297155."
                self.provider.side_effect=None
                seed=self.a.goal("Original calibration worksheet")
                self.provider.return_value=self.choice("clarify" if clarified else "answer",marker)
                self.assertEqual(self.a.run(goal=seed,route=loops.A,decide=True)["state"],"help" if clarified else "completed")
                source=f"work:{seed}:0" if clarified else seed
                real_recent,real_personal=agent_reflection._recent,agent_memory.personal
                def no_cards(db,key,now):
                    frame=real_personal(db,key,now)
                    return replace(frame,cards=()) if frame else frame
                def only_source(*args,**kw):
                    result=real_recent(*args,**kw)
                    if result:
                        rows,pins,omitted=result
                        return tuple(r for r in rows if r["id"]==source),{k:v for k,v in pins.items() if k==source},omitted
                def learn(route,prompt,**kw):
                    self.assertIn(marker,prompt)
                    return self.choice("answer","Derived answer.",memories.lesson("Calibration","Learned "+marker))
                child=self.a.goal("Derived worksheet")
                self.provider.side_effect=learn
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_source):
                    self.assertEqual(self.a.run(goal=child,route=loops.A,decide=True)["state"],"completed")
                before=self.a.reflections()
                derived,=[r for r in before if r["insight"]=="Learned "+marker]
                with self.a.store() as db:
                    pins=[agent_recall.work_pin(db,key,self.a,authored=True) for key in (source,child)]
                    self.assertTrue(all(pins))
                    retirement=list(db.execute("SELECT goal,step,retired FROM agent_iteration_context"))
                cold=Agent(self.f.path)
                # Work links shown by a reflection are not reflection IDs.
                for key in {source,seed,child,*derived["work"],"unknown-reflection"}:
                    self.assertEqual(cold.forget_reflection(key),0)
                self.assertEqual(cold.reflections(),before)
                with cold.store() as db:
                    self.assertEqual([agent_recall.work_pin(db,key,cold,authored=True) for key in (source,child)],pins)
                    self.assertEqual(list(db.execute("SELECT goal,step,retired FROM agent_iteration_context")),retirement)
                self.assertEqual(cold.forget_reflection(derived["id"]),1)
                self.assertEqual(cold.forget_reflection(derived["id"]),0)
                self.assertTrue(cold.run(goal=child)["text"]=="Derived answer.")

    def test_fresh_and_saved_reconsideration_do_not_reopen_retired_work(self):
        from dataclasses import replace
        from studio import agent_reflection
        from studio.agent_connector import Binding
        self.f.grant(loops.A,calls=80)
        for clarified in (False,True):
            marker=f"Fictional Juniper calibration {'clarified' if clarified else 'ordinary'} Cedar-558392."
            note_text="Independent Juniper calibration result: Oriole verified."
            note=self.a.remember(note_text)
            self.provider.side_effect=None
            seed=self.a.goal("Original calibration worksheet")
            self.provider.return_value=self.choice("clarify" if clarified else "answer",marker)
            self.assertEqual(self.a.run(goal=seed,route=loops.A,decide=True)["state"],"help" if clarified else "completed")
            source=f"work:{seed}:0" if clarified else seed
            real_recent,real_personal=agent_reflection._recent,agent_memory.personal
            def no_cards(db,key,now):
                frame=real_personal(db,key,now)
                return replace(frame,cards=()) if frame else frame
            def only_source(*args,**kw):
                result=real_recent(*args,**kw)
                if result:
                    rows,pins,omitted=result
                    return tuple(r for r in rows if r["id"]==source),{k:v for k,v in pins.items() if k==source},omitted
            def intermediate(route,prompt,**kw):
                self.assertIn(marker,prompt)
                return self.choice("answer",marker)
            child=self.a.goal("Derived worksheet")
            self.provider.side_effect=intermediate
            with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_source):
                self.assertEqual(self.a.run(goal=child,route=loops.A,decide=True)["state"],"completed")
            if clarified:
                self.a.provide(seed,"An independent measurement.", question_id=current_question(self.a, seed))
                self.provider.side_effect=None
                self.provider.return_value=(json.dumps(dict(text="Different completed response.",reflection=memories.lesson("",""))),(30,8))
                self.assertEqual(self.a.run(goal=seed,route=loops.A)["state"],"completed")
            selectors=(dict(query="",cursor="",open=[child,note]),
                       dict(query="Juniper calibration",cursor="",open=[]))
            with self.a.store() as db:
                before=[agent_recall.capture_page(db,self.a,item) for item in selectors]
                self.assertTrue(all(marker in str(page) and note_text in str(page) for page,_ in before))
            self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
            operation=self.a.share("result",seed)
            cold=Agent(self.f.path)
            self.assertFalse(cold.withdraw(operation))
            with cold.store() as db:
                self.assertIsNone(agent_recall.work_pin(db,child,cold,authored=True))
                self.assertIn(marker,str(agent_recall.exact_record(db,child,cold)))
                self.assertTrue(agent_recall.record_pin(db,child,cold))
            self.assertEqual(cold.run(goal=child)["text"],marker)
            for selector,(_,pin) in zip(selectors,before):
                with self.subTest(clarified=clarified,open=bool(selector["open"])):
                    goal=cold.goal("Fresh unrelated measurement",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
                    seen=[]
                    def reconsider(route,prompt,**kw):
                        body=json.loads(prompt)
                        seen.append(body)
                        if len(seen)==1:
                            self.assertNotIn(marker,prompt)
                            return self.choice("reconsider",selector)
                        return self.choice("answer","Checked independent note.",memories.lesson("Independent","Oriole note retained."))
                    self.provider.side_effect=reconsider
                    self.assertEqual(cold.run(goal=goal,steps=1)["state"],"ready")
                    self.assertEqual(Agent(self.f.path).run(goal=goal,steps=1)["state"],"completed")
                    self.assertEqual(len(seen),2)
                    history=[row for row in seen[1]["your_memory"]["reminders"] if row.get("kind")=="history"]
                    self.assertIn(note,[row["source_id"] for row in history])
                    self.assertNotIn(child,[row["source_id"] for row in history])
                    self.assertNotIn(marker,str(seen[1]["your_memory"]))
                    with cold.store() as db:
                        page,new_pin=agent_recall.capture_page(db,cold,selector)
                        self.assertNotIn(marker,str(page))
                        self.assertIn(note_text,str(page))
                        self.assertEqual(agent_recall.restore_page(db,cold,selector,new_pin),page)
                        with self.assertRaises(ValueError):
                            agent_recall.restore_page(db,cold,selector,pin)
            self.assertIn(marker,str(cold.history(marker)))

    def test_withdrawn_goal_hides_retained_learning_from_its_ordinary_and_earlier_response(self):
        from dataclasses import replace
        from studio import agent_reflection
        from studio.agent_connector import Binding
        self.f.grant(loops.A,calls=50)
        for clarified in (False,True):
            with self.subTest(clarified=clarified):
                topic=f"Source only {'clarified' if clarified else 'ordinary'} workshop"
                marker=f"Synthetic {'clarified' if clarified else 'ordinary'} Amber-71251."
                unrelated=self.a.goal("Independent prior orchard worksheet")
                self.provider.side_effect=None
                self.provider.return_value=self.choice("answer","Unrelated prior answer.",memories.lesson("Orchard","Independent unwithdrawn knowledge."))
                self.assertEqual(self.a.run(goal=unrelated,route=loops.A,decide=True)["state"],"completed")
                seed=self.a.goal(topic)
                self.provider.return_value=self.choice("clarify" if clarified else "answer",marker)
                result=self.a.run(goal=seed,route=loops.A,decide=True,steps=1)
                self.assertEqual(result["state"],"help" if clarified else "completed")
                source=f"work:{seed}:0" if clarified else seed
                with self.a.store() as db:
                    earlier=agent_recall.exact_record(db,source,self.a)
                    self.assertIn(marker,str(earlier))
                    self.assertTrue(agent_recall.work_pin(db,source,self.a,authored=True))
                real_recent,real_personal=agent_reflection._recent,agent_memory.personal
                def no_cards(db,key,now):
                    frame=real_personal(db,key,now)
                    return replace(frame,cards=()) if frame else frame
                def only_source(*a,**kw):
                    result=real_recent(*a,**kw)
                    if not result:
                        return None
                    rows,pins,omitted=result
                    return tuple(r for r in rows if r["id"]==source),{k:v for k,v in pins.items() if k==source},omitted
                child=self.a.goal("Independent derived worksheet")
                def learn(route,prompt,**kw):
                    body=json.loads(prompt)["your_memory"]
                    self.assertFalse(body["reminders"])
                    self.assertEqual([r["id"] for r in body["recent_observations"]],[source])
                    self.assertIn(marker,prompt)
                    return self.choice("answer","Derived answer without the source text.",memories.lesson(topic,"Retain "+marker))
                self.provider.side_effect=learn
                with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_source):
                    self.assertEqual(self.a.run(goal=child,route=loops.A,decide=True)["state"],"completed")
                derived=next(r for r in self.a.reflections() if r["insight"]=="Retain "+marker)
                with self.a.store() as db:
                    self.assertTrue(agent_recall.work_pin(db,child,self.a,authored=True))
                    self.assertTrue(agent_memory.open_reflection(db,"reflection:"+derived["id"]))
                    context=json.loads(db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?",(child,)).fetchone()[0])
                    self.assertFalse(context["parents"])
                    self.assertEqual(set(context["recent"]),{source})
                if clarified:
                    self.a.provide(seed,"The requested new information arrived.", question_id=current_question(self.a, seed))
                    self.provider.side_effect=None
                    self.provider.return_value=json.dumps(dict(text="Different completed answer.",reflection=memories.lesson("",""))),(30,8)
                    self.assertEqual(self.a.run(goal=seed,route=loops.A)["text"],"Different completed answer.")
                    with self.a.store() as db:
                        self.assertEqual(agent_recall.exact_record(db,source,self.a),earlier)
                self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
                operation=self.a.share("result",seed)
                cold=Agent(self.f.path)
                self.assertFalse(cold.withdraw(operation))
                with cold.store() as db:
                    self.assertIsNone(agent_recall.exact_record(db,source,cold))
                    self.assertIsNone(agent_recall.work_pin(db,child,cold,authored=True))
                    recent={r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)}
                    self.assertTrue({source,seed,child}.isdisjoint(recent))
                    self.assertIsNotNone(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone())
                self.assertEqual(cold.run(goal=child)["text"],"Derived answer without the source text.")
                self.assertEqual(cold.run(goal=seed)["text"],"Different completed answer." if clarified else marker)
                # Actual later unrelated private model input, including passive lessons.
                test_goal=cold.goal("Fresh unrelated calibration")
                seen=[]
                def inspect_next(route,prompt,**kw):
                    seen.append(prompt)
                    return self.choice("answer","Checked unrelated worksheet.")
                self.provider.side_effect=inspect_next
                self.assertEqual(cold.run(goal=test_goal,route=loops.A,decide=True)["state"],"completed")
                self.assertEqual(len(seen),1)
                self.assertNotIn(marker,seen[0])
                self.assertIn("Independent unwithdrawn knowledge.",seen[0])
                rows=cold.reflections()
                self.assertNotIn(derived["id"],{r["id"] for r in rows})
                self.assertTrue(any(r["insight"]=="Independent unwithdrawn knowledge." for r in rows))
                with cold.store() as db:
                    self.assertIsNone(agent_memory.open_reflection(db,"reflection:"+derived["id"]))

    def test_explicit_forget_crosses_a_completed_response_bridge(self):
        self._completed_response_bridge(withdraw=False)

    def test_withdrawn_explicit_history_retires_later_private_work(self):
        from studio.agent_connector import Binding
        note=self.a.remember("A private reference for the first worksheet.")
        for options in (dict(memories=[note]),dict(context="minimal")):
            with self.subTest(options=options):
                # Both are valid explicit history, outside automatic work recall.
                seed=self.a.goal("Which package failed?",text="The amber package failed.",**options)
                self.provider.return_value=("The amber package failed.",(30,8))
                self.assertEqual(self.a.run(goal=seed,route=loops.A)["state"],"completed")
                bridge=self.a.goal("Inspect the worksheet.",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
                self.provider.return_value=self.choice("reconsider",dict(query="",cursor="",open=[seed]))
                self.assertEqual(self.a.run(goal=bridge)["state"],"ready")
                self.provider.return_value=self.choice("answer","Bridge finding.")
                self.assertEqual(self.a.run(goal=bridge)["state"],"completed")
                self.assertIn("amber package",self.provider.call_args.args[1])
                child=self.a.goal("Review another worksheet.")
                self.provider.return_value=self.choice("answer","Derived answer.",memories.lesson("Worksheet","Derived lesson."))
                self.assertEqual(self.a.run(goal=child,route=loops.A,decide=True)["state"],"completed")
                self.assertIn("Bridge finding.",self.provider.call_args.args[1])
                self.assertIn("Derived lesson.",str(self.a.reflections()))
                self.a._binding=Binding("offline-workspace",self.a.actor,self.a.identity,1)
                self.assertFalse(self.a.withdraw(self.a.share("result",seed)))
                cold=Agent(self.f.path)
                self.assertFalse(cold.reflections())
                with cold.store() as db:
                    page=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[seed,bridge,child]))
                    self.assertFalse(page["items"])
                    self.assertTrue(agent_recall.record_pin(db,child))

    def test_queued_note_withdrawal(self):
        self._withdraw_note("queued")

    def test_shared_note_withdrawal(self):
        self._withdraw_note("shared")

    def test_note_withdrawal_discovered_on_sync(self):
        self._withdraw_note("sync")

    def test_direct_note_with_same_id_as_unrelated_work(self):
        self._withdraw_note("direct")

    def _withdraw_note(self, mode):
        from unittest.mock import Mock
        from studio.agent_connector import Binding
        def learn(label, collision=None):
            note=self.a.remember(label+" package failed.")
            if collision:
                # The earlier reader saw work. The new one sees a note with the same ID.
                with self.a.store(write=True) as db:
                    db.execute("UPDATE memories SET id=? WHERE id=?",(collision,note))
                note=collision
            seed=self.a.goal("Which package failed?",memories=[note])
            self.provider.return_value=(label+" package failed.",(30,8))
            self.assertEqual(self.a.run(goal=seed,route=loops.A)["state"],"completed")
            self.assertIn(label+" package failed.",self.provider.call_args.args[1])
            bridge=self.a.goal("Check the record.",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
            source=note if collision else seed
            self.provider.return_value=self.choice("reconsider",dict(query="",cursor="",open=[source]))
            self.assertEqual(self.a.run(goal=bridge)["state"],"ready")
            self.provider.return_value=self.choice("answer",label+" finding.")
            self.assertEqual(self.a.run(goal=bridge)["state"],"completed")
            prompt=self.provider.call_args.args[1]
            self.assertIn(label+" package failed.",prompt)
            cards=json.loads(prompt)["your_memory"]["reminders"]
            self.assertIn("note" if collision else "work",[c["source_kind"] for c in cards if c.get("source_id")==source])
            child=self.a.goal("Review the finding.")
            self.provider.return_value=self.choice("answer",label+" conclusion.",memories.lesson("Checklist",label+" lesson."))
            self.assertEqual(self.a.run(goal=child,route=loops.A,decide=True)["state"],"completed")
            self.assertIn(label+" finding.",self.provider.call_args.args[1])
            self.assertIn(label+" lesson.",str(self.a.reflections()))
            return note,seed,bridge,child
        control=learn("Birch")
        note,seed,bridge,child=learn("Maple",control[1] if mode=="direct" else None)
        self.a._binding=Binding("offline-workspace",self.a.actor,self.a.identity,1)
        op=self.a.share("memory",note)
        if mode=="shared":
            self.a._studio=Mock()
            self.a._studio.withdrawn.return_value=False
            self.a._studio.send.return_value=dict(operation=op,state="shared")
            self.assertEqual(self.a.sync(only=op),[dict(operation=op,state="shared")])
        cold=Agent(self.f.path)
        cold._binding=self.a._binding
        def check(phase):
            fresh=Agent(self.f.path)
            with fresh.store() as db:
                def opened(ids):
                    page=agent_recall.model_page(db,fresh,dict(query="",cursor="",open=list(ids)))
                    return [row["id"] for row in page["items"]]
                self.assertEqual(opened(control),list(control))
                with self.subTest(phase=phase,view="history"):
                    self.assertFalse(opened([seed,bridge,child]))
            self.assertEqual(fresh.run(goal=child)["text"],"Maple conclusion.")
            with self.subTest(phase=phase,view="lessons"):
                self.assertEqual([row["insight"] for row in fresh.reflections()],["Birch lesson."])
        if mode!="sync":
            self.assertFalse(cold.withdraw(op))
            check("pending")
        cold._studio=Mock()
        cold._studio.withdraw.return_value=cold._studio.withdrawn.return_value=True
        self.assertEqual(cold.sync(only=op),[dict(operation=op,state="withdrawn")])
        cold._studio.send.assert_not_called()
        check("acknowledged")
        self.assertEqual(self.provider.call_count,8)
        self.provider.return_value=self.choice("answer","New review.")
        self.assertEqual(cold.run(goal=cold.goal("Fresh checklist"),route=loops.A,decide=True)["state"],"completed")
        self.assertIn("Birch lesson.",self.provider.call_args.args[1])
        self.assertNotIn("Maple lesson.",self.provider.call_args.args[1])

    def test_withdrawn_result_hides_learning_across_completed_response_bridge(self):
        self._completed_response_bridge(withdraw=True)

    def _completed_response_bridge(self, *, withdraw):
        from dataclasses import replace
        from studio import agent_reflection
        topic="Rare Juniper bridge source"
        marker="Real fictional bridge marker 771033."
        seed=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("answer","Earlier answer.",memories.lesson(topic,marker))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        first=self.a.goal(topic,loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("clarify",marker)
        self.assertEqual(self.a.run(goal=first)["state"],"help")
        previous=f"work:{first}:0"
        real_recent,real_personal=agent_reflection._recent,agent_memory.personal
        def no_cards(db,key,now):
            frame=real_personal(db,key,now)
            return replace(frame,cards=()) if frame else frame
        def only_previous(*a,**kw):
            result=real_recent(*a,**kw)
            if not result:
                return None
            rows,pins,omitted=result
            return (tuple(r for r in rows if r["id"]==previous),
                    {k:v for k,v in pins.items() if k==previous},omitted)
        bridge=self.a.goal("Independent bridge worksheet")
        def complete(route,prompt,**kw):
            body=json.loads(prompt)["your_memory"]
            self.assertEqual([r["id"] for r in body["recent_observations"]],[previous])
            self.assertIn(marker,prompt)
            return self.choice("answer",marker,memories.lesson("Bridge","A derived bridge lesson."))
        with patch.object(agent_memory,"personal",side_effect=no_cards),patch.object(agent_reflection,"_recent",side_effect=only_previous):
            self.provider.side_effect=complete
            self.assertEqual(self.a.run(goal=bridge,decide=True,route=loops.A)["state"],"completed")
            previous=bridge
            last=self.a.goal("Independent downstream worksheet",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
            def decline(route,prompt,**kw):
                body=json.loads(prompt)["your_memory"]
                self.assertEqual([r["id"] for r in body["recent_observations"]],[previous])
                self.assertIn(marker,prompt)
                return self.choice("decline",marker)
            self.provider.side_effect=decline
            self.assertEqual(self.a.run(goal=last)["state"],"help")
        key=f"work:{last}:0"
        with self.a.store() as db:
            self.assertTrue(agent_recall.work_pin(db,key,self.a,authored=True))
        derived,=[r for r in self.a.reflections() if r["topic"]=="Bridge"]
        if withdraw:
            from studio.agent_connector import Binding
            self.a._binding=Binding("fictional-offline-workspace",self.a.actor,self.a.identity,1)
            operation=self.a.share("result",seed)
            self.assertFalse(Agent(self.f.path).withdraw(operation))
        else:
            self.assertEqual(self.a.forget_reflection(parent["id"]),2)
        self.assertEqual(self.a.reflections(),[])
        with self.a.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,key,self.a,authored=True))
            self.assertIsNone(agent_recall.work_pin(db,bridge,self.a,authored=True))
            self.assertIsNone(agent_recall.exact_record(db,key,self.a))
            self.assertIsNone(agent_memory.open_reflection(db,"reflection:"+derived["id"]))
            self.assertEqual(bool(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone()),withdraw)
        self.assertEqual(Agent(self.f.path).run(goal=bridge)["text"],marker)

    def test_ordinary_tool_and_actual_summary_share_exact_private_memory(self):
        from studio import agent_context
        from studio.agent_connector import Binding
        from tests.test_agent_tools import module
        marker="Fictional Quartz calibration Cedar-682012 reading"
        answer="Distinct own conclusion Oriole-682012."
        raw="Private calibration specimen input."
        private=self.a.remember("Private separate notebook Saffron-221102.")
        self.a.memory(core=[private])
        authored=self.a.author(dict(name="calibration",purpose="Read the measured Quartz calibration tag.",
            contract=dict(input="string",output="string"),
            source=module(f"(i32.const {len(marker)})",before=f'(data (i32.const 32768) "{marker}")'),
            tests=[dict(input="plate A",output=marker),dict(input="plate B",output=marker)]),objective="Quartz calibration reader")
        self.assertTrue(authored["ok"],authored)
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            action=next(k for k,v in body["methods"].items() if v["name"]=="calibration")
            return json.dumps(dict(action=action,text="Read the measured tag.",**(
                {"next":"keep"} if "next" in actual_functions(kw).get("work_tool",{}).get("properties",{}) else {}))),(30,8)
        self.provider.side_effect=choose
        goal=self.a.goal("Read the Quartz calibration tag and review it.",text="Private calibration worksheet.",args=raw,tool="auto")
        result=self.a.run(goal=goal,route=loops.A,decide=True,steps=2)
        self.assertEqual(result["state"],"ready")
        cold=Agent(self.f.path);key=f"work:{goal}:1"
        selector=dict(query="",cursor="",open=[key])
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT phase,step,result FROM goals WHERE id=?",(goal,)).fetchone()),("summarize",2,""))
            checkpoint=db.execute("SELECT phase,value FROM checkpoints WHERE goal=? AND step=1",(goal,)).fetchone()
            self.assertEqual((checkpoint[0],json.loads(checkpoint[1])),("tool",marker))
            record=agent_recall.exact_record(db,key)
            self.assertEqual((record["source_kind"],record["who"],record["origin"],record["audience"]),
                             ("tool_result","calibration","internal","agent_private"))
            self.assertNotIn(raw,str(record))
            page,pin=agent_recall.capture_page(db,cold,selector)
            self.assertEqual(page["items"],[record])
            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),page)
            self.assertIn(marker,str(cold.history("Quartz calibration")))
            self.assertIsNone(agent_recall.exact_record(db,goal))
            self.assertIsNone(agent_recall.exact_record(db,f"work:{goal}:0"))  # synthetic tool-selection status not own speech
        other=cold.goal("Fresh independent worksheet.")
        seen=[]
        def later(route,prompt,**kw):
            seen.append(json.loads(prompt)["your_memory"])
            return self.choice("answer","Unrelated answer.")
        self.provider.side_effect=later
        self.assertEqual(cold.run(goal=other,route=loops.A,decide=True)["state"],"completed")
        observed,=[r for r in seen[0]["recent_observations"] if r["id"]==key]
        self.assertEqual((observed["text"],observed["source_kind"],observed["who"]),(marker,"tool_result","calibration"))
        pc=self.provider.call_count
        summary_prompts=[]
        def summarize(route,prompt,**kw):
            summary_prompts.append(prompt)
            return answer,(30,8)
        self.provider.side_effect=summarize
        self.assertEqual(cold.run(goal=goal,route=loops.A)["text"],answer)
        self.assertEqual(self.provider.call_count,pc+1)
        self.assertEqual(len(summary_prompts),1)
        self.assertIn(marker,summary_prompts[0])
        self.assertNotIn(raw,summary_prompts[0])
        self.assertNotIn("Saffron-221102",summary_prompts[0])
        self.assertNotIn("your_memory",summary_prompts[0])  # no expansion of the separately metered input
        with cold.store() as db:
            self.assertTrue(agent_recall.work_pin(db,goal,cold,authored=True))
            sources=json.loads(db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=2",(goal,)).fetchone()[0])
            self.assertEqual(set(sources["local_records"]),{key})
            self.assertEqual(agent_recall.exact_record(db,key),record)
            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),page)
            rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            self.assertIn(answer,[r["body"]["text"] for r in rows])
            self.assertNotIn(key,[r["id"] for r in rows])
        seen.clear();self.provider.side_effect=later
        self.assertEqual(cold.run(goal=cold.goal("Another independent worksheet"),route=loops.A,decide=True)["state"],"completed")
        self.assertIn(answer,[r["text"] for r in seen[0]["recent_observations"]])
        self.assertEqual(cold.run(goal=goal)["text"],answer)
        # A pure exact delivery has no own authored summary. Its canonical
        # tool observation remains current, rather than creating a second answer.
        other=cold.goal("Read another Quartz calibration.",args="other sample",tool="auto",exact=True)
        self.provider.side_effect=choose
        count=self.provider.call_count
        self.assertEqual(cold.run(goal=other,route=loops.A,decide=True,steps=3)["text"],marker)
        self.assertEqual(self.provider.call_count,count+1)
        pure=f"work:{other}:1"
        with cold.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,other,cold,authored=True))
            self.assertEqual(agent_recall.exact_record(db,pure)["source_kind"],"tool_result")
            self.assertIn(pure,[r["id"] for r,_ in agent_recall.recent_work(db,cold,authored=True)])
            self.assertEqual(agent_recall.model_page(db,cold,dict(query="",cursor="",open=[other]))["items"],[])
            self.assertIn(marker,agent_recall.exact_record(db,other)["text"])  # deliberate raw audit
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
        # A deliberately withdrawn original result retires its source, not
        # unrelated pure work or the immutable named answer.
        cold._binding=Binding("fictional-offline-workspace",cold.actor,cold.identity,1)
        operation=cold.share("result",goal)
        self.assertFalse(Agent(self.f.path).withdraw(operation))
        with cold.store() as db:
            self.assertIsNone(agent_recall.work_pin(db,goal,cold,authored=True))
            self.assertIsNone(agent_recall.exact_record(db,key))
            self.assertEqual(agent_recall.exact_record(db,pure)["source_kind"],"tool_result")
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,cold,selector,pin)
        self.assertEqual(cold.run(goal=goal)["text"],answer)

    def test_settled_tool_observation_enters_same_memory_before_terminal_answer(self):
        from studio import agent_context, agent_tools
        from tests.test_agent_tools import module
        marker="Quartz calibration tag Cedar-648291-READY"
        raw_input="Private calibration fixture input."
        authored=self.a.author(dict(name="calibration",purpose="Read the measured Quartz calibration tag.",
            contract=dict(input="string",output="string"),
            source=module(f"(i32.const {len(marker)})",before=f'(data (i32.const 32768) "{marker}")'),
            tests=[dict(input="plate A",output=marker),dict(input="plate B",output=marker)]),objective="Quartz calibration reader")
        self.assertTrue(authored["ok"],authored)
        goal=self.a.goal("Read the Quartz calibration tag and review it.",text="Private calibration worksheet.",args=raw_input,
            loop=dict(route=loops.A,effort="low",steps=5,budget_micros=0))
        def choose(route,prompt,**kw):
            methods=json.loads(prompt)["methods"]
            action=next(k for k,v in methods.items() if v["name"]=="calibration")
            return self.choice(action,"Read the measured tag.")
        self.provider.side_effect=choose
        self.assertEqual(self.a.run(goal=goal,steps=2)["state"],"ready")
        fresh=Agent(self.f.path)
        key=f"work:{goal}:1"
        selector=dict(query="",cursor="",open=[key])
        with fresh.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,phase,step,result FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("loop_ready","iterate",2,""))
            value=json.loads(db.execute("SELECT value FROM checkpoints WHERE goal=? AND step=1",(goal,)).fetchone()[0])
            self.assertEqual(value,dict(ok=True,value=marker))
            self.assertIsNone(agent_recall.exact_record(db,goal))
            record=agent_recall.exact_record(db,key)
            self.assertIsNotNone(record)
            self.assertEqual((record["source"],record["source_kind"],record["who"],record["origin"],record["audience"]),
                             ("work","tool_result","calibration","internal","agent_private"))
            self.assertEqual(record["goal"],goal)
            self.assertIn("Observed result\n"+marker,record["text"])
            self.assertNotIn(raw_input,str(record));self.assertNotIn("Private calibration worksheet",str(record))
            self.assertIn(marker,str(fresh.history("Quartz calibration")))
            page,pin=agent_recall.capture_page(db,fresh,selector)
            self.assertEqual(page["items"],[record])
            self.assertEqual(agent_recall.restore_page(db,fresh,selector,pin),page)
            rows,_=agent_context.recent(db,fresh,agent_context.PRIVATE)
            item,=[r for r in rows if r["id"]==key]
            self.assertEqual(agent_context.payload(item)["text"],marker)
            self.assertEqual(agent_context.open_ids(db,fresh,agent_context.PRIVATE,[key])[0]["body_stamp"],item["body_stamp"])
            self.assertEqual(agent_context.open_ids(db,fresh,["reflection"],[key]),[])
        with fresh.store(write=True) as db:
            db.execute("SAVEPOINT different_scope")
            try:
                db.execute("CREATE TABLE IF NOT EXISTS agent_goal_scope(goal TEXT PRIMARY KEY,scope TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO agent_goal_scope VALUES(?,?)",(goal,"previous-seat"))
                self.assertIsNone(agent_recall.work_pin(db,key,fresh,authored=True))
                self.assertFalse(agent_context.open_ids(db,fresh,agent_context.PRIVATE,[key]))
                self.assertIsNone(agent_recall.context_origins(db,{key:agent_recall.record_pin(db,key)}))
                self.assertEqual(agent_recall.exact_record(db,key),record)  # local explicit history remains
            finally:
                db.execute("ROLLBACK TO different_scope")
                db.execute("RELEASE different_scope")
        other=fresh.goal("What did the Quartz calibration tool observe earlier?",
                         loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seen=[]
        def ask(route,prompt,**kw):
            body=json.loads(prompt);view=body["your_memory"]
            self.assertNotIn(raw_input,prompt)
            if not seen:
                row,=[r for r in view["recent_observations"] if r["id"]==key]
                self.assertEqual(row["text"],marker)
                seen.append(True)
                return self.choice("reconsider",dict(query="Quartz calibration",cursor="",open=[]))
            entry,=[r for r in view["reminders"] if r.get("source_id")==key]
            self.assertEqual((entry["source_kind"],entry["origin"],entry["who"]),("tool_result","internal","calibration"))
            self.assertIn(marker,str(entry));self.assertEqual(prompt.count(marker),1)
            seen.append(True)
            return self.choice("answer","Use the measured calibration tag.",
                memories.lesson("Quartz calibration", "Inspect the measured tag before review.",used=[entry["number"]]))
        self.provider.side_effect=ask
        self.assertEqual(fresh.run(goal=other,steps=1)["state"],"ready")
        self.assertEqual(Agent(self.f.path).run(goal=other,steps=1)["state"],"completed")
        self.assertEqual(seen,[True,True])
        lesson,=fresh.reflections("Quartz calibration")
        self.assertEqual(lesson["insight"],"Inspect the measured tag before review.")
        with fresh.store() as db:
            linked=agent_recall.exact_record(db,"reflection:"+lesson["id"])
            self.assertTrue(any(link["id"]==key for link in linked["links"]))
        def original(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertEqual(body["observations"][0]["value"],marker)
            self.assertEqual(prompt.count(marker),1)  # already present in the original work context
            return self.choice("answer","Measured "+marker)
        self.provider.side_effect=original
        self.assertEqual(fresh.run(goal=goal,steps=1)["state"],"completed")
        with fresh.store(write=True) as db:
            self.assertEqual(agent_recall.restore_page(db,fresh,selector,pin),page)
            self.assertEqual(agent_recall.exact_record(db,key),record)
            recent=agent_recall.recent_work(db,fresh,authored=True)
            self.assertNotIn(key,[r["id"] for r,_ in recent])
            self.assertIn(goal,[r["id"] for r,_ in recent])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
            self.assertEqual(self.provider.call_count,4)
            # Retirement changes future execution, not already observed facts.
            db.execute("UPDATE agent_tool_versions SET state='withdrawn' WHERE tool=?",(authored["id"],))
            self.assertEqual(agent_recall.exact_record(db,key),record)
            self.assertTrue(fresh.reflections("Quartz calibration"))
            db.execute("SAVEPOINT withdrawn_source")
            try:
                db.execute("INSERT INTO selected VALUES('obs-test','result',?,'d','w',1,'withdrawing','',1)",(goal,))
                self.assertIsNone(agent_recall.exact_record(db,key))
                self.assertIsNone(agent_recall.exact_record(db,"reflection:"+lesson["id"]))
            finally:
                db.execute("ROLLBACK TO withdrawn_source")
                db.execute("RELEASE withdrawn_source")
            # The original private source and receipt must still match. A
            # changed checkpoint is never quietly presented as an observation.
            db.execute("UPDATE checkpoints SET value=? WHERE goal=? AND step=1",(json.dumps(dict(ok=True,value="password=synthetic")),goal))
            self.assertIsNone(agent_recall.exact_record(db,key))
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+lesson["id"]))
            self.assertNotIn("password=synthetic",str(fresh.history("Quartz calibration")))

    def test_ongoing_tool_observations_use_the_existing_bounded_exact_pages(self):
        from tests.test_agent_tools import module
        result="Quartz observation: " + "A "*1800 + "end marker."
        authored=self.a.author(dict(name="calibration",purpose="Read the measured Quartz notes.",
            contract=dict(input="string",output="string"),
            source=module(f"(i32.const {len(result)})",before=f'(data (i32.const 32768) "{result}")'),
            tests=[dict(input="plate A",output=result),dict(input="plate B",output=result)]),objective="Quartz measurement")
        self.assertTrue(authored["ok"],authored)
        goal=self.a.goal("Review the Quartz notes from the original input.",args="plate C",
            loop=dict(route=loops.A,effort="low",steps=7,budget_micros=0))
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            action=next(k for k,v in body["methods"].items() if v["name"]=="calibration" and v["source"]=="input")
            return self.choice(action,"Read the measurement.")
        self.provider.side_effect=choose
        for _ in range(3):
            self.assertEqual(Agent(self.f.path).run(goal=goal,steps=2)["state"],"ready")
        fresh=Agent(self.f.path)
        keys=[f"work:{goal}:{step}" for step in (1,3,5)]
        seen={k:"" for k in keys};pages=0
        selector=dict(query="",cursor="",open=keys)
        with fresh.store() as db:
            for _ in range(6):
                page,pin=agent_recall.capture_page(db,fresh,selector)
                pages+=1
                self.assertLessEqual(len(json.dumps(page,ensure_ascii=False,separators=(",",":")).encode()),9000)
                self.assertEqual(agent_recall.restore_page(db,fresh,selector,pin),page)
                for row in page["items"]:
                    self.assertEqual(row["source_kind"],"tool_result")
                    seen[row["id"]]+=row["text"]
                if not page.get("cursor"):
                    break
                selector=dict(selector,cursor=page["cursor"])
            self.assertGreater(pages,1)
            self.assertFalse(page.get("cursor"))
            for key in keys:
                self.assertEqual(seen[key],agent_recall.exact_record(db,key)["text"])
                self.assertIn(result,seen[key])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],3)

    def test_old_result_reopens_as_a_method_input_after_the_window_moves(self):
        from studio import agent_models
        from tests.test_agent_tools import module
        authored=self.a.author(dict(name="shorten",purpose="Drop the last ASCII character.",
            contract=dict(input="string",output="string"),
            source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (i32.sub (local.get 0) (i32.const 1))"),
            tests=[dict(input="plate A",output="plate "),dict(input="door",output="doo")]),objective="Shorten text")
        self.assertTrue(authored["ok"],authored)
        raw="Line\n" + '"'*3800 + "0123456789"
        goal=self.a.goal("Check short prefixes.",args=raw,
            loop=dict(route=loops.A,effort="low",steps=22,budget_micros=0))
        key=agent_recall.work_observation_id(goal,1)
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            n=self.provider.call_count
            sources={v["source"]:k for k,v in body["methods"].items() if v["name"]=="shorten"}
            if n<=9:
                action=sources["input" if n==1 else f"result:{2*n-3}"]
                call=dict(id="shorten",name="work_tool",arguments=dict(choice=action,text="",next="keep"))
                return agent_models.NativeTurn(f"Check {n}. "+"Prefix of interest. "*43,call),(30,8)
            if n==10:
                self.assertNotIn("result:1",sources)
                own=[r for r in body["observations"] if r.get("source_kind")=="authored_text"]
                self.assertTrue(0<len(own)<9)
                self.assertIn("Check 9.",own[-1]["text"])
                self.assertNotIn("result:1",[r["source"] for r in body["observations"]])
                self.assertEqual(body["observations"][-1]["value"],raw[:-9])
                return self.choice("reconsider",dict(query="",cursor="",open=[key]))
            if n==11:
                self.assertIn(key,prompt)
                return self.choice(sources["result:1"],"Use the original measurement.")
            self.assertEqual(body["observations"][-1]["value"],raw[:-2])
            return self.choice("answer","Checked.")
        self.provider.side_effect=choose
        for steps in [2]*9+[1,1,1]:
            result=Agent(self.f.path).run(goal=goal,steps=steps)
            self.assertEqual(result["state"],"ready",result)
        self.assertEqual(Agent(self.f.path).run(goal=goal,steps=1)["state"],"completed")
        with self.a.store() as db:
            self.assertIn(raw[:-1],agent_recall.exact_record(db,key)["text"])
            self.assertIn("Check 1.",agent_recall.exact_record(db,agent_recall.work_observation_id(goal,0))["text"])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],10)

    def test_pure_tool_model_switch_terminal_reflection_survives_restart(self):
        self.f.tools()
        goal=self.a.goal("Quartz length calculation.",text="Measure the Quartz input.",
            args="abcd",loop=dict(route=loops.A,effort="low",steps=5,budget_micros=0))
        seen=[]
        def model(route,prompt,**kw):
            fields=actual_functions(kw)
            self.assertIn("remember_reflection",fields)
            body=json.loads(prompt)
            self.assertIn("I prefer verified observations.",body["your_memory"]["profile"])
            self.assertNotIn("abcd",prompt)
            self.assertNotIn("Intermediate guess",str(body["your_memory"]))
            seen.append(route)
            if len(seen)==1:
                action=next(k for k,v in body["methods"].items() if v["name"]=="count" and v["source"]=="input")
                return self.choice(action,"Count.",next=loops.B+"/low")
            if len(seen)==2:
                self.assertEqual(body["observations"][0]["value"],4)
                action=next(k for k,v in body["methods"].items() if v["name"]=="double")
                return self.choice(action,"Double.")
            self.assertEqual([v["value"] for v in body["observations"]],[4,8])
            return self.choice("answer","Quartz result was 8.",memories.lesson("Quartz","Check length before doubling."))
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal)["state"],"ready")
        self.assertEqual(self.a.reflections(),[])
        self.assertEqual(self.pending(),0)
        self.assertEqual(Agent(self.f.path).run(goal=goal,steps=3)["state"],"ready")
        self.assertEqual(self.a.reflections(),[])
        self.assertEqual(self.pending(),0)
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaises(RuntimeError):
                Agent(self.f.path).run(goal=goal)
        self.assertEqual(seen,[loops.A,loops.B,loops.B])
        self.assertEqual(self.pending(),1)
        self.assertEqual(self.a.reflections(),[])
        self.assertNotIn("Quartz result was 8.",str(self.a.history("Quartz")))
        fresh=Agent(self.f.path)
        self.assertEqual(fresh.run(goal=goal)["text"],"Quartz result was 8.")
        self.assertEqual(self.pending(),0)
        self.assertEqual(fresh.run(goal=goal)["text"],"Quartz result was 8.")
        self.assertEqual(self.provider.call_count,3)
        lesson,=fresh.reflections("Quartz")
        self.assertEqual(lesson["insight"],"Check length before doubling.")
        self.assertIn("Quartz result was 8.",str(fresh.history("Quartz")))
        with fresh.store() as db:
            origin=json.loads(db.execute("SELECT origins FROM agent_insights").fetchone()[0])
            final_step=db.execute("SELECT step-1 FROM goals WHERE id=?",(goal,)).fetchone()[0]
            source=agent_recall.work_observation_id(goal,final_step)
            self.assertEqual(origin["iterations"],{source:agent_recall.iteration_receipt(db,goal,experience=True,step=final_step)})
            self.assertTrue(origin["iterations"][source])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
            self.assertEqual({row[0] for row in db.execute("SELECT payer FROM agent_model_runs")},{"own"})

        another=fresh.goal("Quartz length calculation. Explain tomorrow's check.",
            loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        def follow(route,prompt,**kw):
            projection=json.loads(prompt)["your_memory"]
            self.assertIn("Check length before doubling.",str(projection))
            self.assertIn("Quartz result was 8.",str(projection))
            return self.choice("answer","Repeat the measurement.")
        self.provider.side_effect=follow
        self.assertEqual(fresh.run(goal=another)["state"],"completed")
        self.assertEqual(self.provider.call_count,4)

    def test_stop_hold_unknown_never_create_reflection_or_extra_step(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        for action in ("clarify","decline","pause","reconsider"):
            with self.subTest(action=action):
                goal=self.a.goal("Rare Spruce "+action,loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
                self.provider.return_value=self.choice(action,"I need more evidence.")
                result=Agent(self.f.path).run(goal=goal,steps=1)
                self.assertIn(result["state"],("help","ready"))
                self.assertEqual(self.pending(),0)
                self.assertEqual(self.a.reflections("Spruce"),[])
                with self.a.store() as db:
                    record=agent_recall.exact_record(db,f"work:{goal}:0")
                    if action in ("clarify","decline"):
                        self.assertEqual(record["source_kind"],"clarification" if action=="clarify" else "declined")
                        self.assertIn("I need more evidence.",record["text"])
                    else:
                        self.assertIsNone(record)  # pause/reconsider are not returned authored responses
                    self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        unknown=self.a.goal("Rare unknown Sycamore",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        self.provider.side_effect=TimeoutError("Transport lost")
        count=self.provider.call_count
        result=Agent(self.f.path).run(goal=unknown)
        self.assertEqual(result["state"],"unknown")
        self.assertEqual(Agent(self.f.path).run(goal=unknown)["state"],"unknown")
        self.assertEqual(self.provider.call_count,count+1)
        self.assertFalse(self.a.reflections())
        with self.a.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,unknown))
            self.assertIsNone(agent_recall.exact_record(db,f"work:{unknown}:0"))

    def test_budget_and_revocation_before_terminal_checkpoint(self):
        goal=self.a.goal("Revocable Cedar",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        self.provider.return_value=self.choice("answer","Cedar result.",memories.lesson("Cedar","Remember this"))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaises(RuntimeError):
                self.a.run(goal=goal)
        self.assertEqual(self.provider.call_count,1)
        self.assertEqual(self.pending(),1)
        with self.a.store(write=True) as db:
            ai.revoke(db,self.a.actor,loops.A)
        result=Agent(self.f.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"held")
        self.assertEqual(self.provider.call_count,1)
        self.assertFalse(self.a.reflections())
        self.assertNotIn("Cedar result.",str(self.a.history("Cedar")))

        route="openai:memory-price"
        self.enterContext(patch.dict(os.environ,{"MEMORY_TEST_TOKEN":"synthetic-private-key-12345"}))
        self.f.grant(route,key_env="MEMORY_TEST_TOKEN",input_rate=1000,output_rate=1000,
                     budget_micros=100000,efforts=["low"])
        blocked=self.a.goal("No budget pine",loop=dict(route=route,effort="low",steps=1,budget_micros=0))
        self.assertEqual(self.a.run(goal=blocked)["state"],"held")
        self.assertEqual(self.provider.call_count,1)
        self.assertFalse(self.a.reflections())

    def test_prior_source_forget_holds_before_next_model_or_tool(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seed=self.a.goal("Rare Cedar work")
        self.provider.return_value=self.choice("answer","Cedar earlier answer.",
            memories.lesson("Cedar","Synthetic private forgotten lesson."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        goal=self.a.goal("Rare Cedar work")
        def model(route,prompt,**kw):
            self.assertIn("Synthetic private forgotten lesson.",prompt)
            return self.choice("reconsider","Synthetic private forgotten lesson.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        with self.a.store() as db:
            row=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
            self.assertNotIn("Synthetic private forgotten lesson.",row[0])
            self.assertTrue(json.loads(row[0])["parents"].get(parent["id"]))
        self.assertEqual(self.a.forget_reflection(parent["id"]),1)
        self.assertFalse(self.a.reflections())
        self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.a.reflections(),[])
        self.assertNotIn("Synthetic private forgotten lesson.",str(self.a.history("Cedar")))

    def test_lost_terminal_checkpoint_withdrawal_keeps_charge_and_blocks_recovery(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seed=self.a.goal("Rare Larch work")
        self.provider.return_value=self.choice("answer","Earlier answer.",
            memories.lesson("Larch","Private terminal source."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        goal=self.a.goal("Rare Larch work")
        self.provider.return_value=self.choice("answer","Larch settled response.",
            memories.lesson("Larch","A second lesson."))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaises(RuntimeError):
                self.a.run(goal=goal)
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.pending(),1)
        self.assertEqual(self.a.forget_reflection(parent["id"]),1)
        self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.provider.call_count,2)
        with self.a.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
            self.assertEqual(db.execute("""SELECT count(*) FROM agent_model_steps
                WHERE goal=? AND task='iteration'""",(goal,)).fetchone()[0],1)
        self.assertFalse(self.a.reflections())
        self.assertNotIn("Larch settled response.",str(self.a.history("Larch")))

    def test_missing_uncheckpointed_context_pin_does_not_recover_as_source_free(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seed=self.a.goal("Rare Beech work")
        self.provider.return_value=self.choice("answer","Earlier answer.",
            memories.lesson("Beech","Synthetic private source."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        goal=self.a.goal("Rare Beech work")
        self.provider.return_value=self.choice("reconsider","Synthetic private source.")
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaises(RuntimeError):
                self.a.run(goal=goal)
        with self.a.store(write=True) as db:
            key=agent_local.decision_key(self.a.identity,goal)
            self.assertTrue(agent_memory.pending(db,key)["iteration_context"])
            self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?", (goal,)).fetchone()[0],0)
            db.execute("DELETE FROM agent_iteration_context WHERE goal=?", (goal,))
            self.assertIsNone(agent_memory.iteration_context(db,goal,0,active=True))
        self.assertEqual(self.a.forget_reflection(parent["id"]),1)
        self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.provider.call_count,2)
        self.assertFalse(self.a.reflections())

    def test_source_withdrawn_during_provider_call_does_not_stage_or_learn(self):
        seed=self.a.goal("Rare Elm work",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("answer","Earlier answer.",
            memories.lesson("Elm","Synthetic private source."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        goal=self.a.goal("Rare Elm work",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        def model(route,prompt,**kw):
            self.assertIn("Synthetic private source.",prompt)
            self.assertEqual(self.a.forget_reflection(parent["id"]),1)
            return self.choice("answer","Elm new answer.",memories.lesson("Elm","Derived lesson."))
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal)["state"],"failed")
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.pending(),0)
        self.assertFalse(self.a.reflections())
        with self.a.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))

    def test_missing_or_oversized_context_pin_fails_closed(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seed=self.a.goal("Rare Fir work")
        self.provider.return_value=self.choice("answer","Earlier answer.",
            memories.lesson("Fir","Private fir source."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        goal=self.a.goal("Rare Fir work")
        self.provider.return_value=self.choice("reconsider","Reconsider the source.")
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        with self.a.store(write=True) as db:
            row=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
            self.assertTrue(row)
            sources=json.loads(row[0])
            sources["parents"].update({str(i):"a"*64 for i in range(8)})
            db.execute("UPDATE agent_iteration_context SET sources=? WHERE goal=?", (json.dumps(sources),goal))
            self.assertIsNone(agent_memory.iteration_context(db,goal,1,active=True))
            db.execute("DELETE FROM agent_iteration_context WHERE goal=?", (goal,))
            self.assertIsNone(agent_memory.iteration_context(db,goal,1,active=True))
        self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.provider.call_count,2)

    def test_previous_reflection_provenance_retained_even_if_not_reoffered(self):
        self.a.continuation(dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        seed=self.a.goal("Rare Cedar work")
        self.provider.return_value=self.choice("answer","Earlier result.",
            memories.lesson("Cedar","Synthetic private parent lesson."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        parent,=self.a.reflections()
        goal=self.a.goal("Rare Cedar work")
        self.provider.return_value=self.choice("reconsider","Could use earlier observation.")
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        # A later model sees only the same verified decision note, not this
        # sourceful card; the exact earlier source still influenced this work.
        original=agent_memory.personal
        from dataclasses import replace
        def omit(db,key,now):
            frame=original(db,key,now)
            return replace(frame,cards=()) if frame else frame
        self.provider.return_value=self.choice("answer","Cedar conclusion.",
            memories.lesson("Cedar","A derived lesson."))
        with patch.object(agent_memory,"personal",side_effect=omit):
            self.assertEqual(Agent(self.f.path).run(goal=goal)["state"],"completed")
        with self.a.store() as db:
            outcome=agent_recall.iteration_receipt(db,goal)
            self.assertTrue(outcome)
        derived=next(x for x in self.a.reflections() if x["insight"]=="A derived lesson.")
        self.assertIn(parent["id"],derived["parents"])
        self.assertIn(seed,derived["work"])
        self.assertEqual(self.a.forget_reflection(parent["id"]),2)
        self.assertEqual(self.a.reflections(),[])
        with self.a.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        self.assertNotIn("Cedar conclusion.",str(self.a.history("Cedar")))
        self.assertEqual(Agent(self.f.path).run(goal=goal)["text"],"Cedar conclusion.")
        self.assertEqual(self.provider.call_count,3)

    def test_exact_receipt_does_not_materialize_unrelated_personal_goals(self):
        goal = self.a.goal("Quartz current work",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value = self.choice("answer", "Quartz exact result.", memories.lesson("Quartz","Recheck the result."))
        self.assertEqual(self.a.run(goal=goal)["state"], "completed")
        receipt_scale(self,self.a,goal)
        self.assertEqual(self.provider.call_count,1)

    def test_exact_terminal_receipt_reopening_and_invalidation(self):
        goal=self.a.goal("Unique Magnolia schedule",text="Review the observation.",
             loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        self.provider.return_value=self.choice("answer","Magnolia result is confirmed.",
                    memories.lesson("Magnolia","Recheck the schedule."))
        self.assertEqual(self.a.run(goal=goal)["state"],"completed")
        self.assertEqual(len(self.a.reflections()),1)
        original=self.a.history("Magnolia")
        self.assertIn("Magnolia result is confirmed.",str(original))
        with self.a.store(write=True) as db:
            request=agent_local.decision_key(self.a.identity,goal)
            db.execute("UPDATE agent_model_runs SET effort='high' WHERE request_id=?",(request,))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        self.assertEqual(self.a.reflections("Magnolia"),[])
        self.assertNotIn("Magnolia result is confirmed.",str(self.a.history("Magnolia")))


class Boundaries(TestCase):
    """Existing signed assignment/capability paths stay source-isolated."""
    def assert_recent_assignment(self,agent,goal,answer):
        from studio import agent_context
        with agent.store() as db:
            # Calls and text use this same window. Only the agent's answer
            # belongs here. The task brief stays in the exact history entry.
            rows,_=agent_context.recent(db,agent,agent_context.PRIVATE)
            item,=[r for r in rows if r["id"]==goal]
            body=agent_context.payload(item)
            self.assertEqual((body["source"],body["audience"],body["text"]),
                             ("work","agent_private",answer))
            reopened,=agent_context.open_ids(db,agent,agent_context.PRIVATE,[goal])
            self.assertEqual(reopened["body_stamp"],item["body_stamp"])
            self.assertEqual(agent_context.open_ids(db,agent,["reflection"],[goal]),[])
            self.assertEqual(agent_memory.progress(db,agent_memory.owner(db)),{})

    def test_assignment_private_cognition_can_read_own_history_without_sharing_it(self):
        from tests import test_agent_assignment as assigned
        f=assigned.Assigned()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.prepare(calls=10,model_calls=8)
        f.agent.continuation(dict(route=assigned.base.LOCAL,effort="low",steps=7,budget_micros=0))
        note="Private workshop notebook marker Saffron hinge 4713."
        archive_text="Private earlier inspection marker Cedar hinge 8921."
        key=f.agent.remember(note)
        archive=f.agent.remember(archive_text)
        f.agent.memory(enabled=True,profile="I keep a private experience profile.",core=[key])
        f.tools()
        original=f.model.side_effect
        seen=[]
        def model(route,prompt,**kw):
            if "task_update" not in actual_functions(kw):
                return original(route,prompt,**kw)
            self.assertIsNone(kw["schema"])
            body=json.loads(prompt)
            self.assertIn("your_memory",body)
            names={t["name"] for t in kw["functions"]}
            self.assertIn("task_update",names)
            self.assertIn("remember_reflection",names)
            reminders=body["your_memory"]["reminders"]
            card,=[c for c in reminders if c.get("source_id")==key]
            self.assertEqual((card["source_kind"],card["origin"],card["who"]),("note","internal","self"))
            self.assertIn(note,str(card))
            seen.append(body)
            if len(seen)==1:
                return assigned.work_tool("reconsider",dict(query="",cursor="",open=[archive])),(93,17)
            if len(seen)==2:
                record,=[c for c in reminders if c.get("source_id")==archive and c.get("kind")=="history"]
                self.assertEqual((record["source_kind"],record["origin"],record["who"]),("note","internal","self"))
                self.assertIn(archive_text,str(record))
            turn,usage=original(route,prompt,**kw)
            if turn.call["name"]=="task_update":
                private=assigned.reflection_call(kw,memories.lesson("Workshop hinge","Check the original input before doubling.",
                                                              summary="Inspect the input first."))
                return assigned.agent_models.NativeTurn(turn.call["arguments"]["body"],(turn.call,private)),usage
            return turn,usage
        f.model.side_effect=model
        goal=f.start()
        with f.agent.store() as db:
            self.assertTrue(agent_recall.iteration_current(db,goal))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        self.assertEqual(f.agent.run()["state"],"idle")  # no ordinary polling of reserved work
        from studio import agent_context
        before=f.history()
        observed={}
        for step in range(6):
            self.assertEqual(f.wake(),"ready")
            if step not in (2,4):
                continue
            # The first wake reconsidered local history. Each later settled
            # pure tool has its own exact work checkpoint, not a task update.
            ident=f"work:{goal}:{step}"
            expected=("prefix","1") if step==2 else ("double","2")
            cold=f.w.reopen(0)
            self.assertEqual(f.history(),before)
            with cold.store() as db:
                record=agent_recall.exact_record(db,ident,cold)
                self.assertIsNotNone(record)
                self.assertEqual((record["source_kind"],record["who"],record["audience"]),
                                 ("tool_result",expected[0],"agent_private"))
                self.assertIn("Observed result\n"+expected[1],record["text"])
                observed[ident]=(expected,agent_recall.record_pin(db,ident,cold))
                self.assertTrue(observed[ident][1])
                rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
                actual=[r for r in rows if r["id"].startswith(f"work:{goal}:")]
                self.assertCountEqual([r["id"] for r in actual],list(observed))
                for item in actual:
                    kind,value=observed[item["id"]][0]
                    body=agent_context.payload(item)
                    self.assertEqual((body["who"],body["text"]),(kind,value))
                    reopened,=agent_context.open_ids(db,cold,agent_context.PRIVATE,[item["id"]])
                    self.assertEqual(reopened["body_stamp"],item["body_stamp"])
                self.assertEqual(agent_memory.progress(db,agent_memory.owner(db)),{})
        self.assertEqual(len(seen),4)
        self.assertEqual(f.model.call_count,6)
        history=f.history()
        self.assertEqual(history["task"]["state"],"submitted")
        self.assertEqual(history["task"]["last"]["body"],"Verified the local result: 2.")
        self.assertNotIn(note,str(history));self.assertNotIn(archive_text,str(history))
        self.assertIn("Check the original input before doubling.",str(f.agent.reflections()))
        with f.w.reopen(0).store() as db:
            self.assertTrue(agent_recall.iteration_receipt(db,goal,experience=True))
            record=agent_recall.exact_record(db,goal)
            self.assertIn("Assigned task (observed)",record["text"])
            self.assertIn("Own answer\nVerified the local result: 2.",record["text"])
            self.assertFalse(agent_recall.iteration_current(db,goal))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
            self.assertEqual(db.execute("SELECT count(*) FROM reserved_goals WHERE goal=?",(goal,)).fetchone()[0],1)
        cold=f.w.reopen(0)
        self.assertIn("Verified the local result",str(cold.history("Verified the local result")))
        self.assert_recent_assignment(cold,goal,"Verified the local result: 2.")
        with cold.store() as db:
            rows,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            self.assertFalse(any(r["id"] in observed for r in rows))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
            for ident,((tool,value),pin) in observed.items():
                self.assertEqual(agent_recall.record_pin(db,ident,cold),pin)
                self.assertIn("Observed result\n"+value,agent_recall.exact_record(db,ident,cold)["text"])
                self.assertIn(ident,[r["id"] for r in cold.history(tool)["personal"]["items"]])
        # Reopen the actor's ordinary independent cognition after the signed
        # task is settled, not as a new task action or remote lookup.
        with cold.store(write=True) as db:
            ai.grant(db,cold.actor,route=assigned.base.LOCAL,private=True,calls=12)
        cold.continuation(dict(route=assigned.base.LOCAL,effort="low",steps=2,budget_micros=0))
        independent=cold.goal("Workshop hinge: how should I check the original input before doubling?")
        def next_model(route,prompt,**kw):
            self.assertNotIn("task_update",actual_functions(kw))
            body=json.loads(prompt)
            self.assertIn("Check the original input before doubling.",str(body["your_memory"]))
            return loops.agent_models.NativeTurn("Use the original input first."),(93,17)
        f.model.side_effect=next_model
        result=cold.run(goal=independent)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(f.history(),history)
        self.assertEqual(f.model.call_count,7)

    def test_assignment_private_answer_retain_does_not_deliver_notebook(self):
        from tests import test_agent_assignment as assigned
        f=assigned.Assigned()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.prepare()
        private="Private notebook marker Copper hinge 5524."
        key=f.agent.remember(private)
        f.agent.memory(enabled=True,core=[key])
        original=f.model.side_effect
        seen=[]
        def model(route,prompt,**kw):
            if "task_update" not in actual_functions(kw):
                return original(route,prompt,**kw)
            self.assertIn(private,str(json.loads(prompt)["your_memory"]))
            seen.append(prompt)
            reflection=assigned.reflection_call(kw,memories.lesson("Copper hinge","Retain my private inspection lesson."))
            return assigned.agent_models.NativeTurn("My private analysis stays local.",reflection),(93,17)
        f.model.side_effect=model
        goal=f.start()
        before=f.history()
        self.assertEqual(f.wake(),"ready")
        self.assertEqual(len(seen),1)
        self.assertEqual(f.model.call_count,3)
        self.assertEqual(f.history(),before)
        self.assertNotIn(private,str(f.history()))
        with f.agent.store() as db:
            self.assertFalse(agent_recall.iteration_current(db,goal))
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        self.assertIn("Retain my private inspection lesson.",str(f.w.reopen(0).reflections()))
        with f.w.reopen(0).store() as db:
            self.assertTrue(agent_recall.iteration_receipt(db,goal,experience=True))
            record=agent_recall.exact_record(db,goal)
            self.assertIn("Own answer\nMy private analysis stays local.",record["text"])
            pin=agent_recall.record_pin(db,goal)
            self.assertTrue(pin)
        self.assertEqual(f.status(stop=True)["state"],"stopped")
        cold=f.w.reopen(0)
        lesson,=[r for r in cold.reflections("Copper hinge") if "Retain my private inspection lesson." in str(r)]
        self.assertTrue(cold.forget_reflection(lesson["id"]))
        self.assertEqual(cold.reflections("Copper hinge"),[])
        self.assert_recent_assignment(cold,goal,"My private analysis stays local.")
        with cold.store() as db:
            self.assertEqual(agent_recall.record_pin(db,goal),pin)
        self.assertEqual(f.history(),before)

    def test_owned_paid_effect_uses_private_cognition_not_external_memory_or_portable_evidence(self):
        from tests import test_agent_owned_actions as owned
        f=owned.OwnedActions()
        self.addCleanup(f.doCleanups)
        f.setUp()
        private="Synthetic private outfit history."
        key=f.staff.remember(private)
        f.staff.memory(enabled=True,profile="Private style preference.",core=[key])
        goal=f.goal()
        choices=[]
        def model(route,prompt,**kw):
            self.assertIn("remember_reflection",actual_functions(kw))
            reminders=json.loads(prompt)["your_memory"]["reminders"]
            card,=[c for c in reminders if c.get("source_id")==key]
            self.assertEqual((card["source_kind"],card["origin"]),("note","internal"))
            self.assertIn(private,str(card))
            choices.append(route)
            raw,usage=f.choose(route,prompt,**kw)
            fields=json.loads(raw)
            if fields["action"]=="answer":
                fields["reflection"]=memories.lesson("Outfit","Do not export private history.")
            return json.dumps(fields),usage
        f.model.side_effect=model
        result=f.staff.run(goal=goal)
        self.assertEqual(result["text"],"A private draft is ready.")
        self.assertEqual(len(choices),2)
        f.provider.assert_called_once()
        self.assertEqual(f.provider.call_args.args[1],"Change jacket, preserve face.")
        self.assertNotIn(private,str(f.provider.call_args))
        fresh=Agent(f.staff.path)
        lesson,=fresh.reflections("Outfit")
        self.assertEqual(lesson["insight"],"Do not export private history.")
        with fresh.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
            origin=agent_memory.open_reflection(db,"reflection:"+lesson["id"])
            self.assertIn(dict(id=goal,relation="source"),origin["links"])
            self.assertEqual(origin["audience"],"agent_private")
            own=agent_recall.exact_record(db,goal)
            self.assertEqual((own["source"],own["audience"]),("work","agent_private"))
            self.assertIn("A private draft is ready.",own["text"])
        self.assertIn("A private draft is ready.",str(fresh.history("private draft")))
        # Retiring future effect allowance does not erase what was learned.
        fresh.continuation(False)
        self.assertEqual([item["id"] for item in fresh.reflections("Outfit")],[lesson["id"]])
        from studio import agent_context
        with fresh.store() as db:
            rows,_=agent_context.recent(db,fresh,["work","reflection"])
            shared={agent_context.payload(row)["id"]:agent_context.payload(row) for row in rows}
            self.assertEqual(shared[goal]["source"],"work")
            self.assertEqual(shared[goal]["text"],"A private draft is ready.")
            self.assertEqual(shared["reflection:"+lesson["id"]]["source"],"reflection")
            self.assertIn(lesson["insight"],shared["reflection:"+lesson["id"]]["text"])
        f.provider.assert_called_once()

    def test_owned_capability_later_available_keeps_prior_private_reminder_in_reasoning(self):
        from studio import agent_owned_actions
        from tests import test_agent_owned_actions as owned
        f=owned.OwnedActions()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.staff.memory(enabled=True)
        seed=f.goal(owned=False,steps=1)
        marker="Synthetic private notebook detail."
        f.model.return_value=json.dumps(dict(action="answer",text="Private answer.",next="keep",
                    reflection=memories.lesson("Outfit",marker))),(20,10)
        self.assertEqual(f.staff.run(goal=seed)["state"],"completed")
        self.assertEqual(len(f.staff.reflections()),1)
        goal=f.goal(steps=4)
        def first(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertFalse(any(k.startswith("act:") for k in body["methods"]))
            self.assertIn(marker,prompt)
            self.assertIn("your_memory",body)
            self.assertIn("remember_reflection",actual_functions(kw))
            return json.dumps(dict(action="reconsider",text="Revisit available choices.",next="keep",
                reflection=memories.lesson("",""))),(20,10)
        f.model.side_effect=first
        with patch.object(agent_owned_actions,"prefetch",return_value={}):
            self.assertEqual(f.staff.run(goal=goal,steps=1)["state"],"ready")
        def next_model(route,prompt,**kw):
            self.assertIn(marker,prompt)
            self.assertIn("remember_reflection",actual_functions(kw))
            raw,usage=f.choose(route,prompt,**kw)
            return json.dumps(dict(json.loads(raw),reflection=memories.lesson("",""))),usage
        f.model.side_effect=next_model
        self.assertEqual(Agent(f.staff.path).run(goal=goal)["state"],"completed")
        f.provider.assert_called_once()
        self.assertNotIn(marker,str(f.provider.call_args))
        with f.staff.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
        self.assertEqual(len(f.staff.reflections()),1)

    def test_mixed_capability_goal_that_answers_without_an_effect_can_learn(self):
        from tests import test_agent_owned_actions as owned
        f=owned.OwnedActions()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.staff.memory(enabled=True)
        goal=f.goal(steps=1)
        def model(route,prompt,**kw):
            self.assertIn("your_memory",prompt)
            self.assertIn("remember_reflection",actual_functions(kw))
            return json.dumps(dict(action="answer",text="No action needed.",next="keep",
                reflection=memories.lesson("Outfit","No revision was needed."))),(20,10)
        f.model.side_effect=model
        self.assertEqual(f.staff.run(goal=goal)["state"],"completed")
        self.assertEqual([i["insight"] for i in f.staff.reflections()],["No revision was needed."])
        with f.staff.store() as db:
            self.assertTrue(agent_recall.iteration_receipt(db,goal))
        f.provider.assert_not_called()

    def test_same_seat_progress_counts_real_private_iteration_without_identifiers(self):
        from tests import test_reference_events as events
        from studio import agent_models
        f=events.LocalObservations()
        self.addCleanup(f.doCleanups)
        f.setUp()
        a=f.agent
        a.memory(enabled=True)
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=loops.A,private=True,payer="own",calls=4)
        a.continuation(dict(route=loops.A,effort="low",steps=3,budget_micros=0))
        goal=a.goal("Private progress 941",text="Secret brief never in progress.")
        model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        model.return_value=json.dumps(dict(action="pause",next="keep",text="Pause.",reflection=memories.lesson("",""))),(20,5)
        self.assertEqual(a.run(goal=goal,steps=1)["state"],"ready")
        with a.store() as db:
            view=agent_memory.progress(db,agent_memory.owner(db))
        self.assertEqual(view["counts"],{"ready":1})
        self.assertEqual((view["latest"]["phase"],view["latest"]["state"]),("iterate","ready"))
        self.assertNotIn(goal,str(view))
        self.assertNotIn("Secret brief",str(view))
        model.return_value=json.dumps(dict(action="answer",next="keep",text="Private result.",reflection=memories.lesson("",""))),(20,5)
        self.assertEqual(Agent(a.path).run(goal=goal)["state"],"completed")
        with a.store() as db:
            view=agent_memory.progress(db,agent_memory.owner(db))
            self.assertTrue(agent_recall.iteration_receipt(db,goal))
        self.assertEqual(view["counts"],{"completed":1})
        self.assertEqual(model.call_count,2)
        self.assertNotIn("Private result.",str(view))
        progress_scale(self,a,goal)
        with a.store(write=True) as db:
            db.execute("UPDATE checkpoints SET value='{}' WHERE goal=? AND step=1",(goal,))
            self.assertEqual(agent_memory.progress(db,agent_memory.owner(db)),{})



class HostedMemory(TestCase):
    def test_exact_receipt_does_not_materialize_unrelated_personal_goals(self):
        from studio.agent_store import Slot
        directory = operator_directory(self)
        a = Agent.create(Slot(directory,"receipt-scale",os.urandom(32)),"Builder")
        from studio import agent_arrival, org_arrivals
        from tests.test_peer_placement import Placement, PROFILE
        p=Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        with p.db() as db:
            token=org_arrivals.invite(db,p.now,batch=p.batch)
        self.assertEqual(agent_arrival.join(a,token,dict(PROFILE,name=a.name),p.exchange)["state"],"submitted")
        p.call(p.decision())
        self.assertEqual(agent_arrival.call(a,"status",{},p.exchange)["state"],"placed")
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=loops.A,payer="own",calls=2,private=True)
        a.memory(enabled=True)
        goal = a.goal("Quartz current work",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        model = self.enterContext(patch("studio.agent_models.complete",new_callable=NativeMemoryFixture,return_value=(json.dumps(dict(
            action="answer",text="Quartz exact result.",next="keep",reflection=memories.lesson("Quartz","Recheck the result."))),(20,5))))
        self.assertEqual(a.run(goal=goal)["state"],"completed")
        progress_scale(self,a,goal)
        receipt_scale(self,a,goal)
        self.assertEqual(model.call_count,1)

    def test_terminal_reflection_and_receipt_reopen_same_operator_slot(self):
        from studio.agent_store import Slot
        from studio import agent_models
        directory=operator_directory(self)
        key=os.urandom(32)
        a=Agent.create(Slot(directory,"memory-loop",key),"Builder")
        def reopen():
            return Agent(Slot(directory,"memory-loop",key))
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=loops.A,payer="own",calls=4,private=True)
        a.memory(enabled=True)
        seed=a.goal("Encrypted Oak note",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
            return_value=(json.dumps(dict(action="answer",text="Oak prior result",next="keep",
                                          reflection=memories.lesson("Oak","Recheck the original observation."))),(20,5))))
        self.assertEqual(a.run(goal=seed)["state"],"completed")
        parent,=reopen().reflections("Oak")
        goal=a.goal("Encrypted Oak note",loop=dict(route=loops.A,effort="low",steps=2,budget_micros=0))
        model.return_value=json.dumps(dict(action="reconsider",text="Review prior source",next="keep",
                                           reflection=memories.lesson("",""))),(20,5)
        self.assertEqual(reopen().run(goal=goal,steps=1)["state"],"ready")
        with reopen().store() as db:
            row=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=0",(goal,)).fetchone()
            self.assertIn(parent["id"],row[0])
        model.return_value=json.dumps(dict(action="answer",text="Oak result",next="keep",
                                           reflection=memories.lesson("Oak","Recheck the observation."))),(20,5)
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost commit")):
            with self.assertRaises(RuntimeError):
                reopen().run(goal=goal)
        self.assertEqual(len(reopen().reflections()),1)
        self.assertEqual(reopen().run(goal=goal)["text"],"Oak result")
        self.assertEqual(reopen().run(goal=goal)["text"],"Oak result")
        lesson=next(x for x in reopen().reflections("Oak") if x["insight"]=="Recheck the observation.")
        self.assertIn(parent["id"],lesson["parents"])
        self.assertIn("Oak result",str(reopen().history("Oak")))
        damaged=a.goal("Encrypted Oak note",loop=dict(route=loops.A,effort="low",steps=1,budget_micros=0))
        model.return_value=json.dumps(dict(action="answer",text="Uncheckpointed receipt.",next="keep",
                                           reflection=memories.lesson("Oak","Another derivative."))),(20,5)
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost commit")):
            with self.assertRaises(RuntimeError):
                reopen().run(goal=damaged)
        with reopen().store(write=True) as db:
            request=agent_local.decision_key(a.identity,damaged)
            self.assertTrue(agent_memory.pending(db,request)["iteration_context"])
            db.execute("DELETE FROM agent_iteration_context WHERE goal=?", (damaged,))
        self.assertEqual(reopen().forget_reflection(parent["id"]),2)
        self.assertEqual(reopen().run(goal=damaged)["state"],"held")
        self.assertEqual(reopen().reflections(),[])
        self.assertNotIn("Oak result",str(reopen().history("Oak")))
        self.assertEqual(reopen().run(goal=goal)["text"],"Oak result")
        self.assertEqual(model.call_count,4)
