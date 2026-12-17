"""Reopen only an active member's own finalized speech from hosted calls."""

from . import org_readers, org_spoken, org_store

_LIMIT = 64


def _read(db, member_id, now, ids=None):
    if not org_spoken.installed(db):
        return []
    member=db.execute("""SELECT id IN (SELECT member_id FROM org_reading) FROM org_members
                         WHERE id=? AND active=1""", (member_id,)).fetchone()
    if not member:
        return []
    from . import org_lineage
    selected=org_store.compact(ids) if ids is not None else None
    fragments=list(db.execute("""SELECT n.id,n.created_at,c.channel,s.speaker,n.body,c.id,s.after_event
        FROM org_spoken s JOIN org_calls c ON c.id=s.call JOIN org_notes n ON s.note=n.id
        WHERE c.actor=? AND n.member_id=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
          AND n.created_at<=? AND (? IS NULL OR n.id IN (SELECT value FROM json_each(?)))
        ORDER BY n.created_at DESC,c.id DESC,s.start_ms DESC,n.id DESC LIMIT ?""",
        (member_id,member_id,now,selected,selected,_LIMIT)))
    hidden=org_lineage.Inputs().filter(db,now,"note",[row[0] for row in fragments])
    return [dict(id=key,at=at,via=via,sender=("you" if role=="assistant" else
                 "participant" if via=="Meet" else "owner"),text=body,room_id=call,note=key,after_event=after)
            for key,at,via,role,body,call,after in fragments
            if key not in hidden and (not member[0] or org_readers._neutral(body))]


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
