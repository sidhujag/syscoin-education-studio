"""One scoped public-account operation per worker pass. Never redispatch an uncertain write."""
import re
import time

from . import org_public as ledger, org_public_media as media, org_social as social, org_runtime, org_store as store


TIMEOUT=150
INTERVAL=6*3600
ACCOUNT={"provider","revision","action"}
SAVE={"value","member_id","handle","account_id","subreddit","purpose","custodian","writable","approved","fee"}


def _vault(service,provider,revision,data):
    """Use the same transaction and sealing contract as the rest of Resources, with no reveal route."""
    from . import cloud_resources as resources
    slot="project:"+provider
    value=b""
    if data:
        token=data["value"]
        if (not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,4096}",token)
                or token.startswith(("ssh-","sk-","sr_","ghp_")) or token in store.compact(
                    {k:v for k,v in data.items() if k!="value"})):
            raise ValueError("Supply a user-context OAuth access token for this project only.")
        value=token.encode("ascii")
    with resources._database(service) as (db,cipher):
        if data and revision==0:
            db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                       VALUES(%s,0,0,%s,%s) ON CONFLICT DO NOTHING""",
                       (slot,*resources._seal(cipher,slot,0,0,b"")))
        row=resources._locked(db,slot)
        if row[1]!=revision:
            raise store.Conflict("Refresh the project connection.")
        resources._open(cipher,row)
        now=int(time.time())
        sealed=resources._seal(cipher,slot,revision+1,now,value)
        db.execute("""UPDATE studio_resources SET revision=revision+1,updated_at=%s,nonce=%s,sealed=%s
                      WHERE slot=%s""",(now,*sealed,slot))
        with store.database(service.swarm.db_path,write=True) as org:
            ledger.configure(org,now,provider,revision+1,data)


def _key(service,a):
    from . import cloud_resources as resources
    with resources._database(service) as (db,cipher):
        row=resources._locked(db,"project:"+a["provider"])
        if row[1]!=a["revision"] or not (value:=resources._open(cipher,row)):
            raise store.Conflict("Project connection changed.")
        return value.decode("ascii")


def edit(service,data):
    """Fresh owner route. Saving a connection does not authorize a provider operation."""
    op=data.get("action")
    keys=set(data)
    path=service.swarm.db_path
    if (op=="save" and keys==ACCOUNT|SAVE) or (op=="remove" and keys==ACCOUNT):
        if data["provider"] not in ledger.PROVIDERS:
            raise ValueError("Choose X or Reddit.")
        revision=store.integer(data["revision"],0,2**53-1,"connection revision")
        _vault(service,data["provider"],revision,data if op=="save" else None)
    elif op=="questions" and keys=={"action","provider","page"}:
        with store.database(path) as db:
            if not ledger.installed(db) or data["provider"] not in ledger.PROVIDERS:
                raise ValueError("Select a project account.")
            return ledger.questions(db,provider=data["provider"],
                                    page=store.integer(data["page"],1,2**40,"question page"))
    elif op in ("media_export","media_file","media_confirm","media_withdraw"):
        with store.database(path,write=True) as db:
            now=int(time.time())
            packet=media.owner(db,now,data,_authorized(db,service.swarm))
            return packet if packet else ledger.view(db,now)
    elif op in ("reconcile","cancel") and keys=={"action","post_id","digest","approved","remote"}:
        with store.database(path,write=True) as db:
            if not ledger.installed(db) or data["approved"] is not True or not isinstance(data["digest"],str):
                raise ValueError("Confirm the exact post.")
            p=db.execute("SELECT * FROM org_public_posts WHERE id=? AND digest=?",
                (store.integer(data["post_id"],1,2**53-1,"post"),data["digest"])).fetchone()
            if not p:
                raise store.Conflict("Refresh the reviewed draft.")
            if op=="reconcile" and p["state"]=="unknown" and not p["candidate"]:
                a=ledger.account(db,p["provider"])
                if a["account_id"]!=p["account_id"] or a["state"]!="ready":
                    raise ValueError("Reconnect the same account before verifying a post.")
                if a["subreddit"].lower()!=p["subreddit"]:
                    raise ValueError("Reconnect the original subreddit before verifying this post.")
                social.permalink(a,data["remote"])
                if ledger.reserved(db,a["provider"],data["remote"]):
                    raise ValueError("That public post already belongs to a receipt.")
                db.execute("UPDATE org_public_posts SET candidate=?,next_at=? WHERE id=?",
                           (data["remote"],int(time.time()),p["id"]))
            elif op=="cancel" and p["state"] in ("review","queued","checking") and not media.get(db,p["id"]):
                db.execute("UPDATE org_public_posts SET state='declined' WHERE id=?",(p["id"],))
            else:
                raise store.Conflict("This post already changed.")
    elif op in ("confirm","draft_answer","verify_answer"):
        with store.database(path,write=True) as db:
            if not ledger.installed(db):
                raise ValueError("No linked public cases.")
            now=int(time.time())
            ledger.human(db,now,data)
            return ledger.view(db,now,focus=data["case_id"])
    else:
        raise ValueError("Check the project account action.")
    with store.database(path) as db:
        return ledger.view(db,int(time.time()))


def _alert(db,now,a,title,note):
    store.event(db,now,"studio","public",title,note,peer=a["member_id"],
                notify=bool(ledger._actor(db,a["member_id"])))


def _recover(db,now):
    from . import org_grants
    for op in list(db.execute("""SELECT * FROM org_public_attempts WHERE ended IS NULL AND started<=?""",
                              (now-TIMEOUT,))):
        org_grants.finish(db,now,op["claim"],"unknown",receipt="lease-expired")
        db.execute("UPDATE org_public_attempts SET status='unknown',ended=? WHERE id=?",(now,op["id"]))
        if op["operation"]=="write":
            db.execute("""UPDATE org_public_posts SET state=CASE state WHEN 'sending' THEN 'unknown' ELSE 'held' END,
                issue='Interrupted. Verify the native account before further action.'
                WHERE id=? AND state IN ('checking','sending')""",(op["job"],))
        elif op["operation"]=="reconcile":
            db.execute("UPDATE org_public_posts SET candidate='',next_at=NULL WHERE id=?",(op["job"],))


def _candidate(db,a,now):
    uid=(a["provider"],a["account_id"])
    if a["state"]=="pending":
        return ("verify",None) if a["next_at"]<=now else (None,None)
    if db.execute("""SELECT 1 FROM org_public_posts WHERE provider=? AND account_id=?
            AND state IN ('review','queued','handoff') AND created<=? LIMIT 1""",(*uid,now-store.DAY)).fetchone():
        return "expired",None
    if media.installed(db):
        handoff=db.execute("""SELECT p.* FROM org_public_posts p JOIN org_public_media m ON m.post=p.id
            WHERE provider=? AND account_id=? AND state IN ('review','handoff') LIMIT 1""",uid).fetchone()
        if handoff and not ledger.bound(db,now,a,handoff):
            return "hold",handoff
    queue=db.execute("""SELECT * FROM org_public_posts WHERE provider=? AND account_id=?
        AND state IN ('queued','review') ORDER BY state='queued' DESC,id LIMIT 1""",uid).fetchone()
    if queue and queue["state"]=="review":
        # The reviewer no longer sees invalid copy. Release the pending slot
        # locally so the operator can submit a new draft without a paid read.
        if ledger.stale(db,queue):
            return "hold",queue
    elif queue:
        if not ledger.bound(db,now,a,queue):
            return "hold",queue
        if media.slot(db,now,queue):
            return "write",queue
    return _read_candidate(db,a,now)


def _read_candidate(db,a,now):
    uid=(a["provider"],a["account_id"])
    post=db.execute("""SELECT * FROM org_public_posts WHERE provider=? AND account_id=? AND subreddit=? AND next_at<=?
        AND (state='sent' OR (state='unknown' AND candidate!=''))
        ORDER BY state='unknown' DESC,next_at LIMIT 1""",(*uid,a["subreddit"].lower(),now)).fetchone()
    if post:
        return ("reconcile" if post["state"]=="unknown" else "sample"),post
    if a["next_at"]>now:
        return None,None
    if a["provider"]=="reddit":
        post=db.execute("""SELECT * FROM org_public_posts WHERE provider=? AND account_id=?
            AND state='sent' AND sent>? AND subreddit=? ORDER BY last_poll,id DESC LIMIT 1""",
            (*uid,now-30*store.DAY,a["subreddit"].lower())).fetchone()
        return ("poll",post) if post else (None,None)
    return "poll",None


def _pending(db,now):
    """Read-only selection. Repeat under the writer before spending a grant."""
    rows=list(db.execute("""SELECT * FROM org_public_accounts a WHERE state IN ('ready','pending')
        AND retry_at<=? AND NOT EXISTS(SELECT 1 FROM org_public_attempts t
        WHERE t.provider=a.provider AND t.ended IS NULL) ORDER BY next_at""",(now,)))
    for a in rows:
        op,p=_candidate(db,a,now)
        if not op:
            continue
        if op in ("expired","hold"):
            yield a,p,op,None,None
            continue
        action=("correct" if p["prior"] else "publish") if op=="write" else "social_read"
        g=ledger.grant(db,now,a,action)
        if op=="write" and not g:
            # A full daily write allowance must not block separately funded reads.
            op,p=_read_candidate(db,a,now)
            action="social_read"
            g=op and ledger.grant(db,now,a,action)
        if g:
            yield a,p,op,action,g


def _authorized(db,swarm):
    return not org_runtime._shutdown(swarm) and org_runtime.api_authorized(db,swarm)


def due(db,swarm,now):
    if not ledger.installed(db) or org_runtime._shutdown(swarm):
        return False
    # Interrupted attempts need a terminal hold even if the owner pressed Stop.
    if db.execute("SELECT 1 FROM org_public_attempts WHERE ended IS NULL AND started<=? LIMIT 1",
                  (now-TIMEOUT,)).fetchone():
        return True
    return _authorized(db,swarm) and next(_pending(db,now),None) is not None


def _reserve(db,swarm,now):
    from . import org_grants
    _recover(db,now)
    if not _authorized(db,swarm):
        return
    ctl=store.settings(db)
    for a,p,op,action,g in _pending(db,now):
        if op=="expired":
            db.execute("""UPDATE org_public_posts SET state='held',issue='Review window expired.'
                WHERE provider=? AND account_id=? AND state IN ('review','queued','handoff') AND created<=?""",
                (a["provider"],a["account_id"],now-store.DAY))
            continue
        if op=="hold":
            issue=ledger.CHANGED if ledger.stale(db,p) else "Check the review, grant, budget, operator and evidence."
            db.execute("UPDATE org_public_posts SET state='held',issue=? WHERE id=?",(issue,p["id"]))
            continue
        evidence=ledger.digest([ledger.target(a),a["revision"],op,p["id"] if p else 0,
                                 p["candidate"] if p else "",now]) if op!="write" else p["digest"]
        claim=org_grants.claim(db,now,a["member_id"],action,ledger.target(a),evidence,
            max_micros=a["fee"],evidence=evidence,grant_id=g["id"])
        if not claim:
            continue
        key=db.execute("""INSERT INTO org_public_attempts(provider,account_id,revision,job,operation,claim,
             epoch,started,status,fee) VALUES(?,?,?,?,?,?,?,?,'checking',?)""",
             (a["provider"],a["account_id"],a["revision"],p["id"] if p else None,op,claim,
              ctl["epoch"],now,a["fee"])).lastrowid
        if op=="write":
            db.execute("UPDATE org_public_posts SET state='checking' WHERE id=?",(p["id"],))
        elif p and op!="poll":
            db.execute("UPDATE org_public_posts SET next_at=NULL WHERE id=?",(p["id"],))
        else:
            db.execute("UPDATE org_public_accounts SET next_at=? WHERE provider=?",(now+INTERVAL,a["provider"]))
        return a,p,op,key,claim


def _current(db,swarm,a,p,op,key,claim,now):
    from . import org_grants
    ctl=store.settings(db)
    active=ledger.account(db,a["provider"])
    return (_authorized(db,swarm) and active and active["revision"]==a["revision"] and
        db.execute("""SELECT 1 FROM org_public_attempts WHERE id=? AND ended IS NULL AND epoch=?
                     AND started>?""",(key,ctl["epoch"],now-TIMEOUT)).fetchone() and
        ledger._actor(db,a["member_id"]) and org_grants.current(db,now,claim) and
        (op!="write" or ledger.bound(db,now,active,p,claimed=True) and
         db.execute("SELECT 1 FROM org_public_posts WHERE id=? AND state='checking'",(p["id"],)).fetchone()))


def _finish(db,swarm,now,job,outcome,value,spent,issue,retry_after):
    from . import org_grants
    a,p,op,key,claim=job
    if not db.execute("SELECT 1 FROM org_public_attempts WHERE id=? AND ended IS NULL",(key,)).fetchone():
        return
    ident=value if op=="write" and outcome=="succeeded" else ""
    if ident and ledger.reserved(db,a["provider"],ident):
        ident,outcome,issue="","unknown","Post ID already recorded. Check the native account."
    current=op!="write" and _current(db,swarm,*job,now)
    if outcome=="succeeded" and not current and not ident:
        outcome="failed"
        issue="Account or permission changed."
    receipt=ident or ledger.digest([op,key,outcome])
    org_grants.finish(db,now,claim,outcome,spent_micros=spent,receipt=receipt)
    db.execute("UPDATE org_public_attempts SET status=?,ended=?,receipt=? WHERE id=?",
               (outcome,now,receipt,key))
    same=ledger.account(db,a["provider"])["revision"]==a["revision"]
    if same and issue.startswith("Identity"):
        db.execute("UPDATE org_public_accounts SET state='blocked',issue=? WHERE provider=?",(issue,a["provider"]))
    if same and retry_after:
        db.execute("UPDATE org_public_accounts SET retry_at=? WHERE provider=?",(now+retry_after,a["provider"]))
    if op=="write":
        if ident:
            url=social.permalink(a,ident)
            db.execute("""UPDATE org_public_posts SET state='sent',remote=?,url=?,sent=?,next_at=?,issue=''
                          WHERE id=?""",(ident,url,now,now+INTERVAL,p["id"]))
            _alert(db,now,a,"Provider accepted public post",f"Post #{p['id']} · {url}. Public counters pending.")
        else:
            state="unknown" if outcome=="unknown" else "rejected" if issue.startswith("Provider refused") else "held"
            db.execute("""UPDATE org_public_posts SET state=?,issue=? WHERE id=?
                AND state IN ('checking','sending')""",(state,issue,p["id"]))
            _alert(db,now,a,"Check public post",f"Post #{p['id']}. {issue}")
        return
    if op=="reconcile":
        db.execute("UPDATE org_public_posts SET candidate='' WHERE id=?",(p["id"],))
    if not same:
        return
    if outcome!="succeeded":
        if p:
            db.execute("UPDATE org_public_posts SET issue=? WHERE id=?",(issue,p["id"]))
        if issue.startswith("Identity") or op in ("verify","poll"):
            db.execute("""UPDATE org_public_accounts SET issue=?,state=CASE WHEN ? THEN 'blocked' ELSE state END
                         WHERE provider=?""",(issue,issue.startswith("Identity"),a["provider"]))
        return
    if op in ("verify","poll"):
        count=ledger.collect(db,a,value,now) if op=="poll" else 0
        if op=="poll" and p:
            db.execute("UPDATE org_public_posts SET last_poll=? WHERE id=?",(now,p["id"]))
        db.execute("""UPDATE org_public_accounts SET state='ready',checked=?,issue='',next_at=?,
            cursor=CASE WHEN ? THEN ? ELSE cursor END WHERE provider=?""",
            (now,now+INTERVAL if op=="poll" else now,op=="poll",now,a["provider"]))
        if op=="verify":
            _alert(db,now,a,"Project identity verified","Public actions still require a corresponding grant.")
        if count:
            _alert(db,now,a,"Public support",f"{count} new public questions were routed to Community.")
        return
    ident=p["candidate"] if op=="reconcile" else p["remote"]
    if op=="reconcile":
        original=db.execute("""SELECT id,claim,fee FROM org_public_attempts WHERE job=? AND operation='write'
            AND provider=? AND account_id=? AND status='unknown'""",(p["id"],a["provider"],a["account_id"])).fetchone()
        if not original:
            raise store.Conflict("Review the missing original grant before accepting a receipt.")
        # Delivery is now known. A content lookup does not independently establish the bill.
        org_grants.finish(db,now,original["claim"],"succeeded",
                          spent_micros=None if original["fee"] else 0,receipt=ident)
        db.execute("UPDATE org_public_attempts SET status='succeeded',receipt=? WHERE id=?",
                   (ident,original["id"]))
        db.execute("""UPDATE org_public_posts SET state='sent',remote=?,url=?,sent=?,issue=''
                      WHERE id=?""",(ident,social.permalink(a,ident),now,p["id"]))
        _alert(db,now,a,"Public post reconciled",f"Post #{p['id']} matched the reviewed copy.")
    db.execute("INSERT INTO org_public_samples VALUES(?,?,?)",(p["id"],now,store.compact(value)))
    db.execute("UPDATE org_public_posts SET issue='',next_at=? WHERE id=?",
               (now+store.DAY if not db.execute("SELECT 1 FROM org_public_samples WHERE post=? AND at<?",
                                                (p["id"],now)).fetchone() else None,p["id"]))


def tick(service,clock=time.time):
    """One bounded operation. No credentials are accessed before the grant is reserved."""
    swarm=service.swarm
    path=swarm.db_path
    with store.database(path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with store.database(path,write=True) as db:
        job=_reserve(db,swarm,int(clock()))
        if not job:
            return bool(db.total_changes)
    a,p,op,key,claim=job
    def guard():
        with store.database(path) as db:
            if not _current(db,swarm,*job,int(clock())):
                raise store.Conflict("Connection changed.")
    sending=False
    spent=retry=0
    value=None
    issue=""
    try:
        guard()
        token=_key(service,a)
        guard()
        spent=None if a["fee"] else 0
        identity=social.identity(a["provider"],token)
        if (identity["account_id"]!=a["account_id"] or identity["handle"].casefold()!=a["handle"].casefold()):
            issue="Identity mismatch. Check the project connection."
            raise store.Conflict(issue)
        guard()
        if a["provider"]=="reddit" and op in ("verify","write","poll"):
            social.community(a,token)
            guard()
        if op=="write":
            with store.database(path,write=True) as db:
                if not _current(db,swarm,*job,int(clock())):
                    raise store.Conflict("Permission changed.")
                db.execute("UPDATE org_public_attempts SET status='sending' WHERE id=?",(key,))
                db.execute("UPDATE org_public_posts SET state='sending' WHERE id=?",(p["id"],))
            sending=True
            value=social.submit(a,token,p["title"],p["text"])
        elif op=="poll":
            if a["provider"]=="reddit":
                value=social.discussion(a,token,p["remote"],max(p["last_poll"],a["connected"]))
            else:
                value=social.addressed(a["provider"],token,identity,a["cursor"],guard)["items"]
        elif op!="verify":
            value=social.observe(a,token,p["candidate"] or p["remote"],p["title"],p["text"])
        outcome="succeeded"
    except Exception as error:
        if isinstance(error,social.SocialError) and error.status in (401,403):
            issue="Identity authorization denied. Reconnect the project after checking access."
        refused=isinstance(error,social.SocialError) and error.status in (400,401,403,404,422,429)
        retry=error.retry_after if isinstance(error,social.SocialError) else 0
        outcome="unknown" if sending and not refused else "failed"
        issue=issue or ("Provider refused the operation." if refused else
                        "Unconfirmed submission. Inspect the native account. No automatic retry." if sending else
                        "Could not verify this operation. Check the connection, permissions and evidence.")
    with store.database(path,write=True) as db:
        _finish(db,swarm,int(clock()),job,outcome,value,spent,issue,retry)
    return True
