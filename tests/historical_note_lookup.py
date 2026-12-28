"""Historical excerpt/source fixture, not a hosted tool or dispatch route."""
from studio import org_coordination, org_knowledge, org_perspective
from studio import org_store as store


def observed(db, who, query, inputs, now):
    """Seed exactly the excerpts a recorded historical result had observed."""
    # Test fixture selects explicit historical excerpts, not a production
    # hosted model search language. Existing tests verify their lineage.
    options={}
    topical=not query.startswith("@")
    if query=="@team":
        options["only_scope"]="team"
    elif query=="@reflections":
        options["ids"]=[r[0] for r in db.execute("""SELECT n.id FROM org_notes n JOIN org_authors a ON a.note_id=n.id
            WHERE n.member_id=%s AND a.author=n.member_id AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
            AND (n.source='Personal reflection' OR n.source LIKE 'Personal reflection · %%')
            ORDER BY n.id DESC LIMIT 6""",(who["id"],))]
    elif query.startswith("@notes:"):
        options["ids"]=[int(x) for x in query[7:].split(",")]
    elif not topical:
        raise ValueError("Choose an explicit historical fixture source.")
    notes=org_knowledge.search(db,query if topical else "",sector=who["sector"],member_id=who["id"],
        group_ids=store.ancestors(db,who),vector=None,limit=6,**options)
    hidden = inputs.filter(db,now,"note",[r["id"] for r in notes]) if org_coordination.integrated(db) else set()
    perspectives = org_perspective.describe(db,who["id"],[r["id"] for r in notes])
    shown = []
    for note in notes:
        if note["id"] in hidden:
            continue
        body = note["body"][:1200] if topical else note["body"]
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
