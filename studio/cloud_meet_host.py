"""Owner authorization for one paired server or operator-provided Meet host."""
from functools import partial
from unicodedata import normalize
import hashlib
import hmac
import os
import re
import time

from . import cloud_resources, cloud_servers, cloud_vault, org_store
from .cloud_invitation_reader import MEET_DISCONNECTED

_STATES = {"connecting", "busy", "transport", "participant", "audio", "calendar", "connected", "stopped"}
_STALE = "The Meet host changed. Refresh before choosing it again."
_OPERATOR = "operator"
_LABEL = "Agent operator"


def _operator(service):
    """An opt-in transport identity only. Never enroll it as a Studio server."""
    if os.getenv("STUDIO_OPERATOR_MEET") == "1" and service.calendar_reader is not None:
        from . import cloud_operator_live
        route = cloud_operator_live.route()
        if isinstance(route, str) and re.fullmatch(r"[0-9a-f]{64}", route):
            # The version names this transport. The route pins the operator,
            # both connection keys, username and destination without revealing them.
            return _OPERATOR, 1, route


def _read(pg, lock=False):
    return pg.execute("""SELECT revision,slot,server_revision,binding,state,
        floor(extract(epoch FROM seen))::bigint,worker FROM studio_meet_host WHERE id=1"""
        + (" FOR UPDATE" if lock else "")).fetchone() or (0, "", 0, "", "off", None, "")


def _proof(service, revision, row, *, preview=False):
    """Pin workspace, owner, Calendar reader and exact transport enrollment."""
    reader = service.calendar_reader
    if reader is None:
        return ""
    config = service.config
    fields = [service.swarm.db_path.record_namespace, config.owner, config.google_id,
              reader.reader, reader.provider, revision, row[0], row[1],
              row[2] if row[0] == _OPERATOR else hashlib.sha256(bytes(row[4])).hexdigest(),
              ["preview", config.deployment] if preview else ["automatic"]]
    return hmac.new(cloud_vault._material(config.encryption),
                    b"studio/meet-host/v1/" + org_store.compact(fields).encode(), "sha256").hexdigest()


def _valid(service, grant, row):
    revision, slot, version, binding = grant[:4]
    return bool(binding and row and service.calendar_reader is not None
                and (slot == _OPERATOR or cloud_servers.server(slot)) and (slot,version) == tuple(row[:2])
                and hmac.compare_digest(binding, _proof(service,revision,row)))


def _selected(service, pg, grant):
    if grant[1] == _OPERATOR:
        row = _operator(service)
    else:
        row = pg.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
                            WHERE slot=%s""", (grant[1],)).fetchone()
    if _valid(service, grant, row):
        return row


def _label_key(label):
    return " ".join(normalize("NFKC", label).casefold().split())


def _distinguish(options):
    """Compare the final names shown in the chooser, including added descriptions."""
    groups = {}
    for item in options:
        groups.setdefault(_label_key(item["label"]), []).append(item)
    for rows in groups.values():
        if len(rows) < 2:
            continue
        # Slots are unique and already public to this chooser. A server name
        # cannot contain '#'. Extend the short tag until every choice differs.
        slots = {row["slot"] for row in rows}
        width = next(n for n in range(4, max(map(len, slots)) + 1)
                     if len({slot[-n:] for slot in slots}) == len(slots))
        for row in rows:
            row["label"] += " · #" + row["slot"][-width:]


def _view(service, pg, cipher):
    grant = _read(pg)
    revision, slot, _, _, state, seen, worker = grant
    options = []
    selected = False
    for row in pg.execute("""SELECT slot,revision,updated_at,nonce,sealed
                           FROM studio_resources WHERE revision>0 ORDER BY slot"""):
        if not cloud_servers.server(row[0]):
            continue
        meta = cloud_servers.metadata(row[0], cloud_resources._open(cipher,row))
        if meta["mode"] != "ssh":
            continue
        if _valid(service,grant,row):
            selected = True
        options.append(dict(slot=row[0], label=meta["label"], proof=_proof(service,revision,row,preview=True)))
    if operator := _operator(service):
        selected = selected or _valid(service, grant, operator)
        for option in options:
            if _label_key(option["label"]) == _label_key(_LABEL):
                option["label"] += " · Paired server"
        options.append(dict(slot=_OPERATOR, label=_LABEL,
                            proof=_proof(service, revision, operator, preview=True)))
    _distinguish(options)
    if slot:
        if not selected:
            state = "changed"
        elif not seen or seen <= time.time()-60 or worker.partition(":")[2] != service.config.deployment:
            state = "waiting"
    return dict(revision=revision,slot=slot,options=options,state=state,
                reader=service.calendar_reader is not None,seen=seen)


def status(service):
    with cloud_resources._database(service) as (pg, cipher):
        return _view(service, pg, cipher)


def change(service, data, *, authorize):
    """No host or shell string comes from a member or an API caller."""
    action = data.get("action")
    if (action not in ("auto","disable") or type(data.get("revision")) is not int
            or set(data) != ({"action","revision","slot","proof"} if action=="auto" else {"action","revision"})):
        raise ValueError("Choose a Meet host or disable attendance.")
    with cloud_resources._database(service) as (pg, cipher):
        grant = _read(pg, True)
        revision, prior = grant[:2]
        if data["revision"] != revision:
            raise cloud_vault.Conflict(_STALE)
        if action == "auto":
            slot = data["slot"]
            if (prior or not (slot == _OPERATOR or cloud_servers.server(slot)) or not service.calendar_reader
                    or not isinstance(data["proof"], str) or not data["proof"].isascii()):
                raise cloud_vault.Conflict(_STALE)
            row = _operator(service) if slot == _OPERATOR else cloud_resources._locked(pg, slot)
            if (not row or not hmac.compare_digest(data["proof"], _proof(service,revision,row,preview=True))
                    or slot != _OPERATOR and cloud_servers.metadata(slot,cloud_resources._open(cipher,row))["mode"]!="ssh"):
                raise cloud_vault.Conflict(_STALE)
            version, binding, state = row[1], _proof(service,revision+1,row), "waiting"
        else:
            if not prior:
                raise cloud_vault.Conflict(_STALE)
            slot, version, binding, state = "", 0, "", "off"
        if not authorize():
            raise PermissionError()
        if slot == _OPERATOR and (row != _operator(service)
                or not hmac.compare_digest(data["proof"], _proof(service, revision, row, preview=True))):
            raise cloud_vault.Conflict(_STALE)
        pg.execute("""INSERT INTO studio_meet_host(id,revision,slot,server_revision,binding,state)
            VALUES(1,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,
            slot=excluded.slot,server_revision=excluded.server_revision,binding=excluded.binding,
            state=excluded.state,seen=NULL,worker=''""", (revision+1,slot,version,binding,state))
        if not slot:
            _receipt(pg,MEET_DISCONNECTED,False)
        return _view(service,pg,cipher)


def current(service):
    """Never keep the resource transaction open across SSH or Calendar calls."""
    with service.pool.connection() as pg:
        # Avoid bootstrapping resource tables in an unconfigured worker.
        grant = _read(pg)
        if not grant[1]:
            return
        if row := _selected(service, pg, grant):
            if row[0] == _OPERATOR:
                return grant[3], dict(operator=True, route=row[2])
            info = cloud_servers.profile(row[0],cloud_resources._open(cloud_vault._cipher(service.config.encryption),row))
            if "private" in info:
                return grant[3], info


def _receipt(pg, deployment, ok):
    pg.execute("""INSERT INTO studio_calendar_check VALUES(1,clock_timestamp(),%s,%s)
        ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,deployment=excluded.deployment,
        ok=excluded.ok""", (deployment,ok))


def observed(service,binding,state,*,attempt="direct",released=None):
    if state not in _STATES or not binding:
        return
    with service.pool.connection() as pg:
        grant = _read(pg,True)
        # A health callback can wait for a connection longer than its SSH
        # channel lives. Check after acquiring the same lock as disconnect.
        if grant[3] != binding or (released is not None and released.is_set()):
            return
        if not _selected(service, pg, grant):
            _receipt(pg,MEET_DISCONNECTED,False)
            return
        # One connection per attempt, even for workers on the same build.
        # A replacement can publish real Calendar observations only after
        # obtaining the host lease. The old attempt cannot undo those on exit.
        worker=attempt+":"+service.config.deployment
        # A live negative poll owns an active lease. A Calendar setup
        # failure arrives after releasing it and is a terminal receipt.
        live_poll=state=="connected" or (state=="calendar" and released is not None)
        protected=grant[4] in ("connected","calendar") and grant[5] and time.time()-grant[5]<60
        if protected and not live_poll and (grant[6]!=worker or state in ("busy","connecting")):
            return
        if released is not None and released.is_set():
            return
        pg.execute("""UPDATE studio_meet_host SET seen=clock_timestamp(),state=%s,worker=%s
                      WHERE id=1""",(state,worker))
        if state not in ("busy","connecting"):
            _receipt(pg, MEET_DISCONNECTED if state=="stopped" else service.config.deployment, state=="connected")


def run(service):
    from . import cloud_meet_link
    cloud_meet_link.run_worker(service, service.swarm.org_shutdown,
                               partial(current,service),partial(observed,service))
