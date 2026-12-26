"""Consent and per-message visual previews for independent workers."""
from base64 import b64encode
from hashlib import sha256

from . import cloud_media, org_peer_access, org_store as store, pg_org
from .agent_store import digest


VISUAL = {"image/jpeg", "image/png", "image/gif", "image/webp",
          "video/mp4", "video/quicktime", "video/webm"}


def validate(pg, ids):
    """Check unbound visual uploads before cloud_media.bind in this transaction."""
    if not isinstance(ids, list) or not 1 <= len(ids) <= cloud_media.MAX_FILES:
        raise ValueError("Choose up to four images or video previews.")
    keys = [cloud_media._key(key) for key in ids]
    rows = list(pg.execute("""SELECT mime FROM studio_media WHERE id=ANY(%s)
        AND event_id IS NULL AND size>0 ORDER BY id FOR UPDATE""", (keys,)))
    if len(rows) != len(keys) or any(row[0] not in VISUAL for row in rows):
        raise ValueError("Choose an available photo or video preview.")


def install(db):
    """Install only current consent and private attachment marker metadata; never store media bytes."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_preview_workers(
        applicant BIGINT PRIMARY KEY REFERENCES org_arrivals(id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_media(
        event BIGINT PRIMARY KEY REFERENCES org_events(id) ON DELETE CASCADE)""")


def advertise(db, applicant, enabled):
    if applicant["sponsor"] or type(enabled) is not bool:
        raise ValueError("Choose whether this independent worker can receive previews.")
    if enabled:
        db.execute("INSERT INTO org_preview_workers VALUES(%s) ON CONFLICT(applicant) DO NOTHING", (applicant["id"],))
    else:
        db.execute("DELETE FROM org_preview_workers WHERE applicant=%s", (applicant["id"],))


def available(db, member, *, applicant=None):
    return bool(org_peer_access.installed(db, "org_preview_workers") and db.execute("""
        SELECT 1 FROM org_preview_workers p JOIN org_arrivals a ON a.id=p.applicant
        JOIN org_members m ON m.id=a.member WHERE a.member=%s AND a.sponsor=''
        AND a.state='placed' AND (%s::bigint IS NULL OR a.id=%s) AND m.active=1 AND NOT EXISTS(
            SELECT 1 FROM org_reading WHERE member_id=m.id)""", (member, applicant, applicant)).fetchone())


def mark(db, event):
    # Keep even removed attachments and their replies out of Meet. Neither the
    # bytes nor the attachment IDs belong in the ordinary chat projection.
    db.execute("INSERT INTO org_private_media VALUES(%s) ON CONFLICT(event) DO NOTHING", (event,))


def attached(db, event):
    return bool(org_peer_access.installed(db, "org_private_media") and db.execute(
        "SELECT 1 FROM org_private_media WHERE event=%s", (event,)).fetchone())


def _marked(db, ids):
    if ids and org_peer_access.installed(db, "org_private_media"):
        return {r[0] for r in db.execute("""SELECT event FROM org_private_media
            WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""", (store.compact(ids),))}
    return set()


def _rows(path, ids):
    # The pool joins the current READ COMMITTED workspace transaction.
    # Advisory shared fences are valid for native read-only projections;
    # explicit removal takes the exclusive same event fence. Read bytes
    # only after admission, and keep the fence through this authorized read.
    if not hasattr(path, "pool"):
        raise store.Conflict("Check the original attachment store.")
    with path.pool.connection() as pg:
        for event in sorted(set(ids)):
            pg_org.fence(pg, "media", event, shared=True)
        return list(pg.execute("""SELECT event_id,position,mime,size,preview FROM studio_media
            WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position""", (ids,)))


def _without_voice(db, ids):
    for table in ("org_meet_chat", "org_voice_followups"):
        if ids and org_peer_access.installed(db, table):
            ids.difference_update(r[0] for r in db.execute(
                f"SELECT message FROM {table} WHERE message IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))",
                (store.compact(sorted(ids)),)))
    return ids


def addressed(db, now, actor, shared, *, placed=0):
    """An explicit pending tag plus the visible branch during this stay.

    Use the same indexed parent and withdrawal checks as the human view.
    Never infer authority from an open room, a reply or a historical tag.
    """
    if not shared or not actor or not org_peer_access.installed(db,"org_chat_routes"):
        return set()
    from . import org_people_view as view
    rooms = {}
    for event, room, after in db.execute("""SELECT e.id,r.room,c.joined_after
          FROM jsonb_array_elements_text(%s::jsonb) j JOIN org_events e ON e.id=j.value::bigint
          JOIN org_chat_routes r ON r.event=e.id AND r.member=%s AND r.answer IS NULL
          JOIN org_chat_members c ON c.group_id=r.room AND c.member_id=r.member
          WHERE e.member_id='owner' AND e.kind='group' AND e.created_at>=%s
            AND r.question IS NULL AND r.voice IS NULL AND c.joined_after<e.id""",
          (store.compact(sorted(shared)),actor,placed)):
        rooms.setdefault((room,after), []).append(event)
    if not rooms:
        return set()
    names = view._names(view._members(db))
    allowed = set()
    if actor in names:
        for (room,after), events in rooms.items():
            grant = dict(id=room,joined_after=after)
            allowed.update(view._Room(db,now,grant,names).discussion.visible(events))
    if allowed and org_peer_access.installed(db, "org_clip_access"):
        allowed.difference_update(r[0] for r in db.execute("""SELECT event FROM org_clip_access
            WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""", (store.compact(sorted(allowed)),)))
    return _without_voice(db, allowed)


class Previews:
    """One signed request. Only its selected preview can leave as bytes."""

    def __init__(self, path, data):
        self.path = path
        self.selected = (data.get("event"), data.get("preview")) if isinstance(data, dict) else ()
        self.preview = None

    def bind_channel(self, db, now, applicant, messages):
        """Only current, addressed posts from the signed group mailbox.

        Shared uploads create routes exclusively for explicit agent tags.
        A room member, a history reader or a reply to the post has no route.
        """
        from . import org_channel_media
        owner = {m["id"]: m for m in messages
                 if m["sender"]=="owner" and m["kind"]=="group" and m["can_reply"]}
        ids = org_channel_media.marked(db, owner)
        if not ids or applicant["sponsor"]:
            return
        if available(db, applicant["member"], applicant=applicant["id"]):
            visible = addressed(db, now, applicant["member"], ids, placed=applicant["placed"])
            self._bind(db, owner, visible, enabled=True, channel=True)
        for event in ids:
            if "media" not in owner[event]:
                # A text-only worker should say it cannot inspect the file.
                # Do not expose filenames, sizes, digests or type without consent.
                owner[event]["preview_unavailable"] = True

    def bind(self, db, applicant, messages, *, history=False):
        if applicant["sponsor"]:
            return
        owner = {m["id"]: m for m in messages if m["sender"] == "owner"
                 and (m.get("thread") == "dm:" + applicant["member"] if history else m["kind"] == "message")}
        ids = _marked(db, list(owner))
        if not ids:
            return
        ids = {row[0] for row in db.execute("""SELECT id FROM org_events WHERE member_id='owner'
            AND kind='message' AND peer_id=%s AND created_at>=%s AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
            (applicant["member"], applicant["placed"], store.compact(sorted(ids))))}
        enabled = available(db, applicant["member"], applicant=applicant["id"])
        self._bind(db, owner, _without_voice(db, ids), enabled=enabled, history=history)

    def _bind(self, db, owner, ids, *, enabled, history=False, channel=False):
        if not ids:
            return
        blocked = set()
        if not channel and org_peer_access.installed(db, "org_clip_access"):
            blocked = {r[0] for r in db.execute("""SELECT event FROM org_clip_access
                WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""", (store.compact(sorted(ids)),))}
        files = {}
        for event, slot, mime, size, preview in _rows(self.path, sorted(ids)):
            if event not in ids or not 0 <= slot < cloud_media.MAX_FILES:
                raise store.Conflict("Check the current attachment.")
            if channel and mime not in VISUAL:
                continue
            raw = bytes(preview)
            withheld = not enabled or event in blocked
            present = (not withheld and mime in VISUAL and len(raw) <= cloud_media.MAX_PREVIEW
                       and cloud_media._valid("image/jpeg", raw) and raw.endswith(b"\xff\xd9"))
            info = dict(slot=slot, mime=mime, size=size, withheld=withheld,
                        preview=sha256(raw).hexdigest() if present else "")
            files.setdefault(event, []).append(info)
            if not history and present and self.selected == (event, slot):
                self.preview = dict(event=event, slot=slot, mime=mime, size=size,
                                    preview=b64encode(raw).decode("ascii"))
        for event, attachments in files.items():
            if history:
                owner[event]["media_check"] = digest(attachments)
            else:
                owner[event]["media"] = attachments

    def read(self, msg, slot):
        store.integer(slot, 0, cloud_media.MAX_FILES - 1, "an attachment")
        if not self.preview or (msg["id"], slot) != self.selected:
            raise store.Conflict("Choose a current image or video preview.")
        return self.preview
