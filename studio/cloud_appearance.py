"""Bounded canonical image bytes outside the hot workspace blocks."""
from hashlib import sha256

from . import appearance_bytes as image, org_store as store

STORAGE = 192 * 1024 * 1024


class Assets:
    def __init__(self, pool):
        self.pool = pool

    def reserve(self, key, size, digest, *, retain=None):
        with self.pool.connection() as pg:
            # The outer workspace transaction owns the same connection.
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_appearance_asset(
                id text PRIMARY KEY, size integer NOT NULL, digest text NOT NULL)""")
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_appearance_part(
                id text REFERENCES studio_appearance_asset ON DELETE CASCADE,
                part integer NOT NULL, data bytea NOT NULL, PRIMARY KEY(id,part))""")
            # The workspace transaction has already removed inaccessible seats.
            # Collect only unreferenced assets under that same writer lock.
            if retain is not None:
                pg.execute("DELETE FROM studio_appearance_asset WHERE NOT(id=ANY(%s::text[]))",(list(retain),))
            pg.execute("""INSERT INTO studio_appearance_asset VALUES(%s,%s,%s)
                          ON CONFLICT DO NOTHING""", (key,size,digest))
            if pg.execute("SELECT size,digest FROM studio_appearance_asset WHERE id=%s",(key,)).fetchone() != (size,digest):
                raise store.Conflict("The original image reservation changed.")
            if pg.execute("SELECT coalesce(sum(size),0) FROM studio_appearance_asset").fetchone()[0] > STORAGE:
                raise store.Conflict("Appearance storage is full. Review existing assets.")

    def put(self, key, part, raw):
        with self.pool.connection() as pg:
            row = pg.execute("SELECT size FROM studio_appearance_asset WHERE id=%s",(key,)).fetchone()
            if not row or not raw or part < 0 or len(raw) != min(image.CHUNK,row[0]-part*image.CHUNK):
                raise ValueError("Choose the original image part.")
            pg.execute("INSERT INTO studio_appearance_part VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",(key,part,raw))
            old = pg.execute("SELECT data FROM studio_appearance_part WHERE id=%s AND part=%s",(key,part)).fetchone()
            if not old or bytes(old[0]) != raw:
                raise store.Conflict("This part belongs to different bytes.")

    def part(self, key, index):
        with self.pool.connection() as pg:
            row=pg.execute("SELECT data FROM studio_appearance_part WHERE id=%s AND part=%s",(key,index)).fetchone()
            if not row:
                raise store.Conflict("The original asset part is unavailable.")
            return bytes(row[0])

    def read(self, key):
        with self.pool.connection() as pg:
            row = pg.execute("SELECT size,digest FROM studio_appearance_asset WHERE id=%s",(key,)).fetchone()
            if not row:
                raise store.Conflict("The original asset is unavailable.")
            parts = list(pg.execute("SELECT part,data FROM studio_appearance_part WHERE id=%s ORDER BY part",(key,)))
        raw = b"".join(bytes(p[1]) for p in parts)
        if (any(n != p[0] for n,p in enumerate(parts)) or len(raw) != row[0]
                or sha256(raw).hexdigest() != row[1]):
            raise store.Conflict("Finish the original image upload first.")
        return raw

    def discard(self,key):
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_appearance_asset WHERE id=%s",(key,))


async def endpoint(request, get_service):
    """Only currently visible approved assets; no private proposal or external URL."""
    import re
    from fastapi.responses import Response
    from starlette.concurrency import run_in_threadpool
    from . import cloud, cloud_people, org_appearance, org_people
    if (request.method!="GET" or set(request.query_params)!= {"op","asset"}
            or any(len(request.query_params.getlist(k))!=1 for k in request.query_params)
            or not re.fullmatch("[a-f0-9]{64}",request.query_params.get("asset",""))
            or request.headers.get("sec-fetch-site") not in (None,"same-origin","none")
            or sum(part.strip().split("=",1)[0]==cloud.SESSION
                   for line in request.headers.getlist("cookie") for part in line.split(";"))>1):
        return cloud.error(404,"Appearance unavailable.")
    def load():
        service=get_service()
        session=request.cookies.get(cloud.SESSION)
        user=service.identity.validate(session)
        if not user:
            raise PermissionError()
        with store.database(service.swarm.db_path) as db:
            if service.identity.validate(session)!=user or not org_appearance.visible(db,request.query_params["asset"]):
                raise PermissionError()
            if user.role=="participant" and not org_people.channels(db,cloud_people.actor(user,service)):
                raise PermissionError()
            if user.role not in ("owner","viewer","participant"):
                raise PermissionError()
            return Assets(service.pool).read(request.query_params["asset"])
    try:
        return Response(await run_in_threadpool(load),media_type="image/png",
                        headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
    except (ValueError,PermissionError):
        return cloud.error(404,"Appearance unavailable.")
