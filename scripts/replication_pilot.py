"""Reproduce developer onboarding reports and request a blinded local replication."""
import argparse
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from studio import org_rpc_benchmark as network, zksys_sample as sample


VERSION = "zksys-genesis-1.0.0"
SOURCE = "3f5c1c8409ea7b3e75332e8c29978e73f245455cd1cea463e83cc62aedb059a2"
GOAL = "Increase the number of developers who successfully build and return to a zkSYS sample."
TARGET = "zkSYS Genesis"
# Apply these to the human-facing chain setting, never to the JSON-RPC wire reader.
BASES = {"decimal-only": 10, "hex-only": 16, "prefix-aware": 0}


def _hash(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _batch(chain, height):
    return [dict(jsonrpc="2.0", id=1, result=hex(chain)), dict(jsonrpc="2.0", id=2, result=hex(height))]


def reports():
    """First attempts only, with a selected chain and the sample's observed status."""
    rows = []
    for number in range(1, 7):
        value = (str if number % 2 else hex)(network.GENESIS)
        selected = network.TANENBAUM if number == 6 else network.GENESIS
        result = sample.read(_batch(network.GENESIS, number), selected)
        rows.append(dict(participant=f"p{number:02}", target=TARGET, input=value,
                         actual=selected, message=result["status"]))
    return rows


def _decode(name, value):
    try:
        return int(value, BASES[name])
    except ValueError:
        return None


def _label(nonce, name):
    return _hash([nonce, name])[:24]


def _predict(request):
    return {_label(request["nonce"], name): [_decode(name, value) for value in request["inputs"]]
            for name in BASES}


def _observations(rows):
    """Validate the narrow consent-filtered control handoff and suppress exact retries."""
    unique = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"participant","target","input","actual","message"}:
            raise ValueError("Use the deidentified first-attempt handoff.")
        who, raw, selected = row["participant"], row["input"], row["actual"]
        if (not isinstance(who, str) or not who.strip() or len(who) > 80 or row["target"] != TARGET
                or type(selected) is not int or not 0 < selected < 2**64 or not isinstance(raw, str)
                or not re.fullmatch(r"(?:0x)?[1-9a-f][0-9a-f]{0,15}|[1-9][0-9]{0,19}", raw)
                or row["message"] not in ("head","wrong-network")):
            raise ValueError("Invalid sample observation.")
        if unique.setdefault(who, row) != row:
            raise ValueError("Conflicting first attempts need reconciliation.")
    return sorted((r["input"], r["actual"], r["message"]) for r in unique.values())


def _measure(rows, method=None):
    successes, misses = 0, []
    for i, (raw, actual, message) in enumerate(rows):
        chain = actual if method is None else _decode(method, raw)
        if chain is None:
            misses.append(dict(case=i, input=raw, status="parse-rejected"))
            continue
        height = 1024 + i
        head = sample.read(_batch(network.GENESIS, height), chain)
        control = sample.read(_batch(network.TANENBAUM, height), chain)
        if method is None and head["status"] != message:
            raise ValueError("The sample did not reproduce the reported status.")
        if head == {"status":"head","height":height} and control == {"status":"wrong-network"}:
            successes += 1
        else:
            misses.append(dict(case=i, input=raw, selected=chain, status=head["status"],
                               other_chain=control["status"]))
    return dict(matched=successes, trials=len(rows), failures=misses)


def _hypothesis(rows):
    counts, misses = Counter(), Counter()
    for raw, _, message in rows:
        form = ("hexadecimal" if raw.startswith("0x") else
                "decimal" if raw.isdecimal() else "unmarked-hexadecimal")
        counts[form] += 1
        if message != "head":
            misses[form] += 1
    rates = {key:dict(attempts=n, missed=misses[key]) for key,n in counts.items()}
    if not misses:
        return "none", rates
    # Compare miss rates across representations. This selects a hypothesis
    # to test, not a causal explanation of the participant's choice.
    risk = {form:Fraction(misses[form], n) for form, n in counts.items()}
    worst = [form for form in risk if risk[form] == max(risk.values())]
    if len(worst) == 1 and len(risk) > 1:
        return worst[0] + "-input", rates
    return "network-selection", rates


def _study(rows):
    hypothesis, rates = _hypothesis(rows)
    baseline = _measure(rows)
    alternatives = {method:_measure(rows, method) for method in BASES}
    best = max(value["matched"] for value in alternatives.values())
    leaders = [method for method, value in alternatives.items() if value["matched"] == best]
    # Commit the decision rule before an independent process can draw test cases.
    candidate = (leaders[0] if len(leaders) == 1 and best == len(rows) and best > baseline["matched"] else None)
    return dict(hypothesis=hypothesis, rates=rates, baseline=baseline, methods=alternatives,
                candidate=candidate, negative=[name for name, trial in alternatives.items() if trial["failures"]],
                sample=VERSION, sample_sha256=SOURCE, network_source=network.PIN,
                observations_sha256=_hash(rows), scripts=_script_hashes(),
                rule="Unique complete improvement on first attempts and sole perfect parser on 16 blind trials.")


def _script_hashes():
    return {name:sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("replication_pilot.py", "replication_audit.py")}


def _replicate(plan, candidate):
    commitment = _hash(plan)
    with TemporaryDirectory() as scratch:
        child = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).with_name("replication_audit.py").resolve())],
            input=commitment, text=True, capture_output=True, check=True, timeout=20, cwd=scratch, env={})
    receipt = json.loads(child.stdout)
    expected = {_label(receipt["nonce"], method) for method in BASES}
    scores, n = receipt["scores"], receipt["trials"]
    if (receipt["sample_sha256"] != SOURCE or receipt["commitment"] != commitment
            or plan["evidence"]["scripts"] != _script_hashes() or type(n) is not int or n != 16
            or not isinstance(scores, dict) or not isinstance(receipt["inputs"], list)
            or len(receipt["inputs"]) != n or len(set(receipt["inputs"])) != n
            or not re.fullmatch("[a-f0-9]{32}", receipt["seed"])
            or sha256(("arms:" + receipt["seed"]).encode()).hexdigest()[:32] != receipt["nonce"]
            or set(scores) != expected):
        raise ValueError("Replication used a different sample or plan.")
    for score in scores.values():
        failed = score["failed"]
        if (not isinstance(failed,list) or failed != sorted(set(failed))
                or any(type(i) is not int or not 0 <= i < n for i in failed)
                or type(score["matched"]) is not int or score["matched"] != n - len(failed)):
            raise ValueError("Incomplete replication results.")
    receipt["selected"] = _label(receipt["nonce"], candidate)
    receipt["passed"] = [k for k, score in scores.items() if score["matched"] == n] == [receipt["selected"]]
    if not receipt["passed"]:
        receipt["reason"] = "The preferred parser did not uniquely pass the independent challenge."
    return receipt


def _hint(hypothesis):
    label = (f"Use {TARGET}, chain ID {network.GENESIS} ({hex(network.GENESIS)}). "
             f"Tanenbaum {network.TANENBAUM} is a different network.")
    if hypothesis == "hexadecimal-input":
        return label + " Convert 0x-prefixed values from hexadecimal."
    if hypothesis == "decimal-input":
        return label + " Read chain IDs without a prefix as decimal."
    return label


def _save(path, record):
    with path.open("x", encoding="utf-8") as out:
        json.dump(record, out, indent=2, allow_nan=False, sort_keys=True)
        out.write("\n")


def run(directory, *, objective, observations):
    """Run the local R&D stage once, preserving its pre-replication evidence and returned receipt."""
    start = monotonic_ns()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if not isinstance(objective, str) or not objective.strip():
        raise ValueError("Supply the shared objective.")
    if sha256(Path(sample.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest() != SOURCE:
        raise ValueError("Restore the pinned zkSYS sample before running the study.")
    observations = list(observations)
    rows = _observations(observations)
    handoff = _hash(observations)
    evidence = _study(rows)
    plan = dict(objective=objective, evidence=evidence)
    _save(directory/"replication-plan.json", plan)
    candidate = evidence["candidate"]
    decision, hint, engineering, controls = "inconclusive", "", [], []
    audit = dict(passed=False, reason="No unique improvement covering every observed first attempt.")
    if candidate:
        try:
            audit = _replicate(plan, candidate)
        except (OSError, ValueError, subprocess.SubprocessError, KeyError, TypeError):
            audit = dict(passed=False, reason="No valid independent receipt. Check the sample and rerun.")
        decision = "replicated" if audit["passed"] else "hold"
        if audit["passed"]:
            hint = _hint(evidence["hypothesis"])
            engineering = [dict(input=raw, expected=_decode(candidate, raw)) for raw in sorted({r[0] for r in rows})]
            controls = [dict(input=raw, expected=network.TANENBAUM)
                        for raw in sorted(audit["inputs"]) if _decode(candidate, raw) == network.TANENBAUM]
    record = dict(**plan, observations_digest=handoff, hypothesis=evidence["hypothesis"], decision=decision, hint=hint, engineering=engineering,
                  engineering_controls=controls, replication=audit, elapsed_ms=(monotonic_ns()-start)//1_000_000,
                  human_interventions=0, calls=0, cost_micros=None)
    _save(directory/"replication.json", record)
    return record


if __name__ == "__main__":
    if sys.argv[1:] == ["--predict"]:
        print(json.dumps(_predict(json.load(sys.stdin)), sort_keys=True))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("directory", type=Path)
        parser.add_argument("--objective", default=GOAL)
        parser.add_argument("--observations", type=Path, help="Synthetic consent-filtered reports as JSON")
        args = parser.parse_args()
        observations = json.loads(args.observations.read_text()) if args.observations else reports()
        print(json.dumps(run(args.directory, objective=args.objective, observations=observations), indent=2))
