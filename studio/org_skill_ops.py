"""Validate historical numerical releases and resolve their input receipts."""
from hashlib import sha256
import json
from math import isfinite
import re
from statistics import median

from . import org_store as store

ENGINE = "bounded-series-1"
FIELDS = {"lookup_speedup":"x",
          "lookup_pass":"fraction", "lookup_scan":"ms", "lookup_index":"ms"}
TRANSFORMS = ("sort", "delta", "absolute", "change_percent")
REDUCERS = ("min", "max", "mean", "sum", "median", "spread")
REPEATS = 9
MAX_INPUTS = 8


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


def resolve(db, actor, field, keys):
    """Read the original inputs and bind them to current, checked receipts."""
    from . import org_compute
    if field not in FIELDS:
        raise ValueError("Choose a supported numeric source.")
    if (type(keys) is not list or not 1 <= len(keys) <= MAX_INPUTS
            or any(type(k) is not str or not re.fullmatch(r"[1-9][0-9]{0,17}", k) for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError("Use one to eight distinct lookup-v1 execution IDs.")
    values, artifacts = [], []
    provenance = set()
    for k in keys:
        data = org_compute.evidence(db,int(k))
        if (not data or data.get("actor") != actor or data.get("execution_actor") != actor
                or data.get("state") != "completed" or data.get("benchmark") != "lookup-v1"
                or data.get("execution_id") != int(k) or data.get("reused") or data.get("samples") != 1
                or not data.get("output") or not data.get("ready_at")
                or sha256(data["output"].encode()).hexdigest() != data.get("artifact_sha256")):
            raise ValueError("Use distinct, current executions of your own lookup-v1 fixture.")
        provenance.add(digest([data["input_sha256"], data["code_sha256"], data["environment"]]))
        if field == "lookup_speedup":
            value = data["value"]
        elif field == "lookup_pass":
            value = data["successes"]
        else:
            start = 9 if field == "lookup_scan" else 10
            value = median(json.loads(data["output"])[start::2])/1_000_000
        values.append(number(value))
        artifacts.append(data["artifact_sha256"])
    if len(provenance) != 1:
        raise ValueError("Compare the same fixture, target, implementation and environment.")
    return values, digest([artifacts, provenance.pop()])
