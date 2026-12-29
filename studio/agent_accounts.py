"""An independent agent's account capabilities. No Studio route or secret reader.

The deployment selects the operator slot. An operator at its terminal creates
or revokes grants. The host can list them and request a specific, fixed action.
"""
import argparse
from contextlib import closing, contextmanager
from getpass import getpass, GetPassWarning
from http.client import HTTPSConnection
import json
import os
import re
from secrets import token_hex
import sys
from time import sleep, time
from urllib.parse import urlencode
import warnings

from . import agent_cloud, agent_store
from .agent import Agent


_HELD = "Account operation held. Check the personal deployment and account status."
_DEVICE = "https://github.com/login/device"
_CUSTODY = ("api-key", "password", "recovery")
_VERIFY = "verify_identity"
_PENDING = ("authorizing", "checking")


class Held(ValueError):
    """No provider response, address, label or credential in a failure."""


def _require(ok):
    if not ok:
        raise Held(_HELD)


@contextmanager
def _owner():
    # Neither a caller-supplied Agent nor a slot selected by a request.
    slot = agent_store.identifier(os.environ["AGENT_ACCOUNT_SLOT"])
    with agent_cloud.deployment() as fleet:
        location = fleet.slot(slot)
        _require(type(location) is agent_store.Slot)
        yield Agent(location)


@contextmanager
def _store(agent, *, write=False):
    """Require a private, operator-keyed slot without a managed seat or attached Studio client."""
    _require(type(agent) is Agent and type(agent.path) is agent_store.Slot and agent._studio is None)
    with agent.store(write=write) as db:
        _require(not db.execute("SELECT migration FROM device").fetchone()[0]
                 and not db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_operator'").fetchone())
        if write:
            db.execute("PRAGMA secure_delete=ON")
        yield db


def _install(db):
    # Keep account references and credentials out of the transfer format and model grants.
    db.execute("""CREATE TABLE IF NOT EXISTS private_accounts(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES person(identity),
        details BLOB NOT NULL, provider TEXT NOT NULL,
        state TEXT NOT NULL, epoch INTEGER NOT NULL, expires INTEGER NOT NULL,
        request TEXT NOT NULL, deadline INTEGER NOT NULL,
        subject INTEGER, material BLOB)""")


def _details(db, row):
    """Listing names never opens the credential itself."""
    purpose = agent_store.encode(["account.details", row["id"], row["provider"]])
    return json.loads(agent_store.unseal(db, purpose, row["details"]))


def _material(key, provider, subject=None):
    return agent_store.encode(["account.material", key, provider, subject])


def _state(row, person):
    if row["state"] in ("stored", "revoked", "held"):
        return row["state"]
    if row["expires"] <= time() or row["epoch"] != person["epoch"]:
        return "expired"
    if person["paused"] or row["state"] in _PENDING and row["deadline"] <= time():
        return "held"
    return row["state"]


def _person(db):
    return db.execute("SELECT epoch,paused FROM person").fetchone()


def inventory():
    """Private operator metadata for the deployment's own agent. No provider calls."""
    try:
        with _owner() as agent, _store(agent) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_accounts'").fetchone():
                return []
            person = _person(db)
            items = []
            for row in db.execute("""SELECT id,details,provider,state,epoch,expires,request,deadline
                    FROM private_accounts WHERE owner=? ORDER BY rowid""", (agent.identity,)):
                state = _state(row, person)
                actions = [_VERIFY] if state == "connected" and row["provider"] == "github" else []
                ref, label = _details(db, row)
                items.append(dict(id=ref, label=label, provider=row["provider"],
                                  status=state, actions=actions, expires=row["expires"] or None,
                                  request_id=row["request"]))
            return items
    except Exception:
        pass
    raise Held(_HELD)


def _add(agent, label, provider, *, hours=0, value=None):
    _require(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9 _-]{0,31}", agent_store.text(label, 32))
             and label == label.strip())
    if provider == "github":
        _require(type(hours) is int and 1 <= hours <= 720 and value is None)
    else:
        _require(provider in _CUSTODY and value and 0 < len(value.encode()) <= 8192
                 and value not in label and not hours)
    ref, request = token_hex(16), token_hex(16)
    with _store(agent, write=True) as db:
        _install(db)
        person = _person(db)
        _require(not person["paused"])
        now = int(time())
        # Check aliases under the same write lock without a plaintext index.
        active = db.execute("SELECT id,provider,details FROM private_accounts WHERE state!='revoked'")
        _require(all(_details(db, row)[1].casefold() != label.casefold() for row in active))
        key = agent_store.digest(ref)
        details = agent_store.seal(db, agent_store.encode(["account.details", key, provider]),
                                   agent_store.encode([ref, label]).encode())
        material = agent_store.seal(db, _material(key, provider), value.encode()) if value else None
        db.execute("""INSERT INTO private_accounts(id,owner,details,provider,state,epoch,expires,
                      request,deadline,material) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (key, agent.identity, details, provider, "authorizing" if hours else "stored",
                    person["epoch"], now+hours*3600 if hours else 0, request,
                    now+900 if hours else 0, material))
    return ref, request


def _account(db, agent, ref):
    _require(type(ref) is str and re.fullmatch("[0-9a-f]{32}", ref))
    row = db.execute("SELECT * FROM private_accounts WHERE id=? AND owner=?",
                     (agent_store.digest(ref), agent.identity)).fetchone()
    _require(row is not None)
    return row


def _revoke(agent, ref):
    with _store(agent, write=True) as db:
        row = _account(db, agent, ref)
        db.execute("""UPDATE private_accounts SET state='revoked',material=NULL,subject=NULL,
                      deadline=0,expires=0 WHERE id=?""", (row["id"],))
    return {"id":ref, "status":"revoked"}


def _active(db, agent, ref, request):
    row = _account(db, agent, ref)
    _require(row["provider"] == "github" and row["request"] == request
             and _state(row, _person(db)) in _PENDING)
    return row


def _github(guard, *, device=None, poll=None, bearer=None):
    """The entire transport allowlist. No redirects, caller URL or general request API."""
    headers = {"User-Agent":"Independent-agent-accounts", "Accept":"application/json"}
    if bearer is not None:
        _require(re.fullmatch(r"[a-zA-Z0-9_-]{16,512}", bearer))
        host, path, body = "api.github.com", "/user", None
        headers.update({"Accept":"application/vnd.github+json", "Authorization":"Bearer "+bearer})
    else:
        host = "github.com"
        path = "/login/device/code" if device else "/login/oauth/access_token"
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urlencode(device or poll).encode("ascii")
    with closing(HTTPSConnection(host, timeout=10)) as client:
        client.set_debuglevel(0)
        client.connect()
        client.auto_open = False
        # Never hold the agent writer over a network call. Check again after
        # the handshake, and check once more before recording a successful use.
        guard()
        client.request("GET" if body is None else "POST", path, headers=headers, body=body)
        with client.getresponse() as response:
            _require(response.status == 200 and not response.getheader("X-OAuth-Scopes"))
            raw = response.read(65537)
            _require(len(raw) <= 65536)
            data = json.loads(raw)
            _require(isinstance(data, dict))
            return data


def _device(guard, terminal):
    client = os.environ["AGENT_GITHUB_CLIENT_ID"]
    _require(re.fullmatch("[a-zA-Z0-9_.-]{1,128}", client))
    started = time()
    data = _github(guard, device=dict(client_id=client, scope=""))
    code, user = data["device_code"], data["user_code"]
    interval, ttl = data["interval"], data["expires_in"]
    _require(data["verification_uri"] == _DEVICE and re.fullmatch("[A-Z0-9]{4}-[A-Z0-9]{4}", user)
             and re.fullmatch("[a-zA-Z0-9]{40}", code) and type(ttl) is type(interval) is int
             and 0 < interval < ttl <= 900)
    def current():
        guard()
        _require(time() < started+ttl)

    current()
    print(f"Open {_DEVICE} and enter {user} privately. Check the app and account.", file=terminal, flush=True)
    while True:
        _require(time()+interval < started+ttl)
        sleep(interval)
        _require(time() < started+ttl)
        result = _github(current, poll=dict(client_id=client, device_code=code,
                         grant_type="urn:ietf:params:oauth:grant-type:device_code"))
        if result.get("error") == "slow_down":
            interval = max(interval+5, result.get("interval", 0))
        elif result.get("error") != "authorization_pending":
            _require("error" not in result and time() < started+ttl
                     and result["token_type"].lower() == "bearer" and result["scope"] == "")
            lifetime = result.get("expires_in", 30*86400)
            _require(type(lifetime) is int and lifetime > 0)
            return result["access_token"], int(time()) + min(lifetime, 30*86400)


def _verify(agent, ref, request, *, terminal=None, login=None, token=None):
    def guard():
        with _store(agent) as db:
            _require(time() < expires)
            _active(db, agent, ref, request)

    try:
        with _store(agent) as db:
            row = _active(db, agent, ref, request)
            expires = row["expires"]
            if row["state"] == "checking":
                purpose = _material(row["id"], row["provider"], row["subject"])
                token = agent_store.unseal(db, purpose, row["material"]).decode("ascii")
            elif token is not None:
                _require(re.fullmatch("github_pat_[a-zA-Z0-9_]{16,480}", token))
            else:
                _require(terminal is not None)
        if token is None:
            token, limit = _device(guard, terminal)
            expires = min(expires, limit)
        _require(time() < expires)
        result = _github(guard, bearer=token)
        subject = result["id"]
        _require(type(subject) is int and subject > 0)
        with _store(agent, write=True) as db:
            current = _active(db, agent, ref, request)
            _require(time() < expires and (result["login"].casefold() == login.casefold()
                     if current["state"] == "authorizing" else current["subject"] == subject))
            purpose = _material(current["id"], current["provider"], subject)
            material = agent_store.seal(db, purpose, token.encode("ascii"))
            db.execute("""UPDATE private_accounts SET state='connected',material=?,subject=?,
                          deadline=0,expires=? WHERE id=?""", (material, subject, expires, current["id"]))
    except Exception:
        # Revocation wins over both a late success and a late failure. Do not
        # persist errors, provider profile fields or an unverified credential.
        with _store(agent, write=True) as db:
            db.execute("""UPDATE private_accounts SET state='held',deadline=0,material=NULL
                        WHERE id=? AND request=? AND state IN ('checking','authorizing')""",(agent_store.digest(ref),request))
        return dict(request_id=request, outcome="held")
    return dict(request_id=request, outcome="verified")


def invoke(account_id, action):
    """Request one approved capability. Only this minimal outcome may leave the host."""
    try:
        _require(action == _VERIFY)
        with _owner() as agent:
            request = token_hex(16)
            with _store(agent, write=True) as db:
                row = _account(db, agent, account_id)
                _require(row["provider"] == "github" and _state(row, _person(db)) == "connected")
                db.execute("""UPDATE private_accounts SET request=?,state='checking',deadline=?
                              WHERE id=?""",(request,int(time())+45,row["id"]))
            return _verify(agent, account_id, request)
    except Exception:
        pass
    raise Held(_HELD)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse would echo an accidental credential from the command line.
        self.exit(2, "Check the command. Supply private values at the hidden prompts only.\n")


def _terminal(args):
    _require(sys.stdin.isatty())
    with open("/dev/tty", "w", encoding="utf-8") as terminal, warnings.catch_warnings(), _owner() as agent:
        _require(terminal.isatty())
        warnings.simplefilter("error", GetPassWarning)
        if args.command == "revoke":
            return _revoke(agent, args.id)
        label = getpass("Nonsecret inventory label (hidden) ", stream=terminal)
        if args.command == "store":
            ref, _ = _add(agent, label, args.kind, value=getpass("Value (hidden) ", stream=terminal))
            return {"id":ref, "status":"stored"}
        login = getpass("Expected GitHub login (hidden) ", stream=terminal)
        _require(re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login)
                 and login.casefold() != label.casefold())
        token = getpass("Fine-grained GitHub token (hidden) ",stream=terminal) if args.token else None
        _require(not token or token not in label)
        ref, request = _add(agent, label, "github", hours=args.hours)
        return _verify(agent, ref, request, terminal=terminal, login=login, token=token)


def main(argv=None):
    parser = _Parser(prog="python -m studio.agent_accounts", allow_abbrev=False)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("list")
    actions.add_parser("verify").add_argument("id")
    for name in ("connect", "store", "revoke"):
        command = actions.add_parser(name, allow_abbrev=False)
        command.add_argument("--confirm", required=True, action="store_true",
                             help="Confirm personal ownership and authorize this operation")
        if name == "connect":
            command.add_argument("provider", choices=("github",))
            command.add_argument("--hours", type=int, required=True)
            command.add_argument("--token", action="store_true", help="Use a hidden fine-grained token prompt")
        elif name == "store":
            command.add_argument("kind", choices=_CUSTODY)
        else:
            command.add_argument("id")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            result = inventory()
        elif args.command == "verify":
            result = invoke(args.id, _VERIFY)
        else:
            result = _terminal(args)
        print(agent_store.encode(result))
        return int(isinstance(result,dict) and result.get("outcome") == "held")
    except (Exception, KeyboardInterrupt):
        print(_HELD, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
