"""Small, independently specified examples for local calculation repairs.

The arithmetic compatibility rule recognizes a complete expression, not a
keyword, a task name or a candidate's selected example. All other expectations
must come from the owner. Never execute stored programs on a read or upgrade.
"""

import ast
from dataclasses import dataclass
import json
import random
import re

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


def _expression(source):
    # Parse only a tiny, bounded expression. No execution, names or calls.
    if len(source) <= 512:
        body = ast.parse(source).body
        if len(body) == 1 and isinstance(body[0], ast.Return):
            return body[0].value


def _field(node):
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "data"
            and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
        return node.slice.value


def _guarded(node, division):
    """Prove that the only change is an absence marker at a zero divisor."""
    if not isinstance(node, ast.IfExp):
        return
    body, other, test = node.body, node.orelse, node.test
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        body, other, test = other, body, test.operand
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.NotEq))
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == 0):
        if isinstance(test.ops[0], ast.Eq):
            body, other = other, body
        test = test.left
    if (isinstance(other, ast.Constant) and other.value is None and ast.dump(body) == ast.dump(division)
            and ast.dump(test) == ast.dump(division.right)):
        return body


def _derive(guard, data):
    """Only for the two proven operands of a migrated, unchanged expression."""
    left = guard.left.value if isinstance(guard.left, ast.Constant) else data[_field(guard.left)]
    divisor = data[_field(guard.right)]
    return store.compact(left / divisor if divisor else None)


# Only a bare arithmetic fault can use the documented absence convention.
# Extra instructions (including explicit or ambiguous fallbacks) require
# owner examples. Never derive an expected answer by interpreting prose.
_BARE = re.compile(
    r"(?:(?:handle|avoid|prevent|fix|guard against) )?(?:an? )?"
    r"(?:(?:division|divide)[ -]by[ -]zero|(?:empty|zero) (?:counts?|divisors?|denominators?))\.?", re.I)


def convention(failure, revision):
    return all(_BARE.fullmatch(" ".join(text.split())) for text in (failure, revision))


def requirement(failure, revision, method):
    """Describe the source of the check without copying arbitrary work text."""
    if method == "owner":
        return "Owner examples define the required result on the failed input and the controls."
    if method != "arithmetic":
        return "The owner must supply the required result and independent examples."
    if convention(failure, revision):
        return "Default for undefined division: return null at zero and preserve the original ratio otherwise."
    # A short literal is a cue for review only, never evidence of correctness.
    for text in (failure, revision):
        match = re.search(r"\breturn (null|true|false|-?\d{1,3}(?:\.\d{1,3})?)\.?$", text, re.I)
        if (match and client_dialogue._safe(text) and not client_dialogue.confidential(text)
                and not client_dialogue._LABEL_PRIVATE.search(text)):
            return f"The description mentions returning {match[1]}. Confirm the intended zero result with owner examples."
    return "The description needs review. The owner must confirm the intended zero result with examples."


def _arithmetic(failed, work):
    """A partial numeric function. Preserve every defined ratio, mark absence with null."""
    if failed["kind"] != "program" or failed["reader"] or len(failed["input_data"]) > 512:
        return
    source = failed["source_code"]
    division = _expression(source)
    if not isinstance(division, ast.BinOp) or not isinstance(division.op, ast.Div):
        return
    denominator, numerator = _field(division.right), _field(division.left)
    fixed = division.left.value if isinstance(division.left, ast.Constant) else None
    if (not denominator or denominator == numerator or
            not numerator and (type(fixed) not in (int, float) or not 0 < abs(fixed) <= 10**12)):
        return
    fixture = json.loads(failed["input_data"])
    if (type(fixture) is not dict or set(fixture) != ({denominator, numerator} if numerator else {denominator})
            or not _show(fixture) or any(type(v) not in (int, float) for v in fixture.values())
            or fixture[denominator] != 0):
        return
    # Derive the controls from the immutable failure, independently of the fix.
    # Distinct divisors and answers exercise more than a single successful input.
    rng = random.Random(source + failed["input_data"])
    controls = []
    supplied = json.loads(work["input_data"])
    for d in rng.sample(range(2, 101), 6):
        data = {denominator: d}
        if numerator:
            data[numerator] = rng.randrange(1, 1000)
        expected = data.get(numerator, fixed) / d
        if not _equal(data, supplied) and all(expected != c["expected"] for c in controls):
            controls.append(dict(input=data, expected=expected))
        if len(controls) == 2:
            guard = _guarded(_expression(work["source_code"]), division)
            original = dict(input=fixture)
            if convention(failed["body"], work["body"]):
                original["expected"] = None
            return guard, [original, *controls]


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


def evaluate(failed, work, *, owner=None, historical=False):
    """Separate executed, matched, and eligible. No authority from an author's own example."""
    fixture = failed["input_data"]
    if not fixture or failed["kind"] != work["kind"]:
        return
    try:
        original = json.loads(fixture)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return
    try:
        reference = None if owner else _arithmetic(failed, work)
    except (SyntaxError, ValueError, TypeError, RecursionError, OverflowError):
        reference = None
    guard, examples = reference or (None, None)
    same = fixture == work["input_data"]
    if same:
        output = work["output"]
    elif historical:
        # The old replay kept only a success flag, without an output.
        output = _derive(guard, original) if guard else ""
    else:
        output = _calculate(work, original)
    method = "owner" if owner else "arithmetic" if examples else "none"
    cases = []
    for i, example in enumerate(owner or examples or [dict(input=original)]):
        data = example["input"]
        case = dict(origin="control" if i else "failure", passed=None)
        if (i or not failed["reader"]) and _show(data, text=bool(i and owner)):
            case["input"] = data
        if i and historical:
            raw = _derive(guard, data) if guard else ""
        else:
            raw = _calculate(work, data) if i else output
        value = json.loads(raw) if raw else None
        if raw and _show(value) and (i or not failed["reader"]):
            case["actual"] = value
        if "expected" in example:
            case["expected"] = example["expected"]
            if raw or not historical:
                case["passed"] = bool(raw) and _equal(value, example["expected"])
            if case["passed"]:
                # A matching owner-supplied string was already explicitly disclosed.
                case["actual"] = value
        if historical and raw and (i or not same):
            case["derived"] = True
        cases.append(case)
    status = "unconfirmed"
    if any(c["passed"] is False for c in cases):
        status = "mismatch"
    elif (guard or owner) and all(c["passed"] for c in cases):
        status = "checked"
    return Replay(failed["id"], work["kind"], work["source_code"], failed["source_code"],
                  work["body"], failed["body"], fixture, work["input_data"], work["output"],
                  bool(output), method, status, store.compact(cases))
