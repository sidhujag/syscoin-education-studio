"""Owner resource inventory. A reporter can renew only its own presence."""
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPSConnection
import json
import re
import secrets
import time

from cryptography.exceptions import InvalidTag
import psycopg
from psycopg.types.json import Jsonb

from . import cloud_servers as hosts, org_inboxes
from .cloud_vault import Conflict, VaultError, _cipher, _metadata


SERVERS = ("sequencer", "faucet", "explorer")
MAIL = ("agentmail", "botsinbox")
PUBLIC = ("project:x","project:reddit")
PROVIDERS = ("runpod", "clore", *MAIL)
_INVALID = "Cannot authenticate the saved resource inventory."
_DENIED = "Invalid resource enrollment."
_TOKEN = re.compile(r"sr_[A-Za-z0-9_-]{43}")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_KEY = re.compile(r"[A-Za-z0-9._+/-]{16,1000}={0,2}")
_LIMITS = {"cores": 65536, "disk_free_mib": 1 << 44, "disk_total_mib": 1 << 44,
           "ram_available_mib": 1 << 34, "load100": 1 << 30}


def _metrics(values):
    if (not isinstance(values, dict) or set(values) - _LIMITS.keys()
            or any(type(n) is not int or not 0 <= n <= _LIMITS[k] for k,n in values.items())
            or ("disk_free_mib" in values) != ("disk_total_mib" in values)
            or values.get("disk_free_mib",0) > values.get("disk_total_mib",1)
            or not values.get("cores",1) or not values.get("disk_total_mib",1)):
        raise ValueError("Invalid capacity report.")
    return values


def _aad(slot, revision, updated):
    return f"studio-resource-v1:{slot}:{revision}:{updated}".encode("ascii")


def _seal(cipher, slot, revision, updated, value):
    nonce = secrets.token_bytes(12)
    return nonce, cipher.encrypt(nonce, value, _aad(slot, revision, updated))


def _open(cipher, row):
    slot, revision, updated, nonce, sealed = row[:5]
    mail = org_inboxes.provider_name(slot)
    large = slot in PUBLIC or (mail=="agentmail" and ":" in slot)
    if (not (hosts.server(slot) or slot in PROVIDERS or slot in PUBLIC or mail) or revision < 0 or updated < 0
            or len(nonce) != 12 or not 16 <= len(sealed) <= (24576 if hosts.server(slot) else 4112 if large else 1018)):
        raise VaultError(_INVALID)
    value = cipher.decrypt(nonce, sealed, _aad(slot, revision, updated))
    if hosts.server(slot):
        hosts.profile(slot,value)
    return value


@contextmanager
def _database(service, *, reporter=False):
    cipher = _cipher(service.config.encryption)
    try:
        with service.pool.connection() as db:
            if not reporter:
                # Lock before the first catalog lookup. A negative regclass cache
                # from a competing initializer can otherwise outlive the wait.
                db.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_resources'))")
            if db.execute("SELECT to_regclass('studio_resources') IS NULL").fetchone()[0]:
                if reporter:
                    raise PermissionError(_DENIED)
                db.execute("""CREATE TABLE IF NOT EXISTS studio_resources (
                    slot text PRIMARY KEY, revision bigint NOT NULL, updated_at bigint NOT NULL,
                    nonce bytea NOT NULL, sealed bytea NOT NULL,
                    last_seen timestamptz, hostname text NOT NULL DEFAULT '',
                    metrics jsonb NOT NULL DEFAULT '{}')""")
                initialize = SERVERS + PROVIDERS
            else:
                initialize = ()
                if not reporter and not db.execute(
                        "SELECT 1 FROM studio_resources WHERE slot=ANY(%s)", (list(MAIL),)).fetchone():
                    initialize = MAIL
            for slot in initialize:
                db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                                  VALUES(%s,0,0,%s,%s) ON CONFLICT DO NOTHING""",
                               (slot, *_seal(cipher, slot, 0, 0, b"")))
            yield db, cipher
    except InvalidTag:
        raise VaultError(_INVALID) from None
    except psycopg.Error:
        raise VaultError("Cannot access the private resource inventory.") from None


def _inventory(db, cipher):
    servers, providers = {}, {}
    for row in db.execute("""SELECT slot,revision,updated_at,nonce,sealed,
            floor(extract(epoch FROM last_seen))::bigint, hostname,
            last_seen > statement_timestamp() - interval '90 seconds' AND last_seen <= statement_timestamp(), metrics
            FROM studio_resources"""):
        slot, revision, updated, _, _, seen, hostname, online, metrics = row
        if slot in PUBLIC:  # Never reveal, inventory or mask a project OAuth token.
            continue
        value = _open(cipher, row)
        if hosts.server(slot):
            servers[slot] = dict(**hosts.metadata(slot,value),configured=bool(value), revision=revision, updated_at=updated,
                                 last_seen=seen, hostname=hostname, online=bool(value and online),
                                 metrics=_metrics(metrics) if value and online else {})
        else:
            providers[slot] = _metadata(value.decode("ascii") or None, revision, updated)
    if not set(SERVERS) <= servers.keys() or not set(PROVIDERS) <= providers.keys():
        raise VaultError(_INVALID)
    return {"servers": servers, "providers": providers}


def read(service):
    """Owner metadata only. Never expose a reporter verifier or a provider credential."""
    with _database(service) as (db, cipher):
        return _report(service, db, cipher)


def _report(service, db, cipher):
    from . import org_compute, org_store
    result = _inventory(db,cipher)
    with org_store.database(service.swarm.db_path) as org:
        from . import org_fleet
        for slot, in org.execute("SELECT provider FROM org_mail_pool WHERE enabled=?",
                               (org_inboxes.EXISTING_ONLY,)):
            if slot in result["providers"]:
                result["providers"][slot]["existing_only"]=True
        now=int(time.time())
        from . import org_enrollment_signup, org_public
        result["registration"] = org_enrollment_signup.view(org,now,result["providers"])
        for actor,card in result["registration"].items():
            slot="agentmail:"+actor
            if card["status"] in org_enrollment_signup.RESERVED and slot in result["providers"]:
                result["providers"][slot]["hint"]=""
        result["public"] = org_public.view(org,now)
        result["compute"] = org_compute.overview(org,now)
        revisions={key:server["revision"] for key,server in result["servers"].items()}
        for item in org_fleet.inventory(org,now,revisions=revisions):
            if item["slot"] in result["servers"]:
                entry=result["servers"][item["slot"]]
                entry.update({k:item[k] for k in
                    ("available","issue","service","cpu_reason") if k in item})
                if hosts.can_prepare(org,entry,item,now):
                    entry["prepare_cpu"]=True
    return result


def _locked(db, slot):
    row = db.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
                        WHERE slot=%s FOR UPDATE""", (slot,)).fetchone()
    if row is None:
        raise VaultError(_INVALID)
    return row


def capacity(service):
    """Read only server slots. Expose the owner label. Keep network names, login data and keys private."""
    try:
        with _database(service, reporter=True) as (db, cipher):
            rows = db.execute("""SELECT slot,revision,updated_at,nonce,sealed,
                floor(extract(epoch FROM last_seen))::bigint,
                last_seen > statement_timestamp()-interval '90 seconds' AND last_seen <= statement_timestamp(),
                metrics FROM studio_resources WHERE slot=ANY(%s) OR slot LIKE 'server-%%' ORDER BY slot""", (list(SERVERS),))
            rows=list(rows)
            revisions={r[0]:r[1] for r in rows}
            items = [dict(slot=r[0],label=hosts.profile(r[0],value)["label"],observed_at=r[5],
                          recent=bool(r[6]),**(_metrics(r[7]) if r[6] else {}))
                     for r in rows if (value:=_open(cipher,r))]
        from . import org_fleet,org_store
        with org_store.database(service.swarm.db_path) as db:
            latest={x["slot"]:x for x in org_fleet.inventory(db,int(time.time()),revisions=revisions)}
        for item in items:
            state=latest.get(item["slot"],{})
            if item["recent"]:
                item.update({k:state[k] for k in ("available","issue","service","cpu_reason") if k in state})
    except (PermissionError, VaultError, ValueError):
        items = []
    return {"title":"Server capacity reports", "items":items, "sources":[],
            "body":("Named server totals and one-minute load ×100. A missing or old report "
                    "leaves capacity unknown. Only a named service reading describes a service. Available means spare CPU. "
                    + (json.dumps(items, separators=(",",":")) if items else "No reports available."))}


def _probe(slot, key):
    # A single fixed read. Never relay account metadata, keys, headers, URLs or response bodies.
    if slot in MAIL:
        from . import org_botsinbox, org_mail
        try:
            if slot=="botsinbox":
                accounts,_=org_botsinbox._inboxes(key)
                return {"status":"ok","count":sum(bool(v) for v in accounts.values())}
            page=org_mail._request(org_mail.HOST,key,"/v0/inboxes",params={"limit":50})
            return {"status":"ok","count":len(page["inboxes"]),"more":bool(page.get("next_page_token"))}
        except (ValueError, OSError, TypeError, KeyError):
            return {"status":"unavailable"}
    if slot == "runpod":
        host, path, name = "api.runpod.io", "/v2/pods", "pods"
        headers = {"Authorization":"Bearer "+key}
    elif slot == "clore":
        host, path, name = "api.clore.ai", "/v1/my_orders", "orders"
        headers = {"auth":key}
    else:
        raise ValueError("Unknown provider.")
    try:
        with closing(HTTPSConnection(host, timeout=6)) as conn:
            conn.request("GET",path,headers={**headers, "Accept":"application/json"})
            with conn.getresponse() as res:
                if res.status in (401,403):
                    return {"status":"denied"}
                if res.status != 200:
                    return {"status":"unavailable"}
                payload = res.read(1048577)
                if len(payload) > 1048576:
                    return {"status":"unavailable"}
                item = json.loads(payload)
        if (isinstance(item,dict) and isinstance(item.get(name),list)
                and not item.get("error") and item.get("code",0)==0):
            return {"status":"ok", "count":len(item[name]),
                    "more":bool(item.get("pagination",{}).get("hasNextPage"))}
    except Exception:
        pass
    return {"status":"unavailable"}


def _available(service,slot):
    """Under the resource lock, keep an unverified registration key sealed."""
    if org_inboxes.provider_name(slot)=="agentmail" and ":" in slot:
        from . import org_enrollment_signup, org_store
        with org_store.database(service.swarm.db_path) as org:
            if org_enrollment_signup.reserved(org,slot):
                raise Conflict("Finish or review the registration for this member first.")


def edit(service, data):
    """Called only after the portal verifies a fresh owner session."""
    from . import cloud_signup
    slot, action, revision = (data.get(k) for k in ("slot", "action", "revision"))
    if action in cloud_signup.ACTIONS:
        return cloud_signup.manage(service,data)
    if action=="prepare_cpu":
        return hosts.prepare(service,data)
    mail=org_inboxes.provider_name(slot)
    if action in ("identify","connect","update"):
        return hosts.edit(service,data)
    actions = ("pair", "revoke") if hosts.server(slot) else ("save", "remove", "reveal", "check")
    fields = {"slot", "action", "revision"}
    if action == "save":
        fields.add("value")
        if mail=="botsinbox" and "reconnect" in data:
            fields.add("reconnect")
    if action=="pair" and "label" in data:
        fields.add("label")
    if (not (hosts.server(slot) or slot in PROVIDERS or mail) or action not in actions or type(revision) is not int
            or revision < 0 or set(data) != fields):
        raise ValueError("Choose a resource, action and current revision.")
    extra, value, links = {}, b"", None
    if action == "save":
        key = data["value"]
        if (not isinstance(key, str) or not _KEY.fullmatch(key)
                or key.startswith(("-----", "ssh-", "sr_", "sk-", "b3BlbnNzaC1rZXkt"))):
            raise ValueError("Provide one provider API key.")
        value = key.encode("ascii")
        if "reconnect" in data:
            from . import cloud_mail
            links=cloud_mail.verify_links(key,data["reconnect"])
            extra["reconnected"]=len(links)
    if action == "check":
        with _database(service) as (db, cipher):
            _available(service,slot)
            row = _locked(db,slot)
            if revision != row[1] or not (key := _open(cipher,row)):
                raise Conflict("Refresh and choose a saved key.")
        extra["check"] = _probe(mail or slot,key.decode("ascii"))
    with _database(service) as (db, cipher):
        _available(service,slot)
        if mail and ":" in slot and action=="save" and revision==0:
            db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                          VALUES(%s,0,0,%s,%s) ON CONFLICT DO NOTHING""",
                       (slot,*_seal(cipher,slot,0,0,b"")))
        row = _locked(db, slot)
        current = _open(cipher, row)
        if revision != row[1]:
            raise Conflict("The resource changed. Refresh before trying again.")
        if action == "reveal":
            return {**_report(service, db, cipher), "value": current.decode("ascii") or None}
        if action == "check":
            return {**_report(service, db, cipher), **extra}
        if action == "pair":
            # A lost pairing response requires rotation. Only the hash is sealed at rest.
            extra["token"] = "sr_" + secrets.token_urlsafe(32)
            value = sha256(extra["token"].encode("ascii")).digest()
            current_label=hosts.profile(slot,current)["label"]
            name=hosts.label(data.get("label",current_label))
            if name!=slot.title():
                hosts._check_unique(db,cipher,slot,dict(label=name))
                value=json.dumps(dict(label=name,pairing=value.hex())).encode()
        updated = db.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]
        sealed = _seal(cipher, slot, revision+1, updated, value)
        db.execute("""UPDATE studio_resources SET revision=revision+1, updated_at=%s, nonce=%s,
                      sealed=%s, last_seen=NULL, hostname='', metrics='{}' WHERE slot=%s""", (updated, *sealed, slot))
        if mail:
            from . import cloud_mail
            cloud_mail.configure(service.swarm.db_path,slot,revision+1,bool(value),updated,links=links)
        if slot in ("clore","runpod"):
            from . import cloud_rental
            cloud_rental.key_changed(service,slot)
        if hosts.server(slot):
            from . import org_store,org_fleet
            if not value and slot not in SERVERS:
                db.execute("DELETE FROM studio_resources WHERE slot=%s",(slot,))
            with org_store.database(service.swarm.db_path,write=True) as org:
                org_fleet.configure(org,slot,revision+1,hosts.profile(slot,value)["label"] if value else "",updated)
        return {**_report(service, db, cipher), **extra}


def heartbeat(service, data, token):
    """No owner session, workspace access or commands. Trust only the server clock."""
    slot, hostname = data.get("slot"), data.get("hostname", "")
    if (not hosts.server(slot) or not isinstance(hostname, str)
            or (hostname and not _HOST.fullmatch(hostname))):
        raise ValueError("Choose a server and an optional host label.")
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise PermissionError(_DENIED)
    offer = data.get("offer",False)
    if type(offer) is not bool:
        raise ValueError("Invalid capacity report.")
    metrics = _metrics({k:v for k,v in data.items() if k not in ("slot","hostname","offer")})
    with _database(service, reporter=True) as (db, cipher):
        row = _locked(db,slot)
        raw=_open(cipher,row)
        expected = hosts.verifier(slot,raw)
        if not secrets.compare_digest(expected, sha256(token.encode("ascii")).digest()):
            raise PermissionError(_DENIED)
        db.execute("""UPDATE studio_resources SET last_seen=clock_timestamp(), hostname=%s, metrics=%s
                      WHERE slot=%s""", (hostname, Jsonb(metrics), slot))
        from . import org_store,org_fleet
        with org_store.database(service.swarm.db_path,write=True) as org:
            org_fleet.sample(org,slot,row[1],hosts.profile(slot,raw)["label"],int(time.time()),metrics,
                             offer=offer)
    return {"ok": True}


def owned_batch(service, token, data):
    from . import org_store, org_runtime, org_compute
    slot = data.pop("slot",None)
    image = data.pop("image","")
    if not isinstance(image,str) or image and not re.fullmatch(r"sha256:[0-9a-f]{64}",image):
        raise ValueError("Invalid batch image.")
    if not hosts.server(slot) or not _TOKEN.fullmatch(token):
        raise PermissionError()
    with _database(service, reporter=True) as (pg,cipher):
        row = _locked(pg,slot)
        if not secrets.compare_digest(hosts.verifier(slot,_open(cipher,row)),sha256(token.encode("ascii")).digest()):
            raise PermissionError()
        with org_store.database(service.swarm.db_path,write=True) as db:
            now = int(time.time())
            # No offer means no new assignment. The same authenticated host
            # can still return its own in-flight job after becoming busy.
            if not org_compute.installed(db):
                return {"stop":True}
            if not data and not db.execute("""SELECT 1 FROM org_compute_hosts
                 WHERE slot=? AND revision=? AND seen>?""",(slot,row[1],now-90)).fetchone():
                return {"stop":True}
            return org_compute.exchange(db,now,f"{slot}:{row[1]}","cpu",data,
                                        accept=org_runtime.api_authorized(db,service.swarm),image=image)
