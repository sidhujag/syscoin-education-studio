"""Shared onboarding health and placement-bound reply contacts."""

from . import org_roster, org_readers


_STATES={"checked","unavailable","unconfigured","unknown","waiting","identity","denied","limited",
         "stale","different build","failed","stopped","connecting","busy","transport","participant",
         "audio","calendar","connected","off","changed"}


def _health(value):
    return value if isinstance(value,str) and value in _STATES else "unavailable"


def service_status(service,db,now):
    """Read both health receipts even without a matching invite. No invitation payloads."""
    from .cloud_invitation_reader import MEET_STATE_SQL
    reader=service.calendar_reader
    with service.pool.connection() as pg:
        seen,state,meet=pg.execute(f"""SELECT floor(extract(epoch FROM i.seen))::bigint,i.state,
            (SELECT {MEET_STATE_SQL} FROM studio_calendar_check WHERE id=1)
            FROM (SELECT 1) AS request LEFT JOIN studio_invitation_check i ON i.binding=%s""",
            (service.config.deployment,reader.binding if reader else None)).fetchone()
    if not reader:
        state="unavailable"
    elif seen is None:
        state="waiting"
    elif not seen<=now<seen+90:
        state="stale"
    return {"calendar":_health(state),"meet":_health(meet or "unknown")}


def _installed(db):
    return db.table_exists("org_arrivals")


def _placement(db,member):
    if _installed(db):
        return db.execute("""SELECT max(id) FROM org_arrivals WHERE member=%s AND state='placed'
                           HAVING count(*)=1""",(member,)).fetchone()


def reply_contact(db,who,incoming):
    """A placed colleague can answer a coordinator handoff, without a new standing contact."""
    if who["rank"]=="coordinator" or org_readers.reading(who):
        return False
    if not any(m.get("kind")=="handoff" and m.get("sender")==org_roster.coordinator(db)
               and m.get("body") and not m.get("held_event") for m in incoming):
        return False
    return bool(_placement(db,who["id"]))
