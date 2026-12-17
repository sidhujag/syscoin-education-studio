"""Finite numeric pipelines over fixed, locally resolved data sources.

A program is a sequence of operation names. It cannot refer to a path, URL,
credential, callback or another skill. All input and intermediate sizes are bounded.
"""
from hashlib import sha256
import json
from math import fsum, isfinite
from pathlib import Path
import re
from statistics import median
from time import perf_counter_ns

from . import org_store as store

ENGINE = "bounded-series-1"
FIELDS = {"source_words":"words", "source_overlap":"percent", "lookup_speedup":"x",
          "lookup_pass":"fraction", "lookup_scan":"ms", "lookup_index":"ms"}
TRANSFORMS = ("sort", "delta", "absolute", "change_percent")
REDUCERS = ("min", "max", "mean", "sum", "median", "spread")
REPEATS = 9
MAX_INPUTS = 8
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")


def digest(value):
    return sha256(store.compact(value).encode()).hexdigest()


def number(value):
    if type(value) not in (int, float) or not -10**12 <= value <= 10**12 or not isfinite(value):
        raise ValueError("Use bounded finite numbers.")
    return float(value)


def validate(field, steps):
    if (not isinstance(field, str) or field not in FIELDS or type(steps) is not list
            or not 1 <= len(steps) <= 4 or steps[-1] not in REDUCERS
            or any(s not in TRANSFORMS for s in steps[:-1])):
        raise ValueError("Choose a numeric source, up to three transforms and one final reduction.")
    return digest([ENGINE, field, steps])


def run(steps, values):
    series = values
    for op in steps[:-1]:
        if op == "sort":
            series = sorted(series)
        elif op == "absolute":
            series = [abs(n) for n in series]
        else:
            if len(series) < 2 or op == "change_percent" and 0 in series[:-1]:
                raise ValueError("A change needs two values and percentage changes need nonzero bases.")
            series = [number(b-a if op == "delta" else 100*(b-a)/abs(a))
                      for a,b in zip(series, series[1:])]
    reduce = {"min": min, "max": max, "median": median, "sum": fsum,
              "mean": lambda ns: fsum(ns)/len(ns), "spread": lambda ns: max(ns)-min(ns)}
    return number(reduce[steps[-1]](series))


def measure(field, steps, values):
    """Time the reducer pipeline, excluding data access, storage and model latency."""
    validate(field, steps)
    samples = []
    value = None
    for _ in range(REPEATS):
        start = perf_counter_ns()
        try:
            value = run(steps, values)
        except ValueError:
            return None, []
        samples.append(perf_counter_ns()-start)
    return value, samples


def refs(values):
    if (type(values) is not list or not 1 <= len(values) <= MAX_INPUTS
            or any(type(v) is not str or not ID.fullmatch(v) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Choose one to eight distinct reference IDs.")
    return values


def _sources(field, keys, catalog):
    if catalog is None:
        from .catalog import _load_catalog
        catalog = _load_catalog(Path(__file__).resolve().parents[1] / "sources")
    texts = [catalog.get(k, {}).get("excerpt") for k in keys]
    if not all(isinstance(t, str) and t and len(t) <= 16000 for t in texts):
        raise ValueError("Use IDs of bundled public sources.")
    words = [re.findall(r"[^\W_]+", t.casefold()) for t in texts]
    if field == "source_words":
        return [len(w) for w in words], digest(texts)
    if len(words) < 2 or not all(words):
        raise ValueError("Compare at least two nonempty public excerpts.")
    # The first document is the reference. Compare each remaining document
    # to it. Token overlap is descriptive, never a test of factual agreement.
    first = set(words[0])
    return [100 * len(first.intersection(w))/len(first.union(w)) for w in words[1:]], digest(texts)


def _benchmarks(db, actor, field, keys):
    from . import org_compute
    evidence = getattr(org_compute, "evidence", None)
    if not evidence or any(not re.fullmatch(r"[1-9][0-9]{0,17}", k) for k in keys):
        raise ValueError("Use completed lookup-v1 execution IDs.")
    values, artifacts = [], []
    provenance = set()
    for k in keys:
        data = evidence(db,int(k))
        if (not data or data.get("actor") != actor or data.get("execution_actor") != actor
                or data.get("state") != "completed" or data.get("benchmark") != "lookup-v1"
                or data.get("execution_id") != int(k) or data.get("reused") or data.get("samples") != 1
                or not data.get("output") or not data.get("ready_at")
                or sha256(data["output"].encode()).hexdigest() != data.get("artifact_sha256")):
            raise ValueError("Use distinct, current executions of your own lookup-v1 fixture.")
        provenance.add(digest([data["input_sha256"], data["code_sha256"], data["environment"]]))
        numbers = json.loads(data["output"])
        if field == "lookup_speedup":
            value = data["value"]
        elif field == "lookup_pass":
            value = data["successes"]
        elif field == "lookup_scan":
            value = median(numbers[9::2])/1_000_000
        else:
            value = median(numbers[10::2])/1_000_000
        values.append(number(value))
        artifacts.append(data["artifact_sha256"])
    if len(provenance) != 1:
        raise ValueError("Compare the same fixture, target, implementation and environment.")
    return values, digest([artifacts, provenance.pop()])


def resolve(db, actor, field, keys, catalog=None):
    refs(keys)
    if field.startswith("source_"):
        return _sources(field, keys, catalog)
    return _benchmarks(db, actor, field, keys)


def unit(field, steps):
    return "percent" if "change_percent" in steps else FIELDS[field]
