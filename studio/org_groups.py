"""Conversation housekeeping, independent of memberships, delivery and work.

Agreement concerns a particular audience and last post. Membership changes
never implicitly restore an archive. Native channels need an explicit restore;
existing inbox-shelf groups may also reopen on a new post or authorized reply.
"""

from hashlib import sha256

from . import org_chat, org_chat_cleanup, org_dispatch, org_group_sources, org_replies, org_review_links, org_store as store

STALE_AFTER = 3600
OWNER_ACTIONS = ("archive_group", "restore_group", "conclude_group", "archive_quiet")
AGENT_ACTIONS = ("conclude_group", "archive_group", "check_group")


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_group_actions'").fetchone()


def _record(db, now, group, actor, action, target="", request=0):
    # Install on first write, including for existing hosted workspaces.
    db.execute("""CREATE TABLE IF NOT EXISTS org_group_actions(
        id INTEGER PRIMARY KEY, room INTEGER NOT NULL REFERENCES org_chat_groups(id),
        revision INTEGER NOT NULL, after_event INTEGER NOT NULL, created_at INTEGER NOT NULL,
        actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, request INTEGER NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_group_history
        ON org_group_actions(room,revision,after_event)""")
    db.execute("""INSERT INTO org_group_actions
        (room,revision,after_event,created_at,actor,action,target,request)
        VALUES(?,?,?,?,?,?,?,?)""",
        (group["id"], group["revision"], group["last"], now, actor, action, target, request))


def markers(db, room, first, before):
    if not _installed(db):
        return []
    rows = db.execute("""SELECT revision,after_event,created_at,actor,action,target
        FROM org_group_actions WHERE room=? AND after_event>=? AND after_event<?
        AND action IN ('concluded','checked') ORDER BY id DESC LIMIT 100""",
        (room, first, before or 2**63-1))
    return [dict(row, members=[row["target"]] if row["target"] else []) for row in rows][::-1]


def _digest(*facts):
    return sha256(store.compact(facts).encode()).hexdigest()[:32]


def _state(g, now, enabled, paused, *, native=False):
    """Keep the oldest request visible through later posts and history paging."""
    pending = g["pending"]
    seats = set(g["members"])
    people = g.get("has_people", False)
    inviting = (not seats and not people and g["creator"] == "owner" and g["revision"] == 1
                and not g["count"] and not g["archived"])
    # Participants have no administrative vote. Only an explicit owner
    # archive can close a room that would revoke an active invitation.
    voters = set() if people else seats | ({"owner"} if g["owner"] else set())
    agreed = 0 if g["last_held"] else len(voters & g["votes"])
    blocked = bool(g["held"] or g["last_held"] or pending)
    concluded = not (people or inviting) and (not seats or (g["closed"] and not blocked))
    since = min((p["at"] for p in pending.values()), default=g["created_at"])
    lone = g["count"] == 1 and not people
    stale = bool(not concluded and (pending or lone) and now - since >= STALE_AFTER)
    waiting = sorted(pending)
    restore_required = native and g["archived"]
    if restore_required:
        reason = "Restore the channel before sending a new message."
    elif inviting:
        reason = "Ready to invite people or add agents."
    elif not seats and not people:
        reason = "Everyone left. Add a member to reopen the discussion."
    elif g["held"] or g["last_held"]:
        reason = "A source is on hold for review."
    elif concluded:
        reason = "Everyone agreed the discussion is finished."
    elif pending:
        if not enabled:
            reason = "Team work is stopped."
        elif g.get("reply_holds"):
            reason = ""  # The owner's chat names the paused responders separately.
        elif paused.intersection(waiting):
            reason = "A reply is on hold. Check the pending turn in Settings."
        elif any(p["returning"] for p in pending.values()):
            reason = "A reply still needs to get back to the requester."
        elif any(p["followup"] for p in pending.values()):
            reason = "A follow-up is still pending."
        else:
            reason = "No reply has arrived yet."
    elif stale:
        reason = "Only the opening post. No reply is assigned."
    else:
        reason = ""
    # The owner's preview also covers concurrent votes, checks and restore.
    checkpoint = _digest(g["id"], g["revision"], g["last"], sorted(seats), g["serial"],
                         g["held"] or g["last_held"], sorted((k, v["event"]) for k,v in pending.items()))
    return dict(archived=g["archived"], stale=stale, concluded=concluded,
                checkpoint=checkpoint, reason=reason, waiting=waiting, since=since,
                restore_required=restore_required,
                agreed=agreed, total=len(voters), can_archive=not g["held"],
                can_agree=bool("owner" in voters and "owner" not in g["votes"] and g["last"]
                               and not blocked and not concluded))


def groups(db, now, ids=None, *, owner_chat=False):
    """Read current facts in batches. No background sweep or extra model call."""
    from . import org_discussions, org_people
    if ids is not None:
        ids = list(ids)
    keys = None if ids is None else store.compact(ids)
    where = " WHERE " + ("1" if ids is None else "g.id IN (SELECT value FROM json_each(:keys))")
    where += org_chat_cleanup.exclude_closed(db, "g.id")
    args = {"keys": keys}
    thread = "group:"+str(ids[0]) if ids and len(ids)==1 else None
    if org_discussions.indexed(db, thread):
        totals = """SELECT g.id,g.creator,g.revision,g.title,
               coalesce(d.n,0) AS count, coalesce(d.last,0) AS last,
               coalesce(d.stamp,g.created_at) AS created_at, coalesce(d.owner,0) AS owner
             FROM org_chat_groups g LEFT JOIN org_discussion_rooms d ON d.thread='group:'||g.id""" + where
    else:
        totals = """SELECT g.id,g.creator,g.revision,g.title,
               count(l.event_id) AS count, coalesce(max(l.event_id),0) AS last,
               coalesce(max(e.created_at),g.created_at) AS created_at,
               coalesce(max(e.member_id='owner'),0) AS owner
             FROM org_chat_groups g LEFT JOIN org_chat_log l ON l.thread='group:'||g.id
             LEFT JOIN org_events e ON e.id=l.event_id""" + where + " GROUP BY g.id"
    rooms = {r["id"]: dict(r, members={}, votes=set(), pending={}, checks={}, serial=0,
                            closed=False, archived=False, restored=False, held=False, archive_serial=0)
             for r in db.execute(totals, args)}
    if not rooms:
        return rooms
    if org_people._installed(db):
        for key, in db.execute("""SELECT DISTINCT g.id FROM org_chat_groups g
                JOIN org_people_channels p ON p.group_id=g.id""" + where, args):
            if key in rooms:
                rooms[key]["has_people"] = True
    org_group_sources.mask(db,rooms)
    for room, member, parent in db.execute("""SELECT g.id,m.id,m.parent_id FROM org_chat_groups g
            JOIN org_chat_members c ON c.group_id=g.id
            JOIN org_members m ON m.id=c.member_id AND m.active""" + where, args):
        if room in rooms:
            rooms[room]["members"][member] = parent
    from . import org_peer_access, org_shared_work
    native_rooms = set()
    if org_peer_access.installed(db,"org_agent_channels"):
        native_rooms.update(key for key, in db.execute(
            "SELECT room FROM org_agent_channels WHERE room IN (SELECT value FROM json_each(?))",
            (store.compact(list(rooms)),)))
    if _installed(db):
        # Votes/checks describe the exact current audience; archive and restore
        # are explicit administrative state, not reset by a membership edit.
        # Legacy rooms retain their existing new-message reopening behavior.
        for a in db.execute("""SELECT a.* FROM org_chat_groups g JOIN org_group_actions a
                ON a.room=g.id AND (a.revision=g.revision OR a.action IN ('archived','restored'))"""
                + where + " ORDER BY a.id", args):
            g = rooms.get(a["room"])
            if not g:
                continue
            if a["action"] == "checked":
                g["checks"][a["target"], a["request"]] = a["actor"]
            admin_state=a["action"] in ("archived","restored") and a["room"] in native_rooms
            if a["after_event"] != g["last"] and not admin_state:
                continue
            g["serial"] = a["id"]
            if a["action"] == "agreed":
                g["votes"].add(a["actor"])
            elif a["action"] == "concluded":
                g["closed"] = True
            elif a["action"] in ("archived", "restored"):
                g["archived"] = a["action"] == "archived"
                g["restored"] = not g["archived"]
                g["archive_serial"] = a["id"]
                # Explicit native restore reopens a completed agreement.
                # Keep previous vote markers and receipts as history.
                if admin_state and g["restored"] and g["closed"]:
                    g["votes"].clear()
                    g["closed"] = False
    # Use the worker's actual reply routes, including a nested or private
    # result still due back in this room. Do not guess from punctuation.
    # An unanswered private check belongs to the sender in the originating
    # room. Never name the other party, expose the check or schedule it twice.
    ctl = store.settings(db)
    enabled = ctl["enabled"]
    shared_enabled = org_shared_work.access(db,ctl)["enabled"] if native_rooms else False
    paused = {r["member_id"] for r in org_dispatch.held(db, now)} if enabled else set()
    # A single-room view also needs nested requests returning to that room,
    # but unrelated rooms do not require repeated lineage checks.
    for r in org_replies.pending(db, now, include_waiting=True, group_status=True,
                                 rooms=rooms if ids is not None else None):
        for key in {r["room"], r["return_room"]}:
            g = rooms.get(key)
            actor = r["actor"] if key == r["room"] else r["sender"]
            if not g or actor not in g["members"]:
                continue
            # A nested check or a colleague's own request is not an owner reply.
            if owner_chat and key==r["room"] and r["sender"]=="owner" and r["answer"] is None and actor in paused:
                g.setdefault("reply_holds",set()).add(actor)
            event = r["event"] if key == r["room"] else r["question"]
            prior = g["pending"].get(actor)
            if not prior or event < prior["event"]:
                g["pending"][actor] = dict(event=event, returning=r["answer"] is not None,
                                           followup=key==r["return_room"])
    times = {r[0]: r[1] for r in db.execute("""SELECT id,created_at FROM org_events
        WHERE id IN (SELECT value FROM json_each(?))""",
        (store.compact([p["event"] for g in rooms.values() for p in g["pending"].values()]),))}
    # A held post, even off the current history page, cannot be approved.
    from . import org_coordination
    if org_coordination.integrated(db):
        linked = list(db.execute("""SELECT g.id,l.event_id FROM org_brief_links b
            CROSS JOIN org_chat_log l ON l.event_id=b.ref AND b.family='event'
            CROSS JOIN org_chat_groups g ON g.id=cast(substr(l.thread,7) AS INTEGER)
              AND l.thread='group:'||g.id""" + where, args))
        held = org_chat._held(db, now, [r[1] for r in linked])
        for key, event in linked:
            if key in rooms and event in held:
                rooms[key]["held"] = True
    # Votes concern the current last post. Withdrawing its task invalidates
    # those votes, but an independent later post can still be discussed.
    held = org_review_links.hidden(db,{g["last"] for g in rooms.values() if g["last"]})
    for g in rooms.values():
        g["last_held"] = g["last"] in held
        for p in g["pending"].values():
            p["at"] = times[p["event"]]
        native = g["id"] in native_rooms
        g["status"] = _state(g, now, shared_enabled if native else enabled,
                             set() if owner_chat or native else paused, native=native)
    return rooms


def quiet(db, now, *, current=None):
    """Preview only untouched agent openings. Never hide an owner request in bulk."""
    result = []
    if current is None:
        current = groups(db, now)
    for g in current.values():
        s = g["status"]
        if (g["count"] != 1 or g["creator"] == "owner" or g["owner"] or g["held"] or g.get("has_people")
                or g["last_held"]
                or g["archived"] or g["restored"] or g["votes"] or g["checks"] or g["pending"]
                or now - g["created_at"] < STALE_AFTER):
            continue
        sender, body = db.execute("SELECT member_id,body FROM org_events WHERE id=?", (g["last"],)).fetchone()
        if sender != g["creator"] or org_chat.owner_tag(body):
            continue
        result.append(dict(key=s["checkpoint"], title=g["title"], sender=sender, preview=body[:140],
                           stale=s["stale"], group_id=g["id"]))
        if len(result) >= 128:
            break
    return result


def updates_room(db, now, actor, data, allowed):
    """Recent one-way updates to the same people can share a conversation."""
    body = store.clean(data["body"],1200,"message")
    if "@" in body or not org_replies.informational(body):
        return
    audience = org_chat._expand(db,data,actor,allowed)
    candidates = [r[0] for r in db.execute("""SELECT id FROM org_chat_groups
        WHERE creator=? AND revision=1 AND created_at>? ORDER BY id DESC""",(actor,now-3600))]
    if not candidates:
        return
    current = groups(db,now,candidates)
    for key in candidates:
        room = current.get(key)
        if (not room or set(room["members"])!=audience or room["serial"] or room["held"]
                or room["owner"] or room["pending"] or room["last_held"] or not room["last"]):
            continue
        prior = db.execute("""SELECT member_id,body FROM org_chat_log l JOIN org_events e
            ON e.id=l.event_id WHERE thread=?""",("group:"+str(key),))
        if all(writer==actor and "@" not in text and org_replies.informational(text) for writer,text in prior):
            return key


def _change(db, now, g, actor, action):
    s = g["status"]
    if action == "restore_group":
        if actor != "owner" or not g["archived"]:
            raise store.Conflict("That group is no longer archived.")
        _record(db, now, g, actor, "restored")
        return {"group_id": g["id"], "archived": False}
    if g["held"]:
        raise store.Conflict("Review the held source first.")
    if action == "archive_group":
        if g["archived"] or actor != "owner" and (not s["concluded"] or g["restored"]):
            raise store.Conflict("Only the owner can put an open or restored discussion away.")
        from . import org_people
        if removed := org_people.retire(db, g["id"]):
            db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?", (g["id"],))
            g = dict(g, revision=g["revision"] + 1)
            org_chat.membership(db, now, g["id"], actor, "removed", removed)
        _record(db, now, g, actor, "archived")
        return {"group_id": g["id"], "archived": True}
    if (action != "conclude_group" or g.get("has_people") or s["concluded"]
            or not g["last"] or g["last_held"] or g["pending"]
            or actor in g["votes"] or actor == "owner" and not s["can_agree"]):
        raise store.Conflict("Finish any outstanding replies and check the latest agreement.")
    _record(db, now, g, actor, "agreed")
    done = s["agreed"] + 1 == s["total"]
    if done:
        _record(db, now, g, actor, "concluded")
    return {"group_id": g["id"], "concluded": done}


def owner(db, now, data):
    if data["action"] == "archive_quiet":
        selected = data.get("selected")
        if (not isinstance(selected, list) or not 1 <= len(selected) <= 128 or
                not all(isinstance(k, str) for k in selected) or len(set(selected)) != len(selected)):
            raise ValueError("Choose the groups to archive.")
        available = {i["key"]: i["group_id"] for i in quiet(db, now)}
        if any(k not in available for k in selected):
            raise store.Conflict("A selected group changed. Review the quiet groups again.")
        chosen = groups(db, now, [available[k] for k in selected])
        for key in selected:
            _change(db, now, chosen[available[key]], "owner", "archive_group")
        return {"archived": len(selected)}
    key = org_chat._group(db, data.get("group_id"))["id"]
    group = groups(db, now, [key])[key]
    if data.get("checkpoint") != group["status"]["checkpoint"]:
        raise store.Conflict("The discussion changed. Check its latest messages first.")
    return _change(db, now, group, "owner", data["action"])


def _review(db, who, now, rooms):
    """A manager sees a missed obligation, never another group's title or text."""
    checks, finished = [], []
    coordinator = who["rank"] == "coordinator"
    if not coordinator and who["rank"] != "manager":
        return []
    for g in rooms.values():
        s = g["status"]
        if g["held"]:
            continue
        if coordinator and s["concluded"] and not g["archived"] and not g["restored"]:
            finished.append(dict(group_id=g["id"], action="archive_group", checkpoint=s["checkpoint"]))
        if not s["stale"]:
            continue
        for target, p in g["pending"].items():
            if (not coordinator and g["members"][target] != who["id"] or target == who["id"]
                    or (target, p["event"]) in g["checks"] or now - p["at"] < STALE_AFTER):
                continue
            checks.append(dict(group_id=g["id"], action="check_group", member_id=target,
                               checkpoint=s["checkpoint"], since=p["at"], reason=s["reason"]))
    checks.sort(key=lambda c: (c["since"], c["group_id"], c["member_id"]))
    return (checks[:6] + finished[:2])[:6]


def _reviewing(context):
    return bool(context.get("review_due") or context.get("team_check"))


def attach(db, now, who, context):
    chats = context.get("group_chats", [])
    review = _reviewing(context)
    if not chats and not review:
        return
    rooms = groups(db, now, None if review else [c["id"] for c in chats])
    if review and (options := _review(db, who, now, rooms)):
        context["group_review"] = options
    for chat in chats:
        g = rooms.get(chat["id"])
        if g and "title" in chat:
            chat["title"]=g["title"]
            if g.get("has_people"):
                chat["human_participants"] = True
        if not g or g["held"]:
            continue
        s = g["status"]
        actor = who["id"]
        status = {}
        if s["stale"]:
            status["stale"] = True
        if g["archived"]:
            status["archived"] = True
        if actor in g["pending"]:
            request = g["pending"][actor]["event"]
            if checker := g["checks"].get((actor, request)):
                status["update_requested_by"] = checker
        if s["concluded"]:
            status["concluded"] = True
            if not g["archived"] and not g["restored"]:
                status["can_archive"] = s["checkpoint"]
        elif not g.get("has_people") and g["last"] and not g["last_held"] and not g["pending"]:
            if s["agreed"]:
                status.update(agreed=s["agreed"], total=s["total"])
            if (actor not in g["votes"] and not chat.get("out_of_order")
                    and any(x["id"] == g["last"] and x.get("body") for x in chat["posts"]+chat["earlier"])):
                status["can_agree"] = True
        if status:
            chat["status"] = status


def dispatch(db, now, who, mail, context):
    actor = who["id"]
    current = store.member(db, actor)
    action = mail["action"]
    key = org_chat._group(db, mail.get("group_id"))["id"]
    g = groups(db, now, [key])[key]
    chat = next((c for c in context.get("group_chats", ()) if c["id"] == key), None)
    if chat and chat["revision"] == g["revision"] and actor in g["members"]:
        status = chat.get("status", {})
        if (action == "conclude_group" and status.get("can_agree")
                and any(x["id"] == g["last"] and x.get("body") for x in chat["posts"]+chat["earlier"])):
            return _change(db, now, g, actor, action)
        if action == "archive_group" and status.get("can_archive") == g["status"]["checkpoint"]:
            return _change(db, now, g, actor, action)
    # Membership, delegation, and the original unanswered post can change
    # independently during inference. Recheck all three at commit.
    if _reviewing(context):
        for option in _review(db, current, now, {key:g}):
            if (option["action"] == action and option.get("member_id") == mail.get("member_id")
                    and option in context.get("group_review", ())):
                if action == "archive_group":
                    return _change(db, now, g, actor, action)
                target = option["member_id"]
                _record(db, now, g, actor, "checked", target, g["pending"][target]["event"])
                return
    raise store.Conflict("Check the latest group, replies and reporting line before acting.")


def guidance(context, spec, make_object, choice):
    """Expose only choices relevant to the current packet."""
    chats = context.get("group_chats", ())
    reviews = context.get("group_review", ())
    votes = [c["id"] for c in chats if c.get("status", {}).get("can_agree")]
    archives = [c["id"] for c in chats if c.get("status", {}).get("can_archive")]
    archives.extend(r["group_id"] for r in reviews if r["action"] == "archive_group")
    checks = [r for r in reviews if r["action"] == "check_group"]
    options, guide = [], []
    if votes:
        options.append(make_object(action=choice("conclude_group"), group_id={"type":"integer","enum":votes}))
        guide.append("Use conclude_group in messages to vote only if business is finished. Silence is not agreement.")
    if archives:
        options.append(make_object(action=choice("archive_group"), group_id={"type":"integer","enum":sorted(set(archives))}))
        guide.append("You may archive_group after agreement or everyone's departure. A new post reopens it.")
    if checks:
        options.append(make_object(action=choice("check_group"),
            group_id={"type":"integer","enum":sorted({r["group_id"] for r in checks})},
            member_id=choice(*sorted({r["member_id"] for r in checks}))))
        guide.append("Review stale replies in group_review. If useful, check_group with that group_id and member_id asks for an update there once. Don't assume fault or start another group.")
    if options:
        messages = spec["properties"]["messages"]
        items = messages["items"]
        messages["items"] = {"anyOf":[*items.get("anyOf",[items]), *options]}
    return "".join("\n"+line for line in guide)
