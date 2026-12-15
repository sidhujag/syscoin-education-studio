"""Public development snapshots for the local desk. Chat only reads the cache."""

from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPException
import json
import re
import time

from . import community, documents, triage
from .capabilities import ROOT, connect


# In warm-up order. Two anonymous GETs per repository per hour, one per tick.
PROJECTS = {
    "syscoin/syscoin": "Syscoin Core",
    "syscoin/zksync-os-server": "zkSYS server",
    "matter-labs/zksync-os-server": "ZKsync OS server",
    "syscoin/pali-wallet": "Pali",
    "syscoin/syscoin-bridge": "Syscoin Bridge app",
    "syscoin/go-ethereum": "NEVM",
    "syscoin/zksync-os": "zkSYS execution",
    "matter-labs/zksync-os": "ZKsync OS",
    "ethereum/go-ethereum": "Geth",
    "bitcoin/bitcoin": "Bitcoin Core",
    "syscoin/zksys-bridge": "zkSYS Bridge",
}
BRIDGE_ALIASES = {
    "syscoin bridge": "syscoin/syscoin-bridge", "syscoin-bridge": "syscoin/syscoin-bridge",
    "zksys bridge": "syscoin/zksys-bridge", "zksys-bridge": "syscoin/zksys-bridge",
}
ROUTES = {
    "pulls": "pulls?state=all&sort=updated&direction=desc&per_page=6",
    "releases": "releases/latest",
}
INTERVAL = 3600
LEASE = 60
_RATE_LIMIT = "GitHub rate limit reached."
STATUS_URL = "https://docs.syscoin.org/docs/" + documents.PAGES["network-status"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS research_activity (
    repo TEXT, route TEXT, last_checked INTEGER DEFAULT 0, last_success INTEGER DEFAULT 0,
    next_due INTEGER DEFAULT 0, lease_until INTEGER DEFAULT 0, failures INTEGER DEFAULT 0,
    problem TEXT DEFAULT '', items TEXT DEFAULT '[]', PRIMARY KEY (repo, route))
"""


def init(db_path):
    with closing(connect(db_path)) as db, db:
        _rows(db)


def _rows(db):
    documents.init(db)
    db.execute(SCHEMA)
    keys = [(repo, route) for route in ROUTES for repo in PROJECTS]
    saved = {(row["repo"], row["route"]): row for row in db.execute("SELECT * FROM research_activity")}
    if missing := [key for key in keys if key not in saved]:
        # A newly added project must also wait out a prior platform-wide limit.
        pause = max((row["next_due"] for row in saved.values() if row["problem"] == _RATE_LIMIT), default=0)
        db.executemany("INSERT OR IGNORE INTO research_activity(repo,route,next_due) VALUES(?,?,?)",
                       [(repo, route, pause) for repo, route in missing])
        saved = {(row["repo"], row["route"]): row for row in db.execute("SELECT * FROM research_activity")}
    return [saved[key] for key in keys]


def _title(value):
    if not isinstance(value, str) or len(value) > 512 or triage.SECRET.search(value) or community.INLINE_SECRET.search(value):
        return ""
    if re.search(r"https?://|[<>\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", value, re.I):
        return ""
    value = " ".join(value.split())
    return value if len(value) <= 120 else value[:119] + "…"


def _snapshot(repo, route, records, now):
    """Keep a bounded sample so an exact PR question can use an older item."""
    if route == "releases":
        records = [records]
    if not isinstance(records, list):
        raise ValueError("Invalid GitHub list")
    latest, invalid = {}, False
    for record in records[:6]:
        if not isinstance(record, dict):
            raise ValueError("Invalid GitHub record")
        if route == "pulls":
            if record.get("state") == "closed" and not record.get("merged_at"):
                continue
            kind = "merged" if record.get("merged_at") else "open"
            if record.get("state") != ("closed" if kind == "merged" else "open"):
                raise ValueError("Invalid pull request state")
            title = _title(record.get("title"))
            at = community._epoch(record.get("merged_at") or record.get("updated_at"))
            number = community._digits(record.get("number"))
            path = "pull/" + number if number else ""
        else:
            if record.get("draft") is not False or record.get("prerelease") is not False:
                raise ValueError("Expected a published full release")
            kind = "release"
            title = _title(record.get("tag_name"))
            at = community._epoch(record.get("published_at"))
            path = "releases/tag/" + title if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}", title) else ""
        url = f"https://github.com/{repo}/{path}"
        if not title or not path or record.get("html_url") != url or not 0 < at <= now + 300:
            invalid = True
            continue
        latest[url] = {"kind": kind, "title": title, "at": at, "url": url}
    if invalid and not latest:
        raise ValueError("No usable public activity")
    return list(latest.values())


def poll(swarm, *, now=None):
    """Reserve one endpoint, releasing SQLite before any network work."""
    now = int(time.time()) if now is None else now
    with closing(connect(swarm.db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = _rows(db)
        if any(row["lease_until"] > now for row in rows):
            return False
        row = min(rows, key=lambda item: item["next_due"])
        if row["next_due"] > now:
            return False
        repo, route = row["repo"], row["route"]
        db.execute("UPDATE research_activity SET last_checked=?,lease_until=? WHERE repo=? AND route=?",
                   (now, now + LEASE, repo, route))
    problem, delay, limited = "", INTERVAL, False
    try:
        records, _ = community._request(f"{community.GITHUB}/repos/{repo}/{ROUTES[route]}", github=True)
        items = json.dumps(_snapshot(repo, route, records, now), ensure_ascii=False)
    except (community.FeedError, ValueError, OSError, HTTPException, RecursionError) as error:
        limited = isinstance(error, community.FeedError) and error.platform_wide
        problem = _RATE_LIMIT if limited else f"Couldn’t refresh {repo} {route}."
        delay = max(min(6 * INTERVAL, INTERVAL * 2 ** min(row["failures"], 3)), getattr(error, "retry_after", 0))
        items = row["items"]
    with closing(connect(swarm.db_path)) as db, db:
        saved = db.execute("""UPDATE research_activity SET last_success=?,next_due=?,lease_until=0,
                              failures=?,problem=?,items=? WHERE repo=? AND route=? AND lease_until=?""",
                           (row["last_success"] if problem else now, now + delay,
                            row["failures"] + 1 if problem else 0, problem, items, repo, route, now + LEASE))
        if saved.rowcount and limited:
            db.execute("UPDATE research_activity SET next_due=max(next_due,?)", (now + delay,))
    return bool(saved.rowcount and not problem)


def _roadmap(db, catalog, now):
    # Dashboard callers only have the database. Apply the same all-pages overlay
    # as Swarm.research_sources(), keeping the packaged page available offline.
    if catalog is None:
        catalog = {key: {"excerpt": ""} for key in documents.PAGES}
        catalog["network-status"]["excerpt"] = (ROOT / "sources/network-status.md").read_text(encoding="utf-8")
        documents.overlay(db, catalog)
    source = catalog.get("network-status", {})
    status = documents.status(db, catalog)
    checked = int(status["checked"] or 0)
    revision = documents._pinned(source, documents.PAGES["network-status"]) if source else None
    stale = bool(status["problem"] or not checked or not 0 <= now - checked < 2 * documents.INTERVAL
                 or not revision or revision != status["revision"])
    entries = []
    for line in source.get("excerpt", "").splitlines():
        # The two-column development table begins each status with bold text.
        match = re.fullmatch(r"\s*\|\s*([^|]{1,96}?)\s*\|\s*\*\*([^*|]{1,96})\*\*[^|]*\|\s*", line)
        if match and (title := _title(match[1])) and (label := _title(match[2].rstrip("."))):
            entries.append({"title": title, "status": label, "url": STATUS_URL})
    return {"roadmap": entries[:12], "docs_checked": checked, "docs_stale": stale, "docs_revision": revision}


def state(db_path, *, now=None, catalog=None, pull_number=None):
    now = int(time.time()) if now is None else now
    with closing(connect(db_path)) as db, db:
        rows = _rows(db)
        docs = _roadmap(db, catalog, now)
    items, fresh, stale = [], 0, False
    for row in rows:
        old = bool(row["problem"] or (row["last_success"] and not 0 <= now - row["last_success"] < 2 * INTERVAL))
        stale |= old
        fresh += int(bool(row["last_success"]) and not old)
        repo = row["repo"]
        seen = set()
        for item in sorted(json.loads(row["items"]), key=lambda candidate: candidate["at"], reverse=True):
            if pull_number and item["url"] != f"https://github.com/{repo}/pull/{pull_number}":
                continue
            if item["kind"] in seen:
                continue
            seen.add(item["kind"])
            items.append({**item, "project": PROJECTS[repo], "repo": repo,
                          "upstream": not repo.startswith("syscoin/"), "stale": old})
    status = "ready" if fresh == len(rows) else "partial" if fresh else "stale" if stale else "pending"
    return {
        "status": status, "stale": stale, "checked": fresh, "total": len(rows),
        "last_checked": max(row["last_checked"] for row in rows),
        "last_success": max(row["last_success"] for row in rows),
        "next_due": min(max(row["next_due"], row["lease_until"]) for row in rows),
        "problem": next((row["problem"] for row in rows if row["problem"]), ""),
        "items": sorted(items, key=lambda entry: entry["at"], reverse=True), **docs,
    }


def _bridge_projects(query):
    # Keep an explicit owner intact. A different owner's fork cannot match
    # the local sample just because its short name is one of our aliases.
    names = re.findall(r"(?<![\w.-])(?:[\w.-]+/)?(?:syscoin|zksys)[ -]bridge(?![\w-])", query.casefold())
    return {BRIDGE_ALIASES.get(name, name) for name in names}


def _headlines(items, query, upstream, syscoin, pull_number):
    """Use one item per repo. A busy upstream shouldn't crowd out both Syscoin layers."""
    scope = []
    if re.search(r"\bpali\b", query):
        scope.append("pali-wallet")
    if re.search(r"\bbridge\b", query):
        scope.extend(_bridge_projects(query) or ("syscoin/syscoin-bridge",))
    elif re.search(r"\b(?:zksys|zk[- ]?sync|matter labs)\b", query):
        scope.append("zksync-os")
    if re.search(r"\b(?:nevm|sysgeth|geth|go-ethereum)\b", query):
        scope.append("go-ethereum")
    if "bitcoin core" in query:
        scope.append("bitcoin/bitcoin")
    if "syscoin core" in query or (syscoin and "zksync-os" in scope):
        scope.append("syscoin/syscoin")
    direct = re.search(r"\b([\w.-]+/[\w.-]+)(?:/pull/|#)\d+", query)
    kinds = [kind for pattern, kind in ((r"\breleases?\b", "release"), (r"\bmerged\b", "merged"),
                                         (r"\bopen prs?\b", "open")) if re.search(pattern, query)]
    latest = {}
    for item in items:
        if direct and direct[1] != item["repo"]:
            continue
        if not direct and item["upstream"] != upstream and not (syscoin and upstream):
            continue
        if scope and not any(item["repo"] == part if "/" in part else part in item["repo"] for part in scope):
            continue
        if kinds and not pull_number and item["kind"] not in kinds:
            continue
        latest.setdefault(item["repo"], item)
    if len(latest) > 4 and syscoin:
        # Keep the newest result for each requested group, then fill by date.
        groups = {}
        for repo, item in latest.items():
            group = "upstream" if item["upstream"] else "zkSYS" if "zksync-os" in repo else "Syscoin"
            if repo == "syscoin/syscoin":
                group = "Core"
            groups.setdefault(group, repo)
        keep = list(dict.fromkeys([*groups.values(), *latest]))[:4]
        return [item for repo, item in latest.items() if repo in keep]
    return list(latest.values())[:4]


def answer(swarm, text):
    """Answer scoped news questions without spending a model call or starting work."""
    query = text.casefold().replace("’", "'")
    if re.search(r"\b(?:commission|create|draft|write|make|publish|post(?![- ]quantum)|send|investigate|review|campaign|"
                 r"preview|inbox|explain|compare|tutorial|episode|video|article|desk|rpc|uptime|outage|"
                 r"validator|sequencer|height|blocks?|health|syncing|offline|how (?:does|do|can)|why|"
                 r"merged? mining|active|activated|activation|deployed)\b", query):
        return None
    if re.match(r"(?:please )?research\b", query):
        return None
    roadmap = re.search(r"\b(?:road ?map|planned|plans|what(?:'?s| is) next)\b", query)
    syscoin = bool(re.search(r"\bsys(?:coin)?\b", query))
    upstream = bool(re.search(r"\b(?:upstream|bitcoin core|matter labs|geth|zk[- ]?sync)\b", query))
    project = syscoin or re.search(r"\b(?:zksys|pali|nevm|sysgeth|go-ethereum|bridge)\b", query)
    numbers = set(re.findall(r"(?:#|/pull/|\b(?:pr|pull request) (?:number )?)([1-9]\d*)\b", query))
    if len(numbers) > 1:
        return None
    pull_number = next(iter(numbers), None)
    activity = pull_number or re.search(r"\b(?:going on|happening|doing|(?:what'?s|what is|anything) new|what(?:'?s| is) up with|news|updates?|latest|"
                         r"recent|changed|activity|"
                         r"developments?|releases?|merged|open prs?|progress)\b", query)
    if not (project or upstream or re.search(r"\broad ?map\b", query)) or not (activity or roadmap or "upstream" in query):
        return None
    data = state(swarm.db_path, catalog=swarm.research_sources(), pull_number=pull_number)
    lines = []
    if activity or "upstream" in query:
        for item in _headlines(data["items"], query, upstream, syscoin, pull_number):
            when = datetime.fromtimestamp(item["at"], timezone.utc).strftime("%Y-%m-%d")
            label = {"release": "release", "open": "open PR updated", "merged": "merged PR"}[item["kind"]]
            name = ("Upstream " if item["upstream"] else "") + item["project"]
            suffix = " (cached, stale)" if item["stale"] else ""
            lines.append(f"{name} · {label} · {when}{suffix} — {item['title']} {item['url']}")
        if not lines and pull_number:
            lines.append(f"PR #{pull_number} is missing from this GitHub sample. I can’t confirm its status here.")
        elif not lines:
            lines.append("No matching activity in the cached GitHub sample." if data["last_success"]
                         else "The first GitHub snapshot is still pending.")
        if data["status"] != "ready":
            lines.append(f"Fresh GitHub checks {data['checked']}/{data['total']}. {data['problem']}".rstrip())
    if roadmap and upstream and not syscoin:
        lines.append("Syscoin’s network documentation doesn’t establish upstream delivery plans.")
    elif roadmap or (not pull_number and not upstream and not data["last_success"]):
        entries = data["roadmap"]
        subject = re.search(r"\b(?:zksys|pali|nevm|bridge|bitcoin|chainlocks|frame accounts|core|quantum)\b", query)
        if bridges := _bridge_projects(query):
            entries = [item for item in entries if bridges & _bridge_projects(item["title"])]
        elif subject and not (syscoin and "zksys" in query):
            entries = [item for item in entries if subject[0] in (item["title"] + item["status"]).casefold()]
        label = "Cached network documentation" if data["docs_stale"] else "Network documentation"
        if data["docs_revision"]:
            label += f" ({data['docs_revision'][:8]})"
        details = " · ".join(f"{item['title']} ({item['status']})" for item in entries[:8])
        lines.append(f"{label} — {details or 'No matching roadmap entry in the network status table.'} {STATUS_URL}")
    elif not upstream or syscoin:
        lines.append(f"Check network activation separately at {STATUS_URL}")
    return "\n".join(lines)
