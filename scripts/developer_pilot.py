"""Offline developer pilot. Synthetic humans and decisions, real local applications and study worker."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic_ns
from types import SimpleNamespace
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts import developer_sample
from studio import catalog, cloud_identity, cloud_learning, developer_evidence, model, organization
from studio import org_community, org_developers, org_experiments, org_learning, org_projects
from studio import org_runtime, org_store as store, org_work


OBJECTIVE = "Increase the number of developers who successfully build and return to a zkSYS sample."
CONTROL = "Build the sample on the test network. Diagnose the second RPC batch with the original app."
GUIDE = ("Build the sample on zkSYS Genesis (57057), not Tanenbaum NEVM (5700). "
         "Diagnose the second RPC batch with the original app.")
MANAGER = "developer-experiments"
AUTHOR = "zksys-lab"
WEEK = 7 * store.DAY


class Pilot:
    """Exercise the actual invitation, receipt, study scheduling, review and owner projection paths."""

    def __init__(self, directory, objective=OBJECTIVE, budget=96):
        self.directory = Path(directory)
        self.path = self.directory / "developer.sqlite"
        if self.path.exists():
            raise FileExistsError("Use a fresh output directory.")
        self.now = 1_800_000_000
        self.secret = Ed25519PrivateKey.generate()
        self.public = developer_sample.public_key(self.secret)
        self.owner = self.principal("owner", "owner")
        self.people = [self.principal(f"viewer{i}") for i in range(20)]
        self.config = SimpleNamespace(owner=self.owner.email, viewers=tuple(v.email for v in self.people))
        self.runs, self.moves, self.decisions = [], [], []
        self.counts = dict(invitations=0, consents=0, witnessed_runs=0, owner_cost_reports=0, withdrawals=0)
        self.artifact = self.reused = None
        self.restart()
        with store.database(self.path) as db:
            version = store.settings(db)["version"]
        organization.act(self.swarm, dict(action="start", version=version, request_id="developer-pilot",
                         goal=objective, budget=budget, staffing=False, testnet=False), now=self.now)

    def principal(self, name, role="viewer"):
        deadline = self.now + 90 * store.DAY
        return cloud_identity.Principal(name+"@example.invalid", role, deadline, deadline)

    def restart(self):
        store.init(self.path, self.now)
        self.swarm = SimpleNamespace(
            db_path=self.path, model_provider="api", org_api_request=self.provider, org_api_model="local-scripted",
            catalog=catalog._load_catalog(Path(__file__).resolve().parents[1]/"sources"),
            org_community_viewers=lambda: self.config.viewers)
        self.service = SimpleNamespace(swarm=self.swarm, config=self.config)

    def approved_brief(self, guide=GUIDE, approval="Verified both IDs in the pinned guide."):
        # Ordinary project handoff and explicit approval of a precise work revision.
        with store.database(self.path, write=True) as db:
            lead, author = store.member(db, MANAGER), store.member(db, AUTHOR)
            project = org_projects.apply(db, lead, self.now, dict(action="create", id=0,
                title="zkSYS Genesis sample", body="Make network selection explicit.",
                lead_id=AUTHOR, status="active"))
            copy = org_work.prepare(dict(kind="brief", title="Choose the sample chain", body=guide,
                                         code="", fixture="", revision_of=0), {})
            source = self.swarm.catalog["network-status"]
            work = org_work.save(db, self.now, author, copy, [dict(title=source["title"], url=source["url"])])
            update = dict(action="update", id=project, title="", body="Please check the label.", status="", lead_id="")
            org_projects.apply(db, author, self.now, update, work_id=work)
            org_projects.apply(db, lead, self.now, dict(update, status="done", body=approval))
            if not org_projects.confirmed(db, project, work):
                raise RuntimeError("The original brief was not approved.")
            self.artifact = f"project:{project}/work:{work}/v:1"

    def projects(self, person):
        return org_community.route(self.service, person, now=self.now)["projects"]

    def member(self, person):
        return self.projects(person)[0]["members"][0]

    def send(self, person, action, **data):
        if action != "invite" and "member" not in data:
            member = self.member(person)
            data.update(member=member["id"], revision=member["revision"])
        data.setdefault("request_id", uuid4().hex)
        return org_community.route(self.service, person, dict(action=action, **data), now=self.now)["projects"]

    def enroll(self, people, brief=CONTROL, baseline=None):
        project = None
        for person in people:
            invitation = dict(project=project) if project else dict(kind=org_developers.KIND, label="Offline zkSYS",
                          baseline=baseline, brief=brief, observer=self.public)
            self.send(self.owner, "invite", approved=True, email=person.email, **invitation)
            self.counts["invitations"] += 1
            project = self.projects(person)[0]["id"]
            self.send(person, "join", consent=True, developer_consent=True)
            self.counts["consents"] += 1
        return project

    def execute(self, person, chain=developer_evidence.GENESIS):
        challenge = self.member(person)["developer"]["challenge"]
        first, later = developer_evidence.split(challenge)
        app = self.directory / (first + ".pyz")
        if not later:
            developer_sample.build(app, challenge, chain)
        _, digest, output = developer_sample.execute(app, challenge)
        diagnosis = output["results"][-1]["status"] if later else ""
        receipt = developer_sample.witness(self.secret, app, challenge, human_present=True,
                                            diagnosis=diagnosis, clock=lambda: self.now)
        verified = developer_evidence.verified(self.public, challenge, receipt)
        if verified["artifact"] != digest:
            raise RuntimeError("Inconsistent local runs.")
        self.runs.append(dict(verified, sample=app.name, output=output, observation=receipt))
        self.counts["witnessed_runs"] += 1
        return receipt

    def exercise(self, start, people, networks, returning):
        # The fixture specifies choices and participation. The app and verifier determine all results.
        self.now = start + store.DAY
        self.restart()
        for user, chain in zip(people, networks, strict=True):
            self.send(user, "developer_result", receipt=self.execute(user, chain))
        self.now += store.DAY
        self.restart()
        for user in returning:
            self.send(user, "developer_result", receipt=self.execute(user))
        self.now = start + 2*WEEK
        self.restart()

    def study(self, number):
        with store.database(self.path) as db:
            rows = [r for r in org_learning.view(db, self.now) if r["id"] == number]
            return rows[0] if rows else {}

    def until(self, complete):
        for _ in range(100):
            if complete():
                return
            org_runtime.process_one(self.swarm, clock=lambda: self.now)
            self.now += 600
        raise RuntimeError(f"No scheduled progress. Check study actions {self.moves}.")

    def choose(self, actor, context):
        info = context["experiments"]
        task = info.get("task")
        if not task:
            group = next((c for c in info.get("cohorts", ()) if c["kind"]==org_developers.KIND), None)
            if not group:
                return "none"
            if actor == "community-spanish" and info.get("methods"):
                previous = info["methods"][0]
                self.reused = next(r for r in info["lessons"] if r["id"] == previous["id"])
                return dict(action="reuse", prior_id=previous["id"], subject=group["subject"], budget_micros=0)
            if actor != MANAGER or info.get("methods"):
                return "none"
            return dict(action="propose", title="Select Genesis for the local sample", source="community",
                        subject=group["subject"], metric=org_developers.METRIC, artifact=self.artifact,
                        hypothesis="Naming Genesis increases build success and later receipt diagnoses.",
                        method="Change the network label only. Use the same offline app and independent observer.",
                        minimum=5, threshold=10, stop_loss=None, prior_id=0, consequential=True,
                        stop_rule="Hold if either cohort lacks independent observations.", budget_micros=0,
                        lead_id=AUTHOR, collaborators=[], tools=[developer_evidence.VERSION],
                        cases=["Genesis", "Tanenbaum", "Receipt and block comparison"])
        if task["step"] == "start":
            return dict(action="start", reviewers=task["candidates"][:2])
        if task["step"] == "review":
            old, new = task["baseline"], task["observed"]
            change = Fraction(new["numerator"],new["denominator"])-Fraction(old["numerator"],old["denominator"])
            bp = change*10_000
            rounded = int(abs(bp)+Fraction(1,2))*(1 if change>=0 else -1)
            healthy = (new["builds"] >= old["builds"] and
                       new["builds"]*old["enrolled"] >= old["builds"]*new["enrolled"])
            passed = change*100 >= task["threshold"] and healthy
            return dict(action="review", finding="met" if passed else "missed", change_bp=rounded,
                        reason="Recomputed the witnessed return rate and compared first-build coverage.")
        if task["step"] == "decide" and actor == "coordinator":
            evidence = task["developer"]
            if not (evidence["finished"] and task["verified"] and task["artifact_verified"]):
                return "none"
            if task["spend_micros"] is None or task["spend_micros"] > task["budget_micros"]:
                return "none"
            keep = task["meets_threshold"]
            self.decisions.append(dict(actor=actor, study=task["id"], developer=evidence,
                change_pp=task["change_pp"], cost_micros=task["spend_micros"],
                cost_per_success_micros=task["cost_per_success_micros"]))
            return dict(action="decide", decision="adopt" if keep else "reject", share=True,
                reason=f"Checked both rates after {evidence['elapsed_seconds']//store.DAY} days and "
                       f"{evidence['owner_study_actions']} owner study action. The recorded cost is within budget.",
                lesson="Use the explicit Genesis label and repeat independently." if keep else
                       "The improvement did not repeat. Revisit the receipt instructions.")
        return "none"

    def provider(self, name, model_name, context, schema, prompt, *, before_send, **options):
        if name != "organization_turn" or any(s in str(context) for s in ("@example.invalid", "zk1.", self.public)):
            raise RuntimeError("Unexpected request or participant details in a worker turn.")
        actor, fields = context["you"]["id"], schema["properties"]
        answer = dict(title="Check trial", report="Waiting for an observation.", signal="waiting",
                      focus="Check eligible studies.", memory="", outlook="", messages=[], read="", reference="",
                      revisit_minutes=10080, project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                      deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
        if actor in (MANAGER,"community-spanish"):
            answer["revisit_minutes"] = 30  # A manager's first turn can belong to a performance review.
        if "management" in fields:
            answer.update(team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""))
        if "assessments" in fields:
            answer["assessments"] = [dict(member_id=p["id"],receipt=p["receipt"],outcome="waiting",
                reason="Wait for the complete comparison.") for p in context["review_cycle"]["reports"]]
        if "study" in fields:
            move = answer["study"] = self.choose(actor,context)
            if move != "none":
                self.moves.append(dict(member=actor, action=move["action"], at=self.now))
        if not model._matches(answer,schema):
            raise RuntimeError(f"{actor} returned an unavailable study action.")
        before_send()
        return answer, (30,20)

    def trial(self, number, people, prior, returning):
        start = self.now
        subject = self.enroll(people, GUIDE, prior)
        self.restart()
        self.until(lambda: self.study(number).get("status") == "running")
        if self.study(number)["subject"] != subject or self.now >= start + store.DAY:
            raise RuntimeError("Missing timely registration.")
        self.exercise(start, people, (57057,)*6, returning)
        return self.finish(number)

    def finish(self, number):
        sample = self.study(number)
        with store.database(self.path, write=True) as db:
            cloud_learning.decide(db,self.now,dict(action="observe",id=number,revision=sample["revision"],
                source_ref=f"offline-provider-fees-{number}",cost_micros=0,request_id=f"pilot-cost-{number}"))
        self.counts["owner_cost_reports"] += 1
        self.restart()
        self.until(lambda: bool(self.study(number).get("decision")))
        self.restart()
        with store.database(self.path) as db:
            report = org_learning.get(db, self.now, number)
            return dict(cloud_learning._study(report, db), evidence_receipt=report["receipt"],
                        shared=report["shared"], reviewers_checked=report["assigned_reviewers"])


def run(directory, *, objective=OBJECTIVE, budget=96):
    """Create a fresh child directory and return the summary as ordinary JSON data."""
    began = monotonic_ns()
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    dest = Path(mkdtemp(prefix="developer-",dir=root)).resolve()
    pilot = Pilot(dest,objective,budget)
    control, trial, repeat = pilot.people[:6],pilot.people[6:12],pilot.people[12:18]
    baseline = pilot.enroll(control)
    pilot.exercise(pilot.now, control, (57057,57057,57057,57057,57057,5700), control[:2])
    control_receipt = pilot.projects(pilot.owner)[0]["evidence"][0]
    pilot.approved_brief()
    initial = pilot.trial(1,trial,baseline,trial[:5])
    replication = pilot.trial(2,repeat,baseline,repeat[:1])
    with store.database(pilot.path) as db:
        lessons = org_learning.lessons(db,pilot.now)
        retired = [r["id"] for r in org_learning.view(db,pilot.now) if r.get("developer",{}).get("retired")]
        if not pilot.reused or retired != [1] or [r["decision"] for r in lessons] != ["reject"]:
            raise RuntimeError("The negative replication did not retire the earlier recommendation.")
    pilot.send(trial[0], "withdraw")
    pilot.counts["withdrawals"] += 1
    pilot.restart()
    with store.database(pilot.path, write=True) as db:
        org_experiments.tick(db,pilot.now)
        withdrawal = [r["status"] for r in org_learning.view(db,pilot.now)]
        if withdrawal != ["withdrawn","withdrawn"] or org_learning.lessons(db,pilot.now):
            raise RuntimeError("Withdrawal did not propagate to the dependent comparison.")
        turns = db.execute("SELECT count(*) FROM org_turns WHERE charged=1").fetchone()[0]
    (dest/"observer.pub").write_text(pilot.public+"\n")
    (dest/"synthetic-runs.jsonl").write_text("".join(json.dumps(r,sort_keys=True)+"\n" for r in pilot.runs))
    result = dict(objective=objective, output=str(dest), budget_calls_per_day=budget, simulated_calls=turns,
        synthetic_inputs=["participants and independent observer","clock","JSON-RPC replies","model choices",
                          "owner decisions and provider-only fee receipts"],
        local_executions=len(pilot.runs)*2, witnessed_exercises=len(pilot.runs),
        execution_scope="One local zipapp run and one independent rerun per exercise. No network or live provider.",
        human_interventions=0, simulated_human_actions=pilot.counts, cost_micros=None, provider_fees_micros=0,
        cost_scope="No paid providers. Host resources and labor are unpriced.",
        baseline=control_receipt, trial=initial, repeat=replication, decisions=pilot.decisions,
        prior_lesson=pilot.reused, retired_after_repeat=retired, recommendations_after_repeat=lessons,
        after_withdrawal=withdrawal,
        moves=pilot.moves, elapsed_ms=(monotonic_ns()-began)//1_000_000)
    (dest/"summary.json").write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    return result


def control_telemetry(directory, *, objective=OBJECTIVE, budget=96):
    """Blind input from six local builds. Continue using the returned output path."""
    from scripts.developer_adaptive import probe
    return probe(directory, objective, budget)


def run_adaptive(directory, *, objective=OBJECTIVE, budget=96, hint):
    """Try the supplied guide on matched participants, then repeat on a fresh set."""
    from scripts.developer_adaptive import evaluate
    return evaluate(directory, objective, budget, hint)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=96)
    parser.add_argument("--objective", default=OBJECTIVE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--control-only", action="store_true")
    mode.add_argument("--hint", help="Test this exact proposed guidance. Use an empty string for no added help.")
    args = parser.parse_args()
    options = dict(objective=args.objective, budget=args.budget)
    if args.control_only:
        output = control_telemetry(args.output, **options)
    elif args.hint is not None:
        output = run_adaptive(args.output, hint=args.hint, **options)
    else:
        output = run(args.output, **options)
    print(json.dumps(output, indent=2))
