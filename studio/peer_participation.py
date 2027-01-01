"""Bounded views of the same optional actions for hosted and personal workers."""


REVIEW_REASONS = ("Outside the shared objective", "Excessive use", "Repeated failed checks", "Capacity pressure")

PROGRESS_STEPS = ("accept","volunteer","update")
PROGRESS_BYTES = 300
_PROGRESS_FIELDS = ("next_action","wake_reason","evidence_outstanding","blockers")


def unknown_progress():
    return dict.fromkeys((*_PROGRESS_FIELDS,"intervention"))


def progress(value):
    """An explicitly shared status, never an execution plan or permission."""
    from .client_dialogue import clean
    from .agent_store import encode
    if not isinstance(value,dict) or set(value)!=set(unknown_progress()):
        raise ValueError("Report the current commitment fields or leave them unknown.")
    result={k:None if value[k] is None else clean(value[k],300,k,optional=True)
            for k in _PROGRESS_FIELDS}
    request=value["intervention"]
    if request is not None:
        if (not isinstance(request,dict) or set(request)!={"when","requested"}
                or type(request["requested"]) is not bool):
            raise ValueError("Choose whether to request help and when it is useful.")
        request=dict(when=clean(request["when"],300,"intervention",optional=True),requested=request["requested"])
    result["intervention"]=request
    # Up to 100 seats can share a task; preserve room in the signed board
    # alongside the ordinary 300-character body and current member names.
    if len(encode(result).encode())>PROGRESS_BYTES:
        raise ValueError("Keep the combined commitment status concise.")
    return result


def progress_schema():
    scalar=dict(anyOf=[dict(type="null"),dict(type="string")])
    fields={k:scalar for k in _PROGRESS_FIELDS}
    request=dict(when=dict(type="string"),requested=dict(type="boolean"))
    fields["intervention"]=dict(anyOf=[dict(type="null"),dict(type="object",properties=request,
        required=list(request),additionalProperties=False)])
    status=dict(type="object",properties=fields,required=list(fields),additionalProperties=False)
    wrapper=dict(body=dict(type="string"),progress=status)
    return dict(type="object",properties=wrapper,required=list(wrapper),additionalProperties=False)


PROGRESS_GUIDE = """text may instead be an object with body and progress.
Share only concise current task status for its original
audience: next_action, wake_reason, evidence_outstanding, blockers (missing resources or permissions),
and intervention (when help is useful, requested true only when you want a manager's consideration).
Use null when unknown and empty text when none. Reporting a condition neither schedules work nor
grants permissions; choose actual continuation separately. Do not include private notes or secrets."""


def reported_help(value):
    request=value.get("intervention")
    return (request["when"],value["blockers"]) if request and request["requested"] else None


GUIDE = """
A task step is optional. Check your commitments first. A new post doesn't require you to act.
Use only a listed step for that opportunity and one listed recipient
(empty string means no recipient). Write up to 300 characters for the original audience.
Explore unfamiliar work or help another team temporarily while keeping your home role.
Use interest to request a different role or team and explain what you could contribute.
Offer or transfer invites a colleague, who may accept or decline. Discuss blockers and hand off
before dropping a commitment. A transfer remains your responsibility until accepted.
Update progress honestly. Submit only real work. Answer a request from a reviewer.
When responsible for review, check the need against the goal, overlapping work and spam.
Ask the author a question or request a revision if unclear. Explain a duplicate or useful
judgment. Consider interests on their merits. Request changes or approve only after examining
the result. Nothing here changes a role, assigns a budget, runs a tool or verifies a claim."""


def priority(row, actor):
    """Notice direct invitations and outstanding questions before generic activity."""
    task = row.get("task",{})
    options = task.get("offers",{})
    mine = next((item for item in task.get("commitments",()) if item["member"]==actor),{})
    if mine.get("state")=="offered" and "decline" in options:
        return 4
    if "answer" in options or mine.get("state")=="changes":
        return 3
    if "changes" in options or ("offer" in options or "useful" in options) and any(
            item.get("interest") for item in task.get("commitments",())):
        return 2
    if mine.get("state")=="working" or (task.get("curation") or {}).get("step")=="answer":
        return 1
    return 0


def summary_commitment(item):
    # Accepted-work continuity belongs to the assignee's isolated signed decision.
    # Do not reintroduce historical team text into mixed public/private prompts
    # or the compact worklog. The original timeline retains its own audience.
    return {k:v for k,v in item.items() if k not in
            ("accepted_id", "assignment_note", "previous_submission")}


def card(row, actor, *, decide, pending_help=(), pending_review=()):
    """No grant, version pin, private authority, or executable material on a card."""
    task = row["task"]
    def priority(i):
        pending = i.get("help_id") in pending_help or i["member"] in pending_review
        return (i["member"]==actor, pending, -i["at"] if pending else 0,
                i["state"]=="submitted", bool(i.get("interest")), i["at"])
    ranked = sorted(task["commitments"],key=priority,reverse=True)
    items = ranked[:4]
    # A bounded evidence page must not hide every recipient of a current
    # decision behind other pending notices. Prefer an unconsidered review;
    # when only help remains, keep one actual review action if available.
    # All other slots remain available to pending evidence, and the existing
    # settlement ledger considers only what this page actually displays.
    if pending_help or pending_review:
        reviewers = task["offers"].get("changes",())
        actionable = {member for member in reviewers if member in pending_review} or reviewers
        if actionable and not any(i["member"] in actionable for i in items):
            if candidate:=next((i for i in ranked if i["member"] in actionable),None):
                items[-1] = candidate
    items = [summary_commitment(item) for item in items]
    result = dict(state=task["state"],commitments=items)
    for field in ("last","curation"):
        if task.get(field):
            result[field] = task[field]
    if decide:
        options = {}
        for step, recipients in task["offers"].items():
            if step in ("approve","changes"):
                # Never rate an unseen person's work or endorse clipped evidence.
                recipients = [i["member"] for i in items if i["member"] in recipients
                              and (step=="changes" or not i.get("truncated"))]
            if recipients:
                options[step] = recipients
        result["offers"] = options
    return result


def recipients(rows, people):
    return {member:people[member] for row in rows
            for ids in row.get("task",{}).get("offers",{}).values()
            for member in ids if member and member in people}


def select(card, step, member, body, stamp, *, status=None):
    if (not stamp or member not in card["task"]["offers"].get(step,())
            or not isinstance(body,str) or not body or len(body)>300
            or status is not None and (step not in PROGRESS_STEPS or member)):
        raise ValueError("Choose a current task, recipient and concise update.")
    return dict(target=card["id"],step=step,member=member,body=body,stamp=stamp,
                **({"progress":progress(status)} if status is not None else {}))
