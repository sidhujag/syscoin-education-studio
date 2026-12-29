"""An independent review of a release. Worked examples are an optional local aid."""
import json
import re

from . import agent_peer_tools, agent_store, agent_tools, agent_wasm
from .agent_store import digest


_HASH = re.compile("[a-f0-9]{64}")
_MAX_EXAMPLES = 6
_FIELDS = {"stamp","artifact_digest","assessment","inputs","passed","total","ok",
           "suite_sha256","observations_sha256"}


def _hash(value):
    return type(value) is str and _HASH.fullmatch(value)


def assess(selected, *, summary, ok):
    """Bind a public description of an independent check to the assigned version."""
    card = selected["record"]["review"]
    if card["state"] != "pending":
        raise ValueError("Select the pending review source.")
    artifact = agent_peer_tools.validate(selected["artifact"])
    result = dict(stamp=digest(card), artifact_digest=digest(artifact), summary=summary, ok=ok)
    validate(result, result["stamp"], artifact)
    return result


def validate(report, stamp, artifact=None):
    """Check the exact signed summary without receiving examples or running a tool."""
    if (type(report) is not dict or not _hash(stamp) or report.get("stamp") != stamp
            or not _hash(report.get("artifact_digest")) or type(report.get("ok")) is not bool):
        raise ValueError("Check the current release and the review outcome.")
    if artifact is not None and report["artifact_digest"] != digest(artifact):
        raise ValueError("The exact reviewed implementation changed.")
    if set(report) == {"stamp", "artifact_digest", "summary", "ok"}:
        agent_tools._plain(report["summary"], 240)
        return
    if report.get("assessment") not in ("examples","wasm"):
        raise ValueError("Provide a public summary or a local example report.")
    executable = report["assessment"] == "wasm"
    inputs, passed = report.get("inputs"), report.get("passed")
    if (set(report) != (_FIELDS | {"module_sha256"} if executable else _FIELDS)
            or not all(_hash(report[k]) for k in ("suite_sha256","observations_sha256"))
            or type(inputs) is not list or not 2 <= len(inputs) <= _MAX_EXAMPLES
            or not all(map(_hash,inputs)) or len(set(inputs)) != len(inputs)
            or type(report["total"]) is not int or report["total"] != len(inputs)
            or type(passed) is not int or not 0 <= passed <= len(inputs)
            or report["ok"] is not (passed == len(inputs))
            or executable and not (_hash(report["module_sha256"]) or not passed and report["module_sha256"]=="")):
        raise ValueError("Check the review counts, digests and distinct inputs.")
    if artifact is not None and executable != (artifact["abi"] == agent_wasm.ABI):
        raise ValueError("The exact reviewed implementation changed.")


def outgoing(request):
    """Only current review payloads can leave the worker, including an outbox retry."""
    decision = request.get("decision")
    fields = {"action","grant","operation","target","stamp","decision",
              "report" if decision=="evaluate" else "reason"}
    if (set(request)!=fields or decision not in ("evaluate","approve","reject")
            or type(request["target"]) is not int or not _hash(request["stamp"])
            or not all(type(request[key]) is str for key in ("grant","operation"))):
        raise ValueError("Choose a fresh review using the current signed report.")
    if decision=="evaluate":
        validate(request["report"],request["stamp"])
    else:
        agent_tools._plain(request["reason"],240)


def _example(value, limit):
    """Compare exact JSON, including the distinction between booleans and numbers."""
    try:
        raw = agent_store.encode(value).encode()
        # Plain strings retain their original UTF-8 bounds, excluding JSON escapes.
        size = len(value.encode()) if type(value) is str else len(raw)
        if size>limit or json.loads(raw)!=value:
            raise ValueError
        agent_store._check(value)
    except (ValueError, TypeError, RecursionError):
        raise ValueError("Use bounded JSON without credentials for each private example.") from None
    return raw


def report(selected, cases):
    """Evaluate an assigned source locally. Only the returned summary may be shared."""
    card = selected["record"]["review"]
    artifact = agent_peer_tools.validate(selected["artifact"])
    if card["state"] != "pending":
        raise ValueError("Select the pending review source.")
    executable = artifact["abi"] == agent_wasm.ABI
    if executable:
        inputs = agent_tools._tests(cases,artifact["contract"],minimum=2)
        check = agent_tools._measure(artifact,cases,defer_unavailable=True)
        if check["error"] == agent_wasm.UNAVAILABLE:
            raise agent_wasm.RunnerUnavailable(agent_wasm.UNAVAILABLE)
    else:
        # A non-WASM contract describes the task in prose. The reviewer
        # supplies bounded worked examples for both instructions and tools.
        if (type(cases) is not list or not 2 <= len(cases) <= _MAX_EXAMPLES
                or any(type(c) is not dict or set(c)!={"input","output","observed"} for c in cases)):
            raise ValueError("Give distinct local examples with input, output and observed result.")
        passed = 0
        for case in cases:
            _example(case["input"],32768)
            passed += _example(case["output"],4096)==_example(case["observed"],4096)
        inputs = [agent_wasm.digest(c["input"]) for c in cases]
        check = dict(passed=passed,total=len(cases),ok=passed==len(cases),suite_sha256=agent_wasm.digest(cases),
                     observations_sha256=agent_wasm.digest([c["observed"] for c in cases]))
    summary = dict(stamp=digest(card),artifact_digest=digest(artifact),inputs=inputs,
                   assessment="wasm" if executable else "examples",
                   **{k:check[k] for k in ("passed","total","ok","suite_sha256","observations_sha256")})
    if executable:
        summary["module_sha256"] = check["module_sha256"]
    validate(summary,digest(card),artifact)
    return summary
