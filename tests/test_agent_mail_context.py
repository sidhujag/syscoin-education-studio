"""Personal owner replies over real signed exchanges and simulated provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_cloud, agent_inference as ai
from studio import agent_models, agent_worker, cloud_usage, org_store
from studio.agent import Agent
from studio.agent_peers import Client
from tests.borrowed_fixture import setup_fixture
from tests import live_source_fixture
from tests import test_agent_worker_mail as workspace
from tests.test_peer_records import need
from tests.native_pg_fixture import reopen_workspace
from tests.native_work_fixture import NativeMemoryFixture,actual_functions


def decision(action, text=""):
    return json.dumps(dict(action=action,text=text)), (12,5)


class Context(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,workspace.IndependentMail())
        f.place()
        f.private_model()
        self.p = f.p
        self.actor = f.a
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))

    def wake(self, *, send=None, cold=False, tools=True):
        f = self.f
        if cold:
            self.f.activity.drain()
            self.p.now += 5
            previous=self.p.path
            self.p.path=self.p.service.swarm.db_path=reopen_workspace(self,previous)
            if hasattr(self.p.service,"pool"):
                self.p.service.pool=self.p.path.pool
            previous.pool.close()
            f.fleet = agent_cloud.Fleet(f.fleet.directory,f.fleet._key)
            self.actor = f.a = Agent(f.fleet.slot("agent"))
        return f.fleet.tick(["agent"],peers={"agent":send or self.p.exchange},
                            mail_tools=tools,mail=not tools)["agent"]

    def requests(self, action):
        return [r["data"] for r in self.p.sent if r["action"]==action]

    def task(self):
        client = Client(self.p.agent,self.p.exchange)
        return client.publish(need(),grant=client.sync()["grant"],operation="release")["id"]

    def native_question(self):
        from studio import agent_chat
        author=agent_chat.Client(self.p.agent,self.p.exchange)
        agent_arrival.call(self.actor,"status",{},self.p.exchange)
        client=agent_chat.Client(self.actor,self.p.exchange)
        room=author.create("Release dashboard",operation="dashboard-room")["group_id"]
        contact=next(c for c in author.contacts()["items"] if c["id"]==client.member)
        invite=author.invite(author.get(room),contact,operation="dashboard-invite")
        invitation=next(x for x in client.invitations()["items"] if x["id"]==invite["invitation"])
        client.accept(invitation,operation="dashboard-join")
        event=author.post(author.get(room),"Report the current build status.",operation="dashboard-question",
                          mentions=[client.member])["event_id"]
        return room,event,author,client

    def test_model_deliberately_authors_native_card_and_retains_exact_own_data(self):
        from studio import agent_messages,agent_recall
        room,event,author,client=self.native_question()
        card={"title":"Current builds","text":"Three checks passed.",
              "data":{"status":{"columns":["Item","State"],"rows":[["Build","Ready"]]},
                      "trend":[1,2,3,4],"items":[{"title":"Test","summary":"Passed"}]}}
        self.model.return_value=decision("answer_card",json.dumps(card))
        self.assertEqual(self.f.wake(decide=True),"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertIn("reply_card",actual_functions(self.model.call_args.kwargs))
        payload,=self.requests("deliver")
        self.assertEqual(payload["attachment"],card)
        self.assertEqual(payload["event"],event)
        self.assertNotIn("delivery",payload)
        answer=self.f.history(f"group:{room}")[-1]
        reply=answer["id"]
        self.assertEqual(answer["reply_to"],event)
        shown=author.card(reply)
        self.assertEqual(shown["data"],card["data"])
        self.assertFalse(shown["can_respond"])
        own,=[r for r in self.actor.history("Current builds")["personal"]["items"] if r["source"]=="studio_chat" and card["title"] in r["text"]]
        self.assertEqual((own["direction"],own["audience"]),("outgoing","group"))
        full,=self.actor.open_observations([own["id"]])["items"]
        self.assertEqual(full["card_data"],card["data"])
        self.assertEqual(full["text"],card["text"])
        with self.actor.store() as db:
            pin=agent_recall.record_pin(db,own["id"],self.actor)
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        self.assertEqual(self.actor.open_observations([own["id"]])["items"],[full])
        with self.actor.store() as db:
            self.assertEqual(agent_recall.record_pin(db,own["id"],self.actor),pin)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!='' OR proposed LIKE '%Current builds%'").fetchone())
        self.assertEqual(self.f.wake(decide=True),"idle")
        self.assertEqual(self.model.call_count,1)

    def test_native_card_lost_ack_recovers_same_observation_and_discard(self):
        from studio import agent_messages
        from studio.agent_store import digest
        room,event,author,client=self.native_question()
        card={"title":"Exact dashboard","text":"One check passed.","data":{"passed":1}}
        self.model.return_value=decision("answer_card",json.dumps(card))
        def lost(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.assertEqual(self.f.wake(decide=True,send=lost),"check slot")
        payload,=self.requests("deliver")
        self.assertEqual(self.wake(cold=True,tools=False),"idle")
        self.assertEqual(self.model.call_count,1)
        observations=self.actor.history("Exact dashboard")["personal"]["items"]
        own,=[r for r in observations if r["source"]=="studio_chat" and card["title"] in r["text"]]
        self.assertEqual(own["direction"],"outgoing")
        self.actor.consume_observations([own["id"]],retain=False)
        for field in ("delivered","receipt"):
            recovered=agent_arrival.call(self.actor,"poll",{field:event,"checksum":digest(payload)},self.p.exchange)["result"]
            self.assertEqual(recovered["observation"]["card_content"],card)
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        self.assertEqual(self.actor.open_observations([own["id"]])["items"],[])
        self.assertEqual(len(self.requests("deliver")),1)
        self.assertEqual(self.model.call_count,1)

    def test_native_card_authoring_needs_current_group_and_valid_data(self):
        room,event,author,client=self.native_question()
        def choose(route,prompt,**kwargs):
            self.assertIn("reply_card",actual_functions(kwargs))
            # Changing the actual grant after a model decision cannot silently
            # turn the old audience into an authorized card destination.
            self.p.share(False)
            return decision("answer_card",json.dumps({"title":"Status","text":"Ready","data":[1,2,3,4]}))
        self.model.side_effect=choose
        self.assertIn(self.f.wake(decide=True),("held","check slot"))
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(event,)).fetchone())
        msg,=mail.poll(self.actor,self.p.exchange)["result"]["messages"]
        self.assertNotIn("reply_card",msg)
        self.assertTrue(msg["conversation_only"])
        # A private DM does not inherit card publication authority.
        self.f.owner(body="Could you answer privately?")
        self.model.side_effect=None
        self.model.return_value=decision("answer","Ready.")
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn("reply_card",actual_functions(self.model.call_args.kwargs))

    def test_owner_dm_model_can_choose_native_response_form_and_receive_exact_callback(self):
        from studio import cloud_briefing,org_apps,org_app_chat,agent_messages
        self.actor.memory(enabled=True,profile="Prefer useful direct interaction.")
        event=self.f.owner(body="Ask me which build to review.")["event_id"]
        schema=dict(type="object",properties=dict(build=dict(type="string",enum=["A","B"])),
                    required=["build"],additionalProperties=False)
        card=dict(title="Select build",text="Which build should I review?",data={},
                  actions=[dict(id="choose",label="Choose build",inputSchema=schema)])
        self.model.return_value=decision("answer_card",json.dumps(card))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        payload,=self.requests("deliver")
        self.assertEqual(payload["event"],event)
        self.assertEqual(payload["attachment"],card)
        self.assertNotIn("delivery",payload)
        with self.p.db() as db:
            page,_,_=cloud_briefing.owner_history(db,self.p.now,"dm:"+self.f.member,None,apps=org_apps.Hub(owner="owner@example.org"))
            shown=page["items"][-1]["app_card"]
            self.assertTrue(shown["can_respond"])
            self.assertEqual(shown["actions"],card["actions"])
            org_app_chat.dispatch(db,self.p.now,None,"owner",dict(action="respond",event=shown["event"],stamp=shown["stamp"],
                                  button="choose",values=dict(build="B"),request_id="owner_response_001"))
        own,=[r for r in self.actor.history(card["title"])["personal"]["items"] if card["title"] in r["text"] and r["source"]=="studio_chat"]
        full,=self.actor.open_observations([own["id"]])["items"]
        self.assertEqual(full["card_actions"],card["actions"])
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        self.assertEqual(self.actor.open_observations([own["id"]])["items"],[full])
        callbacks=[r for r in self.actor.observations()["items"] if r["source"]=="studio_callbacks"]
        self.assertEqual(len(callbacks),1)
        self.assertEqual(callbacks[0]["coordination"]["facts"],dict(button="choose",values=dict(build="B")))
        self.assertEqual(self.model.call_count,1)

    def test_owner_dm_model_card_with_natural_memory_renders_existing_owner_history(self):
        from studio import cloud_briefing,org_apps,agent_messages,agent_recall
        self.actor.memory(enabled=True,profile="Prefer useful visual summaries.")
        event=self.f.owner(body="Show the current build checks.")["event_id"]
        card={"title":"Private build check","text":"Three tests passed.",
              "data":{"columns":["Check","Status"],"rows":[["Tests","Passed"]]}}
        self.model.return_value=decision("answer_card",json.dumps(card))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertIn("reply_card",actual_functions(self.model.call_args.kwargs))
        self.assertIn("private owner reply",next(t["description"] for t in self.model.call_args.kwargs["functions"] if t["name"]=="reply_card"))
        payload,=self.requests("deliver")
        self.assertEqual(payload["event"],event)
        self.assertEqual(payload["attachment"],card)
        self.assertIn("recall",payload)
        self.assertNotIn("delivery",payload)
        hub=org_apps.Hub(owner="owner@example.org")
        with self.p.db() as db:
            page,_,_=cloud_briefing.owner_history(db,self.p.now,"dm:"+self.f.member,None,apps=hub)
            reply=page["items"][-1]
            shown=reply["app_card"]
            self.assertEqual(shown["data"],card["data"])
            self.assertEqual(shown["destination"],dict(thread="owner:"+self.f.member,root=0))
            self.assertEqual(shown["audience"],"Private · Owner and Leo Grey")
            self.assertFalse(shown["can_respond"])
        own,=[r for r in self.actor.history(card["title"])["personal"]["items"]
              if card["title"] in r["text"] and r["source"]=="studio_chat"]
        self.assertEqual((own["direction"],own["audience"]),("outgoing","direct"))
        ident=own["id"]
        full,=self.actor.open_observations([ident])["items"]
        self.assertEqual(full["card_data"],card["data"])
        with self.actor.store() as db:
            pin=agent_recall.record_pin(db,ident,self.actor)
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        with self.actor.store() as db:
            self.assertEqual(agent_recall.record_pin(db,ident,self.actor),pin)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!='' OR proposed LIKE '%Private build check%'").fetchone())

    def test_owner_dm_card_lost_ack_reopens_exact_own_content_and_discard(self):
        from studio import agent_messages
        from studio.agent_store import digest
        self.actor.memory(enabled=True)
        event=self.f.owner(body="Show a current metric.")["event_id"]
        card={"title":"Exact private dashboard","text":"A current metric.","data":{"passed":1}}
        self.model.return_value=decision("answer_card",json.dumps(card))
        def lost(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=lost),"check slot")
        payload,=self.requests("deliver")
        self.assertEqual(self.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,1)
        own,=[r for r in self.actor.history(card["title"])["personal"]["items"]
              if card["title"] in r["text"] and r["source"]=="studio_chat"]
        self.actor.consume_observations([own["id"]],retain=False)
        for field in ("delivered","receipt"):
            receipt=agent_arrival.call(self.actor,"poll",{field:event,"checksum":digest(payload)},self.p.exchange)["result"]
            self.assertEqual(receipt["observation"]["card_content"],card)
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        self.assertEqual(self.actor.open_observations([own["id"]])["items"],[])
        self.assertEqual(len(self.requests("deliver")),1)
        self.assertEqual(self.model.call_count,1)

    def test_signed_history_then_replay_keeps_lesson_until_actual_edit(self):
        from studio import agent_messages, agent_observation_turn as attention, agent_recall
        from tests import test_agent_practice_history_provenance as practice
        from tests.test_agent_personal_reflections import lesson

        # A checked lookup hides its question and answer from shared history.
        # This placement still owns the reply receipt. No source rows are seeded.
        question=self.f.owner(body="Which tasks are on the private worklog?")["event_id"]
        self.model.return_value=decision("worklog")
        self.assertEqual(self.wake(),"ready")
        self.model.return_value=decision("answer","No current worklog entries.")
        self.assertEqual(self.wake(),"completed")
        delivered,=self.requests("deliver")
        self.assertEqual((delivered["event"],delivered["lookup"]),(question,{"action":"worklog"}))
        with self.p.db() as db:
            reply,=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(question,)).fetchone()
            self.assertEqual({row[0] for row in db.execute(
                "SELECT event FROM org_private_exchanges WHERE event IN (%s,%s)",(question,reply))},
                {question,reply})
        a=self.actor
        # Forget prior local copies so no lesson can depend on the old question.
        # The signed receipt stays on the server, and cannot reopen either body.
        with a.store() as db:
            old=[row["id"] for row in attention.observations(db,a,["studio_chat"])]
            scope=agent_messages._scope(db)
        if old:
            a.consume_observations(old,retain=False)
        previous=attention.qualify("studio_chat",question,scope,{})
        text="Confirm the tide schedule before booking."
        edit=self.f.owner(body=text,reply_to=question,supersedes=question)["event_id"]
        first=a.history(person="owner",transport=self.p.exchange)["studio"]["items"]
        self.assertFalse({question,reply}.intersection(row["id"] for row in first))
        early,=[row for row in first if row["id"]==edit]
        self.assertEqual(early["text"],text)
        self.assertNotIn("supersedes",early)
        self.assertNotIn("reply_to",early)
        ident=attention.qualify("studio_chat",edit,scope,{})
        source,=a.open_observations([ident])["items"]
        self.assertTrue(source["pending"])
        self.assertNotIn("supersedes",source)
        a.memory(enabled=True)
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
        a.continuation(dict(route=practice.ROUTE,effort="low",steps=3,budget_micros=0,
                            observation_sources=["studio_chat"],observation_wake=True))

        def answer(topic,insight):
            return json.dumps(dict(action="answer",text="Reviewed.",next="keep",
                reflection=lesson(topic,insight,importance="high"))),(25,8)
        self.model.return_value=answer("Ferry","Check the tide before booking.")
        self.assertEqual(attention.wake(a),"ready")
        self.assertEqual(Agent(a.path).run()["state"],"completed")
        parent,=Agent(a.path).reflections("Ferry")
        goal=practice.selected_goal(a,dict(query="",cursor="",open=["reflection:"+parent["id"]]))
        self.model.return_value=answer("Crossing","Review the ferry schedule with the crew.")
        self.assertEqual(Agent(a.path).run(goal=goal)["state"],"completed")
        child,=Agent(a.path).reflections("Crossing")
        ids=["reflection:"+row["id"] for row in (parent,child)]
        expected=Agent(a.path).open_observations(ids)["items"]
        self.assertEqual(len(expected),2)
        self.assertIn(dict(id=ident,relation="source"),expected[0]["links"])
        self.assertIn(dict(id=ids[0],relation="parent"),expected[1]["links"])
        self.assertIn(parent["id"],child["parents"])
        selector=dict(query="",cursor="",open=[ident])
        with a.store() as db:
            saved,pin=agent_recall.capture_page(db,a,selector)

        # Preview the real signed cursor without advancing it, then apply it.
        events=agent_messages.events(a,self.p.exchange)["events"]
        self.assertFalse({question,reply}.intersection(row["id"] for row in events))
        later,=[row for row in events if row["id"]==edit]
        self.assertEqual(later,dict(early,supersedes=question))
        self.assertEqual(agent_messages.catch_up(a,self.p.exchange),"caught_up")
        fresh=Agent(a.path)
        linked,=fresh.open_observations([ident])["items"]
        self.assertEqual(linked,dict(source,pending=False,supersedes=previous))
        self.assertEqual(fresh.open_observations([previous])["items"],[])
        with fresh.store() as db:
            self.assertEqual(agent_recall.restore_page(db,fresh,selector,pin),saved)
        with self.subTest(change="predecessor disclosed"):
            self.assertEqual(fresh.open_observations(ids)["items"],expected)
            self.assertEqual({r["id"] for r in fresh.reflections()},{parent["id"],child["id"]})

        # The direct inbox also discloses the reply parent after history has
        # exposed the correction link. Neither changes the source words.
        with self.subTest(change="inbox reply parent disclosed"):
            polled=agent_messages.poll(fresh,self.p.exchange,observe=True)
            incoming,=[msg for msg in polled["result"]["messages"] if msg["id"]==edit]
            self.assertEqual(incoming["reply_to"],question)
            self.assertEqual(Agent(a.path).open_observations(ids)["items"],expected)
            self.assertEqual(Agent(a.path).open_observations([previous])["items"],[])

        # A later edit really replaces the lesson source. Even a failing
        # predecessor check above must not skip this independent negative control.
        with self.subTest(change="source replaced"):
            newest=self.f.owner(body="The crossing is cancelled.",reply_to=edit,supersedes=edit)["event_id"]
            self.assertEqual(agent_messages.catch_up(fresh,self.p.exchange),"caught_up")
            fresh=Agent(a.path)
            changed,=fresh.open_observations([ident])["items"]
            self.assertTrue(changed["superseded"])
            new,=fresh.open_observations([attention.qualify("studio_chat",newest,scope,{})])["items"]
            self.assertEqual(new["supersedes"],ident)
            self.assertEqual(fresh.open_observations(ids)["items"],[])
            self.assertEqual(fresh.reflections(),[])
            self.assertEqual(len(self.requests("deliver")),1)

    def test_owner_dm_after_other_lookup_remains_text_only(self):
        self.f.owner(body="What did we discuss recently?")
        self.model.return_value=decision("history")
        self.assertEqual(self.wake(),"ready")
        self.assertIn("reply_card",actual_functions(self.model.call_args.kwargs))
        self.model.return_value=decision("answer","No further records.")
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn("reply_card",actual_functions(self.model.call_args.kwargs))
        self.assertNotIn("attachment",self.requests("deliver")[-1])

    def checked_worklog_card(self, *, lost=False):
        from studio import agent_messages,agent_recall,cloud_briefing,org_apps
        from studio.agent_store import digest
        key=f"peer:{self.task()}"
        event=self.f.owner(body="Show the current release task.")["event_id"]
        card={"title":"Checked release status","text":"Current task record.",
              "data":{"columns":["Task","Status"],"rows":[["Failed build","Open"]]}}
        self.model.return_value=decision("worklog",key)
        self.assertEqual(self.wake(),"ready")
        def answer(route,prompt,**kw):
            self.assertIn("Failed build",str(json.loads(prompt)["page"]))
            self.assertIn("reply_card",actual_functions(kw))
            return decision("answer_card",json.dumps(card))
        self.model.side_effect=answer
        def drop(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        if lost:
            self.assertEqual(self.wake(cold=True,send=drop),"check slot")
            self.assertEqual(self.wake(cold=True),"idle")
        else:
            self.assertEqual(self.wake(cold=True),"completed")
        self.assertEqual(self.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,2)
        payload,=self.requests("deliver")
        self.assertEqual(payload["event"],event)
        self.assertEqual(payload["lookup"],{"action":"worklog","item":key})
        self.assertRegex(payload["check"],"[a-f0-9]{64}")
        self.assertEqual(payload["attachment"],card)
        self.assertIn("reply_card",payload)
        self.assertNotIn("delivery",payload)
        with self.p.db() as db:
            reply,=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(event,)).fetchone()
            self.assertTrue(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=%s",(reply,)).fetchone())
            page,_,_=cloud_briefing.owner_history(db,self.p.now,"dm:"+self.f.member,None,
                                                  apps=org_apps.Hub(owner="owner@example.org"))
            shown=page["items"][-1]["app_card"]
            self.assertEqual(shown["data"],card["data"])
            self.assertFalse(shown["can_respond"])
        events=agent_messages.events(self.actor,self.p.exchange,after=0)["events"]
        self.assertNotIn(reply,{r["id"] for r in events})
        own,=[r for r in self.actor.history(card["title"])["personal"]["items"]
              if card["title"] in r["text"] and r["source"]=="studio_chat"]
        self.assertEqual((own["direction"],own["audience"],own["pending"]),("outgoing","direct",False))
        ident=own["id"]
        self.assertEqual(self.actor.open_observations([ident])["items"][0]["card_data"],card["data"])
        with self.actor.store() as db:
            pin=agent_recall.record_pin(db,ident,self.actor)
            self.assertTrue(pin)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!='' OR proposed LIKE '%Checked release status%'").fetchone())
        for field in ("receipt","delivered"):
            recovered=agent_arrival.call(self.actor,"poll",{field:event,"checksum":digest(payload)},self.p.exchange)["result"]
            self.assertEqual(recovered["observation"]["card_content"],card)
        with self.actor.store() as db:
            self.assertEqual(agent_recall.record_pin(db,ident,self.actor),pin)
        self.actor.consume_observations([ident],retain=False)
        self.assertEqual(agent_messages.catch_up(self.actor,self.p.exchange),"caught_up")
        self.assertEqual(self.actor.open_observations([ident])["items"],[])

    def live_authored_card(self,*,group=False,lost=False,manual=False):
        from studio import agent_call_memory,agent_live,agent_messages,agent_model_pool,agent_observation_turn as attention
        from tests import test_agent_operator_accounts as accounts
        from tests.test_agent_live import TERMS
        from types import SimpleNamespace,MethodType
        import os
        card={"title":"Exact authored card","text":"A current authored result.","data":{"ready":True}}
        if group:
            room,question,author,client=self.native_question()
        elif manual:
            question=self.f.owner(body="Show a manual current result.")["event_id"]
        else:
            key=f"peer:{self.task()}"
            question=self.f.owner(body="Show the current release task.")["event_id"]
            self.model.return_value=decision("worklog",key)
            self.assertEqual(self.wake(),"ready")
        self.model.return_value=decision("answer_card",json.dumps(card))
        def drop(packet):
            result=self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        if manual:
            from studio import client_cards
            msg,=[m for m in agent_messages.poll(self.actor,self.p.exchange)["result"]["messages"] if m["id"]==question]
            args=dict(source=msg["source"],attachment=card,reply_card=msg["reply_card"])
            with self.assertRaises(TimeoutError):
                agent_messages.deliver(self.actor,question,client_cards.BODY,drop,**args)
            self.assertFalse([r for r in self.actor.history(card["title"])["personal"]["items"]
                              if card["title"] in r["text"]])
            with self.actor.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observation_receipts'").fetchone())
            result=agent_messages.deliver(self.actor,question,client_cards.BODY,self.p.exchange,**args)["result"]
            self.assertEqual(result["observation"]["card_content"],card)
            with self.actor.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_outgoing'").fetchone())
                self.assertEqual(db.execute("SELECT parent FROM arrival_observation_receipts").fetchone()[0],question)
        elif lost:
            self.assertEqual(self.wake(cold=True,send=drop),"check slot")
            self.assertFalse([r for r in self.actor.history(card["title"])["personal"]["items"]
                              if card["title"] in r["text"]])
            self.assertEqual(self.wake(cold=True),"idle")
        else:
            self.assertEqual(self.f.wake(decide=True) if group else self.wake(cold=True),"completed")
        own,=[r for r in self.actor.history(card["title"])["personal"]["items"]
              if card["title"] in r["text"] and r["source"]=="studio_chat"]
        ident=own["id"]
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
                          AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        terms=dict(TERMS,private=True)
        label=terms.pop("pool")
        with self.actor.store(write=True) as db:
            ai.grant(db,self.actor.actor,key_env=agent_model_pool.reference(label),**terms)
        self.actor.memory(enabled=True)
        grant=SimpleNamespace(context="private",media=True,_agent=self.actor,
            _cfg=SimpleNamespace(live_route=accounts.MODEL,origin="",voice=True),
            _record={},api_key=accounts.KEYS[0],anam_account=None,_anam=None,
            observer_current=lambda:True,current=lambda db=None:True,local_recall_allowed=lambda:True)
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.p.exchange))
        # Synthetic voice approval; actual combined signed voice/receipt
        # exchange is covered by the actor RTC fixture.
        grant.source_snapshot=lambda pins,native:(live_source_fixture.visible(grant,pins),set())
        grant.recall_current=MethodType(agent_live.Grant.recall_current,grant)
        with self.actor.store() as db:
            item,=attention.open_ids(db,self.actor,[ident])
        pins={ident:item["body_stamp"]}
        seen={}
        context=agent_call_memory.live_context(grant,card["title"],seen)
        self.assertIn(card["title"],context)
        self.assertIn(card["text"],context)
        self.assertIn('"ready":true',context)
        self.assertEqual(live_source_fixture.visible(grant,pins),pins)
        self.assertEqual(agent_call_memory.live_context(grant,card["title"],seen),"")
        # Explicit private history opens the exact local copy of this source.
        recall=agent_live.Grant.local_recall(grant,json.dumps({"query":"","cursor":"","open":[ident]}))
        self.assertTrue(any(i["id"]==ident for i in recall["result"]["items"]))
        verified=agent_live.Grant.current_recall(grant,recall["result"],recall["pins"],recall["shared"])
        self.assertTrue(any(i["id"]==ident for i in verified["items"]))
        # A failed receipt check withholds that exact source, without saying
        # it was corrected or generating an outbound retry.
        def offline(packet):
            if packet["action"]=="poll" and "receipt" in packet["data"]:
                raise TimeoutError
            return self.p.exchange(packet)
        with patch.object(agent_arrival,"https",return_value=offline):
            with self.assertRaises(TimeoutError):
                live_source_fixture.visible(grant,pins)
            self.assertNotIn("corrected or withdrawn",agent_call_memory.live_context(grant,card["title"],seen))
        self.assertEqual(seen[ident],pins[ident])
        if group:
            author.remove(author.get(room),client.member,operation="remove-authored-card-reader")
        else:
            replacement=self.f.owner(body="Use the corrected release task.",supersedes=question)["event_id"]
            def replay():
                page=agent_messages.events(self.actor,self.p.exchange,after=question-1)["events"]
                if not manual:
                    # A checked private lookup keeps the original body and result off the wire.
                    self.assertNotIn(question,[row["id"] for row in page])
                    self.assertNotIn(card["title"],str(page))
                return next(row for row in page if row["id"]==replacement)
            self.assertEqual(replay().get("supersedes"),question)
        self.assertEqual(live_source_fixture.visible(grant,pins),{})
        withdrawn=agent_call_memory.live_context(grant,card["title"],seen)
        self.assertIn("corrected or withdrawn",withdrawn)
        self.assertNotIn(card["title"],withdrawn)
        self.assertNotIn(card["text"],withdrawn)
        self.assertEqual(seen[ident],"withdrawn")
        verified=agent_live.Grant.current_recall(grant,recall["result"],recall["pins"],recall["shared"])
        # A signed correction invalidates the original receipt. Losing
        # group membership affects new reads, not this prior local copy.
        self.assertEqual(any(i["id"]==ident for i in verified["items"]),group)
        self.assertEqual(len(self.requests("deliver")),2 if manual else 1)
        self.assertEqual(self.model.call_count,0 if manual else 1 if group else 2)
        # No receipt fallback may resurrect a locally discarded body.
        self.actor.consume_observations([ident],retain=False)
        self.assertEqual(live_source_fixture.visible(grant,pins),{})
        self.assertEqual(self.actor.open_observations([ident]),{"items":[]})
        page=agent_live.Grant.current_recall(grant,recall["result"],recall["pins"],recall["shared"])
        self.assertFalse(page["items"])
        if not group and not manual:
            # The correction alone cannot disclose an otherwise hidden ID.
            with self.p.db() as db:
                row=db.execute("DELETE FROM org_arrival_mail WHERE operation=%s RETURNING event",
                               ("reply:"+str(question),)).fetchone()
                self.assertGreater(row[0],question)
            self.assertNotIn("supersedes",replay())

    def test_live_own_checked_card_uses_current_signed_receipt(self):
        self.live_authored_card(lost=True)

    def test_live_own_group_card_uses_current_signed_receipt(self):
        self.live_authored_card(group=True)

    def test_live_own_manual_card_uses_current_signed_receipt(self):
        self.live_authored_card(manual=True)

    def test_checked_worklog_card_ordinary_exact_owner_reply(self):
        self.checked_worklog_card()

    def test_checked_worklog_card_lost_ack_no_duplicate_or_shadow_history(self):
        self.checked_worklog_card(lost=True)

    def test_checked_worklog_card_changed_after_last_read_cannot_commit(self):
        self.start()
        card={"title":"Unchanged tasks","text":"A current task list.","data":[]}
        self.model.return_value=decision("answer_card",json.dumps(card))
        def snapshot():
            with org_store.database(self.p.path) as db:
                self.assertTrue(db.table_exists("org_app_cards"))
                return (
                    tuple(map(tuple,db.execute("SELECT * FROM org_app_cards ORDER BY event"))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_chat_answers ORDER BY report,message"))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_arrival_mail ORDER BY applicant,operation"))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_events ORDER BY id"))),
                    tuple(map(tuple,db.execute("""SELECT indexname,indexdef FROM pg_indexes
                        WHERE schemaname=current_schema() AND tablename='org_app_cards' ORDER BY indexname"""))),
                    db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0])
        rejected=[]
        def change(packet):
            if packet["action"]!="deliver":
                return self.p.exchange(packet)
            self.task()
            before=snapshot()
            try:
                return self.p.exchange(packet)
            finally:
                self.assertEqual(snapshot(),before)
                rejected.append(True)
        self.assertIn(self.wake(cold=True,send=change),("held","check slot"))
        self.assertEqual(self.wake(cold=True),"held")
        self.assertTrue(rejected)
        self.assertEqual(self.model.call_count,2)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertTrue(db.table_exists("org_app_cards"))
            self.assertFalse(db.execute("SELECT 1 FROM org_app_cards").fetchone())

    def test_independent_natural_memory_chat_while_shared_work_paused(self):
        from studio import org_shared_work
        agent_arrival.call(self.actor,"status",{},self.p.exchange)
        self.actor.memory(enabled=True,profile="Prefer direct answers.")
        self.p.share(False)
        event=self.f.owner(body="Which build failed?")["event_id"]
        room=self.f.owner("create_group",title="Paused discussion",members=["coordinator",self.f.member])["group_id"]
        group=self.f.owner("group_message",group_id=room,revision=1,body="@Leo Grey What is your view?")["event_id"]
        self.model.return_value=decision("answer","Build two failed.")
        self.assertEqual(self.wake(),"completed")
        functions=actual_functions(self.model.call_args.kwargs)
        self.assertNotIn("read_worklog",functions)
        self.assertNotIn("list_resources",functions)
        self.assertEqual(self.f.history()[-1]["reply_to"],event)
        self.model.return_value=decision("answer","I can check it.")
        self.assertEqual(self.f.wake(decide=True),"completed")
        self.assertEqual(self.f.history(f"group:{room}")[-1]["reply_to"],group)
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(any(set(p)&{"lookup","recall"} for p in self.requests("poll")))
        with self.p.db() as db:
            self.assertFalse(org_shared_work.access(db)["enabled"])
            self.assertFalse(db.table_exists("org_turns"))
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,2)

    def test_reply_uses_only_the_linked_post_from_this_stay(self):
        room = self.f.owner("create_group", title="Planning", members=["coordinator", self.f.member])["group_id"]

        def post(body, **fields):
            return self.f.owner("group_message", group_id=room, revision=1,
                                body="@Leo Grey "+body, **fields)["event_id"]

        first = post("Can you check the blue route?")
        self.model.return_value = decision("read")
        self.assertEqual(self.f.wake(decide=True), "completed")
        post("We also have a green route.")
        self.assertEqual(self.f.wake(decide=True), "completed")
        original = post("Should we go with that?", reply_to=first)
        self.f.a = Agent(self.f.fleet.slot("agent"))
        msg, = mail.poll(self.f.a, self.p.exchange)["result"]["messages"]
        self.assertEqual((msg["id"], msg.get("reply_to")), (original, first))
        self.assertIn("blue", msg["quote"]["text"])
        self.model.return_value = decision("answer", "I'd try it.")
        self.assertEqual(self.f.wake(decide=True), "completed")
        prompt = self.model.call_args.args[1]
        self.assertIn("blue", prompt)
        self.assertNotIn("green", prompt)
        utterance = self.f.history(f"group:{room}")[-1]
        self.assertEqual(utterance["reply_to"], original)
        post("What could change your mind?", reply_to=utterance["id"])
        self.model.return_value = decision("read")
        self.assertEqual(self.f.wake(decide=True), "completed")
        prompt = self.model.call_args.args[1]
        self.assertIn("I'd try it.", prompt)
        self.assertNotIn("blue", prompt)  # No transitive quotation.
        self.assertEqual(self.f.wake(decide=True), "idle")

    def test_group_quote_stays_with_its_audience(self):
        colleague = self.p.submit("Ivy Moore")
        self.p.call(self.p.decision("new-member"))
        extra = agent_arrival.call(colleague, "status", {}, self.p.exchange)["member"]
        room = self.f.owner("create_group", title="Planning", members=["coordinator", self.f.member])["group_id"]
        key = self.f.owner("group_message", group_id=room, revision=1, body="@Leo Grey Blue route?")["event_id"]
        self.model.return_value = decision("read")
        self.assertEqual(self.f.wake(decide=True), "completed")
        self.f.owner("group_message", group_id=room, revision=1, body="@Leo Grey What next?", reply_to=key)
        before, = mail.poll(self.actor, self.p.exchange)["result"]["messages"]
        self.assertIn("Blue", before["quote"]["text"])
        self.f.owner("add_group", group_id=room, revision=1, members=[extra])
        with self.assertRaises(ValueError):
            mail.deliver(self.actor, before["id"], "My earlier draft.", self.p.exchange)
        after, = mail.poll(self.actor, self.p.exchange)["result"]["messages"]
        self.assertNotIn("quote", after)
        self.assertNotIn("Blue", str(after))
        self.assertEqual(self.f.wake(decide=True), "completed")
        self.assertNotIn("Blue", self.model.call_args.args[1])

    def test_public_turn_offers_listening_with_no_private_context(self):
        self.actor.remember("Confidential lapis dossier.")
        room = self.f.owner("create_group", title="Open discussion", members=["coordinator", self.f.member])["group_id"]
        for action, body in (("read", ""), ("answer", "Here is another possibility.")):
            event = self.f.owner("group_message", group_id=room, revision=1, body="@Leo Grey Heads up.")["event_id"]
            self.model.return_value = decision(action, body)
            self.assertEqual(self.f.wake(decide=True), "completed")
            prompt = self.model.call_args.args[1]
            self.assertIn("Leo Grey", prompt)
            self.assertNotIn("lapis", str(self.model.call_args))
            sent = self.requests("deliver")[-1]
            self.assertEqual((sent["event"], sent["body"]), (event, body))
            self.assertEqual(len(self.f.history(f"group:{room}")), 3 if body else 1)
            self.assertEqual(self.f.wake(decide=True), "idle")
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(any(s.get("lookup") for s in self.requests("poll")))

    def test_read_is_not_a_reply_or_an_owner_acknowledgement(self):
        self.f.group_question()
        self.model.return_value = (agent_models.NativeTurn("",dict(id="invalid-listen",name="listen",arguments={"text":"accidental post"})),(12,5))
        self.assertEqual(self.f.wake(decide=True), "failed")
        self.f.owner(body="What did you decide?")
        self.model.return_value = decision("read")
        self.assertEqual(self.wake(), "failed")
        self.assertFalse(self.requests("deliver"))

    def test_room_style_change_holds_a_draft_after_restart(self):
        self.actor.memory(enabled=True, profile="I compare options.")
        thread, event = self.f.group_question()

        def drop(packet):
            if packet["action"] == "deliver":
                raise TimeoutError
            return self.p.exchange(packet)

        self.model.return_value = decision("answer", "I would choose the second one.")
        self.assertEqual(self.f.wake(decide=True, send=drop), "check slot")
        self.actor = self.f.a = Agent(self.f.fleet.slot("agent"))
        self.actor.memory(profile="I explain a single small experiment.")
        self.assertEqual(self.f.wake(decide=True), "held")
        self.assertEqual(len(self.f.history(thread)), 1)
        self.model.assert_called_once()
        self.assertEqual(mail.deliver(self.actor, event, "", self.p.exchange)["result"]["state"], "read")

    def test_unstarted_group_turn_can_take_its_first_style_after_permission(self):
        self.actor.memory(enabled=True, profile="I compare options.")
        thread, event = self.f.group_question()
        with self.actor.store(write=True) as db:
            ai.revoke(db, self.actor.actor, "llama:test")
        self.assertEqual(self.f.wake(decide=True), "held")
        self.model.assert_not_called()
        self.actor.memory(profile="I explain one small experiment.")
        self.f.private_model()
        self.model.return_value = decision("read")
        self.assertEqual(self.f.wake(decide=True), "completed")
        self.assertNotIn("I compare options.", str(self.model.call_args))
        self.assertIn("I explain one small experiment.", str(self.model.call_args))
        self.assertEqual([r["id"] for r in self.f.history(thread)], [event])

    def test_group_decision_can_use_private_mind_without_publishing_it(self):
        note = self.actor.remember("Retain private Westport plans.")
        self.actor.memory(enabled=True, profile="I compare alternatives.", core=[note])
        thread, event = self.f.group_question()
        self.model.return_value = decision("read")
        self.assertEqual(self.f.wake(decide=True), "completed")
        self.assertIn("I compare alternatives.", str(self.model.call_args))
        self.assertIn("Westport", str(self.model.call_args))
        self.assertIn("agent_private", str(self.model.call_args))
        self.assertNotIn("Westport", str(self.f.history(thread)))
        self.assertEqual(self.f.wake(decide=True), "idle")
        self.model.assert_called_once()
        self.assertEqual([r["id"] for r in self.f.history(thread)], [event])

    def start(self, **options):
        self.f.owner(body="What did you find?")
        self.model.return_value = decision("worklog")
        self.assertEqual(self.wake(**options),"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(self.requests("deliver"))
        self.assertEqual(self.requests("poll")[-1]["lookup"],{"action":"worklog"})

    def test_direct_answer_is_a_choice_even_when_the_message_names_a_lookup(self):
        self.actor.remember("Unrelated cobalt annotation")
        event = self.f.owner(body="Translate the word worklog into Spanish.")["event_id"]
        self.model.return_value = decision("answer","Registro de trabajo.")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertNotIn("cobalt",str(self.model.call_args))
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.assertEqual(set(actual_functions(self.model.call_args.kwargs)),{"read_worklog","read_task","read_studio_history","reply_card","local_file"})
        self.assertTrue(all(not data for data in self.requests("poll")))
        reply, = self.requests("deliver")
        self.assertEqual(set(reply),{"event","source","body"})
        self.assertEqual(reply["event"],event)
        self.assertEqual(self.f.history()[-1]["body"],"Registro de trabajo.")

    def test_private_question_wording_survives_a_read_without_reaching_the_group(self):
        self.actor.remember("Saffron stays in the personal notebook.")
        key = f"peer:{self.task()}"
        question = "Is someone checking packaging for our private build?"
        answer = "I am checking packaging for our private build."
        event = self.f.owner(body=question)["event_id"]
        self.model.side_effect = [decision("worklog",key), decision("answer",answer), ("Ready.",(4,2))]
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(cold=True),"completed")
        self.assertIn("Failed build",self.model.call_args.args[1])
        self.assertNotIn("Saffron",str(self.model.call_args_list))
        reply, = self.requests("deliver")
        self.assertEqual((reply["event"],reply["body"],reply["lookup"]),
                         (event,answer,dict(action="worklog",item=key)))
        self.assertEqual(self.f.history()[-1]["body"],answer)
        self.f.group_question()
        self.assertEqual(self.wake(cold=True),"completed")
        self.assertNotIn("private build",str(self.model.call_args))
        self.assertNotIn("Failed build",str(self.model.call_args))
        self.assertEqual(self.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,3)

    def test_owner_reply_uses_current_evidence_not_phrase_matching(self):
        event = self.f.owner(body="What about our private build?")["event_id"]
        answer = "Our private build passed. My private note says cobalt."
        self.model.side_effect = [decision("worklog"), decision("answer",answer)]
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(cold=True),"completed")
        self.assertEqual(self.wake(cold=True),"idle")
        delivered, = self.requests("deliver")
        self.assertEqual((delivered["event"],delivered["body"]),(event,answer))
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.f.history()[-1]["body"],answer)

    def test_private_page_bound_across_restart_and_flag_change(self):
        self.task()
        self.start()
        self.assertNotIn("Failed build",self.model.call_args.args[1])
        self.assertEqual(self.wake(cold=True,tools=False),"held")
        self.assertEqual(self.model.call_count,1)
        self.model.return_value = decision("answer","The build needs a package check.")
        self.assertEqual(self.wake(cold=True),"completed")
        prompt = json.loads(self.model.call_args.args[1])
        self.assertIn("Failed build",str(prompt["page"]))
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.assertEqual(set(actual_functions(self.model.call_args.kwargs)),{"reply_card","local_file"})
        self.assertEqual(self.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.f.runs()),2)
        reply, = self.requests("deliver")
        self.assertEqual(set(reply),{"event","source","body","lookup","check"})
        self.assertEqual(reply["lookup"],{"action":"worklog"})
        self.assertRegex(reply["check"],"[a-f0-9]{64}")
        self.assertEqual(self.f.history()[-1]["body"],reply["body"])
        with self.actor.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM goals").fetchone())
            self.assertNotIn("Failed build",str(tuple(db.execute("SELECT * FROM arrival_reads").fetchone())))

    def test_member_detail_and_linked_discussion(self):
        key = f"peer:{self.task()}"
        for action, text, lookup in (
                ("worklog",key,dict(action="worklog",item=key)),
                ("task","task:"+key,dict(action="conversations",thread="task:"+key))):
            self.f.owner(body="What is visible now?")
            self.model.side_effect = [decision(action,text),decision("answer","I checked the available page.")]
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.requests("poll")[-1]["lookup"],lookup)
            self.assertEqual(self.wake(cold=True),"completed")
            self.assertEqual(self.requests("deliver")[-1]["lookup"],lookup)

    def test_model_can_select_current_member_task_and_timeline_filters(self):
        key=f"peer:{self.task()}"
        for choice in (dict(member="coordinator",before=""),
                       dict(item=key,before=0,linked_before=0,outputs_before=0)):
            self.f.owner(body="Which current work is available?")
            self.model.side_effect=[decision("worklog",choice),decision("answer","I checked the work.")]
            self.assertEqual(self.wake(),"ready")
            lookup=dict(action="worklog",**choice)
            self.assertEqual(self.requests("poll")[-1]["lookup"],lookup)
            self.assertEqual(self.wake(cold=True),"completed")
            packet=json.loads(self.model.call_args.args[1])
            self.assertIn(key,str(packet["page"]))
            self.assertEqual(self.requests("deliver")[-1]["lookup"],lookup)

    def test_signed_coordinator_can_choose_a_scoped_chat_without_private_dm_replay(self):
        room = self.f.owner("create_group",title="Packing",members=["coordinator",self.f.member])["group_id"]
        self.f.owner("group_message",group_id=room,revision=1,body="Saffron shipment ready.")
        self.f.owner(body="Private Amethyst files.")
        pair = "pair:"+":".join(sorted(("coordinator",self.f.member)))
        mail.post(self.p.agent,self.f.member,"Saffron carton sealed.",self.p.exchange,operation="packing")
        expected={f"group:{room}":"Saffron shipment ready.",pair:"Saffron carton sealed."}
        for action, text in (("search","saffron"),("search",""),("thread",f"group:{room}"),("thread",pair)):
            self.f.owner(member_id="coordinator",body="Anything to report?")
            self.model.side_effect = [decision(action,text),decision("answer","A shipment is ready.")]
            for state in ("ready","delivered"):
                reply = mail.run_one(Agent(self.p.agent.path),self.p.exchange,mail_tools=True)
                self.assertEqual(reply["state"],state)
            page = json.loads(self.model.call_args.args[1])["page"]
            # Both canonical prefix ranges must work even in a non-binary
            # database locale; a single surviving thread is not sufficient.
            actual={item["thread"]:item["text"] for item in page["items"]}
            self.assertEqual(actual,expected if action=="search" else {text:expected[text]},(action,text))
            self.assertNotIn("Amethyst",str(self.model.call_args))
            self.assertEqual(self.requests("deliver")[-1]["lookup"],
                dict(action="conversations",**{"query" if action=="search" else "thread":text}))

    def test_invalid_choices_never_execute_and_do_not_block_the_next_question(self):
        with self.actor.store(write=True) as db:
            ai.grant(db,self.actor.actor,route="llama:test",private=True,calls=6)
        self.model.side_effect = [decision("search",""),decision("worklog","work:1"),
                                  decision("task","group:9"),decision("post","To owner"),
                                  (agent_models.NativeTurn('',dict(id='invalid-duplicate',name='read_worklog',arguments='{"selector":"x","selector":"y"}')),(4,3)),
                                  decision("answer","I can help.")]
        for i in range(5):
            self.f.owner(body=f"Check item {i}.")
            self.assertEqual(self.wake(cold=True),"failed")
        self.f.owner(body="Anything else?")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.model.call_count,6)
        self.assertFalse(any("lookup" in d for d in self.requests("poll")))
        self.assertEqual(len(self.requests("deliver")),1)
        self.assertFalse(self.requests("post"))

    def test_group_and_colleague_receive_ordinary_mail_without_private_evidence(self):
        self.start()
        self.model.return_value = decision("answer","A cobalt answer.")
        self.assertEqual(self.wake(),"completed")
        self.f.group_question()
        mail.post(self.p.agent,self.f.member,"Can you help?",self.p.exchange,
                  operation="fresh",needs_reply=True)
        self.model.return_value = "I can help.",(4,2)
        for _ in range(2):
            self.assertEqual(self.wake(),"completed")
            self.assertNotIn("lookup",self.requests("deliver")[-1])
            self.assertIsNone(self.model.call_args.kwargs["schema"])
            self.assertNotIn("What did you find",self.model.call_args.args[1])
            self.assertNotIn("cobalt answer",self.model.call_args.args[1])

    def test_plain_mail_can_handle_a_group_without_touching_pending_private_read(self):
        self.start()
        _, group = self.f.group_question()
        self.model.return_value = "Build 2 failed.",(4,1)
        self.assertEqual(self.wake(cold=True,tools=False),"completed")
        reply, = self.requests("deliver")
        self.assertEqual(reply["event"],group)
        self.assertNotIn("lookup",reply)
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.assertNotIn("What did you find",self.model.call_args.args[1])
        self.model.return_value = decision("answer","No task listed.")
        self.assertEqual(self.wake(cold=True),"completed")
        self.assertIn("lookup",self.requests("deliver")[-1])
        self.assertEqual(self.model.call_count,3)

    def test_plain_mail_and_nonstructured_route_keep_original_answer_path(self):
        self.f.owner()
        self.model.return_value = "Build 2 failed.",(4,1)
        self.assertEqual(self.wake(tools=False),"completed")
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.actor.prefer("local:extractive")
        self.f.owner()
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_args.args[0],"local:extractive")
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.assertFalse(any("lookup" in p for p in self.requests("poll")))

    def test_withdrawn_private_grant_cannot_be_replaced_between_calls(self):
        self.start()
        self.f.private_model(private=False)
        self.assertEqual(self.wake(),"held")
        self.f.private_model()
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(self.requests("deliver"))

    def test_no_grant_spends_nothing_then_a_fresh_selection_can_read(self):
        self.f.private_model(private=False)
        self.f.owner()
        self.assertEqual(self.wake(),"held")
        self.model.assert_not_called()
        self.f.private_model()
        self.model.return_value = decision("worklog")
        self.assertEqual(self.wake(cold=True),"ready")
        self.model.assert_called_once()

    def test_interrupt_before_dispatch_cannot_switch_payer_or_fall_back(self):
        self.f.owner()
        with patch.object(ai,"infer",side_effect=OSError("Stopped before dispatch")):
            self.assertEqual(self.wake(),"check slot")
        self.assertFalse(self.f.runs())
        with self.actor.store(write=True) as db:
            ai.grant(db,self.actor.actor,route="llama:test",private=True,payer="replacement")
        self.actor.prefer("local:extractive")
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.wake(tools=False),"held")
        self.assertFalse(self.f.runs())
        self.model.assert_not_called()

    def test_rebound_grant_before_reservation_does_not_get_the_page(self):
        self.start()
        original = ai.infer
        def rebound(*args,**options):
            self.f.private_model()
            return original(*args,**options)
        with patch.object(ai,"infer",side_effect=rebound):
            self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(cold=True),"held")
        self.model.assert_called_once()
        self.assertEqual(len(self.f.runs()),1)

    def test_corrupted_signed_read_cannot_reach_the_second_model_call(self):
        self.start()
        def alter(packet):
            result = self.p.exchange(packet)
            if "lookup" in packet["data"]:
                result["result"]["page"]["extra"] = "Wrong page"
            return result
        self.assertEqual(self.wake(send=alter),"held")
        self.assertEqual(self.wake(cold=True),"held")
        self.model.assert_called_once()
        self.assertFalse(self.requests("deliver"))

    def test_signed_but_mismatched_page_receipt_cannot_be_used(self):
        from studio import org_arrival_context
        read = org_arrival_context.read
        def mismatch(*args,**kwargs):
            page = read(*args,**kwargs)
            page["check"] = "0"*64
            return page
        self.f.owner()
        self.model.return_value = decision("worklog")
        with patch.object(org_arrival_context,"read",side_effect=mismatch):
            self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(cold=True),"held")
        self.model.assert_called_once()
        self.assertFalse(self.requests("deliver"))

    def test_interrupted_first_choice_after_dispatch_stays_unknown(self):
        self.f.owner()
        self.model.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.wake()
        self.assertEqual(self.wake(cold=True),"unknown")
        self.assertEqual(self.wake(tools=False),"held")
        self.model.assert_called_once()
        run, = self.f.runs()
        self.assertEqual(run["state"],"unknown")
        self.assertFalse(self.requests("deliver"))

    def test_completed_answer_before_local_crash_recovers_from_its_own_receipt(self):
        self.start()
        self.model.return_value = decision("answer","No tasks listed.")
        original = ai.infer
        def crash(*args,**options):
            original(*args,**options)
            raise KeyboardInterrupt
        with patch.object(ai,"infer",side_effect=crash), self.assertRaises(KeyboardInterrupt):
            self.wake()
        self.assertFalse(self.requests("deliver"))
        with patch.object(ai,"infer",side_effect=AssertionError("Use the paid receipt")):
            self.assertEqual(self.wake(cold=True),"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.f.history()[-1]["body"],"No tasks listed.")

    def test_ordinary_answer_waiting_for_delivery_does_not_become_a_read(self):
        self.f.owner()
        self.model.return_value = "Ready.",(4,1)
        def lost(packet):
            if packet["action"]=="deliver":
                raise TimeoutError
            return self.p.exchange(packet)
        self.assertEqual(self.wake(tools=False,send=lost),"check slot")
        self.assertEqual(self.wake(cold=True),"completed")
        self.model.assert_called_once()
        self.assertIsNone(self.model.call_args.kwargs["schema"])
        self.assertFalse(any("lookup" in p for p in self.requests("poll")))

    def test_second_choice_is_answer_only_and_cannot_trigger_further_reads(self):
        self.start()
        self.model.return_value = decision("worklog","peer:3")
        self.assertEqual(self.wake(),"failed")
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(self.requests("deliver"))
        self.assertTrue(all(p.get("lookup",{}) in ({},{"action":"worklog"}) for p in self.requests("poll")))

    def test_stopped_then_reopened_does_not_transfer_the_old_lookup(self):
        self.start()
        self.p.share(False)
        self.assertEqual(self.wake(),"held")
        self.p.share(True)
        self.assertEqual(self.wake(cold=True),"held")
        self.assertFalse(self.requests("deliver"))
        self.assertEqual(self.model.call_count,1)

    def test_change_before_answer_blocks_its_charge(self):
        self.start()
        self.task()
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(self.requests("deliver"))

    def test_change_during_answer_prevents_stale_delivery(self):
        self.start()
        def change(*args,**kwargs):
            self.task()
            return decision("answer","No tasks.")
        self.model.side_effect = change
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(self.requests("deliver"))
        self.assertEqual(len(self.f.history()),1)

    def test_change_after_last_read_prevents_commit(self):
        self.start()
        def change(packet):
            if packet["action"]=="deliver":
                self.task()
            return self.p.exchange(packet)
        self.model.return_value = decision("answer","No tasks.")
        self.assertIn(self.wake(send=change),("held","check slot"))
        self.assertEqual(self.wake(cold=True),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.f.history()),1)

    def test_lost_read_and_delivery_receipts_replay_without_extra_inference(self):
        self.f.owner()
        self.model.side_effect = [decision("worklog"),decision("answer","Checked the task list.")]
        def drop_page(packet):
            response = self.p.exchange(packet)
            if "lookup" in packet["data"]:
                raise TimeoutError
            return response
        def drop_delivery(packet):
            if packet["action"]=="deliver":
                raise TimeoutError
            return self.p.exchange(packet)
        def drop_after(packet):
            result = self.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=drop_page),"check slot")
        self.assertEqual(self.wake(cold=True),"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.wake(send=drop_delivery,cold=True),"check slot")
        self.assertEqual(self.wake(send=drop_after,cold=True),"check slot")
        self.assertEqual(self.wake(cold=True),"idle")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.f.runs()),2)
        self.assertEqual(len(self.f.history()),2)

    def test_overlapping_workers_and_unknown_answer_never_repeat_a_charge(self):
        self.start()
        started, finish = Event(), Event()
        def wait(*args,**kwargs):
            started.set()
            finish.wait(5)
            raise TimeoutError
        self.model.side_effect = wait
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.wake)
            try:
                self.assertTrue(started.wait(5))
                self.assertIn(self.wake(),("busy","unknown"))
            finally:
                finish.set()
            self.assertEqual(job.result(timeout=5),"unknown")
        self.assertEqual(self.wake(cold=True),"unknown")
        self.assertEqual(self.wake(tools=False),"held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(len(self.f.runs()),2)
        self.assertFalse(self.requests("deliver"))

    def test_paid_call_cap_applies_to_both_stages(self):
        route = "openai:test-chat"
        agent_cloud.grant_model(self.actor,"test-read",route,value="synthetic-demo-only",
                                private=True,calls=1,input_rate=10,output_rate=5,budget_micros=50000)
        self.actor.prefer(route)
        self.f.owner()
        self.model.return_value = decision("worklog")[0],cloud_usage.Usage((9,5),{},cost_micros=2)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(cold=True),"held")
        self.model.assert_called_once()
        run, = self.f.runs()
        self.assertEqual((run["route"],run["cost"]),(route,2))
        self.assertNotIn("synthetic-demo-only",str(self.p.sent))
        self.assertFalse(self.requests("deliver"))

    def test_fleet_isolates_other_slots_and_cli_enables_the_mode_explicitly(self):
        with self.assertRaises(ValueError):
            self.f.fleet.tick(["agent"],mail_tools=1)
        Agent.create(self.f.fleet.slot("side"),"Side")
        self.f.owner()
        self.model.return_value = decision("answer","All clear.")
        self.assertEqual(self.f.fleet.tick(["agent","side"],mail_tools=True,
                         peers={"agent":self.p.exchange}),{"agent":"completed","side":"idle"})
        self.model.assert_called_once()
        output = StringIO()
        with patch.object(agent_cloud,"deployment",return_value=nullcontext(self.f.fleet)), \
                patch.object(self.f.fleet,"tick",return_value={"agent":"idle"}) as tick, redirect_stdout(output):
            self.assertEqual(agent_worker.main(["agent","--mail-tools"]),0)
            tick.assert_called_once_with(["agent"],mail=True,mail_tools=True,steps=None,decide=False)
        self.assertEqual(json.loads(output.getvalue()),{"states":["idle"]})
