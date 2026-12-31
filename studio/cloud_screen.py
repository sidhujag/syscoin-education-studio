"""One volatile, encrypted frame for a requested worker display across API processes."""
import asyncio
from base64 import b64encode
import json
from secrets import token_hex
import time

from . import (call_media, client_media, client_stream, cloud_ring, cloud_voice, cloud_worker_stream,
               org_attendance, org_spoken, org_store as store, org_voice_access)


class _NoScreen(ValueError):
    """This worker has no current screen request."""


def _scope(db, call, request=None):
    if cloud_voice.departed(db, call):
        raise _NoScreen
    row = db.execute("""SELECT request,result FROM org_voice_tools
        WHERE call=%s AND result::jsonb->>'visual'='presentation'
        ORDER BY (result::jsonb->>'visual_order')::bigint DESC NULLS LAST LIMIT 1""", (call["id"],)).fetchone()
    if not row or request is not None and row[0] != request:
        raise _NoScreen
    record = json.loads(row[1])
    if not isinstance(record.get("screen"), str):
        raise _NoScreen
    if call["room"]:
        org_attendance.check(db, call["ticket"], int(time.time()))
        options = call_media.media_options(db, call["actor"])
        # Toggling only the camera leaves the screen on. A regrant cannot revive it.
        if (not options["present"] or options["binding"] != record["binding"]
                or options["grants"]["present"] != record["grant"]):
            raise ValueError
    return record["screen"]


def _active(service, link):
    revision = service.vault.metadata()["revision"]
    with store.database(service.swarm.db_path) as db:
        cloud_worker_stream._seat(db, link)
        if not org_spoken.installed(db):
            raise _NoScreen
        row = db.execute("SELECT ticket FROM org_calls WHERE actor=%s AND status='live'",
                         (link["member"],)).fetchone()
        if not row:
            raise _NoScreen
        call, _ = cloud_voice.current(db, service, row[0], int(time.time()), revision=revision)
        pin = org_voice_access.pinned(db, call)
        if not pin or pin[0] != link["id"]:
            raise ValueError
        return _scope(db, call), "meeting" if call["room"] else "private"


def request(service, link):
    """Inspect this worker's own offer without reserving or disturbing a stream."""
    try:
        scope, audience = _active(service, link)
    except _NoScreen:
        return {}
    return dict(scope=scope, audience=audience)


def _claim(service, link, sender):
    scope, audience = _active(service, link)
    with cloud_ring._db(service) as pg:
        if pg.execute("SELECT to_regclass('studio_screen')").fetchone()[0] is None:
            pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_screen'))")
            pg.execute("""CREATE UNLOGGED TABLE IF NOT EXISTS studio_screen(
                scope text PRIMARY KEY, sender text NOT NULL, frame bytea,
                updated timestamptz NOT NULL DEFAULT clock_timestamp())""")
        pg.execute("DELETE FROM studio_screen WHERE updated<clock_timestamp()-interval '15 seconds'")
        if not pg.execute("""INSERT INTO studio_screen(scope,sender) VALUES(%s,%s)
                            ON CONFLICT DO NOTHING""", (scope, sender)).rowcount:
            raise ValueError
    return scope, audience


def _update(service, link, scope, sender, frame):
    if not isinstance(frame, bytes) or len(frame) > client_stream.SCREEN_BYTES:
        raise ValueError
    jpeg = b64encode(frame).decode("ascii")
    if not client_media._jpeg(jpeg) or _active(service, link)[0] != scope:
        raise ValueError
    packet = cloud_ring._packet(service, (scope, "", sender), "screen", seal={"type": "screen", "jpeg": jpeg})
    with cloud_ring._db(service) as pg:
        if not pg.execute("""UPDATE studio_screen SET frame=%s,updated=clock_timestamp()
                             WHERE scope=%s AND sender=%s""", (packet, scope, sender)).rowcount:
            raise ValueError


def _clear(service, scope, sender):
    with cloud_ring._db(service) as pg:
        pg.execute("DELETE FROM studio_screen WHERE scope=%s AND sender=%s", (scope, sender))


async def publish(socket, service, link):
    sender = token_hex(16)
    scope, audience = await asyncio.to_thread(_claim, service, link, sender)
    try:
        await cloud_worker_stream._send(socket, {"type": "screen", "audience": audience, "scope": scope})
        while True:
            frame = await asyncio.wait_for(socket.receive_bytes(), 10)
            await asyncio.to_thread(_update, service, link, scope, sender, frame)
            await cloud_worker_stream._send(socket, {"type": "accepted"})
    finally:
        await asyncio.shield(asyncio.to_thread(_clear, service, scope, sender))


def _read_scope(service, ticket, request, meeting):
    revision = service.vault.metadata()["revision"]
    with store.database(service.swarm.db_path) as db:
        call, _ = cloud_voice.current(db, service, ticket, int(time.time()), revision=revision)
        if not request or bool(call["room"]) != meeting:
            raise ValueError
        return _scope(db, call, request)


def read(service, ticket, request, *, meeting=False):
    """Read only the current, explicitly requested surface. No replay after a stop."""
    scope = _read_scope(service, ticket, request, meeting)
    with cloud_ring._db(service) as pg:
        if pg.execute("SELECT to_regclass('studio_screen')").fetchone()[0] is None:
            return None
        row = pg.execute("""SELECT sender,frame FROM studio_screen WHERE scope=%s
                         AND updated>clock_timestamp()-interval '2 seconds'""", (scope,)).fetchone()
    if row and row[1]:
        frame = cloud_ring._packet(service, (scope, "", row[0]), "screen", data=row[1])["jpeg"]
        if _read_scope(service, ticket, request, meeting) != scope:
            raise _NoScreen
        return frame
