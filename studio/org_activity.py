"""Read-only assignment and outcome records for the signed-in owner.

The requester supplies an open org_store snapshot. These are owner views,
not a member's permission to read another person's assignments.
"""

import re

from . import org_coordination, org_lineage, org_project_sources, org_projects, org_quality
from . import org_research, org_sessions, org_store as store


_MAX = 2**63 - 1
_HISTORY = 12
_KEY = re.compile(r"(project|session|job|case|research|work):([1-9][0-9]{0,18})")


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


def _timeline(db, key, before, workflow):
    # Current-field redaction alone would replay a withdrawn quotation from
    # an older update. Check the specific saved body, never its current title.
    visible = "TRUE"
    if org_project_sources._installed(db):
        visible = f"""NOT EXISTS (SELECT 1 FROM org_project_sources r
            WHERE r.entry=u.id AND r.part='body' AND NOT {org_project_sources._visible(db)} OFFSET 0)"""
    cutoff,remaining = before - 1 if before else _MAX, _HISTORY + 1
    # Keep the ordered raw native seek bounded before any source checks. The
    # public cursor and lookahead still count only visible rows; rejected
    # history advances the internal cursor, never the caller's page boundary.
    while remaining and cutoff >= 0:
        rows = db.execute(f"""WITH raw AS MATERIALIZED (
            SELECT id,member_id,created_at,kind,body,status FROM org_project_updates
            WHERE project_id=%s AND id<=%s ORDER BY id DESC LIMIT %s)
            SELECT u.*, {visible} AS usable FROM raw u ORDER BY u.id DESC""",
            (key, cutoff, _HISTORY + 1)).fetchall()
        if not rows:
            break
        for row in rows:
            if not row["usable"]:
                continue
            actor = row["member_id"]
            if workflow and (row["kind"] == "create" or not actor and row["kind"] == "update"):
                actor = "owner"
            yield _event(row["id"], actor, row["created_at"], row["kind"], row["body"])
            remaining -= 1
            if not remaining:
                return
        if len(rows) < _HISTORY + 1:
            break
        cutoff = rows[-1]["id"] - 1


def _project(db, now, key, before):
    row = db.execute("""SELECT p.id,title,status,body,updated_at,lead_id,manager_id,proposer_id,work_id
        FROM org_projects p WHERE p.id=%s
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE project=p.id OR member_id IN
                        (p.proposer_id,p.manager_id,p.lead_id))
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u WHERE project_id=p.id AND work_id IS NOT NULL
            AND work_id IN (SELECT id FROM org_simulated_work))
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u WHERE project_id=p.id
            AND member_id IS NULL AND kind='reassign' AND body LIKE 'Simulated reading · %%')""",
        (key,)).fetchone()
    if not row:
        return
    inputs = org_lineage.Inputs()
    visible = inputs.projects(db, now, [dict(row)])
    if not visible or inputs.filter(db, now, "work", [row["work_id"]]):
        return
    project = visible[0]
    workflow = org_coordination.brief(db, key)
    if workflow and (workflow["phase"] == "archived" or org_coordination.evidence_issue(db, now, workflow)):
        return
    state = project["status"]
    if workflow and state not in ("blocked", "paused"):
        state = workflow["phase"]
    return _result(f"project:{key}", project["title"], state, state in ("done", "accepted"),
                   project["updated_at"], "owner" if workflow else project["proposer_id"],
                   project["manager_id"], project["lead_id"], project["body"],
                   _timeline(db, key, before, workflow), before)


def _work(db, now, key, before):
    from . import org_storyboard
    row = db.execute("""SELECT id,title,member_id,kind,created_at,body,ok FROM org_work w
        WHERE id=%s AND NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version)
        AND id NOT IN (SELECT id FROM org_simulated_work)
        AND member_id NOT IN (SELECT member_id FROM org_reading)""", (key,)).fetchone()
    inputs = org_lineage.Inputs()
    if (not row or inputs.filter(db, now, "work", [key]) or
            row["kind"] == "storyboard" and org_storyboard.review_flags(db, key).get("media_review") == "held"):
        return
    # Saving to the author's gallery by itself isn't a submission.
    submitted = any(org_projects.confirmed(db, p[0], key) and _project(db, now, p[0], None)
                    for p in db.execute("SELECT id FROM org_projects WHERE work_id=%s", (key,)))
    if not submitted and org_coordination.integrated(db):
        # A joint brief keeps its engineering handoff alongside the later
        # marketing submission. A return for revision moves both to prior_*.
        submitted = any(_project(db, now, p[0], None) for p in db.execute(
            "SELECT project_id FROM org_briefs_workflow WHERE %s IN (engineering_work,marketing_work)", (key,)))
    if not submitted and _installed(db, "org_chat_update_work"):
        events = db.execute("""SELECT e.id FROM org_chat_update_work u
            JOIN org_events e ON e.id=u.message JOIN org_chat_log l ON l.event_id=e.id
            WHERE u.work_id=%s AND e.member_id=%s AND l.thread='dm:'||e.member_id
            AND e.id NOT IN (SELECT id FROM org_simulated_events)""", (key, row["member_id"]))
        submitted = any(not inputs.filter(db, now, "event", [e[0]]) for e in events)
    if submitted:
        actor = row["member_id"]
        state = "failed" if row["ok"] == 0 else "submitted"
        return _result(f"work:{key}", row["title"], state, True, row["created_at"], actor, "", actor,
                       row["body"], [_event(key, actor, row["created_at"], "created", row["body"])], before)


def _session_updated(db):
    return ("greatest(updated,coalesce((SELECT reviewed FROM org_quality WHERE job=org_sessions.id),0))"
            if org_quality.installed(db) else "updated")


def _session(db, now, key, before):
    if not org_sessions.policy(db):
        return
    job = db.execute(f"""SELECT id,actor,kind,title,brief,created,updated,state,event_id,session,answer,verify,note,
        {_session_updated(db)} AS touched
        FROM org_sessions WHERE id=%s AND {org_sessions.visible_sql(db)}
        AND actor NOT IN (SELECT member_id FROM org_reading)
        AND event_id NOT IN (SELECT id FROM org_simulated_events)""", (key,)).fetchone()
    if not job:
        return
    inputs = org_lineage.Inputs()
    # A pending job can carry an older brief even before it has an output
    # note. Respect the same withdrawal checks as the result release path.
    if _installed(db, "org_session_lookups") and _installed(db, "org_steers"):
        if not org_sessions.sources_current(db, job, now, inputs):
            return
    elif inputs.filter(db, now, "event", [job["event_id"]]):
        return
    actor, state = job["actor"], job["state"]
    item = dict(job, lead_id=actor, status=state)
    org_quality.details(db, [item])
    review = item.get("quality", {})
    supervisor = review.get("reviewer") or (item.get("research_scope") or {}).get("reviewer")
    creator = actor
    if scope := item.get("research_scope"):
        creator = db.execute("SELECT origin FROM org_research_scopes WHERE id=%s", (scope["scope_id"],)).fetchone()[0]
    events = [_event(1, actor, job["created"], "requested", job["brief"])]
    if state != "queued":
        answer = job["answer"] if state == "completed" and job["note"] else ""
        events.insert(0, _event(2, actor, job["updated"], state, answer))
    if review.get("reviewed") and review["status"] not in ("archived", "pending"):
        events.insert(0, _event(3, supervisor, review["reviewed"], "review", review["status"]))
    closed = state in ("completed", "failed", "rejected", "cancelled", "allowance", "limit")
    return _result(f"session:{key}", job["title"], state, closed, job["touched"],
                   creator, supervisor, actor,
                   job["brief"], events, before)


def _job(db, now, key, before):
    from . import cloud_engineering, org_initiative
    rows = cloud_engineering._rows(db, job=key)
    if not rows:
        return
    row = rows[0]
    item = cloud_engineering._job(db, row, cloud_engineering._repositories(db))
    if not item["current"] or db.execute("SELECT 1 FROM org_reading WHERE member_id IN (%s,%s)",
                                         (row["engineer_id"], row["lead"])).fetchone():
        return
    creator, supervisor = "owner", row["lead"]
    if db.execute("SELECT 1 FROM org_improve_jobs WHERE job_id=%s", (key,)).fetchone():
        creator = "coordinator"  # historical hosted improvement jobs belong to the original actor
    elif org_initiative.installed(db):
        grant = db.execute("SELECT actor,reviewer FROM org_patch_proposals WHERE job=%s", (key,)).fetchone()
        if grant:
            creator, supervisor = grant
    state = item["status"]
    decision = db.execute("SELECT note,at FROM org_code_reviews WHERE job_id=%s AND head=%s",
                          (key, row["head"])).fetchone()
    if decision:
        event = _event(key, "owner", decision["at"], state, decision["note"])
    else:
        event = _event(key, None, item["updated_at"], state, item["detail"])
    return _result(f"job:{key}", item["title"], state, state in ("accepted", "failed", "cancelled"),
                   item["updated_at"], creator, supervisor, row["engineer_id"], row["description"], [event], before)


def _case(db, now, key, before):
    # Only support assignments. Private community conversations and coding
    # jobs have separate owners and separate evidence rules.
    row = db.execute("""SELECT title,criteria,next_action,status,lead_id,updated_at FROM org_cases
        WHERE id=%s AND lead_id NOT IN (SELECT member_id FROM org_reading)
        AND EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=org_cases.id)
        AND NOT EXISTS (SELECT 1 FROM org_coding WHERE case_id=org_cases.id)""", (key,)).fetchone()
    if not row:
        return
    if _installed(db, "org_public_briefs") and db.execute(
            "SELECT 1 FROM org_public_briefs WHERE case_id=%s AND held=1", (key,)).fetchone():
        return
    automatic = _installed(db, "org_public_questions") and db.execute(
        "SELECT 1 FROM org_public_questions WHERE case_id=%s", (key,)).fetchone()
    creator = "studio" if automatic else "owner"
    events = []
    if before is not None:
        for revision, op, note, at in db.execute("""SELECT revision,operation,note,at FROM org_case_history
            WHERE case_id=%s AND revision<=%s ORDER BY revision DESC LIMIT %s""",
            (key, before - 1 if before else _MAX, _HISTORY + 1)):
            events.append(_event(revision, creator, at, op, note))
    return _result(f"case:{key}", row["title"], row["status"], row["status"] == "answered", row["updated_at"],
                   creator, "", row["lead_id"], row["criteria"] + "\n" + row["next_action"], events, before)


def _research(db, now, key, before):
    if not org_research.scopes_installed(db):
        return
    row = db.execute(org_research._OPEN + " AND a.id=%s", (key,)).fetchone()
    if (not row or not org_research._live(db, row)
            or db.execute("SELECT 1 FROM org_reading WHERE member_id=%s", (row["actor"],)).fetchone()):
        return
    reviewer = row["parent_id"] if row["decision"] == "propose" else row["reviewer"]
    event = _event(row["revision"], row["reviewer"], row["decided"], row["decision"], row["reason"])
    return _result(f"research:{key}", row["title"], row["decision"], False, row["decided"], row["origin"],
                   reviewer, row["actor"], row["brief"] + "\n" + row["criterion"], [event], before)


_TYPES = dict(project=_project, work=_work, session=_session, job=_job, case=_case, research=_research)


def _lookup(db, now, key, before):
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    if match and int(match[2]) <= _MAX:
        return _TYPES[match[1]](db, now, int(match[2]), before)


def card(db, now, key):
    return _lookup(db, now, key, None)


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
        WHERE (%(who)s='' OR lead_id=%(who)s) AND NOT EXISTS (SELECT 1 FROM org_coding WHERE case_id=c.id)"""
    attachments = "SELECT work_id FROM org_projects WHERE work_id IS NOT NULL"
    if org_coordination.integrated(db):
        attachments += """ UNION SELECT engineering_work FROM org_briefs_workflow
                           UNION SELECT marketing_work FROM org_briefs_workflow"""
    if _installed(db, "org_chat_update_work"):
        attachments += " UNION SELECT work_id FROM org_chat_update_work"
    yield f"SELECT 'work:'||id,created_at{title('title')} FROM org_work WHERE id IN ({attachments}) AND (%(who)s='' OR member_id=%(who)s)"
    if org_sessions.policy(db):
        involved = "%(who)s='' OR actor=%(who)s"
        if org_quality.installed(db):
            # Pending reviews can move to a replacement supervisor. Resolve
            # that short list against the current roster in org_quality.
            involved += """ OR EXISTS (SELECT 1 FROM org_quality WHERE job=org_sessions.id
                AND (reviewer=%(who)s OR status IN ('pending','revise')))"""
        if org_research.installed(db):
            involved += """ OR EXISTS (SELECT 1 FROM org_research_tasks t
                JOIN org_research_scopes a ON a.id=t.scope
                JOIN org_research_versions v ON v.scope=t.scope AND v.revision=t.revision
                WHERE t.job=org_sessions.id AND %(who)s IN (a.origin,v.reviewer))"""
        yield f"""SELECT 'session:'||id,{_session_updated(db)}{title('title')} FROM org_sessions
            WHERE ({involved}) AND {org_sessions.visible_sql(db)}"""
    if _installed(db, "org_cloud_jobs"):
        involved = """%(who)s='' OR %(who)s IN (j.lead,j.engineer_id) OR
            (%(who)s=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') AND EXISTS (SELECT 1 FROM org_improve_jobs WHERE job_id=j.id))"""
        if _installed(db, "org_patch_proposals"):
            involved += """ OR EXISTS (SELECT 1 FROM org_patch_proposals
                WHERE job=j.id AND %(who)s IN (actor,reviewer))"""
        case = "JOIN org_cases c ON c.id=j.case_id" if titles else ""
        yield f"""SELECT 'job:'||j.id,j.updated_at{title('c.title')} FROM org_coding j
            JOIN org_cloud_jobs ON job_id=j.id {case}
            WHERE ({involved}) AND j.id=(SELECT max(id) FROM org_coding WHERE case_id=j.case_id)"""

    if org_research.scopes_installed(db):
        yield f"""SELECT 'research:'||a.id,v.decided{title('v.title')} FROM org_research_scopes a
            JOIN org_research_versions v ON v.scope=a.id AND v.revision=a.revision
            JOIN org_members m ON a.actor=m.id WHERE a.open=1
            AND (%(who)s='' OR %(who)s IN (a.actor,a.origin,v.reviewer)
                 OR (v.decision='propose' AND m.parent_id=%(who)s))"""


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
        for row in rows:
            key = row[0]
            if search and needle not in title_key(row[2]) and not (
                    key.startswith("project:") and needle in title_key("Project #"+key[8:])):
                continue
            item = card(db, now, key)
            if item and (not member or member in (item["creator"], item["supervisor"], *item["assignees"])) and (not search or title_matches(item,search)):
                result.append(item)
                if len(result) == limit:
                    break
    return result
