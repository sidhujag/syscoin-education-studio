"""Resolve narrowly scoped public Syscoin source metadata to immutable GitHub URLs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ORG = "syscoin"
CORE_REPOS = ("syscoin", "go-ethereum")
REPOS = (*CORE_REPOS, "sys-docs", "pali-wallet", "sysethereum-contracts", "syscointx-js", "blockbook",
         "zksys-bridge", "zksync-airbender-prover", "zksync-os-server", "syscoin-bridge", "pali-wallet-sdk")
REPO_NAMES = {
    "go-ethereum": ("sysgeth", "go-ethereum", "geth", "nevm"),
    "syscoin": ("syscoin core", "syscoin daemon", "syscoind", "chainlock", "chainlocks", "auxpow", "sentrynodes"),
    "sys-docs": ("syscoin docs", "sys-docs"),
    "pali-wallet": ("pali-wallet", "pali wallet", "pali"),
    "sysethereum-contracts": ("sysethereum-contracts",),
    "syscointx-js": ("syscointx-js",),
    "blockbook": ("blockbook",),
    "zksys-bridge": ("zksys-bridge", "zksys bridge"),
    "zksync-airbender-prover": ("zksync-airbender-prover", "airbender"),
    "zksync-os-server": ("zksync-os-server",),
    "syscoin-bridge": ("syscoin-bridge", "syscoin bridge"),
    "pali-wallet-sdk": ("pali-wallet-sdk",),
}
SHA = re.compile(r"[0-9a-f]{40}", re.I)
SHA_INPUT = re.compile(r"[0-9a-f]{7,40}", re.I)
URLS = re.compile(r"https?://[^\s<>\]\"']{1,1800}", re.I)
STOP = frozenset(("syscoin", "stack", "latest", "active", "current", "code", "branch", "ref", "release", "help",
                  "can", "the", "this", "that", "what", "which", "there", "review", "advisory", "concern", "about",
                  "defensive", "whether", "receiving", "team", "source", "github", "change", "find", "against"))
MAX_REQUESTS = 22
MAX_LINKS = 5
MAX_RESPONSE = 1_750_000
REQUEST_TIMEOUT = 5
TOTAL_LOOKUP_SECONDS = 18


class ReferenceError(ValueError):
    pass


class _Missing(ReferenceError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Budget:
    def __init__(self, limit=MAX_REQUESTS):
        self.remaining = limit
        self.deadline = time.monotonic() + TOTAL_LOOKUP_SECONDS
        self.lock = threading.Lock()

    def take(self):
        with self.lock:
            seconds = self.deadline - time.monotonic()
            if not self.remaining or seconds <= 0:
                raise ReferenceError("Local GitHub lookup budget was reached.")
            self.remaining -= 1
            return min(REQUEST_TIMEOUT, seconds)


def _api(path, budget):
    timeout = budget.take()
    request = Request(
        "https://api.github.com/" + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Syscoin-Education-Studio-Source-Resolver",
            "X-GitHub-Api-Version": "2026-03-10",
        },
        method="GET",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except HTTPError as error:
        status = error.code
        error.close()
        if status == 404 or status == 422:
            raise _Missing("GitHub did not identify that ref or path.") from None
        raise ReferenceError(f"GitHub metadata request failed (HTTP {status}).") from None
    except (URLError, TimeoutError, OSError):
        raise ReferenceError("GitHub metadata was unavailable.") from None
    if len(raw) > MAX_RESPONSE:
        raise ReferenceError("GitHub metadata response exceeded the local limit.")
    try:
        return json.loads(raw)
    except (UnicodeError, ValueError):
        raise ReferenceError("GitHub did not return valid metadata.") from None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _repo(value):
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower().removesuffix(".git")
    if "/" in normalized:
        normalized = normalized.removeprefix(ORG + "/")
    return normalized if normalized in REPOS else None


def _clean(value, maximum=230):
    return " ".join(value.split())[:maximum] if isinstance(value, str) else ""


def _path(value):
    return "/".join(quote(piece, safe="") for piece in value.split("/"))


def _sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ReferenceError("GitHub did not return a full commit SHA.")
    return value.lower()


def _repository(info):
    if not isinstance(info, dict):
        raise ReferenceError("GitHub omitted repository identity.")
    name = info.get("full_name", "")
    if not isinstance(name, str) or not name.lower().startswith(ORG + "/"):
        raise ReferenceError("That source repository is outside the trusted Syscoin organization.")
    repo = _repo(name)
    if repo is None:
        raise ReferenceError("That repository is outside the trusted Syscoin source set.")
    return repo


def _link_parts(link):
    try:
        parsed = urlsplit(link)
        parts = [unquote(part) for part in parsed.path.strip("/").split("/")]
    except ValueError:
        raise ReferenceError("Invalid GitHub link.") from None
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        raise ReferenceError("Source references must use the exact HTTPS github.com host.")
    if len(parts) < 2 or parts[0].lower() != ORG or not (repo := _repo(parts[1])):
        raise ReferenceError("That link does not identify a trusted Syscoin repository.")
    if len(parts) > 22 or any(
        not part or len(part) > 400 or "\\" in part or any(ord(char) < 32 or ord(char) == 127 for char in part)
        or any(subpart in (".", "..", "") for subpart in part.split("/"))
        for part in parts
    ):
        raise ReferenceError("Invalid or ambiguous GitHub source path.")
    return repo, parts[2:]


def _base(repo):
    return f"https://github.com/{ORG}/{repo}"


def _candidate(kind, repo, sha, original_url, **fields):
    return {
        "kind": kind,
        "repo": f"{ORG}/{repo}",
        "ref": sha,
        "sha": sha,
        "head_sha": sha,
        "base_sha": None,
        "branch": None,
        "base_branch": None,
        "pinned_url": f"{_base(repo)}/commit/{sha}",
        "original_url": original_url,
        "title": "",
        "state": None,
        "qualification": "Source revision verified through public GitHub metadata. Deployment was not checked.",
        "observed_at": _now(),
        **fields,
    }


def _commit(repo, ref, budget):
    item = _api(f"repos/{ORG}/{repo}/commits/{quote(ref, safe='')}", budget)
    sha = _sha(item.get("sha") if isinstance(item, dict) else None)
    if SHA_INPUT.fullmatch(ref) and not sha.startswith(ref.lower()):
        raise ReferenceError("The returned commit does not match the supplied SHA.")
    return item, sha


def _pr(repo, item, original_url):
    try:
        head, base = item["head"], item["base"]
        if _repository(base["repo"]) != repo:
            raise ReferenceError("The pull request does not target the linked repository.")
        head_repo = _repository(head.get("repo"))
        sha, base_sha = _sha(head["sha"]), _sha(base["sha"])
        number = int(item["number"])
    except (KeyError, TypeError):
        raise ReferenceError("GitHub did not return complete pull request provenance.") from None
    return _candidate(
        "pull-request", repo, sha, original_url, ref=f"#{number}", number=number,
        base_sha=base_sha, branch=_clean(head.get("ref")), base_branch=_clean(base.get("ref")),
        head_repo=f"{ORG}/{head_repo}", base_repo=f"{ORG}/{repo}", title=_clean(item.get("title")),
        pinned_url=f"{_base(head_repo)}/commit/{sha}",
        state=_clean(item.get("state"), 40), updated_at=_clean(item.get("updated_at"), 40),
        qualification="Pull request head and base at lookup time. This candidate revision is distinct from a deployed release.",
    )


def _release(repo, tag, original_url, budget):
    item = _api(f"repos/{ORG}/{repo}/releases/tags/{quote(tag, safe='')}", budget)
    if not isinstance(item, dict) or item.get("tag_name") != tag or item.get("draft"):
        raise ReferenceError("GitHub did not identify a published release for that tag.")
    _, sha = _commit(repo, "refs/tags/" + tag, budget)
    state = "prerelease" if item.get("prerelease") else "published"
    return _candidate(
        "release", repo, sha, original_url, ref=tag, state=state,
        title=_clean(item.get("name")) or tag, published_at=_clean(item.get("published_at"), 40),
        qualification="Published GitHub release tag resolved to its commit. Deployment was not checked.",
    )


def _resolve_path(repo, action, rest, original_url, budget):
    for stop in [*range(min(len(rest), 9), 1, -1), 1]:
        ref = "/".join(rest[:stop])
        if SHA_INPUT.fullmatch(ref):
            _, sha = _commit(repo, ref, budget)
            variants = [("commit", sha)]
        else:
            variants = []
            try:
                _, sha = _commit(repo, ref, budget)
            except _Missing:
                continue
            for kind, refspace in (("branch", "heads"), ("tag", "tags")):
                try:
                    _, checked = _commit(repo, f"refs/{refspace}/{ref}", budget)
                    variants.append((kind, checked))
                except _Missing:
                    pass
            if not variants:
                continue
        tail = "/".join(rest[stop:])
        candidates = []
        for kind, sha in variants:
            if action == "blob" and not tail:
                continue
            if tail:
                try:
                    metadata = _api(f"repos/{ORG}/{repo}/contents/{_path(tail)}?ref={sha}", budget)
                except _Missing:
                    continue
                expected = isinstance(metadata, dict) and metadata.get("type") in ("file", "symlink", "submodule")
                if action == "blob" and not expected or action == "tree" and not isinstance(metadata, list):
                    continue
            formatted = f"{_base(repo)}/{action}/{sha}" + (("/" + _path(tail)) if tail else "")
            candidates.append(_candidate(
                kind, repo, sha, original_url, ref=ref, branch=ref if kind == "branch" else None,
                path=tail or None, pinned_url=formatted,
                qualification=f"{kind.title()} path pinned to its observed commit. Deployment was not checked.",
            ))
        if candidates:
            return candidates
    raise ReferenceError("GitHub could not verify an exact branch, tag, commit, or file for that link.")


def _explicit(link, budget):
    repo, parts = _link_parts(link)
    if not parts:
        return [_default(repo, budget, link)]
    if parts[0] == "pull" and 2 <= len(parts) <= 3 and re.fullmatch(r"[1-9][0-9]{0,7}", parts[1]):
        number = int(parts[1])
        item = _api(f"repos/{ORG}/{repo}/pulls/{number}", budget)
        if not isinstance(item, dict) or item.get("number") != number:
            raise ReferenceError("GitHub returned different pull request metadata.")
        return [_pr(repo, item, link)]
    if parts[0] == "commit" and len(parts) == 2 and SHA_INPUT.fullmatch(parts[1]):
        item, sha = _commit(repo, parts[1], budget)
        return [_candidate("commit", repo, sha, link, title=_clean((item.get("commit") or {}).get("message")))]
    if parts[:2] == ["releases", "tag"] and len(parts) >= 3:
        return [_release(repo, "/".join(parts[2:]), link, budget)]
    if parts[0] in ("tree", "blob") and len(parts) >= 2:
        return _resolve_path(repo, parts[0], parts[1:], link, budget)
    raise ReferenceError("Supply a GitHub repository, pull request, commit, release tag, or tree/blob link.")


def _default(repo, budget, original_url=None):
    meta = _api(f"repos/{ORG}/{repo}", budget)
    if _repository(meta) != repo:
        raise ReferenceError("GitHub returned different repository metadata.")
    branch = _clean(meta.get("default_branch"))
    if not branch:
        raise ReferenceError("GitHub did not expose a default branch.")
    _, sha = _commit(repo, "refs/heads/" + branch, budget)
    branch_url = f"{_base(repo)}/tree/{_path(branch)}"
    return _candidate(
        "default-branch", repo, sha, original_url or branch_url, ref=branch, branch=branch,
        pinned_url=f"{_base(repo)}/tree/{sha}",
        qualification="Default upstream branch at lookup time. No specific workstream or deployed release was identified.",
    )


def _topic_repos(topic, hint):
    if hint is not None:
        repo = _repo(hint)
        if repo is None:
            raise ReferenceError("Repository hint must identify a trusted Syscoin repository.")
        return [repo]
    found = [
        repo for repo, aliases in REPO_NAMES.items()
        if any(re.search(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])", topic, re.I) for alias in aliases)
    ]
    if re.search(r"\b(?:pq|post[- ]quantum|hash[- ]based signature|slh[- ]?dsa|wots)\b", topic, re.I):
        found.extend(CORE_REPOS)
    return list(dict.fromkeys(found))[:4] or list(CORE_REPOS)


def _terms(value):
    text = value.casefold()
    text = re.sub(r"post[-_ ]+quantum|quantum[-_ ]+resistant|slh[-_ ]?dsa|wots\+|sphincs\+", " pq ", text)
    terms = set(re.findall(r"[a-z0-9]{2,}", text)) - STOP
    if "chainlocks" in terms:
        terms.discard("chainlocks")
        terms.add("chainlock")
    return terms


def _pull_candidates(repo, terms, budget):
    item = _api(f"repos/{ORG}/{repo}/pulls?state=open&per_page=25&sort=updated&direction=desc", budget)
    if not isinstance(item, list):
        raise ReferenceError("GitHub did not return an open pull request list.")
    scored = []
    for row in item:
        if not isinstance(row, dict):
            continue
        head = row.get("head") if isinstance(row.get("head"), dict) else {}
        base = row.get("base") if isinstance(row.get("base"), dict) else {}
        title_matches = len(terms & _terms(_clean(row.get("title"))))
        head_matches = len(terms & _terms(_clean(head.get("ref"))))
        base_matches = len(terms & _terms(_clean(base.get("ref"))))
        score = title_matches * 4 + head_matches * 3 + base_matches
        if score < 1:
            continue
        try:
            candidate = _pr(repo, row, f"{_base(repo)}/pull/{int(row.get('number'))}")
        except (ReferenceError, ValueError, TypeError):
            continue
        candidate["matched_via"] = "base branch" if not (title_matches or head_matches) else "title or head branch"
        scored.append((score, candidate))
    return scored


def resolve(topic, *, links=None, repo_hint=None):
    """Return exact source candidates, alternatives, and explicit unresolved input."""
    query = _clean(topic, 1000)
    result = {"query": query, "observed_at": _now(), "status": "unresolved", "candidates": [], "unresolved": []}
    if isinstance(links, str):
        links = [links]
    explicit_links = links if isinstance(links, (list, tuple)) else []
    mentioned = [link for link in URLS.findall(query) if re.match(r"https?://github\.com/", link, re.I)]
    raw_links = [link for link in explicit_links[:MAX_LINKS + 1] if isinstance(link, str)] + mentioned
    supplied = list(dict.fromkeys(link.rstrip(".,;:)")[:1800] for link in raw_links if link.strip()))
    budget = _Budget()
    records = []
    if supplied:
        for link in supplied[:MAX_LINKS]:
            try:
                records.extend(_explicit(link, budget))
            except ReferenceError as error:
                result["unresolved"].append({"link": link, "reason": str(error)})
        if len(supplied) > MAX_LINKS:
            result["unresolved"].append({"link": None, "reason": "The bounded lookup omitted extra supplied references."})
    else:
        try:
            repos = _topic_repos(query, repo_hint)
        except ReferenceError as error:
            result["unresolved"].append({"link": None, "reason": str(error)})
            return result

        shorthand = re.search(r"(?<![\w/-])(?:(syscoin/[\w.-]+))?#([1-9][0-9]{0,7})\b", query, re.I)
        bare_sha = next(
            (word for word in re.findall(r"\b[0-9a-f]{7,40}\b", query, re.I)
             if len(word) == 40 or not word.isdigit()),
            None,
        )
        if shorthand or bare_sha:
            hint = _repo(shorthand[1]) if shorthand and shorthand[1] else None
            if shorthand and shorthand[1] and hint is None:
                result["unresolved"].append({"link": shorthand[0], "reason": "The shorthand repository is outside the trusted source set."})
                return result
            for repo in [hint] if hint else repos:
                link = f"{_base(repo)}/" + ("pull/" + shorthand[2] if shorthand else "commit/" + bare_sha)
                try:
                    records.extend(_explicit(link, budget))
                except ReferenceError as error:
                    result["unresolved"].append({"link": link, "reason": str(error)})
        else:
            terms = _terms(query)
            ranked = []
            if terms:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = {repo: pool.submit(_pull_candidates, repo, terms, budget) for repo in repos}
                    for repo, attempt in futures.items():
                        try:
                            ranked.extend(attempt.result())
                        except ReferenceError as error:
                            result["unresolved"].append({"link": f"{_base(repo)}/pulls", "reason": str(error)})
            if ranked:
                ranked.sort(key=lambda pair: (-pair[0], pair[1]["repo"], pair[1]["number"]))
                records = [candidate for _, candidate in ranked[:6]]
            else:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = {repo: pool.submit(_default, repo, budget) for repo in repos}
                    for repo, attempt in futures.items():
                        try:
                            records.append(attempt.result())
                        except ReferenceError as error:
                            result["unresolved"].append({"link": _base(repo), "reason": str(error)})
    unique = {}
    for item in records:
        unique.setdefault((item["repo"], item["sha"], item.get("path"), item.get("ref")), item)
    result["candidates"] = list(unique.values())
    result["status"] = "ambiguous" if len(unique) > 1 else "resolved" if unique else "unresolved"
    return result
