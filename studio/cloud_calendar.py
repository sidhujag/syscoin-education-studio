"""Read the owner's invitations without modifying Calendar or accepting on anyone's behalf."""
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import re
from urllib.parse import quote

from . import cloud_calendar_tags as tags, org_store


@dataclass(frozen=True)
class Invitation:
    actor: str
    room: str
    link: str
    start: int
    end: int
    address: str = field(repr=False)
    attempt: int = 0
    organizer: str = field(default="",repr=False,compare=False)
    # Set only by an authoritative Calendar poll for an already active visit.
    scheduled: int = field(default=0,compare=False)

    @property
    def ticket(self):
        # Keep existing first-attempt receipts valid across upgrades.
        suffix=f":{self.attempt}" if self.attempt else ""
        return sha256(f"{self.room}:{self.actor}{suffix}".encode()).hexdigest()

    @property
    def physical(self):
        # Use for occupancy, speech arbitration and stay-out instructions. The
        # invitation, including its own address and start, still grants entry.
        return sha256(self.link.encode()).hexdigest()

    @property
    def binding(self):
        # Never persist the Meet URL. Calendar edits alone cannot prolong a visit.
        return sha256(f"{self.start}\n{self.address}\n{self.link}".encode()).hexdigest()


def _time(value):
    result=datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Expected a timezone.")
    return int(result.timestamp())


def occurrences(events):
    """Resolve the complete snapshot before display, admission or a reply.

    A second row, even an ID-only cancellation, makes the occurrence ambiguous.
    """
    rows = {}
    for event in events:
        ident = event.get("id") if isinstance(event, dict) else None
        if isinstance(ident, str) and ident:
            rows[ident] = None if ident in rows else event
    return (event for event in rows.values() if event is not None)


def guests(attendees, resolve):
    """Keep all listed identities, granting a match only to one eligible entry."""
    listed = {}
    for person in attendees:
        address = person.get("email") if isinstance(person, dict) else None
        key = resolve(address) if isinstance(address, str) else ""
        eligible = key and key not in listed and not key.startswith("tag:") and (
            person.get("responseStatus") in ("accepted", "needsAction", "tentative"))
        listed[key] = person if eligible else None
    return listed


def invitations(events, owner, accounts, now, *, replies=None, following=None):
    """Admit confirmed occurrences only. Two simultaneous invitations require a choice."""
    if not accounts:
        return {}
    resolve=getattr(accounts,"match",str.casefold)
    by_address=None
    rows=tuple(occurrences(events))
    from . import org_attendance
    found={}
    ongoing={}
    eligible=[]
    for event in rows:
        ident=event["id"]
        organizer=event.get("organizer")
        if (event.get("status")!="confirmed" or event.get("attendeesOmitted")
                or not isinstance(organizer,dict) or not isinstance(organizer.get("email"),str)
                or not organizer["email"].isascii() or organizer["email"].casefold()!=owner.casefold()):
            continue
        link=event.get("hangoutLink","")
        if not isinstance(link,str) or not re.fullmatch(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}",link):
            continue
        try:
            start=_time(event["start"]["dateTime"])
            end=min(start+org_store.DAY,_time(event["end"]["dateTime"]))
        except (TypeError,ValueError,KeyError):
            continue
        if end<=start or (end<=now and not following) or (start>now and (replies is None or start>=now+org_store.DAY)):
            continue
        attendees=event.get("attendees",[])
        if not isinstance(attendees,(list,tuple)):
            continue
        listed = guests(attendees, resolve)
        room=sha256((owner.casefold()+"\n"+ident).encode()).hexdigest()
        aliases=tags.recipients(event,owner,accounts) if start<=now else ()
        # Small pages or dense guest lists are cheaper to scan directly.
        # Index only sparse selections from a larger occurrence snapshot.
        candidates=accounts.items()
        if len(rows)>4 and len(listed)+len(aliases)<len(accounts)//8:
            if by_address is None:
                by_address={}
                for order,(actor,email) in enumerate(accounts.items()):
                    by_address.setdefault(email.casefold(),[]).append((order,actor,email))
            matched={key for key,guest in listed.items() if guest}
            matched.update(alias.casefold() for alias in aliases)
            candidates=((actor,email) for _,actor,email in
                        sorted(row for key in matched for row in by_address.get(key,())))
        for actor,email in candidates:
            guest = listed.get(email.casefold())
            if email in aliases or guest:
                label=organizer.get("displayName")
                invite=Invitation(actor,room,link,start,end,email.casefold(),
                                  organizer=label if isinstance(label,str) else "")
                lease=(following or {}).get((actor,room))
                if (lease and invite.binding==lease["binding"] and end>=lease["scheduled"]
                        and start<=now<lease["ceiling"]):
                    # Never use a changed end date to admit a fresh visit.
                    ongoing[actor]=replace(invite, scheduled=lease["scheduled"],
                                            end=min(lease["ceiling"],now+org_attendance.FRESH))
                if end<=now:
                    continue
                if start<=now:
                    found.setdefault(invite.actor,set()).add(invite)
                # A signed guest proof is a Calendar identity, never a mailbox.
                if replies is not None and guest and "@" in email and guest["email"].isascii():
                    eligible.append((invite,event))
    current={a:next(iter(rows)) for a,rows in found.items() if len(rows)==1}
    for actor,invite in ongoing.items():
        # Do not use the continuation path to bypass a collision during the
        # original appointment. A running overrun, however, keeps its seat.
        if actor not in found or actor in current or now>=invite.scheduled:
            current[actor]=invite
    if replies is not None:
        from . import org_invited
        for invite,event in eligible:
            if invite.actor not in found or invite.actor in current:
                if target:=org_invited.target(invite,event,owner):
                    replies.append(target)
    return current


def _owners(db):
    owners={}
    for actor,email in db.execute("""SELECT a.member_id,a.handle FROM org_accounts a
            JOIN org_members m ON a.member_id=m.id
            WHERE m.active=1 AND a.channel='email' AND a.checked_at IS NOT NULL AND a.issue=''"""):
        if not re.fullmatch(r"[^@\s]+@[^@\s]+",email):
            continue
        key=email.casefold()
        owners[key]=None if key in owners else actor
    return owners


def contacts(db, *, config=None):
    """Only a Calendar read may add opaque inbox proofs to verified mailboxes."""
    owners=_owners(db)
    accounts={actor:email for email,actor in owners.items() if actor}
    if config is not None:
        from . import cloud_calendar_guests
        accounts=cloud_calendar_guests.include(db,config,accounts,owners=owners)
        return tags.include(db,config,accounts)
    return accounts


def approved(db, service, visits, *, exporting=False):
    """Recheck independent funding before publishing a poll or exporting a visit.

    A link leaving the API also requires a current hosted contact. At admission
    every connector verifies the contact again, even for a hosted member.
    """
    if not visits:
        return {}
    from . import org_arrival_mail, org_voice_access
    independent = org_arrival_mail.external(db,visits)
    recheck = visits.keys() if exporting else independent
    if not recheck:
        return visits
    current = contacts(db, config=service.config)
    return {actor: visit for actor, visit in visits.items()
            if (actor not in recheck or current.get(actor) == visit.address)
            and (actor not in independent or org_voice_access.funding(db, actor, service, meeting=True))}


def verify(db, actor, address, *, config=None):
    if not address or contacts(db,config=config).get(actor)!=address:
        raise org_store.Conflict("The invited address is no longer verified for this member.")


class Calendar:
    _hosted=False

    def __init__(self,owner,workspace,keyfile=None,*,reader=None,config=None,session=None):
        self.config=config
        if reader is not None:
            # Do not share the invitation worker's mutable HTTP session. Use
            # the same rotating identity and read-only scope for this watch.
            from . import cloud_invitation_reader
            if keyfile is not None or reader.owner.casefold()!=owner.casefold():
                raise ValueError("Calendar owner changed.")
            self.session=session if session is not None else cloud_invitation_reader._session(reader.reader,reader.provider)
            self._hosted=True
        else:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.service_account import Credentials
            scope="https://www.googleapis.com/auth/calendar.events.readonly"
            self.session=AuthorizedSession(Credentials.from_service_account_file(keyfile,scopes=[scope]))
        self.owner,self.workspace=owner,workspace

    def poll(self, now, *, replies=None, following=None):
        def stamp(t):
            return datetime.fromtimestamp(t,timezone.utc).isoformat()
        url="https://www.googleapis.com/calendar/v3/calendars/"+quote(self.owner,safe="")+"/events"
        aliases=tags.enabled(getattr(self,"config",None))
        detail="summary,recurringEventId,originalStartTime/dateTime," if replies is not None or aliases else ""
        organizer="email,displayName,self" if aliases else "email,displayName"
        if aliases:
            detail+=tags.FIELDS
        earliest=min([now-1800]+[r["scheduled"]-1 for r in (following or {}).values()])
        params=dict(singleEvents="true",timeMin=stamp(earliest),timeMax=stamp(now+1),
                    maxResults=100,fields=f"nextPageToken,items({detail}id,status,organizer({organizer}),start/dateTime,"
                    "end/dateTime,hangoutLink,attendeesOmitted,attendees(email,responseStatus))")
        if self._hosted:
            params["fields"]="kind,accessRole,"+params["fields"]
        if replies is not None:
            replies.clear()
            # Single expanded occurrences in time order. Future items must
            # neither enter a call nor crowd current invitations off the page.
            params.update(timeMax=stamp(now+org_store.DAY),orderBy="startTime",maxResults=101)
        r=self.session.get(url,params=params,timeout=6,allow_redirects=False)
        if r.status_code!=200:
            raise RuntimeError("Calendar read unavailable.")
        page=r.json()
        if self._hosted and (page.get("kind")!="calendar#events" or page.get("accessRole")!="reader"):
            raise RuntimeError("Read-only Calendar access unavailable.")
        items=page.get("items",[])
        if page.get("nextPageToken") or len(items)>100:
            # Without a timed future boundary the current set may be incomplete.
            # Never grant email authority from a partial snapshot.
            if replies is None or not items or not _later(items[-1],now):
                raise RuntimeError("Invitation list is ambiguous.")
            if page.get("nextPageToken"):
                replies=None
        with org_store.database(self.workspace) as db:
            accounts=contacts(db,config=getattr(self,"config",None))
        return invitations(items,self.owner,accounts,now,replies=replies,following=following)


def _later(event, now):
    try:
        return _time(event["start"]["dateTime"])>now
    except (TypeError,ValueError,KeyError):
        return False
