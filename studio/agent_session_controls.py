"""Private worker controls for a single approved managed session.

The caller can queue input, never start a session or enlarge its grant. The
existing worker lease is the sole sender, including after a lost acknowledgement.
"""
import re
import sys

from . import agent_local, agent_managed as managed, agent_memory, agent_store, client_agents
from .agent_store import digest


METHODS = ("sandbox_status", "sandbox_steer", "sandbox_cancel")


def register(commands):
    parser = commands.add_parser("session", help="Inspect or update this worker's own managed sessions")
    actions = parser.add_subparsers(dest="session_action", required=True)
    status = actions.add_parser("status", help="Read a saved job receipt or list recent jobs locally")
    status.add_argument("job", nargs="?")
    actions.add_parser("cancel", help="Withdraw a running assignment").add_argument("job")
    update = actions.add_parser("steer", help="Queue a public correction for the same running job")
    update.add_argument("job")
    update.add_argument("--request-id", required=True, help="Reuse this ID only for the exact same update")
    update.add_argument("--stdin", required=True, action="store_true", help="Read the update from a pipe")


def run(agent, a):
    if a.session_action == "status":
        return status(agent, a.job)
    if a.session_action == "cancel":
        return cancel(agent, a.job)
    if a.session_action != "steer" or not a.stdin or sys.stdin.isatty():
        raise ValueError("Pipe the public update to session steer --stdin.")
    body = sys.stdin.read(1203)
    if len(body) > 1202:
        raise ValueError("Keep the update within 1,200 bytes.")
    return steer(agent, a.job, body.removesuffix("\n").removesuffix("\r"), request_id=a.request_id)


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_session_updates'").fetchone()


def _job(db, actor, operation):
    """Accept either a local operation or its opaque job handle. Never a provider ID."""
    request = managed._request(operation)
    if managed._installed(db):
        direct = db.execute(managed._QUERY, (actor, request)).fetchone()
        if re.fullmatch("[0-9a-f]{32}", operation):
            # Start with the bounded alias candidates even before ANALYZE.
            for ref, nonce in db.execute("""SELECT j.request,j.nonce FROM agent_sandboxes j INDEXED BY agent_sandbox_handle
                    CROSS JOIN agent_model_runs r ON r.request_id=j.request
                    WHERE j.handle=? AND r.actor=?""", (operation,actor)):
                # The derived lookup is not evidence in place of its nonce.
                # Reject a corrupt alias, or any ambiguity with a direct name.
                if managed._handle(nonce) != operation or direct and direct["request"] != ref:
                    return None
                direct = db.execute(managed._QUERY, (actor, ref)).fetchone()
        return direct


def _receipt(job):
    state = job["state"]
    if state=="unknown" and job["session"]:
        state = "stopping" if job["cancel"] else "waiting"
    return dict(job=managed._handle(job["nonce"]), state=state,
                cancel=bool(job["cancel"]), started=job["started"],
                limit_cents=job["cents"], cost_micros=job["cost"])


def status(agent, operation=None):
    """Read only local receipts. Avoid projecting account, session, text or provider metadata."""
    with agent.store() as db:
        if operation is None:
            if not managed._installed(db):
                return dict(sessions=[])
            rows = db.execute("""SELECT j.*,r.started,r.cost,r.state FROM agent_sandboxes j
                JOIN agent_model_runs r ON j.request=r.request_id WHERE r.actor=?
                ORDER BY r.started DESC,j.rowid DESC LIMIT 20""", (agent.actor,))
            return dict(sessions=[_receipt(row) for row in rows])
        job = _job(db, agent.actor, operation)
        if not job:
            return dict(state="held")
        updates = []
        if _installed(db):
            updates = [dict(update=key[:16], state=state) for key,state in db.execute(
                """SELECT reference,state FROM agent_session_updates WHERE request=?
                   ORDER BY rowid DESC LIMIT 20""", (job["request"],))]
        return dict(_receipt(job), updates=updates)


def cancel(agent, operation):
    with agent.store() as db:
        row = _job(db, agent.actor, operation)
    if not row:
        return dict(state="held")
    if claimed := managed._claim(agent, row["request"], cancel=True):
        managed._step(agent, claimed)
    return status(agent, operation)


def _eligible(db, job):
    return bool(job["state"]=="unknown" and job["session"] and job["peak"]<job["cents"]
                and managed._live(db,job))


def steer(agent, operation, text, *, request_id):
    """Commit public input to this slot before any provider request."""
    body = agent_store.text(text, 1200)
    reference = digest([agent.identity, agent_store.identifier(request_id)])
    with agent.store(write=True) as db:
        job = _job(db, agent.actor, operation)
        if not job:
            return dict(state="held")
        return _queue(db, job, body, reference)


def _queue(db, job, body, reference, *, owner=""):
    request = job["request"]
    checksum = digest([request,job["nonce"],job["session"],owner,body])
    result = dict(job=digest(job["nonce"])[:32], update=reference[:16])
    if _installed(db):
        prior = db.execute("SELECT checksum,state FROM agent_session_updates WHERE reference=?",
                           (reference,)).fetchone()
        if prior:
            return dict(result,state=prior["state"]) if prior["checksum"]==checksum else dict(state="held")
    if not _eligible(db,job):
        return dict(state="held")
    keys = managed._credentials(db,job)
    settings = managed._settings(db,job)
    if not keys or any(value and value in body for value in (*keys,job["nonce"],job["session"],
                                           settings["memory"],settings["history"],settings.get("root"))):
        return dict(state="held")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_session_updates(
        reference TEXT PRIMARY KEY, request TEXT REFERENCES agent_sandboxes(request),
        checksum TEXT NOT NULL, owner TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL,
        attempts INTEGER DEFAULT 0)""")
    # A session's updates retain their receipt states across later jobs.
    # Scope exact reads/recovery/settlement to that request in rowid order.
    db.execute("CREATE INDEX IF NOT EXISTS agent_session_updates_request ON agent_session_updates(request)")
    db.execute("INSERT INTO agent_session_updates VALUES(?,?,?,?,?, 'queued',0)",
               (reference,request,checksum,owner,body))
    db.execute("UPDATE agent_sandboxes SET due=min(due,?) WHERE request=? AND lease=''",
               (agent_local.now(),request))
    return dict(result,state="queued")


def _message(update):
    return f"Update {update['reference'][:16]} to the current task.\n{update['body']}"


def _active(db, job):
    row = db.execute(managed._QUERY,(job["actor"],job["request"])).fetchone()
    return (row and job["lease"] and row["lease"]==job["lease"] and row["due"]>agent_local.now()
            and row["session"]==job["session"] and _eligible(db,row))


def _ready(agent, job, update, authorized):
    # A concurrent project request can put the pool on cooldown after the
    # reservation commits. Restore the exact prior attempt only on our lease.
    with agent.store(write=True) as db:
        if managed._cooling(db,job,agent_local.now()) or job["due"]<=agent_local.now():
            state = update["state"]
        elif authorized(db):
            return True
        else:
            state = "unconfirmed" if update["attempts"] else "cancelled"
        db.execute("""UPDATE agent_session_updates SET state=?,attempts=? WHERE reference=?
            AND state='sending' AND request IN (SELECT request FROM agent_sandboxes
            WHERE request=? AND lease=?)""", (state,update["attempts"],update["reference"],
                                             job["request"],job["lease"]))
        return False


def advance(agent, job, api, remote, *, authorized):
    """Submit at most one update after a fresh observation of the running session."""
    if not job["session"] or remote.status!="in_progress":
        return False
    session = client_agents._identity(remote,job)
    spent = client_agents._usage(remote)["spent"]
    # Running sessions may not yet report a partial receipt. Never infer a
    # zero charge from that, or send without the exact original hard ceiling.
    if (not client_agents._capped(remote,job)
            or spent is None and getattr(remote.spend_control,"consumed",None) is not None
            or spent is not None and not job["peak"]<=spent<job["cents"]):
        return False
    with agent.store() as db:
        if not _installed(db):
            return False
    with agent.store(write=True) as db:
        row = db.execute("""SELECT * FROM agent_session_updates WHERE request=?
            AND state IN ('queued','sending') ORDER BY rowid LIMIT 1""", (job["request"],)).fetchone()
        if not row or not _active(db,job):
            return False
        if managed._cooling(db,job,agent_local.now()):
            return True  # Even a successful poll may have exhausted the project's window.
        key = row["reference"]
        if row["attempts"]>=3:
            db.execute("UPDATE agent_session_updates SET state='unconfirmed' WHERE reference=?", (key,))
            return True
        db.execute("UPDATE agent_session_updates SET state='sending',attempts=attempts+1 WHERE reference=?", (key,))
    # No database lock spans the network. Recheck the original poll lease and
    # credentials after committing the attempt, at the actual dispatch boundary.
    if not _ready(agent,job,row,authorized):
        return True
    try:
        api.events.create(session, idempotency_key="direction-"+digest([job["nonce"],key]),
            events=[dict(type="agent.session.input.message",input=[
                dict(role="user",content=[dict(type="input_text",text=_message(row))])])])
        state = "accepted"
    except Exception as exc:
        if getattr(exc, "status_code", None) not in (400,401,403,404,422):
            raise  # retry the identical key under a fresh lease, never an idle turn
        state = "unconfirmed" if row["attempts"] else "declined"
    with agent.store(write=True) as db:
        db.execute("""UPDATE agent_session_updates SET state=? WHERE reference=? AND state='sending'
            AND request IN (SELECT request FROM agent_sandboxes WHERE request=? AND lease=?)""",
            (state,key,job["request"],job["lease"]))
    return True


def expected(agent, job):
    """Only an answer after the last submitted input can satisfy the job."""
    with agent.store() as db:
        if not _installed(db):
            return ()
        return tuple(_message(row) for row in db.execute("""SELECT * FROM agent_session_updates
            WHERE request=? AND state IN ('sending','accepted','unconfirmed') ORDER BY rowid DESC""",
            (job["request"],)))


def finish(db, job, messages):
    """Same transaction as settlement. A matching provider user item confirms delivery."""
    if not _installed(db):
        return
    for row in list(db.execute("SELECT * FROM agent_session_updates WHERE request=?", (job["request"],))):
        state = row["state"]
        if state=="queued":
            state = "cancelled" if job["cancel"] else "missed"
        elif state in ("sending","accepted","unconfirmed"):
            state = "confirmed" if _message(row) in messages else "unconfirmed"
        db.execute("UPDATE agent_session_updates SET state=?,body='' WHERE reference=?", (state,row["reference"]))


def _offers(db, actor, scope):
    if not scope or not managed._installed(db):
        return
    # Include active work first and a short recent status history. No briefing,
    # account, provider session ID, costs or agent-owned work enters the packet.
    refs = db.execute("""SELECT p.request FROM agent_session_plans p
        JOIN agent_model_runs r ON r.request_id=p.request WHERE r.actor=?
        AND json_extract(p.settings,'$.owner')=? AND json_extract(p.settings,'$.public')=0
        ORDER BY r.state='unknown' DESC,r.started DESC,p.rowid DESC""", (actor,scope))
    # Retired epochs and replaced grants cannot pass _live(). Check these
    # facts on each exact request without changing the ordered history scan.
    current = managed._QUERY+""" AND EXISTS(SELECT 1 FROM person WHERE epoch=j.epoch AND NOT paused)
        AND EXISTS(SELECT 1 FROM agent_model_grants
                   WHERE actor=r.actor AND route=r.route AND generation=j.generation)"""
    history = 0
    for (ref,) in refs:
        job = db.execute(current,(actor,ref)).fetchone()
        if not job or not managed._live(db,job,status=True):
            continue
        if job["state"]!="unknown":
            history += 1
            if history>3:
                break
        handle = digest(job["nonce"])[:32]
        offers = {"sandbox_status":"Read the saved state of this owner's sandbox assignment. Supply {}."}
        if job["state"]=="unknown" and not job["cancel"]:
            if job["session"] and job["peak"]<job["cents"]:
                offers["sandbox_steer"] = ("Queue a public correction for this owner's running sandbox. "
                    "Supply only text (1,200 bytes). No chat, private data or credentials.")
            offers["sandbox_cancel"] = "Request cancellation of this owner's assignment. Supply {}."
        for name,description in offers.items():
            yield dict(key=digest([scope,handle,name])[:16], kind="local", method=name, job=handle,
                       started=job["started"], description=description), job


def menu(agent, *, public=False):
    """Only called for private owner decisions, never a shared opportunity."""
    if public is not False:
        return []
    with agent.store() as db:
        return [entry for entry,_ in _offers(db,agent.actor,agent_memory.owner(db))]


def use(agent, entry, purpose, arguments, operation, *, current, before_submit=None, on_receipt=None):
    """One authenticated owner action, including the exact receipt on retry."""
    agent_store.identifier(operation)
    agent_store.text(purpose,240)
    if not isinstance(arguments,dict):
        return dict(state="held")
    with agent.store(write=True) as db:
        scope = agent_memory.owner(db)
        if not scope or not current(db):
            return dict(state="held")
        checksum = digest([scope,entry,purpose,arguments])
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_session_commands'").fetchone():
            old = db.execute("SELECT checksum,summary FROM agent_session_commands WHERE operation=?",
                             (operation,)).fetchone()
            if old:
                if old["checksum"]!=checksum:
                    return dict(state="held")
                if on_receipt:
                    on_receipt()
                return dict(state="succeeded",summary=old["summary"])
        if before_submit and not before_submit(db):
            return dict(state="held")
        job = next((row for item,row in _offers(db,agent.actor,scope) if entry==item),None)
        if not job:
            return dict(state="held")
        method = entry["method"]
        if method=="sandbox_steer":
            if set(arguments)!={"text"}:
                return dict(state="held")
            result = _queue(db,job,agent_store.text(arguments["text"],1200),
                            digest([agent.identity,scope,operation]),owner=scope)
            if result["state"]!="queued":
                return dict(state="held")
            summary = "Update queued for the running assignment. Delivery is not yet confirmed."
        elif arguments:
            return dict(state="held")
        elif method=="sandbox_cancel":
            db.execute("""UPDATE agent_sandboxes SET cancel=1,
                due=CASE WHEN lease='' THEN min(due,?) ELSE due END WHERE request=?""",
                (agent_local.now(),job["request"]))
            summary = "Cancellation requested. Final settlement is still pending."
        else:
            summary = "Saved assignment status is " + _receipt(job)["state"] + "."
            if _installed(db):
                latest = db.execute("""SELECT state FROM agent_session_updates WHERE request=? AND owner=?
                    ORDER BY rowid DESC LIMIT 1""", (job["request"],scope)).fetchone()
                if latest:
                    summary += " Your latest update's delivery status is " + latest["state"] + "."
        db.execute("""CREATE TABLE IF NOT EXISTS agent_session_commands(
            operation TEXT PRIMARY KEY, checksum TEXT NOT NULL, summary TEXT NOT NULL)""")
        db.execute("INSERT INTO agent_session_commands VALUES(?,?,?)",(operation,checksum,summary))
        return dict(state="succeeded",summary=summary)
