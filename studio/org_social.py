"""Read recent public replies and mentions for one authorized digital member.

The owner supplies one user-context OAuth access token per call. Nothing here
persists credentials or messages. X requires tweet.read and users.read. Reddit
requires an approved client, identity, privatemessages and read. Although the
Reddit listing permission is broad, this client never opens a mixed inbox.
"""

from contextlib import closing
from http.client import HTTPException, HTTPSConnection
import json
import os
import re
import time
import unicodedata
from urllib.parse import urlencode

from . import text_rules

from datetime import datetime, timezone

MAX_RESPONSE = 1_250_000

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



_HOSTS = {"x": "api.x.com", "reddit": "oauth.reddit.com"}
_LIMIT = 25
_LAST_SECOND = 253402300799  # 9999-12-31 23:59:59 UTC
_X_ID = r"[1-9][0-9]{0,18}"
_REDDIT_NAME = r"[A-Za-z0-9_-]{1,20}"
_REDDIT_ID = r"[0-9a-z]{1,16}"
_SUB = r"[A-Za-z0-9_]{1,21}"


class SocialError(RuntimeError):
    """Safe to display. Never include provider bodies, headers or exceptions."""

    def __init__(self, message, *, status=None, retry_after=0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _wait(provider, response):
    delay = response.getheader("Retry-After")
    reset = response.getheader("X-RateLimit-Reset")
    seconds = int(delay) if _matches(delay, r"\d{1,8}") else 0
    if _matches(reset, r"\d{1,12}"):
        # X uses a Unix timestamp. Reddit reports seconds until reset.
        seconds = max(seconds, int(reset) - (int(time.time()) if provider == "x" else 0))
    return min(86400, seconds or 900)


def _get(provider, credential, path, **query):
    """One direct HTTPS GET. No proxy, redirect, automatic retries or URL credentials."""
    if not isinstance(provider, str) or provider not in _HOSTS:
        raise SocialError("Choose X or Reddit.")
    if not _matches(credential, r"[A-Za-z0-9._~+/=-]{16,4096}"):
        raise SocialError("Provide a valid OAuth access token for this member.")
    agent = "Syscoin-Education-Studio/1.0"
    if provider == "reddit":
        contact = os.environ.get("STUDIO_REDDIT_CONTACT")
        if not _matches(contact, _REDDIT_NAME) or credential in contact:
            raise SocialError("Set STUDIO_REDDIT_CONTACT to the approved client's Reddit username.")
        agent = f"server:org.syscoin.education.studio:v1.0 (by /u/{contact})"
    target = path + ("?" + urlencode(query) if query else "")
    if credential in target:
        raise SocialError("Invalid notification identifier.")
    headers = {"Accept": "application/json", "Authorization": "Bearer " + credential, "User-Agent": agent}
    try:
        with closing(HTTPSConnection(_HOSTS[provider], timeout=10)) as client:
            client.set_debuglevel(0)
            client.request("GET", target, headers=headers)
            with client.getresponse() as reply:
                status = reply.status
                if status == 429:
                    raise SocialError("The platform rate limit was reached.", status=status,
                                      retry_after=_wait(provider, reply))
                if status != 200:
                    raise SocialError(f"The platform returned HTTP {status}.", status=status)
                raw = reply.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise SocialError("The notification response was too large.")
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict) and not data.get("error"):
                    return data
    except (HTTPException, OSError):
        failure = "The platform could not be reached securely."
    except (ValueError, RecursionError):
        failure = "The platform returned invalid JSON."
    else:
        failure = "The platform returned an invalid response."
    # Raise outside the handlers so a network error cannot retain a sensitive cause.
    raise SocialError(failure)


def _x_public(user):
    return (isinstance(user, dict) and _matches(user.get("id"), _X_ID)
            and user.get("protected") is False and not user.get("withheld") and not user.get("org_only")
            and _matches(user.get("username"), r"[A-Za-z0-9_]{1,15}"))


def identity(provider, credential):
    """Return the immutable provider ID and bare username asserted by the provider."""
    if provider == "x":
        user = _get(provider, credential, "/2/users/me", **{"user.fields": "protected,withheld,org_only"}).get("data")
        if _x_public(user) and credential not in user["id"]:
            return {"account_id": user["id"], "handle": user["username"]}
    else:
        user = _get(provider, credential, "/api/v1/me")
        if (_matches(user.get("id"), _REDDIT_ID) and _matches(user.get("name"), _REDDIT_NAME)
                and not user.get("is_suspended") and credential not in user["id"] + user["name"]):
            return {"account_id": user["id"], "handle": user["name"]}
    raise SocialError("Could not verify an active public account for this member.")


def _excerpt(body, credential):
    if not isinstance(body, str) or len(body) > 32768:
        return ""
    clean = "".join(c for c in " ".join(body.split()) if not unicodedata.category(c).startswith("C"))
    if (credential in clean or text_rules.SECRET.search(clean[:1024]) or text_rules.INLINE_SECRET.search(clean[:1024])
            or clean in ("[removed]", "[deleted]")):
        return ""
    return clean if len(clean) <= 360 else clean[:359] + "…"


def _addressed(post, owner):
    if post.get("in_reply_to_user_id") == owner["account_id"]:
        return True
    entities = post.get("entities", {})
    if not isinstance(entities, dict):
        return False
    mentions = entities.get("mentions")
    handle = owner["handle"]
    if mentions is None:
        text = post.get("text")
        return isinstance(text, str) and bool(re.search(r"(?<!\w)@" + handle + r"(?!\w)", text, re.I | re.ASCII))
    if not isinstance(mentions, list):
        return False
    # A provider-assigned ID wins over a matching name if a handle changed hands.
    return any(isinstance(m, dict) and (m.get("id") == owner["account_id"] or
               ("id" not in m and isinstance(m.get("username"), str) and m["username"].lower() == handle.lower()))
               for m in mentions)


def _x_items(credential, owner, since):
    fields = {"post.fields": "created_at,entities,community_id,possibly_sensitive,scopes,withheld",
              "expansions": "author_id", "user.fields": "username,protected,withheld,org_only", "max_results": _LIMIT}
    # The mentions route accepts start_time only from 2010-11-06 onward.
    if since >= 1289001600:
        fields["start_time"] = _iso(since)
    account = owner["account_id"]
    response = _get("x", credential, f"/2/users/{account}/mentions", **fields)
    posts = response.get("data", [])
    includes, meta = response.get("includes", {}), response.get("meta", {})
    if (not isinstance(posts, list) or not isinstance(includes, dict) or not isinstance(meta, dict)
            or not isinstance(includes.get("users", []), list)
            or not posts and (response.get("errors") or meta.get("result_count") != 0)):
        raise SocialError("X could not return this account's mentions.")
    users = {u["id"]: u["username"] for u in includes.get("users", []) if _x_public(u)}
    for post in posts[:_LIMIT]:
        if not isinstance(post, dict) or not _matches(post.get("id"), _X_ID):
            continue
        author = post.get("author_id")
        if not _matches(author, _X_ID) or author == account or author not in users:
            continue
        if any(post.get(k) for k in ("withheld", "community_id", "possibly_sensitive", "scopes")):
            continue
        at = _epoch(post.get("created_at"))
        if at <= since or not _addressed(post, owner):
            continue
        text = _excerpt(post.get("text"), credential)
        if not text or text.startswith("RT @"):
            continue
        sender, ident = users[author], post["id"]
        yield {"id": ident, "sender": "@" + sender, "title": "X mention", "text": text,
               "url": f"https://x.com/{sender}/status/{ident}", "at": at}


def _comments(response, limit):
    data = response.get("data")
    if response.get("kind") != "Listing" or not isinstance(data, dict) or not isinstance(data.get("children"), list):
        raise SocialError("Reddit could not return this account's comments.")
    for child in data["children"][:limit]:
        if not isinstance(child, dict) or child.get("kind") != "t1":
            continue
        item = child.get("data")
        if (isinstance(item, dict) and _matches(item.get("id"), _REDDIT_ID)
                and item.get("name") == "t1_" + item["id"] and _matches(item.get("subreddit"), _SUB)
                and _matches(item.get("author"), _REDDIT_NAME)
                and item.get("subreddit_type") in (None, "public")
                and not any(item.get(k) for k in ("quarantine", "over_18", "removed", "banned_by",
                                                  "removed_by_category", "spam"))):
            yield item


def _reddit_time(item):
    value = item.get("created_utc")
    return int(value) if type(value) in (int, float) and 0 < value <= _LAST_SECOND else 0


def _reddit_items(credential, owner, since):
    # The two filtered listings supply *only* candidate comment IDs. Never
    # fall back to /message/inbox or /message/unread, even on a route error.
    candidates = {}
    for route, title in (("mentions", "Reddit mention"), ("comments", "Reddit comment reply")):
        page = _get("reddit", credential, "/message/" + route, mark="false", raw_json=1, limit=_LIMIT)
        for item in _comments(page, _LIMIT):
            dest = item.get("dest")
            if (item.get("was_comment") is True and _matches(dest, _REDDIT_NAME)
                    and dest.lower() == owner["handle"].lower() != item["author"].lower()
                    and _reddit_time(item) > since):
                candidates[item["name"]] = (title, item["author"], item["subreddit"])
    if not candidates:
        return
    # A user-context inbox can include private communities and stale comment
    # text. Verify current visibility and read only the public comment body.
    page = _get("reddit", credential, "/api/info", id=",".join(candidates), raw_json=1)
    for comment in _comments(page, 2 * _LIMIT):
        source = candidates.get(comment["name"])
        if (not source or comment.get("subreddit_type") != "public"
                or source[1:] != (comment["author"], comment["subreddit"])
                or not _matches(comment.get("link_id"), "t3_" + _REDDIT_ID)):
            continue
        at = _reddit_time(comment)
        text = _excerpt(comment.get("body"), credential)
        if at > since and text:
            sub, link = comment["subreddit"], comment["link_id"][3:]
            yield {"id": comment["name"], "sender": "u/" + comment["author"], "title": source[0],
                   "text": text, "url": f"https://www.reddit.com/r/{sub}/comments/{link}/_/{comment['id']}/",
                   "at": at}


def read(provider, credential, *, since=None):
    """Verify this account, then return up to 25 recent public items newer than since (Unix seconds)."""
    if since is None:
        since = 0
    if type(since) is not int or not 0 <= since <= _LAST_SECOND:
        raise SocialError("Use a Unix timestamp in whole seconds.")
    owner = identity(provider, credential)
    reader = _x_items if provider == "x" else _reddit_items
    items = {item["id"]: item for item in reader(credential, owner, since)
             if credential not in item["url"] and credential not in item["sender"]}
    return {**owner, "items": sorted(items.values(), key=lambda item: item["at"], reverse=True)[:_LIMIT]}
