"""Two synthetic cohorts on a compressed clock, with a real workspace and scheduler."""
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_identity, cloud_learning, cloud_readings, model, organization, org_community, org_compute, org_fleet
from studio import org_learning, org_projects, org_rpc_benchmark as rpc, org_runtime, org_store as store
from tests.hosted_fixture import hosted


START = 1_800_000_000
WEEK = 7 * store.DAY
CONTROL = "Elige la red de pruebas y comprueba el identificador en el ejemplo sin conexión."
GUIDE = ("Elige zkSYS Genesis (57057) para este ejemplo, no Tanenbaum NEVM (5700). "
         "Comprueba el identificador en el ejemplo sin conexión.")
QUESTION = "Pregunta privada sobre mi primer ejemplo."
DETAIL = "El nombre de la red se confunde con el número de cadena."
REPLY = "¿Te ayuda ver el nombre completo de la red junto al identificador de cadena?"
PROJECT = "Spanish Genesis quickstart"
LAB = "zksys-lab"
MANAGER = "developer-experiments"
ROOT = Path(__file__).resolve().parents[1]


def cold_board():
    """Read the saved result from another interpreter, with no worker or provider."""
    with patch("socket.socket.connect", side_effect=AssertionError("Offline fixture only")), \
         patch("socket.getaddrinfo", side_effect=AssertionError("Offline fixture only")), \
         store.database(Path(sys.argv[1])) as db:
        now = int(sys.argv[2])
        board = cloud_learning.view(db, now)
        print(json.dumps([board["studies"], board["costs"]["studies"],
                          [r["receipt"] for r in org_learning.lessons(db, now)]]))


class DeveloperFortnight(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api"}, clear=True))
        for name in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(name, side_effect=AssertionError("Offline fixture only")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workspace"
        self.now = START
        expiry = START + 60 * store.DAY
        self.owner = cloud_identity.Principal("owner@example.invalid", "owner", expiry, expiry)
        viewers = [cloud_identity.Principal(f"dev{i}@example.invalid", "viewer", expiry, expiry)
                   for i in range(13)]
        self.config = SimpleNamespace(owner=self.owner.email, viewers=tuple(p.email for p in viewers))
        self.control, self.trial, self.decline = viewers[:6], viewers[6:12], viewers[12]
        self.requests = 0
        self.moves = []
        self.executions = []
        self.restart()
        with store.database(self.path) as db:
            version = store.settings(db)["version"]
        organization.act(self.swarm, dict(action="start", request_id="fortnight-start",
                         budget=96, version=version, testnet=False), now=self.now)

    def restart(self):
        store.init(self.path, self.now)
        self.swarm = hosted(self.path, ROOT / "sources")
        self.swarm.org_api_request = Mock(side_effect=self.provider)
        self.swarm.org_api_model = "test-hosted"
        self.swarm.org_cloud_engineering = True
        self.swarm.org_community_viewers = lambda: self.config.viewers
        self.service = SimpleNamespace(swarm=self.swarm, config=self.config)

    def projects(self, person):
        return org_community.route(self.service, person, now=self.now)["projects"]

    def member(self, person):
        people = self.projects(person)[0]["members"]
        self.assertEqual(len(people), 1)
        return people[0]

    def send(self, person, action, *, owner=False, **values):
        if action != "invite":
            member = self.member(person)
            values.update(member=member["id"], revision=member["revision"])
            if action in ("ask_lead", "exchange_detail", "approve_exchange", "confirm_exchange"):
                post = member["posts"][0]
                values.update(post=post["id"], scope=post["exchange"]["scope"])
        self.requests += 1
        req = dict(action=action, request_id=f"fortnight-{self.requests:05}", **values)
        actor = self.owner if owner else person
        result = org_community.route(self.service, actor, req, now=self.now)
        # Replay the exact request, including its original revision, after a lost acknowledgement.
        self.assertEqual(result, org_community.route(self.service, actor, req, now=self.now))
        return result["projects"]

    def enroll(self, people, brief, prior=None):
        project = None
        for person in people:
            invite = dict(project=project) if project else dict(label="Prueba de desarrollo",
                      brief=brief, kind="es-zksys", baseline=prior)
            project = self.send(self.owner, "invite", approved=True, email=person.email, **invite)[0]["id"]
            self.assertEqual(self.projects(person)[0]["brief"], brief)
            self.send(person, "join", consent=True, credit="Private alias")
        if prior:
            self.send(self.owner, "invite", approved=True, email=self.decline.email, project=project)
            with self.assertRaises(ValueError):
                self.send(self.decline, "join", consent=False)
            self.assertEqual(self.send(self.decline, "decline"), [])
        return project

    def read_tutorial(self, fresh):
        # Operations collects through its normal poller. The invitation and
        # reader confirmations must not initiate their own endpoint requests.
        def sample(host, calls, deadline):
            self.assertEqual(calls, [("eth_chainId", []), ("eth_blockNumber", [])])
            return [hex(57057 if host == "rpc-zk.tanenbaum.io" else 5700), hex(1841)]

        self.swarm.org_shutdown = Event()
        self.endpoint_at = self.now
        with patch.dict("os.environ", {"STUDIO_PUBLIC_READINGS": "1"}), \
             patch.object(cloud_readings.observations, "_read", side_effect=sample) as reads, \
             patch.object(cloud_readings, "_github", return_value=([], "", 0)):
            self.assertTrue(cloud_readings.tick(self.service, clock=lambda: self.now))
            if not fresh:
                self.now += cloud_readings.ops.STALE_AFTER + 1
            for person in self.trial:
                entry = self.member(person)["tutorial"]
                self.assertEqual(entry["revisions"], [1])
                self.send(person, "confirm_tutorial", scope=entry["scope"], confirmed=True)
                self.assertFalse(self.member(person)["first_action"])
            self.assertEqual(reads.call_count, 2)
        self.assertEqual(self.study()["exposure"]["status"], "pending")

    def attempts(self, people, stops):
        for i, person in enumerate(people):
            self.send(person, "attempt")
            self.send(person, "outcome", step="network" if i < stops else "completed")
        with self.assertRaises(store.Conflict):
            self.send(people[0], "return", confirmed=True)

    def metric(self, name):
        return next(r for r in self.projects(self.owner)[0]["evidence"] if r["metric"] == name)

    def finish_window(self, start, people, count):
        self.assertLess(self.now, start + WEEK)
        self.now = start + WEEK
        self.restart()
        for person in people[:count]:
            self.send(person, "return", confirmed=True)
        with self.assertRaises(store.Conflict):
            self.send(people[0], "return", confirmed=True)
        for person in people[count:]:
            for _ in range(2):
                self.assertFalse(self.member(person)["returned"])
        self.now = start + 2 * WEEK - 1
        row = self.metric("return_7d")
        self.assertEqual((row["recorded"], row["missing"], row["denominator"]), (count, 6, 0))
        if people is self.trial:
            self.assertEqual((self.study()["status"], self.study()["reviewers"]), ("running", []))
        self.now += 1
        self.restart()
        with self.assertRaises(store.Conflict):
            self.send(people[-1], "return", confirmed=True)
        row = self.metric("return_7d")
        self.assertEqual((row["numerator"], row["denominator"], row["missing"]), (count, 6, 0))

    def exchange(self):
        return self.member(self.control[0])["posts"][0]["exchange"]

    def obstacle(self):
        person = self.control[0]
        self.send(person, "question", body=QUESTION)
        self.send(person, "ask_lead", topic="network", consent=True)
        self.until(lambda: self.exchange()["state"] == "invited")
        self.send(person, "exchange_detail", kind="challenge", detail=DETAIL, consent=True)
        self.assertEqual(self.exchange()["state"], "checking")
        self.send(person, "approve_exchange", owner=True, approved=True)
        self.restart()
        self.until(lambda: self.exchange()["state"] == "review")
        self.assertNotIn(REPLY, str(self.projects(person)))
        self.send(person, "approve_exchange", owner=True, approved=True)
        self.assertEqual(self.exchange()["answer"], REPLY)
        self.assertEqual(self.metric("question_resolution")["missing"], 1)
        self.send(person, "confirm_exchange", confirmed=True)
        self.assertEqual(self.metric("question_resolution")["numerator"], 1)

    def provider(self, name, model_name, context, schema, prompt, *, before_send, **options):
        self.assertEqual(name, "organization_turn")
        for item in (QUESTION, "Private alias", "@example.invalid"):
            self.assertNotIn(item, str(context))
        if "audience" in context:
            self.assertEqual(context["language"], "Spanish")
            if "feedback" in context:
                self.assertEqual(context["feedback"], dict(kind="challenge", observation=DETAIL))
                answer = dict(reply=REPLY, revisit_minutes=10)
            else:
                answer = dict(choice="ask", revisit_minutes=10)
        else:
            self.assertNotIn(DETAIL, str(context))
            answer = self.ordinary(context, schema["properties"])
        self.assertTrue(model._matches(answer, schema), (answer, schema["required"]))
        before_send()
        return answer, (30, 20)

    def ordinary(self, ctx, fields):
        actor = ctx["you"]["id"]
        answer = dict(title="Readiness check", report="Waiting for observations.", signal="waiting",
                      focus="Observe the next eligible result.", memory="", outlook="", messages=[],
                      read="", reference="", revisit_minutes=10080,
                      project=dict(action="", id=0, title="", body="", status="", lead_id=""),
                      deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0))
        if "management" in fields:
            answer.update(team_lesson="", management=dict(action="", member_id="", rank="",
                          role="", region="", reason=""))
        if "assessments" in fields:
            answer["assessments"] = [dict(member_id=p["id"], receipt=p["receipt"], outcome="waiting",
                reason="Wait for the full observation period.") for p in ctx["review_cycle"]["reports"]]
        if "compute" in fields:
            answer["compute"] = dict(action="", job=0, purpose="", program="", seed=-1,
                                     fresh=False, inputs=[])
        if actor in ("community-spanish", MANAGER) and self.now < START + 3 * WEEK:
            answer["revisit_minutes"] = 10
        if "study" in fields:
            move = answer["study"] = self.study_move(actor, ctx)
            if move != "none":
                self.moves.append((actor, move["action"]))
        self.team_move(actor, ctx, answer)
        return answer

    def team_move(self, actor, ctx, answer):
        def assigned(sender):
            return any(m["sender"] == sender and m["title"] == PROJECT for m in ctx["messages"])

        if actor == "coordinator" and any("selecting the test network" in c["title"]
                                          for c in ctx.get("daily_cases", ())):
            answer["messages"] = [dict(to="developers", subject=PROJECT,
                body="A contributor stopped at network selection. Check the Genesis example offline.")]
        elif actor == "developers" and assigned("coordinator"):
            answer["messages"] = [dict(to=MANAGER, subject=PROJECT,
                body="Test both network configurations. Prepare a Spanish guide for review.")]
        elif actor == MANAGER and assigned("developers") and not ctx["projects"]:
            answer["project"].update(action="create", title=PROJECT, lead_id=LAB, status="active",
                 body="Compare the two settings on the synthetic reader. Explain the choice in Spanish.")
        elif actor in (MANAGER, LAB):
            card = next((p for p in ctx["projects"] if p["title"] == PROJECT), None)
            if not card or card["status"] == "done":
                return
            runs = [r for r in ctx["compute_pool"]["recent"]
                    if r.get("benchmark") == rpc.NAME and r["state"] == "completed"]
            seen = {r["inputs"][0]:r for r in runs if r["actor"] == LAB}
            if actor == MANAGER and card.get("work_id"):
                original = seen[57057]
                repeat = next((r for r in runs if r["actor"] == actor), None)
                if not repeat:
                    draft = ctx["my_work"]["inspect"]
                    self.assertEqual((draft["id"], draft["body"]), (card["work_id"], GUIDE))
                    answer["compute"].update(action="cpu", purpose="Replicate the selected setting",
                                             job=original["id"], fresh=True)
                    return
                self.assertEqual(repeat["replication_of"], original["execution_id"])
                self.assertEqual((repeat["value"], repeat["artifact_sha256"]), (16, original["artifact_sha256"]))
                answer["project"].update(action="update", id=card["id"], status="done",
                    body="The submitted labels match both settings. Repeated the Genesis check offline.")
            elif actor == LAB and not card.get("work_id"):
                if 57057 not in seen:
                    if 5700 in seen:
                        self.assertEqual(seen[5700]["outcome"], "negative")
                    chain = 57057 if 5700 in seen else 5700
                    answer["compute"].update(action="cpu", purpose="Offline Genesis reader",
                        program=rpc.NAME, fresh=True, seed=42, inputs=[chain])
                else:
                    self.assertEqual([seen[c]["value"] for c in (5700, 57057)], [10, 16])
                    answer["deliverable"].update(kind="brief", title="Selección de red", body=GUIDE)
                    answer["project"].update(action="update", id=card["id"], attach_work=-1,
                        body="Compared both synthetic configurations. Please check the revised label.")

    def study_move(self, actor, ctx):
        info = ctx["experiments"]
        task = info.get("task")
        if not task:
            trial = next((c for c in info.get("cohorts", ()) if "return_7d" in c["metrics"]), None)
            if actor != MANAGER or not trial:
                return "none"
            card = next(p for p in ctx["projects"] if p["title"] == PROJECT)
            self.assertEqual(card["status"], "done")
            artifact = f"project:{card['id']}/work:{card['work_id']}/v:{card['work_version']}"
            # Exercise the team schema when offered. Older workers accept solo proposals.
            team = {}
            if "teammates" in info:
                self.assertTrue({LAB, "developers"}.issubset(info["teammates"]))
                team = dict(lead_id=LAB, collaborators=["developers"], tools=[rpc.NAME],
                            cases=["5700 mismatch", "57057 correct", "57057 replication"])
            self.proposed_team = team
            return dict(action="propose", source="community", subject=trial["subject"],
                        title="Name the test network", metric="return_7d",
                        hypothesis="Explicit network labels improve second-week developer follow-up.",
                        method="Compare deliberate returns under the two Spanish quickstart labels.",
                        minimum=5, threshold=10, stop_rule="Stop if the guide becomes unavailable.",
                        stop_loss=None, prior_id=0, artifact=artifact, consequential=True,
                        budget_micros=2_000_000, **team)
        step = task["step"]
        if step == "start":
            self.assertEqual(actor, "coordinator")
            self.assertEqual(task["required_reviews"], 2)
            if self.proposed_team:
                self.assertTrue({LAB, MANAGER, "developers"}.isdisjoint(task["candidates"]))
            return dict(action=step, reviewers=task["candidates"][:2])
        if step == "review":
            self.assertNotIn(actor, ("coordinator", "developers", MANAGER, LAB))
            self.assertNotIn("meets_threshold", task)
            self.assertEqual((task["cost_source"], task["spend_micros"]), ("owner", 1_250_000))
            before, after = task["baseline"], task["observed"]
            old = Fraction(before["numerator"], before["denominator"])
            new = Fraction(after["numerator"], after["denominator"])
            return dict(action=step, finding="met" if 100 * (new-old) >= task["threshold"] else "missed",
                        change_bp=round(10_000 * (new-old)),
                        reason=f"Compared confirmed returns of {old} and {new} over equal windows.")
        self.assertEqual((actor, step), ("coordinator", "decide"))
        self.assertTrue(task["verified"] and task["artifact_verified"])
        panel = task["comparison"]
        self.assertEqual(panel["differences"], ["tutorial text"])
        for side, completed, cost in (("baseline", 2, None), ("observed", 5, 1_250_000)):
            counts = panel[side]
            self.assertEqual(counts["cost_micros"], cost)
            self.assertEqual(counts["attempts"], 6)
            self.assertEqual(counts["onboarding_completion"], dict(numerator=completed, denominator=6, missing=0))
            self.assertEqual(counts["return_7d"]["numerator"], task[side]["numerator"])
            self.assertIsNone(counts["repeat_questions"])  # One private exchange cannot establish a rate.
        self.comparison = panel
        if task["meets_threshold"]:
            return dict(action=step, decision="adopt", share=True, reason="The increase cleared the threshold.",
                        lesson="Keep the explicit network label for this guide and check the next cohort.")
        return dict(action=step, decision="reject", share=True, reason="Confirmed returns fell.",
                    lesson="Better setup completion did not translate into more follow-up visits.")

    def tick(self):
        with store.database(self.path, write=True) as db:
            org_fleet.sample(db, "fixture", 1, "Local CPU", self.now, {}, offer=True)
        org_runtime.process_one(self.swarm, clock=lambda: self.now)
        with store.database(self.path, write=True) as db:
            errors = db.execute("SELECT result, member_id FROM org_turns WHERE status!='completed'").fetchall()
            self.assertEqual([tuple(r) for r in errors], [])
            job = org_compute.exchange(db, self.now, "offline", "cpu", {})
            if "job" in job:
                chain = (5700, 57057, 57057)[len(self.executions)]
                expected = rpc.source(42, chain)
                self.assertEqual(job["program"], expected)
                # Only run the known fixture, never arbitrary code supplied by a worker.
                proc = subprocess.run([sys.executable, "-ISB", "-"], input=expected,
                       text=True, env={}, capture_output=True, check=True, timeout=10)
                org_compute.exchange(db, self.now + 1, "offline", "cpu",
                                     dict(job=job["job"], output=proc.stdout))
                self.executions.append(org_compute.evidence(db, job["job"]))
        self.now += 600

    def until(self, done):
        for _ in range(84):
            if done():
                return
            self.tick()
        self.fail(f"Timed out at {self.now} after {self.moves}")

    def approved(self):
        with store.database(self.path) as db:
            row = db.execute("SELECT id,work_id FROM org_projects WHERE status='done'").fetchone()
            return bool(row and org_projects.confirmed(db, row["id"], row["work_id"]))

    def study(self):
        with store.database(self.path) as db:
            return next(iter(org_learning.view(db, self.now)), {})

    def board(self):
        check = "from tests.test_developer_fortnight import cold_board; cold_board()"
        saved = subprocess.run([sys.executable, "-BS", "-c", check, str(self.path), str(self.now)],
                               cwd=ROOT, env={}, text=True, capture_output=True, timeout=10)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        studies, costs, receipts = json.loads(saved.stdout)
        self.assertEqual(len(studies), 1)
        return studies[0], costs, receipts

    def cost(self):
        study = self.study()
        self.assertEqual(study["status"], "review")
        self.assertIsNone(study["spend_micros"])
        if study["meets_threshold"]:
            self.assertEqual(study["waiting_for"], "owner_final_cost")
            self.tick()
            self.assertEqual(self.study()["reviewers"], [])
        action = dict(action="observe", id=study["id"], revision=study["revision"],
                      request_id="fortnight-bill", source_ref="synthetic-final-cost", cost_micros=1_250_000)
        with store.database(self.path, write=True) as db:
            saved = cloud_learning.decide(db, self.now, action)
            self.assertEqual(saved, cloud_learning.decide(db, self.now, action))
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db, self.now, dict(action, request_id="duplicate-bill"))
        self.assertNotEqual(study["receipt"], self.study()["receipt"])

    def decisions(self, returns):
        # The first reviewer cannot authorize adoption alone or supply a second vote.
        self.until(lambda: len(self.study()["reviewers"]) == 1)
        first = self.study()
        self.assertFalse(first["verified"])
        vote = dict(action="review", id=first["id"], revision=first["revision"], decision="verify",
                    receipt=first["receipt"], reason="Recheck the same counts.", evidence_ref="extra-review")
        with store.database(self.path, write=True) as db:
            for member in {MANAGER, first["lead_id"], *first["collaborators"]}:
                with self.assertRaises(PermissionError):
                    org_learning.act(db, self.now, member, vote)
            with self.assertRaises(store.Conflict):
                org_learning.act(db, self.now, first["reviewers"][0]["actor"], vote)
        self.restart()
        self.until(lambda: self.study()["decision"] in ("adopt", "reject"))
        self.restart()
        report = self.study()
        good = returns == 5
        self.assertEqual(report["decision"], "adopt" if good else "reject")
        self.assertEqual(report["status"], "kept" if good else "stopped")
        self.assertTrue(report["verified"] and report["shared"])
        self.assertEqual(report["receipt"], first["receipt"])
        self.assertEqual(report["change_pp"], 50 if good else -16.6667)
        self.assertEqual(len({r["evidence_ref"] for r in report["reviewers"]}), 2)
        voters = [r["actor"] for r in report["reviewers"] if r["current"] and r["decision"] == "verify"]
        self.assertEqual(len(set(voters)), 2)
        self.assertEqual(self.moves[2:], [(r, "review") for r in voters] + [("coordinator", "decide")])
        self.assertCountEqual(voters, report["assigned_reviewers"])
        study, costs, receipts = self.board()
        self.assertEqual(receipts, [report["receipt"]])
        self.assertEqual(study["baseline"], dict(numerator=2, denominator=6, missing=0))
        self.assertEqual(study["observed"], dict(numerator=returns, denominator=6, missing=0))
        self.assertEqual(study["comparison"], self.comparison)
        exposure = study["exposure"]
        self.assertEqual((exposure["status"], exposure["metric"], exposure["revision"],
                          exposure["numerator"], exposure["denominator"]), ("observed", "return_7d", 1, returns, 6))
        self.assertEqual(exposure.get("rpc"), dict(checked_at=self.endpoint_at, head=1841) if good else None)
        self.assertEqual(study["cost_per_success_micros"], 1_250_000 // returns)
        self.assertIsNone(study["baseline_cost_per_success_micros"])
        self.assertEqual((costs["attempts"], costs["outcomes"], costs["negative"], costs["adopted"]),
                         (1, 1, int(not good), int(good)))

    def withdraw(self, person):
        self.send(person, "withdraw")
        self.restart()
        self.assertEqual(self.projects(person), [])
        self.assertEqual(self.study()["status"], "withdrawn")
        projected = self.board()
        self.tick()
        self.restart()
        study, costs, receipts = self.board()
        self.assertEqual((study, costs, receipts), projected)
        self.assertEqual(receipts, [])
        self.assertEqual((study["decision"], study["lesson"], study["reviewers"]), ("withdrawn", "", []))
        self.assertNotIn("exposure", study)
        self.assertNotIn("comparison", study)
        self.assertFalse(study["verified"] or study["evidence_verified"])
        self.assertIsNone(study["cost_per_success_micros"])
        self.assertEqual((costs["attempts"], costs["outcomes"], costs["reported_micros"]), (1, 0, 1_250_000))
        self.assertIsNone(costs["per_outcome_micros"])

    def journey(self, returns):
        prior = self.enroll(self.control, CONTROL)
        self.attempts(self.control, 4)
        self.obstacle()
        self.until(self.approved)
        self.assertEqual([r["successes"] for r in self.executions], [0, 1, 1])
        self.assertTrue(all(r["samples"] == 1 and r["fresh"] and not r["reused"]
                            and r["cents"] is None for r in self.executions))
        self.assertEqual(len({r["execution_id"] for r in self.executions}), 3)
        with store.database(self.path) as db:
            work = db.execute("""SELECT w.*, p.id project_id, p.manager_id FROM org_work w
                JOIN org_projects p ON p.work_id=w.id WHERE p.status='done'""").fetchone()
        self.assertEqual((work["member_id"], work["manager_id"], work["body"]), (LAB, MANAGER, GUIDE))
        from tests.test_org_exposure import marketing_tutorial
        with store.database(self.path, write=True) as db:
            campaign, submission = marketing_tutorial(db, self.now, work["body"])
            self.assertTrue(org_projects.confirmed(db, campaign, submission))
            copy = db.execute("SELECT member_id,body,sources FROM org_work WHERE id=?", (submission,)).fetchone()
            self.assertEqual((copy["member_id"], copy["body"]), ("changes", GUIDE))
            self.assertEqual(json.loads(copy["sources"])[0]["url"], cloud_readings.observations._NETWORKS["zksys"][3])
        self.finish_window(START, self.control, 2)
        self.assertEqual(self.metric("onboarding_completion")["first_stops"]["network"], 4)
        start = self.now
        subject = self.enroll(self.trial, copy["body"], prior)
        self.restart()
        self.until(lambda: self.study().get("status") == "running")
        study = self.study()
        self.assertEqual((study["subject"], study["baseline_subject"]), (subject, prior))
        self.assertEqual(study["proposer_id"], MANAGER)
        for key, values in self.proposed_team.items():
            self.assertEqual(study[key], values)
        self.assertEqual(study["artifact"], f"project:{work['project_id']}/work:{work['id']}/v:{work['version']}")
        self.assertTrue(study["artifact_verified"] and study["predeclared"])
        self.assertEqual(self.moves, [(MANAGER, "propose"), ("coordinator", "start")])
        self.read_tutorial(fresh=returns == 5)
        self.attempts(self.trial, 1)
        self.finish_window(start, self.trial, returns)
        self.assertEqual(self.metric("onboarding_completion")["first_stops"]["network"], 1)
        self.cost()
        self.restart()
        self.decisions(returns)
        self.withdraw(self.control[0] if returns == 5 else self.trial[0])

    def test_improved_returns(self):
        self.journey(5)

    def test_better_setup_fewer_returns(self):
        self.journey(1)
