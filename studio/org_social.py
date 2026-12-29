"""Validate historical project account identifiers and native receipt URLs."""

import re

_X_ID = r"[1-9][0-9]{0,18}"
_REDDIT_NAME = r"[A-Za-z0-9_-]{1,20}"
_REDDIT_ID = r"[0-9a-z]{1,16}"
_SUB = r"[A-Za-z0-9_]{1,21}"


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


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
