"""Read one member's Standup and team-room history from the original records."""

from . import org_readers, org_store


_LIMIT = 64
_PRIVATE = "private Standup"
_ROOM = "team room"


def _read(db, member_id, now, ids=None):
    member = db.execute("""SELECT sector='community' AND rank='staff' FROM org_members
                           WHERE id=? AND active=1""", (member_id,)).fetchone()
    if not member:
        return []
    reader = bool(member[0])
    args = {"member":member_id, "now":now, "limit":_LIMIT,
            "ids":org_store.compact(ids) if ids is not None else None}
    # A brief and any derivatives stay in their original review flow. The
    # standalone organization database does not have the brief tables.
    linked = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_brief_links'").fetchone()
    unrestricted = ("AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='question' AND ref=q.id)"
                    if linked else "")
    private = db.execute(f"""SELECT q.id, q.at, q.question, q.ended_at, q.answer FROM org_questions q
        WHERE q.member_id=:member AND q.status='answered' AND q.at BETWEEN 1 AND :now
          AND (q.ended_at IS NULL OR q.ended_at BETWEEN q.at AND :now)
          AND NOT EXISTS (SELECT 1 FROM org_huddle_questions h WHERE h.item_id=q.id)
          AND NOT EXISTS (SELECT 1 FROM org_huddle_messages m WHERE m.item_id=q.id)
          AND (:ids IS NULL OR q.id IN (SELECT value FROM json_each(:ids))) {unrestricted}
        ORDER BY q.id DESC LIMIT :limit""", args)
    result = []
    for key, at, question, end, answer in private:
        if reader and not (org_readers._neutral(question) and org_readers._neutral(answer)):
            continue
        if answer:
            result.append(dict(id=key, at=end or at, via=_PRIVATE, sender="you", text=answer))
        result.append(dict(id=key, at=at, via=_PRIVATE, sender="owner", text=question))

    # A closed room retains its seats. Removal revokes access, and a new
    # invitation moves joined_after. Check the original post as well as the
    # reply, since a member can join while an answer is being prepared.
    shared = db.execute(f"""SELECT m.id, m.huddle_id, m.member_id, m.at, h.post_id,
          CASE WHEN m.item_id IS NULL THEN m.body
               WHEN m.member_id='owner' THEN q.question ELSE q.answer END
        FROM org_huddle_members s JOIN org_huddles r ON r.id=s.huddle_id
        JOIN org_huddle_messages m ON m.huddle_id=s.huddle_id AND m.id>s.joined_after
        LEFT JOIN org_huddle_questions h ON h.item_id=m.item_id AND h.huddle_id=m.huddle_id
        LEFT JOIN org_questions q ON q.id=h.item_id AND q.member_id=h.member_id
        LEFT JOIN org_huddle_messages p ON p.id=h.post_id AND p.huddle_id=m.huddle_id
        WHERE s.member_id=:member AND m.at BETWEEN r.opened_at AND :now
          AND (r.closed_at IS NULL OR m.at<=r.closed_at)
          AND (:ids IS NULL OR m.id IN (SELECT value FROM json_each(:ids)))
          AND (m.item_id IS NULL OR (q.status='answered' AND q.at<=:now
            AND (q.ended_at IS NULL OR q.ended_at BETWEEN q.at AND :now)
            AND p.member_id='owner' AND p.id>s.joined_after AND p.at<=m.at
            AND ((m.member_id='owner' AND m.id=p.id) OR (m.member_id=q.member_id AND m.id>p.id))
            {unrestricted}))
        ORDER BY m.id DESC LIMIT :limit""", args)
    for key, room, sender, at, post, text in shared:
        if text and (not reader or org_readers._neutral(text)):
            item = dict(id=key, room_id=room, at=at, via=_ROOM,
                        sender="you" if sender==member_id else sender, text=text)
            if sender!="owner":
                item["post_id"] = post
            result.append(item)
    return sorted(result, key=lambda item:item["at"], reverse=True)


def rows(db, member_id, now):
    """Return recent attributable lines for the shared conversation ranker."""
    return _read(db, member_id, now)[:_LIMIT]


def current(db, member_id, items, now):
    """New activity can move the window. Recheck the exact original excerpts."""
    if not items:
        return True
    if len(items)>_LIMIT or any(type(item.get("id")) is not int for item in items):
        return False
    visible = _read(db, member_id, now, [item["id"] for item in items])
    return all(item in visible for item in items)
