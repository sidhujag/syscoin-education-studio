"""Validate directed handoffs against the current workspace and retain shared receipts."""
import json

from .agent_connector import Unavailable, _live
from .agent_relay import _HOST, _ROOT, _content, _key
from .agent_store import digest, encode, identifier


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_portable_peers (
        actor TEXT REFERENCES org_members(id), peer TEXT REFERENCES org_members(id),
        hosted INTEGER NOT NULL, PRIMARY KEY(actor,peer))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_portable_relay (
        operation TEXT PRIMARY KEY, event BIGINT UNIQUE NOT NULL REFERENCES org_events(id),
        sender TEXT NOT NULL, recipient TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
        kind TEXT NOT NULL, parent TEXT NOT NULL, checksum TEXT NOT NULL, received BIGINT,
        origin TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_received ON org_portable_relay(recipient,event)")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_sent ON org_portable_relay(sender,event)")
    db.execute("CREATE INDEX IF NOT EXISTS org_relay_children ON org_portable_relay(parent,kind)")


def configure(db, actor, kinds, peers, hosted_peers):
    """Called only by Studio.authorize, never by the model or a message."""
    if "relay" not in kinds:
        if peers or hosted_peers:
            raise ValueError("Enable the relay before choosing contacts.")
        if db.table_exists("org_portable_peers"):
            db.execute("DELETE FROM org_portable_peers WHERE actor=%s", (actor,))
        return
    if isinstance(peers, str) or isinstance(hosted_peers, str):
        raise ValueError("List each permitted contact separately.")
    remote, ordinary = set(peers), set(hosted_peers)
    if not remote | ordinary or remote & ordinary or actor in remote | ordinary:
        raise ValueError("Select distinct portable and hosted contacts.")
    db.execute("DELETE FROM org_portable_peers WHERE actor=%s", (actor,))
    for peer in sorted(remote | ordinary):
        if not _member(db, identifier(peer)):
            raise ValueError("Choose an existing active collaborator.")
        if peer in ordinary and not _contact(db, actor, peer):
            raise ValueError("Choose an existing hosted contact from the reporting line.")
        db.execute("INSERT INTO org_portable_peers VALUES(%s,%s,%s)", (actor, peer, int(peer in ordinary)))


def _member(db, actor):
    return db.execute("""SELECT 1 FROM org_members m WHERE id=%s AND active=1
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""", (actor,)).fetchone()


def _contact(db, actor, peer):
    from . import org_brain, org_store
    return peer in org_brain._contacts(db, org_store.member(db, actor))


def _stamp(actor, identity, revision):
    return digest([actor, identity, revision])


def _permission(db, actor, peer, now):
    if not db.table_exists("org_portable_peers"):
        return None
    row = db.execute("""SELECT a.identity,p.hosted FROM org_portable_peers p
        JOIN org_portable_access a ON a.actor=p.actor WHERE p.actor=%s AND p.peer=%s""", (actor, peer)).fetchone()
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
    if not db.table_exists("org_portable_peers"):
        return ()
    selected = []
    for peer, in db.execute("SELECT peer FROM org_portable_peers WHERE actor=%s ORDER BY peer", (actor,)):
        try:
            selected.append((peer, _target(db, actor, peer, now)))
        except Unavailable:
            pass
    return tuple(selected)


def _record(db, operation, event, actor, peer, source, target, kind, parent, checksum, origin=None):
    db.execute("""INSERT INTO org_portable_relay VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s)""",
               (operation, event, actor, peer, source, target, kind, parent, checksum, encode(origin)))


def _visible(db, now, event, parent=""):
    from . import org_chat
    ids = [event]
    if parent:
        ids.append(db.execute("SELECT event FROM org_portable_relay WHERE operation=%s", (parent,)).fetchone()[0])
    if org_chat._held(db, now, ids):
        raise Unavailable("The original handoff is no longer available.")


def _response(db, now, item, source, target):
    row = db.execute("SELECT * FROM org_portable_relay WHERE operation=%s", (item["parent"],)).fetchone()
    if (not row or row["parent"] or row["sender"] != item["peer"] or row["recipient"] != item["actor"]
            or row["source"] != target or row["target"] != source):
        raise Unavailable("Reply only to a current handoff addressed to this agent.")
    _visible(db, now, row["event"])
    prior = {r[0] for r in db.execute("SELECT kind FROM org_portable_relay WHERE parent=%s", (item["parent"],))}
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
        prior = db.execute("SELECT * FROM org_portable_relay WHERE operation=%s", (op,)).fetchone()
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
            waiting = db.execute("SELECT count(*) FROM org_events WHERE member_id=%s AND peer_id=%s AND unread=1",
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


def read(studio, binding):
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
             WHERE (x.sender=%s OR x.recipient=%s) AND e.member_id=x.sender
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


def acknowledge(studio, binding, operations):
    """Acknowledge after durable storage only. A second device may recover the same delivery."""
    if not operations:
        return
    with studio._db(write=True) as db:
        studio._check(db, binding.identity, "relay", expected=binding)
        own, now = _stamp(binding.actor, binding.identity, binding.revision), studio._now()
        peers = dict(contacts(db, binding.actor, now))
        for entry in operations:
            db.execute("""UPDATE org_portable_relay SET received=%s WHERE operation=%s
               AND recipient=%s AND target=%s AND source=%s AND received IS NULL""",
               (now, entry["operation"], binding.actor, own, peers.get(entry["sender"])))
