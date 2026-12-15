"""Owner-supplied research references. Campaigns retain their own frozen copy."""
import ipaddress
import json
from pathlib import Path
import re
import time


def init(db):
    from . import documents
    documents.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS managed_research_sources (
        id TEXT PRIMARY KEY, entry TEXT NOT NULL, updated_at REAL NOT NULL)""")


def save(db, *, source_id, title, url, status, summary, excerpt):
    from .community import INLINE_SECRET
    from .triage import SECRET
    from .swarm import MAX_SOURCE_BYTES, MIN_EVIDENCE_QUOTE, StepError, _clean, _source_fields, _validate_source

    try:
        entry = _source_fields({"id":source_id, "title":title, "url":url, "status":status, "summary":summary})
        excerpt = _clean(excerpt, MAX_SOURCE_BYTES, "source excerpt", min_len=MIN_EVIDENCE_QUOTE)
    except StepError as exc:
        raise ValueError(str(exc)) from exc
    target = _validate_source(entry, {})
    host = target.hostname.lower().rstrip(".")
    try:
        local_address = not ipaddress.ip_address(host).is_global
    except ValueError:
        local_address = "." not in host or host.endswith((".localhost", ".local", ".internal"))
    if target.scheme != "https" or target.password is not None or local_address:
        raise ValueError("Choose a public HTTPS citation for the source.")
    from . import documents
    bundled = json.loads((Path(__file__).resolve().parents[1] / "sources" / "catalog.json").read_text())
    reserved = set(documents.PAGES).union(item["id"] for item in bundled)
    if entry["id"].removeprefix("owner-") in reserved or entry["id"].startswith(("pull-", "observation-")):
        raise ValueError("Use a distinct ID for your own source. Official page IDs and owner- aliases are reserved.")
    if entry["id"] == "latest-release":
        raise ValueError("That source ID is reserved for an automatic release observation.")
    provenance_label = "Owner-supplied · "
    if len(excerpt.encode()) > MAX_SOURCE_BYTES or len(entry["status"]) > 120 - len(provenance_label):
        raise ValueError("Use a shorter excerpt or source status.")
    if any(SECRET.search(field) or INLINE_SECRET.search(field) for field in (*entry.values(), excerpt)):
        raise ValueError("Research references must contain public text without credentials.")
    entry.update(status=provenance_label + entry["status"], excerpt=excerpt, provenance="owner_supplied")
    db.execute("""INSERT INTO managed_research_sources(id,entry,updated_at) VALUES(?,?,?)
        ON CONFLICT(id) DO UPDATE SET entry=excluded.entry,updated_at=excluded.updated_at""",
        (entry["id"], json.dumps(entry, ensure_ascii=False), time.time()))
    return entry["id"]


def library(db, builtins):
    from . import documents
    entries = dict(builtins)
    documents.overlay(db, entries)
    saved = dict(db.execute("SELECT id,entry FROM managed_research_sources ORDER BY id"))
    for key, value in saved.items():
        entry = json.loads(value)
        if key in entries or key.startswith(("pull-", "observation-")):
            # Preserve a past owner snapshot for explicit comparison without
            # letting it silently displace today's documentation.
            alias = "owner-" + key
            while alias in saved or alias in entries:
                alias = "owner-" + alias
            key = alias
            entry.update(id=key, archived=True)
        entries[key] = entry
    return entries


def select(entries, topic, limit):
    entries = {key: item for key, item in entries.items()
               if not item.get("archived") or key in topic.casefold()}
    if len(entries) <= limit:
        return entries
    def words(value):
        return set(re.findall(r"\w{3,}", value.casefold().replace("_", " ")))
    wanted = words(topic)
    def score(item):
        key, source = item
        return (int(key.casefold() in topic.casefold()), len(wanted & words(key + " " + source["title"])),
                len(wanted & words(source["summary"])))
    return dict(sorted(entries.items(), key=score, reverse=True)[:limit])
