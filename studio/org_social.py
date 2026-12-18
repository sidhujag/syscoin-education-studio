"""Bounded OAuth transport for disclosed X and Reddit project accounts.

The worker supplies one user-context OAuth access token per call. Nothing here
persists credentials or messages. X requires tweet.read and users.read. Reddit
requires an approved client, identity and read. The legacy notification reader
also uses privatemessages. The project worker only reads public comments. Although the
Reddit listing permission is broad, this client never opens a mixed inbox.
"""

from contextlib import closing
from http.client import HTTPException, HTTPSConnection
import json
from math import ceil
import os
import re
import time
import unicodedata
from urllib.parse import urlencode

from . import model, text_rules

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
_TRANSIENT = (408, 425, 429, 500, 502, 503, 504)
_LIMIT = 25
_LAST_SECOND = 253402300799  # 9999-12-31 23:59:59 UTC
_X_ID = r"[1-9][0-9]{0,18}"
_REDDIT_NAME = r"[A-Za-z0-9_-]{1,20}"
_REDDIT_ID = r"[0-9a-z]{1,16}"
_SUB = r"[A-Za-z0-9_]{1,21}"


class SocialError(RuntimeError):
    """Safe to display. Never include provider bodies, headers or exceptions."""

    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.transient = transient or status in _TRANSIENT


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _wait(provider, response, default=900):
    delay = response.getheader("Retry-After")
    reset = response.getheader("X-RateLimit-Reset") or response.getheader("X-Rate-Limit-Reset")
    now = int(time.time())
    seconds = ceil(model.retry_after({"Retry-After": delay}) or 0)
    if _matches(reset, r"\d{1,12}"):
        # X uses a Unix timestamp. Reddit reports seconds until reset.
        seconds = max(seconds, int(reset) - (now if provider == "x" else 0))
    return min(_LAST_SECOND - now, seconds or default)


def _get(provider, credential, path, **query):
    return _request(provider, credential, path, query=query)


def _request(provider, credential, path, *, query=None, body=None, discussion=False):
    """One direct request to a fixed origin. Never redirect or automatically retry."""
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
    if body is not None:
        if credential.encode("ascii") in body:
            raise SocialError("Invalid post.")
        headers["Content-Type"] = ("application/json" if provider == "x"
                                   else "application/x-www-form-urlencoded")
    transient = False
    try:
        with closing(HTTPSConnection(_HOSTS[provider], timeout=10)) as client:
            client.set_debuglevel(0)
            if body is None:
                client.request("GET", target, headers=headers)
            else:
                client.request("POST", target, headers=headers, body=body)
            with client.getresponse() as reply:
                status = reply.status
                if status == 429:
                    raise SocialError("The platform rate limit was reached.", status=status,
                                      retry_after=_wait(provider, reply))
                if status != 200 and not (body is not None and status == 201):
                    wait = _wait(provider, reply, default=0) if status in _TRANSIENT else 0
                    raise SocialError(f"The platform returned HTTP {status}.", status=status, retry_after=wait)
                raw = reply.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise SocialError("The notification response was too large.")
                data = json.loads(raw.decode("utf-8"))
                if discussion and isinstance(data,list) and len(data)==2 and all(
                        isinstance(page,dict) and page.get("kind")=="Listing" for page in data):
                    return data
                if not discussion and isinstance(data, dict) and not data.get("error"):
                    return data
    except (HTTPException, OSError):
        transient = True
        failure = "The platform could not be reached securely."
    except (ValueError, RecursionError):
        failure = "The platform returned invalid JSON."
    else:
        failure = "The platform returned an invalid response."
    # Raise outside the handlers so a network error cannot retain a sensitive cause.
    raise SocialError(failure, transient=transient)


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
    fields = {"post.fields": "created_at,entities,community_id,possibly_sensitive,scopes,withheld,paid_partnership",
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
        if any(post.get(k) for k in ("withheld", "community_id", "possibly_sensitive", "scopes", "paid_partnership")):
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


def _reddit_items(credential, owner, since, guard=None):
    # The two filtered listings supply *only* candidate comment IDs. Never
    # fall back to /message/inbox or /message/unread, even on a route error.
    candidates = {}
    for route, title in (("mentions", "Reddit mention"), ("comments", "Reddit comment reply")):
        if guard:
            guard()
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
    if guard:
        guard()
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
    return addressed(provider,credential,owner,since)


def addressed(provider,credential,owner,since,guard=None):
    """Read after checking the project identity and before each successive request."""
    if guard:
        guard()
    rows = (_x_items(credential,owner,since) if provider=="x"
            else _reddit_items(credential,owner,since,guard))
    items = {item["id"]: item for item in rows
             if credential not in item["url"] and credential not in item["sender"]}
    return {**owner, "items": sorted(items.values(), key=lambda item: item["at"], reverse=True)[:_LIMIT]}


def channel(provider, account_id, handle, subreddit):
    if provider == "x":
        valid = _matches(account_id, _X_ID) and _matches(handle, r"[a-zA-Z0-9_]{1,15}") and subreddit == ""
    elif provider == "reddit":
        valid = (_matches(account_id, _REDDIT_ID) and _matches(handle, _REDDIT_NAME)
                 and _matches(subreddit, _SUB))
    else:
        valid = False
    if not valid:
        raise ValueError("Check the project account ID, public handle and approved community.")


def permalink(account, ident):
    if account["provider"] == "x" and _matches(ident, _X_ID):
        return f"https://x.com/{account['handle']}/status/{ident}"
    if account["provider"] == "reddit" and _matches(ident, "t3_" + _REDDIT_ID):
        return f"https://www.reddit.com/r/{account['subreddit']}/comments/{ident[3:]}/"
    raise ValueError("Check the provider post ID.")


def submit(account, credential, title, text):
    """One standalone educational text post. No promotional, reply, voting or DM endpoint."""
    provider = account["provider"]
    if provider == "x":
        body = json.dumps({"text": text}, ensure_ascii=False).encode()
        result = _request(provider, credential, "/2/tweets", body=body)
        receipt = result.get("data")
        ident = receipt.get("id") if isinstance(receipt, dict) and not result.get("errors") else None
    elif provider == "reddit":
        body = urlencode(dict(api_type="json", sr=account["subreddit"], title=title, text=text,
                              kind="self", sendreplies="true", resubmit="false")).encode()
        response = _request(provider, credential, "/api/submit", body=body)
        result = response.get("json", {})
        receipt = result.get("data") if isinstance(result, dict) and result.get("errors") == [] else None
        ident = receipt.get("name") if isinstance(receipt, dict) else None
    else:
        raise ValueError("Choose X or Reddit.")
    try:
        permalink(account, ident)
    except ValueError:
        raise SocialError("No confirmed post ID. Check the project account before proceeding.") from None
    return ident


def observe(account, credential, ident, title, text):
    """Return counters only for a public post belonging to this account with the reviewed content."""
    permalink(account, ident)
    error = SocialError("The provider did not confirm this public revision.")
    if account["provider"] == "x":
        row = _get("x", credential, "/2/tweets/" + ident,
                   **{"post.fields": "public_metrics,entities,withheld,possibly_sensitive,scopes,community_id,paid_partnership",
                      "expansions":"author_id"}).get("data")
        if (not isinstance(row, dict) or row.get("id") != ident or row.get("author_id") != account["account_id"]
                or any(row.get(k) for k in ("withheld","possibly_sensitive","scopes","community_id","paid_partnership"))):
            raise error
        observed = row.get("text")
        if not isinstance(observed, str) or not isinstance(row.get("entities",{}), dict):
            raise error
        urls = row.get("entities", {}).get("urls", [])
        if not isinstance(urls, list) or len(urls) > 2:
            raise error
        for entry in urls:
            if (not isinstance(entry,dict) or not _matches(entry.get("url"),r"https://t\.co/[a-zA-Z0-9]+")
                    or not isinstance(entry.get("expanded_url"),str)):
                raise error
            observed = observed.replace(entry["url"],entry["expanded_url"])
        metrics = row.get("public_metrics", {})
        keys = ("reply_count","like_count","impression_count","retweet_count")
    else:
        listing = _get("reddit",credential,"/api/info",id=ident,raw_json=1)
        rows = listing.get("data",{}).get("children",[])
        if (listing.get("kind")!="Listing" or not isinstance(rows,list) or len(rows)!=1
                or rows[0].get("kind")!="t3"):
            raise error
        row = rows[0].get("data",{})
        if (row.get("name")!=ident or row.get("author_fullname")!="t2_"+account["account_id"]
                or row.get("subreddit_type")!="public" or not row.get("is_self")
                or row.get("subreddit","").lower()!=account["subreddit"].lower() or row.get("title")!=title
                or any(row.get(k) for k in ("quarantine","over_18","removed_by_category","promoted"))):
            raise error
        observed, metrics, keys = row.get("selftext"), row, ("num_comments","score")
    if observed != text or not isinstance(metrics,dict):
        raise error
    return {key: metrics[key] for key in keys if type(metrics.get(key)) is int and
            (-10**9 if key=="score" else 0) <= metrics[key] < 2**63}


def community(account,credential):
    """An authorized Reddit connection cannot redirect posts to a private or restricted community."""
    row=_get("reddit",credential,"/r/"+account["subreddit"]+"/about",raw_json=1)
    data=row.get("data")
    if (row.get("kind")!="t5" or not isinstance(data,dict) or data.get("subreddit_type")!="public"
            or data.get("display_name","").casefold()!=account["subreddit"].casefold()
            or any(data.get(k) for k in ("over18","quarantine","user_is_banned"))):
        raise SocialError("Select the approved public community.")


def discussion(account,credential,remote,since):
    """Read one page of top-level public comments on an acknowledged project self-post only."""
    permalink(account,remote)
    sub=account["subreddit"]
    parent,page=_request("reddit",credential,f"/r/{sub}/comments/{remote[3:]}",
                         query=dict(raw_json=1,sort="new",depth=1,limit=_LIMIT),discussion=True)
    posts=parent["data"]["children"]
    if (len(posts)!=1 or posts[0].get("kind")!="t3"):
        raise SocialError("Could not confirm this discussion.")
    post=posts[0]["data"]
    if (post.get("name")!=remote or post.get("author_fullname")!="t2_"+account["account_id"]
            or post.get("subreddit","").casefold()!=sub.casefold() or post.get("subreddit_type")!="public"
            or not post.get("is_self") or any(post.get(k) for k in
            ("removed_by_category","quarantine","over_18","promoted"))):
        raise SocialError("Could not confirm this public self-post.")
    results=[]
    for item in _comments(page,_LIMIT):
        at=_reddit_time(item)
        if (item.get("parent_id")!=remote or item.get("link_id")!=remote or item["subreddit"].casefold()!=sub.casefold()
                or item["author"].casefold()==account["handle"].casefold() or not at):
            continue
        # An edit keeps its creation time and may not carry an edit timestamp.
        # Older sampled comments can invalidate a known request, never open one.
        text=_excerpt(item.get("body"),credential)
        if text or at<=since:
            results.append(dict(id=item["name"],text=text,at=at,recheck=at<=since,
                url=f"https://www.reddit.com/r/{sub}/comments/{remote[3:]}/_/{item['id']}/"))
    return results
