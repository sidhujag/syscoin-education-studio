"""Read and fence retained historical central task receipts. No new hosted sessions."""

import re

from . import org_evidence, org_knowledge, org_lineage, org_method_cases, org_store as store

OPEN = "('queued','starting','unknown','running','stopping')"
ACTIVE = "('starting','unknown','running','stopping')"
# Keep provisional spend for enforcement, never as a final cost or helper count.
RECEIPT = ", ".join(f"CASE WHEN state NOT IN {OPEN} AND state!='unresolved' THEN {key} END AS {key}"
                    for key in ("spent","helper_count"))
QUICK_WINDOW = 30 * 60
PERSISTENT_WINDOW = store.DAY


def _efforts(model):
    if re.fullmatch(r"gpt-6\.3-astra(?:-\d{4}-\d{2}-\d{2})?", model or ""):
        return ("", "max", "persistent")
    return ("",)


def policy(db):
    if db.table_exists("org_session_policy"):
        return db.execute("SELECT * FROM org_session_policy WHERE id=1").fetchone()


def active(db):
    if not policy(db):
        return 0
    return db.execute(f"""SELECT coalesce(sum(helpers+1),0)::bigint FROM org_sessions
                          WHERE state IN {ACTIVE}""").fetchone()[0]


def retired(db, actor, now):
    """Revoke unsent work and wake cancellation of the original session, helpers included."""
    if not policy(db):
        return
    # Queued includes a reservation that hasn't passed _begin. Revoke its token.
    db.execute("""UPDATE org_sessions SET state='cancelled',cancel=1,token='',updated=%s
                  WHERE actor=%s AND state='queued'""",(now,actor))
    # A send or poll may be in flight. Keep its lease and usage hold until the
    # worker returns or times out. The receipt path rechecks member activity.
    db.execute(f"""UPDATE org_sessions SET cancel=1,due=CASE WHEN token='' THEN LEAST(due,%s) ELSE due END
                   WHERE actor=%s AND state IN {ACTIVE}""",(now,actor))


_VISIBLE = """(org_sessions.note IS NULL OR EXISTS (SELECT 1 FROM org_notes n WHERE n.id=org_sessions.note
               AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL))"""


def visible_sql(db):
    """Read the exact retained task invalidation marker when present."""
    if not org_evidence.installed(db):
        return _VISIBLE
    return _VISIBLE+""" AND (org_sessions.state!='completed' OR NOT EXISTS(
        SELECT 1 FROM org_task_runs r WHERE r.job=org_sessions.id AND r.digest=''))"""


def _numbers(text):
    return [int(n) for n in re.findall(r"(?i)\b(?:task|tarea)\s*(?:#\s*)?(\d{1,15})\b",text)[:4]]


def eligible(who):
    from . import org_readers
    return not org_readers.reading(who)


def for_call(db, who, now, query=None, *, turns=()):
    """Continue an assignment by voice. Carry one recent result or honor named task IDs."""
    if not eligible(who) or not policy(db):
        return []
    ids=_numbers(query or "")
    if query is not None and not ids and not turns:
        return []
    actor=who["id"]
    if turns:
        criteria="actor=%s AND turn IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))"
        args=(actor,store.compact(turns))
    elif ids:
        criteria="(actor=%s OR %s=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator')) AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))"
        args=(actor,actor,store.compact(ids))
    else:
        criteria=f"actor=%s AND (state IN {OPEN} OR updated>%s)"
        args=(actor,now-store.DAY)
    rows=list(db.execute(f"""SELECT id,title,state,answer,actor,updated,event_id,turn
        FROM org_sessions WHERE {visible_sql(db)} AND {criteria}
        ORDER BY state IN {OPEN} DESC,updated DESC,id DESC LIMIT 8""",args))
    held=org_lineage.Inputs().filter(db,now,"event",[r["event_id"] for r in rows])
    if turns:
        return {r["turn"]:dict(id=r["id"],title=r["title"],status=r["state"],result=r["answer"][:650])
                for r in rows if r["event_id"] not in held}
    return [dict(id=r["id"],title=r["title"],lead=r["actor"],status=r["state"],
                 as_of=r["updated"],result=r["answer"] if ids else r["answer"][:650])
            for r in rows if r["event_id"] not in held][:(4 if ids else 3)]


def current(db, references):
    predicate=visible_sql(db)
    return all(db.execute(f"SELECT 1 FROM org_sessions WHERE id=%s AND state=%s AND {predicate}",
                          ref).fetchone() for ref in references)


def cards(db, now):
    if not policy(db):
        return []
    rows=list(db.execute(f"""SELECT id,title,actor AS lead_id,state AS status,kind,updated AS updated_at,
        event_id,session,answer,{RECEIPT},cents,inputs,outputs,cached,turn_count,searches,commands,
        effort,verify,helpers
        FROM org_sessions WHERE {visible_sql(db)} ORDER BY state IN {OPEN} DESC,id DESC LIMIT 50"""))
    hidden=org_lineage.Inputs().filter(db,now,"event",[r["event_id"] for r in rows])
    visible=[dict(row,category="Task") for row in rows if row["event_id"] not in hidden]
    from . import org_quality
    org_quality.details(db,visible)
    org_method_cases.details(db,visible)
    return visible


def references(db, job):
    return [r[0] for r in db.execute("""SELECT DISTINCT v.value::bigint FROM org_session_lookups l
             CROSS JOIN LATERAL jsonb_array_elements_text(l.note_ids::jsonb) v(value) WHERE l.job=%s""", (job["id"],))]


def sources_current(db,job,now,inputs):
    from . import cloud_session_services, org_steering, org_skills, org_guides
    if (not org_skills.session_current(db,job) or not org_guides.session_current(db,job,now,inputs=inputs)
            or not cloud_session_services.current(db,job,now)):
        return False
    if not org_evidence.current(db,job["id"]) or not org_steering.sources(db,now,job,inputs):
        return False
    if inputs.filter(db,now,"event",[job["event_id"]]):
        return False
    if not org_method_cases.current(db,job,now,inputs):
        return False
    ids = references(db,job)
    if not ids:
        return True
    if inputs.filter(db,now,"note",ids):
        return False
    who = store.member(db,job["actor"],active=False)
    return bool(who["active"]) and org_knowledge.visible(
        db,ids,sector=who["sector"],member_id=who["id"],group_ids=store.ancestors(db,who))
