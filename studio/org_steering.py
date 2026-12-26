"""Historical task-direction receipts and source checks. No central steering."""

import json

from . import org_sessions


def receipts(db, events):
    if not events or not org_sessions.policy(db) or not db.table_exists("org_steers"):
        return {}
    return {r["event"]:dict(task=r["job"],status=r["state"]) for r in db.execute(
        """SELECT event,job,state FROM org_steers WHERE event=ANY(%s::bigint[])""",
        (list(events),))}


def _valid(db, now, events):
    if not events or not db.table_exists("org_steer_sources"):
        return True
    from . import org_guides, org_skills
    for guides,skills in db.execute("""SELECT guides,skills FROM org_steer_sources
            WHERE event=ANY(%s::bigint[])""",(list(events),)):
        if not org_guides.current(db,json.loads(guides),now) or not all(
                org_skills.current(db,actor,out) for actor,out in json.loads(skills)):
            return False
    return True


def sources(db, now, job, inputs):
    events=[r[0] for r in db.execute("""SELECT event FROM org_steers WHERE job=%s
        AND state IN ('sending','accepted','unconfirmed')""",(job["id"],))]
    return not inputs.filter(db,now,"event",events) and _valid(db,now,events)
