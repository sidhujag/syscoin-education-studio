"""Member inbox provisioning and notification checks on the hosted worker."""
import re
import secrets
import time

from . import cloud_resources as resources, org_inboxes as inbox, org_store as store


def configure(path,provider,revision,enabled,now):
    """The owner grants access once per provider. Each member chooses an inbox."""
    with store.database(path,write=True) as db:
        db.execute("INSERT OR REPLACE INTO org_mail_pool VALUES(?,?,?,0)",(provider,revision,enabled))
        if enabled:
            db.execute("INSERT OR IGNORE INTO org_enrollment_policy VALUES(1)")
            # A new option reopens unresolved choices, but a possibly
            # submitted request must retain its original provider and ID.
            db.execute("""UPDATE org_enrollment SET decided_at=NULL,plan='' WHERE decided_at IS NOT NULL
                AND lower(plan) NOT IN (SELECT provider FROM org_mail_pool WHERE enabled)
                AND member_id NOT IN (SELECT member_id FROM org_mail_requests)
                AND NOT EXISTS(SELECT 1 FROM org_accounts a WHERE a.member_id=org_enrollment.member_id
                    AND a.channel='email')""")
            for row in list(inbox._email_states(db)):
                if not row["linked"] and row["state"]=="unassigned":
                    inbox.enroll(db,now,row["id"])
        elif not db.execute("SELECT 1 FROM org_mail_pool WHERE enabled").fetchone():
            db.execute("DELETE FROM org_enrollment_policy")
        db.execute("""UPDATE org_accounts SET next_at=?,lease=NULL,deadline=0,
                   issue=? WHERE channel='email' AND provider=?""",
                   (now,"Verify the new connection." if enabled else "Provider disconnected.",provider))
        db.execute("UPDATE org_mail_requests SET next_at=?,attempt='' WHERE provider=?",(now,provider))


def _key(service,provider,revision):
    if provider not in resources.MAIL:
        raise ValueError("Unknown inbox provider.")
    with resources._database(service) as (db,cipher):
        row=resources._locked(db,provider)
        if row[1]!=revision or not (raw:=resources._open(cipher,row)):
            raise ValueError("The inbox connection changed.")
        return raw.decode("ascii")


_NEXT="""SELECT m.id AS actor,m.name,p.provider,p.revision,x.client_id,x.name AS old_name,e.decided_at
           FROM org_enrollment e JOIN org_members m ON m.id=e.member_id
           JOIN org_mail_pool p ON lower(e.plan)=p.provider AND p.enabled
           LEFT JOIN org_mail_requests x ON x.member_id=e.member_id
           WHERE m.active AND p.retry_at<=? AND coalesce(x.next_at,0)<=?
           AND NOT EXISTS(SELECT 1 FROM org_accounts a WHERE a.member_id=m.id AND a.channel='email')
           ORDER BY e.decided_at,m.id LIMIT 1"""


def _reserve(path,now):
    with store.database(path,write=True) as db:
        ctl=store.settings(db)
        row=db.execute(_NEXT,(now,now)).fetchone()
        if not ctl["enabled"] or not row:
            return None
        # Stable across a lost POST response and worker or key replacement.
        actor,provider=row["actor"],row["provider"]
        client=row["client_id"] or secrets.token_hex(16)
        name=row["old_name"] or row["name"]
        attempt=secrets.token_hex(16)
        db.execute("INSERT OR REPLACE INTO org_mail_requests VALUES(?,?,?,?,?,?)",
                   (actor,provider,client,name,attempt,now+180))
        return actor,provider,row["revision"],client,name,attempt,ctl["epoch"],row["decided_at"]


def _provision(service,now,clock):
    path=service.swarm.db_path
    claim=_reserve(path,now)
    if not claim:
        return
    actor,provider,revision,client,name,attempt,epoch,requested=claim

    def current(db):
        ctl=store.settings(db)
        return (ctl["enabled"] and ctl["epoch"]==epoch and not service.swarm.org_shutdown.is_set()
                and db.execute("""SELECT 1 FROM org_mail_requests r JOIN org_mail_pool p USING(provider)
                    JOIN org_members m ON m.id=r.member_id JOIN org_enrollment e USING(member_id)
                    WHERE r.member_id=? AND m.active AND r.attempt=? AND p.revision=? AND p.enabled
                      AND lower(e.plan)=r.provider AND r.next_at>?
                      AND NOT EXISTS(SELECT 1 FROM org_accounts WHERE member_id=m.id AND channel='email')""",
                    (actor,attempt,revision,int(clock()))).fetchone())

    try:
        key=_key(service,provider,revision)
        with store.database(path) as db:
            if not current(db):
                return
        options={}
        if provider=="botsinbox":
            stem=re.sub("[^a-z0-9]","",name.lower())[:11] or "mail"
            options["local_part"]=stem+"-"+client[:20]
        # Both providers verify ownership and address before returning.
        result=inbox._PROVIDERS[provider].provision(key,actor,name,client,**options)
    except (ValueError, OSError, KeyError, TypeError):
        result=None
    with store.database(path,write=True) as db:
        if not current(db):
            return
        at=int(clock())
        # Recovery may confirm the original creation hours later. Start
        # the first poll at consent time so invitations in that gap survive.
        since=max(at-30*store.DAY,min(requested or now,at))
        if result and db.execute("""INSERT OR IGNORE INTO org_accounts(
                 member_id,channel,provider,account_id,handle,key_ref,checked_at,cursor,next_at)
                 VALUES(?,'email',?,?,?,?,?,?,?)""",
                 (actor,provider,result["account_id"],result["handle"],provider,at,since,at)).rowcount:
            db.execute("DELETE FROM org_mail_requests WHERE member_id=?",(actor,))
            store.event(db,at,"studio","account","Email ready",peer=actor)
        else:
            # A provider limit must not start a series of other account writes.
            db.execute("UPDATE org_mail_pool SET retry_at=? WHERE provider=?",(at+3600,provider))
            db.execute("UPDATE org_mail_requests SET attempt='',next_at=? WHERE member_id=?",(at+3600,actor))


def tick(service,clock=time.time):
    path=service.swarm.db_path
    now=int(clock())
    with store.database(path) as db:
        if not store.settings(db)["enabled"] or service.swarm.org_shutdown.is_set():
            return
        providers=dict(db.execute("SELECT provider,revision FROM org_mail_pool WHERE enabled"))
        if not providers:
            return
        pending=db.execute(_NEXT,(now,now)).fetchone()
    if pending:
        _provision(service,now,clock)
    for _ in range(4):
        if service.swarm.org_shutdown.is_set() or not inbox.refresh(
                path,providers=providers,clock=clock,credentials=lambda p:_key(service,p,providers[p])):
            break
