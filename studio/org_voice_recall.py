"""Reopen only an active member's own finalized speech from hosted calls."""

from . import org_readers, org_spoken, org_store

_LIMIT = 64


def _read(db, member_id, now, ids=None, *, own_notes=None, question=None):
    if not org_spoken.installed(db):
        return []
    member=db.execute("""SELECT id IN (SELECT member_id FROM org_reading),sector FROM org_members
                         WHERE id=%s AND active=1 AND EXISTS
                         (SELECT 1 FROM org_calls WHERE actor=org_members.id)""", (member_id,)).fetchone()
    if not member:
        return []
    from . import org_lineage
    # Each fragment is a personal note. Walk its existing scope index newest
    # first, or start at the exact original note IDs when rechecking excerpts.
    source="org_notes n"
    args=()
    if ids is not None:
        source="""jsonb_array_elements_text(%s::jsonb) refs(value)
            CROSS JOIN LATERAL (SELECT * FROM org_notes WHERE id=refs.value::bigint LIMIT 1) n"""
        args=(org_store.compact(sorted(org_spoken.sources(db,ids))),)
    # Page at the question before limiting the window. Keep today's
    # withdrawals, lineage and speaker checks even on an older page.
    # Meet captions can arrive after the DM despite starting earlier.
    # The acknowledged cursor resolves ties, never an earlier second.
    through = min(now, question["at"]) if question else now
    before = question["id"] if question else None
    # Every eligible note has at most one spoken row and one call.
    # Keep all fragments tied at the timestamp boundary before applying
    # the exact existing call/start/id ordering.
    fragments=list(db.execute(f"""SELECT id,created_at,channel,speaker,body,call_id,after_event
        FROM (SELECT n.id,n.created_at,c.channel,s.speaker,n.body,c.id AS call_id,s.after_event,s.start_ms
        FROM {source}
        CROSS JOIN LATERAL (SELECT * FROM org_spoken WHERE note=n.id LIMIT 1) s
        CROSS JOIN LATERAL (SELECT * FROM org_calls WHERE id=s.call LIMIT 1) c
        WHERE n.sector=%s AND n.member_id=%s AND n.group_id='' AND c.actor=%s
          AND s.speaker!='draft' AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND n.created_at<=%s
          AND (%s::bigint IS NULL OR s.after_event<%s OR (c.channel='Meet' AND n.created_at<%s))
          AND {org_spoken.REPLY_WINDOW}
        ORDER BY n.created_at DESC FETCH FIRST %s ROWS WITH TIES) recent
        ORDER BY created_at DESC,call_id DESC,start_ms DESC,id DESC LIMIT %s""",
        (*args,member[1],member_id,member_id,through,before,before,through,own_notes,own_notes,_LIMIT,_LIMIT)))
    hidden=org_lineage.Inputs().filter(db,now,"note",[row[0] for row in fragments])
    names=org_spoken.display_names(db,[r[0] for r in fragments if r[2]=="Meet" and r[3]=="user"])
    bodies=org_spoken.compose(db,{r[0]:r[4] for r in fragments
                                  if r[0] not in hidden and (not member[0] or org_readers._neutral(r[4]))})
    views=org_spoken.excerpts(db,bodies,names)
    return [dict(id=key,at=min(now,at+elapsed),via=via,sender=("you" if role=="assistant" else
                 "participant" if via=="Meet" else "owner"),text=text,room_id=call,note=key,after_event=after,
                 **({"sender_name":name} if name else {}))
            for key,at,via,role,body,call,after in fragments
            for text,name,elapsed in reversed(views.get(key,()))
            if not member[0] or org_readers._neutral(text)]


def rows(db, member_id, now, *, own_notes=None, question=None):
    """Return recent attributable lines for the shared conversation ranker."""
    return _read(db, member_id, now, own_notes=own_notes, question=question)[:_LIMIT]


def current(db, member_id, items, now):
    """New activity can move the window. Recheck the exact original excerpts."""
    if not items:
        return True
    if len(items)>_LIMIT or any(type(item.get("id")) is not int for item in items):
        return False
    visible = _read(db, member_id, now, [item["id"] for item in items])
    return all(item in visible for item in items)
