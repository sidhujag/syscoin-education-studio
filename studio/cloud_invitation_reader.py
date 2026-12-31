"""Owner Calendar display for verified guests. Independent of Meet and email authority."""
from datetime import datetime, timezone
from hashlib import sha256
import os
import re
import secrets
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import cloud_calendar, cloud_identity, org_invited, cloud_service_authority as authority, org_store
from . import cloud_calendar_tags as tags

_CHANGE_WINDOW=3600
SCOPE="https://www.googleapis.com/auth/calendar.events.readonly"
PROVIDER=re.compile(r"//iam\.googleapis\.com/projects/[1-9][0-9]{0,19}/locations/global/"
                    r"workloadIdentityPools/[a-z0-9-]{4,32}/providers/[a-z0-9-]{4,32}")
_OFFSET=re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?"
                   r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))")
ACCOUNT=re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z0-9-]{6,30}\.iam\.gserviceaccount\.com")
FIELDS=("kind,accessRole,timeZone,nextPageToken,items(id,status,summary,organizer/email,start/dateTime,"
        "end/dateTime,attendeesOmitted,attendees(email,responseStatus))")


# The Meet watch and hosted invitation reader have independent health receipts.
# Only the connector writes this one. A successful check never proves admission.
# A standalone worker can legitimately have an empty deployment identifier.
MEET_DISCONNECTED = "@studio-meet-disconnected"
MEET_STATE_SQL=f"""CASE WHEN deployment='{MEET_DISCONNECTED}' AND NOT ok THEN 'stopped'
                      WHEN seen<=clock_timestamp()-interval '60 seconds' THEN 'stale'
                      WHEN deployment!=%s THEN 'different build'
                      WHEN ok THEN 'checked' ELSE 'failed' END"""


class ReaderError(Exception):
    """Only a fixed category, never a raw Google error, reaches the portal."""


def configured(service, env):
    reader=env.get("CLOUD_CALENDAR_READER","").strip()
    provider=env.get("CLOUD_CALENDAR_PROVIDER","").strip()
    if reader or provider:
        return Reader(service, reader, provider)


def _session(reader, provider, *, supplier=None):
    from google.auth import identity_pool
    from google.auth.transport.requests import AuthorizedSession
    if not ACCOUNT.fullmatch(reader) or not PROVIDER.fullmatch(provider):
        raise ReaderError("identity")
    if supplier is None:
        # Only the original in-platform daemon uses a rotating token file.
        path=os.environ.get("VERCEL_OIDC_TOKEN_FILE","")
        if not os.path.isabs(path):
            raise ReaderError("identity")
        source={"credential_source":{"file":path,"format":{"type":"text"}}}
    else:
        source={"subject_token_supplier":supplier}
    credentials=identity_pool.Credentials(
        audience=provider, subject_token_type="urn:ietf:params:oauth:token-type:jwt",
        token_url="https://sts.googleapis.com/v1/token",
        **source,
        service_account_impersonation_url=(
            "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
            f"{reader}:generateAccessToken"), scopes=[SCOPE])
    session=AuthorizedSession(credentials,refresh_timeout=5,max_refresh_attempts=1)
    session.trust_env=False
    return session


def _stamp(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()


class _Events(list):
    # Leave events.list's timeZone parameter unset. Google renders the
    # timestamps in the calendar's zone, including its rules on each date.
    zone = None


def _zone(value):
    if not isinstance(value,str) or not re.fullmatch(
            r"UTC|GMT|[A-Z][A-Za-z_]+(?:/[A-Za-z0-9_+-]{1,32}){1,2}",value):
        return None
    try:
        # Validate the name only. The host's conversion rules may be stale.
        return ZoneInfo(value).key
    except (KeyError,ValueError,OSError):
        return None


def _local(event,zone):
    times=[event[part]["dateTime"] for part in ("start","end")]
    if any(not _OFFSET.fullmatch(t) or t.endswith("-00:00") for t in times):
        return None
    start,end=(datetime.fromisoformat(t).isoformat(timespec="seconds") for t in times)
    return dict(time_zone=zone,local_start=start,local_end=end)


def _roster(db,config=None,*,tag_actor=None):
    # Bind both the current person and the verified provider account. Changing
    # either invalidates an earlier observation, even if an address is reused.
    roster={actor:(email,sha256(f"{actor}\n{mailbox}".encode()).hexdigest())
            for actor,(email,mailbox) in org_invited.mailboxes(db).items()}
    from . import cloud_calendar_guests
    roster=cloud_calendar_guests.include(db,config,roster,metadata=True)
    # Mailbox and guest ambiguity still needs the complete roster. A tag
    # belongs to one exact actor, so a single-member cache read needs just that tag.
    return tags.include(db,config,roster,metadata=True,actor=tag_actor)


def _token(key,ident):
    return sha256(org_store.compact([key,ident]).encode()).hexdigest()


class _Matches(dict):
    # Only dictionary entries enter the JSON snapshot. Keep raw occurrence IDs
    # and evidence for guest removal in memory for this one comparison.
    def __init__(self,roster):
        super().__init__((key,[]) for _,key in roster.values())
        self.cancelled=set()
        self.guests={}


def _matches(events, owner, roster, now, *, track=False):
    found=_Matches(roster)
    zone=getattr(events,"zone",None)
    addresses={email:key for email,key in roster.values()}
    resolve=getattr(roster,"match",cloud_identity._email)
    for event in cloud_calendar.occurrences(events):
        ident=event["id"]
        organizer=event.get("organizer")
        owned=isinstance(organizer,dict) and cloud_identity._email(organizer.get("email"))==owner
        # Deleted occurrences can be ID-only. A contradictory organizer or
        # another row for this ID is not evidence of cancellation.
        if track and event.get("status")=="cancelled" and ("organizer" not in event or owned):
            found.cancelled.add(ident)
        if event.get("status")!="confirmed" or not owned:
            continue
        if event.get("attendeesOmitted"):
            raise ReaderError("limited")
        try:
            start=cloud_calendar._time(event["start"]["dateTime"])
            end=cloud_calendar._time(event["end"]["dateTime"])
        except (KeyError,ValueError,TypeError,OverflowError):
            continue  # Date-only events are not timed invitations.
        if start>=now+org_store.DAY or end<=max(start,now):
            continue
        guests=event.get("attendees",[])
        if not isinstance(guests,list) or any(not isinstance(g,dict) for g in guests):
            raise ReaderError("failed")
        emails=cloud_calendar.guests(guests,resolve)
        tagged=tags.recipients(event,owner,roster)
        if track and "" not in emails:
            # Declined and ambiguous guests are still listed.
            found.guests[ident]=(start,end,{addresses[a] for a in (*emails,*tagged) if a in addresses})
        accepted=[email for email,guest in emails.items() if guest and email in addresses]
        if not accepted and not tagged:
            continue
        email_title=org_invited.display_title(event.get("summary"),"Invitation") if accepted else ""
        local=_local(event,zone) if zone else None
        for recipient in (*accepted,*tagged):
            title="Google Meet" if recipient in tagged else email_title
            key=addresses[recipient]
            found[key].append([start,end,title])
            if track:
                # Cancelled occurrences can lose their attendee lists.
                token=_token(key,ident)
                found.setdefault("_watch",{}).setdefault(key,{})[token]=[start,end,title]
            # Keep existing triples readable during a rolling deployment.
            # Metadata is separate from counts and bound to the same mailbox.
            if local:
                found.setdefault("_local",{}).setdefault(key,{})[f"{start}/{end}"]=local.copy()
    return found


def _changes(events,previous,current,now):
    """Compare complete reads of one mailbox. Missing is weaker than cancelled."""
    ids={e["id"] for e in events}
    watched=previous.get("_watch",{})
    changes=previous.get("_changes",{})
    notify=set()
    # Restoring all six displayed events says nothing about an omitted
    # seventh. Keep only its original expiry, even across empty polls.
    limited={key:end for key,end in previous.get("_changes_limited",{}).items()
             if key in current and end>now}
    for key in watched.keys()|changes.keys():
        if key not in current:
            continue
        old=watched.get(key,{})
        prior=changes.get(key,{})
        active=current.get("_watch",{}).get(key,{})
        missing=(old.keys()|prior.keys())-active.keys()
        if not missing:
            continue
        seen=None
        # A newly occupied slot can be a reissue with an updated title.
        # A different meeting already sharing the slot is not a replacement.
        replacements={tuple(visit[:2]) for token,visit in active.items()
                      if token not in old or old[token][:2]!=visit[:2]}
        notices=[]
        for token in missing:
            item=prior.get(token)
            if item:
                observed=cloud_calendar._time(item["observed"])
                if now>=observed+_CHANGE_WINDOW:
                    continue
                start,end=(cloud_calendar._time(item[k]) for k in ("start","end"))
                title=item["title"]
            else:
                start,end,title=old[token]
                if end<=now:
                    continue
            if (start,end) in replacements:
                continue
            if seen is None:
                seen={_token(key,ident):ident for ident in ids}
            ident=seen.get(token)
            cancelled=ident in current.cancelled
            if ident is not None and not cancelled:
                # A present row outside the display filter is not a deletion.
                # Report only a missing guest on the same verified timed event.
                guests=current.guests.get(ident)
                if (not guests or guests[:2]!=(start,end) or key in guests[2]
                        or item and item["change"]=="cancelled"):
                    continue
            if not item or cancelled and item["change"]!="cancelled":
                observed=now
                item=dict(title=title,start=_stamp(start),end=_stamp(end),
                          change="cancelled" if cancelled else "no longer listed",observed=_stamp(now))
            notices.append((-observed,start,end,title,token,item))
        if notices:
            notices.sort()
            keep={token:item for *_,token,item in notices[:6]}
            current.setdefault("_changes",{})[key]=keep
            if len(notices)>6:
                newest_omitted=-notices[6][0]
                limited[key]=max(limited.get(key,0),newest_omitted+_CHANGE_WINDOW)
            if any(prior.get(token)!=item for token,item in keep.items()):
                notify.add(key)
    if limited:
        current["_changes_limited"]=limited
    return notify


class Reader:
    def __init__(self, service, reader, provider):
        self.config=service.config
        self.owner=cloud_identity._email(service.config.owner)
        self.reader,self.provider=reader,provider
        self.deployment=service.config.deployment
        self.pool=service.pool
        self.session=None
        self.binding=sha256(org_store.compact([service.config.deployment,self.owner,reader,provider]).encode()).hexdigest()

    def _fetch(self, now):
        from google.auth.exceptions import GoogleAuthError
        if not self.owner:
            raise ReaderError("identity")
        url="https://www.googleapis.com/calendar/v3/calendars/"+quote(self.owner,safe="")+"/events"
        fields=FIELDS
        if tags.enabled(self.config):
            fields=fields.replace("organizer/email",tags.FIELDS+"organizer(email,self),"
                                  "recurringEventId,originalStartTime/dateTime,hangoutLink")
        params=dict(singleEvents="true",showDeleted="true",timeMin=_stamp(now),timeMax=_stamp(now+org_store.DAY),
                    orderBy="startTime",maxResults=250,fields=fields)
        events=_Events()
        for _ in range(4):
            try:
                if self.session is None:
                    self.session=_session(self.reader,self.provider)
                r=self.session.get(url,params=params,timeout=5,allow_redirects=False)
            except GoogleAuthError:
                raise ReaderError("identity") from None
            if r.status_code!=200:
                raise ReaderError({401:"identity",403:"denied",404:"denied",429:"limited"}.get(r.status_code,"failed"))
            page=r.json()
            if not isinstance(page,dict) or page.get("kind")!="calendar#events":
                raise ReaderError("failed")
            if page.get("accessRole")!="reader":
                raise ReaderError("denied")
            items=page.get("items",[])
            if (not isinstance(items,list) or len(items)>250 or
                    any(not isinstance(e,dict) or not isinstance(e.get("id"),str) for e in items)):
                raise ReaderError("failed")
            zone=_zone(page.get("timeZone"))
            if "pageToken" not in params:
                events.zone=zone
            elif zone!=events.zone:
                events.zone=None
            events.extend(items)
            token=page.get("nextPageToken")
            if token is None:
                return events
            if not isinstance(token,str) or not token or token==params.get("pageToken"):
                break
            params["pageToken"]=token
        raise ReaderError("limited")

    def tick(self, service, *, valid=None):
        from psycopg.types.json import Jsonb
        swarm=service.swarm
        claim=secrets.token_hex(16)
        # Native shared authority and the raw claim use one short writer.
        with org_store.database(swarm.db_path,write=True) as db:
            if authority.shutdown(swarm):
                return
            roster=_roster(db,self.config)
            with self.pool.connection() as pg:
                # No database lock or open transaction during authentication
                # or calendar I/O. Only this claim can publish the result.
                # During a stopped rollout both workers can monitor. Do not
                # let an older deployment starve the new one's first check.
                pg.execute("""DELETE FROM studio_invitation_check
                    WHERE binding<>%s AND started<=clock_timestamp()-interval '90 seconds'""",(self.binding,))
                row=pg.execute("""INSERT INTO studio_invitation_check AS prev
                    (binding,claim,started,state,matches)
                    VALUES(%s,%s,clock_timestamp(),'waiting','{}')
                    ON CONFLICT(binding) DO UPDATE SET claim=excluded.claim,started=excluded.started
                    WHERE prev.started<=clock_timestamp()-interval '25 seconds'
                    RETURNING floor(extract(epoch FROM started))::bigint,
                        CASE WHEN state='checked' AND seen>clock_timestamp()-interval '90 seconds'
                             THEN matches ELSE '{}'::jsonb END""",(self.binding,claim)).fetchone()
        if not row:
            return
        now,previous=row
        try:
            events=self._fetch(now)
            matches=_matches(events,self.owner,roster,now,track=True)
            _changes(events,previous,matches,now)
            state="checked"
        except ReaderError as exc:
            state=exc.args[0] if exc.args and exc.args[0] in ("identity","denied","limited") else "failed"
            matches={}
        except Exception:
            state,matches="failed",{}
        with org_store.database(swarm.db_path,write=True) as db:
            if authority.shutdown(swarm):
                return
            if valid is not None:
                valid()
            current=_roster(db,self.config)
            if current!=roster:
                state,matches="limited",{}
            with self.pool.connection() as pg:
                pg.execute("""UPDATE studio_invitation_check SET state=%s,seen=started,matches=%s
                    WHERE binding=%s AND claim=%s
                    AND started>clock_timestamp()-interval '25 seconds'""",
                    (state,Jsonb(matches),self.binding,claim))

    def _read(self,now,mailbox=None,*,following=False):
        # One round trip. The aggregate Follow projection uses the same
        # connector health, but only current invitations display or hash it.
        with self.pool.connection() as pg:
            row=pg.execute(f"""SELECT floor(extract(epoch FROM seen))::bigint,state,
                CASE WHEN mailbox IS NULL THEN matches
                     WHEN matches ? mailbox THEN jsonb_build_object(mailbox,matches->mailbox,
                        '_local',jsonb_build_object(mailbox,coalesce(matches->'_local'->mailbox,'{{}}'::jsonb)),
                        '_changes',jsonb_build_object(mailbox,coalesce(matches->'_changes'->mailbox,'{{}}'::jsonb)),
                        '_changes_limited',jsonb_build_object(mailbox,coalesce(matches->'_changes_limited'->mailbox,'0'::jsonb)))
                     ELSE '{{}}'::jsonb END,
                CASE WHEN state='checked' AND (%s OR matches->mailbox->0 IS NOT NULL)
                  THEN (SELECT {MEET_STATE_SQL} FROM studio_calendar_check WHERE id=1) END
                FROM studio_invitation_check CROSS JOIN (VALUES (%s::text)) AS selected(mailbox)
                WHERE binding=%s""",
                (following,self.deployment,mailbox,self.binding)).fetchone()
        if not row or row[0] is None:
            return {"state":"waiting","seen":None},{}
        seen,state,matches,connector=row
        if not seen<=now<seen+90:
            state="stale"
        status={"state":state,"seen":seen}
        if mailbox or following:
            status["meet_connector"]=connector or "unknown"
        return status,matches if state=="checked" else {}

    def status(self,db,now):
        status,matches=self._read(now)
        if status["state"]=="checked":
            status["matched"]=sum(end>now for _,key in _roster(db,self.config).values()
                                  for _,end,_ in matches.get(key,()))
        return status

    def member(self,db,actor,now,*,following=False):
        account=_roster(db,self.config,tag_actor=actor).get(actor)
        if not account:
            return None
        return self._member(account,now,*self._read(now,account[1]),following=following)

    def changes(self,db,now):
        """One subscription read. Ignore poll times and data for former guests."""
        from .agent_store import digest
        status,matches=self._read(now,following=True)
        if status["state"]!="checked":
            return None
        roster=_roster(db,self.config)
        return digest({actor:self._member(account,now,status,matches,following=True)
                       for actor,account in roster.items()})

    @staticmethod
    def _member(account,now,status,matches,*,following=False):
        if status["state"]!="checked" or account[1] not in matches:
            return {"state":"unavailable"}
        rows=sorted(item for item in matches.get(account[1],()) if item[1]>now)
        local=matches.get("_local",{}).get(account[1],{})
        changes=[item for item in matches.get("_changes",{}).get(account[1],{}).values()
                 if now<cloud_calendar._time(item["observed"])+_CHANGE_WINDOW]
        # Both subscriptions fingerprint the whole authorized projection, without
        # changing the six-row display or including private event identifiers.
        more=dict(total=len(rows),truncated=True) if len(rows)>6 else {}
        if matches.get("_changes_limited",{}).get(account[1],0)>now:
            more["recent_changes_truncated"]=True
        if following and len(rows)>6:
            from .agent_store import digest
            more["remaining"]=digest([(start,end,title,local.get(f"{start}/{end}"))
                                      for start,end,title in rows[6:]])
        return dict(state="checked",**more,**({"recent_changes":sorted(changes,key=lambda c:c["start"])} if changes else {}),
                    **({"meet_connector":status.get("meet_connector","unknown")} if rows else {}),invitations=[
            dict(title=title,start=_stamp(start),end=_stamp(end),**local.get(f"{start}/{end}",{}))
            for start,end,title in rows[:6]])
