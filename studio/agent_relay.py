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
from .agent_store import digest, encode, fresh, identifier, text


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
       state TEXT, reason TEXT, created INTEGER, reserved INTEGER)""",
    """CREATE TABLE IF NOT EXISTS relay_in (
       operation TEXT PRIMARY KEY, workspace TEXT, data TEXT NOT NULL)"""
)


def _install(db):
    for sql in _LOCAL:
        db.execute(sql)
    _upgrade_outbox(db)


def _upgrade_outbox(db):
    if "reserved" not in {col[1] for col in db.execute("PRAGMA table_info(relay_out)")}:
        db.execute("ALTER TABLE relay_out ADD COLUMN reserved INTEGER")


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
                _refresh_goals(db, agent)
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
        _refresh_goals(db, agent)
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
    # A worker can select a reply offline before its first reconnect.
    _upgrade_outbox(db)
    return row


def queue(agent, peer, body, *, kind="message", subject="", parent="", operation="", goal="", reserved=False):
    with agent.store(write=True) as db:
        return _queue(db, agent, peer, body, kind=kind, subject=subject, parent=parent,
                      operation=operation, goal=goal, reserved=reserved)


def _queue(db, agent, peer, body, *, kind, subject="", parent="", operation="", goal="", reserved=False):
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
        # Pre-upgrade outboxes lack the scheduling decision. Only a new
        # selection of the original content can supply it. Never unreserve.
        db.execute("UPDATE relay_out SET reserved=? WHERE operation=? AND (reserved IS NULL OR reserved<?)",
                   (int(reserved), op, int(reserved)))
        return op
    if parent and (entry["state"] in ("declined", "answered") or db.execute(
            "SELECT 1 FROM relay_out WHERE parent=? AND kind IN ('decline','reply')", (parent,)).fetchone()):
        raise ValueError("That assignment already has a final answer.")
    if parent and kind == "reply" and entry["kind"] == "task" and entry["state"] != "accepted":
        if not db.execute("SELECT 1 FROM relay_out WHERE parent=? AND kind='accept'", (parent,)).fetchone():
            raise ValueError("Accept this assignment before returning a result.")
    db.execute("""INSERT INTO relay_out(operation,workspace,actor,revision,peer,target,nonce,kind,
        parent,checksum,subject,body,state,reason,created,reserved) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'queued','',?,?)""",
        (op, space, actor, book["revision"], peer, target, nonce, kind, parent, checksum, subject, body,
         int(time.time()), int(reserved)))
    return op


def review(agent, operation):
    with agent.store(write=True) as db:
        book = _book(db, agent)
        row = db.execute("SELECT * FROM relay_out WHERE operation=?", (operation,)).fetchone()
        target = json.loads(book["contacts"]).get(row["peer"]) if row else None
        if (not target or row["state"] != "held" or row["workspace"] != book["workspace"]
                or row["actor"] != book["actor"] or not row["body"] or row["parent"] or row["reserved"]
                or (target == _HOST) != (row["target"] == _HOST)):
            raise ValueError("Choose one held original message for the same destination.")
        db.execute("UPDATE relay_out SET revision=?,target=?,state='queued',reason='',reserved=0 WHERE operation=?",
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


def exchange(agent, *, only=None, assigned=None):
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
    changes, deferred = {}, set()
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
            if item["kind"] == "question" and item["state"] == "unknown":
                # An unconfirmed send may already have a reply. Read
                # before retrying the original operation, never ask it again.
                known, _, _ = _read(studio, binding)
                if known.get(op, {}).get("checksum") == item["checksum"]:
                    continue
            with agent.store() as db:
                if not db.execute("SELECT 1 FROM relay_port,person WHERE generation=? AND NOT paused",
                                  (generation,)).fetchone():
                    return list(changes.values())
            # A reconnect may reconcile a receipt. Only the original board
            # can authorize another send for a reserved assignment.
            if item["reserved"] is None:
                # Legacy drafts require a decision to send. They may still
                # have an exact matching receipt from before the upgrade.
                deferred.add(op)
                raise ValueError("Recheck the original selection before sending this older draft.")
            if item["reserved"] and (only is None or assigned is None or not assigned()):
                continue
            send(studio, binding.during(assigned) if assigned else binding, item)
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
                _refresh_goals(db, agent)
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
            # Include a selected question's answer, or a selected reply's
            # parent. Still retire messages that are no longer visible.
            wanted = {only, items.get(only, {}).get("parent")}
            if items.get(only, {}).get("kind") == "question":
                wanted.update(op for op, entry in items.items() if entry["parent"] == only)
            received.update({op: None for op in previous if op in items and op not in wanted})
            pending = [entry for entry in pending if entry["operation"] in wanted]
            items = {op: entry for op, entry in items.items() if op in wanted}
        for op, entry in items.items():
            if (op not in deferred and changes.get(op, {}).get("state") in ("unknown", "held")
                    and entry["state"] not in ("answered", "declined")):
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
        _refresh_goals(db, agent, observed=items)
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
    # The source device may have synced a reply just before the export.
    # Preserve its checkpoint, never transfer its one-shot scheduling permit.
    db.execute("""UPDATE goals SET state='help',reason=? WHERE state IN ('ready','routing','held') AND
        (SELECT phase FROM checkpoints WHERE goal=goals.id AND phase IN ('reply','replan')
         ORDER BY step DESC LIMIT 1)='reply'""", (_MANUAL,))
    fields = [r[1] for r in db.execute("PRAGMA table_info(relay_out)")]
    for row in records:
        if isinstance(row, dict):
            row = {"reserved": None, **row}
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError("Invalid outgoing handoff archive.")
        db.execute("INSERT INTO relay_out VALUES(" + ",".join("?" for _ in fields) + ")",
                   [row[k] for k in fields])


# Reconcile receipt status without copying a peer's text into the goal, its
# prompt, a checkpoint or an export. Only the current inbox owns the body.
_STATUS = {
    "delivered": "Question delivered to Studio. Waiting for a peer reply.",
    "received": "Question received by the peer. Waiting for a reply.",
    "answered": "Peer replied. Review the answer on this goal before continuing.",
    "declined": "Peer declined. Review the response on this goal.",
    "held": "The question is on hold. Check the outbox before continuing.",
    "unknown": "Delivery is unconfirmed. Sync the original question to check its receipt.",
    "unavailable": "The original exchange is unavailable. Review the contact and the plan.",
}
_CHANGED = "The original plan or permission changed. Review the reply and replan."
_MANUAL = "Peer recovery stopped. Review the goal and replan before continuing."


def _policies(db):
    # Device-local. Restoring an archive cannot opt a new device into a wake.
    db.execute("""CREATE TABLE IF NOT EXISTS goal_reply_policy(
        goal TEXT PRIMARY KEY REFERENCES goals(id), policy TEXT NOT NULL DEFAULT 'manual',
        operation TEXT NOT NULL DEFAULT '', route TEXT NOT NULL DEFAULT '',
        stamp TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL DEFAULT '')""")


def _policy(db, goal):
    if _present(db, "goal_reply_policy"):
        return db.execute("SELECT * FROM goal_reply_policy WHERE goal=?", (goal,)).fetchone()


def _stamp(db, agent, row, question, route):
    from . import agent_models
    # Explicit message review can readdress a held question. That does not
    # carry the original plan's authority to the replacement contact.
    grants = [tuple(g) for g in db.execute("""SELECT route,generation FROM agent_model_grants
        WHERE actor=? AND (route=? OR route IN (SELECT value FROM json_each(?))) ORDER BY route""",
        (agent.actor, route, encode(agent_models.LOCAL)))]
    selection = _present(db, "goal_collaboration") and db.execute(
        "SELECT * FROM goal_collaboration WHERE goal=?", (row["id"],)).fetchone()
    return digest([agent.identity, grants, tuple(selection or ()),
                   [row[k] for k in ("id", "objective", "brief", "context", "memories", "tool", "arguments")],
                   [question[k] for k in ("operation", "workspace", "actor", "revision", "peer", "target", "checksum")]])


def bind_question(db, agent, row, operation, route):
    """Capture the approved pair with the decision, before any message leaves."""
    _policies(db)
    question = db.execute("SELECT * FROM relay_out WHERE operation=?", (operation,)).fetchone()
    db.execute("""INSERT INTO goal_reply_policy(goal,operation,route,stamp) VALUES(?,?,?,?)
        ON CONFLICT(goal) DO UPDATE SET operation=excluded.operation,route=excluded.route,stamp=excluded.stamp""",
        (row["id"], operation, route, _stamp(db, agent, row, question, route)))


def _local_recovery_plan(db, goal):
    from . import agent_store
    return (agent_store.local_only(db, goal) and _present(db, "goal_collaboration")
            and db.execute("SELECT 1 FROM goal_collaboration WHERE goal=? AND shared=0", (goal,)).fetchone())


def _current_tool_receipt(db, agent, row):
    # Local execution records its usage before the next reply check. A
    # dropped checkpoint must recover this exact receipt, not another run.
    # Earlier observations on a replanned goal do not consume the new step.
    from . import agent_local, agent_tools, client_expenses
    step = agent_local._step(agent.identity, row)
    ref = agent_tools._request(agent.actor, client_expenses.objective_id(row["objective"]),
                               step.key, "run", None)[0]
    return bool((_present(db, "agent_tool_runs") and db.execute(
        "SELECT 1 FROM agent_tool_runs WHERE actor=? AND ref=?", (agent.actor, ref)).fetchone())
        or (_present(db, "agent_model_steps") and db.execute(
            "SELECT 1 FROM agent_model_steps WHERE actor=? AND goal=? AND usage_ref=? AND task='tool'",
            (agent.actor, row["id"], ref)).fetchone()))


def _cancelable_hold(db, agent, row):
    if row["phase"] == "plan":
        return True
    # Only a local continuation can be retired offline, never a possibly
    # dispatched Studio tool.
    from . import agent_inference, agent_local
    if not _local_recovery_plan(db,row["id"]):
        return False
    if row["phase"] == "tool":
        return not _current_tool_receipt(db,agent,row)
    return row["phase"] == "summarize" and not agent_inference.receipt(
        db, agent.actor, agent_local._step(agent.identity, row).key)


def reply_policy(db, agent, goal, *, recover):
    """The owner can opt in before the decision or while awaiting a verified reply."""
    row = db.execute("""SELECT g.* FROM goals g JOIN originated o ON o.goal=g.id
        WHERE g.id=? AND g.lease=''""", (goal,)).fetchone()
    policy = _policy(db, goal)
    if (type(recover) is not bool or not row or
            _present(db, "reserved_goals") and db.execute(
                "SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone()):
        raise ValueError("Choose a personal tool plan on its original device.")
    if policy and policy["answer"]:
        # A repeated command cannot rearm a consumed answer. The owner can
        # stop a pending continuation, including after its tool was selected.
        if not recover:
            # Process loss before a tool or summary checkpoint can leave
            # the same outstanding receipt in an apparently ready row.
            ready_receipt = (row["state"]=="ready" and row["phase"] in ("tool","summarize")
                             and _local_recovery_plan(db,goal) and not _cancelable_hold(db,agent,row))
            if ready_receipt or (row["state"] not in ("ready", "help") and not (
                    row["state"] == "held" and _cancelable_hold(db, agent, row))):
                raise ValueError("Review the current attempt before changing the plan.")
            db.execute("UPDATE goals SET state='help',reason=? WHERE id=?", (_MANUAL, goal))
            db.execute("UPDATE goal_reply_policy SET policy='manual' WHERE goal=?", (goal,))
        elif policy["policy"] == "manual":
            raise ValueError("This reply was already used. Review the goal and replan.")
    else:
        if row["phase"] != "plan" or not (
                row["state"] == "ready" and fresh(db, row) or
                row["state"] == "help" and policy and policy["operation"]):
            raise ValueError("Choose a new plan or a plan waiting for its original peer reply.")
        _policies(db)
        db.execute("""INSERT INTO goal_reply_policy(goal,policy) VALUES(?,?)
            ON CONFLICT(goal) DO UPDATE SET policy=excluded.policy""", (goal, "once" if recover else "manual"))
    return dict(goal=goal, reply_policy=_policy(db, goal)["policy"])


def clear_policy(db, goal):
    """A manual edit supersedes the old invitation to reconsider."""
    if _present(db, "goal_reply_policy"):
        db.execute("DELETE FROM goal_reply_policy WHERE goal=?", (goal,))


def _reply(db, space, actor, parent, peer):
    operation = _key(space, "", "", parent, "reply")
    found = db.execute("SELECT data FROM relay_in WHERE operation=? AND workspace=?", (operation, space)).fetchone()
    if found:
        answer = json.loads(found[0])
        if (answer["sender"] == peer and answer["recipient"] == actor and answer["parent"] == parent
                and answer["kind"] in ("reply", "decline")):
            return answer


def describe_replies(db, agent, goals, checkpoints):
    """Project the inbox into the current view only. Never archive a peer's words."""
    by_goal = {row["id"]: row for row in goals}
    if _present(db, "goal_reply_policy"):
        for key, policy in db.execute("SELECT goal,policy FROM goal_reply_policy"):
            by_goal[key]["reply_policy"] = policy
    if not agent._audience or agent._audience != audience(db):
        return
    space, actor, _, _ = agent._audience
    # The latest ask owns the view even before it receives an answer. A
    # manual replan without another ask still shows the last peer reply.
    seen = set()
    for checkpoint in reversed(checkpoints):
        if checkpoint["phase"] != "decision":
            continue
        decision = checkpoint["value"]
        if decision.get("action") == "ask" and checkpoint["goal"] not in seen:
            seen.add(checkpoint["goal"])
            goal = by_goal[checkpoint["goal"]]
            goal.setdefault("reply_policy", "manual")
            answer = _reply(db, space, actor, decision["operation"], decision["peer"])
            if answer:
                goal["peer_reply"] = {k: answer[k] for k in ("operation", "parent", "kind", "sender", "text")}


def waiting(db, row):
    """An ordinary named run is not consent to restart a handoff."""
    if row["state"] != "help":
        return False
    if row["reason"] == _MANUAL:
        return True
    last = db.execute("SELECT phase,value FROM checkpoints WHERE goal=? AND step=?",
                      (row["id"], row["step"] - 1)).fetchone()
    return bool(last and (last["phase"] == "reply" or last["phase"] == "decision"
                          and json.loads(last["value"]).get("action") == "ask"))


def _refresh_goals(db, agent, *, observed=()):
    """Project each outstanding ask, including older manual-only checkpoints."""
    from . import agent_store
    port = audience(db)
    rows = db.execute("""SELECT g.*,c.value AS decision FROM goals g JOIN checkpoints c ON
        c.goal=g.id AND c.step=g.step-1 WHERE c.phase='decision' AND g.state='help' AND g.lease=''
        AND json_extract(c.value,'$.action')='ask'""")
    for row in rows:
        decision = json.loads(row["decision"])
        if row["reason"] not in (*_STATUS.values(), decision["text"], _CHANGED):
            continue  # An owner edit or later hold already superseded this question.
        operation = decision["operation"]
        question = db.execute("SELECT * FROM relay_out WHERE operation=?", (operation,)).fetchone()
        if not question:
            continue
        active = (port and port[:3] == (question["workspace"], question["actor"], question["revision"])
                  and json.loads(port[3]).get(question["peer"]) == question["target"])
        answer = active and _reply(db, *port[:2], operation, decision["peer"])
        status = question["state"]
        if not active or status in ("answered", "declined") and not answer:
            status = "unavailable"
        reason = _STATUS.get(status, decision["text"])
        policy = _policy(db, row["id"])
        if (status == "answered" and answer["kind"] == "reply" and answer["operation"] in observed
                and operation in observed and policy and policy["policy"] == "once" and policy["operation"] == operation):
            if policy["stamp"] == _stamp(db, agent, row, question, policy["route"]):
                # No inference, choice or tool call on sync. The normal driver
                # must still find a unique eligible method and reserve its steps.
                agent_store.restrict_inference(db, row["id"])
                db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)",
                           (row["id"], row["step"], "reply", encode(answer["operation"]), "{}", int(time.time())))
                db.execute("UPDATE goal_reply_policy SET policy='used',answer=? WHERE goal=?",
                           (answer["checksum"], row["id"]))
                db.execute("UPDATE goals SET step=step+1,state='ready',reason=? WHERE id=?",
                           ("Peer replied. One local plan is ready for review by the worker.", row["id"]))
                continue
            reason = _CHANGED
        if reason != row["reason"]:
            db.execute("UPDATE goals SET reason=? WHERE id=?", (reason, row["id"]))


def recovering(db, goal):
    policy = _policy(db, goal)
    return bool(policy and policy["policy"] == "used")


def current_recovery(db, agent, row):
    """Check local authority inside the personal transaction. No Studio reads here."""
    policy = _policy(db, row["id"])
    if not policy or policy["policy"] != "used":
        return None
    studio, binding = agent._studio, getattr(agent, "_binding", None)
    if not studio:
        raise WorkspaceOffline("Reconnect to the original Studio to check the peer reply.")
    question = db.execute("SELECT * FROM relay_out WHERE operation=?", (policy["operation"],)).fetchone()
    if (not question or agent._audience != audience(db) or not agent._audience
            or agent._audience[:3] != (binding.workspace, binding.actor, binding.revision)
            or policy["stamp"] != _stamp(db, agent, row, question, policy["route"])):
        raise Unavailable(_CHANGED)
    proof = (policy["operation"], question["checksum"], policy["answer"])
    if not callable(getattr(studio, "check_reply", None)):
        raise Unavailable("This connection cannot verify peer replies. Review and replan.")
    return studio, binding, proof
