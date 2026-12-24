"""Independently supplied examples for local calculation checks.

No task wording, arithmetic expression or author's chosen example defines
an expected output. Only an authenticated owner's examples support a check.
"""

from dataclasses import dataclass
import json

from . import client_dialogue, org_store as store


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Specify each field once.")
    return result


def _equal(a, b):
    """JSON equality, with numeric equivalence but separate booleans."""
    if type(a) in (int, float):
        return type(b) in (int, float) and a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(_equal(v, w) for v, w in zip(a, b))
    return a == b


def _small(value, *, text=False, depth=0):
    """Keep a complete, bounded value or omit it. Never send raw readings or code."""
    if depth > 6:
        return False
    if isinstance(value, dict):
        return all(_small(k, text=True) and _small(v, text=text, depth=depth+1) for k, v in value.items())
    if isinstance(value, list):
        return all(_small(v, text=text, depth=depth+1) for v in value)
    if isinstance(value, str):
        return (text and len(value) <= 40 and value.isprintable() and client_dialogue._safe(value)
                and not client_dialogue.confidential(value) and not client_dialogue._LABEL_PRIVATE.search(value))
    return value is None or type(value) is bool or type(value) in (int, float) and abs(value) <= 10**15


def _show(value, *, text=False):
    return _small(value, text=text) and len(store.compact(value).encode()) <= 512


def owner_examples(expected, controls, failed, work):
    """Only the authenticated owner's action can provide this input."""
    try:
        if not isinstance(expected, str) or not isinstance(controls, str):
            raise ValueError
        if len(expected.encode()) > 512 or len(controls.encode()) > 4500:
            raise ValueError
        answer = json.loads(expected, object_pairs_hook=_unique)
        extra = json.loads(controls, object_pairs_hook=_unique)
        if (not _show(answer, text=True) or type(extra) is not list or not 2 <= len(extra) <= 4
                or any(type(c) is not dict or set(c) != {"input", "expected"} or
                       not all(_show(v, text=True) for v in c.values()) for c in extra)):
            raise ValueError
        original = json.loads(failed["input_data"])
        seen = [original, json.loads(work["input_data"])]
        for example in extra:
            if any(_equal(example["input"], item) for item in seen):
                raise ValueError("Repeated example.")
            seen.append(example["input"])
        if all(_equal(extra[0]["expected"], c["expected"]) for c in extra[1:]):
            raise ValueError
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError("Supply the expected JSON and 2–4 fresh, distinct examples with varied expected "
                         "results. Use small values and omit private text.") from None
    return [dict(input=original, expected=answer), *extra]


def requirement(method):
    """Describe the source of the independent check, not the author's prose."""
    if method == "owner":
        return "Owner examples define the required result on the failed input and the controls."
    if method == "arithmetic":
        return "Historical automatic check. New checks require independently supplied owner examples."
    return "The owner must supply the required result and independent examples."


def _calculate(work, data):
    from . import org_work
    try:
        result = org_work.calculation(work["kind"], work["source_code"], data)
        if result["ok"]:
            return result["output"]
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return ""


@dataclass(frozen=True, repr=False)
class Replay:
    failed: int
    kind: str
    source: str
    original_source: str
    description: str
    original_description: str
    fixture: str
    supplied: str
    output: str
    executed: bool
    method: str
    status: str
    cases: str

    def matches(self, failed, work):
        return (self.failed == failed["id"] and self.kind == work["kind"] == failed["kind"]
                and self.fixture == failed["input_data"] and self.original_source == failed["source_code"]
                and self.source == work["source_code"]
                and self.description == work["body"] and self.original_description == failed["body"]
                and self.supplied == work["input_data"] and self.output == work["output"])


def evaluate(failed, work, *, owner=None):
    """Separate execution from independently checked correctness."""
    fixture = failed["input_data"]
    if not fixture or failed["kind"] != work["kind"]:
        return
    try:
        original = json.loads(fixture)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return
    output = work["output"] if fixture == work["input_data"] else _calculate(work, original)
    method = "owner" if owner is not None else "none"
    cases = []
    for i, example in enumerate(owner if owner is not None else [dict(input=original)]):
        data = example["input"]
        case = dict(origin="control" if i else "failure", passed=None)
        if (i or not failed["reader"]) and _show(data, text=bool(i and owner)):
            case["input"] = data
        raw = _calculate(work, data) if i else output
        value = json.loads(raw) if raw else None
        if raw and _show(value) and (i or not failed["reader"]):
            case["actual"] = value
        if "expected" in example:
            case["expected"] = example["expected"]
            case["passed"] = bool(raw) and _equal(value, example["expected"])
            if case["passed"]:
                # A matching owner-supplied string was already explicitly disclosed.
                case["actual"] = value
        cases.append(case)
    status = "unconfirmed"
    if any(c["passed"] is False for c in cases):
        status = "mismatch"
    elif owner is not None and all(c["passed"] for c in cases):
        status = "checked"
    return Replay(failed["id"], work["kind"], work["source_code"], failed["source_code"],
                  work["body"], failed["body"], fixture, work["input_data"], work["output"],
                  bool(output), method, status, store.compact(cases))
