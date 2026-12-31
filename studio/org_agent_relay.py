"""Validate directed handoffs against the current workspace and retain shared receipts."""

from .agent_connector import Unavailable, _LIVE_ACCESS
from .agent_relay import _ROOT, _content, _key
from .agent_store import digest, identifier


def install(db):
    db.execute("""CREATE TABLE org_portable_peers (
        actor TEXT REFERENCES org_members(id), peer TEXT REFERENCES org_members(id),
        PRIMARY KEY(actor,peer))""")
    db.execute("""CREATE TABLE org_portable_relay (
        operation TEXT PRIMARY KEY, event BIGINT UNIQUE NOT NULL REFERENCES org_events(id),
        sender TEXT NOT NULL, recipient TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
        kind TEXT NOT NULL, parent TEXT NOT NULL, checksum TEXT NOT NULL, received BIGINT)""")
    db.execute("CREATE INDEX org_relay_received ON org_portable_relay(recipient,event)")
    db.execute("CREATE INDEX org_relay_sent ON org_portable_relay(sender,event)")
    db.execute("CREATE INDEX org_relay_children ON org_portable_relay(parent,kind)")


def configure(db, actor, kinds, peers):
    """Called only by Studio.authorize, never by the model or a message."""
    if "relay" not in kinds:
        if peers:
            raise ValueError("Enable the relay before choosing contacts.")
        db.execute("DELETE FROM org_portable_peers WHERE actor=%s", (actor,))
        return
    if isinstance(peers, str):
        raise ValueError("List each permitted contact separately.")
    selected = set(peers)
    if not selected or actor in selected:
        raise ValueError("Select distinct portable contacts.")
    db.execute("DELETE FROM org_portable_peers WHERE actor=%s", (actor,))
    for peer in sorted(selected):
        if not _member(db, identifier(peer)):
            raise ValueError("Choose an existing active collaborator.")
        db.execute("INSERT INTO org_portable_peers VALUES(%s,%s)", (actor, peer))


def _member(db, actor):
    return db.execute("""SELECT 1 FROM org_members m WHERE id=%s AND active=1
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""", (actor,)).fetchone()


def _stamp(actor, identity, revision):
    return digest([actor, identity, revision])


def directory(db, actor, now, *, peer=None):
    """Read reciprocal grants, current identities and roles in the same statement."""
    query = f"""WITH live AS NOT MATERIALIZED (
            {_LIVE_ACCESS} AND a.kinds::jsonb @> '["relay"]'::jsonb
        )
        SELECT p.peer,dst.identity,dst.revision,dst.role
        FROM org_portable_peers p
        JOIN org_portable_peers back ON back.actor=p.peer AND back.peer=p.actor
        JOIN live src ON src.actor=p.actor
        JOIN live dst ON dst.actor=p.peer
        WHERE p.actor=%s"""
    args = (now, actor)
    if peer is not None:
        query += " AND p.peer=%s"
        args += (peer,)
    return {key: (_stamp(key, identity, revision), role)
            for key, identity, revision, role in db.execute(query + " ORDER BY p.peer", args)}


def _target(db, actor, peer, now):
    if current := directory(db, actor, now, peer=peer).get(peer):
        return current[0]
    raise Unavailable("This pair needs current, compatible Studio permissions.")


def contacts(db, actor, now):
    return tuple((key, stamp) for key, (stamp, _) in directory(db, actor, now).items())


def _record(db, operation, event, actor, peer, source, target, kind, parent, checksum):
    db.execute("""INSERT INTO org_portable_relay VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL)""",
               (operation, event, actor, peer, source, target, kind, parent, checksum))


def _response(db, item, source, target):
    row = db.execute("SELECT * FROM org_portable_relay WHERE operation=%s", (item["parent"],)).fetchone()
    if (not row or row["parent"] or row["sender"] != item["peer"] or row["recipient"] != item["actor"]
            or row["source"] != target or row["target"] != source):
        raise Unavailable("Reply only to a current handoff addressed to this agent.")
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
    from . import org_store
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
            return
        if not item["body"]:
            raise Unavailable("This archive omitted the handoff. Send it from the original device.")
        subject = org_store.clean(item["subject"], 125)
        body = org_store.clean(item["body"], 1200)
        if checksum != _content(actor, peer, kind, parent, subject, body):
            raise ValueError("The selected message changed.")
        request = _response(db, item, source, target) if parent else None
        reply_to = request["event"] if request else None
        event = org_store.event(db, now, actor, "handoff", subject, body, peer=peer, notify=False,
                                reply_to=reply_to)
        _record(db, op, event, actor, peer, source, target, kind, parent, checksum)


def read(studio, binding):
    """Read only currently authorized, directed events. Never return the rest of the room."""
    actor = binding.actor
    with studio._db() as db:
        studio._check(db, binding.identity, "relay", expected=binding)
        now = studio._now()
        peers = dict(contacts(db, actor, now))
        own = _stamp(actor, binding.identity, binding.revision)
        rows = list(db.execute("""SELECT x.*,e.title AS subject,e.body AS text,e.created_at
             FROM org_portable_relay x JOIN org_events e ON e.id=x.event
             WHERE ((x.sender=%s AND x.source=%s AND x.target=ANY(%s))
                 OR (x.recipient=%s AND x.target=%s AND x.source=ANY(%s)))
               AND e.member_id=x.sender AND e.peer_id=x.recipient AND e.kind='handoff'
               ORDER BY x.event""", (actor, own, list(peers.values()), actor, own, list(peers.values()))))
        items, pending = {}, []
        for row in rows:
            outgoing = row["sender"] == actor
            peer = row["recipient"] if outgoing else row["sender"]
            link = (own, peers.get(peer)) if outgoing else (peers.get(peer), own)
            if (link != (row["source"], row["target"])
                    or row["parent"] and row["parent"] not in items
                    or row["checksum"] != _content(row["sender"], row["recipient"], row["kind"],
                                                   row["parent"], row["subject"], row["text"])):
                continue
            # The recipient acknowledges only after durable local storage.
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
