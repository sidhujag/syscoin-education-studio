"""Operator-approved independent workers. Keep every private slot on the operator's host."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import time

from . import agent_arrival as wire, agent_cloud, agent_inference as models, agent_model_pool
from . import agent_onboarding, agent_store, client_botsinbox as bots, client_invites
from .agent import Agent
from .agent_store import digest, encode, identifier


_HELD = "Check the operator's hiring approval and the original worker."
_INBOX = "Check provisioning on the original BotsInbox account. Do not create another inbox."
_UNUSED = ("expired", "unused")
_TERMINAL = ("declined", "left", *_UNUSED)


@dataclass(frozen=True, repr=False)
class Settings:
    parent: str
    origin: str
    max_agents: int
    mode: str = "private"
    label: str = "Shared worker host"
    audience: tuple = ()
    sender: str = ""
    key_env: str = ""
    grants: tuple = ()
    memory: bool = False
    voice: bool = False
    live_route: str = ""
    resources: bool = False
    owner_resources: bool = False
    participate: int | None = 0
    allow_paid_participation: bool = False
    oversee_participation: bool = False
    self_start: bool = False
    voice_socket: bool = False
    continuation: dict | None = None


def _grant(item):
    from .agent_models import capabilities
    if not isinstance(item, dict):
        raise ValueError(_HELD)
    cap = capabilities(item.get("route"))
    models._id(cap["model"])
    fields = {"route"}
    if item.get("provider_managed") is not True or "calls" in item:
        fields.add("calls")
    if cap["provider"] == "llama":
        if "port" in item:
            fields.add("port")
            if type(item["port"]) is not int or not 1 <= item["port"] <= 65535:
                raise ValueError(_HELD)
    elif cap["provider"] in ("openai", "anthropic"):
        fields.update(("pool", "input_rate", "output_rate"))
        fields.update({"peer_calls", "peer_budget_micros"} & item.keys())
        identifier(item.get("pool"))
        fields.add("provider_managed" if item.get("provider_managed") is True else "budget_micros")
    else:
        raise ValueError(_HELD)
    fields.update(name for name in models.OPTIONAL_TOOLS if name in item)
    tools = models.operator_tools(item["route"], item)
    if "efforts" in item:
        fields.add("efforts")
        values = item["efforts"]
        if (not isinstance(values, list) or not values or not all(v in cap["efforts"] for v in values)
                or len(set(values)) != len(values)):
            raise ValueError(_HELD)
    if set(item) != fields:
        raise ValueError(_HELD)
    for key in fields & {"calls", "input_rate", "output_rate", "budget_micros"}:
        models._positive(item[key])
    result = {k:v for k,v in item.items() if k not in models.OPTIONAL_TOOLS}
    result.setdefault("calls", None)
    models.peer_terms(True, result.get("input_rate"), result["calls"], result.get("budget_micros"),
                      result.get("peer_calls"), result.get("peer_budget_micros"))
    if tools:
        result["tools"] = tools
    if "pool" in result:
        result["key_env"] = agent_model_pool.reference(result.pop("pool"))
    return result


def config(path):
    """Read operator approvals. Secret values come from host adapters."""
    from .agent_cli import _read
    from .client_provider import _unique
    data = json.loads(_read(Path(path)), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError(_HELD)
    required = {"parent", "studio", "max_agents"}
    optional = {"mode", "grants", "memory", "participate", "allow_paid_participation", "live_route", "self_start",
                "oversee_participation", "label", "audience", "resources", "owner_resources", "voice", "voice_socket", "continuation"}
    mode = data.get("mode", "private")
    if mode == "email":
        required.update(("sender", "key_env"))
        if not isinstance(data.get("key_env"), str) or not re.fullmatch(
                r"AGENT_INVITE_[A-Z0-9_]{1,64}", data["key_env"]):
            raise ValueError(_HELD)
        data["sender"] = client_invites.normalize(data.get("sender"))
    if mode not in ("email", "private") or not required <= set(data) <= required | optional:
        raise ValueError(_HELD)
    keys = data.get("audience", [])
    if (not isinstance(keys, list)
            or not all(isinstance(k, str) and re.fullmatch(r"[0-9a-f]{64}", k) for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError(_HELD)
    data["audience"] = tuple(sorted(keys))
    if "label" in data:
        label = agent_store.text(data["label"], 320)
        if len(label) > 80 or label.strip() != label or not label.isprintable() or "join1_" in label:
            raise ValueError(_HELD)
    identifier(data["parent"])
    data["origin"] = wire.https(data.pop("studio")).studio_origin
    grants = data.get("grants", [])
    if type(grants) is not list or len(grants) > 100:
        raise ValueError(_HELD)
    data["grants"] = tuple(_grant(item) for item in grants)
    # Only the explicit word grants ongoing work. Absent is off and JSON null is invalid.
    participation = data.get("participate", 0)
    if participation == "ongoing":
        data["participate"] = None
    elif type(participation) is not int or not 0 <= participation <= 5000:
        raise ValueError(_HELD)
    cfg = Settings(**data)
    # The same local standing allowance used by ordinary workers can be
    # supplied with the host's one reviewed onboarding profile. It grants no
    # model, payer or action outside the already approved routes.
    if "continuation" in data:
        from . import agent_iterative as loop, agent_observation_turn as attention
        from .agent_models import capabilities
        spec=cfg.continuation
        required={"route","effort","steps","budget_micros"}
        if (not isinstance(spec,dict) or not required<=set(spec)<=required|{"owned_actions","public_actions","studio_actions","observation_sources","observation_wake"}
                or not isinstance(spec["route"],str) or not isinstance(spec["effort"],str)
                or type(spec["steps"]) is not int or not 1<=spec["steps"]<=loop._MAX_STEPS
                or type(spec["budget_micros"]) is not int or not 0<=spec["budget_micros"]<=loop._MAX_MONEY):
            raise ValueError(_HELD)
        route=next((g for g in cfg.grants if g["route"]==spec["route"]),None)
        if (not route or spec["effort"] and spec["effort"] not in route.get("efforts",capabilities(spec["route"])["efforts"])
                or "key_env" in route and not spec["budget_micros"]):
            raise ValueError(_HELD)
        from . import agent_owned_actions, agent_public_scope, agent_studio_turn
        for key,allowed in (("owned_actions",agent_owned_actions.ACTIONS),("public_actions",agent_public_scope.ACTIONS)):
            values=spec.get(key,[])
            if (type(values) is not list or any(type(v) is not str or v not in allowed for v in values)
                    or len(set(values))!=len(values)):
                raise ValueError(_HELD)
        if not agent_public_scope.compatible(spec.get("public_actions",[]),spec.get("owned_actions",[])):
            raise ValueError(_HELD)
        attention.sources(spec)
        attention.wake_enabled(spec)
        agent_studio_turn.capabilities(spec)
    if cfg.live_route != "":
        from .agent_models import capabilities
        if not cfg.voice or capabilities(cfg.live_route)["provider"] != "openai":
            raise ValueError(_HELD)
        models._id(cfg.live_route.partition(":")[2])
    if (len({g["route"] for g in cfg.grants}) != len(cfg.grants)
            or type(cfg.max_agents) is not int or not 1 <= cfg.max_agents <= 99
            or not all(type(v) is bool for v in (cfg.memory, cfg.voice, cfg.resources, cfg.owner_resources, cfg.self_start,
                                                 cfg.oversee_participation, cfg.allow_paid_participation, cfg.voice_socket))
            or cfg.voice_socket and not cfg.live_route
            or cfg.self_start and (cfg.mode != "private" or not cfg.grants)
            or cfg.resources and cfg.owner_resources
            or (cfg.resources or cfg.owner_resources or cfg.participate != 0) and not cfg.grants
            or cfg.participate == 0 and (cfg.oversee_participation or cfg.allow_paid_participation)):
        raise ValueError(_HELD)
    return cfg


def _terms(cfg):
    # Changing capacity never rearms a child or releases an older reservation.
    approval = asdict(cfg)
    if cfg.continuation is None:
        approval.pop("continuation")  # Existing reservations retain their exact approval.
    # Voice and self-introduction are separate approvals pinned at reservation.
    for key in ("max_agents", "label", "audience", "voice", "live_route", "self_start", "voice_socket"):
        del approval[key]
    return digest(approval)


def _parent(agent, cfg):
    agent_cloud._sealed(agent)
    if agent.path.name != cfg.parent:
        raise ValueError(_HELD)


def _authority(db, cfg):
    link = wire._link(db)
    pause, epoch = db.execute("SELECT paused,epoch FROM person").fetchone()
    if (pause or not link or link["origin"] != cfg.origin or not link["member"]
            or link["state"] != "placed" or not link["id"]):
        raise ValueError(_HELD)
    return link["workspace"], link["reference"], epoch


def _sponsored(db, cfg, row, transport):
    """Bind this turn to the original placement, pause epoch and existing grants."""
    approval = _authority(db, cfg)
    workspace, reference, _ = approval
    if workspace != row["workspace"] or not db.execute(
            "SELECT 1 FROM operator_start WHERE reference=?", (reference,)).fetchone():
        raise ValueError(_HELD)
    grants = {g[0] for g in db.execute("SELECT generation FROM agent_model_grants WHERE actor=?",
                                      (row["actor"],))}

    def current(tx, grant=None):
        try:
            return _authority(tx, cfg) == approval and (grant is None or grant["generation"] in grants)
        except ValueError:
            return False

    return wire._bound(transport, dict(workspace=workspace, reference=reference)), current


def _slots(db, *, placed_only=False, only=None):
    if only is not None and not only:
        return []
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_hires'").fetchone():
        return []
    where = ["state='placed'"] if placed_only else []
    args = ()
    if only is not None:
        where.append("slot IN (SELECT value FROM json_each(?))")
        args = (encode(sorted(only)),)
    return db.execute("SELECT * FROM operator_hires"+(" WHERE "+" AND ".join(where) if where else "")+" ORDER BY rowid",args).fetchall()

def _slot(db, operation):
    if isinstance(operation, str) and db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_hires'").fetchone():
        row = db.execute("SELECT * FROM operator_hires WHERE operation=?", (operation,)).fetchone()
        return row if row and row["operation"] == operation else None


def _capacity(cfg, used):
    return dict(mode=cfg.mode, max_agents=cfg.max_agents, used=used,
                remaining=max(0, cfg.max_agents - used))


def summary(agent, cfg):
    """Local operator diagnostics. Exclude these private slot names from model and Studio messages."""
    _parent(agent, cfg)
    with agent.store() as db:
        slots = [dict(slot=r["slot"], name=json.loads(r["profile"])["name"], state=r["state"])
                 for r in _slots(db)]
    return dict(_capacity(cfg, sum(s["state"] not in _UNUSED for s in slots)), slots=slots)


def capacity(agent, cfg):
    """The host offers only aggregate capacity, never its private slot history."""
    _parent(agent, cfg)
    with agent.store() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_hires'").fetchone():
            return _capacity(cfg, 0)
        used, valid = db.execute("""SELECT count(*) FILTER (WHERE state NOT IN (?,?)),
            coalesce(min(CASE WHEN json_valid(profile)
                THEN json_type(profile,'$.name') IS NOT NULL ELSE 0 END),1)
            FROM operator_hires""", _UNUSED).fetchone()
        if not valid:
            raise ValueError(_HELD)
    return _capacity(cfg, used)


def _current(current):
    if current() is not True:
        raise ValueError(_HELD)


def _pins(cfg):
    pins = []
    for grant in cfg.grants:
        if "key_env" in grant:
            _, pin = agent_model_pool.resolve(grant["key_env"], grant["route"])
            if not pin:
                raise ValueError(_HELD)
            pins.append(pin)
    return digest(pins)


class Capacity(ValueError):
    """The whole job cannot fit in this operator's remaining allowance."""


def _reserve_many(agent, cfg, people, current):
    """Atomically admit a whole request before creating identities or inboxes."""
    _parent(agent, cfg)
    account = ""
    if cfg.mode == "email":
        if not (key := os.environ.get(cfg.key_env)):
            raise ValueError(_INBOX)
        account = digest(key)
    profiles = {}
    for op, profile in people:
        profile = wire.profile(profile)
        agent_store.text(profile["name"], 200)
        profiles[identifier(op)] = encode(profile)
    if not profiles or len(profiles) != len(people):
        raise ValueError(_HELD)
    terms = _terms(cfg)
    _current(current)
    with agent.store(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS operator_hires(
            operation TEXT PRIMARY KEY, terms TEXT NOT NULL, workspace TEXT NOT NULL, parent_ref TEXT NOT NULL,
            epoch INTEGER, profile TEXT NOT NULL, slot TEXT UNIQUE, actor TEXT UNIQUE, state TEXT NOT NULL,
            tenant TEXT, pools TEXT NOT NULL, voice INTEGER NOT NULL, inbox TEXT DEFAULT '',
            identity TEXT DEFAULT '', public_key TEXT DEFAULT '', live_route TEXT DEFAULT '',
            self_start INTEGER NOT NULL DEFAULT 0, voice_socket INTEGER NOT NULL DEFAULT 0)""")
        workspace, reference, epoch = _authority(db, cfg)
        reserved = {r["operation"]:r for r in db.execute(
            "SELECT * FROM operator_hires WHERE operation IN (SELECT value FROM json_each(?))",
            (encode(list(profiles)),))}
        new = profiles.keys() - reserved.keys()
        if new and db.execute("SELECT count(*) FROM operator_hires WHERE state NOT IN (?,?)",
                              _UNUSED).fetchone()[0] + len(new) > cfg.max_agents:
            raise Capacity(_HELD)
        pins = _pins(cfg) if new else None
        for operation, profile in profiles.items():
            if prior := reserved.get(operation):
                if ((prior["workspace"], prior["parent_ref"]) != (workspace, reference)
                        or prior["terms"] != terms or prior["profile"] != profile
                        or bool(prior["self_start"]) != cfg.self_start
                        or prior["tenant"] != account or prior["state"] in _TERMINAL):
                    raise ValueError(_HELD)
                # Only a fresh authorization on the same signed placement can
                # pick up an interrupted reservation after an operator resume.
                if prior["epoch"] != epoch:
                    db.execute("UPDATE operator_hires SET epoch=? WHERE operation=?", (epoch, operation))
                    reserved[operation] = db.execute("SELECT * FROM operator_hires WHERE operation=?",
                                                     (operation,)).fetchone()
                continue
            db.execute("""INSERT INTO operator_hires(operation,terms,workspace,parent_ref,epoch,profile,
                          slot,actor,state,tenant,pools,voice,live_route,self_start,voice_socket)
                          VALUES(?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?)""",
                       (operation, terms, workspace, reference, epoch, profile,
                        "hire-" + token_hex(16), token_hex(16), account, pins, cfg.voice, cfg.live_route,
                        cfg.self_start, cfg.voice_socket))
            reserved[operation] = db.execute("SELECT * FROM operator_hires WHERE operation=?", (operation,)).fetchone()
        return [reserved[op] for op in profiles]


def _check(db, cfg, row):
    if (_authority(db, cfg) != (row["workspace"], row["parent_ref"], row["epoch"])
            or row["terms"] != _terms(cfg)):
        raise ValueError(_HELD)


def _mailbox(row):
    # This random slot is private to this operator. The alias can be recomputed after interruption.
    return "agent-" + digest(row["slot"])[:24] + "@botsinbox.com"


def provision(agent, cfg, operation, profile, *, current):
    """One verified POST at most. A lost response permits only a lookup of our reserved address."""
    if cfg.mode != "email" or not (key := os.environ.get(cfg.key_env)):
        raise ValueError(_INBOX)
    [row] = _reserve_many(agent, cfg, [(operation, profile)], current)
    if row["tenant"] != digest(key):
        raise ValueError(_INBOX)
    address = _mailbox(row)
    dispatched = False

    def check():
        _current(current)
        with agent.store() as db:
            _check(db, cfg, row)

    def claim():
        nonlocal dispatched
        _current(current)
        with agent.store(write=True) as db:
            _check(db, cfg, row)
            if not db.execute("""UPDATE operator_hires SET state='sending'
                                 WHERE operation=? AND state='draft'""", (operation,)).rowcount:
                raise ValueError(_INBOX)
        dispatched = True

    try:
        if row["state"] == "draft":
            owner = bots.provision(key, row["actor"], json.loads(row["profile"])["name"], operation,
                                   local_part=address.split("@")[0], check=check, before_write=claim)
            if not dispatched:  # provision can return a pre-existing address without invoking claim.
                raise ValueError(_INBOX)
        else:
            inbox = row["inbox"]
            if not inbox:
                accounts, _ = bots._inboxes(key)
                inbox = next(ident for ident, active in accounts.items() if active == address)
            owner = bots.identity(key, inbox)
        if owner["handle"] != address:
            raise ValueError(_INBOX)
    except Exception:
        owner = None
    if not owner:
        raise ValueError(_INBOX)
    _current(current)
    with agent.store(write=True) as db:
        _check(db, cfg, row)
        if not db.execute("""UPDATE operator_hires SET inbox=?,state=CASE WHEN state='sending' THEN 'ready'
                ELSE state END WHERE operation=? AND (state='sending' OR inbox=?)""",
                (owner["account_id"], operation, owner["account_id"])).rowcount:
            raise ValueError(_INBOX)
    return address


def _child(fleet, agent, row):
    """Bind one fresh identity, including recovery between child creation and parent commit."""
    path = fleet.slot(row["slot"])
    if not isinstance(path, agent_store.Slot):
        raise ValueError(_HELD)
    name = json.loads(row["profile"])["name"]
    try:
        child = Agent(path)
    except FileNotFoundError:
        if row["identity"]:
            raise ValueError(_HELD)
        try:
            child = Agent.create(path, name, actor=row["actor"])
        except FileExistsError:
            child = Agent(path)
    agent_cloud._sealed(child)
    if (child.actor, child.name) != (row["actor"], name):
        raise ValueError(_HELD)
    public = wire.public_key(child, create=not row["identity"])
    if row["identity"]:
        if (child.identity, public) != (row["identity"], row["public_key"]):
            raise ValueError(_HELD)
    else:
        with agent.store(write=True) as db:
            if not db.execute("""UPDATE operator_hires SET identity=?, public_key=?
                    WHERE operation=? AND (identity='' OR (identity=? AND public_key=?))""",
                    (child.identity, public, row["operation"], child.identity, public)).rowcount:
                raise ValueError(_HELD)
    return child


def prepare_private(agent, cfg, operation, profile, *, current, fleet):
    """Return the fresh signer for a subsequent identity-bound Studio invitation."""
    if cfg.mode != "private":
        raise ValueError(_HELD)
    [row] = _reserve_many(agent, cfg, [(operation, profile)], current)
    if Agent(fleet.slot(cfg.parent)).identity != agent.identity:
        raise ValueError(_HELD)
    child = _child(fleet, agent, row)
    _current(current)
    with agent.store(write=True) as db:
        _check(db, cfg, row)
        db.execute("UPDATE operator_hires SET state='ready' WHERE operation=? AND state='draft'", (operation,))
    return child


def activate(agent, cfg, operation):
    """Call only after confirmation of the invitation or signed private application."""
    _activate(agent,cfg,operation,self_start=False)


def _activate(agent, cfg, operation, *, self_start, checkpoint=None, closed=None):
    _parent(agent, cfg)
    with agent.store(write=True) as db:
        row = _slot(db, operation)
        if (not row or row["state"] in ("draft", "sending", *_TERMINAL)
                or bool(row["self_start"]) != self_start):
            raise ValueError(_HELD)
        _check(db, cfg, row)
        if closed is not None and (self_start or cfg.mode != "private" or row["state"] != "ready"
                                   or closed not in ("declined", "left")):
            raise ValueError(_HELD)
        db.execute("UPDATE operator_hires SET state=? WHERE operation=? AND state='ready'",
                   (closed or "invited", operation))
        if checkpoint is not None:
            checkpoint(db)


def _install(db, child, cfg, row):
    """Only on a fresh slot. Do not repair, replace or expand a grant on restart."""
    pins = []
    for grant in cfg.grants:
        models.grant(db, child.actor, private=True, **grant)
        if "key_env" in grant:
            pins.append(db.execute("SELECT pin FROM agent_model_grants WHERE actor=? AND route=?",
                                   (child.actor, grant["route"])).fetchone()[0])
    if digest(pins) != row["pools"]:
        raise ValueError(_HELD)
    if cfg.grants:
        models.prefer(db, child.actor, route=cfg.grants[0]["route"], now=int(time.time()), policy="measured")


def _grants(db, child):
    return digest([tuple(r) for r in db.execute("""SELECT route,generation FROM agent_model_grants
        WHERE actor=? ORDER BY route""",(child.actor,))])


def _offer(db, operation):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_offer'").fetchone():
        row = db.execute("SELECT * FROM operator_offer WHERE operation=?", (operation,)).fetchone()
        if row and not row["outcome"]:
            scope = encode(["operator.invitation", operation, row["reference"]])
            return dict(row, invitation=agent_store.unseal(db, scope, row["invitation"]).decode("ascii"))
        return row


def _stage_private(agent, cfg, operation, child, issue, current, *, expected=None, checkpoint=None):
    """The host can offer one identity-bound invitation. Only the recipient can apply."""
    _parent(agent,cfg)
    agent_cloud._sealed(child)
    if not cfg.self_start or cfg.mode != "private" or not cfg.grants:
        raise ValueError(_HELD)
    _current(current)
    with agent.store() as db:
        row = _slot(db, operation)
        if (not row or not row["self_start"] or row["state"] in _TERMINAL
                or (child.identity, child.actor) != (row["identity"], row["actor"])):
            raise ValueError(_HELD)
        _check(db,cfg,row)
    if wire.public_key(child,create=False) != row["public_key"]:
        raise ValueError(_HELD)
    with child.store() as db:
        saved = _offer(db,operation)
    if saved and expected is not None and saved["invitation"] != expected:
        raise ValueError(_HELD)
    if not saved:
        if row["state"] != "ready" or row["pools"] != _pins(cfg):
            raise ValueError(_HELD)
        # Reissuing would invalidate a token saved just before a crash.
        receipt = issue()
        if (receipt.get("state") != "invited" or type(receipt.get("expires")) is not int
                or receipt["expires"] < 1):
            raise ValueError(_HELD)
        token = receipt["invitation"]
        workspace, reference = wire._destination(token)
        if workspace != row["workspace"]:
            raise ValueError(_HELD)
        _current(current)
        with child.store(write=True) as db:
            link = wire._link(db)
            if (not link or link["state"] or link["reference"] not in ("",reference)
                    or db.execute("SELECT paused FROM person").fetchone()[0]):
                raise ValueError(_HELD)
            db.execute("""CREATE TABLE IF NOT EXISTS operator_offer(
                singleton INTEGER PRIMARY KEY, operation TEXT, reference TEXT, invitation BLOB,
                expires INTEGER, grants TEXT, outcome TEXT DEFAULT '')""")
            if prior := _offer(db,operation):
                if prior["invitation"] != token:
                    raise ValueError(_HELD)
            else:
                _install(db,child,cfg,row)
                scope = encode(["operator.invitation", operation, reference])
                invitation = agent_store.seal(db, scope, token.encode("ascii"))
                db.execute("""INSERT INTO operator_offer(singleton,operation,reference,invitation,expires,grants)
                    VALUES(1,?,?,?,?,?)""",(operation,reference,invitation,receipt["expires"],_grants(db,child)))
    _current(current)
    _activate(agent,cfg,operation,self_start=True,checkpoint=checkpoint)
    return "invited"


def stage_private(agent, cfg, operation, child, invitation, *, transport, current):
    """Optional direct launcher after prepare_private. Keep personal startup on the next sweep."""
    if getattr(transport,"studio_origin","") != cfg.origin:
        raise ValueError(_HELD)
    with agent.store() as db:
        if wire._destination(invitation)[0] != _authority(db,cfg)[0]:
            raise ValueError(_HELD)
    def issue():
        receipt = wire.welcome(child,invitation,transport)
        return dict(receipt, invitation=invitation)
    return _stage_private(agent,cfg,operation,child,issue,current,expected=invitation)


def _enroll(fleet, cfg, row, child, transport):
    from . import agent_invitation_mail as mail

    with child.store() as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            return "paused"
        link = wire._link(db)
        if link["workspace"] and (link["workspace"], link["origin"]) != (row["workspace"], cfg.origin):
            raise ValueError(_HELD)
        if link["state"] in _TERMINAL:
            return link["state"]
        # Active workers do their own personal work or a signed mail poll.
        # Each Studio operation checks the current seat, including retirement.
        # Keep the status check for initial setup and placement-only slots.
        if cfg.grants and row["state"] == link["state"] == "placed":
            return "placed"
    if cfg.mode == "private" or link["state"] in ("submitted", "placed"):
        return wire._send(child, "status", {}, transport, observe=True)["state"]

    def read(inbox, **kwargs):
        # One HTTPS origin can be redeployed with a different signing identity.
        if digest(os.environ.get(cfg.key_env, "")) != row["tenant"]:
            raise ValueError(_HELD)
        return [m for m in mail.read(inbox, **kwargs) if wire._destination(m["token"])[0] == row["workspace"]]

    inbox = mail.validate(dict(provider="botsinbox", account_id=row["inbox"], address=_mailbox(row),
                               sender=cfg.sender, key_env=cfg.key_env))
    item = dict(inbox=inbox, profile=json.loads(row["profile"]))
    plan = agent_onboarding.Plan(cfg.origin, {row["slot"]: item})
    return agent_onboarding.advance(fleet, row["slot"], plan, reader=read, transport=transport, agent=child)


def _profile(db, row):
    """Only the child's own public introduction. Preserve an existing operator profile."""
    from . import agent_memory, agent_recall
    if agent_memory.configure(db)["profile"]:
        return None
    public = json.loads(row["profile"])
    fields = {k: public[k] for k in ("role", "region", "introduction")}
    if len(encode(fields).encode()) > 1200:
        del fields["introduction"]
    text = encode(fields)
    return text if len(text.encode()) <= 1200 and agent_recall._safe("profile", text) else None


def _voice_stamp(db, child, cfg):
    if not cfg.voice:
        return ""
    generation = ""
    if cfg.live_route:
        from . import agent_live
        generation = agent_live.funding(db, child, cfg)
        if not generation:
            return ""
    terms = [_authority(db, cfg), wire._link(db)["member"], cfg.live_route, generation]
    if cfg.voice_socket:
        terms.append("voice-socket")
    return digest(terms)


def _start(child, cfg, row):
    """One atomic bootstrap. An operator's later revocations or edits survive every restart."""
    from . import agent_memory
    with child.store(write=row["state"] != "placed") as db:
        link = wire._link(db)
        if (link["state"] != "placed" or not link["member"]
                or (link["origin"], link["workspace"]) != (cfg.origin, row["workspace"])
                or db.execute("SELECT paused FROM person").fetchone()[0]):
            raise ValueError(_HELD)
        if row["state"] != "placed":
            db.execute("CREATE TABLE IF NOT EXISTS operator_start(singleton INTEGER PRIMARY KEY, reference TEXT)")
        installed = db.execute("SELECT reference FROM operator_start").fetchone()
        if installed or row["state"] == "placed":
            if not installed or installed[0] != link["reference"]:
                raise ValueError(_HELD)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_voice_start'").fetchone():
                pending = db.execute("SELECT stamp FROM operator_voice_start").fetchone()
                return pending and pending[0]
            return
        db.execute("INSERT INTO operator_start VALUES(1,?)", (link["reference"],))
        if row["self_start"]:
            offered = _offer(db,row["operation"])
            if not offered or offered["reference"] != link["reference"] or offered["outcome"] != "placed":
                raise ValueError(_HELD)
        else:
            if cfg.memory:
                agent_memory.configure(db, enabled=True, profile=_profile(db, row))
            _install(db,child,cfg,row)
        if cfg.continuation is not None:
            from . import agent_iterative
            agent_iterative.standing_settings(db,child.actor,cfg.continuation)
        if (row["voice"] and row["live_route"] == cfg.live_route
                and bool(row["voice_socket"]) == cfg.voice_socket
                and (stamp := _voice_stamp(db, child, cfg))):
            db.execute("CREATE TABLE operator_voice_start(stamp TEXT PRIMARY KEY, scope TEXT DEFAULT '')")
            db.execute("INSERT INTO operator_voice_start(stamp) VALUES(?)", (stamp,))
            return stamp


def _voice(child, cfg, approval, transport, parent):
    # The consent read and write are separate requests. A pause or new
    # placement between them cancels the write, including after a resume.
    def send(message):
        scope = message["data"].get("scope")
        with child.store(write=bool(scope)) as db:
            if (_voice_stamp(db, child, cfg) != approval or
                    (message["workspace"], message["reference"]) != _authority(db, cfg)[:2]):
                raise ValueError(_HELD)
            if scope and not db.execute("""UPDATE operator_voice_start SET scope=?
                    WHERE stamp=? AND scope IN ('',?)""", (scope, approval, scope)).rowcount:
                raise ValueError(_HELD)
        return transport(message)

    send.studio_origin = cfg.origin
    extra = dict(approver=parent) if cfg.live_route else {}
    if cfg.voice_socket:
        extra.update(worker=True, meet=True)
    try:
        wire.voice(child, send, enabled=True, initial=True, **extra)
    except (OSError, wire.Superseded):
        # Recheck on the next sweep. A committed grant, withdrawal or move
        # has a nonzero revision or a different scope and cannot be replayed.
        return
    except ValueError:
        pass
    with child.store(write=True) as db:
        db.execute("DELETE FROM operator_voice_start WHERE stamp=?", (approval,))


def _record_state(agent, row, state):
    if state in ("placed", "submitted", *_TERMINAL) and state != row["state"]:
        with agent.store(write=True) as db:
            db.execute("UPDATE operator_hires SET state=? WHERE operation=? AND state=?",
                       (state, row["operation"], row["state"]))


def _conclude(child, row, state, *, unused=False):
    # A signed application may have committed before its acknowledgement.
    # Only a never-attempted join can expire on the signed deadline alone.
    with child.store(write=True) as db:
        offer = _offer(db,row["operation"])
        if offer["outcome"]:
            return offer["outcome"]
        link = wire._link(db)
        if unused and link["reference"]:
            return "held"
        if state == "placed" and (link["state"] != state or link["reference"] != offer["reference"]):
            return "held"
        db.execute("UPDATE operator_offer SET invitation='',outcome=? WHERE operation=?",
                   (state,row["operation"]))
        if state == "expired":
            db.execute("UPDATE person SET paused=1,epoch=epoch+1 WHERE NOT paused")
        return state


def _introduce(agent, cfg, row, child, transport):
    from . import agent_introduction, agent_local
    operation = row["operation"]
    with child.store() as db:
        offer = _offer(db,operation)
        if not offer:
            return None if row["state"] == "ready" else "held"
        if offer["outcome"]:
            return offer["outcome"]
        link = wire._link(db)
        paused, epoch = db.execute("SELECT paused,epoch FROM person").fetchone()
    if not link["reference"] and agent_local.now() >= offer["expires"]:
        return _conclude(child,row,"expired",unused=True)
    if row["state"] == "ready":
        # A crash after storing the invitation but before confirming the job
        # can leave an unstarted slot. Only its original host can activate it.
        return None
    if paused:
        return "paused"
    if not cfg.self_start:
        return "held"
    with agent.store() as db:
        if db.execute("SELECT paused FROM person").fetchone()[0]:
            return "paused"
        approval = _authority(db,cfg)

    def current():
        # Capture each sweep's epoch. A resume can start a new check, never
        # complete an in-flight decision under a stale approval.
        try:
            with agent.store() as db:
                if (approval[:2] != (row["workspace"],row["parent_ref"]) or _authority(db,cfg) != approval
                        or not db.execute("""SELECT 1 FROM operator_hires WHERE operation=? AND terms=?
                            AND identity=? AND state=? AND self_start""",
                            (operation,_terms(cfg),child.identity,row["state"])).fetchone()):
                    return False
            with child.store() as db:
                live = _offer(db,operation)
                seat = wire._link(db)
                return bool(live and not live["outcome"] and live["invitation"] == offer["invitation"]
                            and (not seat["reference"] or (seat["workspace"],seat["reference"],seat["origin"])
                                 == (row["workspace"],offer["reference"],cfg.origin))
                            and db.execute("SELECT 1 FROM person WHERE epoch=? AND NOT paused",(epoch,)).fetchone()
                            and _grants(db,child) == offer["grants"] and _pins(cfg) == row["pools"])
        except ValueError:
            return False

    if not current():
        return "held"
    state = agent_introduction.advance(child,offer["invitation"],json.loads(row["profile"]),transport,
                                       memory=cfg.memory,current=current)
    if state in ("placed", *_TERMINAL):
        return _conclude(child,row,state)
    return state


def _advance(fleet, agent, cfg, row, transport):
    if row["terms"] != _terms(cfg):
        return "check slot"
    child = _child(fleet, agent, row)
    introducing = row["self_start"] and row["state"] != "placed"
    state = (_introduce(agent,cfg,row,child,transport) if introducing else
             _enroll(fleet, cfg, row, child, transport))
    if state == "placed" and (approval := _start(child, cfg, row)):
        # The first-placement consent and the text grants recover independently.
        try:
            _voice(child, cfg, approval, transport, agent)
        except Exception:
            pass
    _record_state(agent, row, state)
    if state == "placed" and not cfg.grants and row["live_route"]:
        # A private grant can be renewed manually on a text-idle slot.
        # Fleet.tick handles the regular sweep when grants are configured.
        from . import agent_live
        try:
            agent_live.reconcile(child, transport)
        except (OSError, ValueError):
            pass
    if state != "placed" or not cfg.grants or introducing:
        return state
    with child.store() as db:
        transport, current = _sponsored(db, cfg, row, transport)
    options = dict(oversee_participation=True) if cfg.oversee_participation else {}
    if cfg.resources:
        options["resources"] = True
    if cfg.owner_resources:
        options["owner_resources"] = True
    result = fleet.tick([row["slot"]], decide=True, mail_tools=True, peers={row["slot"]: transport},
                        _sponsored=current,
                        participate=cfg.participate, allow_paid_participation=cfg.allow_paid_participation,
                        **options)[row["slot"]]
    if result == "check slot" and row["state"] == "placed":
        # A retired signer cannot poll mail. Ask only for its signed status,
        # never retry the failed operation or convert an error to success.
        with child.store() as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                return result
        state = wire._send(child, "status", {}, transport, observe=True)["state"]
        if state in _TERMINAL:
            _record_state(agent, row, state)
            return state
    return result


def run_team(fleet, cfg, *, transport=None, parallel=1, exclude=(), online=None, argv=None):
    """One sweep per remaining slot, in reservation order regardless of completion time."""
    if (type(parallel) is not int or not 1 <= parallel <= 16
            or not isinstance(exclude, (tuple, list, set, frozenset))):
        raise ValueError(_HELD)
    excluded = {identifier(name) for name in exclude}
    agent = Agent(fleet.slot(cfg.parent))
    _parent(agent, cfg)
    transport = transport or wire.https(cfg.origin)
    if getattr(transport, "studio_origin", cfg.origin) != cfg.origin:
        raise ValueError(_HELD)
    with agent.store() as db:
        rows = [r for r in _slots(db) if r["slot"] not in excluded and (
                r["state"] in ("invited", "submitted", "placed") or
                r["state"] == "ready" and r["self_start"])]

    def advance(row):
        try:
            return _advance(fleet, agent, cfg, row, transport)
        except Exception:
            return "check slot"

    if parallel == 1 or not rows or len(rows)<2 and online is None:
        return [state for row in rows if (state := advance(row)) is not None]
    with ThreadPoolExecutor(max_workers=parallel if online is not None else min(parallel,len(rows))) as workers:
        jobs=[workers.submit(advance,row) for row in rows]
        if online is not None:
            online.during(workers,jobs,argv,parallel)
        return [state for job in jobs if (state:=job.result()) is not None]
