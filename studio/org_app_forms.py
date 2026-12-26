"""Public form captions from an already authorized operation listing."""
import hmac
import json
import re
from secrets import token_bytes

from . import org_peer_access
from .agent_store import encode


def install(db):
    # One workspace key for captions, independent of any person or worker.
    # No write and no copy of a catalog on discovery.
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_form_key(
        id INTEGER PRIMARY KEY CHECK(id=1), secret BYTEA NOT NULL)""")
    if not db.execute("SELECT 1 FROM org_app_form_key").fetchone():
        db.execute("INSERT INTO org_app_form_key VALUES(1,%s)", (token_bytes(32),))


def signer(db, access):
    if access.permits("present") and org_peer_access.installed(db, "org_app_form_key"):
        return db.execute("SELECT secret FROM org_app_form_key").fetchone()[0]


def _proof(key, access, payload):
    profile = access.install.profile
    public = encode(["form-v1", profile["id"], profile["revision"], access.authority, payload])
    return hmac.digest(key, public.encode(), "sha256").hex()


def offer(access, key, item):
    """Keep only the public title, without a catalog cache or another provider read."""
    if not key or not item.get("present") or not re.fullmatch("[0-9a-f]{64}", item["version"]):
        return
    name, title = item["name"], item["title"][:200].strip()
    if title and title.isprintable() and title.casefold() != name.casefold():
        payload = encode([item["version"], name, title])
        proof = _proof(key, access, payload)
        item["form_source"] = f"form:label:{proof}:{payload}"


def parse(db, access, source, published):
    # ID-only references also work during a read-only upgrade.
    bare = re.fullmatch(r"form:([0-9a-f]{64}):(.{1,128})", source)
    if bare:
        return (*bare.groups(), "")
    tagged = re.fullmatch(r"form:label:([0-9a-f]{64}):(.{1,760})", source)
    if not tagged:
        return None
    proof, payload = tagged.groups()
    # Publication and preview verify the workspace proof. On a timeline the
    # stored card checksum already binds this caption and the current grant.
    if not published:
        key = signer(db, access)
        if not key or not hmac.compare_digest(_proof(key, access, payload), proof):
            return None
    version, name, title = json.loads(payload)
    if re.fullmatch("[0-9a-f]{64}", version) and 0 < len(name) <= 128:
        return version, name, title
