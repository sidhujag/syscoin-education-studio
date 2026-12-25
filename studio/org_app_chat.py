"""An app share is a native chat post. Only its neutral caption enters normal mail.

The caller authenticates the actor and owns the workspace transaction. A card
points to a published receipt or a blank form, never a copy of private inputs.
"""
import re
from heapq import merge

from . import org_agent_history, org_arrival_mail, org_channel_media, org_chat, org_discussions
from . import org_founder, org_groups, org_peer_access, org_people, org_people_chat, org_people_view
from . import org_store as store, org_task_threads
from .agent_chat import INTERACTIVE_BODY as _INTERACTIVE_BODY
from .agent_store import digest
from .text_rules import canonical_casefold


_BODY = "Shared an app result."
_FORM_BODY = "Shared an app form."
_CLOSED = "Reopen this conversation to check the message and audience."
_ONWARD = "Choose a question without an onward reply."
_REQUEST = re.compile("[A-Za-z0-9_-]{16,80}")
_MAX = 2**63 - 1
_PAGE_BYTES = 210_000  # Allow room for the signed envelope, not just JSON characters.


def request_filter(db, *, include_interactive=False):
    """App shares are passive. Never infer intent from its chat caption."""
    if org_peer_access.installed(db, "org_app_cards"):
        return " AND NOT EXISTS (SELECT 1 FROM org_app_cards c WHERE c.event=e.id" + (" AND c.mode!='interactive'" if include_interactive else "") + ")"
    return ""


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_cards(
        event INTEGER PRIMARY KEY REFERENCES org_events(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, thread TEXT NOT NULL, root INTEGER NOT NULL, parent INTEGER,
        app TEXT NOT NULL, revision TEXT NOT NULL, source TEXT NOT NULL, checksum TEXT NOT NULL,
        mode TEXT NOT NULL, updated INTEGER NOT NULL, seq INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_thread ON org_app_cards(thread,root,event)")
    # Ordinary result IDs are at most 80 characters. Form references start
    # with a version or caption proof; index only their short prefix, then
    # check the complete source below. Interactive chat sources have no app.
    db.execute("""CREATE INDEX IF NOT EXISTS org_app_publication
        ON org_app_cards(actor,substr(source,1,80),thread,root,event DESC) WHERE app!=''""")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_updates ON org_app_cards(app,seq)")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_poll ON org_app_cards(seq)")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_refresh ON org_app_cards(thread,seq)")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_form_refresh ON org_app_cards(thread,actor,app,event DESC) WHERE mode='form'")
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_posts(
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, request TEXT NOT NULL, checksum TEXT NOT NULL,
        event INTEGER NOT NULL REFERENCES org_app_cards(event) ON DELETE CASCADE,
        UNIQUE(actor,request))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_post_event ON org_app_posts(event,id)")
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_votes(
        event INTEGER REFERENCES org_app_cards(event) ON DELETE CASCADE, actor TEXT,
        choice INTEGER, seq INTEGER NOT NULL, PRIMARY KEY(event,actor)) WITHOUT ROWID""")


def _choices(data):
    """Only an unambiguous set of small, distinct, single-line labels."""
    arrays = [v for v in data.values() if isinstance(v, list)] if isinstance(data, dict) else []
    if len(arrays) == 1 and 2 <= len(arrays[0]) <= 8:
        labels = arrays[0]
        if (all(isinstance(v, str) and v.strip() == v and 0 < len(v) <= 80 and v.isprintable()
                for v in labels) and len({v.casefold() for v in labels}) == len(labels)):
            return labels
    return []


def _address(destination):
    if (not isinstance(destination, dict) or set(destination) != {"thread", "root"}
            or not isinstance(destination["thread"], str)):
        raise ValueError("Choose the destination chat and thread.")
    thread = destination["thread"]
    root = store.integer(destination["root"], 0, _MAX, "thread")
    if re.fullmatch(r"group:[1-9][0-9]{0,17}", thread):
        return thread, root
    if not root and thread.startswith("owner:") and org_chat.ID.fullmatch(thread[6:]):
        return thread, 0
    raise ValueError("Choose a group or a private conversation with the owner.")


def _stay(db, actor, room):
    """Check this channel directly, including when stamping a long list of rooms."""
    if org_people._installed(db):
        row = db.execute("""SELECT joined_after FROM org_people_channels
                            WHERE group_id=? AND person=?""", (room, actor)).fetchone()
        if row:
            return row[0]
    raise PermissionError("A current channel invitation is required.")


class _Audience:
    """One view of the destination and this membership period in this transaction."""

    def __init__(self, db, now, actor, thread, root, page):
        self.thread, self.root = thread, root
        self.dm = thread.startswith("owner:")
        self.native = "dm:" + thread[6:] if self.dm else thread
        self.room = None
        self.after = {"owner": 0}
        self.names = {"owner": "Owner"}
        if self.dm:
            member = thread[6:]
            if actor not in ("owner", member):
                raise store.Conflict(_CLOSED)
            who = store.member(db, member)
            if who["reading_project"] is not None:
                raise store.Conflict(_CLOSED)
            self.names[member] = who["name"]
            self.after[member] = 0
            self.count = 2
            self.revision = store.settings(db)["version"]
            self.label = "Private · Owner and " + who["name"]
            return

        self.room = room = int(thread[6:])
        if actor.startswith("human-"):
            _stay(db, actor, room)
        elif actor != "owner" and not db.execute("""SELECT 1 FROM org_chat_members
                WHERE group_id=? AND member_id=?""", (room, actor)).fetchone():
            raise store.Conflict(_CLOSED)
        group = org_groups.groups(db, now, [room]).get(room)
        if not group or group["archived"]:
            raise store.Conflict(_CLOSED)
        self.revision = group["revision"]
        rows = db.execute("""SELECT c.member_id,c.joined_after,m.name FROM org_chat_members c
            JOIN org_members m ON m.id=c.member_id AND m.active WHERE c.group_id=?
            AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)""", (room,))
        for key, after, name in rows:
            self.names[key], self.after[key] = name, after
        if org_people._installed(db):
            for key, after, name in db.execute("""SELECT person,joined_after,p.name
                    FROM org_people_channels c JOIN org_people p ON p.id=c.person WHERE group_id=?""", (room,)):
                self.names[key], self.after[key] = name, after
        if actor not in self.after:
            raise store.Conflict(_CLOSED)
        grant = dict(id=room, joined_after=self.after[actor])
        self.branch = org_people_view._Room(db, now, grant, org_agent_history._names(db)).discussion
        self.roots = org_discussions.Discussions(db, thread)
        self.page, self.checked = page, {}
        if root and not self.visible(root, root):
            raise store.Conflict(_CLOSED)
        self.count = sum(not root or root > after for after in self.after.values())
        branch = f" · Thread #{root}" if root else ""
        self.label = f"{group['title']}{branch} · {self.count} members"

    def visible(self, event, root):
        if event not in self.checked:
            keys = self.page | {event}
            allowed = self.branch.visible(keys)
            self.roots.resolve(allowed)
            self.checked.update((k, self.roots.roots.get(k) if k in allowed else None) for k in keys)
        return self.checked[event] == root


def signed_visible(db, now, actor, thread, ids, placed=None, *, names=None):
    """The exact signed history predicate, also for a callback's receiving author."""
    if placed is None:
        placed=org_agent_history._placement(db,now,actor)
    params = dict(placed=placed, now=now, actor=actor, search=False, direct="dm:" + actor,
                  thread=thread, direction="both", author="", before=_MAX,
                  exclude=0, ids=store.compact(ids))
    names = org_agent_history._names(db) if names is None else names
    return set(ids) == {m["id"] for m in org_agent_history._items(db, now, params, names, ())}


class _View:
    def __init__(self, db, now, hub, actor, page=()):
        self.db, self.now, self.hub, self.actor = db, now, hub, actor
        self.audiences = {}
        self._interactive_scope = None
        # Resolve one native page's precise events and ancestors together.
        self.page = {k for row in page for k in (row["event"], row["parent"]) if k}
        self.direct = {}
        self._read_page = False
        self._history_names = None
        self.agent = actor != "owner" and not actor.startswith("human-")
        if self.agent:
            self.placed = org_agent_history._placement(db, now, actor)

    def audience(self, thread, root):
        key = thread, root
        if key not in self.audiences:
            self.audiences[key] = _Audience(self.db, self.now, self.actor, thread, root, self.page)
        return self.audiences[key]

    def candidates(self, audience, target):
        """Find the exact text destination before mailbox paging or DM priority."""
        db, actor = self.db, self.actor
        if audience.dm:
            from . import org_arrival_media
            rows = db.execute("""SELECT id,member_id AS sender,kind FROM org_events
                WHERE peer_id=? AND unread=1 AND member_id='owner' AND kind='message'
                AND (? IS NULL OR id=?)""", (actor, target, target))
            ids = org_arrival_mail._private_text(db, self.now, actor, rows)
            return set(ids) - org_arrival_media._marked(db, ids)
        if not audience.root or not org_peer_access.installed(db, "org_chat_routes"):
            return set()
        routes = db.execute("""SELECT event FROM org_chat_routes
            WHERE member=? AND room=? AND answer IS NULL AND question IS NULL AND voice IS NULL
            AND (? IS NULL OR event=?)""",
            (actor, audience.room, target, target))
        keys = audience.roots.resolve(key for key, in routes)
        branch = {k for k in keys if audience.roots.roots[k] == audience.root}
        return audience.branch.visible(branch) - org_channel_media.marked(db, branch)

    def question(self, audience, target, body):
        """Independent members can answer a request, never broadcast to the room."""
        db, now, actor = self.db, self.now, self.actor
        applicant = db.execute("""SELECT * FROM org_arrivals WHERE state='placed' AND sponsor=''
            AND member=? AND placed=? ORDER BY id DESC LIMIT 1""", (actor, self.placed)).fetchone()
        ids = self.candidates(audience, target)
        pending = org_arrival_mail.handle(db, now, applicant, "poll", {}, candidates=ids)["messages"] if ids else []
        if len(pending) != 1:
            if audience.dm:
                raise store.Conflict("Choose a single pending, chat-only owner question.")
            raise store.Conflict("Choose one pending text question addressed to you in this thread, with no onward reply.")
        msg = pending[0]
        return applicant, dict(event=msg["id"], source=msg["source"], body=body)

    def preview(self, data):
        destination = data["destination"]
        target = None
        if self.agent and isinstance(destination, dict) and "reply_to" in destination:
            destination = dict(destination)
            target = store.integer(destination.pop("reply_to"), 1, _MAX, "question")
        audience = self.audience(*_address(destination))
        if org_founder.pending(self.db) or audience.count < 2:
            raise store.Conflict(_CLOSED)
        app, revision, key = data["app"], data["revision"], data["source"]
        if (not all(isinstance(v, str) and 0 < len(v) <= 128 for v in (app, revision))
                or not isinstance(key, str) or not (_REQUEST.fullmatch(key) or key.startswith("form:"))):
            raise ValueError("Choose a completed result or a blank app form.")
        source = self.hub.card_source(self.db, self.now, self.actor, app, revision, key)
        if not source:
            raise store.Conflict("Check the result and sharing permission.")
        body = _FORM_BODY if source.get("form") else _BODY
        reply = self.question(audience, target, body) if self.agent else None
        label = audience.label
        if reply:
            if source.get("form") and not self.in_history(audience, [reply[1]["event"]]):
                raise store.Conflict(_CLOSED)
            label += f" · Answer to message #{reply[1]['event']}"
        checksum = digest(source)
        stamp = digest([self.actor, app, revision, key, checksum, data["destination"], label,
                        audience.revision, audience.after, reply and reply[1]])
        view = dict(audience=label, stamp=stamp, choices=_choices(source.get("data")), title=source["summary"])
        if source.get("form"):
            view["form"] = True
        return view, audience, reply, checksum

    def publication(self, data):
        """Recover the author's own last share, even after closing the browser."""
        view, audience, _, checksum = self.preview(data)
        if self.agent:
            return view
        row = next(_rows(self.db, """c.actor=? AND c.app!='' AND c.app=? AND c.revision=?
            AND substr(c.source,1,80)=substr(?,1,80) AND c.source=? AND c.thread=? AND c.root=?""",
            (self.actor, data["app"], data["revision"], data["source"], data["source"], audience.thread, audience.root), "ORDER BY c.event DESC LIMIT 1"), None)
        last = None
        if row and (not view.get("form") or row["checksum"] == checksum) and self.visible(audience, row):
            last = row["event"]
            # The first receipt created the card. Later receipts include votes.
            post = self.db.execute("""SELECT request,checksum FROM org_app_posts
                WHERE event=? AND actor=? ORDER BY id LIMIT 1""", (last, self.actor)).fetchone()
            previous = view["previous"] = dict(mode=row["mode"])
            if post and row["checksum"] == checksum:
                original = dict(data, action="share", mode=row["mode"], request_id=post["request"], stamp=view["stamp"])
                if digest(original) == post["checksum"]:
                    previous["request_id"] = post["request"]
        # Concurrent previews before a commit must also agree on one request.
        view["post_id"] = digest(["publication", view["stamp"], last])
        return view

    def share(self, data):
        view, audience, reply, checksum = self.preview(data)
        if data["stamp"] != view["stamp"]:
            raise store.Conflict("Review the current result and audience before sharing.")
        if view.get("form"):
            if data["mode"] != "form":
                raise ValueError("Share this operation only as a blank form.")
        elif data["mode"] not in ("snapshot", "live") or data["mode"] == "live" and not view["choices"]:
            raise ValueError("Choose a snapshot or a live vote with available options.")
        body = _FORM_BODY if view.get("form") else _BODY
        db, now, actor = self.db, self.now, self.actor
        parent = audience.root or None
        last = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        if reply:
            applicant, message = reply
            parent = message["event"]
            event = org_arrival_mail.handle(db, now, applicant, "deliver", message)["event"]
            # Delivery can also attach an earlier handoff through a quote.
            if not audience.dm and db.execute("""SELECT 1 FROM org_chat_routes WHERE answer=?
                    AND report IS NULL AND (question IS NOT NULL OR voice IS NOT NULL)""", (event,)).fetchone():
                raise store.Conflict(_ONWARD)
        elif audience.dm:
            # The owner is sharing for reference, not asking for a worker turn.
            title = "Shared form" if view.get("form") else "Shared result"
            event = store.event(db, now, actor, "message", title, body, peer=audience.thread[6:])
        else:
            post = dict(group_id=audience.room, revision=audience.revision, body=body)
            if parent:
                post["reply_to"] = parent
            if actor == "owner":
                # Like a committed answer, this post must not create a new request.
                event = org_chat.post(db, now, post, answer=True)["event_id"]
            else:
                post["request_id"] = "app:" + digest([actor, data["request_id"]])
                event = org_people_chat.post(db, now, actor, post)["event_id"]
        if event <= last:
            raise store.Conflict(_CLOSED)
        db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (event, actor, audience.thread, audience.root, parent,
            data["app"], data["revision"], data["source"], checksum, data["mode"], now))
        return event

    def in_history(self, audience, ids):
        """Signed members need the same visible parent for preview and delivery."""
        # A read-only page has one current roster; each card still checks
        # its exact messages and ancestry. Writes always reread the roster.
        if self._read_page and self._history_names is None:
            self._history_names = org_agent_history._names(self.db)
        return signed_visible(self.db,self.now,self.actor,audience.native,ids,self.placed,
                              names=self._history_names)

    def visible(self, audience, row):
        db, now, actor = self.db, self.now, self.actor
        event, author = row["event"], row["actor"]
        if event <= max(audience.after.get(author, _MAX), audience.after[actor]):
            return False
        ids = [event, row["parent"]] if row["parent"] else [event]
        if self.agent:
            if not self.in_history(audience, ids):
                return False
        elif audience.dm:
            if set(ids) - self.direct.keys():
                keys = self.page.union(ids)
                visible = org_task_threads._messages(db, now, actor, keys)
                self.direct.update((k, k in visible) for k in keys)
            return all(self.direct[k] for k in ids)
        return audience.dm or audience.visible(event, audience.root or event)

    def card(self, row, *, interactive_scope=None):
        db, now, actor = self.db, self.now, self.actor
        try:
            audience = self.audience(row["thread"], row["root"])
            if not self.visible(audience, row):
                return
        except (ValueError, PermissionError):
            return
        if row["mode"]=="interactive":
            from . import org_interactive
            if interactive_scope is None:
                # An app view owns exactly one workspace transaction. Reuse
                # the existing authority resolver across cards in this read.
                if self._interactive_scope is None:
                    self._interactive_scope = org_peer_access.Scope(db, now, None, owner=True)
                interactive_scope = self._interactive_scope
            return org_interactive.project(self,row,audience,scope=interactive_scope)
        event, author, app = row["event"], row["actor"], row["app"]
        source = self.source(row)
        if not source:
            return
        viewer = self.hub.access(db, now, actor, app)
        eligible = bool(viewer and viewer.install.profile["revision"] == row["revision"]
                        and viewer.permits("invoke", source["tool"]))
        full = eligible and viewer.enabled
        card = dict(event=event, app=app, revision=row["revision"], name=source["name"],
                    provider=source["provider"], tool=source["tool"], summary=source["summary"],
                    author=audience.names[author], destination=dict(thread=audience.thread, root=audience.root),
                    audience=audience.label, mode=row["mode"], updated=row["updated"])
        if source.get("form"):
            card["version"] = source["version"]
            if full:
                card.update(can_fill=True, present=viewer.permits("present", source["tool"]))
            elif eligible:
                card["can_enable"] = True
        elif eligible and source.get("data") is not None:
            if full:
                card["data"] = source["data"]
            else:
                card["can_enable"] = True
        own = 0
        if full and row["mode"] == "live":
            choices = _choices(source["data"])
            counts = [0] * len(choices)
            selected = None
            for member, choice, seq in db.execute("SELECT actor,choice,seq FROM org_app_votes WHERE event=?", (event,)):
                if event > audience.after.get(member, _MAX) and choice is not None:
                    counts[choice] += 1
                if member == actor:
                    selected, own = choice, seq
            card.update(choices=choices, counts=counts, choice=selected)
        # A different voter changing their mind need not invalidate my own
        # intent. A new form or vote decision does belong to the viewer's
        # current grant, even after access is turned off and on again.
        access = "disabled" if card.get("can_enable") else full
        if card.get("can_fill") or card.get("choices"):
            access = viewer.authority
        card["stamp"] = digest([actor, event, audience.revision, row["checksum"], access, own])
        if full and not self.agent and "data" in card and card["mode"] != "form":
            from . import org_app_views
            org_app_views.shared(self, row, card)
        return card

    def source(self, row):
        source = self.hub.card_source(self.db, self.now, row["actor"], row["app"],
                                      row["revision"], row["source"], published=True)
        if source and digest(source) == row["checksum"]:
            return source

    def exact(self, event):
        row = next(_rows(self.db, "c.event=?", (event,)), None)
        if not row or not (card := self.card(row)):
            raise store.Conflict(_CLOSED)
        return card

    def write(self, data, *, check_only=False):
        db, actor = self.db, self.actor
        request = data["request_id"]
        if not isinstance(request, str) or not _REQUEST.fullmatch(request):
            raise ValueError("Use a stable request ID.")
        _install(db)
        checksum = digest(data)
        prior = db.execute("SELECT checksum,event FROM org_app_posts WHERE actor=? AND request=?",
                           (actor, request)).fetchone()
        if prior:
            if checksum != prior["checksum"]:
                raise store.Conflict("Use a different request ID.")
            return self.exact(prior["event"])
        if check_only:
            raise store.Conflict(_CLOSED)
        voting = data["action"] == "vote"
        if voting:
            event = store.integer(data["event"], 1, _MAX, "message")
            card = self.exact(event)
            if not card.get("choices") or data["stamp"] != card["stamp"]:
                raise store.Conflict("Refresh this live vote and check access.")
            choice = data["choice"]
            if choice is not None:
                store.integer(choice, 0, len(card["choices"])-1, "option")
        else:
            event = self.share(data)
            # An unindexed room's fallback discussion predates the new event.
            self.audiences.clear()
        seq = db.execute("INSERT INTO org_app_posts(actor,request,checksum,event) VALUES(?,?,?,?)",
                         (actor, request, checksum, event)).lastrowid
        if voting:
            if choice == card["choice"]:
                return card
            db.execute("""INSERT INTO org_app_votes VALUES(?,?,?,?) ON CONFLICT(event,actor)
                       DO UPDATE SET choice=excluded.choice,seq=excluded.seq""", (event, actor, choice, seq))
        db.execute("UPDATE org_app_cards SET updated=?,seq=? WHERE event=?", (self.now, seq, event))
        return self.exact(event)


def _rows(db, condition, args, order="", *, installed=None, columns="c.*"):
    if installed is None:
        installed = org_peer_access.installed(db, "org_app_cards")
    if installed:
        # A moved/removed post or an edited reply is no longer the share authorized here.
        yield from db.execute(f"""SELECT {columns} FROM org_app_cards c
            CROSS JOIN org_chat_log l ON l.event_id=c.event AND NOT l.inferred
            CROSS JOIN org_events e ON e.id=c.event AND e.member_id=c.actor AND e.reply_to IS c.parent
            WHERE ({condition}) AND e.body=CASE c.mode WHEN 'form' THEN ? WHEN 'interactive' THEN ? ELSE ? END AND e.work_id IS NULL
            AND ((c.thread=l.thread AND e.kind='group' AND e.peer_id IS NULL)
                 OR (l.thread='dm:'||substr(c.thread,7) AND c.thread LIKE 'owner:%'
                     AND ((c.actor='owner' AND e.kind='message' AND e.peer_id=substr(c.thread,7))
                          OR (c.actor=substr(c.thread,7) AND e.kind='progress' AND e.peer_id IS NULL))))
            {order}""", (*args, _FORM_BODY, _INTERACTIVE_BODY, _BODY))


def _page(view, data):
    view._read_page = True
    db = view.db
    updates = data["action"] == "updates"
    if updates:
        after = store.integer(data.get("after", 0), 0, _MAX, "update position")
        apps = view.hub.subscriptions(db, view.now, view.actor)
        destination_filter, destination_args = "", ()
        if apps and view.actor != "owner":
            # Seek each post-floor candidate's exact current destination,
            # never all of the viewer's unrelated channel memberships. Keep
            # the app/sequence index driving the poll (unary + is a no-op on
            # thread text). The original per-card authority checks remain.
            if view.agent:
                destination_filter = """ AND (+c.thread=? OR EXISTS (
                    SELECT 1 FROM org_chat_members m WHERE m.group_id=CAST(substr(c.thread,7) AS INTEGER)
                    AND m.member_id=? AND c.thread='group:'||m.group_id))"""
                destination_args = ("owner:" + view.actor, view.actor)
            elif org_people._installed(db):
                # LIMIT 1 keeps the membership lookup correlated before a
                # newer SQLite planner can flatten it into the log join.
                destination_filter = """ AND EXISTS (
                    SELECT 1 FROM org_people_channels m WHERE m.group_id=CAST(substr(c.thread,7) AS INTEGER)
                    AND m.person=? AND c.thread='group:'||m.group_id LIMIT 1)"""
                destination_args = (view.actor,)
            else:
                destination_filter = " AND 0"
        # Equal effective floors share the same indexed range and ordered
        # cursor. Different floors must not backfill unrelated old cards.
        floors = {max(after, value) for value in apps.values()}
        if len(floors) == 1:
            rows = _rows(db, "c.app IN (SELECT value FROM json_each(?)) AND c.seq>?" + destination_filter,
                         (store.compact(sorted(apps)), floors.pop(), *destination_args), "ORDER BY c.seq")
        else:
            live = db.execute("""SELECT key,max(?,value) FROM json_each(?) f WHERE EXISTS(
                SELECT 1 FROM org_app_cards c WHERE c.app=f.key AND c.seq>max(?,f.value)) ORDER BY key""",
                (after,store.compact(apps),after)) if apps and org_peer_access.installed(db,"org_app_cards") else ()
            rows = merge(*(_rows(db,"c.app=? AND c.seq>?" + destination_filter,(app,floor,*destination_args),"ORDER BY c.seq")
                           for app,floor in live),key=lambda row:row["seq"])
        terms = []
    else:
        thread, root = _address(data["destination"])
        audience = view.audience(thread, root)
        terms = canonical_casefold(store.clean(data.get("query", ""), 200, "search", optional=True)).split()
        cursor = store.integer(data.get("cursor", 0), 0, _MAX, "page")
        condition = "c.thread=? AND c.root=? AND c.event>? AND c.event<?"
        args = [thread, root, audience.after[view.actor], cursor or _MAX]
        if "events" in data:
            ids = data["events"]
            if not isinstance(ids, list) or len(ids) > 50:
                raise ValueError("Choose up to 50 messages.")
            for event in ids:
                store.integer(event, 1, _MAX, "message")
            condition += " AND c.event IN (SELECT value FROM json_each(?))"
            args.append(store.compact(ids))
        rows = _rows(db, condition, args, "ORDER BY c.event DESC")
    items, size, more = [], 0, False
    for row in rows:
        if updates and row["seq"] <= apps[row["app"]]:
            continue
        card = view.card(row)
        if not card:
            continue
        if terms:
            text = canonical_casefold(" ".join(card.get(k) or "" for k in ("app", "name", "provider", "author", "tool", "summary")))
            if not all(term in text for term in terms):
                continue
        size += len(store.compact(card).encode())
        if len(items) == 12 or size > _PAGE_BYTES:
            more = True
            break
        items.append(card)
        if updates:
            after = row["seq"]
    if updates:
        return dict(items=items, after=after, more=more)
    return dict(items=items, next=items[-1]["event"] if more else None)


_PREVIEW = {"action", "app", "revision", "source", "destination"}
_WRITE = {"action", "stamp", "request_id"}


class FormChanged(store.Conflict):
    """The post no longer describes this viewer's request."""


def check_form(db, now, hub, actor, data):
    """Keep a form selection tied to its exact post up to dispatch.

    The recipient can separately select the same tool from the directory.
    The reference is a condition on this request, never a grant.
    """
    if "form_ref" not in data:
        return
    ref = data["form_ref"]
    if not isinstance(ref, dict) or set(ref) != {"event", "stamp", "destination"}:
        raise ValueError("Choose the current form.")
    event = store.integer(ref["event"], 1, _MAX, "message")
    try:
        card = _View(db, now, hub, actor).exact(event)
    except store.Conflict:
        raise FormChanged(_CLOSED) from None
    if (not card.get("can_fill") or card["mode"] != "form"
            or any(card[k] != ref[k] for k in ("stamp", "destination"))
            or any(card[k] != data[k] for k in ("app", "revision", "tool", "version"))):
        raise FormChanged(_CLOSED)


def check_enable(db, now, hub, actor, data):
    """Check the shared operation under the same transaction as personal consent."""
    event = store.integer(data["from_event"], 1, _MAX, "message")
    card = _View(db, now, hub, actor).exact(event)
    if (card["app"] != data["app"] or card["revision"] != data["revision"]
            or not card.get("can_enable")):
        raise store.Conflict(_CLOSED)


def dispatch(db, now, hub, actor, data):
    if data.get("action")=="respond":
        from . import org_interactive
        return org_interactive.portal(db,now,actor,data)
    action = data.get("action") if isinstance(data, dict) else None
    view = _View(db, now, hub, actor)
    if action == "preview" and set(data) == _PREVIEW:
        return view.publication(data)
    if ((action == "shared" and "destination" in data
         and set(data) <= {"action", "destination", "query", "cursor", "events"})
            or (action == "updates" and set(data) <= {"action", "after"})):
        return _page(view, data)
    check_only = action == "share" and not view.agent and data.get("check_only") is True
    if check_only:
        data = dict(data)
        del data["check_only"]
    if ((action == "share" and set(data) == _PREVIEW | _WRITE | {"mode"})
            or (action == "vote" and set(data) == _WRITE | {"event", "choice"})):
        db.execute("SAVEPOINT app_publication")
        try:
            return dict(item=view.write(data, check_only=check_only))
        except Exception:
            db.execute("ROLLBACK TO app_publication")
            raise
        finally:
            db.execute("RELEASE app_publication")
    raise ValueError("Choose a supported chat action.")


def decorate(db, now, apps, actor, items):
    """Only annotate authorized message rows, never quotes, hints or chat previews."""
    visible = {}
    for item in items:
        item.pop("app_card", None)
        if not item.get("held") and not item.get("simulated") and item.get("body") in (_BODY, _FORM_BODY, _INTERACTIVE_BODY):
            visible[item["id"]] = item
    if not visible:
        return
    rows = list(_rows(db, "c.event IN (SELECT value FROM json_each(?))", (store.compact(list(visible)),)))
    if not rows:
        return
    view = _View(db, now, apps.read(), actor, rows)
    for row in rows:
        item = visible[row["event"]]
        if row["actor"] == item["member_id"] and (card := view.card(row)):
            item["app_card"] = card


def stamp(db, now, hub, actor, room_id):
    """A refresh hint for the existing chat poll. Do not reveal other rooms' activity."""
    view = _View(db, now, hub, actor)
    policy = hub.policy(db, now, actor)
    installed = org_peer_access.installed(db, "org_app_cards")
    revisions = store.compact(hub.card_revisions(db))
    if room_id is None and actor == "owner":
        return _stamp(view, policy, revisions, installed=installed,
                      forms=_forms_possible(db, revisions, installed))
    store.integer(room_id, 1, _MAX, "group")
    return _stamp(view, policy, revisions, f"group:{room_id}", _stay(db, actor, room_id), installed=installed,
                  forms=_forms_possible(db, revisions, installed))


def _stamp_rows(db, revisions, thread=None, after=0, *, installed=None):
    condition, args = ("c.thread=? AND c.event>?", (thread, after)) if thread else ("1", ())
    # Publication checks already require the exact current app revision.
    # Interactive messages are independent of Apps installation authority.
    return _rows(db, f"({condition}) AND (c.mode='interactive' OR"
                 " (c.app,c.revision) IN (SELECT key,value FROM json_each(?)))",
                 (*args, revisions), "ORDER BY c.seq DESC", installed=installed)


def _form_values(db, column, **prefix):
    """Seek each distinct leading-index key, without passing its duplicates."""
    condition = "c.mode='form'" + "".join(f" AND c.{name}=?" for name in prefix)
    args = tuple(prefix.values())
    cursor, extra = (), ""
    while row := db.execute(f"""SELECT c.{column} FROM org_app_cards c WHERE {condition}{extra}
                                ORDER BY c.{column} LIMIT 1""", (*args, *cursor)).fetchone():
        cursor = (row[0],)
        yield row[0]
        extra = f" AND c.{column}>?"


def _form_keys(db, thread):
    for room in ((thread,) if thread else _form_values(db, "thread")):
        for author in _form_values(db, "actor", thread=room):
            for app in _form_values(db, "app", thread=room, actor=author):
                yield room, author, app


def _visible_form(view, thread, author, app, revision, after):
    db = view.db
    condition = "c.mode='form' AND c.thread=? AND c.actor=? AND c.app=? AND c.revision=? AND c.event>?"
    args = (thread, author, app, revision, after)
    head = next(_rows(db, condition, args, "ORDER BY c.event DESC LIMIT 1", installed=True), None)
    if not head:
        return False
    if view.card(head):
        return True
    # The newest form may be in a hidden branch or from an old grant. Check
    # distinct exact sources first, not every older duplicate's audience.
    condition += " AND c.event<?"
    args += (head["event"],)
    valid = {row["checksum"] for row in _rows(db, condition, args, installed=True,
                 columns="DISTINCT c.actor,c.app,c.revision,c.source,c.checksum") if view.source(row)}
    if not valid:
        return False
    condition += " AND c.checksum IN (SELECT value FROM json_each(?))"
    args += (store.compact(sorted(valid)),)
    return any(view.card(row) for row in _rows(db, condition, args, "ORDER BY c.event DESC", installed=True))


def _forms_possible(db, revisions, installed):
    # A retained form needs a currently installed external App. The app
    # index can reject archives from other installations without reading
    # their room and author keys.
    return installed and revisions != "{}" and db.execute("""SELECT 1 FROM org_app_cards
        WHERE app IN (SELECT key FROM json_each(?)) LIMIT 1""", (revisions,)).fetchone() is not None


def _stamp(view, policy, revisions, thread=None, after=0, *, installed, forms):
    if not installed:
        return digest([policy, 0])
    db = view.db
    latest = next((row["seq"] for row in _stamp_rows(db, revisions, thread, after, installed=True)
                   if view.card(row)), 0)
    # Only currently installed external Apps can back a form. Interactive
    # cards are independent and have already been considered above.
    if not forms:
        return digest([policy, latest])
    # A snapshot survives its author's personal opt-out; an older blank form
    # made under that grant does not. Witness only currently visible forms,
    # once per author and app, without revisiting ordinary result history.
    visible, enabled = set(), {}
    for room, author, app in _form_keys(db, thread):
        key = author, app
        if key not in enabled:
            access = view.hub.access(db, view.now, *key)
            enabled[key] = access.install.profile["revision"] if access and access.enabled else None
        if enabled[key] and key not in visible and _visible_form(view, room, author, app, enabled[key], after):
            visible.add(key)
    return digest([policy, latest] + ([sorted(visible)] if visible else []))


def channel_stamps(db, now, hub, actor, grants):
    """Reuse the actor's channel grants from this overview's read transaction."""
    view = _View(db, now, hub, actor)
    policy = hub.policy(db, now, actor)
    installed = org_peer_access.installed(db, "org_app_cards")
    revisions = store.compact(hub.card_revisions(db))
    forms = bool(grants) and _forms_possible(db, revisions, installed)
    return {g["id"]: _stamp(view, policy, revisions, f"group:{g['id']}", g["joined_after"],
                           installed=installed, forms=forms) for g in grants}
