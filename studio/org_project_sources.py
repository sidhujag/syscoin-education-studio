"""Keep each quoted project field tied to the exact source and update that supplied it."""
from . import org_review_links, org_sessions, org_store as store


def _installed(db):
    return db.table_exists("org_project_sources")


def _visible(db):
    return f"""EXISTS(SELECT 1 FROM org_sessions WHERE id=r.job AND note=r.source
                AND state='completed' AND cancel=0 AND {org_sessions.visible_sql(db)})"""


def _pin(db, entry, part, jobs):
    if not jobs:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_project_sources(
        entry BIGINT REFERENCES org_project_updates(id),part TEXT,job BIGINT REFERENCES org_sessions(id),
        source BIGINT NOT NULL REFERENCES org_notes(id),PRIMARY KEY(entry,part,job))""")
    db.execute("""INSERT INTO org_project_sources SELECT %s,%s,id,note FROM org_sessions
        WHERE state='completed' AND note IS NOT NULL AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
        (entry,part,store.compact(sorted(jobs))))


def recorded(db, project, after, actor):
    """Capture the actual notice before any same-turn staffing changes. Ignore duplicate creations."""
    return db.execute("""SELECT u.*,p.assignment_id FROM org_project_updates u
        JOIN org_projects p ON p.id=u.project_id
        WHERE u.project_id=%s AND u.id>%s AND u.member_id=%s AND u.kind!='reassign'""",
        (project,after,actor)).fetchone()


def bind(db, context, row):
    """Run after the quality decision, still inside the turn's write transaction."""
    project=row["project_id"]
    previous=db.execute("""SELECT title,lead_id FROM org_project_updates
        WHERE project_id=%s AND id<%s ORDER BY id DESC LIMIT 1""",(project,row["id"])).fetchone()
    jobs=org_review_links.dependencies(db,context,dict(title="",body=row["body"]),prior=True)
    _pin(db,row["id"],"body",jobs)
    if not previous or row["title"]!=previous["title"]:
        titles=org_review_links.dependencies(db,context,dict(title=row["title"],body=""),prior=True)
        _pin(db,row["id"],"title",titles)
        jobs.update(titles)
        if titles:
            # A succession in this transaction can preserve the title while
            # replacing the assignment body with an independent roster notice.
            current=db.execute("SELECT assignment_id FROM org_projects WHERE id=%s",(project,)).fetchone()[0]
            if current and current!=row["assignment_id"]:
                org_review_links.bind(db,current,titles)
    # A later milestone can change an unread notice's attachment, never its text.
    if row["assignment_id"] and (not previous or previous["lead_id"]!=row["lead_id"]):
        org_review_links.bind(db,row["assignment_id"],jobs)


def _links(db, ids):
    if not ids or not _installed(db):
        return
    # The owner sees the most recent entry. The member sees the most recent
    # authored update, even after an administrative reassignment. Both keep
    # the immutable creation text. Title and blocker can survive later edits.
    rows=db.execute(f"""WITH selected AS MATERIALIZED (
        SELECT id,title,blocker,last_update,(SELECT max(u.id) FROM org_project_updates u
            WHERE u.project_id=q.id AND u.kind!='reassign') AS member_entry
        FROM org_projects q WHERE q.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)))
        SELECT u.project_id,r.entry,u.kind,r.part,r.job,r.source,
        {_visible(db)} AS usable,p.last_update,
        u.id=p.member_entry AS member_update,
        u.body=p.blocker AND u.member_id=u.manager_id AND u.status='blocked' AS blocker
        FROM selected p JOIN org_project_updates u ON u.project_id=p.id
        JOIN org_project_sources r ON r.entry=u.id
        WHERE ((r.part='body' AND (u.kind='create' OR u.id=p.last_update OR u.id=p.member_entry
            OR (u.body=p.blocker AND u.member_id=u.manager_id AND u.status='blocked')))
        OR (r.part!='body' AND u.title=p.title AND NOT EXISTS (SELECT 1 FROM org_project_updates changed
          WHERE changed.project_id=p.id AND changed.id>u.id AND changed.title!=u.title)))""",
        (store.compact(sorted(ids)),))
    for row in rows:
        if row["part"]=="title":
            yield row,"title"
            continue
        if row["kind"]=="create":
            yield row,"body"
            yield row,"goal"
        if row["entry"]==row["last_update"]:
            yield row,"latest"
        if row["member_update"]:
            yield row,"last_update"
        if row["blocker"]:
            yield row,"blocker"


def notice(db, project, event, title):
    """Carry inherited title evidence when a new lead gets a new invitation."""
    if _installed(db) and db.execute("SELECT 1 FROM org_projects WHERE id=%s AND title=%s",(project,title)).fetchone():
        org_review_links.bind(db,event,{r["job"] for r,field in _links(db,[project]) if field=="title"})


def visible(db, items, watch, *, summary=False):
    """Redact the affected fields only. Stored project and event history stays intact."""
    cards={item["id"]:item for item in items}
    hidden=set()
    seen={}
    for row,field in _links(db,cards):
        key=row["project_id"]
        item=cards[key]
        if not row["usable"]:
            hidden.add((key,field))
        elif field in item.keys() and item[field]:
            seen.setdefault((key,field),set()).add((row["entry"],row["part"],row["job"]))
    for ref,links in seen.items():
        if ref not in hidden:
            watch.update(links)
    for key,field in sorted(hidden):
        item=cards[key]
        if summary and field in ("goal","last_update"):
            continue
        if summary or field in item.keys():
            item=dict(item)
            if field in item:
                item[field]=f"Project #{key}" if field=="title" else ""
            item.setdefault("held_fields",[]).append(field)
            cards[key]=item
    return [cards[item["id"]] for item in items]


def current(db, watch):
    if not watch:
        return True
    return not db.execute(f"""SELECT 1 FROM jsonb_array_elements(%s::jsonb) AS refs(value) LEFT JOIN org_project_sources r
        ON r.entry=(refs.value->>0)::bigint AND r.part=(refs.value->>1)
        AND r.job=(refs.value->>2)::bigint WHERE NOT {_visible(db)} LIMIT 1""",
        (store.compact(sorted(watch)),)).fetchone()


def snapshot(db, context):
    """A new milestone must not replace the one the member actually read."""
    return dict(context,_project_inputs=tuple(relayed(db,context)))


def relayed(db, context):
    """Only compare the visible text, never the hidden original or full notes."""
    if "_project_inputs" in context:
        yield from context["_project_inputs"]
        return
    cards={c["id"]:c for k in ("projects","assigned") for c in context.get(k,())}
    seen=set()
    for row,field in _links(db,cards):
        item=cards[row["project_id"]]
        text=item.get(field)
        if row["usable"] and text and field not in item.get("held_fields",()) and (row["job"],text) not in seen:
            seen.add((row["job"],text))
            yield row["job"],text
