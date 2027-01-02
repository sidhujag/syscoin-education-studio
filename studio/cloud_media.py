"""Private chat attachments. Visual previews by default, per-message consent for an original.

Keep large binary chunks out of the hot workspace blocks. Linking files and recording
the message share a Postgres transaction, including on a lost-receipt retry.
"""
from base64 import b64decode, b64encode
from hashlib import sha256
from uuid import UUID

from . import org_store, pg_org, client_files
from .client_media import MAX_FILES, MAX_MESSAGE, MAX_PREVIEW, _valid

CHUNK = client_files.CHUNK
STORAGE = 192 * 1024 * 1024
class UploadExpired(ValueError):
    """The browser can safely resume from the first chunk with the same receipt."""


class StorageFull(ValueError):
    pass


def usage(pg):
    reserved=pg.execute("""SELECT coalesce(sum(size+octet_length(preview)),0) FROM studio_media
                WHERE size>0 AND (event_id IS NOT NULL OR created>=now()-interval '1 day')""").fetchone()[0]
    return dict(bytes=reserved,limit=STORAGE)


def install(db):
    db.execute("""CREATE TABLE studio_media(
        id uuid PRIMARY KEY, mime text NOT NULL, size integer NOT NULL, preview bytea NOT NULL,
        created timestamptz NOT NULL DEFAULT now(), event_id bigint, position integer,
        filename text NOT NULL DEFAULT '', checksum text NOT NULL DEFAULT '', uploader text NOT NULL DEFAULT 'owner',
        UNIQUE(event_id,position))""")
    db.execute("""CREATE TABLE studio_media_chunk(
        id uuid REFERENCES studio_media ON DELETE CASCADE, part integer, data bytea NOT NULL,
        PRIMARY KEY(id,part))""")
    # Retained zero-byte receipts must not expand quota reads.
    db.execute("""CREATE INDEX studio_media_live_reservations
                ON studio_media(size) WHERE size>0""")


def _key(value):
    if not isinstance(value,str) or str(UUID(value))!=value:
        raise ValueError("Invalid file.")
    return UUID(value)


def _upload(pg, key, part, data, *, uploader='owner'):
    is_document = not part and "filename" in data
    expected = {"id","part","data"} | (({"mime","size","filename","sha256"} if is_document
                else {"mime","size","preview"}) if not part else set())
    if set(data)!=expected:
        raise ValueError("Invalid file fields.")
    payload = b64decode(data["data"],validate=True)
    if not part:
        size = org_store.integer(data["size"],1,MAX_MESSAGE,"file size")
        mime = data["mime"]
        filename, checksum = "", ""
        if is_document:
            filename, checksum = client_files.document(data["filename"],mime,data["sha256"]),data["sha256"]
            preview = b""
        else:
            if uploader!='owner':
                raise ValueError("Choose an inert document.")
            preview = b64decode(data["preview"],validate=True)
            poster=(_valid("image/jpeg",preview) and preview.endswith(b"\xff\xd9"))
            if (not _valid(mime,payload) or len(preview)>MAX_PREVIEW or
                    (bool(preview) if mime.startswith("audio/") else not poster)):
                raise ValueError("Choose a supported photo or clip.")
        # Reserve the whole length once. An interrupted send cannot fill the
        # database by claiming a short length and uploading higher indexes.
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_media'))")
        pg.execute("DELETE FROM studio_media WHERE event_id IS NULL AND created < now()-interval '1 day'")
        pg.execute("""INSERT INTO studio_media(id,mime,size,preview,filename,checksum,uploader)
                   VALUES(%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(id) DO NOTHING""",(key,mime,size,preview,filename,checksum,uploader))
        if usage(pg)["bytes"]>STORAGE:
            raise StorageFull()
    row = pg.execute("""SELECT size,event_id,mime,preview,filename,checksum FROM studio_media WHERE id=%s AND uploader=%s
                AND (event_id IS NOT NULL OR created>=now()-interval '1 day') FOR UPDATE""",(key,uploader)).fetchone()
    if not row:
        raise UploadExpired()
    if (uploader!='owner' and not row[4] or len(payload)!=min(CHUNK,row[0]-part*CHUNK) or not payload
            or not part and (row[0],row[2],bytes(row[3]),row[4],row[5])!=(size,mime,preview,filename,checksum)):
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
    pg_org.fence(pg, "media", event)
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
        if not db.execute("SELECT 1 FROM org_chat_log WHERE event_id=%s",(event,)).fetchone():
            raise ValueError("Unavailable attachment.")
        row = pg.execute("""SELECT CASE WHEN %s=-1 THEN f.preview ELSE p.data END FROM studio_media f
                      LEFT JOIN studio_media_chunk p ON p.id=f.id AND p.part=%s
                      WHERE f.id=%s AND event_id=%s""",(part,part,key,event)).fetchone()
        if not row or not row[0]:
            raise ValueError("Unavailable attachment.")
        return {"data":b64encode(row[0]).decode("ascii")}


def upload_document(pg, data, uploader):
    key = _key(data["id"])
    part = org_store.integer(data["part"],0,(MAX_MESSAGE-1)//CHUNK,"part")
    if not part and "filename" not in data:
        raise ValueError("Choose an inert document.")
    _upload(pg,key,part,data,uploader=uploader)
    return {"ok":True}


def classify(pg, ids, *, uploader='owner'):
    """Classify only newly staged uploads belonging to the acting placement."""
    if not isinstance(ids,list) or not 1<=len(ids)<=MAX_FILES or len(set(ids))!=len(ids):
        raise ValueError("Choose up to four files.")
    keys=[_key(key) for key in ids]
    rows=list(pg.execute("""SELECT mime,filename FROM studio_media WHERE id=ANY(%s)
              AND uploader=%s AND event_id IS NULL AND size>0 ORDER BY id FOR UPDATE""",(keys,uploader)))
    if len(rows)!=len(keys) or uploader!='owner' and any(not row[1] for row in rows):
        raise ValueError("Choose current attachments you uploaded.")
    return [row[0] for row in rows if not row[1]]


def bind(pg, ids, event, *, uploader='owner'):
    if not isinstance(ids,list) or not 1<=len(ids)<=MAX_FILES or len(set(ids))!=len(ids):
        raise ValueError("Choose up to four files.")
    total = 0
    keys = [_key(i) for i in ids]
    for key in sorted(keys):
        position = keys.index(key)
        row = pg.execute("""SELECT size,event_id,position,(SELECT count(*) FROM studio_media_chunk
                         WHERE id=f.id),filename,checksum FROM studio_media f WHERE id=%s AND uploader=%s
                         AND (event_id IS NOT NULL OR created>=now()-interval '1 day') FOR UPDATE""",(key,uploader)).fetchone()
        if not row:
            raise UploadExpired()
        if (row[3]!=(row[0]+CHUNK-1)//CHUNK or
                row[1] is not None and row[1:3]!=(event,position)):
            raise ValueError("Finish uploading this attachment first.")
        total += row[0]
        if total>MAX_MESSAGE:
            raise ValueError("Choose up to 24 MiB per message.")
        if row[1] is None:
            if row[4]:
                checksum=sha256()
                for (part,) in pg.execute("SELECT data FROM studio_media_chunk WHERE id=%s ORDER BY part",(key,)):
                    checksum.update(part)
                if checksum.hexdigest()!=row[5]:
                    raise ValueError("The file did not match its checksum.")
            elif uploader!='owner':
                raise ValueError("Choose an inert document.")
            pg.execute("UPDATE studio_media SET event_id=%s,position=%s WHERE id=%s",(event,position,key))


def describe(pool, messages):
    items = {m["id"]:m for m in messages}
    if items:
        with pool.connection() as pg:
            for eid,slot,key,mime,size,filename,checksum in pg.execute(
                    """SELECT event_id,position,id,mime,size,filename,checksum FROM studio_media
                       WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position""",(list(items),)):
                item=dict(id=str(key),mime=mime,size=size)
                if filename:
                    item.update(filename=filename,sha256=checksum,slot=slot)
                items[eid].setdefault("media",[]).append(item)
