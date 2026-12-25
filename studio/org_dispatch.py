"""Read and reconcile retained ordinary hosted-send holds.

Independent workers own their new attempts locally. Existing archived holds
retain their exact accounting, owner inspection and retirement boundaries.
"""
import re

from . import org_store as store


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_pending_sends'").fetchone()


def retire(db, actor):
    # The successor has a separate identity and queue. Leave all usage intact.
    if _installed(db):
        db.execute("DELETE FROM org_pending_sends WHERE member_id=?", (actor,))


def _has_lookup(db):
    return db.execute("SELECT 1 FROM pragma_table_info('org_pending_sends') WHERE name='lookup'").fetchone()


def answers(db, now, *, turn=None):
    """The lookup column counts extra calls held by this send.

    A search needs one answer. A private inference also needs the model call
    before that answer. Count a preparing send itself only for its siblings'
    send checks. Claim already counts every preparation.
    """
    if not _has_lookup(db):
        return 0
    return db.execute("""SELECT coalesce(sum(s.lookup + CASE WHEN t.status='preparing' AND s.follows_lookup
            AND ? IS NOT NULL AND t.id!=? THEN 1 ELSE 0 END),0)
        FROM org_pending_sends s JOIN org_turns t ON t.id=s.turn_id
        WHERE t.epoch=(SELECT epoch FROM org_control WHERE id=1) AND t.deadline>?
        AND t.status IN ('preparing','working')""",(turn,turn,now)).fetchone()[0]


def settle(db, key, now, *, completed):
    # Only a timely receipt can release this attempt. An expired worker may
    # report usage, but cannot release a newer attempt or authorize a retry.
    if _installed(db):
        # Even an unspent failure on step two loses the first paid response.
        # Stop preserves the queue, but a new Start cannot silently replay it.
        db.execute("""DELETE FROM org_pending_sends WHERE turn_id=? AND (? OR NOT follows_lookup)
            AND EXISTS (SELECT 1 FROM org_turns WHERE id=? AND deadline>? AND status!='expired'
                        AND epoch=(SELECT epoch FROM org_control WHERE id=1))""",
                   (key,completed,key,now))


def _step_detail(db,row):
    """Owner-only status from this exact attempt. Never echo arbitrary result text."""
    from . import cloud_provider as api, model as contract
    selected=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_route_uses'").fetchone():
        old=db.execute("SELECT route FROM org_route_uses WHERE turn=?",(row["turn_id"],)).fetchone()
        selected=old[0] if old else None
    private=selected or row["reason"]=="Private inference via the member's model."
    step="Private check" if private else "Final reply"
    model=row["model"]
    route=selected or "openai:"+(model or "")
    provider,_,target=route.partition(":")
    if target!=model or not contract._MODEL_NAME.fullmatch(target) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}",provider):
        route="Model unavailable"
    issue=(row["result"] or "").removesuffix(" Token usage was not reported.")
    if not row["charged"]:
        return f"{step} · {route} · Not sent. No usage for this step."
    if issue not in api.SAFE_ERRORS:
        issue=("Deadline passed." if row["status"] in ("expired","working") else
               "Interrupted." if row["status"]=="interrupted" else "No confirmed result.")
    inp,out=row["input_tokens"],row["output_tokens"]
    usage=("Token usage unknown." if inp is None or out is None else
           f"Reported {inp} input and {out} output tokens.")
    if private and issue.startswith("Private check "):
        return f"{issue} {route} · {usage}"
    return f"{step} · {route} · {issue} {usage}"


def held(db, now):
    if not _installed(db):
        return []
    rows=db.execute("""SELECT p.turn_id,p.member_id,m.name,p.follows_lookup,t.status,t.result,
        t.model,t.charged,t.input_tokens,t.output_tokens,r.reason
        FROM org_pending_sends p JOIN org_members m ON m.id=p.member_id
        JOIN org_turns t ON t.id=p.turn_id LEFT JOIN org_reasoning r ON r.turn_id=t.id WHERE m.active AND
          (t.status='expired' OR t.finished_at IS NOT NULL OR t.deadline<=?)
        ORDER BY p.turn_id""", (now,))
    result=[]
    for row in rows:
        item={field:row[field] for field in ("turn_id","member_id","name")}
        if row["follows_lookup"]:
            item["detail"]=_step_detail(db,row)
        result.append(item)
    return result
