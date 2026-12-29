"""Operator grants. A keys pool spans one account, an accounts pool spans projects."""
from dataclasses import dataclass
import errno
from hashlib import sha256
import json
import os
import re
import secrets
import socket
import ssl

from . import agent_account_file, model


_ACCOUNTS = "accounts:"


def separate(pin):
    return pin.startswith(_ACCOUNTS)


def counted(db):
    return any(c[1] == "dispatches" for c in db.execute("PRAGMA table_info(agent_model_runs)"))


def install(db):
    """Upgrade an existing slot only when the operator grants an account group."""
    if not counted(db):
        db.execute("""ALTER TABLE agent_model_runs ADD COLUMN dispatches INTEGER NOT NULL
                      DEFAULT 1 CHECK(dispatches IN (1,2))""")
    # Only opaque pool references and positions. The private record never travels
    # with an exported agent. The rolling count does, on the logical request.
    db.execute("""CREATE TABLE IF NOT EXISTS agent_account_sends(
        actor TEXT, request_id TEXT, pool TEXT, first INTEGER, second INTEGER, until INTEGER DEFAULT 0,
        PRIMARY KEY(actor,request_id))""")
    db.execute("""CREATE INDEX IF NOT EXISTS agent_account_wait ON agent_account_sends(actor,pool,until)""")


def cooling(db, actor, pool, now):
    """Exact current not-before time, or none; existing callers use truthiness."""
    return db.execute("""SELECT max(until) FROM agent_account_sends
                         WHERE actor=? AND pool=? AND until>?""", (actor, pool, now)).fetchone()[0]


def _person(db, actor):
    return db.execute("SELECT identity,epoch FROM person WHERE actor=? AND NOT paused", (actor,)).fetchone()


def reserve(db, actor, request, grant, index, remaining):
    db.execute("INSERT INTO agent_account_sends(actor,request_id,pool,first) VALUES(?,?,?,?)",
               (actor, request, grant["key_env"], index))
    return Ticket(actor, request, _person(db, actor), index, remaining, grant["calls"], grant["key_env"])


@dataclass(frozen=True)
class Ticket:
    actor: str
    request: str
    person: object
    first: int
    remaining: int | None
    calls: int | None
    pool: str

    def permits(self, refusal, keys):
        return (len(keys) > 1 and (self.remaining is None or self.remaining > 1)
                and refusal.retryable and refusal.unspent
                and not refusal.uncertain and not refusal.fatal and refusal.usage is None)

    def retry(self, db, keys, authorized, used, now):
        """Only the original in-flight dispatch can advance its own pending reservation."""
        if ((self.calls is not None and used >= self.calls)
                or not self.person or self.person != _person(db, self.actor)):
            return None
        try:
            if not authorized(db) or self.person != _person(db, self.actor):
                return None
        except Exception:
            # A cancelled lease, removed tool or stale offer vetoes a second send.
            return None
        # A second route on this pool may have received a throttle while
        # this request was in flight or waiting for Retry-After.
        if cooling(db, self.actor, self.pool, now):
            return None
        if not db.execute("""UPDATE agent_model_runs SET dispatches=2 WHERE actor=? AND request_id=?
            AND dispatches=1 AND state='unknown' AND ended IS NULL AND reconciled IS NULL""",
            (self.actor, self.request)).rowcount:
            return None
        second = secrets.choice([i for i in range(len(keys)) if i != self.first])
        if not db.execute("""UPDATE agent_account_sends SET second=? WHERE actor=? AND request_id=?
                             AND first=? AND second IS NULL""",
                          (second, self.actor, self.request, self.first)).rowcount:
            raise ValueError("Check the original dispatch.")
        return keys[second]

    def cooldown(self, db, until):
        db.execute("UPDATE agent_account_sends SET until=max(until,?) WHERE actor=? AND request_id=?",
                   (until, self.actor, self.request))


class Refused(model.StepError):
    """A specific adapter confirmed that no model executed. No provider text."""

    def __init__(self, reason, *, retry=False, delay=0):
        super().__init__(reason, unspent=True, retryable=retry, wait=delay)


def connect(client):
    """Finish DNS, TCP and TLS before handing any request bytes to the client."""
    try:
        client.connect()
        # Do not let request() implicitly open another unclassified connection.
        client.auto_open = False
    except ssl.SSLError:
        raise Refused("Check the provider connection.") from None
    except (ConnectionError, socket.gaierror, TimeoutError):
        raise Refused("Could not establish the provider connection.", retry=True) from None
    except OSError as exc:
        # The adapter has not handed the connection any request bytes.
        transient = exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN,
                                  errno.EAGAIN, errno.ETIMEDOUT)
        raise Refused("Could not establish the provider connection.", retry=transient) from None


def throttle(status, headers, observe):
    """Rate information is authoritative even if the rest of the response never arrives."""
    from .client_provider import _delay
    if status == 429 or any(k.lower().startswith("x-ratelimit-remaining-") and str(v).strip() == "0"
                            for k, v in headers.items()):
        seconds = _delay(headers) or 60
        if observe is not None:
            observe(seconds)
        return seconds
    return 0


def check_openai(status, headers, response):
    """Only the provider's explicit pre-generation overload is eligible for a switch."""
    from .client_provider import _delay
    if set(response) != {"error"}:
        return
    error = response["error"]
    if (not isinstance(error, dict) or set(error) - {"code", "type", "message", "param"}
            or error.get("param") is not None or not isinstance(error.get("message", ""), str)):
        return
    code, category = error.get("code"), error.get("type")
    if (status == 429 and code in ("rate_limit_exceeded", "slow_down")
            and category in (None, "tokens", "requests", "rate_limit_error")):
        raise Refused("Provider rate limit. Wait before retrying.", delay=_delay(headers) or 60)
    if status != 503 or code != "server_is_overloaded" or category != "service_unavailable_error":
        return
    waits = [v for k, v in headers.items() if k.lower() == "retry-after"]
    limited = any(k.lower().startswith("x-ratelimit-remaining-") and str(v).strip() == "0"
                  for k, v in headers.items())
    if len(waits) > 1 or waits and model.retry_after(headers) is None:
        return
    delay = _delay(headers)
    raise Refused("Provider temporarily overloaded.", retry=not limited and delay <= 5, delay=delay)


def provider_variable(name):
    return (isinstance(name, str) and bool(re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", name))
            and not name.startswith(("AGENT_INVITE_", "CLOUD_INVITE_"))
            and name not in {"AGENT_KEY", "AGENT_DATA_DIR", "AGENT_MODEL_POOLS", "AGENT_DATABASE_URL",
                             "DATABASE_URL", "CLOUD_VAULT_KEY", "AGENT_DATABASE_MTLS",
                             "STUDIO_DATABASE_MTLS"})


def reference(label):
    from .agent_store import identifier
    return "~" + sha256(identifier(label).encode()).hexdigest()


def resolve(ref, route):
    """Read one host declaration. Any missing member invalidates the entire approval."""
    from .agent_store import digest
    from .client_provider import _unique
    provider = route.partition(":")[0]
    try:
        pools = json.loads(os.environ.get("AGENT_MODEL_POOLS", ""), object_pairs_hook=_unique)
        if not isinstance(pools, dict):
            return (), ""
        pool = next((p for label, p in pools.items() if reference(label) == ref), None)
    except (ValueError, RecursionError):
        return (), ""
    if (not isinstance(pool, dict) or set(pool) not in ({"provider", "keys"},
            {"provider", "accounts"}, {"provider", "sealed"})
            or provider not in ("openai", "anthropic") or pool["provider"] != provider):
        return (), ""
    try:
        if "sealed" in pool:
            keys = agent_account_file.load(provider, pool["sealed"])
        else:
            names = pool.get("accounts", pool.get("keys"))
            if not isinstance(names, list) or not all(provider_variable(n) for n in names):
                return (), ""
            keys = agent_account_file.validate([os.environ.get(n, "") for n in names])
    except (ImportError, OSError, ValueError, RecursionError):
        return (), ""
    if "keys" in pool:
        return keys, digest([ref, route, pool["keys"], keys])
    # Changing a keys declaration to accounts must never expand an existing grant.
    return keys, _ACCOUNTS + digest([ref, route, pool, keys])


def select(db, actor, usage_ref, keys, *, accounts=False):
    """Distribute independent requests under the reservation lock, without a second ledger."""
    row = db.execute("SELECT identity FROM person WHERE actor=? AND NOT paused", (actor,)).fetchone()
    if not row:
        return ""
    if accounts:
        return secrets.choice(keys)
    ticket = sha256((row[0] + ":" + usage_ref).encode()).digest()
    return keys[int.from_bytes(ticket, "big") % len(keys)]
