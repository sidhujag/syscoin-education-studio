"""On-demand preparation for a single operator. Never run this on worker startup."""

from hashlib import sha256
import hmac
import re
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import agent_connector, agent_migration, agent_store, cloud_vault, org_capacity, org_store
from .agent_postgres import Postgres, snapshot_tables


_DOMAIN = b"syscoin-studio/hosted-personal-slots/v1/"
_RECHECK = "Review the current personal profiles again before preparing them."
_CHECK_SLOT = "A profile has changed or already exists. Ask the operator to inspect it. No profiles were replaced."


def _key(service, purpose):
    namespace = service.swarm.db_path.record_namespace.encode("utf-8")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=namespace,
                info=_DOMAIN + purpose).derive(cloud_vault._material(service.config.encryption))


def _sign(key, value):
    return hmac.new(key, agent_store.encode(value).encode("utf-8"), sha256).hexdigest()


def slot(service, actor):
    """Trusted operator recovery only. Neither the location nor the key goes to a client."""
    # Stable under key changes. A changed root must not create a second identity.
    namespace = service.swarm.db_path.record_namespace
    name = sha256(_DOMAIN + agent_store.encode([namespace, agent_store.identifier(actor)]).encode()).hexdigest()
    return Postgres(service.pool, name, _key(service, b"storage"))


def _images(pg, locations):
    """Compare the original encrypted images in one query. Do not restore private data."""
    heads, blocks = snapshot_tables(pg)
    if heads != blocks:
        raise org_store.Conflict(_CHECK_SLOT)
    if not heads:
        return {}
    # Only an untouched first revision can be a paused enrollment. A personal
    # write always changes the header, even when the agent was paused again.
    return dict(pg.execute("""SELECT s.slot, CASE WHEN s.revision=1 THEN
        encode(sha256(s.slot || s.seal || int4send(s.format) || int4send(s.size) ||
            coalesce((SELECT string_agg(int4send(b.ordinal) || int8send(b.revision)
                        || sha256(b.payload), ''::bytea ORDER BY b.ordinal)
                      FROM agent_snapshot_blocks b WHERE b.slot=s.slot), ''::bytea)), 'hex')
        END FROM agent_snapshots s WHERE s.slot=ANY(%s) ORDER BY s.slot FOR SHARE OF s""",
        ([location._slot for location in locations.values()],)))


def _inventory(service, pg, db, actors):
    locations = {actor: slot(service, actor) for actor in actors}
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    prepared = (dict(db.execute("SELECT actor,stamp FROM org_hosted_personal"))
                if "org_hosted_personal" in tables else {})
    connected = ({r[0] for r in db.execute("SELECT actor FROM org_portable_access")}
                 if "org_portable_access" in tables else set())
    space = (db.execute("SELECT id FROM org_portable_space").fetchone()
             if "org_portable_space" in tables else None)
    namespace = pg.execute("SELECT namespace FROM studio_record_namespace WHERE id=1 FOR SHARE").fetchone()
    if not namespace or namespace[0] != service.swarm.db_path.record_namespace:
        raise org_store.Conflict(_RECHECK)
    space = space[0] if space else ""
    images = _images(pg, locations)
    receipt_key = _key(service, b"receipt")
    pristine = {}
    for actor, location in locations.items():
        image, stamp = images.get(location._slot), prepared.get(actor)
        if (actor not in connected and space and image and stamp and
                hmac.compare_digest(_sign(receipt_key, [space, actor, image]), stamp)):
            pristine[actor] = location
    return space, prepared, connected, locations, images, pristine


def _pristine(service, pg, db, actors):
    """Hand off only an untouched paused identity under the creating operator's receipt."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_hosted_personal'").fetchone():
        return {}
    selected=set(actors)
    _, prepared, _, _, _, pristine = _inventory(service, pg, db, selected)
    if selected.intersection(prepared).difference(pristine):
        raise org_store.Conflict(_CHECK_SLOT)
    return pristine


def _inspect(service, pg, db):
    ctl = org_store.settings(db)
    rows = list(db.execute("""SELECT id,name,parent_id,sector,rank,role,region,created_at
        FROM org_members m WHERE active=1 AND NOT EXISTS (
          SELECT 1 FROM org_reading WHERE member_id=m.id) ORDER BY id"""))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_assembly'").fetchone() and db.execute(
            "SELECT 1 FROM org_assembly LIMIT 1").fetchone():
        return dict(members=len(rows),paused=0,missing=0,blocked=0,managed=True,
                    reason="Team formation manages these profiles.",preview=""), {}
    space, prepared, connected, locations, images, pristine = _inventory(
        service, pg, db, (row["id"] for row in rows))
    missing, roster = {}, []
    blocked = 0
    for row in rows:
        actor = row["id"]
        name, prefs, revision, _ = agent_migration._eligible(db, actor, ())
        location = locations[actor]
        stamp = prepared.get(actor)
        roster.append([tuple(row), prefs, revision, stamp])
        if actor not in connected and actor not in prepared and location._slot not in images:
            missing[actor] = (location, name, prefs, revision)
        elif actor not in pristine:
            blocked += 1
    reason = preview = ""
    if ctl["enabled"] or org_capacity.active(db, int(time.time())):
        reason = "Stop the team and let active work finish before preparing profiles."
    elif blocked:
        reason = _CHECK_SLOT
    elif not rows:
        reason = "There are no current full members."
    elif missing:
        preview = _sign(_key(service, b"preview"), [service.config.deployment,
                        ctl["version"], ctl["epoch"], space, roster])
    return dict(members=len(rows), paused=len(rows)-len(missing)-blocked, missing=len(missing),
                blocked=blocked, reason=reason, preview=preview), missing


def status(service):
    """Owner-only preview. Neither reads nor deployment create personal tables."""
    with service.pool.connection() as pg, service.swarm.db_path.org_database() as db:
        return _inspect(service, pg, db)[0]


def _create(location, actor, name, prefs, revision, space):
    # Use the same schema, defaults and device binding as Agent.migrate(notes=()).
    # Set paused in the very first encrypted image. No resume or relay authority.
    origin = dict(space=space, baseline=prefs, revision=revision)
    with agent_store._new(location) as personal:
        personal.execute("""INSERT INTO person(singleton,identity,actor,name,preferences,epoch,paused)
            VALUES(1,?,?,?,?,0,1)""", (uuid4().hex, actor, agent_store.text(name, 200), agent_store.encode(prefs)))
        personal.execute("UPDATE device SET migration=?", (agent_store.encode(origin),))


def change(service, data, *, authorize):
    """The owner route checks login and nonce. Recheck freshness under the writer lock."""
    if (not isinstance(data, dict) or set(data) != {"preview"} or not isinstance(data["preview"], str)
            or not re.fullmatch("[0-9a-f]{64}", data["preview"])):
        raise ValueError(_RECHECK)
    workspace = service.swarm.db_path
    if workspace.pool is not service.pool:
        raise org_store.Conflict(_RECHECK)
    # The workspace, every encrypted store and all receipts share one PG commit.
    # No external request, queue or hosted control change occurs in this transaction.
    with service.pool.connection() as pg, pg.transaction(), workspace.org_database(write=True) as db:
        if authorize() is not True:
            raise PermissionError("Confirm your Google sign-in to prepare personal profiles.")
        before, missing = _inspect(service, pg, db)
        if not hmac.compare_digest(before["preview"], data["preview"]):
            raise org_store.Conflict(before["reason"] or _RECHECK)
        space = agent_connector.install(db)
        db.execute("""CREATE TABLE IF NOT EXISTS org_hosted_personal(
            actor TEXT PRIMARY KEY REFERENCES org_members(id), stamp TEXT NOT NULL)""")
        locations = {}
        try:
            for actor, (location, name, prefs, revision) in missing.items():
                _create(location, actor, name, prefs, revision, space)
                locations[actor] = location
        except FileExistsError:
            raise org_store.Conflict(_CHECK_SLOT) from None
        images = _images(pg, locations)
        key = _key(service, b"receipt")
        for actor, location in locations.items():
            image = images.get(location._slot)
            if not image:
                raise org_store.Conflict(_CHECK_SLOT)
            db.execute("INSERT INTO org_hosted_personal VALUES(?,?)",
                       (actor, _sign(key, [space, actor, image])))
        if authorize() is not True:
            raise PermissionError("Confirm your Google sign-in to prepare personal profiles.")
        return dict(before, paused=before["members"], created=len(missing), missing=0, preview="")
