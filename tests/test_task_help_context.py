"""Signed, isolated shared-board help context on disposable loopback PostgreSQL.

Same environment as signed_review.py. Only inference is scripted. These cases
check what a model can see on an already authorized turn. They do not require
an extra wake, a private message or publication to a different audience.
"""
import json
import unittest
from unittest.mock import patch
from studio import agent_initiative as initiative, agent_models, agent_inference as ai
from studio.agent import Agent
from tests import test_peer_tasks as board
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class SignedHelp(unittest.TestCase):
    def check(self, team, standing, pinned=False):
        t = setup_fixture(self, board.Tasks())
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        for client in (t.ada,t.bob):
            agent=client.agent
            with agent.store(write=True) as db:
                ai.grant(db,agent.actor,route="llama:test",private=True)
            agent.prefer("llama:test")
            if client is t.bob and standing:
                agent.continuation(dict(route="llama:test",effort="low",steps=5,budget_micros=0))
            initiative.volunteer(agent,operation="participate",objective=board.placement.GOAL,
                                 focus="Diagnose a build",calls=8,transport=t.p.exchange,oversee=client is t.ada)
        t.act(t.ada,"offer",t.bob)
        progress = dict(next_action="Run tests", wake_reason="When ready", evidence_outstanding="Log",
                        blockers="Need quota", intervention=dict(when="Now",requested=True))
        captures=[]
        def wake(client,step="skip",title="",text=""):
            def choose(route,prompt,**kwargs):
                actions=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
                captures.append((prompt,actions))
                cmd=f"{step}_{t.key}" if step!="skip" else "skip"
                if cmd!="skip":
                    self.assertIn(cmd,actions)
                return json.dumps(dict(action=cmd,title=title,text=text)),(22,31)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
                return initiative.idle(Agent(client.agent.path),t.p.exchange)
        self.assertEqual(wake(t.bob,"accept",text="I will check the build."),"ready")
        self.assertEqual(wake(t.bob,"update_continue",text=dict(
            body="Which runner has spare quota?",progress=progress)),"ready")
        self.assertTrue(t.view(t.ada)["commitments"][0]["help_id"])
        self.assertEqual(wake(t.ada,"reply",title="Runner",text="Use runner cobalt for builds."),"ready")
        reply, = [r for r in t.bob.sync()["records"] if r["kind"]=="record" and r["target"]==t.key]
        self.assertEqual(reply["actor"],t.ada.sync()["actor"])
        self.assertEqual(reply["audience"],"team" if team else "studio")
        self.assertIn("cobalt",reply["body"])
        if pinned:
            with t.bob.agent.store() as db:
                active=db.execute("SELECT previous,approval FROM peer_initiative WHERE operation='participate'").fetchone()
            cfg=json.loads(active["approval"])
            previous=active["previous"]
            opts=dict(isolate_work=standing)
            original=initiative._snapshot(t.bob,cfg,previous,"participate",**opts)
            card=json.loads(original[1])["records"][0]
            self.assertEqual(card["id"],t.key)
            saved=card["discussion"]
            self.assertEqual([item["id"] for item in saved],[reply["id"]])
            self.assertEqual(saved[0]["body"],reply["body"])
            self.assertEqual(saved[0]["actor"],reply["actor"])
            # One later authorized related reply is not a change to the
            # existing reserved decision. A separate eligible read may see it.
            extra=t.post(t.ada,dict(kind="record",target=t.key,title="Another update",
                                   body="The alternative runner is silver."))
            unrelated=t.post(t.ada,board.need())
            irrelevant=t.post(t.ada,dict(kind="record",target=unrelated,title="Other need",
                                        body="Do not mix in this unrelated task."))
            recheck=dict(opts,recheck=t.key,pinned_discussion=saved)
            self.assertEqual(initiative._snapshot(t.bob,cfg,previous,"participate",**recheck),original)
            next_view=initiative._snapshot(t.bob,cfg,previous,"participate",**opts)
            next_card=json.loads(next_view[1])["records"][0]
            self.assertEqual([item["id"] for item in next_card["discussion"]],[extra,reply["id"]])
            self.assertNotIn(str(irrelevant),[str(item["id"]) for item in next_card["discussion"]])
            t.ada.withdraw(reply["id"],grant=t.ada.sync()["grant"],operation="withdraw-help-reply",
                           reason="The earlier runner is unavailable.")
            retired=initiative._snapshot(t.bob,cfg,previous,"participate",**recheck)
            self.assertNotEqual(retired,original)
            self.assertNotIn("cobalt",retired[1])
            self.assertNotIn("silver",retired[1])
            return
        self.assertEqual(wake(t.bob),"ready")
        prompt,actions=captures[-1]
        self.assertIn(f"submit_{t.key}",actions)
        if standing:
            self.assertIn(f"work_{t.key}",actions)
        followup=wake(t.bob)
        later="cobalt" in captures[-1][0] if followup=="ready" else None
        if followup=="ready":
            self.assertEqual(wake(t.bob),"waiting")
        print(self._testMethodName,"signed reply visible to assignee",True,
              "in requested work turn", "cobalt" in prompt,"later poll",followup,
              "in later prompt",later,flush=True)
        self.assertIn("cobalt",prompt)

    def test_team(self): self.check(True,False)
    def test_public(self): self.check(False,False)
    def test_team_standing(self): self.check(True,True)
    def test_public_standing(self): self.check(False,True)

    def test_team_exact_pinned_sources(self): self.check(True,False,True)
    def test_public_exact_pinned_sources(self): self.check(False,True,True)
