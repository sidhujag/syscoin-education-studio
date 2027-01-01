"""Owner-visible chat attachments. A cursor advances by events even on a sparse page."""
from collections import Counter
import re
import unicodedata
from urllib.parse import urlsplit

from . import cloud_media, org_chat, org_readers, org_store as store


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
        # Pair brackets in reading order. Remember where the URL would end
        # if a possible wrapper before a path, query or fragment is final.
        depth = Counter()
        cut, boundary = cursor, None
        while cursor < len(body):
            c = body[cursor]
            if c.isspace() or c in '\ufeff<>"\x60':
                break
            cursor += 1
            if c in _OPEN.values():
                if boundary is not None and _URL.match(body, cursor):
                    break
                depth[c] += 1
            elif c in _OPEN:
                opener = _OPEN[c]
                if not depth[opener]:
                    if opener == wrapper:
                        boundary = cut
                        if not body.startswith(("/", "?", "#"), cursor):
                            break
                    continue
                depth[opener] -= 1
            elif c in ".,!?:;’”»'。，、！？،؛؟۔":
                continue
            cut = cursor
        if not (wrapper == "<" and body.startswith(">", cursor)):
            cursor = boundary if boundary is not None else cut
        url = body[start:cursor]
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
        return None  # A group needs only the authors on the returned page.
    elif ((len(parts) == 2 and parts[0] == "dm") or
          (len(parts) == 3 and parts[0] == "pair" and parts[1] < parts[2])):
        names = {}
        for actor in parts[1:]:
            if not org_chat.ID.fullmatch(actor):
                raise ValueError("Select a conversation.")
            member = store.member(db, actor, active=False)
            if not member["active"] and not org_readers.reading(member):
                names[actor] = member["name"]
        return names
    else:
        raise ValueError("Select a conversation.")


def read(swarm, now, thread, category, before=0):
    """Scan a bounded window of saved events. Return only current attachments."""
    if category not in ("media", "links"):
        raise ValueError("Choose media or links.")
    store.integer(before, 0, 2**63-1, "message cursor")
    with store.database(swarm.db_path) as db:
        names = _check_thread(db, thread)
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
            if category == "links":
                item["body"] = row["body"]
            eligible.append(item)
        if category == "media" and (pool := getattr(swarm.db_path, "pool", None)):
            cloud_media.describe(pool, eligible)

        items = []
        for item in eligible:
            if category == "links":
                # Parse only through the first attachment beyond this page.
                item["links"] = _links(item.pop("body") or "")
            if item.get(category):
                if len(items) == _PAGE:
                    cursor = items[-1]["id"]
                    break
                items.append(item)

        if names is None:
            from . import org_people, org_people_view
            authors = {item["member_id"] for item in items} - {"owner", "studio"}
            people = {key for key in authors if key.startswith("human-")}
            names = org_people.names(db, people)
            names.update(org_people_view.former_names(db, authors - people))
        for item in items:
            if byline := names.get(item["member_id"]):
                item["byline"] = byline
    return dict(thread=thread, category=category, before=cursor, items=items)
