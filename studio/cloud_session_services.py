"""Retained managed-session grant source pins.

No dispatcher or central service admission. Existing historical result
visibility still depends on exact current source grants.
"""
import json

from . import org_grants, org_requests as requests, org_store as store


def _pin(db,job):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_session_services'").fetchone():
        return db.execute("SELECT * FROM org_session_services WHERE job=?",(job["id"],)).fetchone()


def inventory(db,job,now):
    saved=_pin(db,job)
    if not saved or requests.role(store.member(db,job["actor"],active=False))!=saved["role"]:
        return []
    offers=json.loads(saved["offers"])
    opted=org_grants.managed(db)
    return [s for s in requests.discover(db,job["actor"],now)
            if s["action"] in org_grants.MANAGED_SERVICES and s["grant_id"] in opted
            and offers.get(s["target"])==[s["grant_id"],s["revision"]]]


def current(db,job,now):
    """Recheck only the grants this task has seen, including discovered signatures."""
    if not _pin(db,job):
        return True
    used={r[0] for r in db.execute("""SELECT DISTINCT item.value FROM org_session_service_calls c,
            json_each(c.grants) item WHERE c.job=?""",(job["id"],))}
    return not used or used.issubset(s["grant_id"] for s in inventory(db,job,now))
