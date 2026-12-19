"""A single database identity per deployment. Keep client keys out of DSNs."""
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory


@dataclass(frozen=True, repr=False)
class _Bridge:
    user: str
    key: str
    host_key: str


@dataclass(frozen=True, repr=False)
class _Client:
    host: str
    port: int
    user: str
    dbname: str
    ca: str
    cert: str
    key: str
    bridge: _Bridge | None = None


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _client(raw):
    try:
        values = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(values, dict):
            raise ValueError
        if "bridge" in values:
            bridge = _Bridge(**values["bridge"])
            if (not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", bridge.user)
                    or not isinstance(bridge.key, str)
                    or not bridge.key.startswith("-----BEGIN OPENSSH PRIVATE KEY-----\n")
                    or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*", bridge.host_key)):
                raise ValueError
            values["bridge"] = bridge
        client = _Client(**values)
        if type(client.port) is not int or not 1 <= client.port <= 65535:
            raise ValueError
        for label in (client.user, client.dbname):
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,62}", label):
                raise ValueError
        if not isinstance(client.host, str) or not 1 <= len(client.host) <= 253:
            raise ValueError
        if ":" in client.host:
            if "%" in client.host:
                raise ValueError
            ip_address(client.host)
        elif not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", part)
                     for part in client.host.split(".")):
            raise ValueError
        for text, kind in ((client.ca, "CERTIFICATE"), (client.cert, "CERTIFICATE"),
                           (client.key, "PRIVATE KEY")):
            if (not isinstance(text, str) or not text.isascii() or "\0" in text
                    or not text.startswith(f"-----BEGIN {kind}-----\n")
                    or not text.rstrip().endswith(f"-----END {kind}-----")):
                raise ValueError
        return client
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Invalid Postgres client certificate configuration.") from None


def settings(env, *, personal=False):
    """An invalid explicit selection must never reopen an older workspace."""
    name = "AGENT_DATABASE_MTLS" if personal else "STUDIO_DATABASE_MTLS"
    if name in env:
        return _client(env[name])
    if personal:
        return env.get("AGENT_DATABASE_URL")
    from psycopg.conninfo import conninfo_to_dict
    url = env["DATABASE_URL"]
    if conninfo_to_dict(url).get("sslmode") not in ("require", "verify-ca", "verify-full"):
        raise ValueError("Use a TLS Postgres connection.")
    return url


@contextmanager
def connection_string(target):
    """libpq reads the three files again on every reconnect, including after idle."""
    if not isinstance(target, _Client):
        yield target
        return
    from psycopg.conninfo import make_conninfo
    from .pg_bridge import endpoint
    with (TemporaryDirectory(prefix="studio-pg-") as directory,
          endpoint(target.host, target.port, target.bridge) as address):
        files = {}
        for option, text in (("sslrootcert", target.ca), ("sslcert", target.cert),
                             ("sslkey", target.key)):
            path = Path(directory, option)
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(text.encode("ascii"))
            files[option] = str(path)
        yield make_conninfo(host=target.host, dbname=target.dbname,
                            user=target.user, gssencmode="disable", sslmode="verify-full",
                            sslcertmode="require", **address, **files)
