"""Owner-visible chat attachments. A cursor advances by events even on a sparse page."""
from collections import Counter
import re
import unicodedata
from urllib.parse import urlsplit

from . import cloud_briefing, cloud_media, org_chat, org_store as store


_FIELDS = {"media": "media", "files": "work", "links": "links"}
_SCAN = 160
_PAGE = 16
# Match the portal's ASCII scheme-prefix boundary, not Unicode word
# boundaries: East Asian prose may place a URL directly after a word.
_URL = re.compile(r'(?<![A-Za-z0-9_+.-])(?ai:https?)://')
_OPEN = {")": "(", "]": "[", "}": "{",
         "）": "（", "］": "［", "｝": "｛", "】": "【", "」": "「", "』": "『", "》": "《", "〉": "〈"}


def _links(body):
    """Mirror the chat renderer's trailing punctuation and balanced brackets."""
    found = {}
    cursor = 0
    while match := _URL.search(body, cursor):
        start, cursor = match.span()
        wrapper = body[start-1] if start else ""
        # Only a later outer closer can make the previous one literal.
        boundary = None
        depth = 0
        while cursor < len(body):
            c = body[cursor]
            if c.isspace() or c in '\ufeff<>"\x60':
                break
            if boundary is not None and c in _OPEN.values() and _URL.match(body, cursor+1):
                break
            if c == wrapper:
                depth += 1
            if _OPEN.get(c) == wrapper:
                if depth:
                    depth -= 1
                else:
                    boundary = cursor
                    if not body.startswith(("/", "?", "#"), cursor+1):
                        break
            cursor += 1
        if boundary is not None:
            cursor = boundary
        raw = body[start:cursor]
        counts = Counter(raw)
        end = len(raw)
        explicit = wrapper == "<" and body.startswith(">", cursor)
        while end and not explicit:
            c = raw[end-1]
            if c not in ".,!?:;’”»'。，、！？،؛؟۔" and not (c in _OPEN and counts[c] > counts[_OPEN[c]]):
                break
            counts[c] -= 1
            end -= 1
        url = raw[:end]
        if "\\" in url or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in url):
            continue
        if len(url.encode("utf-16-le")) > 4096:
            continue
        try:
            parts = urlsplit(url)
            if (not parts.hostname or "@" in parts.netloc or "%" in parts.netloc
                    or parts.port == 0):
                continue
        except ValueError:
            continue
        found[url] = None
    return list(found)


def _check_thread(db, thread):
    # Match org_chat.history without loading messages, group activity or read state.
    parts = thread.split(":") if isinstance(thread, str) and len(thread) <= 206 else []
    if len(parts) == 2 and parts[0] == "group" and re.fullmatch("[1-9][0-9]{0,17}", parts[1]):
        org_chat._group(db, int(parts[1]))
    elif ((len(parts) == 2 and parts[0] == "dm") or
          (len(parts) == 3 and parts[0] == "pair" and parts[1] < parts[2])):
        for actor in parts[1:]:
            if not org_chat.ID.fullmatch(actor):
                raise ValueError("Select a conversation.")
            store.member(db, actor, active=False)
    else:
        raise ValueError("Select a conversation.")


def read(swarm, now, thread, category, before=0):
    """Scan a bounded window of saved events. Return only current attachments."""
    if not isinstance(category, str) or category not in _FIELDS:
        raise ValueError("Choose media, files or links.")
    store.integer(before, 0, 2**63-1, "message cursor")
    field = _FIELDS[category]
    with store.database(swarm.db_path) as db:
        _check_thread(db, thread)
        # Limit before filtering. Empty pages may still have an older cursor.
        rows = db.execute("""SELECT e.id,e.member_id,e.created_at,l.inferred,
            EXISTS(SELECT 1 FROM org_simulated_events s WHERE s.id=e.id) AS simulated,
            CASE WHEN %s AND length(e.body)<=16384 THEN e.body END AS body
            FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
            WHERE l.thread=%s AND l.event_id<%s ORDER BY l.event_id DESC LIMIT %s""",
            (category == "links", thread, before or 2**63-1, _SCAN+1)).fetchall()
        cursor = rows[_SCAN-1]["id"] if len(rows) > _SCAN else 0
        rows = [r for r in rows[:_SCAN] if not r["inferred"] and not r["simulated"]]
        eligible = []
        for row in rows:
            item = {key: row[key] for key in ("id", "member_id", "created_at")}
            if field == "links":
                item["body"] = row["body"]
            eligible.append(item)
        if field == "work":
            cloud_briefing.update_attachments(db, now, eligible, limit=_PAGE+1)
        elif field == "media" and (pool := getattr(swarm.db_path, "pool", None)):
            cloud_media.describe(pool, eligible)

    items = []
    for item in eligible:
        if field == "links":
            # Parse only through the first attachment beyond this page.
            item["links"] = _links(item.pop("body") or "")
        if item.get(field):
            if len(items) == _PAGE:
                cursor = items[-1]["id"]
                break
            items.append(item)
    return dict(thread=thread, category=category, before=cursor, items=items)
