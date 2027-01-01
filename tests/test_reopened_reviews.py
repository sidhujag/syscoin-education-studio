"""Signed board checks against a disposable local PostgreSQL workspace.

Run from the repository with STUDIO_TEST_PG_URL set to an isolated loopback
test server and this directory on PYTHONPATH. Only inference is scripted.
These assertions ask whether pending choices reach the worker. They do not
require it to approve, retry prior text or initiate additional spending.
"""
import json
import unittest
from unittest.mock import patch
from studio import agent_initiative as initiative, agent_models
from studio.agent import Agent
from tests import test_peer_tasks as board
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class Reopen(unittest.TestCase):
    def setUp(self):
        self.t = setup_fixture(self, board.Tasks())

    def check(self, team, contribution, *, replace=False, failure=False, paired=False):
        t = self.t
        if team:
            t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="close-public")
            t.key = t.post(t.bob, board.need(audience="team"))
        people = [t.bob] if not paired else [t.bob,t.ada]
        outputs = []
        for i, peer in enumerate(people):
            if contribution:
                outputs.append(t.post(peer,dict(board.recipe(t.key),body=f"Build log {i}.")))
            else:
                t.act(peer,"volunteer")
                t.act(peer,"submit",body="Build passed.")
        initiative.volunteer(t.p.agent,operation="reviews",objective=board.placement.GOAL,
                             focus="Review submitted work",calls=8,transport=t.p.exchange,oversee=True)
        choices = []
        mode = "approve"
        def choose(route,prompt,**kwargs):
            packet = json.loads(prompt)
            card = next(c for c in packet["records"] if c["id"]==t.key)
            cmd = f"{mode}_{t.key}"
            self.assertIn(cmd,actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"])
            member = card["task"]["offers"][mode][0]
            choices.append((mode,member))
            return json.dumps(dict(action=cmd,title=member,text=f"Checked work on pass {len(choices)}.")),(22,31)
        def wake():
            return initiative.idle(Agent(t.p.agent.path),t.p.exchange)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            for i in range(len(people)):
                self.assertEqual(wake(),"ready")
            self.assertEqual(t.view(t.aster)["state"],"approved")
            self.assertEqual(wake(),"waiting")
            self.assertEqual(len(choices),len(people))
            if failure:
                for i, key in enumerate(outputs):
                    other = t.ada if people[i] is t.bob else t.bob
                    t.post(other, board.evidence(key,"fail",f"Linux-{i}"))
                mode="changes"
            else:
                t.act(t.ada,"duplicate",body="Already tracked?")
                self.assertEqual(t.view(t.aster)["state"],"duplicate")
                t.act(t.ada,"useful",body="This is for a different platform.")
            if replace:
                if contribution:
                    t.post(t.bob, dict(board.recipe(t.key,replaces=outputs[0]), body="Revised build log."))
                else:
                    t.act(t.ada,"changes",t.bob)
                    t.act(t.bob,"submit",body="Revised build report.")
            current = t.view(t.aster)
            self.assertEqual(current["state"],"submitted")
            self.assertNotIn("review_id",current["commitments"][0])
            self.assertEqual(len(current["offers"][mode]),len(people))
            if failure:
                self.assertNotIn("approve",current["offers"])
            polls = [wake() for _ in range(len(people)+1)]
            final = t.view(t.aster)
            print(self._testMethodName,"initially approved",len(people),"reopened actions", mode,
                  len(current["offers"][mode]),"polls",polls,"new decisions",len(choices)-len(people),
                  "final", [item["state"] for item in final["commitments"]], flush=True)
            self.assertEqual(polls,["ready"]*len(people)+["waiting"])
            self.assertEqual(len(choices),2*len(people))
            self.assertEqual([item["state"] for item in final["commitments"]],
                             (["changes"] if failure else ["approved"])*len(people))

    def test_public_submission(self): self.check(False,False)
    def test_team_submission(self): self.check(True,False)
    def test_public_contribution(self): self.check(False,True)
    def test_team_contribution(self): self.check(True,True)
    def test_public_submission_replaced(self): self.check(False,False,replace=True)
    def test_team_submission_replaced(self): self.check(True,False,replace=True)
    def test_public_contribution_replaced(self): self.check(False,True,replace=True)
    def test_team_contribution_replaced(self): self.check(True,True,replace=True)
    def test_public_negative(self): self.check(False,True,failure=True)
    def test_team_negative(self): self.check(True,True,failure=True)
    def test_public_pair_negative(self): self.check(False,True,failure=True,paired=True)
    def test_team_pair_negative(self): self.check(True,True,failure=True,paired=True)
