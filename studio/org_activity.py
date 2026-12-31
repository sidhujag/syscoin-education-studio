"""Read-only assignment and outcome records for the signed-in owner.

The requester supplies an open org_store snapshot. These are owner views,
not a member's permission to read another person's assignments.
"""

import re
from itertools import islice

from . import org_projects, org_store as store


_MAX = 2**63 - 1
_HISTORY = 12
_KEY = re.compile(r"(project|case|work):([1-9][0-9]{0,18})")


def _member(db, key):
    """Validate an actual member, including a former member with historical work."""
    if isinstance(key, str):
        row = db.execute("""SELECT id,name,role,active FROM org_members WHERE id=%s
            AND id NOT IN (SELECT member_id FROM org_reading)""", (key,)).fetchone()
        if row:
            return dict(row, active=bool(row["active"]))
    raise store.Conflict("Choose a team member.")


member = _member


def _installed(db, name):
    return db.table_exists(name)


def _event(key, actor, at, kind, body):
    return dict(id=key, actor=actor or "studio", at=at, kind=kind, body=body)


def _result(key, title, state, closed, updated, creator, supervisor, person, summary="", events=(), before=None):
    item = dict(key=key, title=title, state=state, closed=bool(closed), updated=updated,
                creator=creator, supervisor=supervisor or "", assignees=[person])
    if before is None:
        return item
    page = [e for e in events if not before or e["id"] < before]
    return dict(card=item, summary=summary, events=page[:_HISTORY],
                before=page[_HISTORY - 1]["id"] if len(page) > _HISTORY else 0)


def _timeline(db, key, before):
    rows = db.execute("""SELECT id,member_id,created_at,kind,body FROM org_project_updates
        WHERE project_id=%s AND id<=%s ORDER BY id DESC LIMIT %s""",
        (key, before - 1 if before else _MAX, _HISTORY + 1))
    for row in rows:
        yield _event(row["id"], row["member_id"], row["created_at"], row["kind"], row["body"])


def _project_rows(db, keys, *, batch=False):
    selector="p.id=ANY(%s::bigint[])" if batch else "p.id=%s"
    return db.execute(f"""SELECT p.id,title,status,body,updated_at,lead_id,manager_id,proposer_id,work_id
        FROM org_projects p WHERE {selector}
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE project=p.id OR member_id IN
                        (p.proposer_id,p.manager_id,p.lead_id))
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u WHERE project_id=p.id AND work_id IS NOT NULL
            AND work_id IN (SELECT id FROM org_simulated_work))
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u WHERE project_id=p.id
            AND member_id IS NULL AND kind='reassign' AND body LIKE 'Simulated reading · %%')""",
        (keys,))


def _project_result(project, before=None, events=()):
    state = project["status"]
    return _result(f"project:{project['id']}", project["title"], state, state == "done",
                   project["updated_at"], project["proposer_id"],
                   project["manager_id"], project["lead_id"], project["body"], events, before)


def _project(db, now, key, before):
    if row := _project_rows(db,key).fetchone():
        return _project_result(row,before,_timeline(db,key,before))


def _work(db, now, key, before):
    from . import org_storyboard
    row = db.execute("""SELECT id,title,member_id,kind,created_at,body,ok FROM org_work w
        WHERE id=%s AND NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version)
        AND id NOT IN (SELECT id FROM org_simulated_work)
        AND member_id NOT IN (SELECT member_id FROM org_reading)""", (key,)).fetchone()
    if (not row or row["kind"] == "storyboard" and org_storyboard.review_flags(db, key).get("media_review") == "held"):
        return
    # Saving to the author's gallery by itself isn't a submission.
    submitted = any(org_projects.confirmed(db, p[0], key) and _project(db, now, p[0], None)
                    for p in db.execute("SELECT id FROM org_projects WHERE work_id=%s", (key,)))
    if not submitted and _installed(db, "org_chat_update_work"):
        events = db.execute("""SELECT e.id FROM org_chat_update_work u
            JOIN org_events e ON e.id=u.message JOIN org_chat_log l ON l.event_id=e.id
            WHERE u.work_id=%s AND e.member_id=%s AND l.thread='dm:'||e.member_id
            AND e.id NOT IN (SELECT id FROM org_simulated_events)""", (key, row["member_id"]))
        submitted = events.fetchone() is not None
    if submitted:
        actor = row["member_id"]
        state = "failed" if row["ok"] == 0 else "submitted"
        return _result(f"work:{key}", row["title"], state, True, row["created_at"], actor, "", actor,
                       row["body"], [_event(key, actor, row["created_at"], "created", row["body"])], before)


def _case_rows(db, keys, *, batch=False):
    # Only support assignments. Private community conversations use separate evidence rules.
    selector="id=ANY(%s::bigint[])" if batch else "id=%s"
    return db.execute(f"""SELECT id,title,criteria,next_action,status,lead_id,updated_at FROM org_cases
        WHERE {selector} AND lead_id NOT IN (SELECT member_id FROM org_reading)
        AND EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=org_cases.id)""",(keys,))


def _case_result(row, before=None, events=()):
    return _result(f"case:{row['id']}", row["title"], row["status"], row["status"] == "answered", row["updated_at"],
                   "owner", "", row["lead_id"], row["criteria"] + "\n" + row["next_action"], events, before)


def _case(db, now, key, before):
    row = _case_rows(db,key).fetchone()
    if not row:
        return
    events = []
    if before is not None:
        for revision, op, note, at in db.execute("""SELECT revision,operation,note,at FROM org_case_history
            WHERE case_id=%s AND revision<=%s ORDER BY revision DESC LIMIT %s""",
            (key, before - 1 if before else _MAX, _HISTORY + 1)):
            events.append(_event(revision, "owner", at, op, note))
    return _case_result(row,before,events)


_TYPES = dict(project=_project, work=_work, case=_case)


def _lookup(db, now, key, before):
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    if match and int(match[2]) <= _MAX:
        return _TYPES[match[1]](db, now, int(match[2]), before)


def card(db, now, key):
    return _lookup(db, now, key, None)


def _batch_cards(db, now, keys):
    # Match the exact point-card selectors only. Submitted work can depend
    # on a current attachment, project approval and media review; keep its
    # original individual check.
    pending={"project":[],"case":[]}
    for key in keys:
        match=_KEY.fullmatch(key)
        if match and match[1] in pending and int(match[2])<=_MAX:
            pending[match[1]].append(int(match[2]))
    selected={}
    for kind,query,projection in (("project",_project_rows,_project_result),("case",_case_rows,_case_result)):
        if pending[kind]:
            for row in query(db,pending[kind],batch=True):
                selected[f"{kind}:{row['id']}"]=projection(row)
    for key in keys:
        yield selected.get(key) if key.startswith(("project:","case:")) else card(db,now,key)


def detail(db, now, key, before=0):
    if type(before) is int and 0 <= before <= _MAX:
        if item := _lookup(db, now, key, before):
            return item
    raise store.Conflict("This assignment or page is unavailable. Refresh the list.")


def title_matches(card, query):
    from .org_agent_library import title_key
    return query in title_key(card["title"])


def _sources(db, *, titles=False):
    # Ordinary pages merge IDs and timestamps only. Search may prefilter
    # raw titles, but the same visible card projection always decides.
    def title(column):
        return f",{column} AS title" if titles else ""
    yield f"""SELECT 'project:'||id AS key,updated_at AS updated{title('title')} FROM org_projects
        WHERE (%(who)s='' OR %(who)s IN (manager_id,lead_id,proposer_id))"""
    yield f"""SELECT 'case:'||id,updated_at{title('c.title')} FROM org_cases c
        WHERE (%(who)s='' OR lead_id=%(who)s)"""
    attachments = "SELECT work_id FROM org_projects WHERE work_id IS NOT NULL"
    if _installed(db, "org_chat_update_work"):
        attachments += " UNION SELECT work_id FROM org_chat_update_work"
    # Retired attached revisions cannot produce a current Work card. Filter
    # their metadata before opening cards, which still recheck every source.
    yield f"""SELECT 'work:'||w.id,w.created_at{title('w.title')} FROM org_work w
        WHERE w.id IN ({attachments}) AND (%(who)s='' OR w.member_id=%(who)s)
        AND NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version)"""

def cards(db, now, member="", *, before=None, limit=20, search=""):
    if member != "":
        _member(db, member)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise store.Conflict("Choose a valid page size.")
    filters = []
    params = dict(who=member)
    if before is not None:
        if (not isinstance(before, tuple) or len(before) != 2 or type(before[0]) is not int
                or not 0 <= before[0] <= _MAX or not isinstance(before[1], str) or not 1 <= len(before[1]) <= 120):
            raise store.Conflict("Refresh the assignment list.")
        filters.append('(updated,key COLLATE "C")<(%(at)s,%(key)s)')
        params.update(at=before[0], key=before[1])
    # Exact Unicode title normalization is a pure Python primitive. Select
    # raw title metadata only for a search, filter before opening the real
    # current card and always recheck its visible title after source redaction.
    if search:
        from .org_agent_library import title_key
        needle = title_key(search)
    cursor = "WHERE " + " AND ".join(filters) if filters else ""
    query = " UNION ALL ".join(_sources(db,titles=bool(search)))
    result = []
    columns = "key,updated,title" if search else "key,updated"
    with db.stream(f'SELECT {columns} FROM ({query}) AS source {cursor} ORDER BY updated DESC,key COLLATE "C" DESC', params) as rows:
        candidates=(row[0] for row in rows if not search or needle in title_key(row[2]))
        snapshot=getattr(db,"repeatable_snapshot",False)
        while len(result)<limit:
            keys=list(islice(candidates,min(32,limit-len(result)) if snapshot else 1))
            if not keys:
                break
            items=_batch_cards(db,now,keys) if len(keys)>1 else (card(db,now,keys[0]),)
            for item in items:
                if item and (not member or member in (item["creator"], item["supervisor"], *item["assignees"])) and (not search or title_matches(item,search)):
                    result.append(item)
    return result
