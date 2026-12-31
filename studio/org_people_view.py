"""Participant reads. Resolve the current grant and all displayed sources together."""
import json
import re
from functools import cached_property
from itertools import islice

from . import org_chat, org_discussions, org_founder, org_peer_access, org_people, org_roster
from . import org_portraits, org_shared_work, org_store as store, org_worklog


_DENIED = "A current channel invitation is required."
_MAX_ID = 10**18 - 1
_TASK_PAGE = 40


def _members(db, ids=None):
    if ids is not None and not ids or org_founder.pending(db):
        return {}
    selected = "" if ids is None else " AND m.id=ANY(%s::text[])"
    return {row["id"]:dict(row) for row in db.execute(f"""SELECT id,name,role FROM {org_roster.active_source(db,"m")}
        WHERE active=1 AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id){selected}
        ORDER BY m.ordinal""", () if ids is None else (sorted(ids),))}


def _names(members):
    return {"owner":"Owner",**{key:row["name"] for key,row in members.items()}}


def former_names(db, ids):
    """Display names for retained messages only. These authors cannot act."""
    if not ids:
        return {}
    return dict(db.execute("""SELECT id,name FROM org_members m WHERE id=ANY(%s::text[])
        AND active=0 AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""", (sorted(ids),)))


def _visible(db, now, ids, rooms, names, *, committed=False, resolve_members=False):
    """Recheck the original events, even when using the index to find candidates."""
    if not ids:
        return {}
    time_guard="e.created_at>=1" if committed else "e.created_at BETWEEN 1 AND %s"
    arguments=(list(ids),) if committed else (list(ids),now)
    rows = list(db.execute("""SELECT e.id,e.member_id,l.thread,e.created_at FROM org_events e
        JOIN org_chat_log l ON l.event_id=e.id
        WHERE e.id = ANY(%s::bigint[]) AND l.inferred=0 AND e.kind='group' AND e.work_id IS NULL AND e.peer_id IS NULL
          AND """+time_guard+"""
          AND NOT EXISTS(SELECT 1 FROM org_simulated_events WHERE id=e.id)"""+org_chat.replay_filter(),
        arguments))
    rows = [r for r in rows if r["thread"] in rooms and r["id"] > rooms[r["thread"]].after]
    missing = {r["member_id"] for r in rows}-names.keys()
    names.update(org_people.names(db, missing))
    if resolve_members:
        names.update({key:row["name"] for key,row in _members(db,missing-names.keys()).items()})
    # Only an agent reading its history can retain a retired member's byline.
    # Participant views and fresh replies still require an available author.
    archived = {r["member_id"] for r in rows if rooms[r["thread"]].retain_authors}
    names.update(former_names(db, archived - names.keys()))
    return {key:at for key,author,thread,at in rows if author in names}


def _heads(db, now, rooms, names):
    """Verify standalone latest posts together. Replies still need their whole ancestry."""
    if len(rooms)<2:
        return {}
    heads, check = {}, {}
    # One dirty room does not invalidate the clean heads of other stays.
    # Its existing per-room reader will resolve the original posts instead.
    for thread,last,root in db.execute("""SELECT i.value,r.last,p.root FROM jsonb_array_elements_text(%s::jsonb) i
            LEFT JOIN org_discussion_rooms r ON r.thread=i.value
            LEFT JOIN org_discussion_posts p ON p.event=r.last AND p.thread=r.thread
            WHERE r.dirty IS DISTINCT FROM 1""",
            (store.compact(list(rooms)),)):
        if not last or last<=rooms[thread].after:
            heads[thread] = (0,0)
        elif root==last:
            check[thread] = last
    visible = _visible(db,now,check.values(),rooms,names)
    heads.update({thread:(key,visible[key]) for thread,key in check.items() if key in visible})
    return heads


class _Room:
    """A single stay. Never page an owner's view and try to redact it afterward."""

    def __init__(self, db, now, grant, names, *, committed=False, retain_authors=False, resolve_members=False):
        self.db, self.now, self.grant, self.names = db, now, grant, names
        self.retain_authors = retain_authors
        self.resolve_members = resolve_members
        self.committed=committed
        self.thread = "group:"+str(grant["id"])
        self.after = grant["joined_after"]

    @cached_property
    def discussion(self):
        return org_discussions.Discussions(self.db,self.thread,after=self.after,exclude=self._exclude)

    def _exclude(self, ids):
        # Excluded parents also exclude every descendant from counts and pages.
        visible = _visible(self.db,self.now,ids,{self.thread:self},self.names,committed=self.committed,
                           resolve_members=self.resolve_members)
        return set(ids)-visible.keys()

    def recent(self, before=None, *, latest=False):
        # Skip entire pre-join branches by their indexed root, then verify
        # the current authority of the remaining candidates and parents.
        source = "org_chat_log l"
        if self.discussion.fast:
            source += " JOIN org_discussion_posts p ON p.event=l.event_id AND p.root>%(after)s"
        cursor = before or 2**63-1
        batch = 1 if latest else org_chat.PAGE+1
        select = self.discussion.visible if latest else self.discussion.resolve
        while True:
            keys = [r[0] for r in self.db.execute(f"""SELECT l.event_id FROM {source}
                WHERE l.thread=%(thread)s AND l.event_id>%(after)s AND l.event_id<%(before)s
                ORDER BY l.event_id DESC LIMIT %(size)s""",
                dict(thread=self.thread,after=self.after,before=cursor,size=batch))]
            if not keys:
                return
            visible = select(keys)
            yield from (key for key in keys if key in visible)
            if len(keys)<batch:
                return
            cursor = keys[-1]
            batch = org_chat.PAGE+1

    def summary(self, heads):
        if self.thread in heads:
            key,at = heads[self.thread]
        else:
            key = next(self.recent(latest=True),0)
            at = self.db.execute("SELECT created_at FROM org_events WHERE id=%s",(key,)).fetchone()[0] if key else 0
        return dict(id=self.grant["id"],title=self.grant["title"],revision=self.grant["revision"],
                    latest=key,updated_at=at)

    def page(self, before, root):
        if root is None:
            keys = list(islice(self.recent(before),org_chat.PAGE+1))
        else:
            root, encoded = self.discussion.page(root,before,org_chat.PAGE)
            keys = json.loads(encoded)[1:]
        more = len(keys)>org_chat.PAGE
        keys = keys[:org_chat.PAGE]
        rows = {r["id"]:dict(r) for r in self.db.execute("""SELECT id,member_id,created_at,kind,body,reply_to
            FROM org_events WHERE id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
            (store.compact(([root] if root else [])+keys),))}
        authors = {item["member_id"] for item in rows.values()}
        previews = self.discussion.attach(list(rows.values()))
        parents = {item["reply_to"] for item in rows.values() if item["reply_to"]}
        quotes = org_chat._quotes(self.db,self.thread,parents | previews)
        for key in previews:
            self.discussion.info[key]["body"] = quotes[key]["body"][:150]
        for item in rows.values():
            if parent := item.pop("reply_to"):
                item["reply"] = quotes[parent]
                authors.add(quotes[parent]["member_id"])
            if discussion := item.get("discussion"):
                authors.add(discussion["member_id"])
                authors.update(discussion["participants"])
        result = dict(thread=self.thread,items=[rows[key] for key in reversed(keys)],
                      before=keys[-1] if more else None,
                      names={author:self.names[author] for author in sorted(authors)})
        if root:
            result["root"] = rows[root]
        return result


def _tasks(db, now, rooms, members, before):
    if before is not None:
        if not isinstance(before,str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,17}):[1-9][0-9]{0,17}",before):
            raise ValueError("Choose a valid task page.")
        before = tuple(map(int,before.split(":")))
    if not org_shared_work.access(db)["enabled"]:
        return [],None
    view = org_worklog.View(db,now,"owner")
    _,summaries = view.summaries(before,_TASK_PAGE,public_members=members)
    cards = []
    for key,card in summaries.items():
        # Updates share a one-second clock. The numeric task ID breaks ties
        # even if the previous page's last task has since been closed.
        order = card["updated"],key
        if before is None or order<before:
            cards.append((order,card))
    cards.sort(key=lambda row:row[0],reverse=True)
    tasks = [dict(key=card["key"],title=card["title"],updated=card["updated"],
                  state=card["state"],workers=[m for m in card["assignees"] if m in members],links=[])
             for _,card in cards[:_TASK_PAGE]]
    cursor = None
    if len(cards)>_TASK_PAGE:
        at,key = cards[_TASK_PAGE-1][0]
        cursor = f"{at}:{key}"
    if tasks and rooms and org_peer_access.installed(db,"org_task_threads"):
        # Seek the newest explicit links in (task,event) order. Never resolve
        # their text, an owner DM or the history of an uninvited room.
        allowed = store.compact([dict(thread=thread,floor=room.after) for thread,room in rooms.items()])
        # No link at or before the earliest current stay can be visible.
        # Rooms with later stays also retain their own exact cutoff.
        floor = min(room.after for room in rooms.values())
        seek = """SELECT thread,event FROM org_task_threads
                    WHERE task={} AND event>%s AND EXISTS (
                        SELECT 1 FROM jsonb_to_recordset(%s::jsonb) AS room(thread text,floor bigint)
                        WHERE room.thread=org_task_threads.thread AND org_task_threads.event>room.floor)"""
        # Batch the first bounded index seek for every displayed task. Only
        # tasks still missing visible links need another individual seek.
        initial = {task["key"]: [] for task in tasks}
        for key,thread,event in db.execute(f"""SELECT k.value,l.thread,l.event
                FROM jsonb_array_elements_text(%s::jsonb) k CROSS JOIN LATERAL (
                    {seek.format("k.value")} ORDER BY event DESC LIMIT 3) l
                ORDER BY k.value,l.event DESC""", (store.compact(list(initial)),floor,allowed)):
            initial[key].append((thread,event))
        def visible_links(candidates):
            groups={}
            for thread,event in candidates:
                if event>rooms[thread].after:
                    groups.setdefault(thread,[]).append(event)
            return {thread:rooms[thread].discussion.visible(events) for thread,events in groups.items()}
        # The first selected links share each exact room stay and read snapshot.
        first_visible=(visible_links(pair for candidates in initial.values() for pair in candidates)
                       if db.repeatable_snapshot else None)
        for task in tasks:
            # Check a bounded page of candidate IDs together, not every
            # ancestor of every link in its own database round trip.
            before_event=None
            size=3
            candidates=initial[task["key"]]
            while len(task["links"])<3:
                if before_event is not None:
                    candidates=list(db.execute(seek.format("%s")+" AND event<%s ORDER BY event DESC LIMIT %s",
                        (task["key"],floor,allowed,before_event,size)))
                if not candidates:
                    break
                visible=(first_visible if before_event is None and first_visible is not None
                         else visible_links(candidates))
                for thread,event in candidates:
                    if event in visible.get(thread,()):
                        task["links"].append(dict(thread=thread,id=event))
                        if len(task["links"])==3:
                            break
                if len(candidates)<size:
                    break
                before_event=candidates[-1][1]
                size=min(size*2,16)
    return tasks,cursor


def overview(db, now, actor, *, before=None, apps=None):
    grants = org_people.channels(db,actor)
    name = org_people.names(db,[actor]).get(actor) if grants else None
    if not name:
        raise PermissionError(_DENIED)
    members = _members(db)
    names = _names(members)
    rooms = {"group:"+str(g["id"]):_Room(db,now,g,names) for g in grants}
    heads = _heads(db,now,rooms,names)
    channels = [room.summary(heads) for room in rooms.values()]
    channels.sort(key=lambda c:(c["latest"],c["id"]),reverse=True)
    tasks,cursor = _tasks(db,now,rooms,members,before)
    org_portraits.members(db, members.values())
    org_portraits.revisions(db, channels)
    if apps:
        from . import org_app_chat, org_interactive
        if getattr(apps, "path", True) or org_interactive.available(db):
            stamps = org_app_chat.channel_stamps(db, now, apps.read(), actor, grants)
            for channel in channels:
                channel["app_revision"] = stamps[channel["id"]]
    result = dict(id=actor,name=name,channels=channels,members=list(members.values()),tasks=tasks,
                  portrait=org_portraits.current(db,actor),owner_portrait=org_portraits.current(db,"owner"))
    if cursor:
        result["before"] = cursor
    return result


def _channel(db, actor, group_id):
    store.integer(group_id,1,_MAX_ID,"group")
    grant = next(iter(org_people.channels(db,actor,room=group_id)),None)
    if not grant:
        raise PermissionError(_DENIED)
    return grant


def verify_reply(db, now, actor, group_id, event):
    grant = _channel(db,actor,group_id)
    store.integer(event,1,_MAX_ID,"message")
    room = _Room(db,now,grant,_names({}),resolve_members=True)
    if event not in room.discussion.visible([event]):
        raise store.Conflict("Reopen the conversation to choose an available message.")
    return event


def conversation(db, now, actor, group_id, *, before=None, root=None):
    grant = _channel(db,actor,group_id)
    for value in (before,root):
        if value is not None:
            store.integer(value,1,_MAX_ID,"message")
    agents = [row[0] for row in db.execute("""SELECT member_id FROM org_chat_members
              WHERE group_id=%s ORDER BY ordinal""",(group_id,))]
    members = _members(db,agents)
    room = _Room(db,now,grant,_names(members),resolve_members=True)
    result = room.page(before,root)
    agents = [key for key in agents if key in members]
    result["group"] = dict(id=group_id,title=grant["title"],revision=grant["revision"],
                           members=agents,people=org_portraits.people(db,group_id))
    return result
