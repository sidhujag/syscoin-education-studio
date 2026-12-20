"""Read the owner's invitations without modifying Calendar or accepting on anyone's behalf."""
from dataclasses import dataclass, field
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

    @property
    def ticket(self):
        # Keep existing first-attempt receipts valid across upgrades.
        suffix=f":{self.attempt}" if self.attempt else ""
        return sha256(f"{self.room}:{self.actor}{suffix}".encode()).hexdigest()

    @property
    def physical(self):
        # Use only for duplicate prevention and stay-out instructions. The
        # invitation, including its own address and start, still grants entry.
        return sha256(self.link.encode()).hexdigest()

    @property
    def binding(self):
        # Never persist the Meet URL. Duration edits can only shorten a visit.
        return sha256(f"{self.start}\n{self.address}\n{self.link}".encode()).hexdigest()


def _time(value):
    result=datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Expected a timezone.")
    return int(result.timestamp())


def invitations(events, owner, accounts, now, *, replies=None):
    """Admit confirmed occurrences only. Two simultaneous invitations require a choice."""
    if not accounts:
        return {}
    resolve=getattr(accounts,"match",str.casefold)
    # Tags may only match authenticated owner titles, never a guest field.
    expected={address.casefold() for address in accounts.values() if not address.startswith("tag:")}
    found={}
    eligible,pending=[],[]
    seen,duplicate=set(),set()
    for event in events:
        if not isinstance(event,dict):
            continue
        ident=event.get("id")
        if isinstance(ident,str):
            if ident in seen:
                duplicate.add(ident)
            seen.add(ident)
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
            end=min(start+1800,_time(event["end"]["dateTime"]))
        except (TypeError,ValueError,KeyError):
            continue
        if (not isinstance(ident,str) or not ident or end<=max(start,now)
                or (start>now and (replies is None or start>=now+org_store.DAY))):
            continue
        attendees=event.get("attendees",[])
        if not isinstance(attendees,(list,tuple)):
            continue
        guests={}
        for attendee in attendees:
            if isinstance(attendee,dict) and isinstance(attendee.get("email"),str):
                address=resolve(attendee["email"])
                if address in expected:
                    guests.setdefault(address,[]).append(attendee)
        room=sha256((owner.casefold()+"\n"+ident).encode()).hexdigest()
        aliases=tags.recipients(event,owner,accounts) if start<=now else ()
        for actor,email in accounts.items():
            matches=guests.get(email.casefold(),())
            if email in aliases or len(matches)==1 and matches[0].get("responseStatus") in ("accepted","needsAction","tentative"):
                label=organizer.get("displayName")
                invite=Invitation(actor,room,link,start,end,email.casefold(),
                                  organizer=label if isinstance(label,str) else "")
                if start<=now:
                    pending.append((ident,invite))
                # A signed guest proof is a Calendar identity, never a mailbox.
                if replies is not None and "@" in email and matches[0]["email"].isascii():
                    eligible.append((invite,event))
    # A later row may cancel or replace this very occurrence. Resolve a
    # complete snapshot before admitting either verified guests or tagged ones.
    for ident,invite in pending:
        if ident not in duplicate:
            found.setdefault(invite.actor,set()).add(invite)
    current={a:next(iter(rows)) for a,rows in found.items() if len(rows)==1}
    if replies is not None:
        from . import org_invited
        for invite,event in eligible:
            if event["id"] not in duplicate and (invite.actor not in found or invite.actor in current):
                if target:=org_invited.target(invite,event,owner):
                    replies.append(target)
    return current


def _owners(db):
    owners={}
    for actor,email in db.execute("""SELECT a.member_id,a.handle FROM org_accounts a
            JOIN org_members m ON a.member_id=m.id
            WHERE m.active AND a.channel='email' AND a.checked_at IS NOT NULL AND a.issue=''"""):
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

    def poll(self, now, *, replies=None):
        def stamp(t):
            return datetime.fromtimestamp(t,timezone.utc).isoformat()
        url="https://www.googleapis.com/calendar/v3/calendars/"+quote(self.owner,safe="")+"/events"
        aliases=tags.enabled(getattr(self,"config",None))
        detail="summary,recurringEventId,originalStartTime/dateTime," if replies is not None or aliases else ""
        organizer="email,displayName,self" if aliases else "email,displayName"
        if aliases:
            detail+=tags.FIELDS
        params=dict(singleEvents="true",timeMin=stamp(now-1800),timeMax=stamp(now+1),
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
        return invitations(items,self.owner,accounts,now,replies=replies)


def _later(event, now):
    try:
        return _time(event["start"]["dateTime"])>now
    except (TypeError,ValueError,KeyError):
        return False
