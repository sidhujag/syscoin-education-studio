"""Shared hosted admission. All mutations run inside the workspace writer transaction."""

SLOTS = tuple(f"Org worker {i}" for i in range(1,9))
_DEFAULT = 2


def _row(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_api_capacity'").fetchone():
        return db.execute("SELECT * FROM org_api_capacity WHERE id=1").fetchone()


def matches(db, swarm):
    # Plans from before explicit parallelism require a fresh owner Start.
    row = _row(db)
    return bool(row and row["deployment"] == getattr(swarm,"org_deployment","")
                and row["ceiling"] == getattr(swarm,"org_parallelism",1))


def ensure_limits(db, ceiling):
    """Even before the first Start, private replies must respect shared backoff."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_api_capacity(
        id INTEGER PRIMARY KEY CHECK(id=1), approved INTEGER NOT NULL,
        effective INTEGER NOT NULL, retry_at INTEGER NOT NULL, healthy INTEGER NOT NULL,
        deployment TEXT NOT NULL, ceiling INTEGER NOT NULL)""")
    limit=min(_DEFAULT,ceiling)
    db.execute("INSERT OR IGNORE INTO org_api_capacity VALUES(1,?,?,0,0,'',?)",
               (limit,limit,ceiling))


def start(db, limit, now, *, deployment, ceiling):
    if type(limit) is not int or not 1 <= limit <= len(SLOTS):
        raise ValueError("Choose a valid number of simultaneous turns.")
    from . import org_reviews, org_quality
    org_reviews.install(db,now)
    org_quality.install(db)
    # Older workspaces treat all extra slot labels as a single exclusive slot.
    # Upgrade just the hosted index, atomically, without changing any live turns.
    old = db.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='org_active_slot'").fetchone()
    if not old or SLOTS[-1] not in old[0]:
        names = ",".join(repr(s) for s in (*SLOTS,"Org voice"))
        db.execute("DROP INDEX IF EXISTS org_active_slot")
        db.execute(f"""CREATE UNIQUE INDEX org_active_slot ON org_turns(
            CASE WHEN result IN ({names}) THEN result ELSE '' END
            ) WHERE status IN ('preparing','working')""")
    ensure_limits(db,ceiling)
    prior = _row(db)
    # A new Start may change the ceiling, but cannot cancel an active backoff.
    recovering = prior and (prior["retry_at"] > now or prior["effective"] < prior["approved"])
    effective = min(limit,prior["effective"]) if recovering else limit
    retry_at = prior["retry_at"] if prior else 0
    db.execute("INSERT OR REPLACE INTO org_api_capacity VALUES(1,?,?,?,0,?,?)",
               (limit,effective,retry_at,deployment,ceiling))


def status(db, now, ceiling):
    row = _row(db)
    approved = min(ceiling,row["approved"] if row else _DEFAULT)
    effective = min(approved,row["effective"]) if row else approved
    retry_at = row["retry_at"] if row and row["retry_at"] > now else 0
    reason = ("OpenAI asked Studio to pause all teams." if retry_at else
              "Increasing parallel work gradually as calls succeed." if effective < approved else "")
    return dict(limit=approved,effective=effective,retry_at=retry_at,reason=reason)


def active(db, now, *, before=None, job_id=None):
    # Count cancelled sends until their receipt or deadline. Only earlier
    # preparations outrank this one when rechecking at the send boundary.
    turns = db.execute("""SELECT count(*) FROM org_turns WHERE finished_at IS NULL AND deadline>?
        AND (status IN ('working','interrupted') OR
             (status='preparing' AND (? IS NULL OR id<?)))""",(now,before,before)).fetchone()[0]
    from . import org_sessions
    turns += org_sessions.active(db)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_cloud_jobs'").fetchone():
        return turns
    # During checkout and verification the job owns one slot between its model
    # turns. Once a turn is active the reservation is counted above instead.
    return turns + db.execute("""SELECT count(*) FROM org_coding j
        JOIN org_cloud_jobs h ON h.job_id=j.id
        WHERE j.status IN ('working','testing') AND j.deadline>?
        AND (? IS NULL OR j.id!=?)
        AND NOT EXISTS(SELECT 1 FROM org_turns t WHERE t.id=j.turn_id
             AND t.status IN ('preparing','working') AND t.deadline>?)""",
        (now,job_id,job_id,now)).fetchone()[0]


def reserved_calls(db, *, now, before=None, turn=None):
    """Keep approved work funded during checkout, testing and repairs.

    A preparing model request already occupies one reservation. Preserve priority
    for unrelated requests that were already preparing at assignment time.
    """
    from . import org_dispatch
    held=org_dispatch.answers(db,now,turn=turn)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_cloud_jobs'").fetchone():
        return held
    from .org_coding import MAX_CALLS
    return held + db.execute("""SELECT coalesce(sum(max(0,?-j.calls-
                  CASE WHEN t.status='preparing' AND t.charged=0 AND t.deadline>? THEN 1 ELSE 0 END)),0)
        FROM org_coding j JOIN org_cloud_jobs a ON j.id=a.job_id
        LEFT JOIN org_turns t ON j.turn_id=t.id
        WHERE j.epoch=(SELECT epoch FROM org_control WHERE id=1)
          AND (j.status='queued' OR (j.status IN ('working','testing') AND j.deadline>?))
          AND (? IS NULL OR j.id<?) AND (? IS NULL OR a.prior_turn<?)""",
        (MAX_CALLS,now,now,before,before,turn,turn)).fetchone()[0]


def available(db, now, ceiling, *, before=None, job_id=None):
    state = status(db,now,ceiling)
    if state["retry_at"]:
        return 0
    return max(0,state["effective"]-active(db,now,before=before,job_id=job_id))


def observe(db, key, now, delay):
    """Record one provider signal, regardless of which team supplied a key."""
    row = _row(db)
    if not row:
        return
    if not delay and row["effective"] >= row["approved"]:
        return
    sent = db.execute("SELECT sent_at FROM org_turns WHERE id=? AND charged=1",(key,)).fetchone()
    if not sent or sent[0] is None:
        return
    signal(db,now,sent[0],delay)


def block(db,epoch,now,issue):
    """A confirmed credential or spending refusal needs owner action, not more calls."""
    from . import org_store
    if db.execute("""UPDATE org_control SET enabled=0,stopped_at=?,version=version+1,issue=?
                    WHERE enabled=1 AND epoch=?""",(now,issue,epoch)).rowcount:
        org_store.event(db,now,"studio","control","Provider needs attention",issue)


def signal(db,now,sent,delay):
    row=_row(db)
    if not row or (not delay and row["effective"]>=row["approved"]):
        return
    if delay:
        # All in-flight responses to the same burst are one reduction.
        effective = row["effective"]
        if sent >= row["retry_at"]:
            effective = max(1,effective//2)
        db.execute("""UPDATE org_api_capacity SET effective=?,retry_at=max(retry_at,?),healthy=0""",
                   (effective,now+delay))
    elif sent >= row["retry_at"]:
        healthy = row["healthy"]+1
        rising = healthy >= max(2,row["effective"])
        db.execute("UPDATE org_api_capacity SET effective=effective+?,healthy=?",
                   (int(rising),0 if rising else healthy))
