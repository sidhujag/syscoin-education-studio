"""Optional, read-only evidence for agents. These tools never queue or approve work."""
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

from . import documents, research_feed

ROOT = Path(__file__).resolve().parents[1]


DAY = 86_400
_KINDS = {"release": "release published", "merged": "PR merged", "open": "open PR updated"}
_COUNTERPART = {
    "bitcoin/bitcoin": "syscoin/syscoin",
    "ethereum/go-ethereum": "syscoin/go-ethereum",
    "matter-labs/zksync-os": "syscoin/zksync-os",
    "matter-labs/zksync-os-server": "syscoin/zksync-os-server",
}
# Classify public titles locally. Contributor names and free-form upstream text
# never enter the agent's context, even when the title looks innocuous.
_TOPICS = {
    "merge mining": r"auxpow|merge[ -]?mining",
    "batch data": r"blobs?|poda|data availability",
    "batch settlement": r"batches|batch|receipts?|settlement",
    "finality": r"chainlocks?|finality",
    "fees": r"fees?|gas",
    "wallet": r"wallets?|balance|amounts?",
    "RPC": r"rpc|json-rpc",
    "tests": r"tests?|fixtures?",
    "documentation": r"docs?|documentation",
}


def _brief(title, body, *sources):
    return {"title": title, "body": body, "sources": list(sources), "attention": False}


@dataclass(frozen=True)
class _Change:
    repo: str
    kind: str
    at: int
    source: dict
    topic: str
    checked: int

    def line(self, now):
        date = datetime.fromtimestamp(self.at, timezone.utc).date().isoformat()
        topic = f" · {self.topic} (title only)" if self.topic else ""
        sample = datetime.fromtimestamp(self.checked, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return f"{self.source['title']} · {_KINDS[self.kind]} {date} UTC{topic} · sampled {sample} ({now-self.checked}s ago)"


def _change(repo, route, checked, entry, now):
    if not isinstance(entry, dict):
        return None
    kind, at, url = (entry.get(key) for key in ("kind", "at", "url"))
    if type(at) is not int or not now - 14 * DAY <= at <= checked or not isinstance(url, str):
        return None
    title = research_feed._title(entry.get("title"))
    base = f"https://github.com/{repo}/"
    topic = ""
    if route == "releases" and kind == "release":
        if not re.fullmatch(r"(?:zksync-os-(?:server-)?|syscoin-|pali-wallet-)?v?[0-9]{1,6}(?:[.-][0-9]{1,6}){1,4}", title):
            return None
        ref, path = title, "releases/tag/" + title
    elif route == "pulls" and kind in ("merged", "open") and title:
        number = url.removeprefix(base + "pull/")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", number):
            return None
        ref, path = "#" + number, "pull/" + number
        topic = title if title in _TOPICS else next((label for label, pattern in _TOPICS.items()
                      if re.search(r"\b(?:" + pattern + r")\b", title, re.I)), "")
    else:
        return None
    if url != base + path:
        return None
    source = {"title": f"{research_feed.PROJECTS[repo]} {ref}", "url": base + path}
    return _Change(repo, kind, at, source, topic, checked)


def _activity(db_path, now):
    # research_feed.state initializes tables. This reader cannot create schema.
    from . import cloud_readings
    repos = cloud_readings.REPOS if cloud_readings.enabled() else tuple(research_feed.PROJECTS)
    try:
        if isinstance(db_path, sqlite3.Connection):
            reader = nullcontext(db_path)
        elif hasattr(db_path, "org_database"):
            reader = db_path.org_database()
        else:
            uri = Path(db_path).resolve().as_uri() + "?mode=ro"
            reader = closing(sqlite3.connect(uri, uri=True, timeout=0.25))
        with reader as db:
            rows = db.execute(f"""SELECT repo,route,last_success,items FROM research_activity
                WHERE repo IN ({','.join('?' for _ in repos)}) AND route IN ('pulls','releases')
                AND failures=0 AND problem='' AND last_success>? AND last_success<=?
                AND length(items)<=8192""", (*repos, max(0, now - 2 * research_feed.INTERVAL), now)).fetchall()
    except (OSError, sqlite3.Error):
        rows = []
    if not rows:
        return [], "No fresh public GitHub snapshot is available locally."
    changes = []
    for repo, route, checked, raw in rows:
        try:
            entries = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            continue
        if isinstance(entries, list):
            for entry in entries[:6]:
                if change := _change(repo, route, checked, entry, now):
                    changes.append(change)
    changes.sort(key=lambda item: (tuple(_KINDS).index(item.kind), -item.at, item.source["url"]))
    return changes, "The fresh GitHub sample has no usable items dated within 14 days."


# The anchors select passages in the approved, packaged public reading list.
# The Spanish terms are translation suggestions, separate from the source.
_GUIDES = {
    "merge mining": ("architecture", "Auxiliary proof of work lets",
                     "minería combinada (merge mining) · objetivo de dificultad (target)"),
    "batch data": ("data-availability", "For **5 MiB**",
                   "bloque de datos (blob) · identificador (ID) · tamaño de los datos útiles (payload size)"),
    "batch settlement": ("network-status", "Syscoin Core and NEVM share",
                         "lote (batch) · comprobante de ejecución (receipt) · liquidación (settlement)"),
    "finality": ("auxpow-core", "Proof of work gives Core",
                 "finalidad (finality) · bloque anterior en la misma cadena (ancestor)"),
    "fees": ("modular-alignment", "For a directly settled batch",
             "comisión (fee) · emisión (issuance) · coste de ejecución (gas cost)"),
    "data retrieval": ("data-availability", "A reader can check a publication",
                       "recuperación de datos (retrieval) · copia conservada (retained copy)"),
    "batch order": ("data-availability", "In the direct zkSYS design",
                    "orden de los datos (data order) · compromiso del lote (batch commitment)"),
}


def _guide(now, *, topic="", offset=0):
    topics = tuple(_GUIDES)
    start = topics.index(topic) if topic in topics else (int(now) // DAY + offset) % len(topics)
    for name in topics[start:] + topics[:start]:
        key, anchor, terms = _GUIDES[name]
        page = documents.PAGES[key]
        try:
            text = (ROOT / "sources" / f"{key}.md").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        revision = documents._pinned({"excerpt": text}, page)
        line = next((line for line in text.splitlines() if line.startswith(anchor)), "")
        if revision and 0 < len(line) < 550 and "." in line and not re.search(r"[@<>]|https?://", line):
            quote = line[:line.rindex(".") + 1].replace("**", "")
            source = {"title": f"Syscoin docs · {name} · {revision[:8]}",
                      "url": f"https://github.com/{documents.REPOSITORY}/blob/{revision}/docs/{page}.mdx"}
            return name, quote, terms, source
    return None


def _reading(now, intro, *, topic="", offset=0):
    guide = _guide(now, topic=topic, offset=offset)
    if not guide:
        return _brief("Public documentation unavailable", "No pinned reading was found in the bundled sources.")
    name, quote, _, source = guide
    return _brief(f"Syscoin reference · {name}", f"{intro}\n“{quote}”", source)


def engineering(db_path, now):
    """Prioritize releases, then merges, then open PRs, with a related project where available."""
    changes, limitation = _activity(db_path, now)
    if not changes:
        return _reading(now, limitation + " Pinned documentation only.", topic="batch settlement")
    upstream = [item for item in changes if item.repo in _COUNTERPART]
    lead = (upstream or changes)[0]
    related = _COUNTERPART.get(lead.repo)
    chosen = {}
    for item in [lead, *(c for c in changes if c.repo == related), *changes]:
        chosen.setdefault(item.repo, item)
        if len(chosen) == 3:
            break
    scope = "Upstream" if upstream else "Syscoin"
    body = [item.line(now) for item in chosen.values()]
    body.append("Cached GitHub sample only. Downstream inclusion and network activation are unverified.")
    return _brief(f"{scope} activity · {lead.source['title']}", "\n".join(body),
                  *(item.source for item in chosen.values()))


def developers(db_path, now):
    """Surface one concrete change and any relevant documented behavior."""
    changes, limitation = _activity(db_path, now)
    if not changes:
        return _reading(now, limitation + " The pinned example has no accompanying test result.", offset=2)
    item = min(changes, key=lambda c: (c.kind == "release", c.repo in _COUNTERPART, not c.topic))
    sources = [item.source]
    body = [item.line(now), "Metadata only. Implementation behavior and test results are unverified."]
    if item.topic in _GUIDES and (guide := _guide(now, topic=item.topic)) and guide[0] == item.topic:
        body.append(f"Separate Syscoin documentation reference — “{guide[1]}”")
        sources.append(guide[3])
    return _brief(f"Change reference · {item.source['title']}", "\n".join(body), *sources)


def marketing(db_path, now):
    """Public source material only. Drafts and local media never enter this tool."""
    return _reading(now, "Pinned Syscoin documentation. Current deployment and audience reach are unverified.")


_REGIONS = ("Spanish-speaking communities", "Africa", "India", "North America",
            "Europe", "Emerging markets", "Global")


def community(db_path, now, region):
    """Optional terminology grounded in public docs, independent of the private intake."""
    region = region if region in _REGIONS else "Global"
    offset = _REGIONS.index(region) + 1
    if region == _REGIONS[0] and (guide := _guide(now, offset=offset)):
        _, quote, terms, source = guide
        return _brief("Glosario en español · " + terms.partition(" (")[0], f"Traducciones sugeridas · {terms}.\n"
                      f"Referencia en inglés — “{quote}”\nSin datos sobre preferencias de la comunidad.", source)
    return _reading(now, f"Public reading for {region}. Regional feedback and language preferences are unknown.",
                    offset=offset)
