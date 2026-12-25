"""Historical task-direction receipts and source checks. No central steering."""

import json

from . import org_sessions, org_store as store


def receipts(db, events):
    if not events or not org_sessions.policy(db):
        return {}
    return {r["event"]:dict(task=r["job"],status=r["state"]) for r in db.execute(
        """SELECT event,job,state FROM org_steers WHERE event IN (SELECT value FROM json_each(?))""",
        (store.compact(events),))}


def _valid(db, now, events):
    if not events or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_steer_sources'").fetchone():
        return True
    from . import org_guides, org_skills
    for guides,skills in db.execute("""SELECT guides,skills FROM org_steer_sources
            WHERE event IN (SELECT value FROM json_each(?))""",(store.compact(events),)):
        if not org_guides.current(db,json.loads(guides),now) or not all(
                org_skills.current(db,actor,out) for actor,out in json.loads(skills)):
            return False
    return True


def sources(db, now, job, inputs):
    events=[r[0] for r in db.execute("""SELECT event FROM org_steers WHERE job=?
        AND state IN ('sending','accepted','unconfirmed')""",(job["id"],))]
    return not inputs.filter(db,now,"event",events) and _valid(db,now,events)
