"""Private chat attachments. Visual previews by default, per-message consent for an original.

Keep large binary chunks out of the hot workspace blocks. Linking files and recording
the message share a Postgres transaction, including on a lost-receipt retry.
"""
from base64 import b64decode, b64encode
from dataclasses import dataclass
from uuid import UUID
import time

from . import org_chat, org_store

CHUNK = 256 * 1024
MAX_PREVIEW = 48 * 1024
MAX_MESSAGE = 24 * 1024 * 1024
MAX_FILES = 4
MAX_PREVIEWS = 12
STORAGE = 192 * 1024 * 1024


class UploadExpired(ValueError):
    """The browser can safely resume from the first chunk with the same receipt."""


class StorageFull(ValueError):
    pass


def usage(pg):
    reserved=pg.execute("""SELECT coalesce(sum(size+octet_length(preview)),0) FROM studio_media
                WHERE size>0 AND (event_id IS NOT NULL OR created>=now()-interval '1 day')""").fetchone()[0]
    return dict(bytes=reserved,limit=STORAGE)


def install(pg):
    if pg.execute("SELECT to_regclass('studio_media') IS NOT NULL").fetchone()[0]:
        return
    pg.execute("""CREATE TABLE studio_media(
        id uuid PRIMARY KEY, mime text NOT NULL, size integer NOT NULL, preview bytea NOT NULL,
        created timestamptz NOT NULL DEFAULT now(), event_id bigint, position integer,
        UNIQUE(event_id,position))""")
    pg.execute("""CREATE TABLE studio_media_chunk(
        id uuid REFERENCES studio_media ON DELETE CASCADE, part integer, data bytea NOT NULL,
        PRIMARY KEY(id,part))""")


def _key(value):
    if not isinstance(value,str) or str(UUID(value))!=value:
        raise ValueError("Invalid file.")
    return UUID(value)


def _valid(mime, raw):
    if mime=="image/jpeg":
        return raw.startswith(b"\xff\xd8\xff")
    if mime=="image/png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if mime=="image/gif":
        return raw.startswith((b"GIF87a",b"GIF89a"))
    if mime=="image/webp":
        return raw[:4]==b"RIFF" and raw[8:12]==b"WEBP"
    if mime=="audio/wav":
        return raw[:4]==b"RIFF" and raw[8:12]==b"WAVE"
    if mime=="audio/mpeg":
        return raw.startswith(b"ID3") or len(raw)>1 and raw[0]==255 and raw[1]&224==224
    if mime=="audio/ogg":
        return raw.startswith(b"OggS")
    if mime=="audio/mp4":
        return raw[4:8]==b"ftyp"
    if mime in ("video/webm","audio/webm"):
        return raw.startswith(b"\x1aE\xdf\xa3")
    return mime in ("video/mp4","video/quicktime") and raw[4:8]==b"ftyp"


def _upload(pg, key, part, data):
    expected = {"id","part","data"} | ({"mime","size","preview"} if not part else set())
    if set(data)!=expected:
        raise ValueError("Invalid file fields.")
    payload = b64decode(data["data"],validate=True)
    if not part:
        size = org_store.integer(data["size"],1,MAX_MESSAGE,"file size")
        preview = b64decode(data["preview"],validate=True)
        mime = data["mime"]
        poster=(_valid("image/jpeg",preview) and preview.endswith(b"\xff\xd9"))
        if (not _valid(mime,payload) or len(preview)>MAX_PREVIEW or
                (bool(preview) if mime.startswith("audio/") else not poster)):
            raise ValueError("Choose a supported photo or clip.")
        # Reserve the whole length once. An interrupted send cannot fill the
        # database by claiming a short length and uploading higher indexes.
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_media'))")
        pg.execute("DELETE FROM studio_media WHERE event_id IS NULL AND created < now()-interval '1 day'")
        pg.execute("""INSERT INTO studio_media(id,mime,size,preview) VALUES(%s,%s,%s,%s)
                   ON CONFLICT(id) DO NOTHING""",(key,mime,size,preview))
        if usage(pg)["bytes"]>STORAGE:
            raise StorageFull()
    row = pg.execute("""SELECT size,event_id,mime,preview FROM studio_media WHERE id=%s
                AND (event_id IS NOT NULL OR created>=now()-interval '1 day') FOR UPDATE""",(key,)).fetchone()
    if not row:
        raise UploadExpired()
    if (len(payload)!=min(CHUNK,row[0]-part*CHUNK) or not payload
            or not part and (row[0],row[2],row[3])!=(size,mime,preview)):
        raise ValueError("The file changed. Attach it again.")
    if not row[1] and pg.execute("""INSERT INTO studio_media_chunk VALUES(%s,%s,%s)
                       ON CONFLICT DO NOTHING""",(key,part,payload)).rowcount:
        return
    if not pg.execute("SELECT 1 FROM studio_media_chunk WHERE id=%s AND part=%s AND data=%s",
                      (key,part,payload)).fetchone():
        raise org_store.Conflict("Attach the file again.")


def remove(pg, data):
    if set(data)!={"id","event_id","confirm"} or data["confirm"] is not True:
        raise ValueError("Confirm attachment removal.")
    key=_key(data["id"])
    event=org_store.integer(data["event_id"],1,2**63-1,"message")
    # Keep the event/slot reservation, so late retries cannot restore
    # deleted content or bind another file in its place.
    if not pg.execute("""UPDATE studio_media SET size=0,preview=''::bytea
                        WHERE id=%s AND event_id=%s""",(key,event)).rowcount:
        raise ValueError("Unavailable attachment.")
    pg.execute("DELETE FROM studio_media_chunk WHERE id=%s",(key,))
    return {"ok":True}


def transfer(service, pg, data, *, upload):
    key = _key(data["id"])
    part = org_store.integer(data["part"],0 if upload else -1,(MAX_MESSAGE-1)//CHUNK,"part")
    if upload:
        _upload(pg,key,part,data)
        return {"ok":True}
    if set(data)!={"id","event_id","part"}:
        raise ValueError("Invalid attachment.")
    event = org_store.integer(data["event_id"],1,2**63-1,"message")
    with org_store.database(service.swarm.db_path) as db:
        if (not db.execute("SELECT 1 FROM org_chat_log WHERE event_id=?",(event,)).fetchone()
                or org_chat._held(db,int(time.time()),[event])):
            raise ValueError("Unavailable attachment.")
        row = pg.execute("""SELECT CASE WHEN %s=-1 THEN f.preview ELSE p.data END FROM studio_media f
                      LEFT JOIN studio_media_chunk p ON p.id=f.id AND p.part=%s
                      WHERE f.id=%s AND event_id=%s""",(part,part,key,event)).fetchone()
        if not row or not row[0]:
            raise ValueError("Unavailable attachment.")
        return {"data":b64encode(row[0]).decode("ascii")}


def bind(pg, ids, event, *, analyze=False):
    if not isinstance(ids,list) or not 1<=len(ids)<=MAX_FILES or len(set(ids))!=len(ids):
        raise ValueError("Choose up to four files.")
    total = 0
    keys = [_key(i) for i in ids]
    for key in sorted(keys):
        position = keys.index(key)
        row = pg.execute("""SELECT size,event_id,position,(SELECT count(*) FROM studio_media_chunk
                         WHERE id=f.id) FROM studio_media f WHERE id=%s
                         AND (event_id IS NOT NULL OR created>=now()-interval '1 day') FOR UPDATE""",(key,)).fetchone()
        if not row:
            raise UploadExpired()
        if (row[3]!=(row[0]+CHUNK-1)//CHUNK or
                row[1] is not None and row[1:3]!=(event,position)):
            raise ValueError("Finish uploading this attachment first.")
        if analyze and row[1] is None:
            from . import cloud_understand as native
            mime=pg.execute("SELECT mime FROM studio_media WHERE id=%s",(key,)).fetchone()[0]
            if len(keys)!=1 or row[0]>native.LIMIT or mime not in native.AUDIO|set(native.VIDEO):
                raise ValueError("Choose one audio or video clip up to 8 MiB for analysis.")
        total += row[0]
        if total>MAX_MESSAGE:
            raise ValueError("Choose up to 24 MiB per message.")
        if row[1] is None:
            pg.execute("UPDATE studio_media SET event_id=%s,position=%s WHERE id=%s",(event,position,key))


def describe(pool, messages, *, db=None):
    items = {m["id"]:m for m in messages if not m.get("held")}
    if items:
        with pool.connection() as pg:
            for eid,key,mime,size in pg.execute("""SELECT event_id,id,mime,size FROM studio_media
                 WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position""",(list(items),)):
                items[eid].setdefault("media",[]).append(dict(id=str(key),mime=mime,size=size))
        if db is not None and any(m.get("media") for m in items.values()):
            from . import cloud_understand
            cloud_understand.describe(db,items,int(time.time()))


@dataclass(frozen=True)
class Preview:
    event: int
    slot: int
    mime: str
    jpeg: bytes
    withheld: bool = False

    def content(self):
        if self.withheld:
            return [dict(type="input_text",text=f"Original recording on message {self.event} unavailable. "
                         "No preview was substituted. Say that you could not inspect it.")]
        if self.mime.startswith("audio/"):
            return [dict(type="input_text",text=f"Audio attachment on message {self.event}. "
                         "You can hear it only if an input_audio part is supplied.")]
        kind = "Video stills (no audio)" if self.mime.startswith("video/") else "Image preview"
        return [{"type":"input_text","text":f"{kind} from message {self.event}, attachment {self.slot+1}"},
                {"type":"input_image","image_url":"data:image/jpeg;base64,"+b64encode(self.jpeg).decode("ascii")}]


def window(path,db=None,actor=None):
    """Fit whole messages before advancing any delivery cursor. Direct and
    group messages on this turn share a preview allowance."""
    if not hasattr(path,"pool"):
        return None
    available = MAX_PREVIEWS
    originals = 1

    def take(rows):
        nonlocal available,originals
        rows = list(rows)
        candidates = [m["id"] for m in rows if m["sender"]=="owner"]
        if candidates:
            with path.pool.connection() as pg:
                counts = dict(pg.execute("""SELECT event_id,count(*) FROM studio_media
                              WHERE size>0 AND event_id=ANY(%s) GROUP BY event_id""",(candidates,)))
            from . import cloud_understand
            grants=cloud_understand.pending(db,actor,list(counts)) if db is not None else {}
            for i,row in enumerate(rows):
                need = counts.get(row["id"],0)
                native=row["id"] in grants
                if need>available or native and not originals:
                    return rows[:i]
                available -= need
                originals -= native
        return rows
    return take


def previews(path, context):
    # Only new, delivered messages. Earlier threads and unrelated people never
    # add images to a request. The normal membership checks run again at send.
    if not hasattr(path,"pool"):
        return []
    posts = [*context["messages"],*(m for g in context.get("group_chats",[]) for m in g["posts"])]
    ids = [m["id"] for m in posts if m.get("body") and not m.get("held_event")]
    if not ids:
        return []
    with path.pool.connection() as pg:
        return [Preview(*row) for row in pg.execute("""SELECT event_id,position,mime,preview FROM studio_media
                 WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position""",(ids,))]
