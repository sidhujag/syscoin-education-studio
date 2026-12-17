"""A scheduled Spanish tutorial and its independent repeat, using only local fixtures."""
from fractions import Fraction
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_identity, cloud_readings, org_learning, org_projects, org_runtime, org_store as store
from tests import test_developer_fortnight as journey


TOPIC = "Spanish network tutorial"
SUCCESSOR = "community-spanish"


class CohortSuccessor(TestCase):
    def setUp(self):
        self.f = f = journey.DeveloperFortnight()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.readers = [cloud_identity.Principal(f"repeat{i}@example.invalid", "viewer",
                        f.owner.expires_at, f.owner.fresh_until) for i in range(6)]
        f.config.viewers += tuple(person.email for person in self.readers)
        self.enterContext(patch.dict("os.environ", STUDIO_PUBLIC_READINGS="1"))
        self.enterContext(patch.object(cloud_readings, "_github", return_value=([], "", 0)))
        self.enterContext(patch.object(cloud_readings.observations, "_read",
            side_effect=lambda host, *_: [hex(57057 if host == "rpc-zk.tanenbaum.io" else 5700), hex(1841)]))
        # Reuse consent, hosted turn, schema and clock checks. Change the
        # scripted choices, leaving actor selection to process_one.
        f.tick, f.team_move, f.study_move = self.tick, self.marketing, self.study
        self.artifact = self.first = None
        self.chain = []
        self.panels = []

    def tick(self):
        f = self.f
        if not self.artifact:
            f.swarm.org_shutdown = Event()
            cloud_readings.tick(f.service, clock=lambda: f.now)
        org_runtime.process_one(f.swarm, clock=lambda: f.now)
        f.now += 600

    def marketing(self, actor, ctx, answer):
        def request(sender):
            return any(m["sender"] == sender and m["title"] == TOPIC for m in ctx["messages"])

        if actor in ("editorial", SUCCESSOR):
            answer["revisit_minutes"] = 60
        if self.artifact:
            return
        card = next((p for p in ctx["projects"] if p["title"] == TOPIC), None)
        if actor == "coordinator" and not self.chain and any("selecting the test network" in issue["title"]
                                                             for issue in ctx.get("daily_cases", ())):
            answer["messages"] = [dict(to="marketing", subject=TOPIC, body="Clarify network selection in Spanish.")]
        elif actor == "marketing" and request("coordinator"):
            answer["messages"] = [dict(to="editorial", subject=TOPIC, body="Prepare and review a short tutorial.")]
        elif actor == "editorial" and request("marketing"):
            answer["project"].update(action="create", title=TOPIC, lead_id="changes", status="active",
                                     body="Check Genesis in the network reader. Name it in the Spanish guide.")
        elif actor == "changes" and card and not card.get("work_id"):
            if not ctx.get("last_read"):
                answer.update(read="zksys", revisit_minutes=10)
            else:
                self.assertIn("57057", ctx["last_read"]["body"])
                answer["deliverable"].update(kind="brief", title="Selección de red", body=journey.GUIDE)
                answer["project"].update(action="update", id=card["id"], attach_work=-1,
                                         body="Both network identifiers are explicit. Please review.")
        elif actor == "editorial" and card and card.get("work_id") and card["status"] != "done":
            draft = ctx["my_work"]["inspect"]
            self.assertEqual((draft["id"], draft["body"]), (card["work_id"], journey.GUIDE))
            answer["project"].update(action="update", id=card["id"], status="done",
                                     body="The named network matches the cached reading.")
        else:
            return
        self.chain.append(actor)

    def study(self, actor, ctx):
        info = ctx["experiments"]
        task = info.get("task")
        if not task:
            group = next((g for g in info.get("cohorts", ()) if "return_7d" in g["metrics"]), None)
            if not group:
                return "none"
            if actor == "editorial" and not info.get("methods"):
                card = next(p for p in ctx["projects"] if p["title"] == TOPIC)
                ref = f"project:{card['id']}/work:{card['work_id']}/v:{card['work_version']}"
                self.assertEqual((card["status"], ref), ("done", self.artifact))
                return dict(action="propose", title=TOPIC, subject=group["subject"], source="community",
                            hypothesis="Naming the chain improves week-two returns.", metric="return_7d",
                            method="Compare deliberate week-two returns against the original Spanish label.",
                            tools=["zksys"], cases=["Genesis 57057", "Tanenbaum NEVM 5700"],
                            minimum=5, threshold=10, stop_rule="Stop if the tutorial changes.", stop_loss=None,
                            artifact=ref, consequential=True, budget_micros=None, prior_id=0,
                            lead_id="changes", collaborators=["marketing"])
            if actor == SUCCESSOR and info.get("methods"):
                method = next(m for m in info["methods"] if group["subject"] in m["subjects"])
                for key in ("id", "revision", "receipt", "subject", "baseline_subject", "artifact",
                            "method_version", "metric", "method", "threshold", "exposure"):
                    self.assertEqual(method[key], self.first[key])
                for side in ("baseline", "observed"):
                    for key in ("numerator", "denominator", "missing"):
                        self.assertEqual(method[side][key], self.first[side][key])
                self.assertTrue(method["verified"] and method["meets_threshold"])
                return dict(action="reuse", prior_id=method["id"], subject=group["subject"], budget_micros=None)
            return "none"
        if task["step"] == "start":
            self.assertEqual((actor, task["required_reviews"]), ("coordinator", 2))
            return dict(action="start", reviewers=[i for i in task["candidates"] if i != SUCCESSOR][:2])
        if task["step"] == "review":
            self.assertNotIn("meets_threshold", task)
            before, after = task["baseline"], task["observed"]
            delta = (Fraction(after["numerator"], after["denominator"])
                     - Fraction(before["numerator"], before["denominator"]))
            return dict(action="review", change_bp=round(10_000 * delta),
                        finding="met" if 100 * delta >= task["threshold"] else "missed",
                        reason="Checked confirmed returns across two equal observation windows.")
        self.assertEqual((actor, task["step"]), ("coordinator", "decide"))
        self.assertTrue(task["verified"] and task["artifact_verified"])
        self.panels.append(task["comparison"])
        if task["meets_threshold"]:
            return dict(action="decide", decision="adopt", reason="Returns cleared the target.", share=True,
                        lesson="Repeat this Spanish tutorial in another consenting group.")
        return dict(action="decide", decision="reject", reason="The repeat missed the target.", share=True,
                    lesson="The stronger first result did not repeat with these readers.")

    def window(self, people, text, baseline, returns):
        f = self.f
        start = f.now
        f.trial = people
        group = f.enroll(people, text, baseline)
        f.restart()
        f.until(lambda: f.study().get("subject") == group and f.study()["status"] == "running")
        active = f.study()
        self.assertTrue(active["predeclared"] and active["artifact_verified"])
        self.assertEqual((active["artifact"], active["baseline_subject"]), (self.artifact, baseline))
        if self.first:
            with self.assertRaises(store.Conflict):
                f.send(people[0], "confirm_tutorial", scope=self.first_scope, confirmed=True)
        else:
            self.first_scope = f.member(people[0])["tutorial"]["scope"]
        f.read_tutorial(fresh=True)
        f.attempts(people, 1)
        f.finish_window(start, people, returns)
        f.until(lambda: f.study()["decision"] in ("adopt", "reject"))
        f.restart()
        result = f.study()
        self.assertTrue(result["shared"] and result["verified"])
        voters = {v["actor"] for v in result["reviewers"] if v["current"]}
        self.assertEqual(len(voters), 2)
        self.assertTrue(voters.isdisjoint({result["lead_id"], result["proposer_id"], *result["collaborators"]}))
        self.assertEqual(result["comparison"], self.panels[-1])
        self.assertEqual(result["comparison"]["differences"], ["tutorial text"])
        for side, count in (("baseline", 2), ("observed", returns)):
            sample = result["comparison"][side]
            self.assertEqual(sample["return_7d"], dict(numerator=count, denominator=6, missing=0))
            self.assertIsNone(sample["cost_micros"])
        self.assertEqual((result["exposure"]["revision"], result["exposure"]["numerator"],
                          result["exposure"]["denominator"]), (1, returns, 6))
        return result

    def test_scheduled_tutorial_then_voluntary_repeat_and_withdrawal(self):
        f = self.f
        baseline = f.enroll(f.control, journey.CONTROL)
        f.attempts(f.control, 4)
        f.obstacle()
        f.until(f.approved)
        self.assertEqual(self.chain, ["coordinator", "marketing", "editorial", "changes", "changes", "editorial"])
        with store.database(f.path) as db:
            work, = db.execute("""SELECT w.*,p.id project,p.manager_id FROM org_work w
                               JOIN org_projects p ON p.work_id=w.id WHERE p.status='done'""")
            self.assertTrue(org_projects.confirmed(db, work["project"], work["id"]))
        self.assertEqual((work["member_id"], work["manager_id"], work["body"]), ("changes", "editorial", journey.GUIDE))
        self.assertEqual(json.loads(work["sources"])[0]["url"], cloud_readings.observations._NETWORKS["zksys"][3])
        self.artifact = f"project:{work['project']}/work:{work['id']}/v:{work['version']}"
        f.finish_window(journey.START, f.control, 2)
        original = f.trial
        first = self.first = self.window(original, work["body"], baseline, 5)
        self.assertEqual((first["proposer_id"], first["lead_id"], first["decision"]), ("editorial", "changes", "adopt"))
        second = self.window(self.readers, work["body"], baseline, 1)
        self.assertEqual((second["proposer_id"], second["lead_id"], second["collaborators"]), (SUCCESSOR, SUCCESSOR, []))
        self.assertEqual((second["decision"], second["method_use"], second["reused_from"]),
                         ("reject", "observed", first["id"]))
        self.assertEqual(second["adoption"], {k: first[k] for k in ("id", "revision", "receipt")})
        self.assertNotEqual(first["receipt"], second["receipt"])
        self.assertNotEqual(first["subject"], second["subject"])
        for key in ("method_version", "method_digest", "artifact", "work_pin", "baseline_subject", "control_pin", "baseline"):
            self.assertEqual(second[key], first[key])
        self.assertEqual(second["exposure"]["prior"], dict(study=first["id"], method_version=1,
                                                           numerator=5, denominator=6))
        review = ["start", "review", "review", "decide"]
        self.assertEqual([op for _, op in f.moves], ["propose", *review, "reuse", *review])
        self.assertEqual(f.moves[5], (SUCCESSOR, "reuse"))
        f.send(original[0], "withdraw")
        f.restart()
        f.tick()
        f.restart()
        with store.database(f.path) as db:
            rows = org_learning.view(db, f.now)
            self.assertEqual([row["status"] for row in rows], ["withdrawn", "withdrawn"])
            self.assertFalse(any("comparison" in row or "exposure" in row for row in rows))
            self.assertFalse(org_learning.lessons(db, f.now))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns WHERE status!='completed'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE member_id='owner' AND kind!='control'").fetchone())
