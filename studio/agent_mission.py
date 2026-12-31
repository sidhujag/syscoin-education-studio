"""Private, resumable coordination of volunteered work under one objective.

This board cannot grant access or execute commands. Each adapter must still
check resource permissions. Only selected contributions belong here.
"""
from collections import Counter
from dataclasses import asdict, dataclass
import json
from uuid import uuid4

from .agent_store import digest, encode, has_table, identifier, text


@dataclass(frozen=True)
class Offer:
    member: str
    need: str
    method: str
    peak: int
    reason: str
    uses: tuple = ()
    decline: bool = False
    fallback: bool = False

    def __post_init__(self):
        for field in (self.member, self.need, self.method, *self.uses):
            identifier(field)
        if type(self.peak) is not int or self.peak < 0:
            raise ValueError("Choose an upper bound on calls per rolling day.")
        if type(self.decline) is not bool or type(self.fallback) is not bool:
            raise ValueError("Set decline and fallback to true or false.")
        text(self.reason, 500)

    def record(self):
        record = asdict(self)
        if not self.fallback:
            del record["fallback"]
        return json.loads(encode(record))


def _tally(plan):
    # Summing per-job peaks is conservative across independent clocks.
    # Keep the full reservation until an independent check confirms usage.
    return sum(row.get("measured_peak", row["peak"]) for row in plan["jobs"])


def _latest(plan):
    return {row["need"]: row for row in plan["jobs"] if row["state"] == "verified"}


def _paused(db):
    if db.execute("SELECT paused FROM person").fetchone()[0]:
        raise ValueError("Resume the coordinator before scheduling work.")


def _install(db):
    if has_table(db, "agent_missions"):
        return
    db.execute("CREATE TABLE agent_missions(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.execute("""CREATE INDEX agent_missions_objective
        ON agent_missions(json_extract(data,'$.objective'))""")


class Mission:
    """Owned by the coordinator. A durable operation key precedes each handoff."""

    def __init__(self, coordinator, key):
        self.coordinator = coordinator
        self.key = identifier(key)

    def start(self, objective, *, goals, limit, participants, reviewers, requires=None, commitment=""):
        """Operator entry. An existing objective and allowance cannot be overwritten."""
        if type(limit) is not int or not 1 <= limit <= 1000000 or not goals or not participants:
            raise ValueError("Choose at least one goal and a positive shared allowance.")
        contract = dict(objective=text(objective, 2000), goals=sorted(set(map(identifier, goals))),
                        limit=limit, participants={identifier(actor): sorted(set(map(identifier, services)))
                                                   for actor, services in participants.items()})
        contract["reviewers"] = {identifier(actor): sorted(set(map(identifier, services)))
                                 for actor, services in reviewers.items()}
        contract["requires"] = {identifier(k): sorted(set(map(identifier, v))) for k, v in (requires or {}).items()}
        if commitment:
            contract["commitment"] = identifier(commitment)
        missing = set(contract["goals"])
        if set(contract["requires"]) - missing:
            raise ValueError("Unknown goal.")
        for need in missing:
            if not any(need in services and reviewer != actor and need in checks
                       for actor, services in contract["participants"].items()
                       for reviewer, checks in contract["reviewers"].items()):
                raise ValueError("A distinct reviewer must be available for each type of work.")
        seen = set()
        while missing:
            ready = {k for k in missing if set(contract["requires"].get(k, ())) <= seen}
            if not ready:
                raise ValueError("The objective has circular or missing prerequisites.")
            missing -= ready
            seen |= ready
        with self.coordinator.store(write=True) as db:
            _install(db)
            if not db.execute("SELECT 1 FROM agent_missions WHERE id=?", (self.key,)).fetchone():
                _paused(db)
                db.execute("INSERT INTO agent_missions VALUES(?,?)",
                           (self.key, encode(dict(**contract, jobs=[], considered=[]))))
            existing = self._load(db)
            if (existing.get("commitment", "") != commitment
                    or any(existing[k] != v for k, v in contract.items())):
                raise ValueError("That objective is already registered with different terms.")
        return self.inspect()

    def _load(self, db):
        row = db.execute("SELECT data FROM agent_missions WHERE id=?", (self.key,)).fetchone()
        if not row:
            raise ValueError("Select an existing mission.")
        return json.loads(row[0])

    def _save(self, db, plan):
        data = encode(plan)
        if len(data.encode()) > 2_000_000:
            raise ValueError("Keep the review notes concise. Use a new mission for the next objective.")
        db.execute("UPDATE agent_missions SET data=? WHERE id=?", (data, self.key))

    def inspect(self):
        with self.coordinator.store() as db:
            plan = self._load(db)
        missing = sorted(set(plan["goals"]) - _latest(plan).keys())
        active = next((job for job in plan["jobs"] if job["state"] in ("reserved", "running")), None)
        peak = _tally(plan)
        return dict(plan, missing=missing, active=active, version=digest(plan),
                    peak_bound=peak, available=max(0, plan["limit"] - peak))

    def publish(self, version, replace):
        """Publish an already prepared snapshot only while that board is current."""
        with self.coordinator.store(write=True) as db:
            if digest(self._load(db)) != version:
                return False
            replace()
            return True

    @staticmethod
    def _scores(db, objective):
        # Each retained judgment contributes once, within this selection.
        scores = Counter()
        weights = {"verified": 1, "rejected": -1}
        for data, in db.execute("""SELECT data FROM agent_missions
                WHERE json_extract(data,'$.objective')=?""", (objective,)):
            for job in json.loads(data)["jobs"]:
                score = weights.get(job["state"], 0)
                if score:
                    scores[job["member"], job["need"], job["method"]] += score
        return scores

    @staticmethod
    def _rank(scores, offer):
        # A sustained independently checked improvement can displace a cheaper trial.
        quality = scores[offer.member, offer.need, offer.method]
        # Across the shared budget, equally proven, equally priced work
        # takes precedence over a fallback, regardless of task names.
        return (-quality, offer.peak, offer.fallback, offer.need, offer.member, offer.method)

    def select(self, offers, *, version):
        """Reserve exactly one alternative. An offer is never a permission."""
        with self.coordinator.store(write=True) as db:
            _paused(db)
            plan = self._load(db)
            if digest(plan) != version or any(j["state"] in ("reserved", "running") for j in plan["jobs"]):
                raise ValueError("Refresh the mission and reconcile any outstanding work.")
            current = _latest(plan)
            scores = None
            available = plan["limit"] - _tally(plan)
            eligible = []
            checked_history = False
            history = None
            for offer in offers:
                need = offer.need
                if (need not in plan["goals"] or need not in plan["participants"].get(offer.member, ())
                        or not any(r != offer.member and need in checks for r, checks in plan["reviewers"].items())):
                    raise ValueError("That participant is outside the agreed scope.")
                inputs = sorted(set(plan["requires"].get(need, ())) | set(offer.uses))
                if need in current or not set(inputs) <= current.keys():
                    continue
                parents = {k: current[k]["operation"] for k in inputs}
                key = (offer.member, need, offer.method)
                if not checked_history:
                    checked_history = True
                    duplicate = any((j["member"], j["need"], j["method"], j["inputs"]) ==
                                    (*key, parents) for j in plan["jobs"])
                else:
                    if history is None:
                        history = {}
                        for job in plan["jobs"]:
                            prior = (job["member"], job["need"], job["method"])
                            history.setdefault(prior, []).append(job["inputs"])
                    duplicate = parents in history.get(key, ())
                if duplicate:
                    continue
                if offer.decline or offer.peak > available:
                    reason = "declined" if offer.decline else "insufficient allowance"
                    item = dict(**offer.record(), disposition=reason, inputs=parents)
                    if item not in plan["considered"]:
                        plan["considered"].append(item)
                    continue
                if scores is None:
                    scores = self._scores(db, plan["objective"])
                eligible.append((self._rank(scores, offer), offer, parents))
            row = None
            if eligible:
                rank, selected, parents = min(eligible, key=lambda e: (e[0], encode(e[1].record())))
                row = dict(**selected.record(), inputs=parents, state="reserved",
                           operation=uuid4().hex, prior_score=-rank[0])
                plan["jobs"].append(row)
            self._save(db, plan)
            return row

    @staticmethod
    def _find(plan, operation):
        for row in plan["jobs"]:
            if row["operation"] == operation:
                return row
        raise ValueError("Unknown operation.")

    def begin(self, operation, *, preflight=None):
        """Only the caller winning this transition can start an operation."""
        with self.coordinator.store(write=True) as db:
            _paused(db)
            plan = self._load(db)
            job = self._find(plan, operation)
            if job["state"] != "reserved":
                return False
            if preflight is not None:
                preflight()
            job["state"] = "running"
            self._save(db, plan)
            return True

    def bind_goal(self, operation, goal):
        """Record the private assignment ID before any inference or tool execution."""
        with self.coordinator.store(write=True) as db:
            _paused(db)
            plan = self._load(db)
            job = self._find(plan, operation)
            if job["state"] != "running" or "withdrawal" in job:
                return False
            if "goal" in job:
                return job["goal"] == goal
            job["goal"] = identifier(goal)
            self._save(db, plan)
            return True

    def finish(self, operation, *, reviewer, outcome, evidence, note, calls, peak, elapsed_ms,
               interventions=0, cost_micros=None, trace=None):
        """Trusted adapter boundary, after independent measurement. Replays must agree."""
        if (outcome not in ("verified", "inconclusive", "rejected")
                or any(type(v) is not int or v < 0 for v in (calls, peak, elapsed_ms, interventions))
                or peak > calls or bool(calls) != bool(peak)
                or cost_micros is not None and (type(cost_micros) is not int or cost_micros < 0)
                or not isinstance(evidence, str) or len(evidence) != 64
                or any(c not in "0123456789abcdef" for c in evidence)):
            raise ValueError("Supply a checked measurement and its exact evidence digest.")
        receipt = dict(reviewer=identifier(reviewer), outcome=outcome, evidence=evidence,
                       note=text(note, 1500), calls=calls, measured_peak=peak,
                       elapsed_ms=elapsed_ms, interventions=interventions, cost_micros=cost_micros)
        if trace is not None:
            if not isinstance(trace, dict) or digest(trace) != evidence:
                raise ValueError("The trace must match its evidence digest.")
            receipt["trace"] = json.loads(text(encode(trace), 32000))
        with self.coordinator.store(write=True) as db:
            plan = self._load(db)
            job = self._find(plan, operation)
            if "goal" in job and (trace is None or trace.get("goal") != job["goal"]):
                raise ValueError("Return the result of the originally assigned goal.")
            if "evidence" in job:
                if any(job[k] != v for k, v in receipt.items()):
                    raise ValueError("The receipt does not match this operation.")
                return job
            if (job["state"] != "running" or reviewer == job["member"]
                    or job["need"] not in plan["reviewers"].get(reviewer, ())):
                raise ValueError("An independent check of a running assignment is required.")
            if any(j.get("evidence") == evidence for j in plan["jobs"]):
                raise ValueError("Evidence already counted in this mission.")
            job.update(receipt)
            # Never discard actual usage just because an adapter exceeded its offer.
            if peak > job["peak"]:
                job["overrun"] = True
            job["state"] = ("withdrawn" if "withdrawal" in job else
                            "inconclusive" if job.get("overrun") else outcome)
            self._save(db, plan)
            return job

    def withdraw(self, operation, reason):
        """Retire derived work without erasing failed trials, charges or unrelated work."""
        with self.coordinator.store(write=True) as db:
            plan = self._load(db)
            self._find(plan, operation)
            affected = {operation}
            for job in plan["jobs"]:
                if job["operation"] in affected or affected.intersection(job["inputs"].values()):
                    affected.add(job["operation"])
                    job.setdefault("withdrawal", text(reason, 500))
                    if job["state"] == "reserved":
                        job["measured_peak"] = 0
                    if job["state"] != "running":
                        job["state"] = "withdrawn"
            self._save(db, plan)
            return sorted(affected)
