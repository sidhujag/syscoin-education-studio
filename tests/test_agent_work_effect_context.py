"""Actual ordinary text and explicit local goal effects share one receipt."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_context, agent_inference, agent_models, agent_recall
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture


class WorkEffectContext(TestCase):
    def check_effect(self, *, iterative, function, same=False, long=None):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        agent.memory(enabled=True)
        with agent.store(write=True) as db:
            agent_inference.grant(db, agent.actor, route=practice.ROUTE, payer="own", calls=12, private=True)
        opts=dict(loop=dict(route=practice.ROUTE,effort="low",steps=3,budget_micros=0)) if iterative else {}
        goal=agent.goal("Check platform requirements",**opts)
        argkey,effect,kind=(("question","Which platform has ALDER-4498?","clarification") if function=="request_input"
                            else ("reason","Stop because source FIR-9527 is missing.","declined"))
        if long=="effect":
            effect="ALDER-4498-"+"q"*1000
        spoken=effect if same else ("CEDAR-1704-"+"n"*1000 if long=="private" else
                                    "Private narration about CEDAR-1704.")
        turn=agent_models.NativeTurn(spoken,dict(id="actual-call",name=function,arguments={argkey:effect}))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))) as model:
            result=agent.run(goal=goal,steps=1) if iterative else agent.run(goal=goal,route=practice.ROUTE,decide=True)
            self.assertEqual(result["state"],"help")
            self.assertEqual(result.get("reason",result.get("text")),effect)
            model.assert_called_once()
        cold=Agent(agent.path)
        ident=f"work:{goal}:0"
        with cold.store() as db:
            exact=agent_recall.exact_record(db,ident,cold,current_work=True)
            self.assertEqual(exact["source_kind"],kind)
            for words in {spoken,effect}:
                self.assertEqual(exact["text"].count(words),1)
                if len(words.encode())<=1000:
                    page=agent_recall.page(db,words,agent=cold,current_work=True)
                    self.assertIn(ident,[r["id"] for r in page["items"]])
            recent,_=agent_context.recent(db,cold,agent_context.PRIVATE)
            row,=[agent_context.payload(r) for r in recent if r["id"]==ident]
            self.assertEqual(row["text"],"" if long=="effect" else effect)
            self.assertEqual(row.get("own_private_text"),None if same or long=="private" else spoken)
            self.assertEqual(bool(row.get("excerpt")),bool(long))
            self.assertEqual(row["audience"],"agent_private")
        independent=cold.goal("Fresh unrelated investigation")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer","Checked.")) as model:
            self.assertEqual(cold.run(goal=independent,route=practice.ROUTE,decide=True)["state"],"completed")
            prompt=model.call_args.args[1]
            row,=[r for r in json.loads(prompt)["your_memory"]["recent_observations"] if r["id"]==ident]
            self.assertEqual(row["text"],"" if long=="effect" else effect)
            self.assertEqual(bool(row.get("excerpt")),bool(long))
            for words in {spoken,effect}:
                self.assertEqual(prompt.count(words),0 if len(words.encode())>1000 else 1)
            if not same and long!="private":
                self.assertEqual(row["own_private_text"],spoken)

    def test_ordinary_request_and_prose(self):
        self.check_effect(iterative=False,function="request_input")

    def test_ordinary_stop_and_prose(self):
        self.check_effect(iterative=False,function="stop_goal")

    def test_iterative_request_and_prose(self):
        self.check_effect(iterative=True,function="request_input")

    def test_iterative_stop_and_prose(self):
        self.check_effect(iterative=True,function="stop_goal")

    def test_identical_prose_and_effect_is_not_duplicated(self):
        self.check_effect(iterative=False,function="request_input",same=True)


    def test_ordinary_effect_can_be_unexcerptable_without_hiding_private_text(self):
        self.check_effect(iterative=False,function="request_input",long="effect")

    def test_iterative_effect_can_be_unexcerptable_without_hiding_private_text(self):
        self.check_effect(iterative=True,function="stop_goal",long="effect")

    def test_private_text_can_be_unexcerptable_without_hiding_effect(self):
        self.check_effect(iterative=True,function="request_input",long="private")
