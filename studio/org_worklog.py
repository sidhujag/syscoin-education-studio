"""Task snapshots and links into the existing Studio conversations.

All reads use the current message and task audiences independently. Only the
immutable association is stored. A link cannot grant access to either endpoint.
"""
import re
from itertools import islice

from . import org_activity, org_peer_access as access, org_peer_tasks, org_peers
from . import org_people, org_projects, org_store as store, org_task_threads as threads
from .peer_participation import summary_commitment
from .agent_store import digest, encode, identifier
from .client_dialogue import _KEY, _LIMIT, task_key as _parse

_PAGE = 16
_STALE = "Refresh this task and the message before changing the link."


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


def _candidates(scope, before, *, public, search="", historical=False):
    """Bound each visible timestamp. A newer private output can only increase the estimate."""
    # Owner Work also merges projects and other work, so its tie is the
    # complete string key. Participant pages tie on the numeric peer ID.
    key = "e.id" if public else "'peer:'||e.id"
    audience = "AND e.audience='studio' AND e.state!='closed'" if public else ""
    # Member-filtered owner history includes withdrawn roots retained by
    # exact succession attribution. The complete Board still decides visibility.
    states = "" if historical else "AND e.state IN ('open','claimed','closed')"
    history = "0"
    if access.installed(scope.db, "org_peer_task_events"):
        history = "coalesce((SELECT max(at) FROM org_peer_task_events WHERE target=e.id),0)"
    params = dict(goal=scope.goal)
    cursor = ""
    if before:
        params["at"], params["key"] = before
        cursor = f"AND (max(e.created,e.changed),{key})<(:at,:key)"
    if search:
        from .org_agent_library import title_query
        params["search"] = title_query(scope.db,search)
        cursor += " AND instr(studio_title_key(json_extract(e.details,'$.title')),:search)>0"
    # Rank only outputs belonging to roots inside the cursor. The existing
    # target index makes this an exact seek instead of materializing every
    # contribution in the shared goal before excluding younger roots.
    prefix = join = ""
    if scope.db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='org_peer_references'").fetchone():
        outputs = """coalesce((SELECT max(max(r.created,r.changed))
            FROM org_peer_entries r INDEXED BY org_peer_references
            WHERE r.goal=e.goal AND r.kind='contribution' AND r.target=e.id),0)"""
    else:
        # Older read-only workspace images can lack the target index. Keep a
        # single aggregate there rather than repeatedly scanning their history.
        prefix = """WITH outputs AS (SELECT target,max(max(created,changed)) AS stamp
            FROM org_peer_entries WHERE goal=:goal AND kind='contribution' GROUP BY target)"""
        join = "LEFT JOIN outputs o ON o.target=e.id"
        outputs = "coalesce(o.stamp,0)"
    rows = scope.db.execute(f"""{prefix} SELECT e.id,e.actor,e.seat,e.state,
        max(e.created,e.changed,{history},{outputs}) AS updated,{key} AS sort_key
        FROM org_peer_entries e {join} WHERE e.goal=:goal AND e.kind='opportunity'
        {states} {audience} {cursor}
        ORDER BY updated DESC,sort_key DESC""", params)
    for ref, actor, seat, state, stamp, sort_key in rows:
        # A transfer invalidates open work. Only owner pages retain history.
        if (state == "closed" or state in ("open","claimed") and scope.current(actor, seat) or not public and (
                scope.historical(actor, seat) or scope.retired_root_history(actor,seat))):
            yield ref, (stamp, sort_key)


def _visible_projects(db, actor, refs=None):
    # Same predicate the member gets on an ordinary project turn.
    if refs is not None and not refs:
        return set()
    selected = " AND p.id IN (SELECT value FROM json_each(:refs))" if refs is not None else ""
    return {row[0] for row in db.execute(org_projects._BRANCH +
        f"SELECT p.id FROM org_projects p WHERE {org_projects._VISIBLE}{selected}",
        dict(who=actor,refs=store.compact(sorted(refs)) if refs is not None else None))}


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
    # Without an output, claim or task event a root has no assignees to
    # headline. Indexed target seeks avoid scanning unrelated old-goal
    # histories. On older images, collect candidate root IDs once instead.
    tables = {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE
        (type='index' AND name IN ('org_peer_references','org_peer_task'))
        OR (type='table' AND name='org_peer_task_events')""")}
    tasks = "org_peer_task_events" in tables
    if "org_peer_references" in tables and (not tasks or "org_peer_task" in tables):
        assigned = """EXISTS (SELECT 1 FROM org_peer_claims c WHERE c.entry=e.id)
            OR EXISTS (SELECT 1 FROM org_peer_entries r WHERE r.goal=e.goal AND r.kind='contribution' AND r.target=e.id)"""
        if tasks:
            assigned += " OR EXISTS (SELECT 1 FROM org_peer_task_events t WHERE t.target=e.id)"
    else:
        candidates = """SELECT c.entry FROM org_peer_claims c
            JOIN org_peer_entries r ON r.id=c.entry WHERE r.goal=:goal
            UNION ALL SELECT target FROM org_peer_entries WHERE goal=:goal AND kind='contribution'"""
        if tasks:
            candidates += """ UNION ALL SELECT t.target FROM org_peer_task_events t
                JOIN org_peer_entries r ON r.id=t.target WHERE r.goal=:goal"""
        assigned = "e.id IN ("+candidates+")"
    roots = [r[0] for r in db.execute("SELECT id FROM org_peer_entries e WHERE goal=:goal AND kind='opportunity' AND ("+assigned+")",
                                     {"goal":view._scope.goal})]
    if not roots:
        return {}
    board = org_peers.Board(view._scope, opportunities=roots, task_order=True)
    # Task-log and contribution IDs each order their own receipts within a
    # second, but do not order one another or a legacy reservation. Keep the
    # existing deterministic root fallback across streams.
    result, ordered = {}, {}
    for entry in board.records.values():
        card = view._peer(entry,board)
        if not card:
            continue
        states = {c["member"]:c for c in entry["task"]["commitments"]}
        for actor in card["assignees"]:
            personal = states.get(actor,{})
            state = personal.get("state",card["state"])
            active = not card["closed"] and state in ("working","changes","submitted","claimed")
            item = dict(key=card["key"],title=card["title"],state=state,active=active,
                        at=personal.get("at",card["updated"]))
            rank = active,item["at"]
            stream,receipt = board.task_receipts.get((entry["id"],actor),("",0))
            if actor not in result or rank >= result[actor][0]:
                result[actor] = rank,stream,item
            if stream:
                key = actor,stream
                order = (*rank,receipt)
                if key not in ordered or order >= ordered[key][0]:
                    ordered[key] = order,item
    return {actor:ordered[(actor,stream)][1] if stream else item
            for actor, (_,stream,item) in result.items()}


class View:
    def __init__(self, db, now, actor, *, scope=None):
        self.db, self.now, self.actor = db, now, actor
        self.owner = actor == "owner"
        self._scope = self._board = None
        if not self.owner:
            current = org_activity.member(db, actor)
            if not current["active"]:
                raise store.Conflict(_STALE)
        if access.active(db) and access.installed(db):
            self._scope = scope or access.Scope(db, now, actor, owner=self.owner, read_only=self.owner)
        self.projects = None
        self.names = {"owner":"Owner", "studio":"Studio"}

    @property
    def board(self):
        if self._board is None and self._scope:
            self._board = org_peers.Board(self._scope)
        return self._board

    def _names(self, cards, *, events=(), links=(), commitments=()):
        members = {m for c in cards for m in (c["creator"], c["supervisor"], *c["assignees"])}
        members.update(e["actor"] for e in events)
        members.update(e.get("member") for e in events)
        authors = {link["member_id"] for link in links}
        members.update(authors)
        members.update(m["member"] for m in commitments)
        members.update(m.get("reviewer") for m in commitments)
        # The page has already resolved its audience. Look up only the exact
        # member IDs it references, including retired authors of visible history.
        missing = sorted(k for k in members - self.names.keys() if isinstance(k, str) and k)
        if missing:
            self.names.update(self.db.execute("""SELECT id,name FROM org_members
                WHERE id IN (SELECT value FROM json_each(?))""", (store.compact(missing),)))
        self.names.update(org_people.names(self.db, authors - self.names.keys()))
        return {k:self.names[k] for k in sorted(members & self.names.keys()) if k}

    def _projects(self, refs=None):
        if self.projects is None:
            projects = _visible_projects(self.db,self.actor,refs)
            if refs is None:
                self.projects = projects
            return projects
        return self.projects

    def _peer(self, entry, board=None):
        board = board or self.board
        if (not entry or entry["kind"] != "opportunity"
                or entry["state"] not in ("open", "claimed", "closed") and not entry.get("historical")):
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
                    assignees=sorted(workers), updated=max(times), audience=entry["audience"],
                    **({"historical":True} if entry.get("historical") else {}))

    def _stamp(self, card, board=None):
        scope = self._scope
        context = "owner" if self.owner else scope.grant if scope else self.actor
        revision = []
        if card["key"].startswith("peer:"):
            board = board or self.board
            _, key = _parse(card["key"])
            # Two updates can share a timestamp and all the same people.
            # Include the actual task receipts, including a new submission.
            history = board.task_log[key]
            revision = [history[-1]["id"] if history else 0,
                        [(p["id"],p["state"],p["contested"],p["checks"],p["uses"])
                         for p in board.outputs[key]]]
        return dict(card, stamp=digest([context, card, revision]))

    def _selection(self, keys):
        """One exact read can load just the named branches, including all their
        versions, checks and withdrawals. Never cache a partial board as full."""
        if self._board is not None or not self._scope:
            return self.board
        refs = {ref for kind, ref in map(_parse, keys) if kind == "peer"}
        if refs:
            return org_peers.Board(self._scope, opportunities=sorted(refs))

    def card(self, key):
        return self._card(key, self._selection([key]))

    def _card(self, key, board, *, projects=None):
        kind, ref = _parse(key)
        if kind == "peer":
            item = self._peer(board.records.get(ref), board) if board else None
        elif self.owner or kind == "project" and ref in (projects if projects is not None else self._projects({ref})):
            item = org_activity.card(self.db, self.now, key)
        else:
            item = None
        return self._stamp(item, board) if item else None

    def _legacy(self, member, before):
        if self.owner:
            yield from org_activity.cards(self.db, self.now, member, before=before, limit=_PAGE + 1)
        else:
            for ref in self._projects():
                if row := org_activity.card(self.db, self.now, f"project:{ref}"):
                    yield row

    def summaries(self, before, limit, *, public_members=None):
        """A page-local board for the unfiltered owner or public participant list."""
        public = public_members is not None

        def cards(board):
            items = {}
            for key, entry in board.records.items():
                if public and (entry["state"] not in ("open", "claimed") or entry["audience"] != "studio"
                               or board.circles[key] or entry["actor"] not in public_members):
                    continue
                card = self._peer(entry, board)
                if card and not (public and card["closed"]):
                    items[key] = card
            return items

        if not self._scope:
            return None, {}
        if self.owner and self._board is None:
            # Allow room for duplicates or other held items. Fall back once
            # if filtering would otherwise truncate a page or lose its cursor.
            batch = 2 * (limit + 1)
            candidates = list(islice(_candidates(self._scope, before, public=public), batch))
            if not candidates:
                return None, {}
            board = org_peers.Board(self._scope, opportunities=[key for key, _ in candidates])
            items = cards(board)
            # Only count cards inside this page and ahead of every unseen candidate.
            # A hidden revision cannot move its older public task past the cursor.
            boundary = candidates[-1][1]
            visible = ((c["updated"], key if public else c["key"]) for key, c in items.items())
            if len(candidates) < batch or sum(boundary <= k and (not before or k < before) for k in visible) > limit:
                return board, items
        return self.board, cards(self.board)

    def _search(self, member, before, search):
        """Keep current title search bounded to candidate task branches."""
        from .org_agent_library import title_key
        from . import org_shared_work, org_expenses
        query = title_key(search)
        if not query:
            raise ValueError("Choose a task title.")
        if _KEY.fullmatch(query):
            if before:
                raise ValueError("Refresh the task search.")
            card=self.card(query)
            shown=[card] if card and (not member or member in (card["creator"],card["supervisor"],*card["assignees"])) else []
            return dict(now=self.now,member=member,search=search,items=shown,names=self._names(shown),before="")
        shared = org_shared_work.access(self.db)
        pin = digest(["work-title", member, query, org_expenses.objective_id(shared["goal"]), shared["epoch"]])+":"
        if before and (not isinstance(before,str) or not before.startswith(pin) or len(before)==len(pin)):
            raise ValueError("Refresh the task search.")
        cursor = _cursor(before[len(pin):] if before else None)
        limit = _PAGE+1
        items = [self._stamp(c) for c in org_activity.cards(self.db,self.now,member,
                                                           before=cursor,limit=limit,search=query)]
        if self._scope:
            rows = _candidates(self._scope,cursor,public=False,search=query,historical=bool(member))
            while batch := list(islice(rows,2*limit)):
                board = org_peers.Board(self._scope,opportunities=[key for key,_ in batch])
                for entry in board.records.values():
                    card = self._peer(entry,board)
                    if (card and (not cursor or _order(card)<cursor)
                            and (not member or member in (card["creator"],card["supervisor"],*card["assignees"]))
                            and org_activity.title_matches(card,query)):
                        items.append(self._stamp(card,board))
                items = sorted(items,key=_order,reverse=True)[:limit]
                # Candidate timestamps bound each unseen card's actual order.
                if len(items)==limit and _order(items[-1])>=batch[-1][1]:
                    break
        shown=sorted(items,key=_order,reverse=True)[:_PAGE]
        next_cursor=pin+"%s:%s" % _order(shown[-1]) if len(items)>_PAGE else ""
        return dict(now=self.now,member=member,search=search,items=shown,names=self._names(shown),before=next_cursor)

    def page(self, member="", before=None, search=""):
        if member:
            org_activity.member(self.db, member)
        search = store.clean(search,100,"task title",optional=True)
        if search:
            if not self.owner:
                raise ValueError("Choose an authorized task list.")
            return self._search(member,before,search)
        cursor = _cursor(before)
        cards = list(self._legacy(member, cursor))
        if member or not self.owner:
            board = self.board
            if board:
                for entry in board.records.values():
                    if row := self._peer(entry):
                        cards.append(row)
        else:
            board, summaries = self.summaries(cursor, _PAGE)
            cards.extend(summaries.values())
        items = sorted((c for c in cards if (not cursor or _order(c) < cursor) and
                        (not member or member in (c["creator"], c["supervisor"], *c["assignees"]))),
                       key=_order, reverse=True)
        shown = [self._stamp(c, board) for c in items[:_PAGE]]
        next_cursor = "%s:%s" % _order(shown[-1]) if len(items) > _PAGE else ""
        return dict(now=self.now, member=member, items=shown, names=self._names(shown), before=next_cursor)

    def _detail(self, key, before, outputs_before, board):
        kind, ref = _parse(key)
        if kind != "peer":
            return org_activity.detail(self.db, self.now, key, before)
        entry = board.records[ref]
        task = org_peer_tasks.history(board, ref, before)
        outputs = [r for r in reversed(board.outputs[ref])
                   if (r["state"] == "active" or r.get("historical") and r.get("original_state")=="active")
                   and (not outputs_before or r["id"] < outputs_before)]
        artifacts = [{k:r[k] for k in ("id", "actor", "name", "created", "title", "body", "source",
                                       "checks", "uses", "contested", "recommended", "version")}
                     for r in outputs[:8]]
        return dict(summary=entry["body"], expected=entry["expected"],
                    commitments=[summary_commitment(c) for c in task["task"]["commitments"]],
                    events=[dict(e, kind=e["step"]) for e in task["events"]], before=task["before"],
                    outputs=artifacts, outputs_before=artifacts[-1]["id"] if len(outputs) > 8 else 0)

    def detail(self, key, before=0, linked_before=0, outputs_before=0):
        board = self._selection([key])
        card = self._card(key, board)
        if not card:
            raise store.Conflict("The task is no longer available to this account.")
        data = self._detail(key, _number(before), _number(outputs_before), board)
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
        keys = {key for entries in ids.values() for key in entries}
        board = self._selection(keys)
        projects = None if self.owner else self._projects({ref for kind,ref in map(_parse,keys) if kind=="project"})
        for event, keys in ids.items():
            for key in keys:
                if key not in visible:
                    visible[key] = self._card(key, board, projects=projects)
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
        if set(data) <= ({"member", "before", "search"} if self.owner else {"member", "before"}) and isinstance(data.get("member", ""), str):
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
        if (card.get("historical") and data["link"] or card["stamp"] != data["stamp"]):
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
