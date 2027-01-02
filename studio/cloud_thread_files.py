"""Owner-visible chat attachments. A cursor advances by events even on a sparse page."""
from . import cloud_media, org_chat, org_store as store
from .text_rules import prose_links


_SCAN = 160
_PAGE = 16


def read(swarm, now, thread, category, before=0):
    """Scan a bounded window of saved events. Return only current attachments."""
    if category not in ("media", "links"):
        raise ValueError("Choose media or links.")
    store.integer(before, 0, 2**63-1, "message cursor")
    with store.database(swarm.db_path) as db:
        group, names = org_chat.thread_source(db, thread)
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
                item["links"] = prose_links(item.pop("body") or "")
            if item.get(category):
                if len(items) == _PAGE:
                    cursor = items[-1]["id"]
                    break
                items.append(item)

        if group:
            from . import org_people, org_people_view
            authors = {item["member_id"] for item in items} - {"owner", "studio"}
            people = {key for key in authors if key.startswith("human-")}
            names = org_people.names(db, people)
            names.update(org_people_view.former_names(db, authors - people))
        for item in items:
            if byline := names.get(item["member_id"]):
                item["byline"] = byline
    return dict(thread=thread, category=category, before=cursor, items=items)
