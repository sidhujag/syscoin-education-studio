"""An observed native card is a private, discretionary signed read, not a write."""
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions,openai_reply

from studio import agent_arrival, agent_inference, agent_local, agent_messages, agent_models, client_provider
from studio import agent_observation_turn as attention, agent_store, agent_studio_turn
from studio.agent import Agent
from studio.client_cards import BODY
from tests import provider_fixtures as provider

ROUTE = "llama:attention-card"
EVENT = 10
REVISION = "a" * 64
STAMP = "b" * 64
VALUE = "Magnolia build 43"


class AttentionCards(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")
        self.signer = agent_arrival.Ed25519PrivateKey.generate()
        self.workspace = agent_arrival._public(self.signer)
        self.reference = "f" * 32
        self.member = "reader"
        origin = "https://studio.invalid:443"
        with self.agent.store(write=True) as db:
            self.device = agent_arrival.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,
                state='placed',member=?""", (self.workspace,self.reference,origin,self.member))
            agent_inference.grant(db,self.agent.actor,route=ROUTE,payer="own",calls=12,private=True)
        self.agent.prefer(ROUTE)
        self.real_complete = agent_models.complete
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.send = partial(self.exchange)
        self.send.studio_origin = origin
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=self.send))
        self.requests = []
        self.card = dict(event=EVENT, revision=REVISION, stamp=STAMP, mode="interactive", name="Build check",
                         summary="Current status",data={"build":VALUE},expires=agent_local.now()-1,
                         can_respond=False,actions=[])
        self.denied = False
        self.records = [dict(id=EVENT, at=agent_local.now(),kind="group",thread="group:4",sender="colleague",
                            name="Reviewer",title="Workshop",text=BODY,
                            attachment=dict(type="interactive",event=EVENT,revision=REVISION))]

    def exchange(self, request):
        agent_arrival._verify(self.device,b"request",request)
        self.assertEqual((request["workspace"],request["reference"]),(self.workspace,self.reference))
        self.requests.append((request["action"],request["data"]))
        if request["action"]=="events":
            self.assertEqual(request["data"],dict(after=0,limit=20))
            cursor=agent_messages.issue_event_cursor(self.signer,self.reference,self.member,0,EVENT,self.records)
            result=dict(events=self.records,cursor=cursor,more=False)
        else:
            self.assertEqual((request["action"],request["data"]),("chat",dict(action="card",event=EVENT)))
            if self.denied:
                raise agent_arrival.ResponseRejected("Original card is no longer visible.")
            result=self.card
        return agent_arrival._signed(self.signer,b"reply",dict(request=agent_store.digest(request),id=1,
            state="placed",member=self.member,result=result))

    def begin(self, *, channels=True, capabilities=None, steps=4, budget_micros=0):
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=steps,budget_micros=budget_micros,
            observation_sources=["studio_chat"],observation_wake=True,studio_actions=capabilities if capabilities is not None else ["channels"] if channels else []))
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        self.model.assert_not_called()
        self.assertEqual(attention.wake(self.agent),"ready")
        self.model.assert_not_called()
        self.assertEqual(len(self.requests),1)

    def assert_methods(self, packet, kw, expected):
        # Own Meet choices are a separate exact current placement capability;
        # their availability does not authorize any action on the shared card.
        methods=packet["methods"]
        names={value["name"]:key for key,value in methods.items()}
        self.assertEqual(len(names),len(methods))
        self.assertEqual(set(names),set(expected))
        self.assertEqual(set(actual_functions(kw)["studio_action"]["properties"]["choice"]["enum"]),set(methods))
        for name,effect in (("attend","change"),("my_visit","read")):
            if name in names:
                self.assertEqual((methods[names[name]]["app"],methods[names[name]]["effect"]),
                                 ("studio.meet",effect))
        return names

    def decide(self, *, selected, offered=True):
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(route,ROUTE)
            item,=packet["local_observations"]
            self.assertEqual(item["attachment"],self.records[0]["attachment"])
            self.assertNotIn(VALUE,prompt)
            expected={"attend","my_visit"} | ({"card"} if offered else set())
            choices=self.assert_methods(packet,kw,expected)
            if offered:
                self.assertEqual(packet["methods"][choices["card"]]["event"],EVENT)
            action=choices["card"] if selected else "answer"
            return json.dumps(dict(action=action,text="" if selected else "Local consideration complete.",
                                   next="keep",consider=[] if selected else [dict(id=item["id"],retain=True)])),(20,8)
        return answer

    def select(self):
        self.begin()
        self.model.side_effect=self.decide(selected=True)
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.requests),1)

    def test_selected_expired_display_card_uses_exact_signed_read(self):
        self.select()
        self.agent=Agent(self.agent.path)
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            item,=packet["local_observations"]
            result,=packet["studio_observations"]
            self.assertEqual(result,dict(source="studio_tool",audience="agent_private",kind="card",result=self.card))
            self.assert_methods(packet,kw,{"attend"})
            self.assertEqual(result["result"]["actions"],[])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                                   consider=[dict(id=item["id"],retain=True)])),(20,8)
        self.model.side_effect=finish
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],0)
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_lacking_channel_grant_does_not_read(self):
        self.begin(channels=False)
        self.model.side_effect=self.decide(selected=False,offered=False)
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.requests),1)

    def test_unselected_card_does_not_read(self):
        self.begin()
        self.model.side_effect=self.decide(selected=False)
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.requests),1)

    def test_withdrawn_card_is_not_exposed_or_retried_as_new_operation(self):
        self.select()
        self.denied=True
        self.assertEqual(self.agent.run()["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))])
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)

    def test_signed_changed_revision_never_enters_model(self):
        self.select()
        self.card["revision"]="c"*64
        self.assertEqual(self.agent.run()["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))])

    def test_active_button_is_data_not_response_authority(self):
        self.card.update(expires=agent_local.now()+3600,can_respond=True,actions=[dict(
            id="ready",label="Report readiness",inputSchema=dict(type="object",properties={},
            required=[],additionalProperties=False))])
        self.select()
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(packet["studio_observations"][0]["result"]["actions"],self.card["actions"])
            self.assert_methods(packet,kw,{"attend"})
            item,=packet["local_observations"]
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                                   consider=[dict(id=item["id"],retain=True)])),(20,8)
        self.model.side_effect=finish
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)

    def test_revoked_local_capability_before_dispatch_spends_no_read(self):
        self.select()
        self.agent.continuation(False)
        self.assertNotEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(len(self.requests),1)

    def test_successful_read_then_withdrawal_blocks_next_model(self):
        self.select()
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))])
        with self.agent.store() as db:
            result,=db.execute("SELECT value FROM agent_studio_turn WHERE state='completed'").fetchone()
            self.assertEqual(json.loads(result),self.card)
        self.denied=True
        self.model.side_effect=AssertionError("Withdrawn card must not reach the next inference.")
        self.assertEqual(self.agent.run()["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)

    def test_successful_read_then_changed_stamp_blocks_next_model(self):
        self.select()
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))])
        self.card["stamp"]="d"*64
        self.model.side_effect=AssertionError("Changed card must not reach the next inference.")
        self.assertEqual(self.agent.run()["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)

    def test_same_stamp_expired_affordance_blocks_stale_projection(self):
        expires=agent_local.now()+3600
        self.card.update(expires=expires,can_respond=True,actions=[dict(
            id="ready",label="Report readiness",inputSchema=dict(type="object",properties={},
            required=[],additionalProperties=False))])
        self.select()
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(self.model.call_count,1)
        with self.agent.store() as db:
            result,=db.execute("SELECT value FROM agent_studio_turn WHERE state='completed'").fetchone()
            self.assertEqual(json.loads(result),self.card)
        # A current signed projection at/after immutable expiry has the
        # same stamp, revision and display content, but no active controls.
        self.card.update(can_respond=False,actions=[])
        self.assertEqual(self.card["stamp"],STAMP)
        self.assertEqual(self.card["revision"],REVISION)
        self.assertEqual(self.card["expires"],expires)
        self.model.side_effect=AssertionError("Expired affordance must not reach inference.")
        self.assertEqual(self.agent.run()["state"],"held")
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)
        self.assertEqual(agent_messages.observations(self.agent)["pending"],1)

    def test_combined_grants_preserve_read_only_attention_choices(self):
        self.card.update(expires=agent_local.now()+3600,can_respond=True,actions=[dict(
            id="ready",label="Report readiness",inputSchema=dict(type="object",properties={},
            required=[],additionalProperties=False))])
        self.begin(capabilities=["apps","channels","changes"],steps=5)
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            choices=self.assert_methods(packet,kw,{"card","catalog","attend","my_visit"})
            self.assertNotIn(VALUE,prompt)
            return json.dumps(dict(action=choices["card"],text="",next="keep",consider=[])),(20,8)
        self.model.side_effect=choose
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(len(self.requests),1)
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(packet["studio_observations"][0]["result"]["actions"],self.card["actions"])
            self.assert_methods(packet,kw,{"catalog","attend","my_visit"})
            item,=packet["local_observations"]
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                                   consider=[dict(id=item["id"],retain=True)])),(20,8)
        self.model.side_effect=finish
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)


    def connected_card(self, *, withdrawn):
        # Keep the original selected card and continuation exact. Only the
        # HTTPS edge is synthetic; the second model uses real Responses code.
        route = "openai:attention-card-fixture"
        with patch.dict(os.environ, ATTENTION_CARD_FIXTURE_KEY="synthetic-attention-card-key"), \
                patch(__name__+".ROUTE",route):
            with self.agent.store(write=True) as db:
                agent_inference.grant(db,self.agent.actor,route=route,payer="own",calls=12,private=True,
                    key_env="ATTENTION_CARD_FIXTURE_KEY",provider_managed=True,input_rate=50,output_rate=30)
            self.agent.prefer(route)
            self.begin(budget_micros=100000)
            self.model.side_effect=self.decide(selected=True)
            self.assertEqual(self.agent.run(steps=1)["state"],"ready")
            packet=json.loads(self.model.call_args.args[1])
            item,=packet["local_observations"]
            self.assertEqual(self.agent.run(steps=1)["state"],"ready")
            self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))])
            finish=dict(action="answer",text="Local consideration complete.",next="keep",
                        consider=[dict(id=item["id"],retain=True)])
            with patch.object(client_provider,"HTTPSConnection") as http, \
                    patch.object(agent_models,"complete",self.real_complete):
                connection=http.return_value
                connection.connect.side_effect=lambda: setattr(self,"denied",withdrawn)
                connection.getresponse.side_effect=lambda: provider.reply(openai_reply(connection,finish))
                result=self.agent.run()
                self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*3)
                if withdrawn:
                    self.assertNotEqual(result["state"],"completed")
                    connection.request.assert_not_called()
                    self.assertEqual(agent_messages.observations(self.agent)["pending"],1)
                    with self.agent.store() as db:
                        receipt,=db.execute("SELECT reason,cost,inputs,outputs FROM agent_model_runs WHERE state='failed'").fetchall()
                        self.assertEqual(tuple(receipt),(agent_inference.SOURCE_REFUSED,0,0,0))
                else:
                    self.assertEqual(result["state"],"completed")
                    connection.request.assert_called_once()
                    self.assertIn(VALUE,connection.request.call_args.kwargs["body"].decode())
                    self.assertEqual(agent_messages.observations(self.agent)["pending"],0)

    def test_selected_card_withdrawn_after_provider_connect_is_not_posted(self):
        self.connected_card(withdrawn=True)

    def test_selected_current_card_gets_one_fresh_post(self):
        self.connected_card(withdrawn=False)
