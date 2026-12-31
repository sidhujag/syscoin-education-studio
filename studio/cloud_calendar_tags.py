"""Owner-authored Meet invitations for consenting independent workers without an inbox.

A visible title suffix is a selector, never an email address or a grant. Keep
only the current signed seat's opaque binding in the existing Calendar paths.
"""
from datetime import datetime, timezone
import os
import re

from . import cloud_identity, org_peer_access, org_voice_access
from .agent_store import digest


# Request only structured Google provenance. No descriptions, notes or free-form links.
FIELDS = ("creator(email,self),eventType,privateCopy,guestsCanModify,locked,iCalUID,"
          "conferenceData(conferenceId,conferenceSolution/key/type),")
_TAG = re.compile(r"\[Studio:[^\W_]{1,16}-[a-f0-9]{20}\]")
_ID = re.compile(r"[0-9a-v]{5,1024}")


def enabled(config):
    return (os.getenv("STUDIO_CALENDAR_TAGS")=="1"
            and org_voice_access._offered(getattr(config,"deployment",""))
            and bool(cloud_identity._email(getattr(config,"owner",""))))


def _aliases(db, config, actor=None):
    if not enabled(config) or not org_peer_access.installed(db,"org_voice_grants"):
        return
    owner=cloud_identity._email(config.owner)
    route=org_voice_access._route()
    # An ambiguous, revoked or incomplete email proof must never silently
    # become a private-code invitation. Preserve email-only routing there.
    mail=("AND NOT EXISTS(SELECT 1 FROM org_email_invites i WHERE i.reference=a.reference)"
          if org_peer_access.installed(db,"org_email_invites") else "")
    for row in db.execute(f"""SELECT m.id,m.name,g.applicant,g.revision,g.seat FROM org_voice_grants g
        JOIN org_arrivals a ON a.id=g.applicant JOIN org_members m ON m.id=a.member
        WHERE g.seat!='' AND m.active=1 AND a.state='placed' AND a.sponsor='' AND (%s::text IS NULL OR m.id=%s)
        AND NOT EXISTS(SELECT 1 FROM org_accounts c WHERE c.member_id=m.id AND c.channel='email') {mail}""",
        (actor,actor)):
        pin=org_voice_access._grant(db,row["id"],config.deployment,route=route,meeting=True)
        if pin!=(row["applicant"],row["revision"]):
            continue
        # The seat binds the workspace batch, applicant, signer, reporting path
        # and operator route. Also rotate when consent or the display name changes.
        key=digest(["owner-meet-v1",owner,row["id"],row["name"],row["seat"],pin])
        word=re.search(r"[^\W_]{1,16}",row["name"])
        label=word[0] if word else "Agent"
        yield row["id"],f"[Studio:{label}-{key[:20]}]",key


def tag(db, config, actor):
    return next((label for _,label,_ in _aliases(db,config,actor)),None)


class _Roster(dict):
    def __init__(self, roster, owner):
        super().__init__(roster)
        self.owner=owner
        if hasattr(roster,"match"):
            self.match=roster.match
        self.tags={}


def include(db, config, roster, *, metadata=False, actor=None):
    result=None
    for member,label,key in _aliases(db,config,actor):
        if result is None:
            result=_Roster(roster,cloud_identity._email(config.owner))
        token="tag:"+key
        result.tags[label]=token
        result[member]=(token,key) if metadata else token
    return result if result is not None else roster


def _native(event):
    # Native Google UIDs use the series ID. A moved occurrence keeps its
    # original UTC slot in the occurrence ID. Imported or ambiguous copies fail closed.
    ident=event.get("id")
    base=event.get("recurringEventId",ident)
    if not isinstance(base,str) or not _ID.fullmatch(base) or event.get("iCalUID")!=base+"@google.com":
        return False
    if "recurringEventId" not in event:
        return "originalStartTime" not in event
    try:
        original=datetime.fromisoformat(event["originalStartTime"]["dateTime"])
        return original.tzinfo is not None and ident==base+original.astimezone(timezone.utc).strftime("_%Y%m%dT%H%M%SZ")
    except (KeyError,ValueError,TypeError,OverflowError):
        return False


def recipients(event, owner, roster):
    """Called for complete, confirmed, unambiguous timed occurrences only."""
    if not isinstance(roster,_Roster) or cloud_identity._email(owner)!=roster.owner:
        return ()
    title=event.get("summary")
    if not isinstance(title,str) or "[Studio:" not in title or not title.isprintable():
        return ()
    prefix,_,tail=title.partition("[Studio:")
    if prefix and (not prefix.endswith(" ") or not prefix[:-1] or prefix[:-1].rstrip()!=prefix[:-1]):
        return ()
    tags=("[Studio:"+tail).split(" ")
    if len(set(tags))!=len(tags) or not all(_TAG.fullmatch(t) for t in tags):
        return ()
    for person in ("creator","organizer"):
        row=event.get(person)
        if (not isinstance(row,dict) or row.get("self") is not True
                or cloud_identity._email(row.get("email"))!=roster.owner):
            return ()
    if (event.get("eventType")!="default" or not _native(event)
            or any(event.get(k,False) is not False for k in
                   ("guestsCanModify","privateCopy","locked","attendeesOmitted"))):
        return ()
    try:
        details=event["conferenceData"]
        if (details["conferenceSolution"]["key"]["type"]!="hangoutsMeet"
                or not re.fullmatch("[a-z]{3}-[a-z]{4}-[a-z]{3}",details["conferenceId"])
                or event["hangoutLink"]!="https://meet.google.com/"+details["conferenceId"]):
            return ()
    except (KeyError,TypeError):
        return ()
    return tuple(roster.tags[t] for t in tags if t in roster.tags)
