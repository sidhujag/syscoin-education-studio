"""Map catalog references to pinned public documentation."""
import json
import re
import urllib.request

REPOSITORY = "syscoin/sys-docs"

TIMEOUT = 12

LIMIT = 500_000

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


def _read(url):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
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
    from .catalog import MAX_SOURCE_BYTES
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


def attach_pins(entries):
    for key, page in PAGES.items():
        if key in entries and (revision := _pinned(entries[key], page)):
            pin = f"https://github.com/{REPOSITORY}/blob/{revision}/docs/{page}.mdx"
            entries[key] = {**entries[key], "source_pin": pin}
