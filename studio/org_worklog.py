"""Task snapshots and links into the existing Studio conversations.

All reads use the current message and task audiences independently. Only the
immutable association is stored. A link cannot grant access to either endpoint.
"""
import re

from . import org_activity, org_peer_access as access, org_peer_tasks, org_peers
from . import org_projects, org_store as store, org_task_threads as threads
from .agent_store import digest, encode, identifier

_PAGE = 16
_KEY = re.compile(r"(peer|project|job|work|research|case|session):([1-9]\d{0,18})", re.ASCII)
_LIMIT = 2**63 - 1
_STALE = "Refresh this task and the message before changing the link."


def _parse(key):
    match = isinstance(key, str) and _KEY.fullmatch(key)
    if not match or int(match[2]) > _LIMIT:
        raise ValueError("Choose a Studio task.")
    return match[1], int(match[2])


def _number(value):
    if isinstance(value, str) and re.fullmatch("[0-9]{1,19}", value):
        value = int(value)
    return store.integer(value, 0, _LIMIT, "page")


def _cursor(before):
    if before in (None, "", 0):
        return None
    if not isinstance(before, str) or ":" not in before:
        raise ValueError("Refresh the task list.")
    at, key = before.split(":", 1)
    _parse(key)
    return _number(at), key


def _order(card):
    return card["updated"], card["key"]


def _visible_projects(db, actor):
    # Same predicate the member gets on an ordinary project turn.
    return {row[0] for row in db.execute(org_projects._BRANCH +
        f"SELECT p.id FROM org_projects p WHERE {org_projects._VISIBLE}", dict(who=actor))}


def annotate(db, now, thread, items):
    """Resolve labels for the visible owner page without a second browser request."""
    live = {r["id"]:r for r in items if r.get("id") and not r.get("held") and not r.get("simulated")}
    if not live:
        return
    references = threads.keys(db, now, "owner", thread, live)
    if not references:
        return
    labels = View(db,now,"owner")._labels(references)
    for event, row in live.items():
        if str(event) in labels:
            row["tasks"] = labels[str(event)]


def headlines(db, now):
    """Most recent accepted task per member, with a preference for outstanding commitments."""
    if not access.installed(db) or not access.active(db):
        return {}
    view = View(db,now,"owner")
    result = {}
    for entry in view.board.records.values():
        card = view._peer(entry)
        if not card:
            continue
        states = {c["member"]:c for c in entry["task"]["commitments"]}
        for actor in card["assignees"]:
            personal = states.get(actor,{})
            state = personal.get("state",card["state"])
            active = not card["closed"] and state in ("working","changes","submitted","claimed")
            item = dict(key=card["key"],title=card["title"],state=state,active=active,
                        at=personal.get("at",card["updated"]))
            if actor not in result or (active,item["at"]) >= (result[actor]["active"],result[actor]["at"]):
                result[actor] = item
    return result


class View:
    def __init__(self, db, now, actor, *, scope=None):
        self.db, self.now, self.actor = db, now, actor
        self.owner = actor == "owner"
        self.board = None
        if not self.owner:
            current = org_activity.member(db, actor)
            if not current["active"]:
                raise store.Conflict(_STALE)
        if access.active(db) and access.installed(db):
            scope = scope or access.Scope(db, now, actor, owner=self.owner)
            self.board = org_peers.Board(scope)
        self.projects = None
        self.names = {"owner":"Owner", "studio":"Studio"}
        self.names.update(db.execute("SELECT id,name FROM org_members"))

    def _names(self, cards, *, events=(), links=(), commitments=()):
        members = {m for c in cards for m in (c["creator"], c["supervisor"], *c["assignees"])}
        members.update(e["actor"] for e in events)
        members.update(e.get("member") for e in events)
        members.update(link["member_id"] for link in links)
        members.update(m["member"] for m in commitments)
        members.update(m.get("reviewer") for m in commitments)
        return {k:self.names[k] for k in sorted(members & self.names.keys()) if k}

    def _projects(self):
        if self.projects is None:
            self.projects = _visible_projects(self.db, self.actor)
        return self.projects

    def _peer(self, entry):
        board = self.board
        if (not entry or entry["kind"] != "opportunity"
                or entry["state"] not in ("open", "claimed", "closed")):
            return
        task = entry["task"]
        key = entry["id"]
        lead = board.scope.seat(entry["actor"])
        workers = {i["member"] for i in task["commitments"]
                   if i["state"] in ("working", "submitted", "approved", "changes")}
        if entry["claimant"]:
            workers.add(entry["claimant"])
        times = [entry["changed"], entry["created"]]
        times.extend(r["at"] for r in board.task_log[key])
        for output in board.outputs[key]:
            times.extend((output["created"], output["changed"]))
            if entry["state"] == "closed" and output["state"] == "active":
                workers.add(output["actor"])
        state = task["state"]
        if state == "open" and entry["claimant"]:
            state = "claimed"
        return dict(key=f"peer:{key}", title=entry["title"], state=state,
                    closed=entry["state"] == "closed" or state == "duplicate",
                    creator=entry["actor"], supervisor=lead.parent if lead else "",
                    assignees=sorted(workers), updated=max(times), audience=entry["audience"])

    def _stamp(self, card):
        scope = self.board.scope if self.board else None
        context = "owner" if self.owner else scope.grant if scope else self.actor
        revision = []
        if card["key"].startswith("peer:"):
            _, key = _parse(card["key"])
            # Two updates can share a timestamp and all the same people.
            # Include the actual task receipts, including a new submission.
            history = self.board.task_log[key]
            revision = [history[-1]["id"] if history else 0,
                        [(p["id"],p["state"],p["contested"],p["checks"],p["uses"])
                         for p in self.board.outputs[key]]]
        return dict(card, stamp=digest([context, card, revision]))

    def card(self, key):
        kind, ref = _parse(key)
        if kind == "peer":
            item = self._peer(self.board.records.get(ref)) if self.board else None
        elif self.owner or kind == "project" and ref in self._projects():
            item = org_activity.card(self.db, self.now, key)
        else:
            item = None
        return self._stamp(item) if item else None

    def _legacy(self, member, before):
        if self.owner:
            yield from org_activity.cards(self.db, self.now, member, before=before, limit=_PAGE + 1)
        else:
            for ref in self._projects():
                if row := org_activity.card(self.db, self.now, f"project:{ref}"):
                    yield row

    def page(self, member="", before=None):
        if member:
            org_activity.member(self.db, member)
        cursor = _cursor(before)
        cards = list(self._legacy(member, cursor))
        if self.board:
            for entry in self.board.records.values():
                if row := self._peer(entry):
                    cards.append(row)
        items = sorted((c for c in cards if (not cursor or _order(c) < cursor) and
                        (not member or member in (c["creator"], c["supervisor"], *c["assignees"]))),
                       key=_order, reverse=True)
        shown = [self._stamp(c) for c in items[:_PAGE]]
        next_cursor = "%s:%s" % _order(shown[-1]) if len(items) > _PAGE else ""
        return dict(now=self.now, member=member, items=shown, names=self._names(shown), before=next_cursor)

    def _detail(self, key, before, outputs_before):
        kind, ref = _parse(key)
        if kind != "peer":
            return org_activity.detail(self.db, self.now, key, before)
        entry = self.board.records[ref]
        task = org_peer_tasks.history(self.board, ref, before)
        outputs = [r for r in reversed(self.board.outputs[ref])
                   if r["state"] == "active" and (not outputs_before or r["id"] < outputs_before)]
        artifacts = [{k:r[k] for k in ("id", "actor", "name", "created", "title", "body", "source",
                                       "checks", "uses", "contested", "recommended", "version")}
                     for r in outputs[:8]]
        return dict(summary=entry["body"], expected=entry["expected"], commitments=task["task"]["commitments"],
                    events=[dict(e, kind=e["step"]) for e in task["events"]], before=task["before"],
                    outputs=artifacts, outputs_before=artifacts[-1]["id"] if len(outputs) > 8 else 0)

    def detail(self, key, before=0, linked_before=0, outputs_before=0):
        card = self.card(key)
        if not card:
            raise store.Conflict("The task is no longer available to this account.")
        data = self._detail(key, _number(before), _number(outputs_before))
        links = threads.linked(self.db, self.now, self.actor, key, _number(linked_before))
        names = self._names([card], events=data["events"], links=links["items"],
                            commitments=data.get("commitments", ()))
        data.update(now=self.now, card=card, names=names, links=links)
        if not self.owner:
            # With many active participants a full copy of each update plus
            # long discussions can exceed the signed channel's 256 KiB limit.
            # Keep every participant. Full text lives in the paged timeline.
            if "commitments" in data:
                data["commitments"] = [{k:v for k,v in c.items()
                                        if k not in ("body","interest_body","name")}
                                       for c in data["commitments"]]
            while len(links["items"])>1 and len(encode(data).encode())>240_000:
                del links["items"][(len(links["items"])+1)//2:]
                links["before"] = links["items"][-1]["id"]
        return data

    def messages(self, thread, events):
        if not isinstance(thread, str) or not thread or not isinstance(events, list) or not 1 <= len(events) <= 100:
            raise ValueError("Choose a conversation page.")
        ids = threads.keys(self.db, self.now, self.actor, thread, events)
        return dict(thread=thread, tasks=self._labels(ids))

    def _labels(self, ids):
        visible = {}
        result = {}
        for event, keys in ids.items():
            for key in keys:
                if key not in visible:
                    visible[key] = self.card(key)
                if item := visible[key]:
                    result.setdefault(str(event), []).append(dict(key=key, title=item["title"]))
        return result

    def read(self, data):
        if "events" in data and set(data) == {"events", "thread"}:
            events = data["events"]
            if isinstance(events, str) and len(events) <= 2000:
                events = [_number(v) for v in events.split(",")]
            return self.messages(data["thread"], events)
        if "item" in data and set(data) <= {"item", "before", "linked_before", "outputs_before"}:
            return self.detail(data["item"], data.get("before",0), data.get("linked_before",0),
                               data.get("outputs_before",0))
        if set(data) <= {"member", "before"} and isinstance(data.get("member", ""), str):
            return self.page(**data)
        raise ValueError("Choose a task or an assignment list.")

    def change(self, data):
        if (set(data) != {"key", "thread", "event", "stamp", "link", "operation"}
                or not isinstance(data["thread"], str) or type(data["link"]) is not bool):
            raise ValueError("Choose a link and an exact message.")
        operation = identifier(data["operation"])
        key = data["key"]
        card = self.card(key)
        if not card:
            raise store.Conflict(_STALE)
        self.db.execute("""CREATE TABLE IF NOT EXISTS org_task_link_ops(
            id INTEGER PRIMARY KEY, actor TEXT NOT NULL, operation TEXT NOT NULL, fingerprint TEXT NOT NULL,
            UNIQUE(actor,operation))""")
        saved = self.db.execute("SELECT fingerprint FROM org_task_link_ops WHERE actor=? AND operation=?",
                                (self.actor,operation)).fetchone()
        if saved:
            if saved[0] != digest(data):
                raise store.Conflict(_STALE)
            return dict(key=key, thread=data["thread"], event=data["event"], linked=data["link"], replay=True)
        if card["stamp"] != data["stamp"]:
            raise store.Conflict(_STALE)
        # Handing off responsibility must not trap the original chat link.
        # unbind checks current message access and original authorship itself.
        if data["link"] and not self.owner and self.actor not in (
                card["creator"], card["supervisor"], *card["assignees"]):
            raise store.Conflict("Only participants can add a task link.")
        fn = threads.bind if data["link"] else threads.unbind
        result = fn(self.db, self.now, self.actor, key, data["thread"], data["event"])
        self.db.execute("INSERT INTO org_task_link_ops(actor,operation,fingerprint) VALUES(?,?,?)",
                        (self.actor,operation,digest(data)))
        return result
