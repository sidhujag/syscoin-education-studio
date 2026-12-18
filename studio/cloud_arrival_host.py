"""One trusted operator, one fresh personal store per sponsored applicant.

Only the one-time handoff of a pristine prepared profile shares a database
commit. All enrollment calls use the normal signed exchange outside it.
"""
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
import re
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import agent_arrival, agent_store, cloud_personal_slots, cloud_vault, org_arrivals, org_store
from .agent import Agent
from .agent_postgres import Postgres, StoreError


_DOMAIN = b"syscoin-studio/arrival-operator/v1/"
_STALE = "The approved enrollment is no longer current."
_MISMATCH = "The prepared personal identity or application changed. No replacement was made."
_BOUND = ("id", "reference", "batch", "sponsor", "identity", "public_key")
_HOSTS = """CREATE TABLE IF NOT EXISTS org_arrival_hosts(
    batch TEXT NOT NULL, sponsor TEXT PRIMARY KEY, prepared INTEGER NOT NULL,
    identity TEXT UNIQUE NOT NULL, public_key TEXT UNIQUE NOT NULL, origin TEXT NOT NULL)"""


def _batch(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Choose a valid enrollment batch.")
    return value


def _outside(service):
    if getattr(getattr(service.pool, "local", None), "connection", None) is not None:
        raise org_store.Conflict("Open the operator outside a workspace transaction.")


def _slot(service, batch, sponsor):
    workspace = service.swarm.db_path
    if workspace.pool is not service.pool:
        raise org_store.Conflict(_STALE)
    namespace = workspace.record_namespace
    scope = agent_store.encode([namespace, _batch(batch), agent_store.identifier(sponsor)]).encode()
    # The locator is independent of the encryption key. Rotating or losing
    # the root must fail closed at the existing slot, never create a new one.
    name = sha256(_DOMAIN + b"slot/" + scope).hexdigest()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=namespace.encode(),
               info=_DOMAIN + b"storage").derive(cloud_vault._material(service.config.encryption))
    return Postgres(service.pool, name, key)


def _mark(db, profile):
    public = agent_arrival.seed(db)
    db.execute("CREATE TABLE arrival_operator(profile TEXT NOT NULL, public_key TEXT NOT NULL)")
    db.execute("INSERT INTO arrival_operator VALUES(?,?)", (agent_store.digest(profile), public))
    return public


def _create(location, sponsor, profile):
    # Install the personal key and host marker atomically with the identity.
    # No previous Studio records, authority or migration state are imported.
    with agent_store._new(location) as db:
        db.execute("INSERT INTO person VALUES(1,?,?,?,?,0,1)",
                   (uuid4().hex, sponsor, agent_store.text(profile["name"], 200), "{}"))
        _mark(db, profile)


def _open(location, sponsor, profile=None, binding=None):
    client = Agent(location)
    with client.store() as db:
        if client.actor != sponsor or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='arrival_operator'").fetchone():
            raise org_store.Conflict(_MISMATCH)
        stamp = db.execute("SELECT profile,public_key FROM arrival_operator").fetchone()
        if profile and not db.execute("""SELECT 1 FROM person WHERE paused=1 AND epoch=0
                AND NOT EXISTS(SELECT 1 FROM goals) AND NOT EXISTS(SELECT 1 FROM memories)
                AND NOT EXISTS(SELECT 1 FROM selected) AND NOT EXISTS(SELECT 1 FROM agent_model_runs)""").fetchone():
            raise org_store.Conflict(_MISMATCH)
    if (not stamp or not stamp["public_key"] or
            binding and (client.identity != binding["identity"] or stamp["public_key"] != binding["public_key"]) or
            profile is not None and (client.name != profile["name"] or stamp["profile"] != agent_store.digest(profile))
            or agent_arrival.public_key(client, create=False) != stamp["public_key"]):
        raise org_store.Conflict(_MISMATCH)
    return client, stamp["public_key"]


def _hosts(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_arrival_hosts'").fetchone():
        return {r["sponsor"]:r for r in db.execute("SELECT * FROM org_arrival_hosts")}
    return {}


def _location(service, batch, sponsor, binding):
    if binding and binding["prepared"]:
        return cloud_personal_slots.slot(service, sponsor)
    return _slot(service, binding["origin"] if binding else batch, sponsor)


def agent(service, batch, sponsor):
    """Reopen an existing personal client without creating or granting anything."""
    _outside(service)
    with org_store.database(service.swarm.db_path) as db:
        binding = _hosts(db).get(sponsor)
    if binding and binding["batch"] != batch:
        raise org_store.Conflict(_MISMATCH)
    return _open(_location(service, batch, sponsor, binding), sponsor, binding=binding)[0]


@contextmanager
def _workspace(service, batch, *, active=False, lease=None, write=False):
    from . import cloud_assembly

    def approved(db):
        if active:
            row = cloud_assembly.current(db)
            return row and row["batch"] == batch and row["state"] == "active"
        return (cloud_assembly.enrolling(db, batch) and
                (lease is None or cloud_assembly.current(db)["lease"] == lease))

    with org_store.database(service.swarm.db_path, write=write) as db:
        if not approved(db):
            raise org_store.Conflict(_STALE)
        yield db
        if write and not approved(db):
            raise org_store.Conflict(_STALE)


def _people(db, people):
    roster = {key:(name, role, region or "Global") for key,name,role,region in db.execute(
        """SELECT id,name,role,region FROM org_members m WHERE active AND NOT EXISTS
           (SELECT 1 FROM org_reading r WHERE r.member_id=m.id)""")}
    if not isinstance(people, list) or not roster or len(people) != len(roster):
        raise org_store.Conflict(_STALE)
    profiles = {}
    for person in people:
        if not isinstance(person, dict):
            raise ValueError("Choose an enrollment profile.")
        raw = dict(person)
        sponsor = agent_store.identifier(raw.pop("member", None))
        if sponsor in profiles or roster.get(sponsor) != tuple(raw.get(k) for k in ("name","role","region")):
            raise org_store.Conflict(_STALE)
        profiles[sponsor] = agent_arrival.profile(raw)
        agent_store.text(profiles[sponsor]["name"], 200)
    return profiles


def _rows(db, batch):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_arrivals'").fetchone():
        return {}
    rows = {}
    for row in db.execute("SELECT * FROM org_arrivals WHERE batch=? AND sponsor!=''", (batch,)):
        if row["sponsor"] in rows:
            raise org_store.Conflict(_MISMATCH)
        rows[row["sponsor"]] = row
    return rows


def _matches(row, client, public, profile):
    if (not row or row["identity"] != client.identity or row["public_key"] != public
            or row["state"] not in ("invited","submitted")
            or row["state"] == "submitted" and any(row[k] != v for k,v in profile.items())):
        raise org_store.Conflict(_MISMATCH)


class _Reissued(Exception):
    """A second preparer acquired this same applicant. It owns the new invitation."""


def _transport(access, row, clock):
    def send(request):
        join = request["action"] == "join" and row["state"] == "invited"
        if (not join and request["action"] != "status") or request["reference"] != row["reference"]:
            raise org_store.Conflict(_MISMATCH)
        with access(write=join) as db:
            current = db.execute("SELECT * FROM org_arrivals WHERE id=?", (row["id"],)).fetchone()
            if not current or any(current[k] != row[k] for k in _BOUND):
                raise org_store.Conflict(_MISMATCH)
            if join and (current["state"] != "invited" or current["invite_hash"] != row["invite_hash"]):
                raise _Reissued()
            return org_arrivals.exchange(db, int(clock()), request)
    return send


def _submit(access, row, client, profile, invitation, clock):
    transport = _transport(access, row, clock)
    try:
        receipt = (agent_arrival.join(client, invitation, profile, transport) if invitation
                   else agent_arrival.receipt(client))
    except _Reissued:
        return
    except agent_arrival.Superseded:
        # The reply verified but a concurrent request advanced this client's
        # sequence. Recover by status only, never replay the application.
        receipt = agent_arrival.receipt(client)
    if not receipt:
        try:
            receipt = agent_arrival.call(client, "status", {}, transport)
        except agent_arrival.Superseded:
            return  # A later check owns the local receipt. Recount in Studio.
    if receipt["id"] != row["id"] or receipt["state"] != "submitted":
        raise org_store.Conflict(_MISMATCH)


def _adopt(service, access, batch, profiles):
    # The workspace writer precedes the profile locks, just as it does when
    # preparing profiles. No agent runs, dispatch or cross-store exchange here.
    with service.pool.connection() as pg, pg.transaction(), access(write=True) as db:
        db.execute(_HOSTS)
        unbound = profiles.keys() - _hosts(db).keys()
        verified = cloud_personal_slots._pristine(service, pg, db, unbound)
        for sponsor, location in verified.items():
            with agent_store.database(location, write=True) as personal:
                row = personal.execute("""SELECT identity FROM person WHERE actor=? AND name=?
                    AND epoch=0 AND paused=1""", (sponsor, profiles[sponsor]["name"])).fetchone()
                if not row:
                    raise org_store.Conflict(_MISMATCH)
                public = _mark(personal, profiles[sponsor])
            db.execute("INSERT INTO org_arrival_hosts VALUES(?,?,1,?,?,?)",
                       (batch, sponsor, row["identity"], public, batch))
        return _hosts(db)


def _bind(db, batch, sponsor, client, public, binding):
    if not binding:
        db.execute("INSERT INTO org_arrival_hosts VALUES(?,?,0,?,?,?)",
                   (batch, sponsor, client.identity, public, batch))
        return
    if (client.identity, public) != (binding["identity"], binding["public_key"]):
        raise org_store.Conflict(_MISMATCH)
    old = binding["batch"]
    if old == batch:
        return
    # A new approval may follow an intervening DM or version change. Only
    # the same unpublished application can move. Its signed reference survives.
    if not db.execute("SELECT 1 FROM org_assembly WHERE batch=? AND state='held'", (old,)).fetchone():
        raise org_store.Conflict(_STALE)
    prior = _rows(db, old).get(sponsor)
    if prior:
        if (prior["state"] not in ("invited", "submitted") or prior["member"] or
                prior["identity"] != client.identity or prior["public_key"] != public):
            raise org_store.Conflict(_MISMATCH)
        db.execute("UPDATE org_arrivals SET batch=? WHERE id=?", (batch, prior["id"]))
    db.execute("UPDATE org_arrival_hosts SET batch=? WHERE sponsor=?", (batch, sponsor))


def prepare(service, batch, people, *, clock=time.time, lease=None):
    """Submit exactly the approved roster. Only the assembly decides placement."""
    _outside(service)
    access = partial(_workspace, service, _batch(batch), lease=lease)
    with access() as db:
        profiles = _people(db, people)
        existing = _rows(db, batch)
        hosts = _hosts(db)
        adopt = profiles.keys() - hosts.keys() and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_hosted_personal'").fetchone()
    if adopt:
        hosts = _adopt(service, access, batch, profiles)
    clients = {}
    for sponsor, profile in profiles.items():
        binding = hosts.get(sponsor)
        location = _location(service, batch, sponsor, binding)
        if not binding and sponsor not in existing:
            try:
                _create(location, sponsor, profile)
            except FileExistsError:
                pass  # A prior or concurrent attempt already prepared this slot.
        clients[sponsor] = _open(location, sponsor, profile, binding)

    invitations = {}
    with access(write=True) as db:
        db.execute(_HOSTS)
        hosts = _hosts(db)
        for sponsor, (client, public) in clients.items():
            _bind(db, batch, sponsor, client, public, hosts.get(sponsor))
        rows = _rows(db, batch)
        if rows.keys() - clients.keys() or existing.keys() - rows.keys():
            raise org_store.Conflict(_MISMATCH)
        for sponsor, (client, public) in clients.items():
            row = rows.get(sponsor)
            if row:
                _matches(row, client, public, profiles[sponsor])
                if row["state"] == "submitted":
                    continue
            invitations[sponsor] = org_arrivals.invite(db, int(clock()), batch=batch, sponsor=sponsor,
                                                       identity=client.identity, public_key=public)
        issued = _rows(db, batch)
    for sponsor, (client, _) in clients.items():
        _submit(access, issued[sponsor], client, profiles[sponsor], invitations.get(sponsor), clock)
    with access() as db:
        rows = _rows(db, batch)
        for sponsor, (client, public) in clients.items():
            _matches(rows.get(sponsor), client, public, profiles[sponsor])
        submitted = sum(rows[s]["state"] == "submitted" for s in clients)
        return dict(submitted=submitted, missing=len(clients)-submitted)


def _decisions(db, batch):
    decisions = {}
    for sponsor, row in _rows(db, batch).items():
        state = org_arrivals._state(db, row)
        decisions[sponsor] = {k: row[k] for k in _BOUND}
        decisions[sponsor].update(state=state, member=row["member"] if state == "placed" else "")
    return decisions


def sync(service, batch, *, clock=time.time):
    """Recover a published decision at each sponsored client. Never create a slot."""
    _outside(service)
    access = partial(_workspace, service, _batch(batch), active=True)
    with access() as db:
        rows = _decisions(db, batch)
        hosts = _hosts(db)
    verified = {}
    for sponsor, row in rows.items():
        if row["state"] not in ("placed", "declined", "left"):
            continue
        try:
            binding = hosts.get(sponsor)
            if not binding or binding["batch"] != batch:
                continue
            client, public = _open(_location(service, batch, sponsor, binding), sponsor, binding=binding)
            if client.identity != row["identity"] or public != row["public_key"]:
                continue
            receipt = agent_arrival.receipt(client)
            expected = {k: row[k] for k in ("id", "state", "member")}
            if receipt != expected:
                receipt = agent_arrival.call(client, "status", {}, _transport(access, row, clock))
            if all(receipt[k] == v for k, v in expected.items()):
                verified[sponsor] = row
        except (FileNotFoundError, StoreError, ValueError):
            # Other agents can confirm independently. A missing or damaged
            # client must be recovered, never replaced with a new key.
            continue
    with access() as db:
        current = _decisions(db, batch)
        counts = dict(placed=0, declined=0, missing=len(current))
        for sponsor, row in verified.items():
            if current.get(sponsor) == row:
                if row["state"] != "left":
                    counts[row["state"]] += 1
                counts["missing"] -= 1
        return counts
