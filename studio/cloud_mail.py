"""Member inbox provisioning and notification checks on the hosted worker."""
import json
import re
import secrets
import time

from . import org_worker_mail
from . import cloud_resources as resources, org_inboxes as inbox, org_mail, org_mailbox, org_runtime, org_store as store


def verify_links(key, raw):
    """Validate a metadata-only owner export against one complete, read-only tenant listing."""
    from . import org_botsinbox, org_mail
    from .cloud import _unique
    if not isinstance(raw,str) or len(raw)>16384:
        raise ValueError("Choose a Studio reconnect file.")
    try:
        rows=json.loads(raw,object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("Invalid reconnect file.") from None
    if not isinstance(rows,list) or not 1<=len(rows)<=64:
        raise ValueError("Choose a list of inboxes.")
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"member_id","name","account_id","address"}:
            raise ValueError("Invalid inbox link.")
        org_mail._member(row["member_id"],row["name"],"reconnect")
        org_mail._id(row["account_id"])
        if not org_mail._address(row["address"]).endswith("@botsinbox.com"):
            raise ValueError("Choose a BotsInbox address.")
    if any(len({row[field].casefold() for row in rows})!=len(rows)
           for field in ("member_id","account_id","address")):
        raise ValueError("Repeated member or inbox.")
    accounts,_=org_botsinbox._inboxes(key)
    if any(accounts.get(r["account_id"])!=r["address"] for r in rows):
        raise ValueError("Could not verify every inbox.")
    return rows


def _link(db,provider,rows,now,continuous):
    # Do not renew permission for omitted inboxes on a subset reconnect.
    db.execute("""UPDATE org_accounts SET issue='Inbox not selected.', key_ref=''
        WHERE channel='email' AND provider=?""",(provider,))
    for row in rows:
        actor,ident,address=row["member_id"],row["account_id"],row["address"]
        if (store.member(db,actor)["name"]!=row["name"]
                or db.execute("SELECT 1 FROM org_mail_requests WHERE member_id=?",(actor,)).fetchone()
                or inbox.reconnecting(db,actor,"email",now)):
            raise store.Conflict("Member or pending inbox changed.")
        old=db.execute("""SELECT member_id,provider,account_id,handle FROM org_accounts
            WHERE channel='email' AND (member_id=? OR handle=? OR (provider=? AND account_id=?))""",
            (actor,address,provider,ident)).fetchall()
        if old:
            if [tuple(r) for r in old]!=[(actor,provider,ident,address)]:
                raise store.Conflict("Inbox already assigned.")
            # The provider reads an inclusive cursor. Skip the entire second of
            # reauthorization unless access to this exact inbox was uninterrupted.
            cutoff=0 if actor in continuous else now+1
            db.execute("""UPDATE org_accounts SET issue='',checked_at=?,next_at=max(?,cursor,?),
                          cursor=max(cursor,?),key_ref=provider WHERE member_id=? AND channel='email'""",
                       (now,now,cutoff,cutoff,actor))
        else:
            # No historical mail, creation request, or agent wake on reconnect.
            db.execute("""INSERT INTO org_accounts(
                    member_id,channel,provider,account_id,handle,key_ref,checked_at,cursor,next_at)
                    VALUES(?,'email',?,?,?,?,?,?,?)""",
                    (actor,provider,ident,address,provider,now,now+1,now+1))


def configure(path,provider,revision,enabled,now,*,links=None):
    """Each connection is granted either to the team or to one active member."""
    if not inbox.provider_name(provider):
        raise ValueError("Unknown inbox provider.")
    target=provider.partition(":")[2] or None
    with store.database(path,write=True) as db:
        if target and enabled:
            store.member(db,target)
            if links and [r["member_id"] for r in links]!=[target]:
                raise ValueError("Select only this member's inbox.")
        previous=db.execute("SELECT enabled FROM org_mail_pool WHERE provider=?",(provider,)).fetchone()
        was=previous[0] if previous else 0
        # Capture selected IDs before _link invalidates omitted ones. A key
        # renewal on a continuous grant must not discard undelivered messages.
        continuous={row[0] for row in db.execute("""SELECT member_id FROM org_accounts
            WHERE channel='email' AND provider=? AND key_ref!=''""",(provider,))} if was and links else set()
        mode=inbox.EXISTING_ONLY if links else int(enabled)
        db.execute("INSERT OR REPLACE INTO org_mail_pool VALUES(?,?,?,0)",(provider,revision,mode))
        if mode==1:
            db.execute("""UPDATE org_accounts SET key_ref=provider,cursor=max(cursor,?)
                          WHERE channel='email' AND provider=? AND (?=0 OR key_ref='')""",
                       (now+1,provider,was))
            if was!=1:
                # Reconcile unknown creation on its original client ID, without
                # extending mail access across a lapse in consent.
                db.execute("""UPDATE org_enrollment SET decided_at=? WHERE lower(plan)=?
                            AND NOT EXISTS(SELECT 1 FROM org_accounts WHERE member_id=org_enrollment.member_id
                             AND channel='email')""",(now+1,provider))
            db.execute("INSERT OR IGNORE INTO org_enrollment_policy VALUES(1)")
            # A new option reopens unresolved choices, but a possibly
            # submitted request must retain its original provider and ID.
            db.execute("""UPDATE org_enrollment SET decided_at=NULL,plan='' WHERE decided_at IS NOT NULL
                AND ?!=1 AND (? IS NULL OR member_id=?)
                AND lower(plan) NOT IN (SELECT provider FROM org_mail_pool WHERE enabled=1)
                AND member_id NOT IN (SELECT member_id FROM org_mail_requests)
                AND NOT EXISTS(SELECT 1 FROM org_accounts a WHERE a.member_id=org_enrollment.member_id
                    AND a.channel='email')""",(was,target,target))
            for row in list(inbox._email_states(db,actor=target)):
                if not row["linked"] and row["state"]=="unassigned":
                    inbox.enroll(db,now,row["id"])
        elif not db.execute("SELECT 1 FROM org_mail_pool WHERE enabled=1").fetchone():
            db.execute("DELETE FROM org_enrollment_policy")
        db.execute("""UPDATE org_accounts SET next_at=max(?,cursor),lease=NULL,deadline=0,
                   issue=? WHERE channel='email' AND provider=?""",
                   (now,"Verify the new connection." if enabled else "Provider disconnected.",provider))
        # Grant edits invalidate the old read and commit authority, but a POST
        # may already be in flight. Only its worker or expiry can release it.
        db.execute("""UPDATE org_mail_requests SET next_at=?,attempt='' WHERE provider=?
                      AND (attempt='' OR next_at<=?)""",(now,provider,now))
        if links:
            _link(db,provider,links,now,continuous)
            for row in links:
                org_mailbox.receipt(db,row["member_id"],now,address=row["address"])
        if mode!=1:
            _pause(db,provider,now,"That connection no longer permits new inboxes. I couldn’t verify a new address.")


def _key(service,provider,revision):
    if not inbox.provider_name(provider):
        raise ValueError("Unknown inbox provider.")
    with resources._database(service) as (db,cipher):
        row=resources._locked(db,provider)
        if row[1]!=revision or not (raw:=resources._open(cipher,row)):
            raise ValueError("The inbox connection changed.")
        return raw.decode("ascii")


_DUE="""SELECT m.id AS actor,m.name,p.provider,p.revision,x.client_id,x.name AS old_name,e.decided_at
           FROM org_enrollment e JOIN org_members m ON m.id=e.member_id
           JOIN org_mail_pool p ON lower(e.plan)=p.provider AND p.enabled=1
           LEFT JOIN org_mail_requests x ON x.member_id=e.member_id
           WHERE m.active AND p.retry_at<=? AND coalesce(x.next_at,0)<=?
           AND (instr(p.provider,':')=0 OR substr(p.provider,instr(p.provider,':')+1)=m.id)
           AND (x.member_id IS NULL OR x.provider=p.provider)
           AND NOT EXISTS(SELECT 1 FROM org_mail_requests other WHERE other.provider=p.provider
               AND other.attempt!='' AND other.next_at>?)
           AND NOT EXISTS(SELECT 1 FROM org_accounts a WHERE a.member_id=m.id AND a.channel='email')
           """
_ORDER=" ORDER BY x.member_id IS NULL,e.decided_at,m.id LIMIT 1"
_NEXT=_DUE+_ORDER
_INBOX=_DUE+" AND m.id=? AND p.provider=?"+_ORDER


def _enabled(db,swarm):
    return not org_runtime._shutdown(swarm) and org_runtime.api_authorized(db,swarm)


def _reserve(swarm,now,approval=None):
    with store.database(swarm.db_path,write=True) as db:
        ctl=store.settings(db)
        if approval is None:
            row=db.execute(_NEXT,(now,now,now)).fetchone() if _enabled(db,swarm) else None
        elif org_worker_mail.valid(db,swarm,now,approval):
            row=db.execute(_INBOX,(now,now,now,approval["actor"],approval["slot"])).fetchone()
        else:
            return None
        if not row:
            return None
        # Stable across a lost POST response and worker or key replacement.
        actor,provider=row["actor"],row["provider"]
        client=row["client_id"] or secrets.token_hex(16)
        name=row["old_name"] or row["name"]
        attempt=secrets.token_hex(16)
        db.execute("""INSERT INTO org_mail_requests VALUES(?,?,?,?,?,?)
                      ON CONFLICT(member_id) DO UPDATE SET attempt=excluded.attempt,next_at=excluded.next_at""",
                   (actor,provider,client,name,attempt,now+180))
        if inbox.provider_name(provider)=="botsinbox":
            # BotsInbox has no client-id retry. Only a brand-new request
            # gets one write permit. Legacy outstanding aliases might have
            # reached the provider already, so they can only be reconciled.
            db.execute("""CREATE TABLE IF NOT EXISTS org_mail_permits(
                     client_id TEXT PRIMARY KEY REFERENCES org_mail_requests(client_id) ON DELETE CASCADE)""")
            if not row["client_id"]:
                db.execute("INSERT INTO org_mail_permits VALUES(?)",(client,))
        return actor,provider,row["revision"],client,name,attempt,ctl["epoch"],row["decided_at"]


def _provision(service,now,clock,approval=None):
    path=service.swarm.db_path
    claim=_reserve(service.swarm,now,approval)
    if not claim:
        return
    actor,provider,revision,client,name,attempt,epoch,requested=claim
    adapter=inbox.provider_name(provider)

    def current(db):
        ctl=store.settings(db)
        allowed=(_enabled(db,service.swarm) if approval is None else
                 org_worker_mail.valid(db,service.swarm,int(clock()),approval))
        return (ctl["epoch"]==epoch and allowed
                and db.execute("""SELECT 1 FROM org_mail_requests r JOIN org_mail_pool p USING(provider)
                    JOIN org_members m ON m.id=r.member_id JOIN org_enrollment e USING(member_id)
                    WHERE r.member_id=? AND m.active AND r.attempt=? AND p.revision=? AND p.enabled=1
                      AND lower(e.plan)=r.provider AND r.next_at>?
                      AND NOT EXISTS(SELECT 1 FROM org_accounts WHERE member_id=m.id AND channel='email')""",
                    (actor,attempt,revision,int(clock()))).fetchone())

    def check():
        with store.database(path) as db:
            if not current(db):
                raise ValueError("Inbox permission changed.")

    def authorize_alias():
        # Spend the permit only after a complete listing and immediately
        # before dispatch. Keep it spent across timeouts, crashes, expired
        # leases and grant changes. Missing from a list does not prove a
        # previous write failed.
        with store.database(path,write=True) as db:
            if not current(db) or not db.execute(
                    "DELETE FROM org_mail_permits WHERE client_id=?",(client,)).rowcount:
                raise ValueError("Could not confirm the earlier inbox request.")

    full=False
    try:
        key=_key(service,provider,revision)
        check()
        options={"check":check}
        if adapter=="botsinbox":
            stem=re.sub("[^a-z0-9]","",name.lower())[:11] or "mail"
            options["local_part"]=stem+"-"+client[:20]
            options["before_write"]=authorize_alias
        # Both providers verify ownership and address before returning.
        result=inbox._PROVIDERS[adapter].provision(key,actor,name,client,**options)
    except org_mail.MailCapacity:
        full=True
        result=None
    except (ValueError, OSError, KeyError, TypeError):
        result=None
    with store.database(path,write=True) as db:
        if not current(db):
            # This attempt has returned. A new grant may verify the same
            # alias, but a late callback must never unlock its successor.
            released=db.execute("""UPDATE org_mail_requests SET attempt='',next_at=?
                WHERE member_id=? AND attempt=?""",(int(clock()),actor,attempt)).rowcount
            if released and full and adapter=="botsinbox":
                # A definite refusal under an old grant wrote nothing.
                db.execute("INSERT OR IGNORE INTO org_mail_permits VALUES(?)",(client,))
            return
        at=int(clock())
        # Recovery may confirm the original creation hours later. Start
        # the first poll at consent time so invitations in that gap survive.
        since=max(at-30*store.DAY,min(requested or now,at+1))
        # An independent approval never authorizes a backfill through a
        # previous operator's mailbox, even in the same wall-clock second.
        if approval is not None:
            since=max(since,approval["opened"]+1)
        if result and db.execute("""INSERT OR IGNORE INTO org_accounts(
                 member_id,channel,provider,account_id,handle,key_ref,checked_at,cursor,next_at)
                 VALUES(?,'email',?,?,?,?,?,?,?)""",
                 (actor,provider,result["account_id"],result["handle"],provider,at,since,max(at,since))).rowcount:
            db.execute("DELETE FROM org_mail_requests WHERE member_id=?",(actor,))
            if approval is not None:
                org_worker_mail.activated(db,approval)
            store.event(db,at,"studio","account","Email ready",peer=actor)
            org_mailbox.receipt(db,actor,at,address=result["handle"])
        elif full:
            # A confirmed refusal leaves existing mail checks available.
            # Do not try another identity or silently submit to another provider.
            db.execute("UPDATE org_mail_pool SET enabled=? WHERE provider=?",(inbox.EXISTING_ONLY,provider))
            db.execute("DELETE FROM org_mail_requests WHERE member_id=?",(actor,))
            _pause(db,provider,at,"That provider account is full. I need another connection or more capacity.",full=True)
        else:
            # A provider limit must not start a series of other account writes.
            db.execute("UPDATE org_mail_pool SET retry_at=? WHERE provider=?",(at+3600,provider))
            db.execute("UPDATE org_mail_requests SET attempt='',next_at=? WHERE member_id=?",(at+3600,actor))
            org_mailbox.receipt(db,actor,at,problem="I couldn’t verify that inbox yet. I’ll check again later.",waiting=True)


def _pause(db,provider,now,reason,*,full=False):
    for actor, in list(db.execute("""SELECT member_id FROM org_enrollment WHERE lower(plan)=?
               AND NOT EXISTS(SELECT 1 FROM org_accounts WHERE member_id=org_enrollment.member_id
                              AND channel='email')""",(provider,))):
        # Pausing the key does not lose a member's persisted choice. Keep
        # private follow-ups for requests which resume under a later grant.
        terminal=full and not db.execute("SELECT 1 FROM org_mail_requests WHERE member_id=?",(actor,)).fetchone()
        org_mailbox.receipt(db,actor,now,problem=reason,waiting=0 if terminal else org_mailbox.PAUSED)
        if terminal:
            db.execute("UPDATE org_enrollment SET plan='',decided_at=? WHERE member_id=?",(now,actor))


def pending(db,until):
    providers = [row[0] for row in db.execute("SELECT provider FROM org_mail_pool WHERE enabled")]
    if not providers:
        return False
    return bool(db.execute(_NEXT,(until,until,until)).fetchone() or
                inbox._automatic_read(db,until,store.compact(providers)))


def tick(service,clock=time.time):
    path=service.swarm.db_path
    now=int(clock())
    with store.database(path) as db:
        if not _enabled(db,service.swarm):
            approval=org_worker_mail.due(db,service.swarm,now,_INBOX)
            if not approval:
                return
        else:
            approval=None
            providers=dict(db.execute("SELECT provider,revision FROM org_mail_pool WHERE enabled"))
            if not providers:
                return
            pending=db.execute(_NEXT,(now,now,now)).fetchone()
    if approval is not None:
        if not approval["account"]:
            _provision(service,now,clock,approval)
        else:
            inbox.refresh(path,only=approval["actor"],clock=clock,
                providers={approval["slot"]:approval["revision"]},
                credentials=lambda p:_key(service,p,approval["revision"]),
                stopping=service.swarm.org_shutdown.is_set,
                authorized=lambda db:org_worker_mail.valid(db,service.swarm,int(clock()),approval))
        return
    if pending:
        _provision(service,now,clock)
    for _ in range(4):
        if service.swarm.org_shutdown.is_set() or not inbox.refresh(
                path,providers=providers,clock=clock,credentials=lambda p:_key(service,p,providers[p]),
                stopping=service.swarm.org_shutdown.is_set,authorized=lambda db:_enabled(db,service.swarm)):
            break
