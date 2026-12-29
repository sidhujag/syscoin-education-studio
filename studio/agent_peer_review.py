"""Reviewer-local examples and the bounded summary shared with Studio."""
import re

from . import agent_peer_tools, agent_tools, agent_wasm
from .agent_store import digest


_HASH = re.compile("[a-f0-9]{64}")
_FIELDS = {"stamp","artifact_digest","assessment","inputs","passed","total","ok",
           "suite_sha256","observations_sha256"}


def _hash(value):
    return type(value) is str and _HASH.fullmatch(value)


def validate(report, stamp, artifact=None):
    """Check the exact signed summary without receiving examples or running a tool."""
    if type(report) is not dict or report.get("assessment") not in ("examples","wasm"):
        raise ValueError("Provide a private review report.")
    executable = report["assessment"] == "wasm"
    inputs, passed = report.get("inputs"), report.get("passed")
    if (set(report) != (_FIELDS | {"module_sha256"} if executable else _FIELDS)
            or not all(_hash(report[k]) for k in ("stamp","artifact_digest","suite_sha256","observations_sha256"))
            or report["stamp"] != stamp
            or type(inputs) is not list or not 2 <= len(inputs) <= agent_wasm.LIMITS["cases"]
            or not all(map(_hash,inputs)) or len(set(inputs)) != len(inputs)
            or type(report["total"]) is not int or report["total"] != len(inputs)
            or type(passed) is not int or not 0 <= passed <= len(inputs)
            or report["ok"] is not (passed == len(inputs))
            or executable and not (_hash(report["module_sha256"]) or not passed and report["module_sha256"]=="")):
        raise ValueError("Check the review counts, digests and distinct inputs.")
    if artifact is not None and (report["artifact_digest"] != digest(artifact)
            or executable != (artifact["abi"] == agent_wasm.ABI)):
        raise ValueError("The exact reviewed implementation changed.")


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
        if (type(cases) is not list or not 2 <= len(cases) <= agent_wasm.LIMITS["cases"]
                or any(type(c) is not dict or set(c)!={"input","output","observed"} for c in cases)):
            raise ValueError("Give distinct local examples with input, output and observed result.")
        for case in cases:
            for field in case:
                value = agent_wasm.encode(case[field],"string",output=field!="input")
                agent_tools._plain(value,agent_wasm.LIMITS["input_bytes"])
        inputs = [agent_wasm.digest(c["input"]) for c in cases]
        passed = sum(c["observed"]==c["output"] for c in cases)
        check = dict(passed=passed,total=len(cases),ok=passed==len(cases),suite_sha256=agent_wasm.digest(cases),
                     observations_sha256=agent_wasm.digest([c["observed"] for c in cases]))
    summary = dict(stamp=digest(card),artifact_digest=digest(artifact),inputs=inputs,
                   assessment="wasm" if executable else "examples",
                   **{k:check[k] for k in ("passed","total","ok","suite_sha256","observations_sha256")})
    if executable:
        summary["module_sha256"] = check["module_sha256"]
    validate(summary,digest(card),artifact)
    return summary
