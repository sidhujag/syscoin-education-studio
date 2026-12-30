"""Signed private reminders on an actual cold worker, without a network or model."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as inbox, agent_inference, agent_memory, agent_models
from studio import org_store
from tests.borrowed_fixture import setup_fixture
from tests import strict_schema
from tests.native_work_fixture import reflection_fields,actual_functions
from tests import test_agent_mail_context as mail


def offer(reply="I'll check that.", *, topic="compiler", lesson="", used=(), action="answer", importance="normal", feeling="", performance=None):
    return json.dumps(dict(action=action,text=reply,reflection=dict(topic=topic,insight=lesson,feeling=feeling,performance=performance,
                      summary=lesson[:50],used=list(used),importance=importance))), (20,15)


class OwnerMemory(TestCase):
    def setUp(self):
        c = self.c = setup_fixture(self,mail.Context())
        self.p, self.f, self.model = c.p, c.f, c.model
        agent_arrival.call(c.actor,"status",{},self.p.exchange)
        self.secret = "Remember a private Cedar shorthand."
        self.core = c.actor.remember(self.secret)
        self.profile = "Prefer concrete examples."
        c.actor.memory(enabled=True,profile=self.profile,core=[self.core])

    def source_events(self,cards):
        """Exact native IDs of selected local sources, not repeated wire excerpts."""
        ids=set()
        with self.c.actor.store() as db:
            for card in cards:
                refs=[]
                if card.get("source_kind")=="reflection":
                    key=card["source_id"].removeprefix("reflection:")
                    origins=json.loads(db.execute("SELECT origins FROM agent_insights WHERE id=?",(key,)).fetchone()[0])
                    refs.extend(origins.get("direct_observations",{}))
                if card.get("source_kind")=="studio_chat":
                    refs.append(card["source_id"])
                refs.extend(source["id"] for source in card.get("sources",()) if source.get("source")=="studio_chat")
                ids.update(int(ref.split(":")[1]) for ref in refs if ref.startswith("studio_chat:"))
        return sorted(ids)

    def ask(self, body="The compiler release uses the Magnolia target."):
        return self.f.owner(body=body)["event_id"]

    def wake(self, expected="completed", send=None):
        self.assertEqual(self.c.wake(cold=True,send=send),expected)

    def packet(self):
        return json.loads(self.model.call_args.args[1])

    def grow(self, editions):
        """The worker chooses only reminder IDs supplied on this turn."""
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db,self.c.actor.actor,route="llama:test",private=True,calls=20)
        progress = []
        for revision, reports in enumerate(editions):
            lessons = []
            for description in reports:
                self.ask(description)
                lessons.append(f"Access report {revision}, observation {len(lessons)}.")
                self.model.return_value = offer(topic="Access", lesson=lessons[-1], importance="high")
                self.wake()
            self.ask("What's your approach to access now?")
            def proposal(route, prompt, **options):
                cards = json.loads(prompt)["your_memory"]["reminders"]
                numbers = {r["thought"]:r["number"] for r in cards}
                prior = [r["number"] for r in cards if r.get("thought")==f"My approach after visit {revision-1}."]
                fields = reflection_fields(options)
                self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
                draft = dict(topic="Access", insight=f"My approach after visit {revision}.", summary="",
                             importance="high", feeling="", performance=None, replaces=prior[0] if prior else 0,
                             used=[])
                return json.dumps(dict(action="answer", text="I can review access.",
                                       reflection={k:draft[k] for k in fields})), (21,13)
            self.model.side_effect = proposal
            self.wake()
            self.model.side_effect = None
            active, = [r for r in self.c.actor.reflections(limit=50)
                       if r["insight"]==f"My approach after visit {revision}." and not r["revised"]]
            progress.append(active)
        return progress

    def _mixed_owner_reflection(self,duplicate=False,*,objective_only=False,title_match=False):
        actor=self.c.actor
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route="llama:test",private=True,calls=20)
        actor.prefer("llama:test")
        report="Review the Magnolia compiler."
        goal=(actor.goal(report,context="private") if objective_only else
              actor.goal("Magnolia compiler",text=report,context="private"))
        from tests.native_work_fixture import native_fixture
        def work(route,prompt,**kw):
            answer=json.dumps(dict(text="Compiler checked.",reflection=dict(
                topic="Magnolia compiler",insight="I checked the Magnolia compiler.",summary="",importance="high",
                feeling="",performance=None,used=[])))
            return native_fixture((answer,(20,15)),kw)
        self.model.side_effect=work
        self.assertEqual(actor.run(goal=goal)["state"],"completed")
        self.model.side_effect=None
        event=self.ask(report if duplicate else "Magnolia compiler" if title_match else "Magnolia compiler needs a new check.")
        self.model.return_value=offer(topic="Magnolia compiler",lesson="The new check informs my working view.",importance="high")
        self.wake()
        mixed,=[r for r in self.c.actor.reflections(limit=10) if r["events"]==[event]]
        self.assertEqual(mixed["work"],[goal])
        self.assertTrue(mixed["parents"])
        question=self.ask("What about Magnolia compiler?")
        offered=[]
        def identity_model(route,prompt,**kw):
            cards=json.loads(prompt)["your_memory"]["reminders"]
            fields=reflection_fields(kw)
            numbers={c.get("thought"):c["number"] for c in cards}
            refs=[numbers["I checked the Magnolia compiler."],numbers["The new check informs my working view."]]
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            offered.append(refs)
            draft=dict(topic="Magnolia approach",insight="My working view changed.",summary="",importance="high",
                       feeling="",performance=None,used=refs,replaces=0)
            return json.dumps(dict(action="answer",text="I can review that.",reflection={k:draft[k] for k in fields})),(20,15)
        self.model.side_effect=identity_model
        count=self.model.call_count
        self.wake()
        self.model.side_effect=None
        self.assertEqual(self.model.call_count,count+1)
        learned,=[r for r in self.c.actor.reflections(limit=10) if r["topic"]=="Magnolia approach"]
        self.assertIn(goal,learned["work"]); self.assertIn(event,learned["events"])
        self.assertEqual(len(offered[0]),2)
        packet=self.packet()
        self.assertIn("The new check informs my working view.",str(packet))
        self.assertIn("I checked the Magnolia compiler.",str(packet))
        payload=[r["data"] for r in self.p.sent if r["action"]=="deliver"][-1]
        self.assertEqual(payload["event"],question)
        self.assertEqual(payload["recall"][0],question)
        self.assertIn(event,self.source_events(packet["your_memory"]["reminders"]))
        self.assertNotIn(goal,str(payload))
        self.assertNotIn("The new check informs my working view.",str(payload))
        # The cold worker does not pay again for the settled owner answer.
        self.assertEqual(self.c.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,count+1)

    def test_owner_reopens_mixed_private_work_and_signed_event_reflection(self):
        self._mixed_owner_reflection()

    def test_owner_identity_cannot_count_exact_private_work_copy_twice(self):
        self._mixed_owner_reflection(duplicate=True)

    def test_owner_reopens_distinct_objective_only_work_and_signed_event(self):
        self._mixed_owner_reflection(objective_only=True)

    def test_owner_identity_cannot_count_exact_objective_only_work_copy_twice(self):
        self._mixed_owner_reflection(duplicate=True,objective_only=True)

    def test_owner_identity_does_not_confuse_task_title_with_report(self):
        self._mixed_owner_reflection(title_match=True)

    def _owner_report_independence(self, second, distinct):
        from studio.agent import Agent
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db,self.c.actor.actor,route="llama:test",private=True,calls=20)
        reports=("The west ramp is open.",second)
        events=[]
        lessons=[]
        for description in reports:
            events.append(self.ask(description))
            lessons.append(f"Access report, observation {len(lessons)}.")
            self.model.return_value=offer(topic="Access",lesson=lessons[-1],importance="high")
            self.wake()
        question=self.ask("What's your approach to access now?")
        offered=[]
        def proposal(route,prompt,**options):
            cards=json.loads(prompt)["your_memory"]["reminders"]
            numbers={r["thought"]:r["number"] for r in cards}
            fields=reflection_fields(options)
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            offered.append([numbers[x] for x in lessons])
            draft=dict(topic="Access",insight="I should plan the route.",summary="",importance="high",
                       feeling="",performance=None,
                       replaces=0,used=offered[-1])
            return json.dumps(dict(action="answer",text="I can review access.",
                                   reflection={k:draft[k] for k in fields})),(21,13)
        self.model.side_effect=proposal
        self.wake()
        # The original signed source text is never normalized or rewritten.
        history={i["id"]:i["body"] for i in self.f.history()}
        self.assertEqual(tuple(history[e] for e in events),reports)
        reopened=Agent(self.c.actor.path).reflections(limit=50)
        learned,=[r for r in reopened if r["insight"]=="I should plan the route."]
        self.assertEqual(len(offered[0]),2)
        self.assertEqual(learned["events"],events+[question])

    def test_exact_signed_report_is_one_identity_experience(self):
        self._owner_report_independence("The west ramp is open.",False)

    def test_additional_prose_space_is_not_independent_identity_evidence(self):
        self._owner_report_independence("The west  ramp is open.",False)

    def test_prose_line_break_is_not_independent_identity_evidence(self):
        self._owner_report_independence("The west\nramp is open.",False)

    def test_unicode_prose_space_is_not_independent_identity_evidence(self):
        self._owner_report_independence("The west\u00a0ramp is open.",False)

    def test_distinct_signed_prose_remains_independent_identity_evidence(self):
        self._owner_report_independence("The south ramp is open.",True)

    def test_reconsidered_reports_can_change_a_private_view(self):
        reports = ["The west ramp is open.", "The north door still sticks."]
        first, replay = self.grow([reports, reports[::-1]])
        self.assertNotEqual(first["id"],replay["id"])
        self.assertEqual(replay["replaces"],first["id"])

    def test_signed_experiences_span_more_than_one_page_and_remain_revocable(self):
        places = ["annex", "library", "garage", "archive"]
        versions = self.grow([(f"The ramp to the {place} has been inspected.",
                               f"A new key was issued for the {place}.") for place in places])
        self.assertEqual([v["insight"] for v in versions], [f"My approach after visit {n}." for n in range(4)])
        self.assertEqual(len(versions[-1]["events"]), 12)
        first = versions[0]["events"][0]
        self.f.owner(body="The access inspection was withdrawn.",reply_to=first)
        self.model.return_value = offer()
        self.wake()
        # A reply may dispute an earlier source, or may reinforce it.
        # Preserve its identity and show which inferences depend on it.
        context = self.packet()["your_memory"]
        cited, = [line for line in context["recent_dialogue"] if line.get("quoted")]
        self.assertEqual((cited["id"], cited["text"]), (first, "The ramp to the annex has been inspected."))
        identity, = [r for r in context["reminders"] if r.get("thought")==versions[-1]["insight"]]
        with self.c.actor.store() as db:
            origins=json.loads(db.execute("SELECT origins FROM agent_insights WHERE id=?",
                (identity["source_id"].removeprefix("reflection:"),)).fetchone()[0])
        self.assertIn(first,{item["source_id"] for page in origins["observations"].values() for item in page["items"]})
        # A real withdrawal removes the dependent inference on the next wake.
        source, = [r for r in self.c.actor.reflections(limit=50) if r["events"]==[first]]
        self.assertGreater(self.c.actor.forget_reflection(source["id"]), 1)
        self.ask("How do you plan to handle access?")
        self.wake()
        self.assertNotIn(versions[-1]["insight"], str(self.packet()))

    def teach(self):
        event = self.ask()
        self.model.return_value = offer(lesson="Ask about Olivine when comparing compiler traces.")
        self.wake()
        self.assertIn(self.secret, str(self.packet()))
        self.assertIn(self.profile, str(self.packet()))
        self.assertNotIn("Olivine", str(self.f.history()))
        return event

    def test_discarded_optional_quote_stays_out_of_later_owner_context(self):
        from studio import agent_messages,agent_observation_turn as attention
        first=self.teach()
        actor=self.c.actor
        with actor.store() as db:
            key=attention.qualify("studio_chat",first,agent_messages._scope(db),{})
        actor.consume_observations([key],retain=False)
        self.assertEqual(actor.open_observations([key])["items"],[])
        message="What compiler guidance remains?"
        current=self.f.owner(body=message,reply_to=first)["event_id"]
        self.model.return_value=offer(lesson="Check the current compiler instructions.")
        self.wake()
        packet=self.packet()
        self.assertEqual(packet["message"],message)
        self.assertNotIn("Magnolia",str(packet))
        self.assertNotIn("Olivine",str(packet))
        self.assertTrue(any(row["speaker"]=="you" for row in packet["your_memory"]["recent_dialogue"]))
        lesson,=actor.reflections("compiler")
        self.assertEqual(lesson["events"],[current])
        self.assertEqual(actor.open_observations([key])["items"],[])
        # A distinct new delivery with the original words is still current.
        self.ask()
        self.model.return_value=offer()
        self.wake()
        self.assertIn("Magnolia",self.packet()["message"])

    def test_discarded_reply_does_not_hide_the_owner_quote_or_edit_signed_history(self):
        from studio import agent_messages
        question = "Should I retain both parcels?"
        first = self.ask(question)
        answer = "I suggested keeping the copper parcel."
        self.model.return_value = offer(answer)
        self.wake()
        sent = self.f.history()[-1]
        self.assertEqual(sent["body"], answer)
        agent_messages.consume_observations(self.c.actor, [sent["id"]], retain=False)
        self.f.owner(body="I kept both parcels. Any advice?", reply_to=first)
        self.model.return_value = offer("Check the shipping dates.")
        self.wake()
        projection = self.packet()["your_memory"]
        self.assertNotIn(answer, str(projection))
        quoted, = projection["recent_dialogue"]
        self.assertEqual((quoted["id"], quoted["text"], quoted["quoted"]), (first, question, True))
        self.assertIn(sent, self.f.history())

    def test_owner_card_from_natural_recall_keeps_isolated_sources_private(self):
        from studio import cloud_briefing,org_apps,agent_messages
        first=self.teach()
        question=self.ask("Compare the Magnolia compiler traces.")
        card={"title":"Compiler summary","text":"Current owner summary.","data":{"check":"Review traces"}}
        self.model.return_value=offer(json.dumps(card),action="answer_card")
        self.wake()
        payload=[p["data"] for p in self.p.sent if p["action"]=="deliver"][-1]
        self.assertEqual(payload["recall"][0],question)
        self.assertIn(first,self.source_events(self.packet()["your_memory"]["reminders"]))
        self.assertEqual(payload["event"],question)
        self.assertEqual(payload["attachment"],card)
        with self.p.db() as db:
            reply,=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(question,)).fetchone()
            isolated=bool(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=%s",(reply,)).fetchone())
            self.assertEqual(isolated,len(payload["recall"])>1)
            page,_,_=cloud_briefing.owner_history(db,self.p.now,"dm:"+self.f.member,None,
                                                  apps=org_apps.Hub(owner="owner@example.org"))
            self.assertEqual(page["items"][-1]["app_card"]["data"],card["data"])
        events=agent_messages.events(self.c.actor,self.p.exchange,after=0)["events"]
        if isolated:
            self.assertNotIn(reply,{r["id"] for r in events})
        local,=[r for r in self.c.actor.history(card["title"])["personal"]["items"]
                if card["title"] in r["text"] and r["source"]=="studio_chat"]
        self.assertEqual((local["direction"],local["audience"]),("outgoing","direct"))
        self.assertEqual(self.c.actor.open_observations([local["id"]])["items"][0]["card_data"],card["data"])

    def test_source_phrase_recalls_a_differently_worded_local_lesson(self):
        question = self.ask("The Violet layout uses the Willow sample.")
        self.model.return_value = offer(topic="printing", lesson="Ask Devon about sizing.")
        self.wake()
        self.ask("Is this a new sample?")
        self.model.return_value = offer()
        self.wake()
        self.assertNotIn("Devon", str(self.packet()["your_memory"]["reminders"]))
        self.ask("Check the WILLOW sample again.")
        self.wake()
        cards = self.packet()["your_memory"]["reminders"]
        self.assertIn("Ask Devon about sizing.", str(cards))
        self.assertEqual(self.source_events(cards), [question])
        self.assertNotIn("Devon", str(self.f.history()))
        with self.c.actor.store() as db:
            terms, = db.execute("SELECT terms FROM agent_insights").fetchone()
        self.assertNotIn("willow", terms.lower())

    def test_repeated_question_does_not_tie_unrelated_memories_together(self):
        for topic, insight in (("orchard", "Harvest pears in August."), ("drawing", "Use charcoal.")):
            event = self.ask("Can you give me a quick update on " + topic + "?")
            self.model.return_value = offer(topic=topic, lesson=insight)
            self.wake()
            self.assertEqual(self.c.actor.reflections(topic)[0]["events"], [event])
            self.assertNotIn("orchard", str(self.packet()["your_memory"]["reminders"]))

    def test_different_ticket_formats_and_several_labels_in_one_question(self):
        events = {}
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=16)
        for ref in ("QX-1007", "#1007", "QX-1008", "QX_1009"):
            events[ref] = self.ask("Check the delivery for " + ref)
            self.model.return_value = offer(topic="delivery",lesson="Call the local office.")
            self.wake()
        self.ask("Compare delivery for qx-1007 with #1007.")
        self.model.return_value = offer()
        self.wake()
        cards = self.packet()["your_memory"]["reminders"]
        self.assertCountEqual(self.source_events(cards),
                              [events["QX-1007"],events["#1007"]])

    def test_lookup_by_identifier_among_similarly_named_requests_after_restart(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=30)
        events = []
        for n in range(10):
            events.append(self.ask(f"Daily audit of ticket QX{1000+n} for unit {n}."))
            self.model.return_value = offer(topic="Daily audit", lesson=f"Ask reviewer {n}.", importance="high")
            self.wake()
        for query in ("Where does ticket qx1007 go?", "For the daily audit, who reviews QX1007?"):
            self.ask(query)
            self.model.return_value = offer()
            self.wake()
            cards = self.packet()["your_memory"]["reminders"]
            self.assertEqual(self.source_events(cards), [events[7]])
            self.assertIn("Ask reviewer 7.", str(cards))
            self.assertNotIn("reviewer", str(self.f.history()))

    def test_independent_targets_in_different_formats_with_optional_qualifiers(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=24)
        saved = {}
        for ref in ("XZ-4205", "#761", "AB703"):
            event = self.ask(f"Check {ref} for v2 by 5pm.")
            saved[ref] = event
            self.model.return_value = offer(topic="audit", lesson="Call the reviewer.")
            self.wake()
            self.assertEqual(self.c.actor.reflections()[0]["events"], [event])
        self.model.return_value = offer()
        for request, keep in (("Compare #761 and XZ-4205.", ["#761", "XZ-4205"]),
                              ("Compare AB703 and #761 for v2.", ["AB703", "#761"]),
                              ("Compare #762 with XZ-4205.", ["XZ-4205"]),
                              ("Check v2 for XZ-4205 by 5pm.", ["XZ-4205"]),
                              ("Check v2 for KL-4205 by 5pm.", [])):
            self.ask(request)
            self.wake()
            cards = self.packet()["your_memory"]["reminders"]
            self.assertCountEqual(self.source_events(cards),
                                  [saved[ref] for ref in keep], request)

    def test_short_codes_are_more_distinctive_than_their_common_qualifier(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=12)
        events = []
        for ref in ("X1", "Y2", "Z3"):
            events.append(self.ask(f"Check v2 at desk {ref}."))
            self.model.return_value = offer(topic="office", lesson="Ask for the log.")
            self.wake()
            self.assertEqual(self.c.actor.reflections()[0]["events"], events[-1:])
        self.ask("Review X1 and Z3.")
        self.model.return_value = offer()
        self.wake()
        cards = self.packet()["your_memory"]["reminders"]
        self.assertCountEqual(self.source_events(cards), events[::2])

    def test_subjects_with_a_shared_date_version_and_time_remain_independent(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=30)
        tickets = []
        for i in range(9):
            event = self.ask(f"For the Q2 audit of v2, check QX-{900+i} by 5pm.")
            tickets.append(event)
            self.model.return_value = offer(topic="audit", lesson=f"See folder {i}.")
            self.wake()
            self.assertEqual(self.c.actor.reflections()[0]["events"], [event])
        self.model.return_value = offer()
        for query, expected in (("Q2 audit on v2 for qx-907?", [7]),
                                ("Review QX-907 and QX-903 together.", [7, 3]),
                                ("Any news for QX-906 by 5pm?", [6]),
                                ("Q2 audit, v2. Check QX-999 by 5pm.", [])):
            self.ask(query)
            self.wake()
            cards = self.packet()["your_memory"]["reminders"]
            self.assertCountEqual(self.source_events(cards),
                                  [tickets[i] for i in expected])
            for i in expected:
                self.assertIn(f"See folder {i}.", str(cards))

    def test_unrelated_important_topics_do_not_displace_the_next_learning(self):
        # An early private project must not become a premise of every later DM.
        # Keep one hand-pinned note throughout the unrelated exchanges.
        topics = ("orchard", "ceramics", "tournament", "courier", "lenses", "trains", "finance", "compiler")
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db, self.c.actor.actor, route="llama:test", private=True, calls=32)
        for topic in topics:
            event = self.ask("Remember the " + topic + " settings.")
            self.model.return_value = offer(topic=topic, lesson=topic + " specifics.", importance="high")
            self.wake()
            self.assertIn(self.secret, str(self.packet()["your_memory"]))
        saved = self.c.actor.reflections("compiler")
        self.assertEqual([(r["topic"], r["events"], r["parents"], r["importance"]) for r in saved],
                         [("compiler", [event], [], "high")])
        self.assertEqual(len(self.c.actor.reflections()), len(topics))
        self.ask("Which compiler?")
        self.model.return_value = offer()
        self.wake()
        reminders = self.packet()["your_memory"]["reminders"]
        self.assertEqual([item.get("topic") for item in reminders], [None, "compiler"])
        self.assertEqual(self.source_events(reminders),[event])

    def test_earlier_speakers_are_relative_to_the_same_cold_participant(self):
        self.ask("Several people missed the shuttle last week. What would you try?")
        idea = "I'd try moving the stop closer to the entrance."
        self.model.return_value = offer(idea)
        self.wake()
        self.ask("We changed the schedule and everyone got there. Does that change your mind?")
        self.model.return_value = offer("I'd keep the new schedule.")
        self.wake()
        turn = self.packet()
        history=turn["your_memory"]["recent_dialogue"]
        self.assertNotIn("your_previous_replies",turn["your_memory"])
        self.assertEqual(len(history),2)
        self.assertNotIn("entrance",str(history[0]))
        self.assertLess(history[0]["id"],history[1]["id"])
        self.assertEqual([line["speaker"] for line in history], ["owner","you"])
        self.assertEqual([line["basis"] for line in history],
                         ["participant statement", "your past words only"])
        self.assertEqual(list(history[-1])[:2], ["speaker","basis"])
        self.assertEqual(history[-1]["text"], idea)
        self.assertNotIn("entrance", turn["message"])
        self.assertIn("schedule", turn["message"])

    def test_first_fresh_case_reopens_signed_original_and_only_the_operator_sees_the_lesson(self):
        first = self.teach()
        c = self.c
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        for schema in actual_functions(self.model.call_args.kwargs).values():
            strict_schema.check(schema)
        self.assertEqual(c.actor.reflections("compiler")[0]["events"],[first])
        second = self.ask("What did we decide for the compiler?")
        self.model.return_value = offer("Magnolia is the target.", used=[2])
        self.wake()
        cards = self.packet()["your_memory"]["reminders"]
        self.assertIn(first,self.source_events(cards))
        self.assertIn("Olivine",str(cards))
        self.assertIn("Magnolia",str(self.packet()["your_memory"]))
        sent = c.requests("deliver")[-1]
        self.assertEqual(sent["recall"][0],second)
        self.assertTrue(set(sent["recall"])<={second,first})
        self.assertEqual(c.actor.reflections()[0]["uses"],1)
        for text in ("Olivine",self.secret,self.profile):
            self.assertNotIn(text,str(self.p.sent))
            self.assertNotIn(text,str(self.f.runs()))
        self.wake("idle")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(c.requests("deliver")),2)

    def test_replaced_source_cannot_recall_a_stale_association(self):
        first = self.teach()
        self.f.owner(body="Use Cherry for the compiler instead.",reply_to=first,supersedes=first)
        self.model.return_value = offer("Cherry replaces the earlier choice.")
        self.wake()
        self.assertNotIn("Olivine",str(self.packet()))
        # Raw conversation may still be visible, but the stale reflection is not.
        self.assertIn("Magnolia",str(self.packet()["your_memory"].get("recent_dialogue",[])))
        self.assertIn(self.secret,str(self.packet()))

    def test_quoted_handoff_retires_both_directions_but_keeps_the_sibling_after_restart(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db,self.c.actor.actor,route="llama:test",private=True,calls=20)
        sibling = self.ask("Ask Morgan to handle #472 by 5pm.")
        self.model.return_value = offer(topic="Audit",lesson="Morgan handles #472.")
        self.wake()
        old = self.ask("Ask Heidi to handle QX-1007 by 5pm.")
        self.model.return_value = offer("I assigned QX-1007 to Heidi.",topic="Audit",lesson="Heidi handles QX-1007.")
        self.wake()
        change = self.f.owner(body="Drew will replace Heidi on QX-1007.",reply_to=old,supersedes=old)["event_id"]
        self.model.return_value = offer()
        self.wake()
        for i in range(7):
            self.ask(f"Please check parcel {i}.")
            self.wake()
        history = self.c.actor.history
        rows = history("QX-1007",transport=self.p.exchange)["studio"]["items"]
        self.assertEqual(rows[0]["id"],change)
        self.assertEqual(rows[0]["supersedes"],old)
        original=next(r for r in rows if r["id"]==old)
        self.assertEqual(original["superseded_by"],change)
        self.assertIn("Drew",rows[0]["text"])
        sent=history("QX-1007",direction="sent",transport=self.p.exchange)["studio"]["items"]
        self.assertTrue(any(old in r.get("superseded_sources",[]) for r in sent))
        self.ask("Compare QX-1007 and #472.")
        self.wake()
        reminders = str(self.packet()["your_memory"]["reminders"])
        self.assertNotIn("Heidi handles",reminders)
        self.assertIn("Morgan handles",reminders)
        self.assertIn(sibling,self.source_events(self.packet()["your_memory"]["reminders"]))

    def test_chained_relative_handoffs_keep_the_ticket_across_cold_wakes(self):
        with self.c.actor.store(write=True) as db:
            agent_inference.grant(db,self.c.actor.actor,route="llama:test",private=True,calls=16)
        current = self.ask("Ask Heidi to handle QX-1007.")
        self.model.return_value = offer()
        self.wake()
        for person,previous in (("Drew","Heidi"),("Robin","Drew")):
            body = f"{person} will replace {previous} on QX-1007."
            current = self.f.owner(body=body,reply_to=current,supersedes=current)["event_id"]
            self.model.return_value = offer(f"{person} has QX-1007.",lesson=f"{person} handles QX-1007.")
            self.wake()
        final = self.f.owner(body="Kai will replace Robin on QX-1007.",reply_to=current,supersedes=current)["event_id"]
        self.model.return_value = offer()
        self.wake()
        for i in range(7):
            self.ask(f"Please check parcel {i}.")
            self.wake()
        rows = self.c.actor.history("QX-1007",person="owner",transport=self.p.exchange)["studio"]["items"]
        self.assertEqual(rows[0]["id"],final)
        self.assertEqual(rows[0]["supersedes"],current)
        self.assertTrue(any(r.get("superseded_by") for r in rows[1:]))
        self.ask("Who handles QX-1007?")
        self.wake()
        reminders = str(self.packet()["your_memory"]["reminders"])
        for person in ("Robin","Drew"):
            self.assertNotIn(f"{person} handles",reminders)

    def test_quoted_handoff_during_answer_holds_stale_delivery(self):
        old = self.ask("Ask Heidi to handle QX-1007 by 5pm.")
        self.model.return_value = offer(topic="Audit",lesson="Heidi handles QX-1007.")
        self.wake()
        self.ask("Who handles QX-1007?")
        def change(*args,**kwargs):
            self.f.owner(body="Drew will replace Heidi on QX-1007.",reply_to=old,supersedes=old)
            return offer("Heidi.",lesson="Keep asking Heidi.")
        self.model.side_effect = change
        self.wake("held")
        self.assertEqual(len(self.c.requests("deliver")),1)
        self.assertNotIn("Keep asking Heidi",str(self.c.actor.reflections()))

    def test_correction_during_generation_withholds_the_answer(self):
        first = self.teach()
        self.ask("Which compiler target?")
        def change(*args,**kwargs):
            self.f.owner(body="Use Cherry for the compiler instead.",reply_to=first,supersedes=first)
            return offer("Magnolia.", lesson="Invalidated.")
        self.model.side_effect = change
        self.wake("held")
        self.assertEqual(len(self.c.requests("deliver")),1)
        self.assertNotIn("Invalidated.",str(self.c.actor.reflections()))
        self.model.side_effect = None
        self.model.return_value = offer("Cherry now.")
        self.wake()
        self.assertEqual(len(self.c.requests("deliver")),2)

    def test_correction_after_last_check_cannot_commit_or_learn_an_obsolete_reply(self):
        first = self.teach()
        self.ask("Which compiler target?")
        self.model.return_value = offer("Magnolia.",lesson="Invalidated.")
        def change(packet):
            if packet["action"]=="deliver":
                self.f.owner(body="Use Cherry for the compiler instead.",reply_to=first,supersedes=first)
            return self.p.exchange(packet)
        self.wake("check slot", change)
        self.assertNotIn("Invalidated.",str(self.c.actor.reflections()))
        self.assertNotIn("Magnolia.",[i["body"] for i in self.f.history()])

    def test_a_reconsidered_view_settles_independently_of_private_reply_receipt(self):
        def proposal(position, index):
            body, usage = offer(reply="Let's compare the evidence.", lesson=position)
            data = json.loads(body)
            data["reflection"].update(replaces=index)
            return json.dumps(data), usage

        self.ask()
        self.model.return_value = proposal("Wait for a compiler dry run.", 0)
        self.wake()
        self.ask("The compiler dry run passed twice.")
        self.model.return_value = proposal("The compiler now looks ready.", 2)
        def lose(packet):
            result = self.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return result
        self.wake("check slot", lose)
        row, = [r for r in self.c.actor.reflections() if r["revised"]]
        learned,=[r for r in self.c.actor.reflections() if not r["revised"]]
        self.assertEqual(learned["replaces"],row["id"])
        self.wake("idle")
        self.wake("idle")
        active, = [r for r in self.c.actor.reflections() if not r["revised"]]
        self.assertEqual(active["replaces"],row["id"])
        self.assertEqual(active["id"],learned["id"])
        self.assertEqual(len(self.c.requests("deliver")), 2)
        self.assertEqual(self.model.call_count, 2)
        self.ask("How do you feel about that compiler release?")
        self.model.return_value = offer("Ready for review.")
        self.wake()
        cards = self.packet()["your_memory"]["reminders"]
        self.assertEqual([c["thought"] for c in cards if c.get("source_kind")=="reflection"], [active["insight"]])
        self.assertNotIn(active["insight"], str(self.f.history()))
        self.f.group_question()
        self.model.return_value = mail.decision("answer","Let's check the results.")
        self.wake()
        self.assertNotIn(active["insight"],str(self.c.requests("deliver")))

    def test_a_late_receipt_cannot_overwrite_a_more_recent_feeling(self):
        from studio import agent_local
        with patch.object(agent_memory, "commit"):
            for feeling in ("concerned", "warm"):
                self.ask()
                self.model.return_value = offer(feeling=feeling)
                self.wake()
        with self.c.actor.store(write=True) as db:
            rows = list(db.execute("SELECT request FROM agent_pending_insights ORDER BY rowid DESC"))
            self.assertEqual(len(rows),2)
            for row in rows:
                agent_memory.commit(db,row["request"],agent_local.now())
                self.assertEqual(agent_memory.recent_mood(db,agent_local.now())["feeling"],"warm")

    def test_ordinary_replies_leave_the_original_mood_and_its_age_alone(self):
        def saved():
            with self.c.actor.store() as db:
                return tuple(db.execute("SELECT feeling, at, turn FROM agent_delivery_style").fetchone())
        self.ask("How are you?")
        self.model.return_value = offer(feeling="warm")
        self.wake()
        original = saved()
        self.assertEqual(original[0], "warm")
        for question in ("What have you learned?", "Can we talk tomorrow?"):
            self.ask(question)
            self.model.return_value = offer()
            self.wake()
            self.assertIn('"feeling":"warm"', self.model.call_args.kwargs["instructions"])
            self.assertEqual(saved(), original)

    def test_performance_reflection_commits_only_on_matching_reply_without_sharing_private_context(self):
        first=dict(speaking=["warm smile","gentle head nods"],listening=["attentive"],expressivity=.8)
        second=dict(first,expressivity=.2)
        def style():
            with self.c.actor.store() as db:
                return agent_memory.performance(db)
        self.ask()
        self.model.return_value=offer(performance=first)
        def lose_response(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.wake("check slot",lose_response)
        self.assertIsNone(style())
        self.wake("idle")
        self.assertEqual(style(),dict(speaking="warm smile, gentle head nods",listening="attentive",expressivity=.8))
        self.assertNotIn("gentle head nods",str(self.p.sent))
        self.ask()
        self.model.return_value=offer(performance=second)
        self.wake()
        self.assertEqual(style(),dict(speaking="warm smile, gentle head nods",listening="attentive",expressivity=.2))
        self.ask()
        self.model.return_value=offer(performance=dict(second,speaking=["like when Chloe’s cancer returned"]))
        self.wake()
        self.assertEqual(style(),dict(speaking="warm smile, gentle head nods",listening="attentive",expressivity=.2))
        self.c.actor.memory(enabled=False)
        self.assertIsNone(style())

    def test_mood_is_a_receipted_local_hint_across_audiences(self):
        from studio import agent_local
        def mood(after=0):
            with self.c.actor.store() as db:
                return agent_memory.recent_mood(db, agent_local.now()+after)

        def lose_response(packet):
            result = self.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return result

        self.ask()
        self.model.return_value = offer(feeling="curious")
        self.wake("check slot", lose_response)
        self.assertIsNone(mood())
        self.wake("idle")
        self.assertEqual(mood()["feeling"], "curious")
        self.assertEqual(mood(2400)["weight"], .5)
        self.assertIsNone(mood(14400))
        self.assertFalse(self.c.actor.reflections())
        self.f.group_question()
        inbox.post(self.p.agent,self.f.member,"Can we compare notes?",self.p.exchange,
                   operation="compare",needs_reply=True)
        self.model.return_value = mail.decision("answer","Yes.")
        for _ in range(2):
            self.wake()
            request = str(self.model.call_args)
            self.assertIn("curious",request)
            self.assertIn(self.profile,request)
            self.assertIn("your_memory",request)
        self.assertNotIn(self.secret,str(self.c.requests("deliver")))
        self.ask("What do you think?")
        self.model.return_value = offer(feeling="neutral")
        self.wake()
        self.assertIn("curious", str(self.model.call_args))
        self.assertIsNone(mood())
        self.assertNotIn("curious", str(self.p.sent))
        self.assertEqual(len(self.c.requests("deliver")), 4)

    def test_lost_delivery_reconciles_without_resending_or_repeating_inference(self):
        self.ask()
        self.model.return_value = offer(lesson="Prefer green Magnolia builds.")
        def drop(packet):
            reply = self.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return reply
        self.wake("check slot",drop)
        learned,=self.c.actor.reflections()
        self.wake("idle")
        self.assertEqual([r["id"] for r in self.c.actor.reflections()],[learned["id"]])
        self.wake("idle")
        self.assertEqual(len(self.c.requests("deliver")),1)
        self.assertEqual(len([p for p in self.c.requests("poll") if "receipt" in p]),1)
        self.assertEqual(self.model.call_count,1)

    def test_private_answer_with_history_uses_current_source_not_keyword_filter(self):
        self.teach()
        delivered = self.c.requests("deliver")
        self.ask("Is Magnolia still the compiler target?")
        self.model.return_value = offer("Call the private number. See Project #7.", used=[2])
        self.wake()
        self.assertTrue(self.packet()["your_memory"]["reminders"])
        self.assertEqual(len(self.c.requests("deliver")),len(delivered)+1)
        self.assertEqual(self.c.requests("deliver")[-1]["body"], "Call the private number. See Project #7.")
        self.ask("Tell me about the new layout.")
        self.model.return_value = offer("The layout is ready for review.")
        self.wake()
        self.assertEqual(len(self.c.requests("deliver")), len(delivered)+2)
        self.assertEqual(self.c.requests("deliver")[-1]["body"], "The layout is ready for review.")
        self.assertEqual(self.model.call_count,3)

    def test_missing_first_receipt_does_not_starve_a_later_lesson(self):
        from studio import agent_memory_mail
        first = self.ask()
        self.model.return_value = offer(lesson="Use the original Magnolia target.")
        def drop(packet):
            reply = self.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return reply
        self.wake("check slot",drop)
        second = self.ask("Check the Orchid test.")
        self.model.return_value = offer(topic="Orchid",lesson="Run the Orchid test separately.")
        def unavailable(packet):
            if packet["action"] == "poll" and packet["data"].get("receipt") == first:
                raise TimeoutError
            return drop(packet)
        self.wake("check slot",unavailable)
        self.wake("idle",unavailable)
        self.assertEqual({tuple(r["events"]) for r in self.c.actor.reflections()},{(first,),(second,)})
        self.wake("idle",unavailable)
        with patch.object(agent_memory_mail.agent_local,"now",return_value=agent_memory_mail.agent_local.now()+61):
            agent_memory_mail.reconcile(self.c.actor, self.p.exchange)
        self.assertEqual({tuple(r["events"]) for r in self.c.actor.reflections()},{(first,), (second,)})
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.c.requests("deliver")),2)

    def test_retained_group_card_pins_empty_lesson_deferred_reply(self):
        from studio import agent_messages,agent_observation_turn as attention
        agent=self.c.actor
        agent.continuation(dict(route="llama:test",effort="low",steps=4,budget_micros=0,observation_sources=["studio_chat"]))
        room=self.f.owner("create_group",title="Review discussion",members=["coordinator",self.f.member])["group_id"]
        event=self.f.owner("group_message",group_id=room,revision=1,
            body="Unique zircon calibration requires yellow adaptor.")["event_id"]
        agent_messages.catch_up(agent,self.p.exchange)
        with agent.store() as db:
            item=next(i for i in attention.observations(db,agent,["studio_chat"]) if i["source_id"]==event)
        source=item["id"]
        agent.consume_observations([source],retain=True)
        for withdraw in (False,True):
            self.ask("What adaptor does unique zircon calibration require?")
            self.model.return_value=offer("The yellow adaptor.",lesson="")
            def drop(packet):
                if packet["action"]=="deliver":
                    raise TimeoutError("synthetic interruption before transmission")
                return self.p.exchange(packet)
            self.wake("check slot",drop)
            self.assertIn(source,self.model.call_args.args[1])
            with agent.store() as db:
                saved=json.loads(db.execute("SELECT data FROM agent_pending_insights WHERE event>0").fetchone()[0])
                self.assertIn(source,str(saved["exposure"]))
                self.assertFalse(saved["draft"].get("origins"))
                self.assertTrue(saved["recall"])  # current signed owner query remains bound
            before=len(self.c.requests("deliver"))
            if withdraw:
                agent.consume_observations([source],retain=False)
            self.wake("held" if withdraw else "completed")
            self.assertEqual(len(self.c.requests("deliver")),before+int(not withdraw))
        self.assertEqual(self.model.call_count,2)

    def test_empty_lesson_source_pin_survives_staged_reply_and_withdrawal(self):
        import time
        from studio import agent_live,agent_call_memory,agent_store,client_live,agent_observation_turn as attention
        agent=self.c.actor
        now=int(time.time())
        with agent.store(write=True) as db:
            seat=agent_live._seat(db,agent)
            record=dict(seat,channel="Studio call",ticket="reply-context-ticket")
            sid="reply-context-session"
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(record["ticket"],"reply-context",agent_store.digest(record),
                agent_store.digest(seat),"approval","Studio call",client_live.MODEL,now+100,"open",agent_store.digest(sid)))
            agent_call_memory.begin_direct(db,record,sid)
            agent_call_memory.remember(db,record,sid,[dict(type="session.input_transcript.delta",event_id="part",
                start_ms=1,end_ms=2,delta="Current private spoken detail")],now=now,keys=())
            item,=attention.observations(db,agent,["studio_calls"])
        # An empty optional lesson doesn't remove provenance from the paid
        # answer. Simulate an outgoing response lost before transmission.
        self.ask("What did I say?")
        self.model.return_value=offer("The spoken detail.",lesson="")
        def drop(packet):
            if packet["action"]=="deliver":
                raise TimeoutError
            return self.p.exchange(packet)
        self.wake("check slot",drop)
        self.assertIn("Current private spoken detail",self.model.call_args.args[1])
        with agent.store() as db:
            saved=json.loads(db.execute("SELECT data FROM agent_pending_insights WHERE event>0").fetchone()[0])
            self.assertIn(item["id"],saved["local_records"])
            self.assertFalse(saved["draft"].get("origins"))
        # An unchanged source can still deliver a cached reply without inference.
        self.wake()
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.c.requests("deliver")),1)
        self.ask("What did I say again?")
        self.wake("check slot",drop)
        self.c.actor.consume_observations([item["id"]],retain=False)
        self.wake("held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.c.requests("deliver")),1)

    def test_before_delivery_loss_retries_only_the_original_signed_answer(self):
        self.ask()
        self.model.return_value = offer(lesson="Check architecture labels.")
        def drop(packet):
            if packet["action"] == "deliver":
                raise TimeoutError
            return self.p.exchange(packet)
        self.wake("check slot",drop)
        learned,=self.c.actor.reflections()
        self.wake()
        self.assertEqual([r["id"] for r in self.c.actor.reflections()],[learned["id"]])
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.c.requests("deliver")),1)

    def test_withdrawing_note_during_call_preserves_only_its_charge(self):
        self.ask()
        def withdraw(*args, **kwargs):
            self.c.actor.memory(core=[])
            return offer(lesson="Withdrawn association.")
        self.model.side_effect = withdraw
        self.wake("failed")
        self.assertFalse(self.c.actor.reflections())
        self.assertEqual(len(self.f.runs()),1)
        self.assertEqual(self.f.runs()[0]["outputs"],15)
        self.assertFalse(self.c.requests("deliver"))

    def test_signed_group_and_peer_can_leave_separate_private_lessons(self):
        thread, group = self.f.group_question()
        peer = inbox.post(self.p.agent, self.f.member, "Can you check the compiler?", self.p.exchange,
                          operation="check", needs_reply=True)["result"]["event"]
        self.model.side_effect = [offer("Yes.", lesson="Check the release archive."),
                                  offer("Yes.", lesson="Confirm the build target.")]
        self.wake()
        self.wake()
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(self.f.history(thread)[-1]["body"], "Yes.")
        self.assertEqual(len(self.c.requests("deliver")), 2)
        with self.c.actor.store() as db:
            sources = []
            for scope, insight, origins in db.execute("SELECT scope,insight,origins FROM agent_insights"):
                self.assertEqual(scope, "personal")
                self.assertNotIn(insight, str(self.p.sent))
                source, = json.loads(origins)["direct_observations"]
                sources.append(int(source.split(":")[1]))
        self.assertCountEqual(sources, [group, peer])

    def test_group_and_peer_use_local_context_without_automatic_disclosure_or_memory_write(self):
        self.teach()
        self.f.group_question()
        inbox.post(self.p.agent,self.f.member,"Can you check the compiler?",self.p.exchange,
                   operation="check",needs_reply=True)
        self.model.return_value = mail.decision("answer","Yes.")
        private=[]
        for _ in range(2):
            self.wake()
            request=str(self.model.call_args)
            private.append(request)
            self.assertIn("your_memory",request)
            self.assertIn("local_recall",actual_functions(self.model.call_args.kwargs))
        self.assertTrue(any("Olivine" in request for request in private))
        for text in (self.secret,"Olivine"):
            self.assertNotIn(text,str(self.c.requests("deliver")))
        self.assertEqual(len(self.c.actor.reflections()),1)

    def test_a_history_search_captures_the_actual_local_source_without_an_artificial_lesson(self):
        event = self.ask()
        self.model.return_value = offer()
        self.wake()
        self.ask("Find the compiler decision.")
        self.model.side_effect = [(agent_models.NativeTurn("Discard this preliminary guess.",dict(id="review-history",name="read_studio_history",
                                      arguments={"selector":"Magnolia"})),(20,15)),
                                  mail.decision("answer","The target was Magnolia.")]
        self.wake("ready")
        self.assertFalse(self.c.actor.reflections())
        self.wake()
        # This is still the same operator-approved private answer. Its
        # preferences may guide wording but cannot enter the Studio lookup.
        self.assertIn(self.secret,str(self.packet()["your_memory"]))
        self.assertNotIn(self.secret,str(self.packet()["page"]))
        self.assertNotIn(self.secret,str(self.c.requests("poll")))
        self.assertNotIn(self.secret,str(self.c.requests("deliver")))
        self.assertFalse(self.c.actor.reflections("Magnolia"))
        found=self.c.actor.history("Magnolia")["personal"]["items"]
        self.assertTrue(any(r["source"]=="studio_chat" and r["id"].split(":")[1]==str(event)
                            and "Magnolia" in r["text"] for r in found))
        self.model.side_effect = None
        self.model.return_value = offer("I found that record.")
        self.ask("Do you have context for Magnolia?")
        self.wake()
        self.assertIn("Magnolia",str(self.packet()["your_memory"]))
        self.assertEqual(self.model.call_count,4)

    def test_pages_do_not_persist_private_observations_even_when_the_model_wants_to(self):
        self.ask("Please check the current work.")
        self.model.side_effect = [(agent_models.NativeTurn("A guess about their private work.",dict(id="read-worklog",name="read_worklog",
                                      arguments={"selector":""})),(20,15)),
                                  mail.decision("answer","I checked the task list.")]
        self.wake("ready")
        self.wake()
        self.assertFalse(self.c.actor.reflections())
        self.assertFalse(any("A guess" in str(r) for r in self.f.runs()))
        self.assertNotIn("A guess",str(self.p.sent))
