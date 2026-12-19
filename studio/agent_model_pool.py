"""Personal host credential pools. The operator vouches for common account and provider."""
from hashlib import sha256
import json
import os
import re


def provider_variable(name):
    return (isinstance(name, str) and bool(re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", name))
            and not name.startswith(("AGENT_INVITE_", "CLOUD_INVITE_"))
            and name not in {"AGENT_KEY", "AGENT_MODEL_POOLS", "AGENT_DATABASE_URL",
                             "DATABASE_URL", "CLOUD_VAULT_KEY", "AGENT_DATABASE_MTLS",
                             "STUDIO_DATABASE_MTLS"})


def reference(label):
    from .agent_store import identifier
    return "~" + sha256(identifier(label).encode()).hexdigest()


def resolve(ref, route):
    """Read one host declaration. Any missing member invalidates the entire approval."""
    from .agent_store import digest
    from .cloud_provider import _unique
    provider = route.partition(":")[0]
    try:
        pools = json.loads(os.environ.get("AGENT_MODEL_POOLS", ""), object_pairs_hook=_unique)
        if not isinstance(pools, dict):
            return (), ""
        pool = next((p for label, p in pools.items() if reference(label) == ref), None)
    except (ValueError, RecursionError):
        return (), ""
    if (not isinstance(pool, dict) or set(pool) != {"provider", "keys"}
            or provider not in ("openai", "anthropic") or pool["provider"] != provider):
        return (), ""
    names = pool["keys"]
    if (not isinstance(names, list) or not names
            or not all(provider_variable(n) for n in names)):
        return (), ""
    keys = tuple(os.environ.get(n, "") for n in names)
    if len(set(keys)) != len(keys) or not all(re.fullmatch(r"[!-~]{16,1024}", k) for k in keys):
        return (), ""
    return keys, digest([ref, route, names, keys])


def select(db, actor, usage_ref, keys):
    """Distribute independent requests under the reservation lock, without a second ledger."""
    row = db.execute("SELECT identity FROM person WHERE actor=? AND NOT paused", (actor,)).fetchone()
    if not row:
        return ""
    ticket = sha256((row[0] + ":" + usage_ref).encode()).digest()
    return keys[int.from_bytes(ticket, "big") % len(keys)]
