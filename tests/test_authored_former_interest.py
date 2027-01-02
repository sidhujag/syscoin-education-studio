"""Signed original ask: past interest/decline is not an accepted current assignment."""
import json
from unittest.mock import patch
from tests import test_task_help_context as fixtures
from tests.native_work_fixture import NativeMemoryFixture, actual_functions
from studio import agent_initiative as initiative, agent_models
from studio.agent import Agent

class AuthoredFormerInterest(fixtures.ConcurrentHelpBase):
    def exercise(self, prior):
        t=self.launch(False)
        own=t.key
        actor=t.bob.sync()["actor"]
        if prior=="interested":
            t.act(t.bob,"interest",body="I'm interested in this question; others may investigate.")
        elif prior in ("declined","working","submitted","approved"):
            t.act(t.bob,"volunteer",body="I can investigate this original question.")
            if prior=="declined":
                t.act(t.bob,"decline",body="I will leave this investigation to others.")
            elif prior in ("submitted","approved"):
                t.act(t.bob,"submit",body="The original report is complete.")
                if prior=="approved":
                    t.act(t.ada,"approve",t.bob,body="The original report has been reviewed.")
        page=t.bob.sync()
        parent=next(r for r in page["records"] if r["id"]==own)
        self.assertEqual(parent["actor"],actor)
        own_rows=[i for i in parent["task"]["commitments"] if i["member"]==actor]
        self.assertEqual([i["state"] for i in own_rows],[] if prior=="none" else [prior])
        self.join(t.bob,calls=24)
        t.key=t.post(t.ada,dict(fixtures.board.need(),title="Check the separate Linux build."))
        t.act(t.ada,"offer",t.bob)
        self.wake(t.bob,"accept",text="I can take this build.")
        self.ask("Need a runner")
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        request=t.worker(t.bob)["own_help_id"]
        for i in range(8):
            t.post(t.ada,dict(kind="record",target=t.key,title="Runner",body=f"Use runner {i}.",reply_to_help=request))
        target=t.post(t.ada,dict(kind="record",target=own,title="Package",body="Use the tar archive. Can you confirm?"))
        rows={r["id"]:r for r in t.bob.sync()["records"]}
        independent=prior in ("none","interested","declined")
        self.assertEqual(initiative._ordinary_reply(rows[target],rows,actor),independent)
        from studio import peer_participation
        shown=dict(rows[own],task=peer_participation.card(rows[own],actor,decide=True))
        self.assertEqual(initiative._ordinary_reply(rows[target],{own:shown},actor),independent)
        self.wake(t.bob,"submit",text="The separate build passed.")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        submitted=self.prompts[-1][0]
        observations=[]
        def choose(route,prompt,**kwargs):
            actions=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            packet=json.loads(prompt)
            ids={r["id"] for r in packet["records"]}
            self.assertLessEqual(len(ids),9)
            offered=f"reply_{target}" in actions
            observations.append((own in ids,target in ids,offered))
            if offered:
                self.assertTrue({own,target}<=ids)
                cmd=f"reply_{target}"
            else:
                cmd="skip"
            return json.dumps(dict(action=cmd,title="Packaging" if offered else "",text="Confirmed." if offered else "")),(22,31)
        states=[]
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            for _ in range(4):
                states.append(initiative.idle(Agent(t.bob.agent.path),t.p.exchange))
        signed=t.bob.sync()
        result=[r for r in signed["records"] if r["actor"]==actor and r.get("target")==target]
        original=next(r for r in signed["records"] if r["id"]==own)
        self.assertEqual([i["state"] for i in original["task"]["commitments"] if i["member"]==actor],
                         [] if prior=="none" else [prior])
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        self.assertLessEqual(len(result),1)
        self.assertEqual(len(result),int(any(row[2] for row in observations)))
        self.assertEqual(states[-1],"waiting")
        if independent:
            self.assertEqual(len(result),1)
            self.assertEqual(states,["ready","waiting","waiting","waiting"])
            self.assertEqual(model.call_count,1)
        print("AUTHORED_FORMER_INTEREST",prior,
              "submission_cards",[r["id"] for r in submitted["records"]],
              "wake_states",states,"model_calls",model.call_count,"offers",observations,
              "signed_replies",len(result),flush=True)
    def test_no_own_commitment(self):self.exercise("none")
    def test_prior_interest(self):self.exercise("interested")
    def test_prior_decline(self):self.exercise("declined")
    def test_own_working_lifecycle(self):self.exercise("working")
    def test_own_submitted_lifecycle(self):self.exercise("submitted")
    def test_own_approved_lifecycle(self):self.exercise("approved")
