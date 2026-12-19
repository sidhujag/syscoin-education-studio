"""Directed handoffs between existing Studio contacts and independent workers.

Only a trusted workspace operator configures a pair. One durable operation
belongs to each root, acceptance and final reply. Pair chat owns the body.
A portable grant confers neither hosted execution nor access to chat history.
"""
import json
import sqlite3
import time
from uuid import uuid4

from .client_connector import Unavailable, WorkspaceOffline
from .agent_store import digest, encode, identifier, text


_ROOT = ("message", "question", "task")
_HOST = "hosted"
_OFFLINE = "unconfirmed"


def _present(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None


def _key(workspace, identity, nonce, parent, kind):
    if parent:
        return digest([workspace, parent, "accept" if kind == "accept" else "final"])
    return digest([workspace, identity, "direct", identifier(nonce)])


def _content(actor, peer, kind, parent, subject, body):
    # Revision controls access but never creates a second operation.
    return digest([actor, peer, kind, parent, subject, body])


def send(studio, binding, item):
    return studio.relay_send(binding, item)


def _read(studio, binding):
    return studio.relay_read(binding)


def acknowledge(studio, binding, operations):
    return studio.relay_acknowledge(binding, operations)


def require_accepted(agent, operation, sender, *, reconcile=False):
    """A cached task alone is never authority to start work for another person.

    Recovery of a saved result can revisit an answered task. Its original
    reply must still match when the sender reconciles the result.
    """
    service = agent._connected()
    binding = agent._binding
    with agent.store() as db:
        if not binding.relay or db.execute("SELECT paused FROM person").fetchone()[0]:
            raise Unavailable("Resume the volunteer and check their relay permission.")
        received = db.execute("SELECT data FROM relay_in WHERE operation=? AND workspace=?",
                              (operation, binding.workspace)).fetchone()
        task = json.loads(received[0]) if received else {}
        responses = {row["kind"]: row for row in db.execute(
            "SELECT kind,operation,checksum FROM relay_out WHERE parent=? AND workspace=?",
            (operation, binding.workspace))}
    if ("accept" not in responses or "decline" in responses or not reconcile and "reply" in responses
            or task.get("kind") != "task" or task["sender"] != sender or task["recipient"] != binding.actor):
        raise Unavailable("Confirm the original assignment before starting work.")
    items, _, _ = _read(service, binding)
    current = items.get(operation, {})
    acceptance = responses["accept"]
    receipt = items.get(acceptance["operation"], {})
    if (current.get("checksum") != task["checksum"] or current.get("state") != task["state"]
            or current["state"] != "accepted" and not (reconcile and current["state"] == "answered")
            or receipt.get("checksum") != acceptance["checksum"] or receipt["state"] != "received"):
        raise Unavailable("Wait for the coordinator to receive this acceptance under the current permission.")


# The address book contains no authority. Received dialogue is never archived.
_LOCAL = (
    """CREATE TABLE IF NOT EXISTS relay_port (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace TEXT, actor TEXT, revision INTEGER,
       contacts TEXT NOT NULL, generation TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS relay_out (
       operation TEXT PRIMARY KEY, workspace TEXT, actor TEXT, revision INTEGER, peer TEXT,
       target TEXT, nonce TEXT, kind TEXT, parent TEXT, checksum TEXT, subject TEXT, body TEXT,
       state TEXT, reason TEXT, created INTEGER)""",
    """CREATE TABLE IF NOT EXISTS relay_in (
       operation TEXT PRIMARY KEY, workspace TEXT, data TEXT NOT NULL)"""
)


def _install(db):
    for sql in _LOCAL:
        db.execute(sql)


def audience(db):
    """Pin the address book this worker has actually opened or confirmed."""
    if _present(db, "relay_port"):
        row = db.execute("SELECT workspace,actor,revision,contacts FROM relay_port").fetchone()
        if row:
            return tuple(row)


def port(agent, binding):
    """Remember only the last approved destinations. Never silently retarget a queue."""
    with agent.store(write=True) as db:
        if not binding or not binding.relay:
            if _present(db, "relay_port") and agent._audience == audience(db):
                db.execute("""UPDATE relay_out SET state='held',reason='Reconnect with current relay permission.'
                    WHERE state='queued' AND workspace IN (SELECT workspace FROM relay_port)""")
                db.execute("DELETE FROM relay_port")
                db.execute("DELETE FROM relay_in")
            agent._audience = None
            return
        _install(db)
        previous = db.execute("SELECT workspace,actor,revision,contacts FROM relay_port").fetchone()
        current = (binding.workspace, binding.actor, binding.revision, encode(dict(binding.peers)))
        if not previous or tuple(previous)[:3] != current[:3]:
            db.execute("DELETE FROM relay_in")
        elif previous["contacts"] != current[3]:
            active = dict(binding.peers)
            for peer, token in json.loads(previous["contacts"]).items():
                if active.get(peer) != token:
                    db.execute("DELETE FROM relay_in WHERE json_extract(data,'$.sender')=?", (peer,))
        db.execute("DELETE FROM relay_port")
        db.execute("INSERT INTO relay_port VALUES(1,?,?,?,?,'')",
                   current)
    agent._audience = current


def offline(agent):
    """Fence the previous destination while keeping received tasks usable locally."""
    with agent.store(write=True) as db:
        if agent._audience and agent._audience == audience(db):
            db.execute("UPDATE relay_port SET generation=?", (_OFFLINE,))


def _book(db, agent, *, reply=False):
    row = _present(db, "relay_port") and db.execute("SELECT * FROM relay_port").fetchone()
    if not row:
        raise ValueError("Connect to a Studio with explicitly permitted peers first.")
    if agent._audience != audience(db):
        raise Unavailable("The workspace or its contacts changed. Reconnect before selecting a recipient.")
    if row["generation"] == _OFFLINE and not reply:
        raise Unavailable("Confirm the workspace before addressing a new message.")
    return row


def queue(agent, peer, body, *, kind="message", subject="", parent="", operation="", goal=""):
    with agent.store(write=True) as db:
        return _queue(db, agent, peer, body, kind=kind, subject=subject, parent=parent,
                      operation=operation, goal=goal)


def _queue(db, agent, peer, body, *, kind, subject="", parent="", operation="", goal=""):
    """Select in the caller's personal transaction. Delivery requires a separate sync."""
    if kind not in (("accept", "reply", "decline") if parent else _ROOT):
        raise ValueError("Choose a message, question or task.")
    book = _book(db, agent, reply=bool(parent))
    actor, space = book["actor"], book["workspace"]
    if parent:
        entry = db.execute("SELECT data FROM relay_in WHERE operation=? AND workspace=?",
                           (identifier(parent), space)).fetchone()
        if not entry:
            raise ValueError("Select a received handoff by operation.")
        entry = json.loads(entry[0])
        if entry["parent"] or kind == "accept" and entry["kind"] != "task":
            raise ValueError("Select an original assignment or question.")
        peer = entry["sender"]
    target = json.loads(book["contacts"]).get(identifier(peer))
    if not target:
        raise Unavailable("Connect after both existing peers have approved this link.")
    if goal:
        if body or kind != "reply":
            raise ValueError("Choose one completed result or an explicit answer.")
        body = agent._selected(db, "result", identifier(goal), 0)["text"]
    subject = text(subject, 125, empty=True).strip() or kind.capitalize()
    body = text(body, 1200).strip()
    nonce = digest(identifier(operation)) if operation else uuid4().hex
    op = _key(space, agent.identity, nonce, parent, kind)
    checksum = _content(actor, peer, kind, parent, subject, body)
    prior = db.execute("SELECT checksum FROM relay_out WHERE operation=?", (op,)).fetchone()
    if prior:
        if prior[0] != checksum:
            raise ValueError("Another reply or different content already owns this operation.")
        return op
    if parent and (entry["state"] in ("declined", "answered") or db.execute(
            "SELECT 1 FROM relay_out WHERE parent=? AND kind IN ('decline','reply')", (parent,)).fetchone()):
        raise ValueError("That assignment already has a final answer.")
    if parent and kind == "reply" and entry["kind"] == "task" and entry["state"] != "accepted":
        if not db.execute("SELECT 1 FROM relay_out WHERE parent=? AND kind='accept'", (parent,)).fetchone():
            raise ValueError("Accept this assignment before returning a result.")
    db.execute("INSERT INTO relay_out VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'queued','',?)",
        (op, space, actor, book["revision"], peer, target, nonce, kind, parent, checksum, subject, body,
         int(time.time())))
    return op


def review(agent, operation):
    with agent.store(write=True) as db:
        book = _book(db, agent)
        row = db.execute("SELECT * FROM relay_out WHERE operation=?", (operation,)).fetchone()
        target = json.loads(book["contacts"]).get(row["peer"]) if row else None
        if (not target or row["state"] != "held" or row["workspace"] != book["workspace"]
                or row["actor"] != book["actor"] or not row["body"] or row["parent"]
                or (target == _HOST) != (row["target"] == _HOST)):
            raise ValueError("Choose one held original message for the same destination.")
        db.execute("UPDATE relay_out SET revision=?,target=?,state='queued',reason='' WHERE operation=?",
                   (book["revision"], target, operation))


def listing(agent, *, incoming):
    with agent.store() as db:
        if not _present(db, "relay_port"):
            return []
        if incoming:
            if not agent._audience or agent._audience != audience(db):
                return []
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM relay_in ORDER BY rowid")]
        return [dict(r) for r in db.execute("""SELECT operation,actor AS sender,peer AS recipient,kind,parent,
                subject,body AS text,state,reason,created AS created_at FROM relay_out ORDER BY rowid""")]


def exchange(agent, *, only=None):
    """Synchronize once. Never invoke an inference worker from this path."""
    studio = agent._studio
    binding = getattr(agent, "_binding", None)
    with agent.store() as db:
        if not _present(db, "relay_port"):
            return []
        queue = list(db.execute("""SELECT * FROM relay_out WHERE state IN ('queued','unknown','held')
                                     AND (? IS NULL OR operation=?) ORDER BY rowid""", (only, only)))
        if not studio or db.execute("SELECT paused FROM person").fetchone()[0]:
            return [dict(operation=r["operation"], state=r["state"], reason="Resume and reconnect to Studio.")
                    for r in queue]
    changes = {}
    with agent.store(write=True) as db:
        if not binding.relay:
            db.execute("UPDATE relay_out SET state='held',reason='Request current relay permission.' "
                       "WHERE state IN ('queued','held','unknown') AND (? IS NULL OR operation=?)", (only, only))
            return [dict(operation=r["operation"], state="held", reason="Request current relay permission.")
                    for r in queue]
        generation = uuid4().hex
        if not db.execute("""UPDATE relay_port SET generation=?
            WHERE actor=? AND revision=? AND workspace=? AND generation<>?""",
                (generation, binding.actor, binding.revision, binding.workspace, _OFFLINE)).rowcount:
            return []
    for item in queue:
        op = item["operation"]
        try:
            with agent.store() as db:
                if not db.execute("SELECT 1 FROM relay_port,person WHERE generation=? AND NOT paused",
                                  (generation,)).fetchone():
                    return list(changes.values())
            send(studio, binding, item)
            state, reason = "delivered", ""
        except ValueError as exc:
            state, reason = "held", str(exc)
        except (OSError, sqlite3.OperationalError):
            state, reason = "unknown", "Reconnect to check the original Studio receipt."
        with agent.store(write=True) as db:
            db.execute("""UPDATE relay_out SET state=?,reason=?
                WHERE operation=? AND revision=? AND target=? AND state IN ('queued','held','unknown')
                AND EXISTS (SELECT 1 FROM relay_port WHERE generation=?)""",
                (state, reason, op, item["revision"], item["target"], generation))
        changes[op] = dict(operation=op, state=state, reason=reason)
    try:
        items, peers, pending = _read(studio, binding)
    except WorkspaceOffline:
        return list(changes.values())
    except Unavailable:
        with agent.store(write=True) as db:
            if db.execute("DELETE FROM relay_port WHERE generation=?", (generation,)).rowcount:
                db.execute("DELETE FROM relay_in")
        return list(changes.values())
    except (OSError, sqlite3.OperationalError):
        return list(changes.values())
    received = {}
    with agent.store(write=True) as db:
        if not db.execute("UPDATE relay_port SET contacts=? WHERE generation=?",
                          (encode(peers), generation)).rowcount:
            return list(changes.values())
        previous = {row["operation"]: row["data"] for row in db.execute("SELECT * FROM relay_in")}
        if only is not None:
            # Refresh this exchange and its parent only. Still retire a
            # previously read message that is no longer visible.
            wanted = {only, items.get(only, {}).get("parent")}
            received.update({op: None for op in previous if op in items and op not in wanted})
            pending = [entry for entry in pending if entry["operation"] in wanted]
            items = {op: entry for op, entry in items.items() if op in wanted}
        for op, entry in items.items():
            if changes.get(op, {}).get("state") in ("unknown", "held"):
                continue
            if entry["sender"] == binding.actor:
                # Never overwrite a conflicting final answer from another clone.
                updated = db.execute("""UPDATE relay_out SET state=?,reason=''
                    WHERE operation=? AND checksum=? AND state!=?""",
                    (entry["state"], op, entry["checksum"], entry["state"]))
                if updated.rowcount:
                    changes[op] = dict(operation=op, state=entry["state"])
            else:
                received[op] = entry
                if previous.get(op) == encode(entry):
                    continue
                db.execute("""INSERT INTO relay_in VALUES(?,?,?)
                    ON CONFLICT(operation) DO UPDATE SET data=excluded.data""",
                    (op, binding.workspace, encode(entry)))
                changes[op] = dict(operation=op, state=entry["state"])
        db.executemany("DELETE FROM relay_in WHERE operation=?", [(op,) for op in previous.keys()-received.keys()])
        confirmed = audience(db)
    agent._audience = confirmed
    try:
        if pending:
            acknowledge(studio, binding, pending)
    except (Unavailable, OSError, sqlite3.OperationalError):
        # Recovery pulls all active receipts. Their primary keys and the
        # first non-null acknowledgment make repeated reads harmless.
        pass
    return list(changes.values())


def snapshot(db, include_outgoing):
    """Default archives carry only opaque transfer metadata, never other people's text."""
    if type(include_outgoing) is not bool:
        raise ValueError("Choose explicitly whether to include outgoing text.")
    if not _present(db, "relay_port"):
        return []
    records = []
    for row in db.execute("SELECT * FROM relay_out ORDER BY rowid"):
        entry = dict(row)
        if not include_outgoing:
            entry.update(subject="", body="")
        records.append(entry)
    return records


def restore(db, records):
    if not records:
        return
    _install(db)
    fields = [r[1] for r in db.execute("PRAGMA table_info(relay_out)")]
    for row in records:
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError("Invalid outgoing handoff archive.")
        db.execute("INSERT INTO relay_out VALUES(" + ",".join("?" for _ in fields) + ")",
                   [row[k] for k in fields])
