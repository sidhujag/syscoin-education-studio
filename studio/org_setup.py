"""On-demand onboarding facts for the current reporting line, independent of staffing decisions."""

from . import org_roster
import re

from . import cloud_calendar, org_access, org_inboxes, org_readers, org_requests


_PAGE=8
_QUERY=re.compile(r"@setup(?::(after:)?([a-zA-Z0-9_.-]{1,128}))?")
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
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_arrivals'").fetchone()


def _placement(db,member):
    if _installed(db):
        return db.execute("""SELECT max(id) FROM org_arrivals WHERE member=? AND state='placed'
                           HAVING count(*)=1""",(member,)).fetchone()


def reply_contact(db,who,incoming):
    """A placed colleague can answer a coordinator handoff, without a new standing contact."""
    if who["rank"]=="coordinator" or org_readers.reading(who):
        return False
    if not any(m.get("kind")=="handoff" and m.get("sender")==org_roster.coordinator(db)
               and m.get("body") and not m.get("held_event") for m in incoming):
        return False
    return bool(_placement(db,who["id"]))


def recipients(db,who,context,inputs,now):
    """Only the private message dispatch uses this. Never grant room invites or portable access."""
    if not inputs or not org_access.private(context):
        return set()
    if who["rank"]!="coordinator":
        if (any(p["id"]==org_roster.coordinator(db) and p.get("relation")=="reply only" for p in context.get("contacts",()))
                and reply_contact(db,who,context.get("messages",()))):
            return {org_roster.coordinator(db)}
        return set()
    return {key for actor,_,_,placed in inputs.setup_views if actor==who["id"]
            for key,receipt in placed if (row:=_placement(db,key)) and row[0]==receipt}


def _page(db,actor,after,member):
    # An older workspace still has a useful directory. Only an accepted placement
    # supplies consent to new direct messages outside the usual contact list.
    placed=("""SELECT member,max(id) AS receipt,placed,sponsor='' AS external FROM org_arrivals
               WHERE state='placed' GROUP BY member HAVING count(*)=1""" if _installed(db)
            else "SELECT '' AS member,NULL AS receipt,NULL AS placed,0 AS external WHERE 0")
    cursor=db.execute(f"""WITH RECURSIVE branch(id,rank) AS (
            SELECT id,rank FROM org_members WHERE id=? AND active
            UNION SELECT m.id,m.rank FROM org_members m JOIN branch b ON m.parent_id=b.id
              WHERE b.rank!='staff' AND m.active)
        SELECT m.id,m.name,m.role,m.parent_id AS manager,p.receipt,p.external
        FROM branch JOIN org_members m USING(id) LEFT JOIN ({placed}) p ON p.member=m.id
        WHERE NOT EXISTS(SELECT 1 FROM org_reading r WHERE r.member_id=m.id)
          AND (? IS NULL OR m.id=?)
        ORDER BY coalesce(nullif(p.placed,0),m.created_at) DESC,p.receipt DESC,m.id""",
        (actor,None if after else member,member))
    if after and not any(row["id"]==member for row in cursor):
        return []
    return cursor.fetchmany(_PAGE+1)


def _projection(db,actor,query,now,status):
    rows=_page(db,actor,*_QUERY.fullmatch(query).groups())
    placed=[]
    people=[]
    if not rows:
        return {"error":"No current member in this view."},placed
    verified=cloud_calendar.contacts(db)
    for row in rows[:_PAGE]:
        key=row["id"]
        item={field:row[field] for field in ("id","name","role","manager")}
        account=org_inboxes._email_state(db,key)
        item["inbox"]=("verified" if key in verified else
                       "needs verification" if account["linked"] else account["state"])
        if not account["linked"] and (options:=org_inboxes.options(db,key)):
            pending=db.execute("SELECT provider FROM org_mail_requests WHERE member_id=?",(key,)).fetchone()
            if not pending or pending[0] in options.values():
                item["inbox_for"]="self" if key==actor else key
        if row["external"]:
            item["text_only"]=True
        if row["receipt"] and actor==org_roster.coordinator(db) and key!=actor:
            placed.append((key,row["receipt"]))
            item["message_to"]=key
        people.append(item)
    result={"members":people,"scope":"Verified addresses support invitation matching. No invitation or attendance is implied."}
    if placed:
        result["scope"]+=" Each message_to is also a private contact for this turn."
    if len(rows)>_PAGE:
        result["next"]="@setup:after:"+people[-1]["id"]
    if status:
        states=status(db,now) or {}
        result["connections"]={k:_health(states.get(k)) for k in ("calendar","meet")}
    return result,placed


def lookup(db,who,query,now,context,inputs):
    if inputs is None or context is None or not org_access.private(context):
        return {}
    if not _QUERY.fullmatch(query):
        return {"error":"Use @setup or @setup:<member-id>."}
    actor=who["id"]
    result,placed=_projection(db,actor,query,now,inputs.setup_status)
    inputs.setup_views.append((actor,query,org_requests._key(result),placed))
    return result


def current(db,now,inputs):
    for actor,query,digest,placed in inputs.setup_views:
        latest,contacts=_projection(db,actor,query,now,inputs.setup_status)
        if org_requests._key(latest)!=digest or contacts!=placed:
            return False
    return True
