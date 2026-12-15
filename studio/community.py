"""Read-only community inputs for subscriptions to first-party public discussions."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from . import attention, triage
from .capabilities import connect

GITHUB = "https://api.github.com"
X_API = "https://api.x.com"
REPOS = ("syscoin/syscoin", "syscoin/go-ethereum", "syscoin/pali-wallet", "syscoin/sys-docs")
INITIAL_LOOKBACK = 3600
GITHUB_INTERVAL = 1800
X_INTERVAL = 1800
PAGE_SIZE = 25
PAGE_BUDGET = 2
INTAKE_BUDGET = 12
BACKLOG_INTERVAL = 300
MAX_RESPONSE = 1_250_000
LEASE = 180
REPO = re.compile(r"syscoin/[a-z0-9][a-z0-9._-]{0,79}\Z", re.IGNORECASE)
GITHUB_LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\Z")
X_LOGIN = re.compile(r"[A-Za-z0-9_]{1,15}\Z")
NUMERIC_ID = re.compile(r"[1-9][0-9]{0,19}\Z")
AUTOMATION = re.compile(r"(?:^|[-_])bot(?:$|[-_])|dependabot|renovate|github-actions|codecov", re.IGNORECASE)
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
INLINE_SECRET = re.compile(
    r"\b(?:[A-Za-z][\w.-]*[_-])?(?:api[_-]?key|(?:access|auth|refresh)[_-]?token|client[_-]?secret|password)"
    r"""["']?\s*[:=]\s*["']?[A-Za-z0-9_./+=!-]{16,}""",
    re.IGNORECASE,
)

DDL = """
CREATE TABLE IF NOT EXISTS community_feeds(
 id TEXT PRIMARY KEY, provider TEXT NOT NULL, watermark TEXT NOT NULL,
 pending TEXT NOT NULL DEFAULT '', page TEXT NOT NULL DEFAULT '',
 baseline INTEGER NOT NULL, next_due INTEGER NOT NULL DEFAULT 0,
 last_checked INTEGER NOT NULL DEFAULT 0, last_success INTEGER NOT NULL DEFAULT 0,
 imported INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
 error TEXT NOT NULL DEFAULT '', lease TEXT, lease_until INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS community_seen(
 event_key TEXT PRIMARY KEY, stored_at INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class Feed:
    id: str
    provider: str
    target: str
    route: str
    label: str
    interval: int


class FeedError(RuntimeError):
    def __init__(self, message, *, retry_after=0, platform_wide=False, status=None):
        super().__init__(message)
        self.retry_after = retry_after
        self.platform_wide = platform_wide
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _iso(when):
    return datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(value):
    if not isinstance(value, str) or len(value) > 40:
        return 0
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(stamp.timestamp()) if stamp.tzinfo is not None else 0
    except (ValueError, OverflowError, OSError):
        return 0


def _digits(value):
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and NUMERIC_ID.fullmatch(value) else ""


def _x_target():
    return _digits(os.environ.get("STUDIO_X_USER_ID")) if os.environ.get("STUDIO_X_READ_TOKEN") else ""


def _repos():
    raw = os.environ.get("STUDIO_GITHUB_COMMUNITY_REPOS")
    if raw is None:
        return REPOS
    return tuple(dict.fromkeys(v.strip().lower() for v in raw.split(",") if REPO.fullmatch(v.strip())))[:8]


def _configured_feeds():
    feeds = []
    for repo in _repos():
        feeds.append(Feed("github:" + repo + ":discussion", "github", repo, "issues/comments", repo + " discussion", GITHUB_INTERVAL))
        feeds.append(Feed("github:" + repo + ":review", "github", repo, "pulls/comments", repo + " review comments", GITHUB_INTERVAL))
    account_id = _x_target()
    if account_id:
        feeds.append(Feed("x:" + account_id, "x", account_id, "/2/users/" + account_id + "/mentions", "Owned X account mentions", X_INTERVAL))
    return feeds


def _init(path):
    with closing(connect(path)) as db, db:
        db.executescript(DDL)


def _claim(path, feeds, now):
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        baseline = now - INITIAL_LOOKBACK
        db.executemany(
            "INSERT OR IGNORE INTO community_feeds(id,provider,watermark,baseline) VALUES(?,?,?,?)",
            [(f.id, f.provider, str(baseline) if f.provider == "github" else "", baseline) for f in feeds],
        )
        table = {feed.id:feed for feed in feeds}
        placeholders = ",".join("?" for _ in feeds)
        row = db.execute(
            f"""SELECT * FROM community_feeds WHERE id IN ({placeholders})
                AND next_due<=? AND lease_until<=? ORDER BY next_due,last_checked,id LIMIT 1""",
            (*table, now, now),
        ).fetchone()
        if not row:
            return None
        token = uuid4().hex
        db.execute(
            "UPDATE community_feeds SET lease=?,lease_until=?,last_checked=? WHERE id=?",
            (token, now + LEASE, now, row["id"]),
        )
        return table[row["id"]], dict(row), token


def _seen(path, event_key):
    with closing(connect(path)) as db:
        return db.execute("SELECT 1 FROM community_seen WHERE event_key=?", (event_key,)).fetchone() is not None


def _remember(path, feed, event_key, now):
    # Private intake is independently idempotent on event_key. Count the
    # durable receipt once, even if this worker never advances its cursor.
    with closing(connect(path)) as db, db:
        stored = db.execute("INSERT OR IGNORE INTO community_seen(event_key,stored_at) VALUES(?,?)",
                            (event_key, now)).rowcount
        if stored:
            db.execute("UPDATE community_feeds SET imported=imported+1 WHERE id=?", (feed.id,))
        return stored


def _finish(path, feed, token, now, *, watermark, pending, page):
    with closing(connect(path)) as db, db:
        db.execute(
            """UPDATE community_feeds SET watermark=?,pending=?,page=?,next_due=?,last_success=?,
                      failures=0,error='',lease=NULL,lease_until=0 WHERE id=? AND lease=?""",
            (watermark, pending, page, now + (BACKLOG_INTERVAL if page or pending else feed.interval), now, feed.id, token),
        )


def _failed(path, feed, row, token, now, error, *, reset_page=False):
    failures = min(12, row["failures"] + 1)
    delay = max(min(21600, 120 * 2**failures), error.retry_after)
    with closing(connect(path)) as db, db:
        db.execute(
            """UPDATE community_feeds SET failures=?,next_due=?,error=?,
                         page=CASE WHEN ? THEN '' ELSE page END,lease=NULL,lease_until=0
               WHERE id=? AND lease=?""",
            (failures, now + delay, str(error), reset_page, feed.id, token),
        )
        if error.platform_wide:
            db.execute(
                "UPDATE community_feeds SET next_due=max(next_due,?) WHERE provider=?",
                (now + delay, feed.provider),
            )


def _retry_seconds(headers, now):
    retry = headers.get("Retry-After", "")
    reset = headers.get("X-RateLimit-Reset", "")
    values = [int(retry)] if re.fullmatch(r"[0-9]{1,8}", retry) else []
    if re.fullmatch(r"[0-9]{1,12}", reset):
        values.append(max(0, int(reset) - now + 3))
    return min(86400, max(values, default=3600))


def _request(url, *, token=None, github=False):
    headers = {"Accept": "application/json", "User-Agent": "syscoin-education-studio"}
    if github:
        headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"})
    if token:
        if not re.fullmatch(r"[!-~]{16,2000}", token):
            raise FeedError("The X read credential is invalid.", retry_after=3600)
        headers["Authorization"] = "Bearer " + token
    request = Request(url, headers=headers, method="GET")
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=10) as reply:
            body = reply.read(MAX_RESPONSE + 1)
            link = reply.headers.get("Link", "")
    except HTTPError as error:
        try:
            if error.code == 429 or (error.code == 403 and
                                     (error.headers.get("X-RateLimit-Remaining") == "0" or error.headers.get("Retry-After"))):
                raise FeedError("The official API rate-limited the public community feed.",
                                retry_after=_retry_seconds(error.headers, int(time.time())), platform_wide=True) from None
            raise FeedError(f"The community API returned HTTP {error.code}.",
                            retry_after=3600 if error.code in {401,403,404} else 0, status=error.code) from None
        finally:
            error.close()
    except (URLError, TimeoutError, OSError):
        raise FeedError("The community API could not be reached securely.") from None
    if len(body) > MAX_RESPONSE:
        raise FeedError("The community API reply exceeded the local limit.")
    try:
        return json.loads(body), 'rel="next"' in link
    except (ValueError, UnicodeError):
        raise FeedError("The community API returned invalid JSON.") from None


def _body(value):
    if not isinstance(value, str):
        return ""
    clean = CONTROLS.sub("", value).strip()
    if len(clean) < 8 or triage.SECRET.search(clean) or INLINE_SECRET.search(clean):
        return ""
    bounded = clean.encode("utf-8", errors="ignore")[:3300].decode("utf-8", errors="ignore")
    return bounded + ("\n[Excerpt truncated.]" if len(bounded) < len(clean) else "")


def _event(media_id, namespace, author, label, raw, observed, refs, *, edit=None):
    body = _body(raw)
    if not body:
        return None
    revision = sha256((str(edit or "") + "\0" + raw).encode("utf-8", errors="replace")).hexdigest()[:20]
    return {
        "event_key": f"community:{namespace}:{media_id}:{revision}",
        "title": label + " · @" + author,
        "body": "Public contributor @" + author + " · " + _iso(observed) + "\n\n" + body,
        "origin": "community:" + namespace.split(":",1)[0],
        "speaker": "@" + author,
        "speaker_role": "unverified",
        "refs": refs,
        "mode": "openai",
    }


def _github_ref(value, repo, ident, review):
    if not isinstance(value, str) or len(value) > 500:
        return ""
    try:
        u = urlsplit(value)
    except ValueError:
        return ""
    origin = "/" + repo
    if u.scheme != "https" or u.netloc != "github.com" or u.query:
        return ""
    path = re.compile(re.escape(origin) + r"/(issues|pull)/[1-9]\d*\Z", re.IGNORECASE)
    expected = ("discussion_r" if review else "issuecomment-") + ident
    return value if path.fullmatch(u.path) and u.fragment == expected else ""


def review_request(event_key, title, body, speaker, refs):
    """Identify a bare review command in the exact PR comment envelope we import."""
    parts = event_key.split(":")
    if len(parts) != 6 or parts[:2] != ["community", "github"]:
        return None
    repo, kind, ident, revision = parts[2:]
    if (kind != "comment" or not REPO.fullmatch(repo) or not NUMERIC_ID.fullmatch(ident)
            or not re.fullmatch("[a-f0-9]{20}", revision)
            or not speaker.startswith("@") or not GITHUB_LOGIN.fullmatch(speaker[1:])
            or title != repo + " discussion · " + speaker):
        return None
    header, separator, message = body.partition("\n\n")
    if (not separator or message != "@codex review" or not re.fullmatch(
            "Public contributor " + re.escape(speaker) + r" · \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", header)):
        return None
    try:
        links = json.loads(refs)
    except (ValueError, TypeError, RecursionError):
        return None
    if (not isinstance(links, list) or len(links) != 2 or links[1] != "https://github.com/" + speaker[1:]
            or not _github_ref(links[0], repo, ident, False)):
        return None
    path = urlsplit(links[0]).path
    if not path.lower().startswith("/" + repo.lower() + "/pull/"):
        return None
    return repo.lower() + "#" + path.rsplit("/", 1)[1]


def _github_entry(feed, obj, when):
    author = obj.get("user")
    login = author.get("login") if isinstance(author, dict) else None
    if not isinstance(login, str) or not GITHUB_LOGIN.fullmatch(login) or AUTOMATION.search(login):
        return None
    if author.get("type") != "User":
        return None
    ident = _digits(obj.get("id"))
    review = feed.route.startswith("pulls/")
    link = _github_ref(obj.get("html_url"), feed.target, ident, review)
    if not ident or not link:
        return None
    original = _epoch(obj.get("created_at")) or when
    return _event(ident, "github:" + feed.target + (":review" if review else ":comment"), login,
                  feed.label, obj.get("body"), when, (link, "https://github.com/" + login),
                  edit=when if when != original else None)


def _github_page(feed, row, page):
    start = max(row["baseline"] - 1, int(row["watermark"]) - 120)
    query = urlencode({"sort": "updated", "direction": "asc", "since": _iso(start),
                       "per_page": PAGE_SIZE, "page": int(page or "1")})
    raw, next_link = _request(GITHUB + "/repos/" + feed.target + "/" + feed.route + "?" + query, github=True)
    if not isinstance(raw, list):
        raise FeedError("The GitHub comment feed returned an unexpected shape.")
    entries = []
    for obj in raw[:PAGE_SIZE]:
        if not isinstance(obj, dict):
            continue
        updated = _epoch(obj.get("updated_at"))
        if updated >= row["baseline"]:
            entries.append((_github_entry(feed, obj, updated), updated))
    next_page = str(int(page or "1") + 1) if next_link else ""
    return entries, next_page


def _verify_x(feed, token):
    payload, _ = _request(X_API + "/2/users/me", token=token)
    user = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(user, dict) or _digits(user.get("id")) != feed.target:
        raise FeedError("The X read token does not belong to the configured account.", retry_after=3600)


def _x_page(feed, row, page, token):
    params = {
        "max_results": PAGE_SIZE,
        "post.fields": "created_at",
        "expansions": "author_id",
        "user.fields": "username,protected",
    }
    params["since_id" if row["watermark"] else "start_time"] = row["watermark"] or _iso(row["baseline"])
    if page:
        params["pagination_token"] = page
    raw, _ = _request(X_API + feed.route + "?" + urlencode(params), token=token)
    if not isinstance(raw, dict):
        raise FeedError("The X mentions feed returned an unexpected shape.")
    posts = raw.get("data", [])
    meta = raw.get("meta", {})
    if not isinstance(posts, list) or not isinstance(meta, dict) or ("errors" in raw and not posts):
        raise FeedError("The X mentions feed is unavailable for this credential.")
    expansions = raw.get("includes")
    users = expansions.get("users") if isinstance(expansions, dict) else []
    authors = {
        _digits(u.get("id")): u for u in users
        if isinstance(u, dict) and _digits(u.get("id"))
    } if isinstance(users, list) else {}
    entries = []
    incomplete = False
    for post in posts[:PAGE_SIZE]:
        if not isinstance(post, dict) or not (ident := _digits(post.get("id"))):
            continue
        when = _epoch(post.get("created_at"))
        author_id = _digits(post.get("author_id"))
        user = authors.get(author_id, {})
        login = user.get("username")
        notification = None
        if author_id != feed.target and when >= row["baseline"] and user.get("protected") is not True:
            if user.get("protected") is not False or not isinstance(login, str) or not X_LOGIN.fullmatch(login):
                # A missing expansion may be temporary. Keep the current page
                # retryable without admitting a post whose visibility is unknown.
                incomplete = True
                continue
            if AUTOMATION.search(login):
                entries.append((None, int(ident)))
                continue
            history = post.get("edit_history_post_ids")
            root_id = _digits(history[0]) if isinstance(history, list) and history else ""
            notification = _event(root_id or ident, "x:" + feed.target, login, feed.label + " · " + feed.target,
                                  post.get("text"), when,
                                  ("https://x.com/" + login + "/status/" + ident, "https://x.com/" + login),
                                  edit=ident if root_id and root_id != ident else None)
        entries.append((notification, int(ident)))
    next_page = meta.get("next_token", "")
    if not isinstance(next_page, str) or (next_page and not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", next_page)):
        raise FeedError("The X mentions feed returned an invalid page token.")
    return entries, next_page, incomplete


def poll_due(swarm, *, now=None):
    """Read one due feed. Returns the count of messages sent to private intake."""
    feeds = _configured_feeds()
    if not feeds:
        return 0
    path = swarm.db_path
    now = int(time.time()) if now is None else now
    _init(path)
    reservation = _claim(path, feeds, now)
    if reservation is None:
        return 0
    feed, row, nonce = reservation
    page = row["page"]
    pending = int(row["pending"] or row["watermark"] or 0)
    imported = 0
    try:
        if feed.provider == "x":
            token = os.environ.get("STUDIO_X_READ_TOKEN")
            if not token:
                raise FeedError("The configured X read credential is unavailable.", retry_after=3600)
            _verify_x(feed, token)
        for _ in range(PAGE_BUDGET):
            partial = False
            if feed.provider == "github":
                entries, next_page = _github_page(feed, row, page)
            else:
                entries, next_page, partial = _x_page(feed, row, page, token)
            incomplete = False
            for event, progress in entries:
                if event is not None and not _seen(path, event["event_key"]):
                    if imported >= INTAKE_BUDGET:
                        incomplete = True
                        break
                    attention.enqueue(path, **event)
                    imported += _remember(path, feed, event["event_key"], now)
                pending = max(pending, progress)
            if partial:
                raise FeedError("X did not return all author details. Retrying this page.")
            if incomplete:
                # Re-read this page after a budget pause and skip durable event receipts.
                if feed.provider == "github" and not page:
                    page = "1"
                break
            page = next_page
            if not page:
                break
        if not page and not incomplete:
            watermark = str(max(pending, now)) if feed.provider == "github" else (str(pending) if pending else "")
            pending_value = ""
        else:
            watermark = row["watermark"]
            pending_value = str(pending)
        _finish(path, feed, nonce, now, watermark=watermark, pending=pending_value, page=page)
    except FeedError as error:
        _failed(path, feed, row, nonce, now, error,
                reset_page=feed.provider == "x" and bool(page) and error.status == 400)
    except (ValueError, OSError):
        _failed(path, feed, row, nonce, now, FeedError("The private intake could not accept this public feed."))
    return imported


def state(path):
    """Return operational metadata, never captured message bodies or OAuth tokens."""
    _init(path)
    with closing(connect(path)) as db:
        prior = {row["id"]:dict(row) for row in db.execute(
            "SELECT id,next_due,last_checked,last_success,imported,failures,error,page,pending FROM community_feeds"
        )}
    rows = []
    for feed in _configured_feeds():
        item = prior.get(feed.id, {})
        rows.append({
            "id": feed.id, "provider": feed.provider, "label": feed.label,
            "status": "backoff" if item.get("error") else "paging" if item.get("page") or item.get("pending")
            else "ready" if item.get("last_success") else "waiting",
            "next_due": item.get("next_due", 0),
            "last_checked": item.get("last_checked", 0),
            "last_success": item.get("last_success", 0),
            "imported": item.get("imported", 0),
            "error": item.get("error", ""),
        })
    return {
        "feeds": rows,
        "github_repos": list(_repos()),
        "x_enabled": bool(_x_target()),
        "initial_lookback_seconds": INITIAL_LOOKBACK,
    }
