"""Refresh the curated Syscoin reading list without changing work already in flight."""

import json
from http.client import HTTPException
import re
import time
import urllib.request
import uuid

REPOSITORY = "syscoin/sys-docs"
INTERVAL = 6 * 3600
BACKOFF = 20 * 60
TIMEOUT = 12
LIMIT = 500_000
# A refresh can only read these public documents. Owner-added links remain notes.
PAGES = {
    "auxpow-core": "architecture/core",
    "network-status": "intro/status",
    "pq-plan": "architecture/post-quantum",
    "data-availability": "architecture/data-availability",
    "zksys": "architecture/zksys",
    "comparison": "architecture/comparison",
    "native-proofs": "architecture/native-proofs",
    "modular-alignment": "architecture/modular-alignment",
    "architecture": "architecture/overview",
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS studio_docs (
        id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT, updated REAL, checked REAL, next_due REAL,
        lease TEXT, lease_until REAL, problem TEXT, documents TEXT)""")


def _read(url):
    from .swarm import NoRedirect
    request = urllib.request.Request(url, headers={"User-Agent": "syscoin-education-studio"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=TIMEOUT) as response:
        body = response.read(LIMIT + 1)
    if len(body) > LIMIT:
        raise ValueError("Unexpected upstream size.")
    return body.decode("utf-8")


def head(ref="master"):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", ref) or ref in (".", ".."):
        raise ValueError("Use a branch, tag or commit.")
    commit = json.loads(_read(f"https://api.github.com/repos/{REPOSITORY}/commits/{ref}"))["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid GitHub revision.")
    return commit


def excerpt(text, title, pin):
    from .swarm import MAX_SOURCE_BYTES
    if not text.startswith("---") or "\ntitle:" not in text[:600]:
        raise ValueError("Expected a documentation page.")
    text = re.sub(r"^---.*?\n---\s*", "", text, count=1, flags=re.S)
    text = re.sub(r"^import .*?$|^<[A-Z][^\n]*?/>$|^:::[^\n]*$", "", text, flags=re.M)
    text = re.sub(r"(?ms)^~~~mermaid.*?^~~~|^\x60\x60\x60mermaid.*?^\x60\x60\x60", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\s*\{#[a-zA-Z0-9_-]+\}", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    prefix = f"# {title}\n\nPinned upstream source: {pin}\n\n"
    if len((prefix + text + "\n").encode()) > MAX_SOURCE_BYTES:
        text = text.encode()[:MAX_SOURCE_BYTES - len(prefix.encode()) - 1].decode(errors="ignore")
        text = text.rpartition("\n")[0].strip()
    if len(text) < 240:
        raise ValueError("The upstream page has too little usable text.")
    return prefix + text + "\n"


def fetch(revision, catalog):
    pages = {}
    for key, page in PAGES.items():
        path = f"docs/{page}.mdx"
        source = catalog[key]
        raw = _read(f"https://raw.githubusercontent.com/{REPOSITORY}/{revision}/{path}")
        pin = f"https://github.com/{REPOSITORY}/blob/{revision}/{path}"
        pages[key] = excerpt(raw, source["title"], pin)
    return pages


def _pinned(entry, page):
    match = re.search(r"^Pinned upstream source: https://github\.com/syscoin/sys-docs/blob/([0-9a-f]{40})/docs/"
                      + re.escape(page) + r"\.mdx$", entry["excerpt"], flags=re.M)
    return match[1] if match else None


def overlay(db, entries):
    """Only apply a complete, single-revision refresh. A fallback also works offline."""
    cached = db.execute("SELECT revision,documents FROM studio_docs WHERE id=1").fetchone()
    if cached and cached[1]:
        pages = json.loads(cached[1])
        if set(pages) == set(PAGES) and all(
            key in entries and _pinned({"excerpt": pages[key]}, path) == cached[0]
            for key, path in PAGES.items()
        ):
            for key in pages:
                entries[key] = {**entries[key], "excerpt": pages[key]}
    attach_pins(entries)


def attach_pins(entries):
    for key, page in PAGES.items():
        if key in entries and (revision := _pinned(entries[key], page)):
            pin = f"https://github.com/{REPOSITORY}/blob/{revision}/docs/{page}.mdx"
            entries[key] = {**entries[key], "source_pin": pin}


def status(db, builtins):
    row = db.execute("SELECT revision,updated,checked,next_due,lease_until,problem FROM studio_docs WHERE id=1").fetchone()
    packaged = _pinned(builtins.get("network-status", {"excerpt": ""}), PAGES["network-status"])
    return {"revision": (row[0] if row else None) or packaged, "updated": row[1] if row else None,
            "checked": row[2] if row else None, "next_due": row[3] if row else None,
            "checking": bool(row and (row[4] or 0) > time.time()), "problem": row[5] if row else None}


def refresh(swarm, *, force=False):
    """One short database transaction on either side of the network work."""
    now = time.time()
    lease = uuid.uuid4().hex
    with swarm._connection(write=True) as db:
        state = status(db, swarm.catalog)
        if state["checking"] or (not force and (state["next_due"] or 0) > now):
            return False
        db.execute("INSERT OR IGNORE INTO studio_docs(id) VALUES(1)")
        db.execute("UPDATE studio_docs SET lease=?,lease_until=? WHERE id=1",
                   (lease, now + (len(PAGES) + 2) * TIMEOUT + 60))
    try:
        revision = head()
        pages = None if revision == state["revision"] else fetch(revision, swarm.catalog)
    except (KeyError, ValueError, TypeError, OSError, EOFError, HTTPException):
        with swarm._connection(write=True) as db:
            db.execute("""UPDATE studio_docs SET lease=NULL, lease_until=NULL, problem=?, next_due=?
                          WHERE id=1 AND lease=?""",
                       ("Couldn’t refresh the docs. Using the last complete copy.", time.time() + BACKOFF, lease))
        return False
    with swarm._connection(write=True) as db:
        checked = time.time()
        if pages:
            db.execute("UPDATE studio_docs SET revision=?, updated=?, documents=? WHERE id=1 AND lease=?",
                       (revision, checked, json.dumps(pages, ensure_ascii=False), lease))
        return bool(db.execute("""UPDATE studio_docs SET checked=?, next_due=?, lease=NULL, lease_until=NULL, problem=NULL
                                  WHERE id=1 AND lease=?""", (checked, checked + INTERVAL, lease)).rowcount)
