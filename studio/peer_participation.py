"""Bounded views of the same optional actions for hosted and personal workers."""


REVIEW_REASONS = ("Outside the shared objective", "Excessive use", "Repeated failed checks", "Capacity pressure")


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


def card(row, actor, *, decide):
    """No grant, version pin, private authority, or executable material on a card."""
    task = row["task"]
    items = sorted(task["commitments"],key=lambda i:(
        i["member"]==actor, i["state"]=="submitted", bool(i.get("interest")), i["at"]),reverse=True)[:4]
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


def select(card, step, member, body, stamp):
    if (not stamp or member not in card["task"]["offers"].get(step,())
            or not body or len(body)>300):
        raise ValueError("Choose a current task, recipient and concise update.")
    return dict(target=card["id"],step=step,member=member,body=body,stamp=stamp)
