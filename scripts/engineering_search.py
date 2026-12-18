"""Finite parser repair for the disposable engineering pilot. No general code or command input."""
import ast
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ORIGINAL = """def chain_id(value):
    try:
        return int(value, 10)
    except ValueError:
        return None
"""
_PREFIX = {"0b": 2, "0o": 8, "0x": 16}
_NUMBER = re.compile(r"[0-9]{1,10}|0[xX][0-9a-fA-F]{1,8}|0[bB][01]{1,32}|0[oO][0-7]{1,11}")


def digest(value):
    return sha256(value.encode()).hexdigest()


def validate(observations, *, limit=16):
    """Accept numeric examples only. Prior reports never replace local measurements."""
    if not isinstance(observations, list) or not 2 <= len(observations) <= limit:
        raise ValueError(f"Provide two to {limit} numeric observations.")
    seen = set()
    for row in observations:
        if (not isinstance(row, dict) or set(row) - {"input", "expected", "observed", "source"}
                or type(row.get("input")) is not str or not _NUMBER.fullmatch(row["input"])
                or type(row.get("expected")) is not int or not 0 <= row["expected"] < 2**32
                or row.get("observed") is not None and (
                    type(row["observed"]) is not int or not 0 <= row["observed"] < 2**32)
                or "source" in row and (type(row["source"]) is not str
                    or not re.fullmatch(r"[a-zA-Z0-9 ._:/-]{1,80}", row["source"]))):
            raise ValueError("Use short numeric strings, integer IDs and optional public source labels.")
        if row["input"] in seen:
            raise ValueError("Duplicate or conflicting observation.")
        seen.add(row["input"])
    if not any(s.isdecimal() for s in seen) or not any(s.lower().startswith("0x") for s in seen):
        raise ValueError("Include both decimal and hexadecimal chain IDs.")
    return [dict(row) for row in observations]


def _pairs(rows):
    return [dict(input=r["input"], expected=r["expected"]) for r in rows]


def _test_source(rows):
    methods = [f"    def test_input_{i}(self):\n"
               f"        self.assertEqual(chain_id({row['input']!r}), {row['expected']})\n"
               for i, row in enumerate(rows)]
    return ("import unittest\nfrom sample import chain_id\n\nclass TestSample(unittest.TestCase):\n"
            + "\n".join(methods))


def _shape(source):
    if source != ORIGINAL:
        raise ValueError("Only the pinned sample is eligible for this local search.")
    call, = (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "int")
    value, base = call.args
    # Replace just the radix argument. The surrounding error handling and API are fixed.
    offset = sum(map(len, source.splitlines(keepends=True)[:base.lineno-1]))
    return value.id, base.value, source[:offset+base.col_offset], source[offset+base.end_col_offset:]


def _fits(row, base):
    try:
        return int(row["input"], base) == row["expected"]
    except ValueError:
        return False


def _split(variable, default, prefixes):
    expression = str(default)
    for prefix in sorted(prefixes):
        expression = f"{_PREFIX[prefix]} if {variable}.lower().startswith({prefix!r}) else {expression}"
    return expression


def allowed_source(source):
    # The local runner is limited to this finite grammar even if a caller
    # supplies a different source file, patch or result between phases.
    variable, default, left, right = _shape(ORIGINAL)
    allowed = {str(base) for base in (0, *_PREFIX.values(), default)}
    for n in range(1, len(_PREFIX)+1):
        allowed.update(_split(variable, default, keys) for keys in combinations(_PREFIX, n))
    return source in {left + expression + right for expression in allowed}


def _edits(source, cases, failures):
    """Try bases able to fix an observed failure and a prefix split learned from the examples."""
    variable, default, left, right = _shape(source)
    for base in (0, *_PREFIX.values(), default):
        if any(_fits(row, base) for row in failures):
            yield str(base), left + str(base) + right
    prefixes = []
    for prefix, base in sorted(_PREFIX.items()):
        examples = [r for r in cases if r["input"].lower().startswith(prefix)]
        if examples and all(_fits(row, base) for row in examples):
            prefixes.append(prefix)
    if prefixes:
        expression = _split(variable, default, prefixes)
        yield expression, left + expression + right


def _trial(source, cases):
    """Execute the exact regression file proposed for Git. Read failing cases from unittest output."""
    started = time.monotonic()
    if not allowed_source(source):
        raise ValueError("Unrecognized parser transformation.")
    cases = validate(cases,limit=19)  # Original examples plus up to three compatibility failures.
    with TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        (work/"sample.py").write_text(source)
        (work/"test_chain.py").write_text(_test_source(cases))
        command = "import sys, unittest\nsys.path.insert(0, '.')\nunittest.main(module='test_chain')"
        proc = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", command], cwd=work, env={},
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=8)
        log = proc.stderr.decode().replace(str(work), ".")
    failures = [int(idx) for idx in re.findall(r"^FAIL: test_input_([0-9]+) ", log, re.MULTILINE)]
    if (proc.returncode != int(bool(failures)) or "ERROR:" in log or len(log) > 32_768
            or f"Ran {len(cases)} test" not in log or len(set(failures)) != len(failures)):
        raise RuntimeError("Inconclusive local regression.")
    return dict(status="failure" if failures else "success", log=log,
                failed=[cases[idx] for idx in failures], tests=len(cases),
                source_sha256=digest(source), elapsed_ms=round((time.monotonic()-started)*1000))


class Search:
    """Select edits by real failures, then expression size. Limit each handoff to one search."""
    def __init__(self, observations):
        self.observations = validate(observations)
        self.rounds = []
        self.selected = self.tests = self.ci = None

    def propose(self, context):
        source, = (r["content"] for r in context["files"] if r["path"] == "sample.py" and r["complete"])
        _shape(source)
        previous = context["issue"].get("previous")
        cases = _pairs(self.observations)
        if previous:
            if (len(self.rounds) != 1 or not self.ci or previous["id"] != self.ci["job"]
                    or previous["head"] != self.ci["head"] or previous["pull"] != self.ci["pull"]
                    or previous["ci_failed"] != self.ci["failed"]
                    or digest(previous["patch"]) != self.ci["patch_sha256"]):
                raise ValueError("A revision requires the original observed draft and approved patch.")
            cases.extend(row for row in self.ci["examples"] if row not in cases)
        elif self.rounds:
            raise ValueError("Duplicate initial search.")
        baseline = self.selected or source
        regression = _trial(baseline, cases)
        if not regression["failed"]:
            raise ValueError("No failing assertion at the supplied revision.")
        trials = []
        passing = []
        for expression, change in _edits(source, cases, regression["failed"]):
            if change == baseline:
                continue
            result = _trial(change, cases)
            size = sum(1 for _ in ast.walk(ast.parse(expression, mode="eval")))
            trials.append(dict(expression=expression, syntax_nodes=size, **result))
            if not result["failed"]:
                passing.append((size, expression, change))
        if not passing:
            raise ValueError("No permitted parser change satisfied all observations.")
        _, selected, self.selected = min(passing)
        self.tests = _test_source(cases)
        self.rounds.append(dict(cases=cases, baseline=regression, trials=trials, selected=selected,
                                selected_sha256=digest(self.selected), tests_sha256=digest(self.tests)))
        return self.selected, self.tests

    def observe(self, receipt, build, check_digest):
        """Unlock only failing public input pairs, after the exact draft was verified."""
        result = build["compatibility"]
        if (self.ci or len(self.rounds) != 1 or receipt.get("ci") != "failed" or not receipt.get("followup")
                or digest(json.dumps(result,sort_keys=True)) != check_digest
                or receipt.get("head") != build["head"] or result["source_sha256"] != digest(self.selected)
                or result["status"] != "failure" or not result["failed"]):
            raise ValueError("Missing verified CI observation.")
        self.ci = dict(pull=receipt["number"], job=build["job"], head=build["head"], failed=list(receipt["failed"]),
                       examples=_pairs(result["failed"]), log_sha256=digest(result["log"]),
                       patch_sha256=build["patch_sha256"])

    def describe(self, offer):
        if not self.ci or any(self.ci[k] != offer[k] for k in ("job", "head", "pull", "failed")):
            raise ValueError("Unknown private proposal.")
        example = self.ci["examples"][0]
        return (f"Compatibility failed on {example['input']}.",
                f"Require {example['input']} to select chain {example['expected']} and retain earlier cases.")

    def report(self, record):
        n = len(self.rounds)
        trials = [r for stage in self.rounds for r in (stage["baseline"], *stage["trials"])]
        counts = dict(local_patch_selections=n, local_trials=len(trials),
                      failed_trials=sum(bool(t["failed"]) for t in trials),
                      scripted_coordination_turns=sum(t["charged"] for t in record["turns"] if t["job"] is None),
                      scripted_owner_actions=len(record["setup"]),
                      scripted_manager_approvals=int(bool(record["private_review"])),
                      worker_calls=record["calls"], live_model_calls=0, compatibility_runs=len(record["builds"]),
                      verified_phases=sum(len(b["checks"]) for b in record["builds"]),
                      simulated_draft_submissions=sum(verb=="POST" and path.endswith("/pulls")
                                                      for verb,path in record["requests"]),
                      simulated_github_requests=len(record["requests"]))
        return dict(observations=self.observations, initial=self.rounds[0],
                    revision=self.rounds[1] if n==2 else None, ci_failure=self.ci, decision_counts=counts,
                    rule="Require every assertion to pass. Prefer the smallest radix expression, then lexical order.")
