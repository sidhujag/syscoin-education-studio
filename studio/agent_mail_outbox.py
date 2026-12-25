"""Pin automatic deliveries without keeping a parallel transcript."""
from contextlib import contextmanager
from contextvars import ContextVar

from . import agent_arrival as wire, agent_local, agent_store


_SCHEDULED = ContextVar("scheduled_mail", default=None)


@contextmanager
def scheduled(agent):
    """Only the worker's current mail lane counts an exact confirmed delivery."""
    turn = {"agent": agent, "direct": False, "confirmed": False}
    token = _SCHEDULED.set(turn)
    try:
        yield turn
    finally:
        _SCHEDULED.reset(token)


class DeliveryConflict(ValueError):
    """The original signed reply may already have arrived."""


def _has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def stage(db, reference, payload):
    """The model result stays recoverable until an exact signed acknowledgement."""
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_outgoing(
        reference TEXT, event INTEGER, source TEXT NOT NULL, checksum TEXT NOT NULL,
        reply INTEGER, retry INTEGER DEFAULT 0, misses INTEGER DEFAULT 0,
        PRIMARY KEY(reference,event))""")
    db.execute("""CREATE INDEX IF NOT EXISTS arrival_outgoing_pending
        ON arrival_outgoing(reference,retry) WHERE reply IS NULL""")
    key = (reference, payload["event"], payload["source"], agent_store.digest(payload))
    db.execute("""INSERT OR IGNORE INTO arrival_outgoing(reference,event,source,checksum)
        VALUES(?,?,?,?)""", key)
    if not db.execute("""SELECT 1 FROM arrival_outgoing JOIN arrival_incoming USING(reference,event,source)
            WHERE reference=? AND event=? AND source=? AND checksum=? AND reply IS NULL
            AND started=source""", key).fetchone():
        raise DeliveryConflict("Check the original Studio delivery.")


def _count(db, turn):
    from . import agent_cloud
    agent_cloud._count_mail(db)
    turn["confirmed"] = True


def _silent_read(db, turn, reference, event, source):
    if not _has(db, "arrival_reads") or not _has(db, "arrival_incoming"):
        return
    row = db.execute("""SELECT r.stamp,r.evidence,p.actor FROM arrival_reads r
        JOIN arrival_incoming i USING(reference,event), person p
        WHERE reference=? AND event=? AND i.source=? AND i.started=i.source AND NOT r.blocked""",
        (reference,event,source)).fetchone()
    if not row:
        return
    from . import agent_inference, agent_mail_context
    stamp, check, actor = row
    request = (agent_mail_context._memory_request(stamp,check) if check.startswith("local1|")
               else ("mail-answer:" if check else "mail-choose:")+stamp)
    receipt = agent_inference.receipt(db,actor,request)
    if receipt and receipt["state"] == "completed" and receipt["proposal"] == {"action":"read"}:
        # A confirmed silent decision is terminal too. The original turn
        # must not be reconsidered or counted again by an overlapping worker.
        if db.execute("UPDATE arrival_reads SET blocked=1 WHERE reference=? AND event=? AND NOT blocked",
                      (reference,event)).rowcount:
            _count(db,turn)


def confirm(db, reference, action, data, result, *, agent=None):
    """Called only after verifying the signature, request, placement and serial."""
    if not isinstance(result, dict) or type(result.get("event")) is not int:
        return
    from . import agent_messages
    turn = _SCHEDULED.get()
    if turn is not None and turn["agent"] is not agent:
        turn = None
    reply = result["event"]
    if action == "deliver" and result.get("state") in ("delivered","read"):
        event, checksum = data.get("event"), agent_store.digest(data)
        if (type(event) is int and 0<event<=reply<2**63
                and ((reply==event and result["state"]=="read" and data.get("body")=="")
                     or (reply>event and result["state"]=="delivered" and data.get("body")))):
            agent_messages.settle_observation(db,reference,event,data.get("source"),reply)
            if turn is not None:
                turn["direct"] = True
                if result["state"] == "read":
                    _silent_read(db,turn,reference,event,data.get("source"))
        if result["state"]=="read":
            return
    elif action == "poll" and set(result) in ({"event"},{"event","observation"}) and "checksum" in data:
        event, checksum = data.get("receipt", data.get("delivered")), data["checksum"]
    else:
        return
    if type(event) is not int or not 0 < event < reply < 2**63:
        return
    if "observation" in result:
        if action=="deliver" and set(result)!={"state","event","observation"}:
            raise ValueError("Check the original authored reply receipt.")
        agent_messages.observe_reply(db,reference,event,reply,result["observation"],
                                     body=data.get("body") if action=="deliver" else None,
                                     attachment=data.get("attachment") if action=="deliver" else None,
                                     checksum=checksum)
    if not _has(db,"arrival_outgoing"):
        return
    row = db.execute("""UPDATE arrival_outgoing SET reply=?
        WHERE reference=? AND event=? AND checksum=? AND reply IS NULL RETURNING source""",
        (reply,reference,event,checksum)).fetchone()
    if not row:
        return
    if turn is not None:
        _count(db,turn)
    agent_messages.settle_observation(db,reference,event,row[0],reply)
    from . import agent_mail_log, agent_mail_archive
    args = db, reference, event, reply, row[0], checksum
    if not agent_mail_archive.compact(*args):
        agent_mail_log.compact(*args)


def pending(db, now):
    if not _has(db, "arrival_outgoing"):
        return
    # An unresolved private lesson already requests an exact signed receipt.
    # Its successful response also confirms delivery in the same transaction.
    skip = ("""AND NOT EXISTS (SELECT 1 FROM agent_pending_insights i
            WHERE i.event=o.event AND i.checksum=o.checksum)"""
            if _has(db,"agent_pending_insights") else "")
    return db.execute(f"""SELECT o.reference,o.event,o.checksum,o.misses,o.retry,l.workspace
        FROM arrival_outgoing o JOIN arrival_link l USING(reference)
        WHERE l.state='placed' AND o.reply IS NULL AND o.retry<=? {skip}
        ORDER BY o.retry,o.event LIMIT 1""", (now,)).fetchone()


def reconcile(agent, transport, row):
    """Lost reply only. A missing, old or inaccessible item never proves delivery."""
    try:
        result = wire.call(agent, "poll", dict(delivered=row["event"],checksum=row["checksum"]),
                           wire._bound(transport, row))["result"]
    except (ValueError, OSError):
        result = None
    if isinstance(result, dict) and type(result.get("event")) is int and result["event"] > row["event"]:
        return
    misses = min(8, row["misses"] + 1)
    with agent.store(write=True) as db:
        db.execute("""UPDATE arrival_outgoing SET misses=?,retry=?
            WHERE reference=? AND event=? AND checksum=? AND reply IS NULL AND retry=?""",
            (misses,agent_local.now()+min(3600,15*2**misses),row["reference"],row["event"],
             row["checksum"],row["retry"]))
