"""Historical excerpt/source fixture, not a hosted tool or dispatch route."""
from studio import cloud_context, org_coordination, org_knowledge, org_perspective
from studio import org_store as store


def observed(db, who, query, inputs, now):
    """Seed exactly the excerpts a recorded historical result had observed."""
    selected = cloud_context.select(db, who, query)
    if selected is None:
        notes = org_knowledge.search(db, query, sector=who["sector"], member_id=who["id"],
            group_ids=store.ancestors(db,who), vector=None, limit=6)
    else:
        notes, _ = selected
    hidden = inputs.filter(db,now,"note",[r["id"] for r in notes]) if org_coordination.integrated(db) else set()
    perspectives = org_perspective.describe(db,who["id"],[r["id"] for r in notes])
    shown = []
    for note in notes:
        if note["id"] in hidden:
            continue
        body = note["body"] if selected is not None else note["body"][:1200]
        scope = ("personal" if note["member_id"] else "team" if note["group_id"] else
                 "shared" if note["shared"] else "sector")
        item = {k:note[k] for k in ("id","title","created_at","source")}
        if len(body) < len(note["body"]):
            item["truncated"] = True
        if note["id"] in perspectives:
            item["perspective"] = perspectives[note["id"]]
        shown.append(dict(item,body=body,scope=scope))
    inputs.note_ids = tuple(item["id"] for item in shown)
    return {"matches": shown}
