"""Real private goals and receipts, synthetic OpenAI and llama responses, no network."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_inference, agent_local, agent_memory, agent_models, client_provider
from studio.agent import Agent
from tests import provider_fixtures as http
from tests.native_work_fixture import NativeMemoryFixture
from tests.reflection_fixture import assert_siblings_current, newer_reflections


NOW = 1800000000
DAY = 86400
OPENAI, LLAMA = "openai:test-chat", "llama:local-test"
PROFILE = "I check both archives before starting a rerun."
ANSWER = "The release archive failed."


def lesson(topic, insight, **changes):
    return dict(topic=topic, insight=insight, summary="", importance="normal", used=[]) | changes


class Reflections(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.dict(os.environ, {"MEMORY_MODEL": "synthetic-private-key-12345"}))
        self.local = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        self.remote = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value
        self.clock = self.enterContext(patch.object(agent_local, "now"))
        self.review_clock = self.enterContext(patch.object(agent_memory, "time")).time
        self.at(0)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.worker = self.slot("Rowan")

    def at(self, seconds):
        self.clock.return_value = self.review_clock.return_value = NOW + seconds

    def slot(self, name):
        person = Agent.create(self.root/name, name)
        with person.store(write=True) as db:
            agent_inference.grant(db, person.actor, route=LLAMA, private=True)
            agent_inference.grant(db, person.actor, route=OPENAI, private=True, key_env="MEMORY_MODEL",
                                  budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"])
        person.memory(enabled=True)
        return person

    def turn(self, subject, draft=None, *, person=None, decision=False, minimal=False, brief="Inspect the logs."):
        """Reopen for every call. Exercise both the decision and ordinary answer paths."""
        fresh = Agent((person or self.worker).path)
        goal = fresh.goal(subject, text=brief, context="minimal" if minimal else "private")
        model,route=(self.remote,OPENAI) if decision else (self.local,LLAMA)
        def response():
            packet=json.loads(model.request.call_args.kwargs["body"])
            functions={t["name"]:t["parameters"] for t in packet.get("tools",())} if decision else {
                t["function"]["name"]:t["function"]["parameters"] for t in packet.get("tools",())}
            args=None
            if draft is not None and "remember_reflection" in functions:
                defaults=dict(topic="",insight="",summary="",importance="normal",feeling="",performance=None,used=[],replaces=0)
                props=functions["remember_reflection"]["properties"]
                args={k:draft.get(k,defaults[k]) for k in props}
                # Deliberate unoffered malformed references must remain
                # malformed in the wire test, rather than silently omitted.
                args.update({k:draft[k] for k in ("used","replaces") if k not in props and draft.get(k)})
            if decision:
                output=[dict(type="message",role="assistant",status="completed",phase="final_answer",content=[dict(type="output_text",text=ANSWER)])]
                if args is not None:
                    output.append(dict(type="function_call",status="completed",call_id="fixture-reflection",name="remember_reflection",arguments=json.dumps(args)))
                return http.reply(http.response(output=output))
            message=dict(role="assistant",content=ANSWER)
            if args is not None:
                message["tool_calls"]=[dict(id="fixture-reflection",type="function",function=dict(name="remember_reflection",arguments=json.dumps(args)))]
            return http.reply(dict(model="local-test",choices=[dict(finish_reason="tool_calls" if args is not None else "stop",message=message)],
                usage=dict(prompt_tokens=19,completion_tokens=9)))
        model.getresponse.side_effect=response
        before = model.request.call_count
        response = fresh.run(goal=goal, route=route, decide=decision)
        self.assertEqual((response["state"], response.get("text")), ("completed", ANSWER))
        self.assertEqual(model.request.call_count, before+1)
        self.assertNotIn("reflection", str(response))
        packet = json.loads(model.request.call_args.kwargs["body"])
        if minimal:
            self.assertNotIn("your_memory", str(packet))
            self.assertNotIn("reflection", str(packet))
        else:
            prompt = packet["input"] if decision else packet["messages"][-1]["content"]
            self.projection = json.loads(prompt)["your_memory"]
        return goal

    def test_single_experience_can_change_own_outlook_without_a_category(self):
        self.worker.memory(profile=PROFILE)
        thought="I have learned to ask for a second opinion before changing a shared system."
        original=self.turn("Working preference after one consequential field experiment",
                           lesson("Working preference",thought,importance="high"))
        first,=self.worker.reflections()
        self.assertEqual((first["insight"],first["work"]),(thought,[original]))
        fields=next(t["function"]["parameters"]["properties"] for t in json.loads(self.local.request.call_args.kwargs["body"])["tools"] if t["function"]["name"]=="remember_reflection")
        self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
        self.assertNotIn("replaces",fields)
        changed="I now prefer to seek feedback early."
        second=self.turn("Working preference reconsideration",lesson("Working preference",changed,importance="high",replaces=1,used=[1]),decision=True)
        rows={r["insight"]:r for r in self.worker.reflections()}
        self.assertEqual(rows[changed]["replaces"],first["id"])
        self.assertEqual(rows[changed]["parents"],[first["id"]])
        self.assertEqual(set(rows[changed]["work"]),{original,second})
        self.assertTrue(rows[thought]["revised"])
        self.assertFalse(rows[changed]["revised"])
        self.turn("Working preference")
        self.assertEqual([c["thought"] for c in self.projection["reminders"]],[changed])
        self.turn("Working preference",person=self.slot("Lee"))
        self.assertEqual(self.projection["reminders"],[])
        self.assertEqual(self.worker.memory()["profile"],PROFILE)
        self.assertEqual(self.worker.forget_reflection(first["id"]),2)
        self.assertEqual(self.worker.reflections(),[])

    def test_reconsideration_of_the_same_evidence_can_change_a_private_view(self):
        for index,(original,brief) in enumerate((
                ("Inspect the logs.","Inspect the logs."),
                ("Inspect the logs.","  Inspect the logs.\r\n"),
                ("Check.\nReport.","Check.\r\nReport."),
                ("Inspect the logs.","Inspect  the logs."),
                ("Inspect the logs.","Inspect the\u00a0logs."))):
            person=self.slot("Reconsider"+str(index))
            first_goal=self.turn("Reed",lesson("Reed","I like seeing a sample first."),person=person,brief=original)
            first,=person.reflections()
            second_goal=self.turn("Reed",lesson("Reed","I now read the notes first.",replaces=1),person=person,brief=brief)
            revised,=[r for r in person.reflections() if not r["revised"]]
            self.assertEqual(revised["replaces"],first["id"])
            self.assertEqual(set(revised["work"]),{first_goal,second_goal})
            self.assertEqual(person.forget_reflection(first["id"]),2)

    def test_generic_revision_keeps_a_revocable_history(self):
        previous=None;goals=[]
        for step in range(10):
            thought=f"My approach after the current Outlook review is {step}."
            draft=lesson("Outlook",thought,importance="high",replaces=1 if previous else 0)
            goals.append(self.turn("Outlook",draft))
            rows=self.worker.reflections(limit=128)
            active,=[v for v in rows if not v["revised"]]
            self.assertEqual((active["insight"],active["replaces"]),(thought,previous),step)
            self.assertEqual(set(active["work"]),set(goals))
            previous=active["id"]
        first,=[v for v in rows if v["replaces"] is None]
        self.assertEqual(self.worker.forget_reflection(first["id"]),10)
        self.assertEqual(self.worker.reflections(),[])

    def test_a_change_of_view_survives_a_restart_and_keeps_the_source(self):
        self.turn("Juniper", lesson("Juniper", "I would ship today."))
        first, = self.worker.reflections()
        self.turn("Juniper capacity", lesson("Juniper", "Wait until storage recovers.",
                                            replaces=1, used=[1]), decision=True)
        old, = self.projection["reminders"]
        self.assertEqual(old["thought"], first["insight"])
        self.turn("Juniper release")
        fresh, = self.projection["reminders"]
        self.assertEqual(fresh["thought"], "Wait until storage recovers.")
        history = {e["insight"]:e for e in Agent(self.worker.path).reflections()}
        self.assertTrue(history[first["insight"]]["revised"])
        revision = history[fresh["thought"]]
        self.assertFalse(revision["revised"])
        self.assertEqual(revision["replaces"], first["id"])
        self.assertEqual(len(revision["work"]), 2)
        self.turn("Juniper", person=self.slot("Kir"))
        self.assertEqual(self.projection["reminders"], [])
        self.worker.forget_reflection(revision["id"])
        self.turn("Juniper")
        self.assertEqual(self.projection["reminders"], [])
        self.assertTrue(self.worker.reflections()[0]["revised"])

    def test_generic_revision_cannot_rewrite_a_pinned_note(self):
        pinned = self.worker.remember("For Cedars compare the two checks.")
        self.worker.memory(core=[pinned])
        self.turn("Cedars", lesson("Cedars", "Why are the clocks drifting?"))
        for invalid in (1, True, -1, 3, "2"):
            self.turn("Cedars", lesson("Cedars", "Discarded.", replaces=invalid))
            self.assertEqual(len(self.worker.reflections()), 1)
        self.turn("Cedars", lesson("Cedars", "I check time sources first.", replaces=2))
        fields = next(t["function"]["parameters"]["properties"] for t in json.loads(self.local.request.call_args.kwargs["body"])["tools"] if t["function"]["name"]=="remember_reflection")
        self.assertEqual(fields["replaces"]["enum"], [0,2])
        self.turn("Cedars")
        self.assertEqual([v["source_kind"] for v in self.projection["reminders"]],["note","reflection"])
        prior=self.worker.reflections()
        self.worker.memory(core=[])
        self.assertEqual({row["id"] for row in self.worker.reflections()},
                         {row["id"] for row in prior})
        self.assertEqual(self.worker.memory()["core"],[])
        self.turn("Cedars")
        self.assertEqual([v["thought"] for v in self.projection["reminders"]],["I check time sources first."])
        self.assertTrue(all(v["source_kind"]!="note" for v in self.projection["reminders"]))
        self.assertEqual(self.worker.memory()["core"],[])
        # Forget is a separate deliberate choice, and still cascades.
        ancestor=next(row["id"] for row in prior if row["insight"]=="Why are the clocks drifting?")
        self.assertEqual(self.worker.forget_reflection(ancestor),2)
        self.assertEqual(self.worker.reflections(),[])
        self.assertIn(pinned,[item["id"] for item in self.worker.inspect()["memories"]])

    def test_private_inclination_can_reverse_without_sharing_the_incident(self):
        opportunity = [dict(title="Review documentation")]
        def hints():
            with self.worker.store() as db:
                return agent_memory.profile(db, NOW, opportunity)

        self.turn("Documentation", lesson("Documentation", "I liked discussing Indigo."))
        before = hints()
        self.assertEqual([c["view"] for c in before.cards],
                         [dict(related=["documentation"])])
        self.turn("Documentation", lesson("Documentation", "I need time for Indigo.",
                                          replaces=1))
        after = hints()
        self.assertEqual([c["view"] for c in after.cards],
                         [dict(related=["documentation"])])
        with self.worker.store() as db:
            self.assertFalse(before.current(db))
            self.assertTrue(after.current(db))
            self.assertFalse(agent_memory.profile(db, NOW, [dict(role="Designer")]).cards)
        self.worker.forget_reflection(before.cards[0]["key"])
        self.assertFalse(hints().cards)
        with self.worker.store() as db:
            self.assertFalse(after.current(db))

    def test_a_changed_view_cannot_overwrite_another_view_from_a_stale_frame(self):
        self.turn("Juniper", lesson("Juniper", "I would wait."))
        key = self.worker.reflections()[0]["id"]
        goal = self.worker.goal("Juniper", text="Next move?", context="private")
        with self.worker.store(write=True) as db:
            frame = agent_memory.personal(db, goal, NOW)
            self.assertTrue(frame.current(db))
            for n in ("second", "third"):
                agent_memory.stage(db, n, frame, lesson("Juniper", n, replaces=1))
            agent_memory.commit(db, "third", NOW)
            self.assertFalse(frame.current(db))
            agent_memory.commit(db, "second", NOW)
        self.assertEqual({r["insight"] for r in self.worker.reflections()}, {"I would wait.", "third"})
        self.worker.forget_reflection(key)
        self.assertEqual(self.worker.reflections(), [])

    def test_model_switch_memories_are_private_to_the_slot_and_scope(self):
        note = self.worker.remember("Keep the staging tag visible.")
        self.worker.memory(profile=PROFILE, core=[note])
        insight = "Recheck the independent verifier."
        first = self.turn("Juniper", lesson("Juniper", insight), decision=True)
        self.assertEqual([r["thought"] for r in self.projection["reminders"]], ["Keep the staging tag visible."])
        self.turn("Juniper")
        self.assertIn(PROFILE, self.projection["profile"])
        self.assertIn(insight, [r["thought"] for r in self.projection["reminders"]])
        self.assertEqual(self.worker.reflections()[0]["work"], [first])
        self.turn("Juniper", minimal=True)
        other = self.slot("Eli")
        self.turn("Juniper", person=other)
        for hidden in (PROFILE, "Keep the staging tag visible.", insight):
            for request in self.local.request.call_args_list[-2:]:
                self.assertNotIn(hidden, str(request))
        self.assertEqual(other.reflections(), [])
        self.assertNotIn(insight, str(self.worker.inspect()))

    def test_reopen_concrete_evidence_for_an_abstract_lesson_without_matching_boilerplate(self):
        original = "For the Riverton office use the yellow trolley. Answer with its name only."
        self.turn(original,lesson("Moving stock", "Remember to check delivery equipment."))
        self.turn("Identify the brightest star in Orion. Answer with its name only.")
        self.assertNotIn("yellow trolley",str(self.projection))
        self.turn("What should I use for the Riverton office?", decision=True)
        card, = self.projection["reminders"]
        self.assertEqual(card["earlier_request"], original)
        self.assertNotIn("yellow trolley", str(self.worker.reflections()))
        self.assertEqual(card["source"], ANSWER)
        self.assertIn("check delivery equipment", card["thought"])
        self.turn("What about Riverton?", minimal=True)

    def test_recall_uses_whole_request_not_position_of_common_format(self):
        for index, (instruction, request, unrelated, related, result) in enumerate((
            ("Answer in one sentence.", "Which tram reaches Castlemere?", "Who led the choir?",
             "Which tram reaches Castlemere?", "Tram 4."),
            ("Responde en una frase.", "¿Qué autobús llega a Valmora?", "¿Quién dirige el coro?",
             "¿Qué autobús llega a Valmora?", "Autobús 7."),
        )):
            for reverse in (False, True):
                with self.subTest(instruction=instruction, reverse=reverse):
                    person=self.slot(f"Whole{index}{int(reverse)}")
                    original=" ".join((request,instruction) if reverse else (instruction,request))
                    with patch(__name__+".ANSWER",result):
                        goal=self.turn(original,lesson("Transit","Check the route map."),
                                       brief="Town service guide.",person=person)
                    for query in (instruction+" "+unrelated, unrelated+" "+instruction, instruction):
                        self.turn(query,person=person,brief="Please check.")
                        self.assertFalse(any("source" in card for card in self.projection["reminders"]))
                    # A partial multi-topic match with only one shared
                    # answer word keeps the exact source pointer, rather
                    # than assuming the old answer addresses the whole task.
                    for query in (related+" "+unrelated, unrelated+" "+related):
                        self.turn(query,person=person,brief="Please check.")
                        card,=self.projection["reminders"]
                        self.assertTrue(card["source_id"].startswith("reflection:"))
                        self.assertNotIn("source",card)
                        from studio import agent_recall
                        with person.store() as db:
                            opened=agent_recall.exact_record(db,card["source_id"],person)
                            self.assertIn(goal,[link["id"] for link in opened["links"]])
                            self.assertIn(result,agent_recall.exact_record(db,goal,person)["text"])
                    self.turn(related,person=person,brief="Please check.")
                    card,=self.projection["reminders"]
                    self.assertNotIn("source",card)
                    self.turn(related,person=person,brief="")
                    card,=self.projection["reminders"]
                    self.assertNotIn("source",card)
                    for query in (instruction+" "+related, related+" "+instruction):
                        self.turn(query,person=person,brief="Town service guide.")
                        card,=self.projection["reminders"]
                        self.assertEqual((card["source"],card["earlier_request"]),(result,original))
                    row,=person.reflections()
                    self.assertEqual(row["work"],[goal])
                    person.forget_reflection(row["id"])
                    self.turn(related,person=person,brief="Please check.")
                    self.assertEqual(self.projection["reminders"],[])

    def test_partial_format_echo_does_not_automatically_open_unrelated_answer(self):
        for index,prefix in enumerate(("Start with Summary.","Summary.")):
            original=prefix+" When is registration?"
            for n,result in enumerate(("Friday.","Summary: Friday.","Registration starts Friday.")):
                person=self.slot(f"Registration{index}{n}")
                with patch(__name__+".ANSWER",result):
                    source=self.turn(original,lesson("Timing","Use the admissions office."),
                                     brief="Town service guide.",person=person)
                for query in (prefix+" Which choir performs today?",
                              "Which choir performs today? "+prefix):
                    self.turn(query,person=person,brief="Please check.")
                    self.assertFalse(any("source" in c for c in self.projection["reminders"]))
                self.turn("Which choir performs today?",person=person,brief="Please check.")
                self.assertEqual(self.projection["reminders"],[])
                self.turn("When is registration?",person=person,brief="Please check.")
                card,=self.projection["reminders"]
                self.assertEqual(card["thought"],"Use the admissions office.")
                self.assertNotIn("source",card)
                if n==2:
                    self.turn("When is registration?",person=person,brief="")
                    card,=self.projection["reminders"]
                    self.assertNotIn("source",card)
                    self.turn(original,person=person,brief="Town service guide.")
                    card,=self.projection["reminders"]
                    self.assertEqual(card["source"],result)
                from studio import agent_recall
                with person.store() as db:
                    reflection=agent_recall.exact_record(db,card["source_id"],person)
                    self.assertIn(source,[link["id"] for link in reflection["links"]])
                    self.assertIn(result,agent_recall.exact_record(db,source,person)["text"])

    def test_repeated_partial_objective_considers_the_actual_current_brief(self):
        for index,prefix in enumerate(("Start with Summary.","Summary.")):
            for reverse in (False,True):
                person=self.slot(f"BriefSubject{index}{int(reverse)}")
                original=" ".join(("When is registration?",prefix) if reverse else (prefix,"When is registration?"))
                with patch(__name__+".ANSWER","Summary: Friday."):
                    source=self.turn(original,lesson("Timing","Use the admissions office."),
                                     brief="Town service guide.",person=person)
                for brief in ("Which choir performs today?","Please check."):
                    self.turn(prefix,brief=brief,person=person)
                    card,=self.projection["reminders"]
                    self.assertNotIn("source",card)
                    from studio import agent_recall
                    with person.store() as db:
                        reflection=agent_recall.exact_record(db,card["source_id"],person)
                        self.assertIn(source,[link["id"] for link in reflection["links"]])
                        self.assertIn("Summary: Friday.",agent_recall.exact_record(db,source,person)["text"])
                self.turn(original,brief="Please check.",person=person)
                card,=self.projection["reminders"]
                self.assertNotIn("source",card)
                self.turn(original,brief="Town service guide.",person=person)
                card,=self.projection["reminders"]
                self.assertEqual(card["source"],"Summary: Friday.")

    def test_repeated_objective_does_not_bypass_a_different_current_brief(self):
        for index,prefix in enumerate(("Start with Summary.","Summary.")):
            for joined in (False,True):
                person=self.slot(f"Pair{index}{int(joined)}")
                original=prefix+" When is registration?" if joined else prefix
                brief="Town service guide." if joined else "When is registration?"
                with patch(__name__+".ANSWER","Summary: Friday."):
                    source=self.turn(original,lesson("Timing","Use the admissions office."),
                                     brief=brief,person=person)
                for later in ("Which choir performs today?","What is IT?","What is WHO?",""):
                    self.turn(prefix,brief=later,person=person)
                    card,=self.projection["reminders"]
                    self.assertNotIn("source",card)
                    from studio import agent_recall
                    with person.store() as db:
                        reflection=agent_recall.exact_record(db,card["source_id"],person)
                        self.assertIn(source,[link["id"] for link in reflection["links"]])
                        self.assertIn("Summary: Friday.",agent_recall.exact_record(db,source,person)["text"])
                self.turn(original,brief=brief,person=person)
                card,=self.projection["reminders"]
                self.assertEqual(card["source"],"Summary: Friday.")

    def test_copied_input_clause_is_not_independent_source_corroboration(self):
        for index,(prefix,later,reverse) in enumerate((
                ("Start with Summary.","Which choir performs today?",False),
                ("Summary.","What is IT?",True),
                ("Start with Summary.","What is WHO?",False))):
            person=self.slot(f"CopiedClause{index}")
            original=" ".join(("When is registration?",prefix) if reverse else (prefix,"When is registration?"))
            brief=" ".join(("Town service guide.",prefix) if reverse else (prefix,"Town service guide."))
            with patch(__name__+".ANSWER","Summary: Friday."):
                source=self.turn(original,lesson("Timing","Use the admissions office."),
                                 brief=brief,person=person)
            self.turn(prefix,brief=later,person=person)
            card,=self.projection["reminders"]
            self.assertNotIn("source",card)
            from studio import agent_recall
            with person.store() as db:
                reflection=agent_recall.exact_record(db,card["source_id"],person)
                self.assertIn(source,[link["id"] for link in reflection["links"]])
                self.assertIn("Summary: Friday.",agent_recall.exact_record(db,source,person)["text"])
            self.turn(original,brief=brief,person=person)
            card,=self.projection["reminders"]
            self.assertEqual(card["source"],"Summary: Friday.")
        person=self.slot("IndependentClauses")
        with patch(__name__+".ANSWER","Registration Friday."):
            self.turn("When is registration?",lesson("Timing","Use the admissions office."),
                      brief="Registration details.",person=person)
        self.turn("When is registration?",brief="Please check.",person=person)
        card,=self.projection["reminders"]
        self.assertEqual(card["source"],"Registration Friday.")

    def test_ambiguous_terse_answer_can_be_opened_by_agent_from_its_pointer(self):
        with patch(__name__+".ANSWER","Friday."):
            source=self.turn("Start with Summary. When is registration?",
                             lesson("Timing","Use the admissions office."),brief="Town service guide.")
        fresh=Agent(self.worker.path)
        goal=fresh.goal("When is registration?",text="Please check.",
                        loop=dict(route=LLAMA,effort="low",steps=3,budget_micros=0))
        seen=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            seen.append(packet)
            if len(seen)==1:
                card,=packet["your_memory"]["reminders"]
                self.assertEqual(card["thought"],"Use the admissions office.")
                self.assertNotIn("source",card)
                action,body="reconsider",dict(query="",cursor="",open=[card["source_id"]])
            elif len(seen)==2:
                card,=(r["record"] for r in packet["your_memory"]["reminders"] if r["kind"]=="history")
                self.assertIn(source,[link["id"] for link in card["links"]])
                action,body="reconsider",dict(query="",cursor="",open=[source])
            else:
                item,=(r["record"] for r in packet["your_memory"]["reminders"] if r["kind"]=="history")
                self.assertEqual(item["id"],source)
                self.assertIn("Friday.",item["text"])
                action,body="answer","Registration is Friday."
            return json.dumps(dict(action=action,text=body,next="keep",reflection=lesson("",""))),(20,10)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(fresh.run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(fresh.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(fresh.path).run(goal=goal)["text"],"Registration is Friday.")
            self.assertEqual(model.call_count,3)

    def test_source_anchor_is_not_a_repeated_auxiliary_instruction(self):
        for index,(instruction,learned) in enumerate((
                ("Answer in one sentence.","Check the route map."),
                ("Respond in French language.","Check the route map."),
                ("Answer in one sentence.","Answer in one sentence."))):
            person=self.slot(f"Brief{index}")
            original="Which tram reaches Castlemere?"
            with patch(__name__+".ANSWER","Tram 4."):
                self.turn(original,lesson("Transit",learned),brief=instruction,person=person)
            self.turn(instruction,brief="Who led the choir?",person=person)
            card,=self.projection["reminders"]
            self.assertTrue(card["source_id"].startswith("reflection:"))
            self.assertNotIn("source",card)
            # The actual task brief can clarify an otherwise unanchored
            # objective when it independently names the original evidence.
            self.turn(instruction,brief=original,person=person)
            card,=self.projection["reminders"]
            self.assertEqual(card["source"],"Tram 4.")
            self.turn("Review",brief=original,person=person)
            card,=self.projection["reminders"]
            self.assertTrue(card["source_id"].startswith("reflection:"))
            self.assertNotIn("source",card)
            self.turn(original,brief="Please check.",person=person)
            card,=self.projection["reminders"]
            self.assertNotIn("source",card)
            self.turn("tram",brief="Please check.",person=person)
            card,=self.projection["reminders"]
            self.assertEqual(card["source"],"Tram 4.")

    def test_private_question_can_reopen_a_topic_only_named_in_the_earlier_input(self):
        # The worker retained an interpretation but left out the owner's actual constraint.
        evidence = "For Hawthorne market we promised the youth stall a covered table."
        old = self.turn("Any concerns?", lesson("Layout", "Check available floor space."), brief=evidence)
        entry, = self.worker.reflections()
        self.assertNotIn("Hawthorne", str(entry))
        self.turn("What should I pack?", brief=evidence)
        self.assertEqual(self.projection["reminders"], [])
        # A related idea can travel to another event without its local facts.
        self.turn("Any layout advice at Elm market?")
        note, = self.projection["reminders"]
        self.assertEqual(note["topic"], "Layout")
        self.assertNotIn("earlier_input", note)
        self.assertNotIn("Hawthorne", str(note))
        self.turn("What does Hawthorne market need?", decision=True)
        card, = self.projection["reminders"]
        self.assertEqual((card["earlier_input"], card["source"]), (evidence, ANSWER))
        self.assertEqual(entry["work"], [old])
        self.turn("Hawthorne market", minimal=True)
        self.turn("Hawthorne market", person=self.slot("Sky"))
        self.assertEqual(self.projection["reminders"], [])
        self.worker.forget_reflection(entry["id"])
        self.turn("Hawthorne market")
        self.assertEqual(self.projection["reminders"], [])

    def test_first_turn_cannot_invent_a_reference_in_the_decoding_schema(self):
        self.turn("First note",lesson("Dawn","Use daylight for the photograph."))
        packet = json.loads(self.local.request.call_args.kwargs["body"])
        schema = next(t["function"]["parameters"] for t in packet["tools"] if t["function"]["name"]=="remember_reflection")
        self.assertNotIn("used",schema["properties"])
        self.assertNotIn("parents",schema["properties"])
        self.turn("Dawn")
        packet = json.loads(self.local.request.call_args.kwargs["body"])
        fields = next(t["function"]["parameters"]["properties"] for t in packet["tools"] if t["function"]["name"]=="remember_reflection")
        self.assertEqual(fields["used"]["items"]["enum"],[1])
        self.assertNotIn("parents",fields)

    def test_exact_card_references_unpin_keeps_learning_and_correction_invalidates(self):
        notes = [self.worker.remember(t) for t in ("Inspect the retail build.", "Check the nightly build.")]
        self.worker.memory(core=notes)
        for used in ([1, 1], [1, 3], [1, True]):
            self.turn("Compare", lesson("Compare", "Invalid link.",used=used))
            self.assertEqual(self.worker.reflections(), [])
        goal = self.turn("Compare", lesson("Compare", "Inspect both branches.",used=[1]))
        self.assertEqual([(r["number"], r["kind"]) for r in self.projection["reminders"]],
                         [(1, "core"), (2, "core")])
        row, = self.worker.reflections()
        self.assertEqual((row["insight"], row["work"]), ("Inspect both branches.", [goal]))
        follow = self.turn("Compare", lesson("Compare", "Collect logs next."), decision=True)
        child, = [r for r in self.worker.reflections() if follow in r["work"]]
        self.assertEqual(child["parents"], [row["id"]])
        self.assertEqual(set(child["work"]), {goal, follow})
        self.worker.memory(core=notes[:1])
        cold=Agent(self.worker.path)
        self.assertEqual({r["id"] for r in cold.reflections()},{row["id"],child["id"]})
        self.assertEqual(cold.memory()["core"],notes[:1])
        self.assertEqual(len(cold.inspect()["memories"]),2)
        self.turn("Compare")
        self.assertEqual([r["source_id"] for r in self.projection["reminders"]
                          if r["source_kind"]=="note"],notes[:1])
        self.assertEqual(cold.memory()["core"],notes[:1])
        from studio import agent_recall
        with cold.store() as db:
            selector=dict(query="",cursor="",open=[notes[1]])
            page=agent_recall.model_page(db,cold,selector)
            self.assertEqual([item["id"] for item in page["items"]],notes[1:])
            self.assertIn("Check the nightly build.",page["items"][0]["text"])
        # Changing the exact underlying note, not its selection status,
        # invalidates both original and derived learned content.
        with cold.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",("Check the weekly build instead.",notes[1]))
        self.assertEqual(cold.reflections(),[])
        self.assertEqual(cold.memory()["core"],notes[:1])
        self.assertEqual(len(cold.inspect()["memories"]),2)

    def test_only_a_confirmed_use_refreshes_a_lesson_once(self):
        first = self.turn("Canary", lesson("Canary", "Check the manifest."), decision=True)
        self.at(3*DAY)
        self.assertEqual(Agent(self.worker.path).run()["state"], "idle")
        self.assertEqual(self.worker.run(goal=first)["text"], ANSWER)
        self.turn("Canary")  # shown but not used
        self.assertTrue(self.projection["reminders"])
        row, = self.worker.reflections()
        self.assertEqual((row["uses"], row["last_used"]), (0, NOW))
        self.at(4*DAY)
        used = self.turn("Canary", lesson("", "", used=[1]))
        self.at(5*DAY)
        self.assertEqual(Agent(self.worker.path).run(goal=used)["text"], ANSWER)
        row, = self.worker.reflections()
        self.assertEqual((row["uses"], row["last_used"]), (1, NOW+4*DAY))
        self.remote.request.assert_called_once()
        self.assertEqual(self.local.request.call_count, 2)

    def test_paid_draft_only_becomes_a_lesson_after_the_recovered_action(self):
        goal = self.worker.goal("Willow", text="Inspect the logs.")
        insight = "Inspect the package checksum first."
        def remembered():
            packet=json.loads(self.remote.request.call_args.kwargs["body"])
            fields=next(t["parameters"]["properties"] for t in packet["tools"] if t["name"]=="remember_reflection")
            draft=lesson("Willow",insight,feeling="",performance=None,replaces=0)
            return http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",phase="final_answer",content=[dict(type="output_text",text=ANSWER)]),
                dict(type="function_call",status="completed",call_id="fixture-reflection",name="remember_reflection",arguments=json.dumps({k:draft[k] for k in fields}))]))
        self.remote.getresponse.side_effect=remembered
        with patch.object(agent_decisions, "_save", side_effect=OSError("Interrupted before commit")):
            with self.assertRaises(OSError):
                self.worker.run(goal=goal, route=OPENAI, decide=True)
        self.assertEqual(self.worker.reflections(), [])
        self.assertNotIn(insight, str(self.worker.inspect()))
        with self.worker.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0], 1)
        for _ in range(2):
            fresh = Agent(self.worker.path)
            self.assertEqual(fresh.run(goal=goal, decide=True)["text"], ANSWER)
            row, = fresh.reflections()
            self.assertEqual(row["insight"], insight)
            with fresh.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0], 0)
                self.assertEqual("\n".join(db.iterdump()).count(insight), 1)
        self.assertEqual(self.worker.forget_reflection(row["id"]), 1)
        self.assertEqual(Agent(self.worker.path).run(goal=goal, decide=True)["text"], ANSWER)
        self.assertEqual(self.worker.reflections(), [])
        self.remote.request.assert_called_once()

    def _scoped_forget_reply(self,kw,topic,insight,used=()):
        props=next(t["parameters"]["properties"] for t in kw["functions"] if t["name"]=="remember_reflection")
        draft=lesson(topic,insight,importance="high",feeling="",
                     performance=None,replaces=0,used=list(used))
        return agent_models.NativeTurn(ANSWER,dict(id="fixture-reflection",name="remember_reflection",arguments={k:draft[k] for k in props})),(30,10)

    def test_forgetting_unrelated_reflection_does_not_cancel_current_private_result(self):
        from studio import agent_recall
        forgotten="Zebra unrelated independent method."
        durable="Atlas independent interpretation from the current source."
        note_text="My current Atlas note."
        note=self.worker.remember(note_text)
        self.worker.memory(core=[note])
        self.turn("Zebra method",lesson("Zebra method",forgotten,importance="high"),brief="")
        row,=self.worker.reflections("Zebra method")
        with self.worker.store() as db:
            stamp=agent_recall.record_pin(db,note,self.worker)
            revision=agent_memory.settings(db)["revision"]
        hidden, siblings = newer_reflections(self, self.worker)
        def current(route,prompt,**kw):
            self.assertIn(note_text,prompt)
            self.assertNotIn(forgotten,prompt)
            self.assertNotIn(row["id"],prompt)
            for marker in hidden:
                self.assertNotIn(marker,prompt)
            fresh=Agent(self.worker.path)
            self.assertEqual(fresh.forget_reflection(row["id"]),1)
            with fresh.store() as db:
                self.assertEqual(agent_recall.record_pin(db,note,fresh),stamp)
            return self._scoped_forget_reply(kw,"Atlas",durable)
        goal=self.worker.goal("Atlas",operation="forget-unrelated-active")
        with patch.object(agent_models,"complete",side_effect=current) as model:
            self.assertEqual(self.worker.run(goal=goal,route=LLAMA)["state"],"completed")
            self.assertEqual(Agent(self.worker.path).run(goal=goal,route=LLAMA)["state"],"completed")
            model.assert_called_once()
        assert_siblings_current(self, self.worker, siblings)
        with self.worker.store() as db:
            self.assertEqual(agent_memory.settings(db)["revision"],revision)
        learned,=self.worker.reflections("Atlas")
        self.assertEqual(learned["insight"],durable)
        self.assertEqual(self.worker.reflections("Zebra method"),[])

    def test_forgetting_selected_descendant_and_changing_current_guidance_still_fence(self):
        from studio import agent_recall
        parent_text="Cobalt independent premise."
        child_text="Indigo method derived interpretation."
        self.turn("Cobalt basis",lesson("Cobalt basis",parent_text,importance="high"),brief="")
        parent,=self.worker.reflections("Cobalt basis")
        def child(route,prompt,**kw):
            card,=[c for c in json.loads(prompt)["your_memory"]["reminders"] if c.get("thought")==parent_text]
            return self._scoped_forget_reply(kw,"Indigo method",child_text,[card["number"]])
        with patch.object(agent_models,"complete",side_effect=child) as model:
            job=self.worker.goal("Cobalt basis",operation="forget-child")
            self.assertEqual(self.worker.run(goal=job,route=LLAMA)["state"],"completed")
            model.assert_called_once()
        descendant,=self.worker.reflections("Indigo method")
        self.assertIn(parent["id"],descendant["parents"])
        with self.worker.store() as db:
            revision=agent_memory.settings(db)["revision"]
        hidden, siblings = newer_reflections(self, self.worker)
        def selected(route,prompt,**kw):
            self.assertIn(child_text,prompt)
            self.assertNotIn(parent_text,prompt)
            self.assertNotIn(parent["id"],prompt)
            for marker in hidden:
                self.assertNotIn(marker,prompt)
            self.assertEqual(Agent(self.worker.path).forget_reflection(parent["id"]),2)
            return self._scoped_forget_reply(kw,"Indigo method","Do not learn from a deleted ancestor.")
        with patch.object(agent_models,"complete",side_effect=selected) as model:
            job=self.worker.goal("Indigo method",operation="forget-descendant-active")
            self.assertEqual(self.worker.run(goal=job,route=LLAMA)["state"],"failed")
            model.assert_called_once()
        assert_siblings_current(self, self.worker, siblings)
        with self.worker.store() as db:
            self.assertEqual(agent_memory.settings(db)["revision"],revision)
        self.assertEqual(self.worker.reflections("Indigo method"),[])
        note_text="My private operator note."
        note=self.worker.remember(note_text)
        self.worker.memory(core=[note])
        with self.worker.store() as db:
            revision=agent_memory.settings(db)["revision"]
            stamp=agent_recall.record_pin(db,note,self.worker)
        def changed_note(route,prompt,**kw):
            self.assertIn(note_text,prompt)
            fresh=Agent(self.worker.path)
            with fresh.store(write=True) as db:
                db.execute("UPDATE memories SET text=? WHERE id=?",("Changed note.",note))
                self.assertNotEqual(agent_recall.record_pin(db,note,fresh),stamp)
                self.assertEqual(agent_memory.settings(db)["revision"],revision)
            return self._scoped_forget_reply(kw,"New note","Do not learn from the changed note.")
        with patch.object(agent_models,"complete",side_effect=changed_note) as model:
            job=self.worker.goal("Independent review",operation="forget-note-active")
            self.assertEqual(self.worker.run(goal=job,route=LLAMA)["state"],"failed")
            model.assert_called_once()
        self.assertEqual(self.worker.reflections("New note"),[])
        def changed_profile(route,prompt,**kw):
            Agent(self.worker.path).memory(profile="Actually changed operator guidance.")
            return self._scoped_forget_reply(kw,"New profile","Do not learn from the changed profile.")
        with patch.object(agent_models,"complete",side_effect=changed_profile) as model:
            job=self.worker.goal("Independent review",operation="forget-profile-active")
            self.assertEqual(self.worker.run(goal=job,route=LLAMA)["state"],"failed")
            model.assert_called_once()
        with self.worker.store() as db:
            self.assertGreater(agent_memory.settings(db)["revision"],revision)
        self.assertEqual(self.worker.reflections("New profile"),[])

    def test_unrelated_high_priority_insights_are_retained_without_inheriting_their_sources(self):
        self.turn("Juniper", lesson("Juniper", "Deliver the garden plans.", importance="high"))
        follow = self.turn("Copper", lesson("Copper", "Inspect the wiring.", importance="high"), decision=True)
        self.assertEqual(self.projection["reminders"], [])
        saved, = self.worker.reflections("Copper")
        self.assertEqual((saved["work"], saved["parents"]), ([follow], []))
        self.turn("Juniper")
        self.assertEqual([r["topic"] for r in self.projection["reminders"]], ["Juniper"])
        self.assertEqual(len(self.worker.reflections()), 2)

    def test_literal_reflections_and_ambient_identifiers_share_current_memory(self):
        from studio import agent_recall
        self.turn("Network upkeep", lesson("IT and HTTP maintenance", "IT team owns the HTTP maintenance schedule and budget."), brief="Network evidence.")
        saved, = self.worker.reflections()
        self.at(1)
        self.turn("Garden planning", lesson("Garden budget", "It requires water. The soil is dry."), brief="Plants need care.")
        self.at(2)
        self.turn("Other accounts", lesson("Budget", "Check the invoice."), brief="Finance evidence.")
        # Explicit review is the same literal experience, irrespective of
        # casing; a genuine ordinary-word query still has its exact matches.
        for query in ("IT","it","HTTP","http","maintenance","the"):
            with self.subTest(query=query):
                reviewed={r["id"] for r in self.worker.reflections(query)}
                with self.worker.store() as db:
                    page,_=agent_recall.capture_page(db,self.worker,dict(query=query,cursor="",open=[]))
                history={r["id"].removeprefix("reflection:") for r in page["items"] if r["source"]=="reflection"}
                self.assertEqual(reviewed,history)
                self.assertIn(saved["id"],reviewed)
        self.assertEqual(self.worker.reflections("IT budget",limit=1)[0]["id"],saved["id"])
        for query in ("IT","HTTP","maintenance"):
            with self.subTest(ambient=query):
                self.turn(query,brief="")
                self.assertEqual([r["topic"] for r in self.projection["reminders"]],["IT and HTTP maintenance"])
        self.turn("it",brief="")
        self.assertEqual(self.projection["reminders"],[])
        self.turn("the",brief="")
        self.assertEqual(self.projection["reminders"],[])
        self.assertEqual(self.worker.reflections("unrelated"),[])


    def test_a_topic_specifically_named_in_the_brief_is_still_available(self):
        self.turn("Iridium", lesson("Logs", "Find the missing timestamp.", importance="high"))
        # The ordinary fixture puts "Inspect the logs." only in the brief.
        self.turn("Review", decision=True)
        self.assertEqual([r["topic"] for r in self.projection["reminders"]], ["Logs"])

    def test_capacity_rolls_forward_but_an_old_source_can_still_be_withdrawn(self):
        # Each revision relies on the previous one. Filling the notebook is
        # not an instruction to retract the original evidence.
        with patch.object(agent_memory, "CAPACITY", 3):
            keys = []
            for step in range(6):
                self.at(60 * step)
                self.turn("Juniper", lesson("Juniper", f"Plan {step}",
                                            replaces=1 if step else 0))
                rows = Agent(self.worker.path).reflections(limit=3)
                self.assertEqual(len(rows), min(3, step + 1))
                latest, = [r for r in rows if not r["revised"]]
                self.assertEqual(latest["insight"], f"Plan {step}")
                keys.append(latest["id"])
            self.assertFalse({r["id"] for r in rows} & set(keys[:3]))
            self.assertEqual(self.worker.forget_reflection(keys[1]), 3)
            self.assertEqual(Agent(self.worker.path).reflections(limit=3), [])
            self.assertEqual(self.worker.forget_reflection(keys[0]), 0)

    def test_evicted_reflection_retains_genesis_by_existing_request_link(self):
        first=self.turn("Juniper",lesson("Juniper","Original plan."))
        parent,=self.worker.reflections()
        second=self.turn("Juniper",lesson("Juniper revision","Review the plan."))
        child,=[r for r in self.worker.reflections() if r["id"]!=parent["id"]]
        with self.worker.store(write=True) as db:
            raw=db.execute("SELECT origins,parents FROM agent_insights WHERE id=?",(child["id"],)).fetchone()
            self.assertEqual(json.loads(raw["origins"])["work"],[second])
            self.assertIn(parent["id"],json.loads(raw["parents"]))
            agent_memory._evict(db,list(db.execute("SELECT * FROM agent_insights WHERE id=?",(parent["id"],))))
        retained,=self.worker.reflections()
        self.assertEqual(set(retained["work"]),{first,second})  # Explicit review follows the existing request.
        self.assertIn(parent["id"],retained["parents"])
        self.assertEqual(self.worker.forget_reflection(parent["id"]),1)
        self.assertFalse(self.worker.reflections())
        self.assertEqual(Agent(self.worker.path).run(goal=first)["text"],ANSWER)

    def test_withdrawn_result_hides_direct_and_evicted_learned_descendants(self):
        from studio.agent_connector import Binding
        for evicted in (False, True):
            with self.subTest(evicted=evicted):
                self.at(0)
                worker=self.slot(f"Withdrawal {evicted}")
                independent=self.turn("Oriole maintenance",lesson("Oriole maintenance","Refresh the independent plan.",importance="high"),person=worker)
                topic="Rare Juniper calibration provenance"
                marker="Fictional Cedar-771081"
                seed=self.turn(topic,lesson(topic,"Original "+marker,importance="low"),person=worker)
                parent=next(r for r in worker.reflections() if seed in r["work"] and r["insight"].startswith("Original"))
                child=self.turn(topic,lesson(topic,"Derived "+marker,importance="high"),person=worker)
                derived=next(r for r in worker.reflections() if r["insight"].startswith("Derived"))
                if evicted:
                    self.at(30*agent_memory.DAY)
                    with worker.store(write=True) as db:
                        agent_memory.compact(db,NOW+30*agent_memory.DAY)
                        self.assertIsNone(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(parent["id"],)).fetchone())
                with worker.store() as db:
                    self.assertTrue(agent_memory.open_reflection(db,"reflection:"+derived["id"]))
                self.assertIn(derived["id"],{r["id"] for r in worker.reflections()})
                worker._binding=Binding("fictional-offline-workspace",worker.actor,worker.identity,1)
                operation=worker.share("result",seed)
                cold=Agent(worker.path)
                with cold.store() as db:
                    self.assertEqual(db.execute("SELECT state FROM selected WHERE operation=?",(operation,)).fetchone()[0],"queued")
                self.assertFalse(cold.withdraw(operation))  # Explicit durable cancellation, no transport.
                with cold.store() as db:
                    self.assertEqual(db.execute("SELECT state FROM selected WHERE operation=?",(operation,)).fetchone()[0],"withdrawing")
                    self.assertIsNone(agent_memory.open_reflection(db,"reflection:"+derived["id"]))
                    self.assertIsNotNone(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(derived["id"],)).fetchone())
                rows=cold.reflections()
                self.assertNotIn(derived["id"],{r["id"] for r in rows})
                self.assertTrue(any(independent in r["work"] for r in rows))
                self.assertEqual(cold.run(goal=child)["text"],ANSWER)  # Named local audit stays immutable.
                self.turn(topic,person=worker)
                self.assertNotIn(marker,json.dumps(self.projection))

    def test_rolling_capacity_prefers_cores_to_routine_lessons(self):
        self.turn("Iris", lesson("Iris", "Use integrated verification.", importance="high"))
        for i in range(128):
            goal=self.turn("Check", lesson(f"Routine {i}", "Revisit the package.", importance="low"))
            if i in (15,31,63,127):
                # Ordinary completed work keeps its unchanged immediate
                # reflection context, not every earlier learned iteration.
                selected={r["source_id"].removeprefix("reflection:") for r in self.projection["reminders"]
                          if r.get("source_kind")=="reflection"}
                passive={r["id"] for r in self.projection.get("recent_observations",())
                         if r["id"].startswith("reflection:")}
                with self.worker.store() as db:
                    raw=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?",(goal,)).fetchone()
                    source=json.loads(raw[0])
                    self.assertEqual(set(source["parents"]),selected)
                    self.assertEqual({k for k in source.get("recent",{}) if k.startswith("reflection:")},passive)
        rows = Agent(self.worker.path).reflections(limit=128)
        self.assertEqual(len(rows), 128)
        self.assertIn("Iris", {r["topic"] for r in rows})
        self.assertEqual(self.local.request.call_count, 129)

    def test_rollup_replaces_stored_detail_and_retains_a_reopenable_source(self):
        detail = "Amber manifest exception. " * 10
        summary = "Verify the exception before issuing a warning."
        for level, days in (("low", 7), ("normal", 23), ("high", 99)):
            with self.subTest(importance=level):
                self.at(0)
                person = self.slot(level)
                original = self.turn("Marigold", lesson("Marigold", detail, summary=summary, importance=level),
                                     person=person, decision=True)
                for age, stage, stored in ((days*DAY-1, 0, detail.strip()), (days*DAY, 1, summary),
                                           (days*DAY*2, 2, summary if level=="high" else "")):
                    self.at(age)
                    self.turn("Marigold", person=person)
                    row, = Agent(person.path).reflections()
                    self.assertEqual((row["stage"], row["insight"], row["work"]), (stage, stored, [original]))
                    with person.store() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0], 0)
                        # Count the actual logical contents of every table, not just the review projection.
                        dump = "\n".join(db.iterdump())
                    self.assertEqual(dump.count("Amber manifest exception."), 10 if stage==0 else 0)
                    self.assertEqual(dump.count(summary), int(stage<2 or level=="high"))
                    if stage==2 and level!="high":
                        card=self.projection["reminders"][0]
                        self.assertNotIn("source",card)
                        from studio import agent_recall
                        with person.store() as db:
                            opened=agent_recall.exact_record(db,card["source_id"],person)
                            self.assertIn(original,[link["id"] for link in opened["links"]])
                            self.assertIn(ANSWER,agent_recall.exact_record(db,original,person)["text"])

    def test_optional_digest_cannot_erase_a_supported_observation_or_be_cut_short(self):
        for i,summary in enumerate(("é"*80, "é"*80+"!", "A long alternate summary. "*12)):
            with self.subTest(length=len(summary.encode())):
                person = self.slot("Source"+str(i))
                body = "The room moved to level three after maintenance. "*5
                original = self.turn("Venue", lesson("Venue", body, summary=summary),
                                     brief="Use the third floor.", person=person)
                row, = Agent(person.path).reflections()
                self.assertEqual((row["work"], row["insight"]), ([original], body.strip()))
                self.at(DAY*(agent_memory.INTERVALS[1]+1)*(i+1))
                self.turn("Venue", person=person)
                reminder, = self.projection["reminders"]
                self.assertNotIn("source",reminder)
                from studio import agent_recall
                with person.store() as db:
                    opened=agent_recall.exact_record(db,reminder["source_id"],person)
                    self.assertIn(original,[link["id"] for link in opened["links"]])
                    self.assertIn("Use the third floor.",agent_recall.exact_record(db,original,person)["text"])
                row, = Agent(person.path).reflections()
                self.assertEqual(row["insight"], summary if i==0 else "")
                self.assertEqual(person.forget_reflection(row["id"]), 1)
                self.turn("Venue", person=person)
                self.assertEqual(self.projection["reminders"], [])

    def test_omitting_a_long_summary_cannot_bypass_other_checks(self):
        for entry in (lesson("Plan","Private draft",summary="Later. "*30+"join1_example"),
                      lesson("Plan","Long observation. "*65,summary="Later. "*30),
                      lesson("Plan","Private draft",summary="Later. "*30,replaces=1),
                      lesson("Plan","Private draft",summary="Later. "*30,used=[1])):
            self.turn("Plan", entry)
            self.assertEqual(self.worker.reflections(), [])

    def test_high_insight_with_no_genuine_summary_retains_bounded_meaning(self):
        from studio import agent_recall
        detail=("Enduring careful judgement: preserve qualifications and compare actual evidence "
                "before changing an important decision. ")*3
        detail=detail.strip()
        self.assertGreater(len(detail.encode()),agent_memory.SUMMARY_BYTES)
        for number,summary in enumerate(("", "An oversized alternative. "*20)):
            with self.subTest(summary_length=len(summary)):
                self.at(0)
                person=self.slot("Enduring"+str(number))
                note=person.remember("The original decision anchor.")
                person.memory(core=[note])
                self.turn("Evidence",lesson("Evidence",detail,summary=summary,importance="high"),person=person)
                high,=person.reflections()
                for stage in (1,2):
                    self.at(stage*agent_memory.INTERVALS[2]*DAY)
                    self.turn("Unrelated topic",person=person)
                    row,=person.reflections()
                    self.assertEqual((row["id"],row["stage"],row["insight"]),(high["id"],stage,detail))
                    with person.store() as db:
                        opened=agent_recall.exact_record(db,"reflection:"+high["id"],person)
                        self.assertIn(detail,opened["text"])
                        self.assertIn(note,[link["id"] for link in opened["links"]])
                # The original exact source, not the presence of a compact
                # alternative, continues to govern validity.
                with person.store(write=True) as db:
                    db.execute("UPDATE memories SET text=? WHERE id=?",("Corrected decision anchor.",note))
                self.assertEqual(person.reflections(),[])

    def test_long_current_private_view_does_not_become_an_empty_pointer(self):
        self.at(0)
        for topic in ("Orchard","Harbour"):
            self.turn(topic,lesson(topic,"Run the experiment with a partner.",importance="high"))
        detail=("My usual approach is to compare the actual evidence with another colleague, "
                "preserve uncertainty, and revise my judgement when I learn something different. ")*2
        detail=detail.strip()
        self.assertGreater(len(detail.encode()),agent_memory.SUMMARY_BYTES)
        self.turn("Orchard Harbour",lesson("Style",detail,importance="high",))
        original,=[row for row in self.worker.reflections() if row["topic"]=="Style"]
        for stage in (1,2):
            self.at(stage*agent_memory.INTERVALS[2]*DAY)
            self.turn("Style approach")
            current,=[row for row in self.worker.reflections() if row["topic"]=="Style"]
            self.assertEqual((current["id"],current["stage"],current["insight"]),(original["id"],stage,detail))
            view,=[c for c in self.projection["reminders"] if c["topic"]=="Style"]
            self.assertEqual(view["thought"],detail)
        ancestor,=[row["id"] for row in self.worker.reflections() if row["topic"]=="Orchard"]
        self.assertGreater(self.worker.forget_reflection(ancestor),1)
        self.turn("Unrelated topic")
        self.assertEqual(self.projection["reminders"],[])

    def test_cold_worker_can_skip_straight_to_the_high_summary(self):
        original = self.turn("Azalea", lesson("Azalea", "Check the production branch. "*8,
                                             summary="Review the branch.", importance="high"))
        self.at(200*DAY)
        self.turn("Azalea", decision=True)
        reminder, = self.projection["reminders"]
        row, = self.worker.reflections()
        self.assertEqual((row["stage"], row["work"]), (2, [original]))
        self.assertEqual(reminder["thought"], "Review the branch.")
