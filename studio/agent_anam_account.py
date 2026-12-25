"""Actor-local approved renderer connection, never a host-global credential.

The encrypted personal slot owns the account binding and its exact media
inventory. Only trusted host setup or an authenticated creation receipt can
install a media identity. Neither the Studio wire nor prompts carry the key.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from . import agent_cloud, client_live
from .agent_store import digest, encode

_PROVIDER = "anam"


@dataclass(frozen=True, repr=False)
class Account:
    label: str
    organization: str
    key: str
    generation: str = ""

    @property
    def pin(self):
        return digest([_PROVIDER, self.label, self.organization, sha256(self.key.encode()).hexdigest()])

    @property
    def authority(self):
        return digest([self.pin,self.generation])


def _valid_org(organization):
    return isinstance(organization, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", organization)


def _valid_key(key):
    return isinstance(key, str) and re.fullmatch(r"[!-~]{16,1024}", key)


def _tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_anam_account(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        label TEXT NOT NULL, organization TEXT NOT NULL, pin TEXT NOT NULL,
        connection TEXT NOT NULL,generation TEXT NOT NULL,active_grant TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_anam_media(
        identity TEXT PRIMARY KEY, account TEXT NOT NULL, media TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_anam_creation(
        id TEXT PRIMARY KEY, account TEXT NOT NULL, policy TEXT NOT NULL, hosts TEXT NOT NULL)""")


def current(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_anam_account'").fetchone():
        return None
    row = db.execute("SELECT * FROM agent_anam_account").fetchone()
    if not row:
        return None
    key = agent_cloud._read(db,row["label"],_PROVIDER)
    if not _valid_key(key) or not _valid_org(row["organization"]):
        return None
    connection=agent_cloud.connection_generation(db,row["label"],_PROVIDER)
    if not connection or connection!=row["connection"]:
        return None
    account = Account(row["label"],row["organization"],key,row["generation"])
    if account.pin == row["pin"]:
        return account


def _public_safe(account,value):
    raw=encode(value)
    if account.key in raw or sha256(account.key.encode()).hexdigest() in raw:
        raise ValueError("Keep renderer credentials out of public identity fields.")
    return value


def _profile(media):
    profile=client_live.profiles(encode({"local":media}))["local"]
    if client_live.provider(profile)!=_PROVIDER:
        raise ValueError("This account supports only Anam rendering identities.")
    return profile


def remember(db, account, media):
    """Exact approved media, local only. Never select by name or likeness."""
    if current(db) != account:
        raise ValueError("Check the original renderer account.")
    profile = _public_safe(account,_profile(media))
    identity = client_live.media_id(profile)
    db.execute("INSERT OR IGNORE INTO agent_anam_media VALUES(?,?,?)",
               (identity,account.pin,encode(profile)))
    row = db.execute("SELECT account,media FROM agent_anam_media WHERE identity=?",(identity,)).fetchone()
    if tuple(row) != (account.pin,encode(profile)):
        raise ValueError("Check the original approved renderer.")
    return identity


def selected(db, account, identity):
    if not account or not isinstance(identity,str):
        return None
    row = db.execute("SELECT media FROM agent_anam_media WHERE identity=? AND account=?",
                     (identity,account.pin)).fetchone()
    if row:
        profile = _public_safe(account,_profile(json.loads(row["media"])))
        if client_live.media_id(profile) == identity:
            return profile


def _creation(account, operator, value):
    if not isinstance(value,dict) or set(value)!={"policy","source_hosts"}:
        raise ValueError("Approve the original local renderer allowance.")
    policy,hosts=value["policy"],value["source_hosts"]
    if (not isinstance(policy,dict) or set(policy)!={"id","operator","organization","voices","models","limit","expires","scope"}
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}",policy.get("id",""))
            or policy["operator"]!=operator or policy["organization"]!=account.organization
            or policy["scope"]!="worker" or type(policy["limit"]) is not int or not 1<=policy["limit"]<=1000
            or type(policy["expires"]) is not int or policy["expires"]<=0
            or any(not isinstance(policy[k],list) or not 1<=len(policy[k])<=16
                or not all(isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}",v) for v in policy[k])
                or len(set(policy[k]))!=len(policy[k]) for k in ("voices","models"))
            or not isinstance(hosts,list) or not 1<=len(hosts)<=12
            or any(not isinstance(v,str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}",v) for v in hosts)):
        raise ValueError("Approve the exact worker renderer organization and limits.")
    return _public_safe(account,policy), tuple(hosts)


def creation(db, account, grant):
    if not account or not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_anam_creation'").fetchone():
        return None
    row=db.execute("SELECT policy,hosts FROM agent_anam_creation WHERE id=? AND account=?",(grant,account.pin)).fetchone()
    if row:
        policy=json.loads(row["policy"])
        return _creation(account,policy["operator"],dict(policy=policy,source_hosts=json.loads(row["hosts"])))


def active_grant(db,account):
    row=db.execute("SELECT active_grant FROM agent_anam_account WHERE pin=? AND generation=?",
                   (account.pin,account.generation)).fetchone()
    return row["active_grant"] if row else ""


def inventory(db,account,*,canonical_only=True):
    if not account:
        return []
    profiles=[]
    for row in db.execute("SELECT media FROM agent_anam_media WHERE account=? ORDER BY rowid DESC LIMIT 16",(account.pin,)):
        media=_public_safe(account,_profile(json.loads(row["media"])))
        if not canonical_only or "appearance_digest" in media:
            profiles.append(media)
    return profiles


def public(db):
    """Exact public capability projection. Never include key/label/pin/hosts."""
    from time import time
    account=current(db)
    if not account:
        return dict(policy=None,inventory=[])
    active=active_grant(db,account)
    policy=creation(db,account,active)[0] if active else None
    if policy and policy["expires"]<=int(time()):
        policy=None
    return _public_safe(account,dict(policy=policy,inventory=sorted(inventory(db,account),key=encode)))


def configure(agent, label, organization, *, value=None, replace=False, media=None, creation=None):
    """Trusted host API, with explicit replacement and optional existing identity.

    The supplied organization and existing profile are an operator approval,
    not inferred from a key name. A newly created identity instead comes from
    the exact provider's checked creation receipt on this slot.
    """
    agent_cloud._sealed(agent)
    agent_cloud._check(label,_PROVIDER)
    if not _valid_org(organization) or type(replace) is not bool or value is not None and not _valid_key(value):
        raise ValueError("Choose an approved renderer organization and credential.")
    if media is not None:
        media = _profile(media)
    if creation is not None:
        from . import agent_arrival
        operator=agent_arrival.public_key(agent,create=False)
        if not operator:
            raise ValueError("Create this slot's signing identity before approving renderer creation.")
    with agent.store(write=True) as db:
        _tables(db)
        old = db.execute("SELECT * FROM agent_anam_account").fetchone()
        if value is not None:
            agent_cloud._put(db,label,_PROVIDER,value,replace)
        key = agent_cloud._read(db,label,_PROVIDER)
        if not _valid_key(key):
            raise ValueError("Install this slot's renderer credential first.")
        connection=agent_cloud.connection_generation(db,label,_PROVIDER,ensure=True)
        account=Account(label,organization,key)
        _public_safe(account,organization)
        changed=not old or (old["label"],old["organization"],old["pin"],old["connection"])!=(label,organization,account.pin,connection)
        if old and changed and not replace:
            raise ValueError("Explicitly approve replacing this slot's renderer account.")
        from secrets import token_hex
        account=Account(label,organization,key,token_hex(32) if changed else old["generation"])
        active=old["active_grant"] if old and not changed else ""
        if old and changed:
            # New authority must explicitly select its approved media/policy.
            # Retain prior charge ledger and policy receipts for exact readback.
            db.execute("DELETE FROM agent_anam_media")
        if creation is not None:
            policy,hosts=_creation(account,operator,creation)
            prior=db.execute("SELECT account,policy,hosts FROM agent_anam_creation WHERE id=?",(policy["id"],)).fetchone()
            chosen=(account.pin,encode(policy),encode(list(hosts)))
            if prior and tuple(prior)!=chosen:
                raise ValueError("Approve a new allowance ID for changed creation terms.")
            db.execute("INSERT OR IGNORE INTO agent_anam_creation VALUES(?,?,?,?)",(policy["id"],*chosen))
            active=policy["id"]
        db.execute("INSERT OR REPLACE INTO agent_anam_account VALUES(1,?,?,?,?,?,?)",
                   (label,organization,account.pin,connection,account.generation,active))
        if media is not None:
            remember(db,account,media)
    return dict(configured=True,organization=organization)
