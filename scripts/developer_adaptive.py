"""Matched, offline participant exercise for scripts.developer_pilot.

The supplied text changes choices. Only the signed observations reaching the
ordinary study worker determine coverage, review, reuse and adoption.
"""
from collections import Counter, OrderedDict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import mkdtemp
from time import monotonic_ns
from typing import NamedTuple

from scripts.developer_pilot import CONTROL, Pilot, WEEK
from studio import developer_evidence as proof, org_developers, org_experiments, org_learning, org_runtime
from studio import org_store as store


class Participant(NamedTuple):
    hexadecimal: bool
    saves_profile: bool = False
    available: bool = True
    decimal_only: bool = False


# The same crossover of input encodings, saved settings and availability is
# used for every group. Identities, challenges and builds are always fresh.
PROFILES = (
    Participant(False, saves_profile=True),
    Participant(True, saves_profile=True),
    Participant(False),
    Participant(True),
    Participant(False, available=False),
    Participant(True, decimal_only=True),
)
_SYNTHETIC = ["participants, sign-in and human observer", "RPC responses and clock",
              "participant preferences", "model responses and owner fee confirmations"]
_CONTROLS = OrderedDict()  # Short-lived observer only. No private key in the handoff.


def _suggestion(brief):
    """Read explicit numeric guidance in the limited vocabulary of the offline fixture."""
    candidates = set()
    for statement in re.split(r"[.!?;\n]", brief.casefold()):
        if re.search(r"\b(?:different network|different chain|wrong network|incorrect network)\b", statement):
            continue
        affirmative = re.split(r"\b(?:not|avoid|instead of|rather than|never|don't|don’t)\b", statement)[0]
        for value in re.findall(r"\b(?:0x[a-f0-9]{1,8}|[1-9][0-9]{0,7})\b", affirmative):
            if int(value,0) in (proof.GENESIS,proof.TANENBAUM):
                candidates.add(int(value,0))
    return candidates.pop() if len(candidates)==1 else None


def choose_network(person, raw, brief):
    """Saved settings work offline. Others need a persistent ID to reopen a temporary setup."""
    explicit = _suggestion(brief)
    if person.saves_profile:
        return int(raw, 0), "saved"
    if explicit is not None:
        return explicit, "guide"
    try:
        return int(raw, 10 if person.decimal_only else 0), "temporary"
    except ValueError:
        return proof.TANENBAUM, "default"


def _calls(times):
    return dict(Counter(datetime.fromtimestamp(t, timezone.utc).date().isoformat() for t in times))


def _peak(times):
    oldest = peak = 0
    for i, t in enumerate(times):
        while times[oldest] <= t-store.DAY:
            oldest += 1
        peak = max(peak, i-oldest+1)
    return peak


def _write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


def _lines(path, entries):
    path.write_text("".join(json.dumps(r, sort_keys=True)+"\n" for r in entries))


class Matched(Pilot):
    def __init__(self, root, objective, budget):
        started = monotonic_ns()
        root.mkdir(parents=True, exist_ok=True)
        super().__init__(Path(mkdtemp(prefix="cohort-", dir=root)).resolve(), objective, budget)
        self.observations, self.choices, self.costs = [], [], []
        self.base, self.baseline = self.group(self.people[:6], CONTROL)
        self.objective, self.budget = objective, budget
        self.elapsed_ms = (monotonic_ns()-started)//1_000_000
        self.store_trace()
        _write(self.directory/"control.json",self.control())

    def choose(self, actor, context):
        move = super().choose(actor, context)
        if not isinstance(move, dict):
            return move
        if move["action"]=="propose":
            move.update(title="Test the proposed setup guidance",
                        hypothesis="The new wording helps developers build and later diagnose a receipt.",
                        method="Compare only the proposed text using the same participant preferences.")
        if move["action"]=="decide":
            move["lesson"] = ("The setup wording met both criteria. Check an independent group."
                              if move["decision"]=="adopt" else
                              "The proposed wording missed the target. Recheck network selection.")
        return move

    def calls(self):
        with store.database(self.path) as db:
            return [r[0] for r in db.execute("SELECT sent_at FROM org_turns WHERE charged=1 ORDER BY sent_at")]

    def until(self, complete):
        """Only one simulated day per scheduling window. No bypass for a small budget."""
        deadline = self.now + store.DAY
        while self.now < deadline and not complete():
            org_runtime.process_one(self.swarm, clock=lambda: self.now)
            self.now += 600
        return complete()

    def exercise_choices(self, start, people):
        self.now = start + store.DAY
        self.restart()
        choices = []
        for user, person in zip(people, PROFILES, strict=True):
            # Read exactly what that participant can see. The work or condition
            # name and the target study score do not enter the choice function.
            invitation = self.projects(user)[0]
            brief = invitation["brief"]
            challenge = invitation["members"][0]["developer"]["challenge"]
            batches, _ = proof.exercise(challenge)
            native = next(r["result"] for r in batches[0] if r["id"]==1)
            raw = native if person.hexadecimal else str(int(native, 16))
            network, source = choose_network(person, raw, brief)
            self.send(user, "developer_result", receipt=self.execute(user, network))
            run = self.runs[-1]
            observation = dict(participant=f"p{len(self.choices)+len(choices)+1:02d}",
                               target="zkSYS Genesis", input=raw, actual=run["observation"]["chain"],
                               message=run["output"]["results"][0]["status"])
            choices.append(dict(observation=observation, source=source, profile=person._asdict(),
                                receipt=run["receipt"], returned=False))
        self.now += store.DAY
        self.restart()
        for user, choice in zip(people, choices, strict=True):
            if not choice["profile"]["available"] or choice["source"] not in ("guide","saved"):
                continue
            if self.member(user)["developer"]["state"]=="diagnose":
                self.send(user, "developer_result", receipt=self.execute(user))
                choice.update(returned=True, return_receipt=self.runs[-1]["receipt"])
        self.choices.extend(choices)
        self.now = start + 2*WEEK
        self.restart()
        return [r["observation"] for r in choices]

    def group(self, people, brief, number=0):
        start, offset = self.now, len(self.runs)
        turns = len(self.calls()) if number else 0
        subject = self.enroll(people, brief, self.base if number else None)
        registered = True
        if number:
            self.restart()
            registered = self.until(lambda: self.study(number).get("status")=="running")
            if registered and self.study(number)["subject"]!=subject:
                raise RuntimeError("A different study was registered.")
        if registered:
            observations = self.exercise_choices(start, people)
        else:
            self.now = start + 2*WEEK
            self.restart()
        if not number:
            self.observations = observations
        elif registered and self.study(number)["status"]=="review":
            self.finish(number)
        else:
            # Below the sample or coverage floor there is no owner bill or vote.
            with store.database(self.path, write=True) as db:
                org_experiments.tick(db,self.now)
        raw = next(p for p in self.projects(self.owner) if p["id"]==subject)["evidence"][0]
        study = self.study(number) if number else {}
        with store.database(self.path) as db:
            receipt = db.execute("SELECT ref,cost_micros FROM org_study_costs WHERE study=?",
                                 (number,)).fetchone() if number else None
        times = self.calls()[turns:]
        self.costs.append(dict(stage=("control","trial","repeat")[number],
            local_executions=2*(len(self.runs)-offset), calls_by_day=_calls(times), simulated_calls=len(times),
            cost_micros=None, provider_fees_micros=0, study_observation=dict(receipt) if receipt else None))
        result = {k:raw[k] for k in ("enrolled","attempts","builds","missing","numerator","denominator",
                                    "guide_digest","started_at","ended_at")}
        result.update(id=study.get("id") if number else 0, returns=raw["recorded"], observation_id=raw["id"],
            status=study.get("status",raw["status"]), decision=study.get("decision",""),
            verified=study.get("verified",False), reason=study.get("reason",raw["reason"]),
            change_pp=study.get("change_pp"), lesson=study.get("lesson",""), reused_from=study.get("reused_from",0),
            reviewers_checked=[r["actor"] for r in study.get("reviewers",[]) if r["current"] and r["decision"]=="verify"],
            evidence_receipt=study.get("receipt","") if number else raw["id"])
        if not registered:
            result["reason"]="Registration did not complete within 24 hours under this call budget."
        return subject, result

    def store_trace(self):
        (self.directory/"observer.pub").write_text(self.public+"\n")
        _lines(self.directory/"synthetic-runs.jsonl",self.runs)
        _lines(self.directory/"choices.jsonl",self.choices)

    def control(self):
        calls = self.calls()
        return dict(protocol=org_developers.RULES, objective=self.objective, budget_calls_per_day=self.budget,
            observations=self.observations, observations_digest=proof.digest(proof.canonical(self.observations)),
            baseline=self.baseline, output=str(self.directory), artifacts=_artifacts(self.directory),
            simulated_calls=len(calls), calls_by_day=_calls(calls), call_times=calls,
            human_interventions=0, simulated_human_actions=dict(self.counts),
            consenting_participants=self.counts["consents"], local_executions=2*len(self.runs),
            cost_micros=None, provider_fees_micros=0, cost_observations=list(self.costs),
            elapsed_ms=self.elapsed_ms, synthetic_inputs=_SYNTHETIC)


def _artifacts(directory):
    names = dict(control="control.json", runs="synthetic-runs.jsonl", observer="observer.pub",
                 choices="choices.jsonl", workspace="developer.sqlite")
    return {k:str(directory/v) for k,v in names.items()}


def probe(directory, objective, budget):
    pilot = Matched(Path(directory),objective,budget)
    _CONTROLS[pilot.directory] = pilot
    if len(_CONTROLS)>4:
        _CONTROLS.popitem(last=False)
    return json.loads((pilot.directory/"control.json").read_text())


def _resume(root, objective, budget):
    previous = root / "control.json"
    if not previous.is_file():
        return Matched(root,objective,budget), "fresh", None
    prior = json.loads(previous.read_text())
    if prior.get("simulated_calls")==0 and not prior.get("calls_by_day"):
        prior.setdefault("call_times",[])  # Early probes recorded only the empty daily totals.
    if (prior["objective"]!=objective or prior["budget_calls_per_day"]!=budget
            or prior["protocol"]!=org_developers.RULES):
        raise ValueError("Use the same objective, budget and sample rules as the control.")
    # A process restart never recovers the original observer key. Do not open
    # the prior workspace or reuse any source receipt in the new experiment.
    pilot = _CONTROLS.pop(root,None)
    mode = "continued" if pilot else "matched_restart"
    if not pilot:
        pilot = Matched(root,objective,budget)
    matched = pilot.control()
    for key in ("observations","observations_digest","simulated_calls","calls_by_day","call_times",
                "simulated_human_actions","local_executions","cost_observations","consenting_participants"):
        if prior[key]!=matched[key]:
            raise ValueError("The blind control differs. Collect a new control before comparing.")
    if type(prior["elapsed_ms"]) is not int or prior["elapsed_ms"]<0:
        raise ValueError("Invalid probe duration.")
    return pilot, mode, prior


def evaluate(directory, objective, budget, hint):
    """Operate on disposable synthetic data only. Preserve the probe cost even across process loss."""
    started = monotonic_ns()
    root = Path(directory).resolve()
    hint = store.clean(hint if hint is not None else "",600,"sample help text",optional=True)
    pilot, mode, prior = _resume(root,objective,budget)
    control = pilot.control()
    brief = hint or CONTROL
    pilot.approved_brief(brief, "Approved this exact wording for the controlled offline comparison.")
    _, first = pilot.group(pilot.people[6:12],brief,1)
    if first["attempts"] and first["status"]!="review":
        _, repeat = pilot.group(pilot.people[12:18],brief,2)
    else:
        repeat = dict(id=None, status="not_started", reason="No completed trial to repeat.", verified=False,
                      decision="", evidence_receipt="", enrolled=0, attempts=0, builds=None, returns=None)
    with store.database(pilot.path) as db:
        lessons = org_learning.lessons(db,pilot.now)
        retired = [r["id"] for r in org_learning.view(db,pilot.now) if r.get("developer",{}).get("retired")]
    # Retain the observed pre-withdrawal verdicts. A later withdrawal must
    # recheck recommendation eligibility even when the repeat was favorable.
    withdrawal = []
    if first["decision"]=="adopt":
        pilot.send(pilot.people[6], "withdraw")
        pilot.counts["withdrawals"] += 1
        pilot.restart()
        with store.database(pilot.path,write=True) as db:
            org_experiments.tick(db,pilot.now)
            linked = (1,2) if repeat.get("reused_from")==first["id"] else (1,)
            withdrawal = [org_learning.get(db,pilot.now,i)["status"] for i in linked]
            if any(s!="withdrawn" for s in withdrawal) or any(
                    lesson["id"] in linked for lesson in org_learning.lessons(db,pilot.now)):
                raise RuntimeError("A dependent recommendation survived withdrawal.")
    pilot.store_trace()
    _write(pilot.directory/"decisions.json",dict(moves=pilot.moves, decisions=pilot.decisions,
           prior_lesson=pilot.reused, lessons_after_repeat=lessons, after_withdrawal=withdrawal))
    (pilot.directory/"guide.txt").write_text(brief+"\n")
    artifacts = dict(_artifacts(pilot.directory), decisions=str(pilot.directory/"decisions.json"),
                     guide=str(pilot.directory/"guide.txt"), summary=str(pilot.directory/"summary.json"))
    if prior:
        artifacts["original_control"] = str(root/"control.json")
    costs = list(pilot.costs)
    human = Counter(pilot.counts)
    times = pilot.calls()
    if mode=="matched_restart":
        human.update(prior["simulated_human_actions"])
        costs.insert(0,dict(prior["cost_observations"][0],stage="original_probe"))
        times = sorted(prior["call_times"] + times)
    if _peak(times)>budget or sum(stage["simulated_calls"] for stage in costs)!=len(times):
        raise RuntimeError("Worker usage differs from the measured budget.")
    elapsed = (monotonic_ns()-started)//1_000_000 + (prior["elapsed_ms"] if prior else 0)
    result = dict(objective=objective, output=str(pilot.directory), artifacts=artifacts, control_mode=mode,
        observations_digest=control["observations_digest"], guide=brief, budget_calls_per_day=budget,
        simulated_calls=len(times), calls_by_day=_calls(times), peak_24h_calls=_peak(times),
        elapsed_ms=elapsed, human_interventions=0, simulated_human_actions=dict(human),
        consenting_participants=pilot.counts["consents"], cost_micros=None, provider_fees_micros=0,
        cost_observations=costs, cost_scope="Offline provider fees only. Labor and local compute are unpriced.",
        local_executions=sum(stage["local_executions"] for stage in costs), synthetic_inputs=_SYNTHETIC,
        execution_scope="Real local zipapp and observer runs. No testnet or remote inference.",
        baseline=pilot.baseline, trial=first, repeat=repeat, prior_lesson=pilot.reused,
        retired_after_repeat=retired, after_withdrawal=withdrawal)
    _write(pilot.directory/"summary.json",result)
    return result
