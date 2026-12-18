"""Directed handoffs between existing Studio contacts and independent workers.

Only a trusted workspace operator configures a pair. One durable operation
belongs to each root, acceptance and final reply. Pair chat owns the body.
A portable grant confers neither hosted execution nor access to chat history.
"""
import json
import sqlite3
import time
from uuid import uuid4

from .agent_connector import Unavailable, WorkspaceOffline, _live
from .agent_store import digest, encode, identifier, text


_ROOT = ("message", "question", "task")
_HOST = "hosted"
_OFFLINE = "unconfirmed"


def _present(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None


def configure(db, actor, kinds, peers, hosted_peers):
    """Called only by Studio.authorize, never by the model or a message."""
    if "relay" not in kinds:
        if peers or hosted_peers:
            raise ValueError("Enable the relay before choosing contacts.")
        if _present(db, "org_portable_peers"):
            db.execute("DELETE FROM org_portable_peers WHERE actor=?", (actor,))
        return
    if isinstance(peers, str) or isinstance(hosted_peers, str):
        raise ValueError("List each permitted contact separately.")
    remote, ordinary = set(peers), set(hosted_peers)
    if not remote | ordinary or remote & ordinary or actor in remote | ordinary:
        raise ValueError("Select distinct portable and hosted contacts.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_portable_peers (
        actor TEXT REFERENCES org_members(id), peer TEXT REFERENCES org_members(id),
        hosted INTEGER NOT NULL, PRIMARY KEY(actor,peer))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_portable_relay (
        operation TEXT PRIMARY KEY, event INTEGER UNIQUE NOT NULL REFERENCES org_events(id),
        sender TEXT NOT NULL, recipient TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
        kind TEXT NOT NULL, parent TEXT NOT NULL, checksum TEXT NOT NULL, received INTEGER,
        origin TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_received ON org_portable_relay(recipient,event)")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_sent ON org_portable_relay(sender,event)")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_children ON org_portable_relay(parent,kind)")
    db.execute("DELETE FROM org_portable_peers WHERE actor=?", (actor,))
    for peer in sorted(remote | ordinary):
        if not _member(db, identifier(peer)):
            raise ValueError("Choose an existing active collaborator.")
        if peer in ordinary and not _contact(db, actor, peer):
            raise ValueError("Choose an existing hosted contact from the reporting line.")
        db.execute("INSERT INTO org_portable_peers VALUES(?,?,?)", (actor, peer, int(peer in ordinary)))


def _member(db, actor):
    return db.execute("""SELECT 1 FROM org_members m WHERE id=? AND active=1
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""", (actor,)).fetchone()


def _contact(db, actor, peer):
    from . import org_brain, org_store
    return peer in org_brain._contacts(db, org_store.member(db, actor))


def _stamp(actor, identity, revision):
    return digest([actor, identity, revision])


def _permission(db, actor, peer, now):
    if not _present(db, "org_portable_peers"):
        return None
    row = db.execute("""SELECT a.identity,p.hosted FROM org_portable_peers p
        JOIN org_portable_access a ON a.actor=p.actor WHERE p.actor=? AND p.peer=?""", (actor, peer)).fetchone()
    if row and _member(db, peer):
        access = _live(db, actor, row["identity"], now)
        if access and "relay" in json.loads(access["kinds"]):
            return _stamp(actor, row["identity"], access["revision"]), bool(row["hosted"])


def _target(db, actor, peer, now):
    own = _permission(db, actor, peer, now)
    if own:
        other = _permission(db, peer, actor, now)
        if own[1]:
            if not other and _contact(db, actor, peer):
                return _HOST
        elif other and not other[1]:
            return other[0]
    raise Unavailable("This pair needs current, compatible Studio permissions.")


def contacts(db, actor, now):
    if not _present(db, "org_portable_peers"):
        return ()
    selected = []
    for peer, in db.execute("SELECT peer FROM org_portable_peers WHERE actor=? ORDER BY peer", (actor,)):
        try:
            selected.append((peer, _target(db, actor, peer, now)))
        except Unavailable:
            pass
    return tuple(selected)


def _key(workspace, identity, nonce, parent, kind):
    if parent:
        return digest([workspace, parent, "accept" if kind == "accept" else "final"])
    return digest([workspace, identity, "direct", identifier(nonce)])


def _content(actor, peer, kind, parent, subject, body):
    # Revision controls access but never creates a second operation.
    return digest([actor, peer, kind, parent, subject, body])


def _record(db, operation, event, actor, peer, source, target, kind, parent, checksum, origin=None):
    db.execute("""INSERT INTO org_portable_relay VALUES(?,?,?,?,?,?,?,?,?,NULL,?)""",
               (operation, event, actor, peer, source, target, kind, parent, checksum, encode(origin)))


def _visible(db, now, event, parent=""):
    from . import org_chat
    ids = [event]
    if parent:
        ids.append(db.execute("SELECT event FROM org_portable_relay WHERE operation=?", (parent,)).fetchone()[0])
    if org_chat._held(db, now, ids):
        raise Unavailable("The original handoff is no longer available.")


def _response(db, now, item, source, target):
    row = db.execute("SELECT * FROM org_portable_relay WHERE operation=?", (item["parent"],)).fetchone()
    if (not row or row["parent"] or row["sender"] != item["peer"] or row["recipient"] != item["actor"]
            or row["source"] != target or row["target"] != source):
        raise Unavailable("Reply only to a current handoff addressed to this agent.")
    _visible(db, now, row["event"])
    prior = {r[0] for r in db.execute("SELECT kind FROM org_portable_relay WHERE parent=?", (item["parent"],))}
    if prior.intersection(("reply", "decline")):
        raise Unavailable("This handoff already has a final answer.")
    if item["kind"] == "accept" and row["kind"] != "task":
        raise ValueError("Only a task needs acceptance.")
    if item["kind"] == "reply" and row["kind"] == "task" and "accept" not in prior:
        raise Unavailable("Accept this assignment first.")
    return row


def send(studio, binding, item):
    """One transaction for the pair log, exact check route and durable receipt."""
    from . import org_replies, org_store
    peer, actor, op = item["peer"], binding.actor, item["operation"]
    parent, kind, checksum = item["parent"], item["kind"], item["checksum"]
    if (actor != item["actor"] or binding.workspace != item["workspace"]
            or binding.revision != item["revision"] or peer == actor
            or kind not in (("accept", "decline", "reply") if parent else _ROOT)
            or op != _key(binding.workspace, binding.identity, item["nonce"], parent, kind)):
        raise Unavailable("The destination or permission changed. Review the handoff.")
    with studio._db(write=True) as db:
        studio._check(db, binding.identity, "relay", expected=binding)
        now = studio._now()
        source = _stamp(actor, binding.identity, binding.revision)
        target = _target(db, actor, peer, now)
        if item["target"] != target:
            raise Unavailable("The recipient changed. Review this handoff before sending.")
        prior = db.execute("SELECT * FROM org_portable_relay WHERE operation=?", (op,)).fetchone()
        if prior:
            if prior["checksum"] != checksum or prior["source"] != source or prior["target"] != target:
                raise Unavailable("A different reply or earlier authorization already owns this operation.")
            _visible(db, now, prior["event"], parent)
            return
        if not item["body"]:
            raise Unavailable("This archive omitted the handoff. Send it from the original device.")
        subject = org_store.clean(item["subject"], 125)
        body = org_store.clean(item["body"], 1200)
        if checksum != _content(actor, peer, kind, parent, subject, body):
            raise ValueError("The selected message changed.")
        request = _response(db, now, item, source, target) if parent else None
        notify = target == _HOST and kind != "accept"
        if notify:
            waiting = db.execute("SELECT count(*) FROM org_events WHERE member_id=? AND peer_id=? AND unread=1",
                                 (actor, peer)).fetchone()[0]
            if waiting >= 2:
                raise Unavailable("Two messages are waiting for this colleague. Check again after delivery.")
        reply_to = request["event"] if request else None
        event = org_store.event(db, now, actor, "handoff", subject, body, peer=peer, notify=notify,
                                reply_to=reply_to)
        _record(db, op, event, actor, peer, source, target, kind, parent, checksum)
        if notify and request:
            # Bind only the actual final answer. Do not advertise an open
            # check to the hosted copy of an independently assigned member.
            org_replies._save(db, reply_to, actor, None, json.loads(request["origin"]))
            org_replies._answered(db, now, reply_to, actor, event)
        elif notify and kind in ("question", "task"):
            org_replies._save(db, event, peer, None, None)


def _new_check(db, context, mail, item):
    """An inferred reply must not take ownership of a separate assignment."""
    from . import org_replies
    if mail.get("answering") or mail.get("attendance_for"):
        return False
    if mail.get("needs_reply"):
        return True
    # A single unanswered request can still be inferred alongside an unrelated
    # owner DM. A status or final result is not an outstanding request.
    if item["kind"] in ("question", "task") and not mail.get("for_owner"):
        return False
    return bool(org_replies.origin(db, context, mail))


def hosted_target(db, now, sender, recipient, mail, reply, attachment, context):
    """Resolve the reply and destination together, before checking or recording the handoff."""
    if not _present(db, "org_portable_relay"):
        return reply, None
    refs = mail.get("answering") or ([reply] if reply else [])
    incoming = [row for event in refs if (row := db.execute(
        """SELECT * FROM org_portable_relay WHERE event=? AND sender=? AND recipient=?
           AND target='hosted'""", (event, recipient, sender)).fetchone())]
    item = incoming[0] if incoming else None
    fresh = item and not attachment and _new_check(db, context, mail, item)
    if item and item["parent"] and not fresh:
        return reply, None  # An existing final response cannot take another reply.
    grant = _permission(db, recipient, sender, now)
    if not item and (not grant or not grant[1] or reply or attachment):
        return reply, None
    if (not grant or not grant[1] or _target(db, recipient, sender, now) != _HOST
            or attachment or item and (len(refs) != 1 or item["source"] != grant[0])):
        raise Unavailable("Check the portable contact and reply to one request without an attachment.")
    if not item:
        return reply, (grant[0], "")
    _visible(db, now, item["event"])
    if fresh:
        return None, (grant[0], "")
    if db.execute("SELECT 1 FROM org_portable_relay WHERE parent=? AND kind IN ('reply','decline')",
                  (item["operation"],)).fetchone():
        raise Unavailable("This handoff already has a final answer.")
    return reply, (grant[0], item["operation"])


def from_hosted(db, now, destination, event, sender, recipient, reply, context, mail):
    """Preserve the exact return link without offering the task to two workers."""
    from . import org_replies
    stamp, parent = destination
    space = db.execute("SELECT id FROM org_portable_space").fetchone()[0]
    subject, body = db.execute("SELECT title,body FROM org_events WHERE id=?", (event,)).fetchone()
    origin = None
    if parent:
        # A direct answer never starts a second check on an unrelated
        # owner question in the same packet.
        org_replies._answered(db, now, reply, sender, event)
        kind = "reply"
    else:
        origin = org_replies.origin(db, context, mail)
        kind = "task" if origin or mail.get("needs_reply") else "message"
    op = _key(space, sender, "event:" + str(event), parent, kind)
    checksum = _content(sender, recipient, kind, parent, subject, body)
    _record(db, op, event, sender, recipient, _HOST, stamp, kind, parent, checksum, origin)


def _read(studio, binding):
    """Read only currently authorized, directed events. Never return the rest of the room."""
    from . import org_chat
    actor = binding.actor
    with studio._db() as db:
        studio._check(db, binding.identity, "relay", expected=binding)
        now = studio._now()
        peers = dict(contacts(db, actor, now))
        own = _stamp(actor, binding.identity, binding.revision)
        rows = list(db.execute("""SELECT x.*,e.title AS subject,e.body AS text,e.created_at
             FROM org_portable_relay x JOIN org_events e ON e.id=x.event
             WHERE (x.sender=? OR x.recipient=?) AND e.member_id=x.sender
               AND e.peer_id=x.recipient AND e.kind='handoff' ORDER BY x.event""", (actor, actor)))
        held = org_chat._held(db, now, [r["event"] for r in rows]) if rows else ()
        items, pending = {}, []
        for row in rows:
            outgoing = row["sender"] == actor
            peer = row["recipient"] if outgoing else row["sender"]
            link = (own, peers.get(peer)) if outgoing else (peers.get(peer), own)
            if (link != (row["source"], row["target"]) or row["event"] in held
                    or row["parent"] and row["parent"] not in items
                    or row["checksum"] != _content(row["sender"], row["recipient"], row["kind"],
                                                   row["parent"], row["subject"], row["text"])):
                continue
            # Clearing an unread flag does not prove a hosted worker received it.
            status = "received" if row["received"] is not None else "delivered"
            data = {k: row[k] for k in ("operation", "parent", "sender", "recipient", "kind", "event", "created_at")}
            data.update(state=status, checksum=row["checksum"])
            if not outgoing:
                data.update(text=row["text"], subject=row["subject"], state="received")
                if row["received"] is None:
                    pending.append(data)
            items[row["operation"]] = data
            if row["parent"]:
                items[row["parent"]]["state"] = {"reply":"answered", "accept":"accepted",
                                                 "decline":"declined"}[row["kind"]]
        return items, peers, pending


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


def acknowledge(studio, binding, operations):
    """Acknowledge after durable storage only. A second device may recover the same delivery."""
    if not operations:
        return
    with studio._db(write=True) as db:
        studio._check(db, binding.identity, "relay", expected=binding)
        own, now = _stamp(binding.actor, binding.identity, binding.revision), studio._now()
        peers = dict(contacts(db, binding.actor, now))
        for entry in operations:
            db.execute("""UPDATE org_portable_relay SET received=? WHERE operation=?
               AND recipient=? AND target=? AND source=? AND received IS NULL""",
               (now, entry["operation"], binding.actor, own, peers.get(entry["sender"])))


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
