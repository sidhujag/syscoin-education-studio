"""Agent-chosen, exact local consideration through the ordinary reference worker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions,reflection_fields

from studio import agent_cloud, agent_inference, agent_initiative, agent_iterative, agent_messages, agent_models
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_reference_events as fixture, test_peer_placement

ROUTE="llama:attention"
SECRET="Jasper observation 832 quartz was counted."


class Attention(TestCase):
    def setUp(self):
        self.f=fixture.LocalObservations()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
                                    observation_sources=["studio_chat"]))

    def wake(self,*,mail=False):
        path=self.agent.path
        class Fleet(agent_cloud.Fleet):
            def slot(_,name): return path
        return Fleet(None,None).tick(["worker"],peers={"worker":self.f.team.exchange},mail=mail)["worker"]

    def catch(self):
        return agent_messages.catch_up(self.agent,self.f.team.exchange)

    def choice(self,action,text="Look at my local context later.",**fields):
        return json.dumps(dict(action=action,text=text,next="keep",**fields)),(40,12)

    def qualified(self,key):
        from studio import agent_observation_turn as attention
        with self.agent.store() as db:
            scope=agent_messages._scope(db)
            raw,=db.execute("SELECT payload FROM arrival_observations WHERE workspace=? AND reference=? AND member=? AND event=?",(*scope,key)).fetchone()
        return attention.qualify("studio_chat",key,scope,json.loads(raw))

    def choices(self,kw):
        if kw.get("functions"):
            tool=next((t for t in kw["functions"] if t["name"] in ("work_tool","board_action")),None)
            return tool["parameters"]["properties"]["choice"]["enum"] if tool else []
        return kw["schema"]["properties"]["action"]["enum"]

    def model_answer(self,route,prompt,**kw):
        body=json.loads(prompt)
        fields=kw["schema"]["properties"] if not kw.get("functions") else {}
        self.assertEqual(route,ROUTE)
        if "local_observations" not in body:
            self.assertNotIn(SECRET,prompt)
            self.assertIn("local_attention",self.choices(kw))
            # Public initiative's schema and local ordinary Choice differ.
            if "title" in fields or "board_action" in actual_functions(kw):
                return json.dumps(dict(action="local_attention",title="",text="")),(30,8)
            return self.choice("local_attention")
        self.assertIsNone(kw["schema"])
        self.assertIn("manage_observations",actual_functions(kw))
        self.assertNotIn("prefer_next_model",actual_functions(kw))
        # The offline reference fixture has a signed local observation
        # stream, not a configured remote Studio origin or attendance action.
        self.assertEqual(body["methods"],{})
        with self.agent.store() as db:
            from studio import agent_observation_turn as attention, agent_studio_turn
            self.assertIsNone(agent_studio_turn.scope(db))
            scope=agent_messages._scope(db)
            retained={attention.qualify("studio_chat",key,scope,json.loads(raw))
                      for key,raw in db.execute("SELECT event,payload FROM arrival_observations WHERE workspace=? AND reference=? AND member=? AND payload IS NOT NULL",scope)
                      if key%2==0}
        return self.choice("answer","Local consideration complete.",consider=[
            dict(id=i["id"],retain=i["id"] in retained) for i in body["local_observations"]])

    def test_new_attention_is_offered_after_older_pages_were_deliberately_left_pending(self):
        from studio import agent_observation_turn as attention
        room=self.f.room()
        ids=[self.f.post(room,f"Pending observation {i}.") for i in range(275)]
        while self.catch()=="more":
            pass
        self.model.assert_not_called()
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        exposed=[]
        def defer(route,prompt,**kw):
            items=json.loads(prompt)["local_observations"]
            self.assertLessEqual(len(items),20)
            self.assertLessEqual(len(json.dumps(items,separators=(",",":"),ensure_ascii=False).encode()),8000)
            exposed.extend(item["id"] for item in items)
            return self.choice("answer","Local consideration complete.",consider=[])
        self.model.side_effect=defer
        for _ in range(14):
            self.assertEqual(attention.wake(self.agent),"ready")
            self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(exposed,[self.qualified(key) for key in ids])
        self.assertEqual(agent_messages.observations(self.agent)["pending"],275)
        self.assertEqual(attention.wake(self.agent),"idle")
        self.assertEqual(self.model.call_count,14)

    def test_active_team_worker_considers_durable_replay_and_respects_privacy(self):
        # Durable raw intake is independent of the model's consideration.
        room=self.f.room()
        ids=[self.f.post(room,f"{SECRET} {i}") for i in range(260)]
        while self.catch()=="more":
            pass
        self.assertEqual(agent_messages.observations(self.agent)["pending"],260)
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],ids[-1])
        self.model.assert_not_called()
        agent_initiative.volunteer(self.agent,operation="local-choice",objective=test_peer_placement.GOAL,
            focus="Review active work.",calls=2,transport=self.f.team.exchange)
        self.model.side_effect=self.model_answer
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],260)
        # A normal cold worker poll advances the same generated local goal;
        # no separate consideration scheduler or public message was introduced.
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],240)
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(agent_messages.observations(self.agent)["pending"],240)
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],ids[-1])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations").fetchone()[0],260)
            for item in ids[:20]:
                payload,pending=db.execute("SELECT payload,pending FROM arrival_observations WHERE event=?",(item,)).fetchone()
                self.assertEqual(pending,0)
                self.assertEqual(payload is not None,item%2==0)
            self.assertFalse(db.execute("SELECT 1 FROM agent_goal_loops WHERE offer LIKE ?",("%"+SECRET+"%",)).fetchone())
        self.assertFalse(any(SECRET in str(p) for p in self.f.team.sent if p["action"] in ("post","deliver","participation")))
        with TemporaryDirectory() as folder:
            archive=Path(folder)/"copy"
            self.agent.export(archive)
            self.assertNotIn(SECRET,archive.read_text())
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,2)

    def test_ordinary_choice_recovery_does_not_apply_until_checkpoint(self):
        ids=[self.f.dm(SECRET+f" {i}") for i in range(4)]
        self.assertEqual(self.catch(),"caught_up")
        self.model.side_effect=self.model_answer
        goal=self.agent.goal("My own new private objective")
        self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        # One attention goal created by the confirmed model's ordinary action.
        with self.agent.store() as db:
            attention,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        before=self.model.call_count
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Disk interrupted")):
            with self.assertRaises(RuntimeError):
                self.agent.run(goal=attention)
        self.assertEqual(self.model.call_count,before+1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],4)
        # An explicit concurrent local discard is not resurrected or copied.
        agent_messages.consume_observations(self.agent,[ids[0]],retain=False)
        self.assertEqual(Agent(self.agent.path).run(goal=attention)["state"],"completed")
        self.assertEqual(self.model.call_count,before+1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)
        with self.agent.store() as db:
            self.assertIsNone(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(ids[0],)).fetchone()[0])
        self.assertEqual(Agent(self.agent.path).run(goal=attention)["state"],"completed")
        self.assertEqual(self.model.call_count,before+1)

    def _defer_page(self,ids):
        def decide(route,prompt,**kw):
            packet=json.loads(prompt)
            if "local_observations" in packet:
                self.assertEqual([item["id"] for item in packet["local_observations"]],[self.qualified(key) for key in ids])
                return self.choice("answer","Local consideration complete.",consider=[])
            self.assertIn("local_attention",self.choices(kw))
            return self.choice("local_attention")
        self.model.side_effect=decide
        before=self.model.call_count
        ordinary=self.agent.goal("Independent ordinary objective")
        self.assertEqual(self.agent.run(goal=ordinary,steps=1)["state"],"ready")
        with self.agent.store() as db:
            goal,=db.execute("""SELECT g.id FROM goals g JOIN agent_goal_loops l ON g.id=l.goal
                WHERE json_extract(config,'$.local_attention')=1 AND g.state=?""",(agent_iterative.READY,)).fetchone()
        return goal,before

    def test_new_observations_behind_deferred_page_are_independently_eligible(self):
        # First page alone is considered and deliberately left pending.
        ids=[self.f.dm(f"Observation {i}.") for i in range(20)]
        self.assertEqual(self.catch(),"caught_up")
        attention,before=self._defer_page(ids)
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        self.assertEqual(self.model.call_count,before+2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],20)
        # A cold worker can consider later distinct pages without repeating
        # payment for the first unchanged page or deleting any deferred row.
        extra=[self.f.dm(f"New observation {i}.") for i in range(22)]
        self.assertEqual(self.catch(),"caught_up")
        self.agent=Agent(self.agent.path)
        attention,before=self._defer_page(extra[:20])
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        self.assertEqual(self.model.call_count,before+2)
        self.agent=Agent(self.agent.path)
        attention,before=self._defer_page(extra[20:])
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        self.assertEqual(self.model.call_count,before+2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],42)
        # No exact page has changed; another ordinary decision receives no
        # repeated attention action, even after a process restart.
        def answer(route,prompt,**kw):
            self.assertNotIn("local_attention",self.choices(kw))
            self.assertNotIn("local_observations",json.loads(prompt))
            return self.choice("answer","Ordinary objective completed.")
        self.model.side_effect=answer
        self.agent=Agent(self.agent.path)
        before=self.model.call_count
        ordinary=self.agent.goal("Different ordinary objective")
        self.assertEqual(self.agent.run(goal=ordinary)["state"],"completed")
        self.assertEqual(self.model.call_count,before+1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],42)
        self.assertEqual(agent_messages.consume_observations(self.agent,[ids[0]])["pending"],41)

    def test_selected_later_page_does_not_dispatch_changed_page(self):
        ids=[self.f.dm(f"Observation {i}.") for i in range(20)]
        self.catch()
        attention,_=self._defer_page(ids)
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        later=[self.f.dm(f"Later observation {i}.") for i in range(3)]
        self.catch()
        goal,before=self._defer_page(later)
        # An unrelated earlier deletion cannot substitute a different page.
        # The allocation keeps exactly the original selected later members;
        # _defer_page asserts those exact source IDs in the actual model input.
        agent_messages.consume_observations(self.agent,[ids[0]])
        self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"completed")
        self.assertEqual(self.model.call_count,before+2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],22)
        # Removing a selected member is a different case: do not pay for a
        # replacement page or disclose any modified subset on that allocation.
        more=[self.f.dm(f"Next observation {i}.") for i in range(3)]
        self.catch()
        goal,before=self._defer_page(more)
        agent_messages.consume_observations(self.agent,[more[0]])
        self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"help")
        self.assertEqual(self.model.call_count,before+1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],24)

    def test_later_page_cannot_disclose_after_original_placement_leaves(self):
        from studio import agent_arrival
        ids=[self.f.dm(f"Observation {i}.") for i in range(20)]
        self.catch()
        attention,_=self._defer_page(ids)
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        later=self.f.dm("A later observation.")
        self.catch()
        goal,before=self._defer_page([later])
        self.assertEqual(agent_arrival.call(self.agent,"leave",{},self.f.team.exchange)["state"],"left")
        self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,before+1)

    def test_unknown_later_page_remains_single_unresolved_allocation(self):
        ids=[self.f.dm(f"Observation {i}.") for i in range(20)]
        self.catch()
        attention,_=self._defer_page(ids)
        self.assertEqual(self.agent.run(goal=attention)["state"],"completed")
        later=self.f.dm("A later observation.")
        self.catch()
        goal,before=self._defer_page([later])
        self.model.side_effect=KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.agent.run(goal=goal)
        self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"unknown")
        self.assertEqual(self.model.call_count,before+2)
        self.f.dm("One more observation.")
        self.catch()
        def answer(route,prompt,**kw):
            self.assertNotIn("local_attention",self.choices(kw))
            return self.choice("answer","Ordinary private decision.")
        self.model.side_effect=answer
        ordinary=self.agent.goal("Independent objective after lost provider")
        self.assertEqual(self.agent.run(goal=ordinary)["state"],"completed")
        self.assertEqual(self.model.call_count,before+3)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],22)

    def test_changed_page_before_attention_dispatch_gets_no_paid_replacement(self):
        original=self.f.dm(SECRET)
        self.catch()
        self.model.side_effect=self.model_answer
        goal=self.agent.goal("Independent private work")
        self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        with self.agent.store() as db:
            old,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        agent_messages.consume_observations(self.agent,[original],retain=False)
        replacement=self.f.dm("A different observation.")
        self.catch()
        self.assertEqual(self.agent.run(goal=old)["state"],"help")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
        # The newer page can be chosen by another ordinary authorized
        # decision, never by reusing the older goal's receipt or authority.
        self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        with self.agent.store() as db:
            new,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1 AND goal!=?",(old,)).fetchone()
        self.assertEqual(self.agent.run(goal=new)["state"],"completed")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)

    def test_current_actionable_receipt_keeps_original_observations(self):
        room=self.f.room()
        for i in range(3): self.f.post(room,f"Earlier room photo note {i}")
        self.catch()
        self.assertEqual(agent_messages.observations(self.agent)["pending"],3)
        events=[self.f.dm(f"New private question {i}?") for i in range(4)]
        agent_messages.poll(self.agent,self.f.team.exchange,observe=True)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],7)
        agent_messages.poll(self.agent,self.f.team.exchange,observe=True)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],7)
        self.model.return_value=("Checked.",(20,5))
        for i in range(4):
            self.assertEqual(self.wake(mail=True),"completed")
            self.assertEqual(agent_messages.observations(self.agent)["pending"],6-i)
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(self.catch(),"caught_up")
        with self.agent.store() as db:
            for key in events:
                row=db.execute("SELECT pending,payload FROM arrival_observations WHERE event=?",(key,)).fetchone()
                self.assertEqual(row["pending"],0)
                self.assertIsNotNone(row["payload"])

    def test_no_inference_for_idle_observations_or_agent_decline(self):
        self.f.dm(SECRET)
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(self.wake(),"idle")
        self.model.assert_not_called()
        agent_initiative.volunteer(self.agent,operation="skip-attention",objective=test_peer_placement.GOAL,
            focus="Review active work.",calls=2,transport=self.f.team.exchange)
        self.model.return_value=(json.dumps(dict(action="skip",title="",text="")),(30,8))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
        self.assertEqual(self.model.call_count,1)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM goals").fetchone())

    def test_unknown_attention_receipt_has_no_disposition_or_automatic_retry(self):
        self.f.dm(SECRET)
        self.catch()
        self.model.side_effect=self.model_answer
        original=self.agent.goal("Independent private goal")
        self.assertEqual(self.agent.run(goal=original,steps=1)["state"],"ready")
        with self.agent.store() as db:
            attention,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        self.model.side_effect=KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.agent.run(goal=attention)
        self.assertEqual(Agent(self.agent.path).run(goal=attention)["state"],"unknown")
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
        self.assertEqual(self.model.call_count,2)

    def test_lost_signed_reply_receipt_considers_only_exact_original_once(self):
        from studio import agent_arrival_mail
        key=self.f.dm("Check this local question?")
        self.catch()
        self.model.return_value=("Checked.",(30,8))
        def lost(packet):
            result=self.f.team.exchange(packet)
            if packet["action"]=="deliver":
                raise OSError("Lost reply receipt")
            return result
        with self.assertRaises(OSError):
            agent_arrival_mail.run_one(self.agent,lost,automatic=True)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.wake(mail=True),"idle")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)
        with self.agent.store() as db:
            original,=db.execute("SELECT payload FROM arrival_observations WHERE event=?",(key,)).fetchone()
            self.assertIn("Check this local question",original)

    def test_mixed_withheld_rows_have_safe_deliberate_disposition(self):
        from studio import agent_observation_turn as attention
        ids=[self.f.dm("password: a"),self.f.dm("api key: b"),self.f.dm("Private address: 123 Cedar Road. Project #123 uses name@example.test.")]
        later=self.f.dm("Next message remains on Studio")
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],later)
        self.model.side_effect=self.model_answer
        original=self.agent.goal("Private work")
        self.assertEqual(self.agent.run(goal=original,steps=1)["state"],"ready")
        with self.agent.store() as db:
            local,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        def decide(route,prompt,**kw):
            page=json.loads(prompt)["local_observations"]
            self.assertEqual([{k:i[k] for k in ("id","withheld")} for i in page[:2]],
                             [dict(id=self.qualified(key),withheld=True) for key in ids[:2]])
            self.assertEqual(page[2]["text"],"Private address: 123 Cedar Road. Project #123 uses name@example.test.")
            self.assertEqual((page[2]["source"],page[2]["audience"]),("studio_chat","direct"))
            self.assertNotIn("password: a",prompt)
            self.assertNotIn("api key: b",prompt)
            return self.choice("answer","Local consideration complete.",consider=[
                dict(id=self.qualified(ids[0]),retain=False),dict(id=self.qualified(ids[1]),retain=True),
                dict(id=self.qualified(ids[2]),retain=True)])
        self.model.side_effect=decide
        self.assertEqual(self.agent.run(goal=local)["state"],"completed")
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(agent_messages.observations(self.agent)["acknowledged"],later)
        with self.agent.store() as db:
            self.assertIsNone(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(ids[0],)).fetchone()[0])
            self.assertIn("api key: b",db.execute("SELECT payload FROM arrival_observations WHERE event=?",(ids[1],)).fetchone()[0])
        oversized=dict(id=100,kind="message",thread="dm",sender="owner",name="Owner",title="Large",text="A"*9000)
        self.assertEqual(attention._body(oversized),dict(id=100,withheld=True))

    def test_new_event_independent_idle_wake_and_private_lesson(self):
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        self.agent.memory(enabled=True,profile="I learn from attributable observations.")
        key=self.f.dm("When testing the Atlas artifact use its checksum, not the version.")
        # Catch-up and local wake do not require automatic replies or a board decision.
        self.assertEqual(self.wake(),"ready")  # No board approval or model dispatch.
        self.model.assert_not_called()
        def reflect(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["id"] for item in packet["local_observations"]],[self.qualified(key)])
            self.assertIn("remember_reflection",actual_functions(kw))
            reflection=dict(topic="Atlas artifact",insight="Compare the checksum when verifying Atlas artifacts.",
                            summary="Verify Atlas checksum.",importance="normal",feeling="")
            return self.choice("answer","Local consideration complete.",consider=[dict(id=self.qualified(key),retain=True)],
                                reflection=reflection)
        self.model.side_effect=reflect
        self.agent=Agent(self.agent.path)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)
        reflections=self.agent.reflections("Atlas artifact")
        self.assertEqual(len(reflections),1)
        self.assertEqual(reflections[0]["insight"],"Compare the checksum when verifying Atlas artifacts.")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,1)
        # Portable exports omit the private lesson and actual observation.
        with TemporaryDirectory() as folder:
            archive=Path(folder)/"export"
            self.agent.export(archive)
            self.assertNotIn("Atlas artifact",archive.read_text())
            self.assertNotIn("checksum",archive.read_text())
        # Local deletion removes the source and excludes the derived lesson.
        agent_messages.consume_observations(self.agent,[key],retain=False)
        self.assertEqual(self.agent.reflections("Atlas artifact"),[])
        self.assertEqual(self.wake(),"idle")

    def test_retained_native_callback_and_authored_display_share_canonical_relevance(self):
        from studio import agent_chat as chat, agent_observation_turn as attention, agent_recall
        receiver=chat.Client(self.agent,self.f.team.exchange)
        responder=chat.Client(self.f.team.agent,self.f.team.exchange)
        self.agent.memory(enabled=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat","studio_callbacks"],observation_wake=False))
        room=receiver.create("Canonical native evidence",operation="canonical-room")["group_id"]
        contact,=receiver.contacts(ids=["coordinator"])["items"]
        invited=receiver.invite(receiver.get(room),contact,operation="canonical-invite")
        offer=next(c for c in responder.invitations()["items"] if c["id"]==invited["invitation"])
        responder.accept(offer,operation="canonical-accept")
        card=dict(title="Build overview",text="Routine display.",
                  data={"thermometer":{"reading":318,"unit":"kelvin"}},
                  receiver=self.f.actor,expires=self.f.team.now+3600,
                  actions=[dict(id="status",label="Send status",inputSchema=dict(type="object",
                      properties={"status":dict(type="string",title="Status",maxLength=80)},
                      required=["status"],additionalProperties=False))])
        key=receiver.interactive(receiver.get(room),card,operation="canonical-card")["event_id"]
        responder.respond(responder.card(key),"status",dict(status="Artifact Atlas checked"),
                          operation="canonical-response")
        for i in range(18):
            self.f.dm(f"Unrelated weather bulletin {i}.")
        while self.catch()=="more":
            pass
        with self.agent.store() as db:
            callback,=attention.observations(db,self.agent,["studio_callbacks"],query="Artifact Atlas")
            own,=attention.observations(db,self.agent,["studio_chat"],query="thermometer")
            self.assertEqual((own["source_id"],own["body"]["direction"],own["pending"]),
                             (key,"outgoing",False))
            self.assertEqual(own["body"]["card_data"],card["data"])
        # The initial native signed callback is already usable in an ordinary
        # approved turn, even without an independent attention decision.
        ident=callback["id"]
        self.assertTrue(callback["pending"])
        with self.agent.store() as db:
            original_pin=agent_recall.record_pin(db,ident,self.agent)
        self.assertTrue(original_pin)
        def pending_answer(route,prompt,**kw):
            packet=json.loads(prompt)["your_memory"]
            cards=[c for c in packet["reminders"] if c.get("source_id")==ident]
            self.assertEqual(len(cards),1,cards)
            item=cards[0]
            self.assertEqual((item["source_kind"],item["direction"],item["pending"]),
                             ("studio_callbacks","observed",True))
            self.assertIn("Artifact Atlas checked",item["thought"])
            self.assertNotIn(ident,[r["id"] for r in packet.get("recent_observations",[])])
            self.assertNotIn("Unrelated weather",str(packet["reminders"]))
            draft=dict(topic="",insight="",summary="",importance="normal",
                       feeling="",performance=None,replaces=0,used=[])
            props=reflection_fields(kw)
            return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in props})),(40,12)
        self.model.side_effect=pending_answer
        goal=self.agent.goal("Artifact Atlas",text="Recall the earlier source if useful.",operation="canonical-pending")
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE)["state"],"completed")
        self.assertTrue(self.agent.open_observations([ident])["items"][0]["pending"])
        self.agent.consume_observations([ident],retain=True)
        for i in range(18,36):
            self.f.dm(f"Unrelated weather bulletin {i}.")
        while self.catch()=="more":
            pass
        self.assertEqual(self.model.call_count,1)
        with self.agent.store() as db:
            self.assertEqual(agent_recall.record_pin(db,ident,self.agent),original_pin)
        cases=(("status",callback,"Artifact Atlas checked"),("Artifact Atlas",callback,"Artifact Atlas checked"),
               ("thermometer",own,"318"),("kelvin",own,"318"),("318",own,"318"))
        for i,(query,expected,value) in enumerate(cases):
            with self.subTest(query=query):
                with self.agent.store() as db:
                    page,_=agent_recall.capture_page(db,self.agent,dict(query=query,cursor="",open=[]))
                    self.assertIn(expected["id"],[row["id"] for row in page["items"]])
                    ranked=attention.retained_observations(db,self.agent,[expected["source"]],query)
                    self.assertIn(expected["id"],[row["id"] for row in ranked])
                def answer(route,prompt,**kw):
                    packet=json.loads(prompt)
                    cards=packet["your_memory"]["reminders"]
                    item=next(c for c in cards if c.get("source_id")==expected["id"])
                    self.assertEqual(item["source_kind"],expected["source"])
                    self.assertFalse(item["pending"])
                    self.assertIn(value,item["thought"])
                    self.assertNotIn("Unrelated weather",str(cards))
                    draft=dict(topic="",insight="",summary="",importance="normal",
                               feeling="",performance=None,replaces=0,used=[])
                    props=reflection_fields(kw)
                    return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in props})),(40,12)
                self.model.side_effect=answer
                fresh=Agent(self.agent.path)
                goal=fresh.goal(query,text="Recall the earlier source if useful.",operation=f"canonical-query-{i}")
                self.assertEqual(fresh.run(goal=goal,route=ROUTE)["state"],"completed")
        self.assertEqual(self.model.call_count,6)

    def test_typed_callback_private_awareness_and_unauthorized_other_placement(self):
        from studio import agent_chat as chat,agent_arrival,agent_observation_turn as attention
        receiver=chat.Client(self.agent,self.f.team.exchange)
        responder=chat.Client(self.f.team.agent,self.f.team.exchange)
        room=receiver.create("Build evidence",operation="room")["group_id"]
        contact=next(c for c in receiver.contacts()["items"] if c["id"]=="coordinator")
        invite=receiver.invite(receiver.get(room),contact,operation="join")
        offer=next(c for c in responder.invitations()["items"] if c["id"]==invite["invitation"])
        responder.accept(offer,operation="join-accept")
        card=dict(title="Build readiness",text="Supply routine test status.",data={},
                  receiver=self.f.actor,expires=self.f.team.now+3600,
                  actions=[dict(id="status",label="Send status",inputSchema=dict(type="object",
                      properties={"status":dict(type="string",title="Status",maxLength=80)},
                      required=["status"],additionalProperties=False))])
        for i in range(260):
            self.f.dm(f"Earlier pending chat {i}.")
        key=receiver.interactive(receiver.get(room),card,operation="status-card")["event_id"]
        result=responder.respond(responder.card(key),"status",dict(status="Artifact Atlas checked"),operation="result")
        while self.catch()=="more":
            pass
        with self.agent.store() as db:
            scope=agent_messages._scope(db)
            signed=[json.loads(row["payload"]) for row in db.execute(
                "SELECT payload FROM arrival_observations WHERE workspace=? AND reference=? AND member=? AND json_extract(payload,'$.coordination.type')='card.response'",
                scope)]

        self.assertEqual(len(signed),1)
        event=signed[0]
        self.assertEqual(attention._body(event),dict(id=event["id"],withheld=True))
        self.assertEqual(attention._body(event,"studio_callbacks")["coordination"]["facts"]["values"],
                         {"status":"Artifact Atlas checked"})
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_callbacks"],observation_wake=True))
        self.assertEqual(self.wake(),"ready")
        def decide(route,prompt,**kw):
            packet=json.loads(prompt)
            row,=packet["local_observations"]
            self.assertEqual(row["coordination"]["facts"],dict(button="status",values={"status":"Artifact Atlas checked"}))
            return self.choice("answer","Local consideration complete.",consider=[dict(id=row["id"],retain=True)])
        self.model.side_effect=decide
        self.agent=Agent(self.agent.path)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,1)
        # The sender never receives its own private callback in its feed,
        # and another placement cannot acquire the author-bound event.
        self.assertFalse(any(o.get("coordination",{}).get("type")=="card.response" for page in
            [agent_messages.events(self.f.team.agent,self.f.team.exchange,after=0)] for o in page["events"]))
        self.assertFalse(any(packet["action"] in ("deliver","post") and "Artifact Atlas checked" in str(packet)
                             for packet in self.f.team.sent))
        # Private callback wording stays visible to this signed author only.
        private=dict(event,coordination=dict(event["coordination"],facts=dict(button="status",values={"status":"Project #123 uses name@example.test."})))
        self.assertEqual(attention._body(private,"studio_callbacks")["coordination"]["facts"]["values"], {"status":"Project #123 uses name@example.test."})
        # An explicit credential assignment remains a marker, not a model input.
        unsafe=dict(event,coordination=dict(event["coordination"],facts=dict(button="status",values={"status":"password: S3cret"})))
        self.assertEqual(attention._body(unsafe,"studio_callbacks"),dict(id=event["id"],withheld=True))

    def test_wake_approval_does_not_widen_on_legacy_or_revoked_grant(self):
        key=self.f.dm("One event exists.")
        self.catch()
        self.assertEqual(self.wake(),"idle")
        self.model.assert_not_called()
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(self.wake(),"ready")
        self.agent.continuation(False)
        self.assertEqual(self.wake(),"idle")
        self.model.assert_not_called()


    def test_attention_lane_not_starved_by_busy_shared_board(self):
        from studio import agent_anam_provision,agent_peer_work,agent_placement
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        self.f.dm("A new local observation.")
        self.catch()
        names=[]
        def lane(name):
            def run(*args,**kwargs):
                names.append(name)
                return "ready"
            return run
        with patch.object(agent_anam_provision,"coordinator",return_value="idle"), \
             patch.object(agent_peer_work,"advance",side_effect=lane("peer")), \
             patch.object(agent_placement,"idle",side_effect=lane("placement")), \
             patch.object(agent_initiative,"idle",side_effect=lane("initiative")):
            for _ in range(4):
                with self.agent.store() as db:
                    cursor=agent_cloud._cursor(db)
                self.assertEqual(agent_cloud._studio_turn(self.agent,cursor,self.f.team.exchange,None),"ready")
        self.assertEqual(names,["peer","placement","initiative"])
        self.model.assert_not_called()
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()[0],1)

    def paid_attention(self, *, goal_budget, grant_budget=100000):
        import os
        route="openai:attention-budget-test"
        self.enterContext(patch.dict(os.environ,{"ATTENTION_MODEL_KEY":"synthetic-attention-provider-key"}))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=30,payer="own",
                key_env="ATTENTION_MODEL_KEY",budget_micros=grant_budget,input_rate=1000,output_rate=1000,
                efforts=["low"])
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=goal_budget,
            observation_sources=["studio_chat"],observation_wake=True))

    def test_unfunded_full_page_splits_without_call_or_repeating_deferred_items(self):
        from studio import agent_observation_turn as attention
        self.paid_attention(goal_budget=6000)
        ids=[self.f.dm(f"Observation {i}: "+("sample text. "*15)) for i in range(15)]
        ids.append(self.f.dm("Short later observation."))
        self.catch()
        exposed=[]
        def defer(route,prompt,**kw):
            exposed.extend(i["id"] for i in json.loads(prompt)["local_observations"])
            return self.choice("answer","Local consideration complete.",consider=[])
        self.model.side_effect=defer
        self.assertEqual(attention.wake(self.agent),"ready")
        first=Agent(self.agent.path).run()
        self.assertEqual(first["state"],"help")
        self.assertEqual(first["reason"],attention.BUDGET_REASON)
        self.model.assert_not_called()
        # The same approval and receipt-bound items persist across cold
        # workers. Unspent too-large pages are divided, then never offered
        # again unchanged; explicitly deferred items are not silently deleted.
        for _ in range(2*len(ids)):
            self.agent=Agent(self.agent.path)
            if attention.wake(self.agent)=="idle":
                break
            before=self.model.call_count
            result=self.agent.run()
            self.assertIn(result["state"],("help","completed"))
            self.assertEqual(self.model.call_count-before,int(result["state"]=="completed"))
        else:
            self.fail("The bounded observation pages never drained.")
        self.assertEqual(exposed,[self.qualified(key) for key in ids])
        self.assertEqual(self.agent.observations()["pending"],len(ids))
        with self.agent.store() as db:
            calls=list(db.execute("SELECT reserve,route FROM agent_model_runs"))
            self.assertEqual(len(calls),self.model.call_count)
            self.assertTrue(all(cost<=6000 and route=="openai:attention-budget-test" for cost,route in calls))
            self.assertFalse(agent_inference.receipt(db,self.agent.actor,first["request_id"]))
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_split_pages_do_not_pay_again_for_unchanged_deferred_items_after_retention(self):
        from studio import agent_observation_turn as attention
        self.paid_attention(goal_budget=6000)
        ids=[self.f.dm(f"Observation {i}: "+("sample text. "*15)) for i in range(15)]
        ids.append(self.f.dm("Short later observation."))
        self.catch()
        exposed=[]
        pending=set(self.qualified(key) for key in ids)
        def partial(route,prompt,**kw):
            page=json.loads(prompt)["local_observations"]
            exposed.extend(i["id"] for i in page)
            # Leave earlier inputs pending and retain only the last item.
            # This changes the natural page composition on every checkpoint.
            retain=[dict(id=page[-1]["id"],retain=True)] if len(page)>1 else []
            pending.difference_update(entry["id"] for entry in retain)
            return self.choice("answer","Local consideration complete.",consider=retain)
        self.model.side_effect=partial
        for iteration in range(2*len(ids)):
            self.agent=Agent(self.agent.path)
            if attention.wake(self.agent)=="idle":
                break
            before=self.model.call_count
            result=self.agent.run()
            self.assertIn(result["state"],("help","completed"))
            self.assertEqual(self.model.call_count-before,int(result["state"]=="completed"))
        else:
            self.fail("Partially retained pages kept repacking already considered inputs.")
        self.assertEqual(exposed,[self.qualified(key) for key in ids])
        self.assertEqual(self.agent.observations()["pending"],len(pending))
        self.assertTrue(pending)
        with self.agent.store() as db:
            calls=list(db.execute("SELECT reserve FROM agent_model_runs"))
            self.assertEqual(len(calls),self.model.call_count)
            self.assertTrue(all(value<=6000 for value, in calls))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_attention_considered").fetchone()[0],len(ids))
        # A cold wake after an appended observation reads only the genuinely
        # new pin, never the old unchanged deferred rows.
        fresh=self.f.dm("Brand-new small observation.")
        self.catch()
        self.agent=Agent(self.agent.path)
        before=self.model.call_count
        self.assertEqual(attention.wake(self.agent),"ready")
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(exposed[-1],self.qualified(fresh))
        self.assertEqual(self.model.call_count,before+1)
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_paid_failure_remains_fenced_after_original_page_is_repacked(self):
        self.paid_failure_repack((40,12))

    def test_zero_tokens_without_actual_cost_remain_conservatively_fenced(self):
        self.paid_failure_repack((0,0))

    def paid_failure_repack(self,counts):
        from studio import agent_observation_turn as attention
        self.paid_attention(goal_budget=100000)
        first,second=[self.f.dm(f"Original {i}.") for i in range(2)]
        self.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        # A genuine unoffered native operation with confirmed usage is a
        # paid failure; arbitrary natural prose is no longer malformed JSON.
        self.model.return_value=(agent_models.NativeTurn("",dict(id="invalid-call",name="unoffered_action",arguments={})),counts)
        failed=self.agent.run()
        self.assertEqual(failed["state"],"failed")
        with self.agent.store() as db:
            cost,estimate,reserve=db.execute("""SELECT cost,estimate,reserve FROM agent_model_runs
                WHERE actor=? AND request_id=?""",(self.agent.actor,failed["request_id"])).fetchone()
            self.assertIsNone(cost)
            self.assertEqual(estimate,sum(counts))
            self.assertGreater(reserve,0)
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.agent.observations()["pending"],2)
        self.assertEqual(attention.wake(self.agent),"idle")
        later=self.f.dm("New original-independent observation.")
        self.catch()
        self.agent=Agent(self.agent.path)
        seen=[]
        def answer(route,prompt,**kw):
            seen.extend(i["id"] for i in json.loads(prompt)["local_observations"])
            return self.choice("answer","Local consideration complete.",consider=[])
        self.model.side_effect=answer
        self.assertEqual(attention.wake(self.agent),"ready")
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(seen,[self.qualified(later)])
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(attention.wake(self.agent),"idle")
        self.assertEqual(self.agent.observations()["pending"],3)

    def test_explicit_zero_charge_is_not_a_paid_failure_fence(self):
        from studio import agent_observation_turn as attention, model
        self.paid_attention(goal_budget=100000)
        first=self.f.dm("Original observation.")
        self.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        self.model.side_effect=model.StepError("Refused before charging",unspent=True)
        failed=self.agent.run()
        self.assertEqual(failed["state"],"failed")
        with self.agent.store() as db:
            cost,reserve=db.execute("SELECT cost,reserve FROM agent_model_runs WHERE request_id=?",
                                    (failed["request_id"],)).fetchone()
            self.assertEqual(cost,0)
            self.assertGreater(reserve,0)
        self.assertEqual(attention.wake(self.agent),"idle")
        later=self.f.dm("New observation.")
        self.catch()
        seen=[]
        def answer(route,prompt,**kw):
            seen.extend(i["id"] for i in json.loads(prompt)["local_observations"])
            return self.choice("answer","Local consideration complete.",consider=[])
        self.model.side_effect=answer
        self.assertEqual(attention.wake(self.agent),"ready")
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(seen,[self.qualified(first),self.qualified(later)])

    def test_changed_split_child_never_reserves_or_dispatches_replacement(self):
        from studio import agent_observation_turn as attention
        self.paid_attention(goal_budget=6000)
        ids=[self.f.dm(f"Observation {i}: "+("sample text. "*15)) for i in range(12)]
        self.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        first=self.agent.run()
        self.assertEqual(first["state"],"help")
        self.assertEqual(first["reason"],attention.BUDGET_REASON)
        self.assertEqual(attention.wake(self.agent),"ready")
        # A child of the proven oversized allocation is now exclusively
        # selected, before any inference reservation. Change its first item.
        agent_messages.consume_observations(self.agent,[ids[0]],retain=False)
        self.agent=Agent(self.agent.path)
        changed=self.agent.run()
        self.assertEqual(changed["state"],"help")
        self.assertNotEqual(changed["reason"],attention.BUDGET_REASON)
        self.model.assert_not_called()
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        remaining=[]
        def defer(route,prompt,**kw):
            remaining.extend(i["id"] for i in json.loads(prompt)["local_observations"])
            return self.choice("answer","Local consideration complete.",consider=[])
        self.model.side_effect=defer
        for _ in range(2*len(ids)):
            self.agent=Agent(self.agent.path)
            if attention.wake(self.agent)=="idle":
                break
            self.assertIn(self.agent.run()["state"],("help","completed"))
        else:
            self.fail("Changed page did not recover into independent bounded consideration.")
        self.assertEqual(remaining,[self.qualified(key) for key in ids[1:]])
        self.assertEqual(self.agent.observations()["pending"],len(ids)-1)

    def test_indivisible_unfunded_item_does_not_block_short_later_observation(self):
        from studio import agent_observation_turn as attention
        # Here the provider's absolute rolling ceiling, not the goal's
        # standing allocation, cannot buy the original large request.
        self.paid_attention(goal_budget=100000,grant_budget=4700)
        # The earlier ASCII observation now fits individually after
        # eliminating duplicate capability/ID bytes. Keep the original
        # ceiling and test a real valid indivisible longer UTF-8 source.
        long_body="詳細な観測。"*180  # 1080 characters, 3240 UTF-8 bytes
        large=self.f.dm(long_body)
        small=self.f.dm("Small later note.")
        self.catch()
        seen=[]
        def retain(route,prompt,**kw):
            page=json.loads(prompt)["local_observations"]
            seen.extend(i["id"] for i in page)
            return self.choice("answer","Local consideration complete.",consider=[
                dict(id=i["id"],retain=True) for i in page])
        self.model.side_effect=retain
        for expected in ("help","help","completed"):
            self.assertEqual(attention.wake(self.agent),"ready")
            result=Agent(self.agent.path).run()
            self.assertEqual(result["state"],expected)
        self.model.assert_called_once()
        self.assertEqual(seen,[self.qualified(small)])
        self.assertEqual([item["id"] for item in self.agent.observations()["items"]],[self.qualified(large)])
        self.assertEqual(attention.wake(self.agent),"idle")
        self.model.assert_called_once()

    def test_wake_stays_idle_after_exhausted_daily_calls(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=1,payer="own")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        self.f.dm("First event.")
        self.catch()
        self.model.side_effect=self.model_answer
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        self.f.dm("Second event.")
        self.catch()
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops").fetchone()[0],1)
