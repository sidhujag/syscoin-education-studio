"""Volunteers and independent measurements for the offline developer mission.

These policies belong to this rehearsal. Nothing configures or authorizes
a live service. The coordinator has no provider keys or command interface.
"""
from collections import Counter
from datetime import date
from hashlib import sha256
import re
import sqlite3
from pathlib import Path
from time import monotonic_ns

from scripts import developer_adaptive, developer_pilot, replication_audit, replication_pilot
from studio.agent_mission import Offer


OBJECTIVE = developer_pilot.OBJECTIVE
# The baseline and both trials use the very same envelope. Reserve Engineering
# and Marketing's upper bounds, even if actual usage comes in below them.
BUILD, MEDIA = 9, 1
REQUIRES = {"diagnosis": ["control"], "repair": ["diagnosis"], "guide": ["diagnosis"],
            "trial": ["control", "diagnosis", "guide", "repair", "operations"]}
REVIEW = {"control": "developer-review", "diagnosis": "auxpow", "repair": "engineering-tools",
          "guide": "editorial", "operations": "rpc", "trial": "audience-research"}


def volunteers(limit):
    if not BUILD + MEDIA < limit <= 1000:
        raise ValueError("Choose 11 to 1000 calls per rolling day for this rehearsal.")
    yield Offer("community", "control", "first-build", 0, "Inspect consented first attempts.")
    yield Offer("protocol", "diagnosis", "decimal-only", 0, "Try the simplest parser on the reported inputs.")
    yield Offer("protocol-research", "diagnosis", "compare", 0,
                "Compare interpretations, then ask for a blind replication.")
    yield Offer("protocol", "repair", "research", 0,
                "I can reproduce the issue. An authorized engineer must prepare the patch.", decline=True)
    yield Offer("engineering", "repair", "same-draft", BUILD,
                "Test the pinned sample, check the failed draft and revise that draft.")
    yield Offer("marketing", "guide", "captions", MEDIA,
                "Show the confirmed distinction with a captioned example and a reviewed answer.")
    yield Offer("operations", "operations", "canary", 0,
                "Exercise service recovery and verify the index before rollout.")
    yield Offer("developer-experiments", "trial", "independent-repeat", limit - BUILD - MEDIA,
                "Compare both criteria, repeat and check that a withdrawal retires advice.")


def terms(offers, limit):
    actors, reviewers = {}, {}
    for offer in offers:
        actors.setdefault(offer.member, []).append(offer.need)
    for need, actor in REVIEW.items():
        reviewers.setdefault(actor, []).append(need)
    return dict(goals=list(REVIEW), requires=REQUIRES, limit=limit, participants=actors, reviewers=reviewers)


def execute(folder, job, inputs, limit):
    """Run one known local adapter without loading code from the handoff."""
    method = job["method"]
    if method == "first-build":
        return developer_pilot.control_telemetry(folder, budget=limit - BUILD - MEDIA)
    if method == "decimal-only":
        started = monotonic_ns()
        rows = replication_pilot._observations(inputs["control"]["observations"])
        result = replication_pilot._measure(rows, method)
        return dict(result, calls=0, cost_micros=None, elapsed_ms=(monotonic_ns() - started) // 1000000,
                    human_interventions=0)
    if method == "compare":
        return replication_pilot.run(folder, objective=OBJECTIVE, observations=inputs["control"]["observations"])
    if method == "canary":
        from scripts import ops_pilot
        return ops_pilot.run_autonomous(folder, objective=OBJECTIVE)
    if method == "same-draft":
        from scripts import engineering_pilot
        return engineering_pilot.run_adaptive(folder, objective=OBJECTIVE,
            observations=inputs["diagnosis"]["engineering"], revise=True)
    hint = inputs["diagnosis"]["hint"]
    if method == "captions":
        from scripts import media_pilot
        return media_pilot.run(folder, hint=hint)
    if method == "independent-repeat":
        result = developer_pilot.run_adaptive(inputs["control"]["output"], hint=hint, budget=job["peak"])
        # UTC day totals alone cannot prove a rolling window spanning midnight.
        result["call_times"] = _charge_times(result, inputs["control"])
        return result
    raise ValueError("No local adapter selected.")


def _check(condition, item):
    if not condition:
        raise ValueError(f"Check the original {item} before settling this assignment.")


def _count(value):
    _check(type(value) is int and value >= 0, "nonnegative integer measurement")
    return value


def _same(observed, expected, item):
    # JSON type matters for evidence. In particular, true is not a count of one.
    _check(replication_pilot._hash(observed) == replication_pilot._hash(expected), item)


def _pricing(row, *, decimal=False):
    # Earlier decimal-only trials have no price field at all. Never invent a price.
    total = row.get("cost_micros") if decimal else row["cost_micros"]
    fees = row.get("provider_fees_micros")
    if total is not None:
        _count(total)
    if fees is not None:
        _count(fees)
        _check(total is None or fees <= total, "provider fees")
    return total


def _daily(row):
    days = row["calls_by_day"]
    _check(isinstance(days, dict) and all(date.fromisoformat(d).isoformat() == d and _count(n) > 0
                                        for d, n in days.items()), "daily calls")
    _check(sum(days.values()) == _count(row["simulated_calls"]), "call total")
    return Counter(days)


def _charge_times(record, control):
    """Read only the adapter's disposable ledger. Never infer use from planned calls."""
    workspace = Path(record["artifacts"]["workspace"]).resolve()
    output = Path(record["output"]).resolve()
    _check(workspace == output / "developer.sqlite" and output.parent == Path(control["output"]).resolve(),
           "matched control workspace")
    db = sqlite3.connect(workspace.as_uri()+"?mode=ro", uri=True)
    try:
        fresh = [r[0] for r in db.execute("SELECT sent_at FROM org_turns WHERE charged=1 ORDER BY sent_at")]
        return sorted(control["call_times"] + fresh)
    finally:
        db.close()


def _rolling(record, control):
    days = _daily(record)
    times = record.get("call_times")
    if "call_times" not in record:
        # Legacy trials retained a separate SQLite ledger. A day of separation
        # already proves the peak without requiring the original file location.
        dates = sorted(date.fromisoformat(d) for d in days)
        if all((b-a).days > 1 for a, b in zip(dates, dates[1:])):
            return max(days.values(), default=0)
        times = _charge_times(record, control)
    _check(isinstance(times, list) and all(_count(t) > 0 for t in times) and times == sorted(times),
           "charged turn times")
    _same(developer_adaptive._calls(times), dict(days), "charged turn calendar")
    return developer_adaptive._peak(times)


def _cohort(group):
    enrolled, attempts, builds, returns = (_count(group[k]) for k in ("enrolled","attempts","builds","returns"))
    _check(returns <= builds <= attempts <= enrolled and enrolled == len(developer_adaptive.PROFILES)
           and _count(group["missing"]) == enrolled-attempts and _count(group["numerator"]) == returns
           and _count(group["denominator"]) == builds
           and _count(group["ended_at"]) - _count(group["started_at"]) == 2*developer_pilot.WEEK
           and re.fullmatch("developer:[0-9a-f]{64}",group["observation_id"]), "cohort measurements")
    return 2*(attempts + returns)  # application and independent witness


def _stage(row, name, group):
    _check(row["stage"] == name and _count(row["local_executions"]) == _cohort(group), "stage executions")
    _pricing(row)
    fee = _count(row["provider_fees_micros"])
    bill = row["study_observation"]
    days = _daily(row)
    if name in ("control", "original_probe"):
        _check(not days and bill is None and group["verified"] is False and not group["decision"], "baseline")
        return days
    # Registration and review each run for up to one day in the synthetic clock.
    windows = [group["started_at"]] + ([group["ended_at"]] if group["attempts"] else [])
    valid = developer_adaptive._calls([t + offset for t in windows for offset in (0, 86399)])
    _check(days and days.keys() <= valid.keys(), "study charge dates")
    if group["verified"] or group["decision"] or bill is not None:
        _check(group["attempts"] and _count(group["id"]) == (1 if name == "trial" else 2)
               and bill["ref"] == f"offline-provider-fees-{group['id']}" and _count(bill["cost_micros"]) == fee,
               "study fee receipt")
    return days


def _control(record):
    base = record["baseline"]
    rows = replication_pilot._observations(record["observations"])
    _same(record["protocol"], developer_adaptive.org_developers.RULES, "sample protocol")
    _check(record["objective"] == OBJECTIVE and record["observations_digest"] == replication_pilot._hash(record["observations"])
           and base["status"] == "observed" and base["evidence_receipt"] == base["observation_id"]
           and len(rows) == len(record["observations"]) == base["attempts"] == base["enrolled"]
           and replication_pilot._measure(rows)["matched"] == base["builds"], "first attempts")
    stage, = record["cost_observations"]
    _check(_stage(stage,"control",base) == _daily(record) and record["call_times"] == [] and _rolling(record,record) == 0
           and _count(record["local_executions"]) == stage["local_executions"]
           and _count(record["provider_fees_micros"]) == stage["provider_fees_micros"]
           and _pricing(record) == _pricing(stage)
           and _count(record["consenting_participants"]) == len(rows), "control usage")
    _actions(record,len(rows),0,0)
    return rows


def _actions(record, consents, reports, withdrawals):
    actions = record["simulated_human_actions"]
    _check(_count(actions["consents"]) == _count(actions["invitations"]) == consents
           and _count(actions["owner_cost_reports"]) == reports and _count(actions["withdrawals"]) == withdrawals
           and _count(actions["witnessed_runs"])*2 == _count(record["local_executions"]), "participant actions")


def _decision(group, base):
    if not group["decision"]:
        _check(group["verified"] is False and group["status"] in ("inconclusive","review")
               and group["reason"], "incomplete study")
        return
    reviewers = group["reviewers_checked"]
    _check(group["verified"] is True and group["decision"] in ("adopt","reject")
           and group["status"] == ("kept" if group["decision"] == "adopt" else "stopped")
           and re.fullmatch("[a-f0-9]{64}",group["evidence_receipt"])
           and isinstance(reviewers,list) and len(set(reviewers)) >= 2 and all(isinstance(r,str) and r for r in reviewers)
           and not group["missing"] and group["builds"] >= 5, "independent study reviews")
    # Compare the observed counts directly, just as the study reviewer does.
    # Subtracting two rounded rates can put 3/6 minus 2/5 below 10 points.
    difference = group["returns"]*base["builds"] - base["returns"]*group["builds"]
    scale = group["builds"]*base["builds"]
    _check(scale > 0 and type(group["change_pp"]) in (int,float)
           and round(100*difference/scale,4) == group["change_pp"]
           and (group["decision"] == "adopt") == (100*difference >= 10*scale and group["builds"] >= base["builds"]),
           "observed return rate")


def _trial(record, inputs):
    control = inputs["control"]
    _control(control)
    base, trial, repeat = (record[k] for k in ("baseline", "trial", "repeat"))
    _check(record["objective"] == OBJECTIVE and record["observations_digest"] == control["observations_digest"]
           and record["guide"] == inputs["diagnosis"]["hint"] and record["control_mode"] == "matched_restart"
           and _count(record["budget_calls_per_day"]) == _count(control["budget_calls_per_day"]), "trial handoff")
    original = control["baseline"]
    _same(base, dict(original, observation_id=base["observation_id"], evidence_receipt=base["observation_id"]),
          "matched baseline")
    groups = [("original_probe",original),("control",base),("trial",trial)]
    if repeat["status"] != "not_started":
        groups.append(("repeat",repeat))
    else:
        _check(repeat["verified"] is False and not repeat["decision"] and not repeat["evidence_receipt"]
               and repeat["builds"] is None and repeat["returns"] is None
               and _count(repeat["attempts"]) == _count(repeat["enrolled"]) == 0
               and (trial["attempts"] == 0 or trial["status"] == "review"), "unstarted repeat")
    stages = record["cost_observations"]
    _check(isinstance(stages,list) and len(stages) == len(groups), "study stages")
    _same(stages[0], dict(control["cost_observations"][0], stage="original_probe"), "probe charge")
    _same(stages[1], control["cost_observations"][0], "control charge")
    days = Counter()
    for stage,(name,group) in zip(stages,groups,strict=True):
        days.update(_stage(stage,name,group))
    _check(len({g["observation_id"] for _,g in groups}) == len(groups)
           and _count(record["local_executions"]) == sum(s["local_executions"] for s in stages)
           and _count(record["provider_fees_micros"]) == sum(s["provider_fees_micros"] for s in stages)
           and _daily(record) == days and _count(record["peak_24h_calls"]) == _rolling(record,control),
           "study totals and rolling peak")
    costs = [s["cost_micros"] for s in stages]
    _check(record["cost_micros"] == (None if None in costs else sum(costs)), "study costs")
    consents = sum(g["enrolled"] for _,g in groups)
    _check(_count(record["consenting_participants"]) == consents-original["enrolled"], "study consents")
    _actions(record,consents,sum(s["study_observation"] is not None for s in stages),int(trial["decision"]=="adopt"))
    end = base["ended_at"]
    for _,group in groups[2:]:
        _check(group["started_at"] >= end and group["guide_digest"] == sha256(record["guide"].encode()).hexdigest(),
               "trial window and guide")
        end = group["ended_at"]
        _decision(group,base)
    if trial["decision"] == "adopt" and repeat["decision"]:
        lesson = record["prior_lesson"]
        for key, group in (("baseline",base), ("observed",trial)):
            _same(lesson[key], dict(denominator=group["builds"], numerator=group["returns"],
                                    people=group["builds"], missing=group["missing"]), "reused observations")
        _check(repeat["reused_from"] == trial["id"] == lesson["id"] and lesson["verified"] is True
               and lesson["decision"] == "adopt" and lesson["change_pp"] == trial["change_pp"]
               and trial["evidence_receipt"] == lesson["receipt"] != repeat["evidence_receipt"]
               and record["after_withdrawal"] == ["withdrawn","withdrawn"], "withdrawn lesson")
        if repeat["decision"] == "adopt":
            _check(not record["retired_after_repeat"], "adopted repeat")
            return "verified", (f"Returns among builders were {base['returns']}/{base['builds']}, "
                                f"{trial['returns']}/{trial['builds']} and {repeat['returns']}/{repeat['builds']}. "
                                "Both recommendations retired on withdrawal. Gather new evidence.")
        _check(trial["id"] in record["retired_after_repeat"], "retired lesson")
        return "rejected", "The repeat retired the earlier lesson. Investigate before reuse."
    if trial["decision"] == repeat["decision"] == "reject":
        return "rejected", (f"Both independently reviewed trials rejected the change. Returns among builders "
                            f"were {base['returns']}/{base['builds']} at baseline, {trial['returns']}/{trial['builds']} "
                            f"in the trial and {repeat['returns']}/{repeat['builds']} in the repeat. Try a different approach.")
    return "inconclusive", trial["reason"] or "Gather full independent observations before adoption."


def _research(method, record, control):
    rows = _control(control)
    _check(_count(record["calls"]) == 0, "local research usage")
    if method == "decimal-only":
        result = replication_pilot._measure(rows, method)
        _same({k:record[k] for k in result}, result, "rejected first attempts")
        missed = len(result["failures"])
        if missed:
            return "rejected", f"Decimal parsing missed {missed} of {len(rows)} inputs. Compare other methods."
        return "inconclusive", "Independent replication is required."
    evidence = replication_pilot._study(rows)
    _same(record["evidence"], evidence, "research comparison")
    _check(record["objective"] == OBJECTIVE and record["observations_digest"] == control["observations_digest"]
           and record["hypothesis"] == evidence["hypothesis"], "research inputs")
    audit = record["replication"]
    if not audit["passed"]:
        _check(audit["passed"] is False and record["decision"] in ("inconclusive","hold")
               and audit["reason"] and not record["hint"] and not record["engineering"], "replication hold")
        return "inconclusive", "No independently confirmed improvement."
    # Replay the held-out inputs and every arm, including the negative results.
    seed = audit["seed"]
    _check(re.fullmatch("[0-9a-f]{32}",seed), "replication seed")
    cases = replication_audit.challenges(seed)
    nonce = sha256(("arms:"+seed).encode()).hexdigest()[:32]
    inputs = [value for value,_,_ in cases]
    scores = {}
    for label, predictions in replication_pilot._predict(dict(inputs=inputs,nonce=nonce)).items():
        failed = [i for i,((_,chain,height),value) in enumerate(zip(cases,predictions,strict=True))
                  if not replication_audit.verify(value,chain,height)]
        scores[label] = dict(matched=len(inputs)-len(failed),failed=failed)
    candidate = evidence["candidate"]
    selected = replication_pilot._label(nonce,candidate)
    commitment = replication_pilot._hash(dict(objective=OBJECTIVE,evidence=evidence))
    _same(audit,dict(inputs=inputs,seed=seed,nonce=nonce,scores=scores,selected=selected,passed=True,
                     trials=16,commitment=commitment,sample_sha256=replication_pilot.SOURCE), "blind replication")
    _check(record["decision"] == "replicated" and [k for k,v in scores.items() if not v["failed"]] == [selected]
           and record["hint"] == replication_pilot._hint(record["hypothesis"]), "replication decision")
    _same(record["engineering"],[dict(input=v,expected=replication_pilot._decode(candidate,v))
                                 for v in sorted({r[0] for r in rows})], "engineering examples")
    testnet = replication_pilot.network.TANENBAUM
    _same(record["engineering_controls"], [dict(input=v,expected=testnet) for v in sorted(inputs)
                                            if replication_pilot._decode(candidate,v) == testnet], "network controls")
    return "verified", f"{record['hypothesis']} reproduced. Blind checks passed. {record['hint']}"


def _operations(record):
    grant, = record["grants"]
    first, second = record["attempts"]
    before, after = record["recoveries"]
    change, tuning, baseline = record["method_change"], record["optimization"], record["baseline"]
    _check(record["objective"] == OBJECTIVE and record["state"] == "verified" and _count(record["model_calls"]) == 0
           and _count(record["owner_interventions"]) == record["human_interventions"]
           and before["verified"] is True and after["verified"] is True and before["incident"] != after["incident"]
           and first["state"] == "rolled_back" and second["state"] == "verified"
           and first["claim"] == change["failed_claim"] and second["claim"] == change["verified_claim"]
           and first["canary"]["version"] == change["rejected"] != change["selected"] == second["canary"]["version"]
           and first["canary"]["mismatches"] == _count(change["mismatches"]) > 0, "canary and rollback")
    requests = _count(tuning["requests"])
    _check(change["mismatches"] <= requests == first["canary"]["requests"]
           and first["canary"]["results_sha256"] != baseline["results_sha256"]
           and all(_count(r["mismatches"]) == 0 and _count(r["requests"]) == requests
                   and r["results_sha256"] == baseline["results_sha256"] for r in
                   (baseline,first["primary"],second["canary"],second["primary"],before["restored"],after["restored"])),
           "recovered request outcomes")
    _check(baseline["results_sha256"] == first["primary"]["results_sha256"] == second["primary"]["results_sha256"]
           == before["restored"]["results_sha256"] == after["restored"]["results_sha256"]
           and baseline["version"] == before["restored"]["version"] == first["primary"]["version"]
           and after["restored"]["version"] == second["primary"]["version"] == change["selected"]
           and baseline["sqlite_vm_steps"] == _count(tuning["before"]) > _count(tuning["after"]) > 0
           and tuning["after"] == second["primary"]["sqlite_vm_steps"] == after["restored"]["sqlite_vm_steps"],
           "independent block checks")
    claims = record["claims"]
    _check(grant["actor"] == "operations"
           and [_count(c["id"]) for c in claims] == [r["claim"] for r in (before,first,second,after)]
           and len({c["id"] for c in claims}) == 4
           and [c["outcome"] for c in claims] == ["succeeded","failed","succeeded","succeeded"]
           and all(c["grant_id"] == grant["id"] and c["actor"] == grant["actor"] for c in claims)
           and sum(_count(c["spent_micros"]) for c in claims) == _count(grant["spent_micros"]) == record["cost_micros"]
           and all(_count(r["cost_micros"]) == c["spent_micros"] for r,c in zip((first,second),claims[1:3])),
           "operations charges")
    return "verified", (f"Recovered twice. Rolled back a failing canary. "
                        f"The retry used {tuning['after']} vs {tuning['before']} SQLite instructions.")


def _search(record, examples, first, repair):
    """Do not let a passing successor erase its failed control or the candidate trials."""
    search = record["adaptive"]
    old, failure = record["original_draft"], first["compatibility"]
    _same(search["observations"], examples, "repair inputs")
    _same(search["ci_failure"], dict(pull=old["number"], job=first["job"], head=old["head"],
                                    failed=old["failed"], examples=failure["failed"],
                                    log_sha256=sha256(failure["log"].encode()).hexdigest(),
                                    patch_sha256=first["patch_sha256"]), "original CI observations")
    _check(failure["status"] == "failure" and failure["failed"] and all(
        b["compatibility"]["status"] == "success" and b["compatibility"]["failed"] == []
        for b in (repair, record["revision"])), "compatibility checks")
    trials = []
    for name, build, cases in (("initial",first,examples), ("revision",repair,examples+failure["failed"])):
        stage = search[name]
        _same(stage["cases"], cases, "test cases")
        _check(stage["baseline"]["failed"] and stage["selected_sha256"] == build["source_sha256"]
               and any(t["expression"] == stage["selected"] and t["source_sha256"] == stage["selected_sha256"]
                       and not t["failed"] for t in stage["trials"]), "selected change")
        trials.extend([stage["baseline"], *stage["trials"]])
    counts = search["decision_counts"]
    _check(_count(counts["local_trials"]) == len(trials)
           and _count(counts["failed_trials"]) == sum(bool(t["failed"]) for t in trials)
           and all(t["status"] == ("failure" if t["failed"] else "success") for t in trials)
           and _count(counts["live_model_calls"]) == 0 and _count(counts["local_patch_selections"]) == 2,
           "local search measurements")


def _repair(record, diagnosis, reservation):
    calls, turns = _count(record["calls"]), record["turns"]
    _check(isinstance(turns,list) and len({_count(t["id"]) for t in turns}) == len(turns)
           and all(_count(t["charged"]) <= 1 and t["status"] == "completed" for t in turns)
           and sum(t["charged"] for t in turns) == calls, "charged engineering turns")
    counts = record["adaptive"]["decision_counts"]
    # Preserve an evidenced overrun even if the earlier search summary missed the extra turns.
    summary = _count(counts["worker_calls"])
    _check(summary == _count(counts["local_patch_selections"]) + _count(counts["scripted_coordination_turns"])
           and (summary == calls or calls > reservation and summary < calls), "engineering call counts")
    first, repair = record["builds"]
    old, new, update = record["original_draft"], record["draft"], record["revision"]
    _search(record, diagnosis["engineering"], first, repair)
    draft_grant, correction, revision_grant = record["grants"]
    _check(draft_grant["grant_id"] == revision_grant["grant_id"] == update["grant_id"] != correction["grant_id"]
           and all(g["actor"] == first["engineer"] and g["outcome"] == "succeeded" for g in record["grants"]),
           "reviewed operation receipts")
    _check(record["state"] == "verified" and record["objective"] == OBJECTIVE
           and [t["job"] for t in turns if t["job"] is not None and t["charged"]] == [first["job"],repair["job"]]
           and first["engineer"] == record["private_review"]["actor"] != record["private_review"]["reviewer"]
           and old["number"] == new["number"] == update["number"] and old["ci"] == "failed" and new["ci"] == "passed"
           and old["status"] == new["status"] == "draft" and update["state"] == "verified" and update["draft"] == new
           and update["original_head"] == old["head"] == first["head"] != new["head"] == update["head"]
           and update["private_head"] == repair["head"] and update["patch_sha256"] == repair["patch_sha256"]
           and update["source_sha256"] == repair["source_sha256"]
           and update["updates"] == [dict(number=old["number"],before=old["head"],after=new["head"],branch=update["branch"])],
           "reviewed draft")
    for build in (first,repair,update):
        checks = build["checks"]
        _check(build["base"] == record["pin"] and set(checks) == {"reproduction","build","repeat","focused","full"}
               and all(c["status"] == "passed" and _count(c["exit"]) == _count(c["expected"])
                       and c["commit"] == (record["pin"] if k=="reproduction" else build["head"])
                       and re.fullmatch("[a-f0-9]{64}",c["log_sha256"]) for k,c in checks.items()), "tested commits")
    previous, current = update["original_run"], update["check_run"]
    _check(_count(previous["id"]) != _count(current["id"]) and old["failed"] == [update["required"]]
           and not new["failed"] and all(run["status"] == "completed" and run["head_sha"] == draft["head"]
               and run["name"] == update["required"] and run["app"]["slug"] == "github-actions"
               and run["conclusion"] == status for run,draft,status in
               ((previous,old,"failure"),(current,new,"success"))), "independent checks")
    return "verified", f"CI passed on revised local draft {new['number']}. No merge or deployment."


def _captions(record, diagnosis):
    from scripts.media_guidance import campaign
    results = record["results"]
    receipts = results["receipts"]
    if record["state"] == "declined":
        try:
            campaign(diagnosis["hint"])
        except ValueError as exc:
            _check(receipts == [] and not results.get("grant_claims") and record["cost_micros"] == 0
                   and results["manual_step"] == str(exc), "declined guide")
            return 0, "inconclusive", "Review the declined guidance."
        raise ValueError("The supplied guidance does not explain the decline.")
    modes = ["text","media","reply","correct"] if record["state"] == "verified_local" else ["text","reply","correct"]
    _same(results["campaign"],campaign(diagnosis["hint"]), "media guidance")
    _check(results["objective"] == OBJECTIVE and record["state"] in ("verified_local","incomplete")
           and sha256(Path(record["artifact"]).read_bytes()).hexdigest() == results["artifact_sha256"]
           and [r["mode"] for r in receipts] == modes and len({r["id"] for r in receipts}) == len(modes)
           and all(r["state"] == "verified" and r["accepted"] is True and r["author"] != r["reviewer"]
                   and re.fullmatch("[a-f0-9]{64}",r["approved_sha256"]) for r in receipts), "publication receipts")
    connector = receipts[0]["connector"]
    inference, transfer = connector["inference"], connector["publication"]
    _check(all(r["connector"] is None for r in receipts[1:]) and connector["reopened"] is True
           and _count(results["scripted_owner_decisions"]["connection"]) == 1
           and inference["route"] == "local:extractive" and re.fullmatch("personal:[a-f0-9]{64}",inference["usage_ref"])
           and transfer["state"] == "accepted" and transfer["reference"] == f"channel:{receipts[0]['id']}",
           "local inference and connector")
    claims = results["grant_claims"]
    _check(len({_count(r["id"]) for r in claims}) == len(claims)
           and sum(c["action"] == "social_read" for c in claims) == len(receipts)+1
           and all(r["outcome"] == "succeeded" for r in claims)
           and [(c["actor"],c["action"]) for c in claims if c["action"]!="social_read"]
           == [("marketing","publish")] + [(r["author"],"correct" if r["mode"]=="correct" else "publish")
                                           for r in receipts]  # provisioning, followed by each delivery
           and sum(_count(c["spent_micros"]) for c in claims)+_count(inference["cost_micros"]) == record["cost_micros"],
           "publication charges")
    if record["state"] == "incomplete":
        _check(not results["decode"] and results["manual_step"], "incomplete recording")
        return 1, "inconclusive", "Check the missing video before using this guide."
    scenes = results["decode"]["scenes"]
    _check(len(scenes) == len(results["frames"]) >= 2 and all(_count(s["caption_pixels"]) > 500
           and type(s["matched_fraction"]) in (float, int) and .95 < s["matched_fraction"] <= 1 for s in scenes),
           "decoded captions")
    return 1, "verified", "Checked the local clip, answer and correction. Real audience reach is unknown."


def _assess(job, record, inputs):
    method = job["method"]
    elapsed = _count(record["elapsed_ms"])
    interventions = _count(record["human_interventions"])
    cost = _pricing(record,decimal=method=="decimal-only")
    if method == "first-build":
        rows = _control(record)
        base = record["baseline"]
        calls = record["simulated_calls"]
        outcome, note = "verified", f"{base['builds']} of {len(rows)} built the sample. {base['returns']} returned."
    elif method in ("decimal-only","compare"):
        outcome, note = _research(method,record,inputs["control"])
        calls = record["calls"]
    elif method == "canary":
        outcome, note = _operations(record)
        calls = record["model_calls"]
    elif method == "same-draft":
        outcome, note = _repair(record,inputs["diagnosis"],job["peak"])
        calls = record["calls"]
    elif method == "captions":
        calls, outcome, note = _captions(record,inputs["diagnosis"])
    elif method == "independent-repeat":
        outcome, note = _trial(record,inputs)
        elapsed = _count(elapsed-_count(inputs["control"]["elapsed_ms"]))
        calls = _count(record["simulated_calls"]-inputs["control"]["simulated_calls"])
    else:
        raise ValueError("No measurement adapter for this assignment.")
    peak = record["peak_24h_calls"] if method == "independent-repeat" else calls
    for field in ("calls","simulated_calls","model_calls"):
        if field in record:
            _check(_count(record[field]) == calls, "adapter call total")
    if "peak_24h_calls" in record:
        _check(_count(record["peak_24h_calls"]) == peak, "rolling call peak")
    return dict(outcome=outcome,note=note,calls=calls,peak=peak,elapsed_ms=elapsed,
                interventions=interventions,cost_micros=cost)


def assess(job, record, inputs):
    """Settle only independently measured work. Invalid evidence leaves the reservation outstanding."""
    try:
        return _assess(job,record,inputs)
    except (KeyError, TypeError, IndexError, AttributeError, OSError, sqlite3.Error, ArithmeticError) as exc:
        raise ValueError(f"Check the missing or inconsistent {job['method']} evidence before settling.") from exc
