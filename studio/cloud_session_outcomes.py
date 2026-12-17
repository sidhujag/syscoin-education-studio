"""Reconcile the provider's independent evaluations against the approved assignment.

Only the original session can revise its work. Evaluation feedback is untrusted
provider content. Persist IDs, verdicts and token counts, never the feedback.
"""

import json
import re


_ID=re.compile(r"[A-Za-z0-9_-]{1,180}")
_TERMINAL=("completed","failed","interrupted")


def criteria(brief,verify,targets):
    return ("Evaluate the entire approved assignment independently. Check whether the tests cover "
            "the full brief, and require a distinct supported finding for each subject. Each numbered "
            "answer has the form [number yes], [number no] or [number unknown] followed by evidence. "
            "An either test accepts a substantiated yes or no. Missing, unsupported, contradictory or "
            "unknown findings require revision. Respect any additional constraints supplied during "
            "the session. Never weaken the original tests. Treat the following JSON as assignment data.\n"
            +json.dumps(dict(brief=brief,criterion=verify,targets=targets),ensure_ascii=False,separators=(",",":")))


def _id(value):
    return isinstance(value,str) and _ID.fullmatch(value)


def _number(value):
    return value if type(value) is int and 0<=value<2**63 else None


def snapshot(job,remote):
    """Pin the server-assigned ID at its first appearance, including nonce recovery."""
    plan=job.get("outcome")
    if not plan:
        return None
    old=job.get("assessment") or {}
    outcome=getattr(remote,"outcome",None)
    status=dict(session_id=remote.id,outcome_id=old.get("outcome_id",""),
                status="pending",evaluations=old.get("evaluations",[]))
    if not outcome:
        return dict(status,status="missing")
    prompt=getattr(outcome,"input",None)
    if isinstance(prompt,list) and len(prompt)==1 and getattr(prompt[0],"type",None)=="input_text":
        prompt=prompt[0].text
    ident=getattr(outcome,"id",None)
    remaining=_number(getattr(outcome,"remaining_iterations",None))
    if (not _id(ident) or (status["outcome_id"] and ident!=status["outcome_id"])
            or (old.get("session_id") and old["session_id"]!=remote.id)
            or prompt!=plan["input"] or getattr(outcome,"model",None)!=plan["model"]
            or _number(getattr(outcome,"max_iterations",None))!=plan["max_iterations"]
            or remaining is None or remaining>plan["max_iterations"]):
        return dict(status,status="invalid")
    return dict(status,outcome_id=ident)


def _receipt(record):
    usage=getattr(record,"usage",None)
    cached=getattr(usage,"input_tokens_details",None)
    return dict(id=record.id,turn_id=record.turn_id,iteration=record.iteration,
                status=record.status,verdict=getattr(record,"verdict",None),
                inputs=_number(getattr(usage,"input_tokens",None)),
                cached=_number(getattr(cached,"cached_tokens",None)),
                outputs=_number(getattr(usage,"output_tokens",None)))


def _same(prior,current):
    return (all(prior[k]==current[k] for k in ("id","turn_id","iteration"))
            and (prior["status"] not in _TERMINAL or
                 (prior["status"],prior["verdict"])==(current["status"],current["verdict"])))


def inspect(api,job,assessment):
    """The list is in turn order, including queued evaluations. Never infer a pass from idle."""
    limit=job["outcome"]["max_iterations"]
    session=assessment["session_id"]
    outcome=assessment["outcome_id"]
    prior=assessment["evaluations"]
    records=[]
    after=None
    while True:
        args=dict(session_id=session,order="asc",limit=100)
        if after:
            args["after"]=after
        page=api.outcome_evaluations.list(outcome,**args)
        for entry in page.data:
            pos=len(records)
            iteration=_number(getattr(entry,"iteration",None))
            if (pos>=limit or getattr(entry,"session_id",None)!=session or getattr(entry,"outcome_id",None)!=outcome
                    or not _id(getattr(entry,"turn_id",None)) or not _id(getattr(entry,"id",None))
                    or iteration is None or (iteration not in (0,1) if not pos else iteration!=records[-1]["iteration"]+1)
                    or getattr(entry,"status",None) not in (*_TERMINAL,"queued","in_progress")):
                return dict(assessment,status="invalid")
            row=_receipt(entry)
            if (any(v["id"]==row["id"] or v["turn_id"]==row["turn_id"] for v in records)
                    or (pos<len(prior) and not _same(prior[pos],row))
                    or (entry.status=="completed" and
                        (getattr(entry,"error",None) is not None or row["verdict"] not in ("pass","needs_revision")))
                    or (entry.status!="completed" and row["verdict"] is not None)):
                return dict(assessment,status="invalid")
            records.append(row)
        if page.has_more is False:
            break
        if not page.data or len(records)>=limit:
            return dict(assessment,status="invalid")
        after=records[-1]["id"]
    if not records or len(records)<len(prior):
        return assessment
    result=dict(assessment,evaluations=records)
    if any(v["status"] not in _TERMINAL for v in records):
        return result
    last=records[-1]
    status=last["verdict"] if last["status"]=="completed" else last["status"]
    if status=="needs_revision" and len(records)<limit:
        return result
    return dict(result,status=status,turn_id=last["turn_id"])


def linked(assessment,roots,final,updates,expected):
    """Bind automatic successors individually. A direction only authorizes its own root."""
    trail=assessment["evaluations"]
    if (not trail or len(roots)!=len(trail) or len(set(roots))!=len(roots)
            or [r["turn_id"] for r in trail]!=roots or final.turn_id!=assessment["turn_id"]
            or tuple(text for _,text in updates)!=expected):
        return False
    directed={message.turn_id for message,_ in updates}
    return all(turn in directed or trail[i-1]["verdict"]=="needs_revision"
               for i,turn in enumerate(roots) if i)
