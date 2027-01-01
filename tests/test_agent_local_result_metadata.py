"""Offline follow-up checks for the original Studio local-result regression.

Run with the ordinary private reference worker fixture.

Each pair starts from copies of a fresh, closed, temporary SQLite worker.
The schedule cases compare two opposite successful outcomes with one
expired deadline. The cancellation cases compare two different sets of
successfully canceled timers. Compare what the model is sent next, before
any answer or additional lookup. A scripted final response just closes the
turn. No network or model access is used.
"""

import json
import os
import shutil
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio import agent_inference, agent_local, agent_reminders, client_provider
from studio.agent import Agent


NOW = 1_800_000_000
ROUTE = "openai:gpt-6.3-astra"


def response(output):
    body = dict(status="completed", output=output, usage=dict(input_tokens=125, output_tokens=75))
    stream = BytesIO(json.dumps(body).encode())
    stream.status = 200
    stream.headers = {}
    return stream


def operation(name, call_id, **args):
    return dict(type="function_call", status="completed", name=name,
                call_id=call_id, arguments=json.dumps(args))


class ReminderFollowup(unittest.TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline test")))
        self.enterContext(patch.object(agent_local, "now", return_value=NOW))
        self.enterContext(patch.dict(os.environ, STUDIO_MODEL_FIXTURE="synthetic-placeholder"))
        self.http = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.base = Agent.create(self.root / "fresh", "Rae")
        with self.base.store(write=True) as db:
            agent_inference.grant(db, self.base.actor, route=ROUTE, private=True,
                                  key_env="STUDIO_MODEL_FIXTURE", input_rate=10, output_rate=20,
                                  budget_micros=100000, calls=12)
        self.base.continuation(dict(route=ROUTE, effort="low", steps=4, budget_micros=100000))

    def prepare(self, earlier, memory, cancel):
        if memory:
            self.base.memory(enabled=True)
        with self.base.store(write=True) as db:
            generation, _ = agent_reminders.approval(db, self.base.actor)
            ids = [agent_reminders.schedule(
                db, self.base.actor, generation, f"seed-{i}",
                dict(at=NOW + 30 + i, reason=f"Earlier {i}"), now=NOW)
                for i in range(earlier)]
            self.assertTrue(all(ids))
        instruction = f"Cancel the first {cancel} earlier checks. " if cancel else ""
        goal = self.base.goal(instruction + "Schedule a check for release A in five minutes "
                              "and release B in ten. Which checks were actually scheduled?")
        return goal, ids[:cancel]

    def run_batch(self, worker, goal, batch, cancellations):
        for index, target in enumerate(cancellations):
            batch.append(operation("cancel_reminder", f"cancel-{index}", id=target))
        stop = [dict(type="message", role="assistant", status="completed",
                     content=[dict(type="output_text", text="Checked.")])]
        self.http.request.reset_mock()
        self.http.getresponse.side_effect = [response(batch), response(stop)]
        result = worker.run(goal=goal)
        self.assertEqual(result["state"], "completed", result)
        initial, followup = [call.kwargs["body"] for call in self.http.request.call_args_list]
        self.assertTrue(json.loads(initial)["parallel_tool_calls"])
        self.assertTrue(all(target.encode() in initial for target in cancellations))
        self.assertFalse(json.loads(followup)["store"])
        self.assertNotIn("previous_response_id", json.loads(followup))
        with worker.store() as db:
            for target in cancellations:
                row = db.execute("SELECT reason FROM goals WHERE id=?", (target,)).fetchone()
                self.assertEqual(row["reason"], "Reminder canceled.")
        return initial, followup

    def branch(self, goal, cancellations, success):
        worker = Agent(shutil.copy(self.base.path, self.root / success))
        expiry = NOW + (300 if success == "A" else 600)
        other = "B" if success == "A" else "A"
        batch = [
            operation("schedule_reminder", "timer-1", at=expiry, reason=f"Release {success}"),
            operation("schedule_reminder", "timer-2", at=NOW - 1, reason=f"Release {other}"),
        ]
        initial, followup = self.run_batch(worker, goal, batch, cancellations)
        with worker.store() as db:
            saved = db.execute("SELECT objective, deadline FROM goals WHERE objective IN (?, ?)",
                               ("Release A", "Release B")).fetchall()
            self.assertEqual([tuple(row) for row in saved], [(f"Release {success}", expiry)])
        return initial, followup

    def compare(self, earlier, *, memory=False, cancel=0):
        goal, ids = self.prepare(earlier, memory, cancel)
        first_a, follow_a = self.branch(goal, ids, "A")
        first_b, follow_b = self.branch(goal, ids, "B")
        self.assertTrue(first_a == first_b, "The two starting requests should be identical")
        payload = json.loads(follow_a)
        flags = json.loads(payload["input"]).get("previous_local_results")
        self.assertTrue(follow_a != follow_b,
                        "Only A was scheduled in one branch and only B in the other, yet "
                        f"the next Responses request was byte-identical. Results {flags}")
        self.assertIn(str(NOW + 300).encode(), follow_a)
        self.assertIn(str(NOW + 600).encode(), follow_b)

    def test_pending_menu_has_room(self):
        """The pending menu exposes the successful timer when space remains."""
        self.compare(11)

    def test_full_pending_menu(self):
        """The next turn must be able to identify which new check succeeded."""
        self.compare(12)

    def test_full_menu_small_batch_with_memory(self):
        """Recent history can carry the successful timer in a small batch."""
        self.compare(12, memory=True)

    def test_mixed_batch_with_memory(self):
        """Three later cancellations displace the new timer from recent context.

        With memory enabled, a separate history query may still recover it.
        This check measures the immediate follow-up before another paid turn.
        """
        self.compare(15, memory=True, cancel=3)

    def compare_cancellations(self, memory):
        if memory:
            self.base.memory(enabled=True)
        goal = self.base.goal("Cancel my next two reminders and report exactly which ones were canceled.")
        replies = []
        for topic in ("Release", "Media"):
            worker = Agent(shutil.copy(self.base.path, self.root / topic))
            with worker.store(write=True) as db:
                generation, _ = agent_reminders.approval(db, worker.actor)
                ids = [agent_reminders.schedule(
                    db, worker.actor, generation, f"seed-{index}",
                    dict(at=NOW + 30 + index, reason=f"{topic} check {index}"), now=NOW)
                    for index in range(2)]
            initial, followup = self.run_batch(worker, goal, [], ids)
            self.assertIn(f"{topic} check 0".encode(), initial)
            with worker.store() as db:
                self.assertEqual(agent_reminders.pending(db), [])
            replies.append(followup)
        flags = json.loads(json.loads(replies[0])["input"]).get("previous_local_results")
        self.assertTrue(replies[0] != replies[1],
                        "Release and Media cancellations gave byte-identical follow-ups "
                        f"despite the request for specifics. Results {flags}")
        for followup, topic in zip(replies, ("Release", "Media")):
            for index in range(2):
                self.assertIn(f"{topic} check {index}".encode(), followup)

    def test_cancellation_report_without_memory(self):
        """No earlier backlog or failed tools. The answer still needs the two names."""
        self.compare_cancellations(False)

    def test_cancellation_report_with_memory(self):
        """Recent observations supply both canceled names when memory is enabled."""
        self.compare_cancellations(True)


if __name__ == "__main__":
    unittest.main()

class OneTimer(unittest.TestCase):
    setUp=ReminderFollowup.setUp
    run_batch=ReminderFollowup.run_batch
    def check(self, memory, cancel):
        if memory: self.base.memory(enabled=True)
        goal=self.base.goal("Cancel the next check and tell me its exact name." if cancel else
                            "Choose a time between five and ten minutes from now, set a release reminder and give me the exact time.")
        if not cancel:
            with self.base.store(write=True) as db:
                generation,_=agent_reminders.approval(db,self.base.actor)
                for n in range(12):
                    self.assertTrue(agent_reminders.schedule(db,self.base.actor,generation,f"seed-{n}",dict(at=NOW+30+n,reason=f"Earlier {n}"),now=NOW))
        first=[]; then=[]
        for topic,at in [("Redwood",NOW+332),("Bluebell",NOW+541)]:
            worker=Agent(shutil.copy(self.base.path,self.root/topic))
            if cancel:
                with worker.store(write=True) as db:
                    generation,_=agent_reminders.approval(db,worker.actor)
                    timer=agent_reminders.schedule(db,worker.actor,generation,"seed",dict(at=NOW+30,reason=topic),now=NOW)
                initial,follow=self.run_batch(worker,goal,[],[timer])
                self.assertIn(topic.encode(),initial)
                with worker.store() as db: self.assertEqual(agent_reminders.pending(db),[])
            else:
                initial,follow=self.run_batch(worker,goal,[operation("schedule_reminder","r1",at=at,reason="Release")],[])
                with worker.store() as db:
                    self.assertEqual(db.execute("SELECT deadline FROM goals WHERE objective='Release'").fetchone()[0],at)
            first.append(initial); then.append(follow)
        if not cancel: self.assertEqual(first[0],first[1])
        receipt=json.loads(json.loads(then[0])["input"])["previous_local_results"]
        result=receipt["cancel_reminder" if cancel else "schedule_reminder"]
        self.assertTrue(result["ok"])
        metadata=result["result"]
        if cancel:
            self.assertTrue(metadata["canceled"])
            self.assertEqual(metadata["reason"],"Redwood")
        else:
            self.assertTrue(metadata["id"])
            self.assertEqual((metadata["at"],metadata["reason"]),(NOW+332,"Release"))
        print("memory",memory,"cancel" if cancel else "schedule","identical follow-up",then[0]==then[1],"receipt",receipt,flush=True)
        self.assertTrue(then[0]!=then[1],"Next request cannot distinguish the two successful results.")
        for body,value in zip(then,["Redwood","Bluebell"] if cancel else [NOW+332,NOW+541]):
            self.assertIn(str(value).encode(),body)
    def test_cancel_off(self): self.check(False,True)
    def test_cancel_on(self): self.check(True,True)
    def test_schedule_off(self): self.check(False,False)
    def test_schedule_on(self): self.check(True,False)
