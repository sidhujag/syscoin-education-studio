"""Keep ordinary turns with an uncertain outcome off the automatic work queue.

One row per member, written in the same transaction as send authorization.
No prompt, reply, credential or provider object is retained. Engineering and
managed sessions have their own request lifecycles.
"""
import re

from . import org_store as store


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_pending_sends'").fetchone()


def blocked(db):
    if not _installed(db):
        return set()
    return {r[0] for r in db.execute("SELECT member_id FROM org_pending_sends")}


def retire(db, actor):
    # The successor has a separate identity and queue. Leave all usage intact.
    if _installed(db):
        db.execute("DELETE FROM org_pending_sends WHERE member_id=?", (actor,))


def install(db):
    if _installed(db):
        if not _has_lookup(db):
            db.execute("ALTER TABLE org_pending_sends ADD COLUMN lookup INTEGER NOT NULL DEFAULT 0")
        return
    db.execute("""CREATE TABLE org_pending_sends(
        member_id TEXT PRIMARY KEY REFERENCES org_members(id),
        turn_id INTEGER NOT NULL UNIQUE REFERENCES org_turns(id),
        follows_lookup INTEGER NOT NULL, lookup INTEGER NOT NULL DEFAULT 0)""")
    # The preceding hosted version marked the latest ordinary send atomically
    # for presence. Adopt only that exact unfinished attempt, never a past
    # failure, retired member, voice call or engineering job.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_activity_now'").fetchone():
        db.execute("""INSERT INTO org_pending_sends(member_id,turn_id,follows_lookup)
            SELECT a.actor,t.id,0 FROM org_activity_now a JOIN org_turns t ON t.id=a.ref
            JOIN org_members m ON m.id=a.actor WHERE a.source='turn' AND t.member_id=m.id
            AND m.active AND t.charged AND t.finished_at IS NULL
            AND t.status IN ('working','interrupted','expired')""")
        # The previous worker reserved the follow-up in the lookup receipt
        # transaction. Presence still points at the first call until the next
        # send, so match the adjacent reservation as well as member and epoch.
        db.execute("""INSERT INTO org_pending_sends(member_id,turn_id,follows_lookup)
            SELECT m.id,n.id,1 FROM org_activity_now a JOIN org_members m ON m.id=a.actor
            JOIN org_turns t ON t.id=a.ref AND t.member_id=m.id
            JOIN org_turns n ON n.id=t.id+1 AND n.member_id=m.id AND n.epoch=t.epoch
            WHERE m.active AND a.source='turn' AND t.status='completed' AND t.charged
              AND t.result='Searched Studio memory' AND t.finished_at=n.started_at
              AND NOT n.charged AND n.finished_at IS NULL
              AND n.status IN ('preparing','interrupted','expired')""")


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


def bind(db, actor, key, *, follows_lookup=False, lookup=False):
    # A paid lookup transfers its guard to the follow-up before it can send.
    db.execute("""INSERT INTO org_pending_sends(member_id,turn_id,follows_lookup,lookup)
                  VALUES(?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET lookup=1
                  WHERE org_pending_sends.turn_id=excluded.turn_id AND excluded.lookup=1""",
               (actor,key,int(follows_lookup),int(lookup)))
    return db.execute("SELECT 1 FROM org_pending_sends WHERE member_id=? AND turn_id=?",
                      (actor,key)).fetchone() is not None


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
    from . import cloud_provider as api, model as contract, org_routes
    selected=org_routes.selected(db,row["turn_id"])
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


def resume(db, now, data):
    key = store.integer(data.get("turn_id"),1,2**63-1,"turn")
    if data.get("confirm_spend") is not True:
        raise ValueError("Confirm that another call may be billed.")
    item = next((r for r in held(db,now) if r["turn_id"]==key),None)
    if not item:
        raise store.Conflict("This turn is no longer waiting for confirmation.")
    # The portal may reach the deadline before a scheduler sweep. Fence the
    # original worker even if its clock lags. Keep the original usage intact.
    db.execute("""UPDATE org_turns SET status='expired',result='No receipt before timeout'
                  WHERE id=? AND status IN ('preparing','working')""",(key,))
    db.execute("DELETE FROM org_pending_sends WHERE turn_id=?", (key,))
    # A timeout defers the member for 15 minutes. Wake only queued input.
    # All shared cooldowns, spending and capacity checks still run normally.
    from . import org_experiments, org_replies, org_spoken
    actor=item["member_id"]
    org_experiments.reopen(db,now,actor,key)
    if (db.execute("SELECT 1 FROM org_events WHERE peer_id=? AND unread=1",(actor,)).fetchone()
            or actor in org_spoken.requested(db,now) or org_replies.due(db,actor=actor,now=now)):
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,actor))
    store.event(db,now,"owner","control",f"Resumed work for {item['name']}",
                f"Approved another attempt after turn #{key}.",peer=item["member_id"])
    return {"turn_id":key}
