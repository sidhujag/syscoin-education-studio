"""Shared onboarding health."""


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
