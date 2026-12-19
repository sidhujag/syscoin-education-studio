"""Consent and private, per-message visual previews for independent workers."""
from base64 import b64encode
from hashlib import sha256

from . import cloud_media, org_peer_access, org_store as store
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


def advertise(db, applicant, enabled):
    if applicant["sponsor"] or type(enabled) is not bool:
        raise ValueError("Choose whether this independent worker can receive previews.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_preview_workers(
        applicant INTEGER PRIMARY KEY REFERENCES org_arrivals(id) ON DELETE CASCADE)""")
    if enabled:
        db.execute("INSERT OR IGNORE INTO org_preview_workers VALUES(?)", (applicant["id"],))
    else:
        db.execute("DELETE FROM org_preview_workers WHERE applicant=?", (applicant["id"],))


def available(db, member, *, applicant=None):
    return bool(org_peer_access.installed(db, "org_preview_workers") and db.execute("""
        SELECT 1 FROM org_preview_workers p JOIN org_arrivals a ON a.id=p.applicant
        JOIN org_members m ON m.id=a.member WHERE a.member=? AND a.sponsor=''
        AND a.state='placed' AND (? IS NULL OR a.id=?) AND m.active AND NOT EXISTS(
            SELECT 1 FROM org_reading WHERE member_id=m.id)""", (member, applicant, applicant)).fetchone())


def mark(db, event):
    # Keep even removed attachments and their replies out of Meet. Neither the
    # bytes nor the Postgres attachment IDs belong in the workspace image.
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_media(
        event INTEGER PRIMARY KEY REFERENCES org_events(id) ON DELETE CASCADE)""")
    db.execute("INSERT OR IGNORE INTO org_private_media VALUES(?)", (event,))


def attached(db, event):
    return bool(org_peer_access.installed(db, "org_private_media") and db.execute(
        "SELECT 1 FROM org_private_media WHERE event=?", (event,)).fetchone())


def _marked(db, ids):
    if ids and org_peer_access.installed(db, "org_private_media"):
        return {r[0] for r in db.execute("""SELECT event FROM org_private_media
            WHERE event IN (SELECT value FROM json_each(?))""", (store.compact(ids),))}
    return set()


def _rows(path, ids):
    # The pool joins the workspace transaction. Removal must wait until the
    # exact pending reply (or signed read) has committed. Never fetch chunks.
    if not hasattr(path, "pool"):
        raise store.Conflict("Check the original attachment store.")
    with path.pool.connection() as pg:
        return list(pg.execute("""SELECT event_id,position,mime,size,preview FROM studio_media
            WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position FOR SHARE""", (ids,)))


class Previews:
    """One signed request. Only its selected preview can leave as bytes."""

    def __init__(self, path, data):
        self.path = path
        self.selected = (data.get("event"), data.get("preview")) if isinstance(data, dict) else ()
        self.preview = None

    def bind(self, db, applicant, messages, *, history=False):
        if applicant["sponsor"]:
            return
        owner = {m["id"]: m for m in messages if m["sender"] == "owner"
                 and (m.get("thread") == "dm:" + applicant["member"] if history else m["kind"] == "message")}
        ids = _marked(db, list(owner))
        if not ids:
            return
        ids = {row[0] for row in db.execute("""SELECT id FROM org_events WHERE member_id='owner'
            AND kind='message' AND peer_id=? AND created_at>=? AND id IN (SELECT value FROM json_each(?))""",
            (applicant["member"], applicant["placed"], store.compact(sorted(ids))))}
        for table, field in (("org_meet_chat", "message"), ("org_voice_followups", "message")):
            if org_peer_access.installed(db, table):
                ids.difference_update(r[0] for r in db.execute(
                    f"SELECT {field} FROM {table} WHERE {field} IN (SELECT value FROM json_each(?))",
                    (store.compact(sorted(ids)),)))
        if not ids:
            return
        enabled = available(db, applicant["member"], applicant=applicant["id"])
        blocked = set()
        if org_peer_access.installed(db, "org_clip_access"):
            blocked = {r[0] for r in db.execute("""SELECT event FROM org_clip_access
                WHERE event IN (SELECT value FROM json_each(?))""", (store.compact(sorted(ids)),))}
        files = {}
        for event, slot, mime, size, preview in _rows(self.path, sorted(ids)):
            if event not in ids or not 0 <= slot < cloud_media.MAX_FILES:
                raise store.Conflict("Check the current attachment.")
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
