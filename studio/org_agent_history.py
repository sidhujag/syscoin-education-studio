"""Private, read-only Studio history for the authenticated independent member."""
from functools import lru_cache
from itertools import islice

from . import org_chat, org_chat_cleanup, org_continuity, org_dialogue, org_group_sources
from . import org_peer_access, org_peer_dialogue as dialogue, org_primary, org_review_links
from . import org_store as store, org_task_threads
from .agent_store import encode


def _placement(db, now, actor):
    if org_peer_access.installed(db, "org_arrivals"):
        row = db.execute("""SELECT placed FROM org_arrivals WHERE member=? AND sponsor=''
            AND state='placed' ORDER BY id DESC LIMIT 1""", (actor,)).fetchone()
        if row:
            # Scope checks the active seat, blind reading and effective sharing
            # switch, including legacy workspaces where this still follows Start.
            org_peer_access.Scope(db, now, actor)
            approval = org_primary._approval(db)
            if approval:
                epoch = approval["epoch"]
                pref = org_primary._saved(db, epoch, actor, org_primary.scored(db, epoch, actor, now))
                if pref and pref["context"] == "current":
                    raise store.Conflict("This turn uses only current messages.")
            return row["placed"]
    raise store.Conflict("A current independent placement is required.")


def _resolve(selector, labels):
    if selector in labels:
        return selector
    name = dialogue._key(selector)
    matches = [key for key, label in labels.items() if dialogue._key(label) == name]
    return matches[0] if len(matches) == 1 else None


def _room(db, actor, group):
    closed = org_chat_cleanup.rooms(db)
    rooms = {row["id"]: dict(row) for row in db.execute("""SELECT g.id,g.title FROM org_chat_groups g
        JOIN org_chat_members c ON c.group_id=g.id WHERE c.member_id=?""", (actor,))
        if row["id"] not in closed}
    org_group_sources.mask(db, rooms)
    return _resolve(group, {str(k): r["title"] for k, r in rooms.items() if dialogue.reference_safe(r["title"])})


def _matches(terms, *fields):
    text = dialogue._key(" ".join(v for v in fields if v))
    return all(term in text for term in terms)


def source_filter(db):
    """Apply the same exclusions when following a quoted owner instruction."""
    extra = """ AND NOT EXISTS (SELECT 1 FROM org_chat_answers a JOIN org_events r ON r.id=a.report
                  WHERE a.message=e.id AND r.kind IN ('personal_account','private_note'))"""
    if org_peer_access.installed(db, "org_portable_relay"):
        extra += " AND e.id NOT IN (SELECT event FROM org_portable_relay)"
    return extra


def _candidates(db, params):
    # Narrow the search before resolving exact messages. Never search the
    # coordinator's oversight index or use a model-supplied conversation key.
    scope = "l.thread=:thread" if params["thread"] else """(l.thread=:direct OR
        (l.thread LIKE 'pair:%' AND :actor IN (e.member_id,e.peer_id)) OR
        l.thread IN (SELECT 'group:'||group_id FROM org_chat_members WHERE member_id=:actor))"""
    scope += org_chat.replay_filter(db) + source_filter(db)
    return db.execute(f"""SELECT e.id,e.member_id,e.peer_id,e.kind,e.reply_to,l.thread,
                CASE WHEN :search AND l.thread=:direct AND (e.member_id=:actor OR
                     (e.member_id='owner' AND e.peer_id=:actor AND e.reply_to IS NULL)) THEN e.body END AS hint,
                CASE WHEN e.kind='group' AND EXISTS (SELECT 1 FROM org_chat_groups g
                     WHERE l.thread='group:'||g.id AND g.title=e.title) THEN '' ELSE e.title END AS subject,
                NULL AS group_id, EXISTS(SELECT 1 FROM org_chat_answers WHERE report=e.id) AS answered
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE {scope} AND e.id<:before AND e.id!=:exclude AND e.created_at BETWEEN :placed AND :now
          AND NOT l.inferred AND e.work_id IS NULL AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND (:direction='both' OR (:direction='sent')=(e.member_id=:actor))
          AND (:author='' OR e.member_id=:author)
        ORDER BY l.event_id DESC""", params)


def _items(db, now, params, names, terms):
    actor = params["actor"]
    # Corrections and inherited subjects must agree even on sent-only pages
    # where an original owner message is visible only as an answer's source.
    @lru_cache(maxsize=64)
    def owner_dm(event):
        return org_continuity.participant_dm(db, actor, now, event, params["placed"])

    rows = _candidates(db, params)
    if terms:
        # Skip expensive exact continuity lookups for obvious DM misses.
        # A quoted update can inherit an earlier topic, so always resolve it.
        rows = (r for r in rows if r["hint"] is None or _matches(
            terms, names.get(r["member_id"]), names[actor], r["subject"], r["hint"]))
    while batch := list(islice(rows, 20)):
        origins = {}
        ids = {r["id"] for r in batch}
        for report, source in db.execute("""SELECT report,message FROM org_chat_answers
                WHERE report IN (SELECT value FROM json_each(?))""", (store.compact(sorted(ids)),)):
            origins.setdefault(report, set()).add(source)
            ids.add(source)
        # This is the read-only resolver used before linking a message.
        # A history lookup requires participation even for Aster. It checks
        # current group stay, isolation, inference, evidence and corrections.
        visible = org_task_threads._messages(db, now, actor, ids, history=owner_dm)
        for row in batch:
            key, sender = row["id"], row["member_id"]
            msg = visible.get(key)
            if not msg or sender not in names:
                continue
            thread = msg["thread"]
            if not thread.startswith("group:") and not org_dialogue._channel(row, actor):
                continue
            if thread.startswith("pair:") and row["peer_id"] not in names:
                continue
            # An old answer must not repeat a corrected or withdrawn owner input.
            if thread == params["direct"] and not origins.get(key, set()).issubset(visible):
                continue
            item = dict(id=key, at=msg["created_at"], thread=thread, sender=sender,
                        name=names[sender], title=msg["title"], text=msg["body"])
            if row["subject"]:
                item["subject"] = row["subject"]
            if thread == params["direct"] and sender == "owner" and row["reply_to"]:
                # A short correction can inherit a topic, never the obsolete value.
                display, stamp = owner_dm(key)
                sources = {s["id"] for s in stamp.events if s["id"] != key}
                topic = display[0].get("topic") if display else None
                if (topic and sources and params["exclude"] not in sources and not stamp.notes and dialogue.reference_safe(topic)
                        and not any(org_review_links.links(db, sources))):
                    item["topic"] = topic
            if not terms or _matches(terms, item["name"], item["title"], row["subject"],
                                     item.get("topic"), item["text"]):
                yield item


def page(db, now, actor, query, *, before=0, exclude=0, direct_only=False, limit=10,
         direction="both", person="", group=""):
    """Newest eligible matches first. A cursor excludes the last returned event.

    A person selects a DM pair, or the author within a selected group.
    Direction is always relative to the authenticated actor.
    """
    placed = _placement(db, now, actor)
    before = store.integer(before, 0, 2**63-1, "before")
    exclude = store.integer(exclude, 0, 2**63-1, "current message")
    limit = store.integer(limit, 1, 20, "history count")
    if type(direct_only) is not bool or direction not in ("both", "sent", "received"):
        raise ValueError("Choose a history scope.")
    terms = dialogue._key(store.clean(query, 200, "search", optional=True)).split()
    person = store.clean(person, 100, "person", optional=True)
    group = store.clean(group, 72, "group", optional=True)
    names = {"owner": "Owner", **dict(db.execute("""SELECT id,name FROM org_members m WHERE active
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)"""))}
    target = _resolve(person, names) if person else ""
    room = _room(db, actor, group) if group else ""
    if (person and not target or group and not room or direct_only and (group or target not in ("", "owner"))):
        return dict(items=[], before=0)
    direct = "dm:" + actor
    thread = ""
    if room:
        thread = "group:" + room
    elif direct_only or target == "owner":
        thread = direct
    elif target:
        thread = org_chat.pair(actor, target)
    params = dict(placed=placed, now=now, search=bool(terms), actor=actor, direct=direct, thread=thread,
                  direction=direction, author=target if room else "", before=before or 2**63-1, exclude=exclude)
    items = []
    for item in _items(db, now, params, names, terms):
        if len(items) == limit or len(encode(dict(items=[*items, item], before=item["id"])).encode()) > 54000:
            if not items:
                raise store.Conflict("A complete message does not fit this history page.")
            return dict(items=items, before=items[-1]["id"])
        items.append(item)
    return dict(items=items, before=0)
