"""An observed native card is a private, discretionary signed read, not a write."""
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_inference, agent_local, agent_messages, agent_models
from studio import agent_observation_turn as attention, agent_store, agent_studio_turn
from studio.agent import Agent
from studio.client_cards import BODY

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
        self.model = self.enterContext(patch.object(agent_models, "complete"))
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

    def begin(self, *, channels=True, capabilities=None, steps=4):
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=steps,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True,studio_actions=capabilities if capabilities is not None else ["channels"] if channels else []))
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        self.model.assert_not_called()
        self.assertEqual(attention.wake(self.agent),"ready")
        self.model.assert_not_called()
        self.assertEqual(len(self.requests),1)

    def decide(self, *, selected, offered=True):
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(route,ROUTE)
            item,=packet["local_observations"]
            self.assertEqual(item["attachment"],self.records[0]["attachment"])
            self.assertNotIn(VALUE,prompt)
            choices=packet["methods"]
            self.assertEqual(len(choices),int(offered))
            if offered:
                key,=choices
                self.assertEqual(choices[key]["name"],"card")
                self.assertEqual(choices[key]["event"],EVENT)
            action=key if selected else "answer"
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
            self.assertEqual(result,dict(kind="card",result=self.card))
            self.assertEqual(packet["methods"],{})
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
            self.assertEqual(packet["methods"],{})
            self.assertNotIn("respond",kw["schema"]["properties"]["action"]["enum"])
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

    def test_combined_grants_preserve_read_only_attention_choices(self):
        self.card.update(expires=agent_local.now()+3600,can_respond=True,actions=[dict(
            id="ready",label="Report readiness",inputSchema=dict(type="object",properties={},
            required=[],additionalProperties=False))])
        self.begin(capabilities=["apps","channels","changes"],steps=5)
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            choices={v["name"]:k for k,v in packet["methods"].items()}
            self.assertEqual(set(choices),{"card","catalog"})
            self.assertNotIn(VALUE,prompt)
            return json.dumps(dict(action=choices["card"],text="",next="keep",consider=[])),(20,8)
        self.model.side_effect=choose
        self.assertEqual(self.agent.run(steps=1)["state"],"ready")
        self.assertEqual(len(self.requests),1)
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(packet["studio_observations"][0]["result"]["actions"],self.card["actions"])
            self.assertEqual([v["name"] for v in packet["methods"].values()],["catalog"])
            item,=packet["local_observations"]
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                                   consider=[dict(id=item["id"],retain=True)])),(20,8)
        self.model.side_effect=finish
        self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.requests[1:],[("chat",dict(action="card",event=EVENT))]*2)
