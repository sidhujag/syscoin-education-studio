"""Read and settle previously recorded turn accounting; never authorize new model work."""
from . import org_capacity, org_dispatch, org_work as work
from .org_store import DAY

class Interrupted(Exception):
    """An exact source/permission no longer matches."""

_RESERVED = "Keeping the remaining calls for voice and private owner messages."
_SPACING = "Spacing out background turns across the rolling 24-hour window."
_HOURLY = "Spacing out turns to keep capacity for later."
_PACING = (_RESERVED, _SPACING, _HOURLY)
_API_WAIT = "Waiting for hosted API capacity."

# Fixed messages only. Provider failures and exceptions may contain private input.
_REJECTIONS = {
    "Only an author can revise their work.": "Start new work instead of revising a colleague's attachment.",
    "Use the latest revision.": "This work has a newer revision.",
    "Keep a funding plan separate from other work.": "Use a separate revision history for a funding plan.",
    "Use a neutral personal reminder.": "The reminder must be neutral.",
    "Choose a current reminder on your own agenda.": "Choose a current personal reminder.",
    "That occurrence has already changed. Check the current agenda.": "The reminder changed before the reply arrived.",
    "Keep simulated reactions private and hypothetical.": "A simulated reaction claimed real-world experience.",
    "Keep credentials and keys out of the organization.": "The reply contained material that cannot be stored.",
    "A program or chart needs source code.": "A program or chart needs source code.",
    "The turn did not match the member's role.": "The reply did not match the member's role.",
}
for _label, _limit in (("subject",125), ("message",1200), ("title",125), ("report",2000),
        ("next objective",400), ("personal lesson",1250), ("outlook",800), ("reason for change",280),
        ("trait",160), ("reason",500), ("question",300), ("change of view",400), ("reminder",200),
        ("program",9000), ("memory",2500)):
    _REJECTIONS[f"Use up to {_limit} characters for {_label}."] = (
        f"Check the {_label} field (maximum {_limit} characters).")
    _REJECTIONS[f"Use plain text for {_label}."] = f"Use plain text for the {_label} field."


# Only these field errors are local to a member. Missing and excessive text
# shared a receipt before the validator started checking emptiness separately.
_WORK_FORMAT = {}
_OLD_WORK_ERRORS = set()
for _label, _limit in (("work title",work.TITLE_LIMIT), ("work description",work.BODY_LIMIT)):
    _WORK_FORMAT[f"The {_label} is empty."] = f"The {_label} is empty."
    _WORK_FORMAT[f"Use up to {_limit} characters for {_label}."] = f"The {_label} exceeds {_limit} characters."
    _WORK_FORMAT[f"Use plain text for {_label}."] = f"Use plain text for the {_label} field."
    _OLD_WORK_ERRORS.add(f"Check the {_label} field (maximum {_limit} characters).")
_REJECTIONS.update(_WORK_FORMAT)


def allowance(db, now):
    row = db.execute("""SELECT count(*) AS calls,min(sent_at) AS first,
        coalesce(sum(input_tokens),0) AS input_tokens,coalesce(sum(output_tokens),0) AS output_tokens,
        count(*) FILTER (WHERE input_tokens IS NULL) AS awaiting,
        count(*) FILTER (WHERE sent_at>?) AS recent,min(sent_at) FILTER (WHERE sent_at>?) AS earliest
        FROM org_turns WHERE charged=1 AND sent_at>?""",(now-3600,now-3600,now-DAY)).fetchone()
    return dict(row)


def provider_hold(ctl, now):
    # A local formatting failure counts toward the stop guard but cannot
    # turn ordinary pacing into a provider outage. An unspent refusal can
    # impose a real pause even when no charged failure has occurred.
    issue = ctl["issue"]
    return ctl["next_at"]>now and (issue == _API_WAIT or
        (ctl["failures"]>0 and issue!="" and issue not in _PACING))


def busy_engineers(db, now):
    from . import org_coding
    return [r[0] for r in db.execute("""SELECT engineer_id FROM org_coding
        WHERE status IN ('working','testing','submitting') AND deadline>?""",(now,))] if org_coding.installed(db) else []


def receipt(db, key, now, usage, status, result="", unspent=False, *, uncertain=False):
    # A lost lease or Stop suppresses the answer, never the usage. Replayed
    # callbacks cannot account a second time or change the terminal outcome.
    # Only a confirmed local response can explicitly return a zero-cost
    # receipt. Nonzero usage always wins over a conflicting refund flag.
    unspent = unspent and usage in (None, (0,0))
    inp, out = usage or (None,None)
    changed = db.execute("""UPDATE org_turns SET finished_at=?,input_tokens=?,output_tokens=?,
           charged=CASE WHEN ? THEN 0 ELSE charged END,
           status=CASE WHEN status IN ('preparing','working') THEN ? ELSE status END,
           result=? WHERE id=? AND finished_at IS NULL""", (now,inp,out,unspent,status,result,key))
    if changed.rowcount and not uncertain:
        # A superseded check ended before the next send. Even if its search
        # was paid, the answer is known unsent and needs no retry.
        org_dispatch.settle(db,key,now,completed=status=="completed" or (unspent and status=="superseded"))
    if usage is not None and not unspent:
        # A later provider callback can fill absent usage or a missing price
        # without reopening a settled turn, repeating it or changing its status.
        from . import cloud_usage
        cloud_usage.record(db,key,usage,now=now,late=not changed.rowcount)
    if changed.rowcount and status=="completed" and usage and not unspent:
        org_capacity.observe(db,key,now,0)
