"""Local decision and evidence ledger for disclosed, custodian-authorized project accounts.

The caller owns the transaction. No token, incoming message or provider response belongs here.
"""
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
import unicodedata

from . import (org_cases as cases, org_public_media as media, org_public_support as support,
               org_reference_sources as origins,
               org_social as social, org_store as store)


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_public_accounts(
        provider TEXT PRIMARY KEY, revision INTEGER NOT NULL, account_id TEXT NOT NULL,
        handle TEXT NOT NULL, subreddit TEXT NOT NULL, member_id TEXT NOT NULL REFERENCES org_members(id),
        custodian TEXT NOT NULL, purpose TEXT NOT NULL, writable INTEGER NOT NULL, fee INTEGER NOT NULL,
        state TEXT NOT NULL, connected INTEGER NOT NULL, checked INTEGER, next_at INTEGER NOT NULL,
        cursor INTEGER NOT NULL, retry_at INTEGER NOT NULL DEFAULT 0, issue TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS org_public_posts(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account_id TEXT NOT NULL, revision INTEGER NOT NULL,
        subreddit TEXT NOT NULL DEFAULT '', author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id),
        stage TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
        copy TEXT NOT NULL, prior INTEGER REFERENCES org_public_posts(id), digest TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL, created INTEGER NOT NULL, reviewed INTEGER, grant_id INTEGER NOT NULL,
        grant_revision INTEGER NOT NULL, remote TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
        sent INTEGER, next_at INTEGER, last_poll INTEGER NOT NULL DEFAULT 0, candidate TEXT NOT NULL DEFAULT '', issue TEXT NOT NULL DEFAULT '')""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_public_remote ON org_public_posts(provider,remote)
        WHERE remote!=''""",
    """CREATE TABLE IF NOT EXISTS org_public_attempts(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account_id TEXT NOT NULL, revision INTEGER NOT NULL,
        job INTEGER REFERENCES org_public_posts(id), operation TEXT NOT NULL, claim INTEGER NOT NULL UNIQUE,
        epoch INTEGER NOT NULL, started INTEGER NOT NULL, status TEXT NOT NULL, ended INTEGER,
        fee INTEGER NOT NULL, receipt TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS org_public_samples(
        post INTEGER NOT NULL REFERENCES org_public_posts(id), at INTEGER NOT NULL, counters TEXT NOT NULL,
        PRIMARY KEY(post,at))""",
    """CREATE TABLE IF NOT EXISTS org_public_questions(
        provider TEXT NOT NULL, account_id TEXT NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL,
        case_id INTEGER NOT NULL UNIQUE REFERENCES org_cases(id), topic TEXT NOT NULL,
        confirmed INTEGER, evidence TEXT NOT NULL DEFAULT '', PRIMARY KEY(provider,account_id,source))""",
    support.REOPEN,
)
STAGES = {"guide":"Guide", "proposal":"Proposal", "testnet":"Testnet", "release":"Release"}
ACTIONS = ("", "draft", "correct", "approve", "decline")
PROVIDERS = ("x","reddit")
DAY = store.DAY
CHANGED = "Reviewed evidence changed. Prepare a new draft."


def digest(parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_public_accounts'").fetchone() is not None


def _native(db,provider,remote):
    return bool(db.execute("""SELECT 1 FROM org_public_posts WHERE provider=?
        AND (remote=? OR (state='unknown' AND candidate=?))""",(provider,remote,remote)).fetchone())


def publication(db,source):
    """X uses the same ID type for posts and replies. A Reddit comment is never a self-post."""
    return source.startswith("x:") and installed(db) and _native(db,"x",source[2:])


def reserved(db,provider,remote):
    return _native(db,provider,remote) or (provider=="x" and bool(db.execute(
        "SELECT 1 FROM org_case_sources WHERE source=?",("x:"+remote,)).fetchone()))


def account(db,provider):
    if installed(db):
        return db.execute("SELECT * FROM org_public_accounts WHERE provider=?", (provider,)).fetchone()


def target(a):
    return a["provider"]+":"+a["account_id"]


def _actor(db,actor):
    return db.execute("SELECT * FROM org_members WHERE id=? AND "+cases.LEADS,(actor,)).fetchone()


def configure(db,now,provider,revision,data):
    """Only after an explicit owner grant. Verification requires a separate metered read."""
    for stmt in SCHEMA:
        db.execute(stmt)
    previous = account(db,provider)
    if previous and revision!=previous["revision"]+1:
        raise store.Conflict("Refresh the project account.")
    if provider not in PROVIDERS:
        raise ValueError("Choose X or Reddit.")
    if data is None:
        if not previous:
            raise ValueError("Choose an existing project connection.")
        db.execute("""UPDATE org_public_accounts SET state='disconnected',revision=?,writable=0,
            checked=NULL,issue='' WHERE provider=?""",(revision,provider))
    else:
        social.channel(provider,data["account_id"],data["handle"],data["subreddit"])
        if (not isinstance(data["member_id"],str) or data["approved"] is not True or type(data["writable"]) is not bool
                or data["purpose"] not in ("education","support") or not _actor(db,data["member_id"])
                or data["member_id"]=="coordinator"):
            raise ValueError("Confirm the project scope, active operator and human authorization.")
        custodian = store.clean(data["custodian"],80,"human custodian")
        if "@" in custodian or not any(c.isalpha() for c in custodian):
            raise ValueError("Name the human custodian without contact details.")
        # One explicit ceiling for the entire bounded operation including identity.
        fee = store.integer(data["fee"], 385000 if provider=="x" else 0, 100000000, "per-operation ceiling in USD micros")
        retry=previous["retry_at"] if previous and previous["account_id"]==data["account_id"] else 0
        db.execute("""INSERT OR REPLACE INTO org_public_accounts(provider,revision,account_id,handle,
            subreddit,member_id,custodian,purpose,writable,fee,state,connected,next_at,cursor,retry_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?)""",
            (provider,revision,data["account_id"],data["handle"],data["subreddit"],data["member_id"],
             custodian,data["purpose"],data["writable"],fee,now,now,now,retry))
    db.execute("""UPDATE org_public_posts SET state='held',issue='Connection changed. Review a new draft.'
        WHERE provider=? AND state IN ('review','queued','checking','handoff')""",(provider,))
    # Keep the uncertain write. A queued lookup cannot follow a changed destination.
    if data is not None:
        db.execute("""UPDATE org_public_posts SET candidate='',next_at=NULL WHERE provider=?
            AND state='unknown' AND (account_id!=? OR subreddit!=?)""",
            (provider,data["account_id"],data["subreddit"].lower()))


def _permission(db,now,a,action):
    """An already received sample needs current authority, not a second paid slot."""
    from . import org_grants
    if a["state"] not in ("pending","ready") or not _actor(db,a["member_id"]):
        return None
    if action!="social_read" and (not a["writable"] or a["state"]!="ready"):
        return None
    g=org_grants.find(db,now,a["member_id"],action,target(a))
    if g and g["max_micros"]>=a["fee"]:
        return g


def grant(db,now,a,action,*,check_daily=True):
    from . import org_grants
    if g:=_permission(db,now,a,action):
        if "limit_micros" in g:
            spent,held,used=org_grants._usage(db,now,g["id"])
            if spent+held+a["fee"]>g["limit_micros"] or (check_daily and used>=g["day_limit"]):
                return None
        return g


def _eligible(db,who,context):
    return (installed(db) and not any(k in context for k in
        ("huddle","group_request","simulation","voice_request","voice_followup","reading_project"))
        and _actor(db,who["id"]))


def stale(db,post):
    return bool(origins.hidden(db,"public",post))


def hold_changed(db,post):
    """Keep a stale review off the queue even if a change interrupted the reviewer's turn."""
    if stale(db,post):
        db.execute("UPDATE org_public_posts SET state='held',issue=? WHERE id=? AND state='review'",
                   (CHANGED,post["id"]))
        return True
    return False


def _status(db,row):
    """Hide invalidated drafts even while the worker is stopped. Keep delivery receipts intact."""
    item=dict(row)
    if item["state"] in ("review","queued","checking","handoff","held") and stale(db,row):
        item.update(state="held",issue=CHANGED)
        if "text" in item:
            item.update(title="",text="")
    return item


def _reserved_sample(db,now,a,job):
    from . import org_grants
    # A cooldown can interrupt preflight after the last available read
    # was reserved. The continuation still has to pass the worker checks.
    row=db.execute("""SELECT claim FROM org_public_attempts
        WHERE job=? AND operation='sample' AND ended IS NULL AND status='waiting'
        AND provider=? AND revision=? AND account_id=? AND epoch=?""",
        (job,a["provider"],a["revision"],a["account_id"],store.settings(db)["epoch"])).fetchone()
    return bool(row and _actor(db,a["member_id"]) and org_grants.current(db,now,row["claim"]))


def _measurement(db,now,item):
    """Separate provider acceptance from the two planned public observations."""
    if item["state"]!="sent":
        return
    count,empty=db.execute("""SELECT count(*),count(*) FILTER (WHERE counters='{}')
        FROM org_public_samples WHERE post=?""",(item["id"],)).fetchone()
    due=item["next_at"]
    if count>=2:
        state="missing" if empty else "complete"
        note="Both reads finished." if empty else "Both observations recorded."
    elif due is None:
        reading=db.execute("""SELECT 1 FROM org_public_attempts
            WHERE job=? AND operation='sample' AND ended IS NULL""",(item["id"],)).fetchone()
        state="reading" if reading else "missing"
        note="Checking the published post." if reading else "Observation missing. No more reads scheduled."
    else:
        a=account(db,item["provider"])
        if (not a or a["account_id"]!=item["account_id"] or a["subreddit"].lower()!=item["subreddit"]
                or a["state"]!="ready"):
            state="blocked"
            note="Observation missing. Check the original project account."
        elif not grant(db,now,a,"social_read") and not _reserved_sample(db,now,a,item["id"]):
            state="blocked"
            note="Observation missing. Check read permission and remaining budget."
        else:
            due=max(due,a["retry_at"])
            state="retry" if item["issue"] else "scheduled"
            sample="Follow-up" if count else "First"
            note=(sample+" observation missing. A read-only retry is scheduled." if state=="retry"
                  else sample+" observation pending.")
    if empty:
        note+=" At least one verified read returned no counters."
    item["measurement"]=dict(state=state,recorded=count-empty,missing=max(0,2-count+empty),next_at=due,note=note)


def offer(db,who,context,schema,now):
    if not _eligible(db,who,context):
        return ""
    actor=who["id"]
    summaries=[dict(provider=a["provider"],days=30,**outcomes(db,now,a)) for a in db.execute("""
        SELECT a.* FROM org_public_accounts a JOIN org_members m ON m.id=a.member_id
        WHERE a.state='ready' AND (a.member_id=? OR m.parent_id=? OR ?='coordinator')""",(actor,actor,actor))]
    if summaries:
        context["public_outcomes"]=summaries
    available=[]
    for a in db.execute("SELECT * FROM org_public_accounts WHERE member_id=? AND state='ready'",(actor,)):
        actions=[name for name in ("publish","correct") if grant(db,now,a,name)]
        if actions and who["parent_id"]:
            available.append({**{k:a[k] for k in ("provider","revision","handle","purpose","subreddit")},
                              "permissions":actions})
    reviews=[dict(r) for r in db.execute("""SELECT p.id,p.revision,p.digest,p.title,p.text,p.source,p.stage,p.author,
        p.provider,p.prior,p.account_id,a.handle,a.subreddit,a.purpose,a.fee AS max_micros
        FROM org_public_posts p JOIN org_public_accounts a USING(provider,revision,account_id)
        WHERE p.state='review' AND reviewer=? ORDER BY p.id LIMIT 4""",(actor,)) if not stale(db,r)]
    for r in list(reviews):
        if media.get(db,r["id"]):
            p=db.execute("SELECT * FROM org_public_posts WHERE id=?",(r["id"],)).fetchone()
            proof=authorization(db,now,account(db,p["provider"]),p)
            if proof is None:
                reviews.remove(r)
            else:
                r["media"]=proof["media"]
    recent=[_status(db,r) for r in db.execute("""SELECT id,revision,provider,state,url,prior,issue,stage,
            account_id,subreddit,next_at,
            (SELECT counters FROM org_public_samples WHERE post=p.id ORDER BY at DESC LIMIT 1) AS observed
        FROM org_public_posts p WHERE author=? OR reviewer=? OR ?='coordinator' ORDER BY id DESC LIMIT 6""",
        (actor,actor,actor))]
    if recent:
        for item in recent:
            _measurement(db,now,item)
            for key in ("revision","account_id","subreddit","next_at"):
                del item[key]
        context["public_results"]=recent
    guidance=support.offer(db,who,context,schema,now)
    if not available and not reviews:
        return guidance
    context["project_accounts"]=available
    for review in reviews:
        del review["revision"]
        _publication(db,now,review["stage"],review["source"],review=review)
    context["post_reviews"]=reviews
    actions=list(ACTIONS)
    revisions=media.choices(db,now,actor) if available else []
    if revisions:
        context["media_revisions"]=revisions
        actions.extend(["media_draft","media_correct"])
        guidance+="""
For an illustrated lesson use media_draft (post_id 0) or media_correct (prior post_id) with one
media_revisions track digest and its exact stage and source. Never substitute a text post for media.
Only the human custodian can post media. An attested post is a human report, unverified by Studio."""
    fields={k:{"type":"string"} for k in ("provider","stage","source","copy","digest")}
    fields.update(action={"type":"string","enum":actions},post_id={"type":"integer"})
    schema["properties"]["public_post"]={"type":"object","properties":fields,"required":list(fields),
                                            "additionalProperties":False}
    schema["required"].append("public_post")
    return guidance+"""
For public_post, leave action and all strings empty and post_id zero unless useful. Use draft for a new
educational post or correct with the prior public post_id. Choose one project_accounts provider and
stage guide, proposal, testnet or release. Include a public Syscoin documentation or GitHub source.
Use concise, original copy, no links in copy, ads, names, private details or testimonials. A release
requires its exact official tag in Studio's current GitHub readings. A tag alone does not
establish deployment. Use read=upstream to find recent tags. Cite only the exact version,
without deployment claims. Check release_reading for published_at and checked_at UTC seconds.
Decline an unsupported claim. Studio supplies disclosure, source and any correction link.
Only the independent reviewer may approve or decline an exact post_reviews id using post_id and digest.
The 30-day outcomes show accepted posts, custodian-attested answers, repeated question text and
operation ceilings in USD micros. Actual billing and adoption may be unknown.
Text approval queues real publication under the standing grant. A media approval only prepares a
manual handoff. Check the exact captions, language, license and sources. Never report it as delivered.
Verify rights, source, stage, public
scope and accuracy first. Decline if uncertain. Never report publication without an external receipt."""


def _check_version(source,body):
    """One release reference cannot verify other versions or a rollout."""
    if "/releases/tag/" not in source.casefold():
        return
    tag=source.rsplit("/",1)[-1]
    version=re.search(r"(\d+(?:[.-]\d+){1,4})$",tag)
    stated=re.findall(r"\b(?:v|versi[oó]n\s+)(\d+(?:[.-]\d+){1,4})\b",body,re.I)
    if stated and (not version or any(number!=version[1] for number in stated)):
        raise ValueError("Cite only the version shown by this release tag.")
    if re.search(r"\b(?:is|was|has been|now)\s+(?:deployed|live on mainnet)\b",body,re.I):
        raise ValueError("A published release cannot verify a deployment.")


def _copy(stage,value):
    body=store.clean(value,800,"public copy")
    if (any(unicodedata.category(c).startswith("C") for c in body)
            or re.search(r"[@$]|(?:https?|www)[.:]|\w\.[a-z]{2,}\b|\b(?:u/|r/|buy|invest|sponsored|affiliate|airdrop|giveaway|wallet address|financial advice)\b", body,re.I)
            or stage!="release" and re.search(r"\b(?:shipped|released|live on mainnet|deployed|launched|available now)\b",body,re.I)):
        raise ValueError("Use educational copy without promotions, mentions, links or unsupported release claims.")
    return body


def _fit(provider,text):
    # Conservatively allow two X character units per non-ASCII character and 23 per HTTPS link.
    weighted=sum(23 if w.startswith("https://") else sum(2 if ord(c)>127 else 1 for c in w)
                 for w in re.split(r"(https://\S+)",text))
    if provider=="x" and weighted>280:
        raise ValueError("Shorten the X copy to fit the disclosure and sources.")


def source_url(stage,value):
    if stage not in STAGES:
        raise ValueError("Choose an evidence stage.")
    source=cases._evidence(value)
    if not re.fullmatch(r"https://(?:(?:[a-z0-9-]+\.)*syscoin\.org|github\.com/syscoin/[\w.-]+)(?:/[\w./-]*)?",source,re.ASCII):
        raise ValueError("Use a canonical Syscoin documentation or repository URL.")
    if stage=="release" and not re.fullmatch(r"https://github\.com/syscoin/[\w.-]+/releases/tag/[\w.-]+",source,re.ASCII):
        raise ValueError("Cite the exact published release.")
    return source


def _compose(a,decision,old):
    stage=decision.get("stage")
    source=source_url(stage,decision.get("source"))
    body=_copy(stage,decision.get("copy"))
    _check_version(source,body)
    header=("Correction to "+old["url"]+"\n" if old else "")+STAGES[stage]+" · Syscoin automated project update"
    text=header+"\n"+body+"\n"+source
    _fit(a["provider"],text)
    title=("Correction · " if old else "")+STAGES[stage]+" · "+body[:95]
    return stage,source,body,title,text


def _same(db,now,provider,body,replaced=0):
    norm=lambda s: " ".join(re.findall(r"\w+",s.casefold()))
    return any(SequenceMatcher(None,norm(body),norm(row[0]),autojunk=False).ratio()>=.9
               for row in db.execute("""SELECT copy FROM org_public_posts WHERE provider=? AND created>?
               AND id!=? AND state NOT IN ('declined','held','rejected') ORDER BY id DESC LIMIT 100""",
               (provider,now-30*DAY,replaced)))


def _publication(db,now,stage,source,*,review=None):
    """Bind the public tag and publication time, independent of refresh time."""
    if stage!="release" and "/releases/tag/" not in source.casefold():
        return []
    from . import cloud_readings,org_briefs
    if cloud_readings.enabled():
        items,_=org_briefs._activity(db,now)
        for entry in items:
            if entry.kind=="release" and entry.source["url"]==source:
                if review is not None:
                    review["release_reading"]=dict(tag=source.rsplit("/",1)[1],published_at=entry.at,
                                                   checked_at=entry.checked)
                return [source,entry.at]
    if review is not None:
        review["release_reading"]=dict(unavailable=True)
    return None


def bound(db,now,a,post,*,claimed=False):
    return authorization(db,now,a,post,claimed=claimed) is not None


def authorization(db,now,a,post,*,claimed=False):
    """Recheck the exact approved account, authority and reporting line before any write."""
    if not a or not post or stale(db,post):
        return None
    # An existing queue entry can wait for a daily slot within its review window.
    g=None if claimed else grant(db,now,a,"correct" if post["prior"] else "publish",
                                 check_daily=post["state"]!="queued")
    member=_actor(db,post["author"])
    if not ((claimed or g and g["id"]==post["grant_id"] and g["revision"]==post["grant_revision"])
            and a["state"]=="ready" and a["writable"]
            and a["revision"]==post["revision"] and a["account_id"]==post["account_id"]
            and a["subreddit"].lower()==post["subreddit"]
            and a["member_id"]==post["author"] and member and member["parent_id"]==post["reviewer"]
            and _actor(db,post["reviewer"]) and now<post["created"]+DAY):
        return None
    # Drafts can outlive a rollout of the release citation rules.
    try:
        _check_version(post["source"],post["copy"])
    except ValueError:
        return None
    publication=_publication(db,now,post["stage"],post["source"])
    if publication is None:
        return None
    parts=[target(a),a["revision"],post["author"],post["reviewer"],post["stage"],post["title"],
           post["text"],post["prior"] or 0,post["grant_id"],post["grant_revision"],post["created"]]+publication
    m=media.get(db,post["id"])
    if not m:
        return {} if post["digest"]==digest(parts) else None
    if claimed or post["state"] not in ("review","handoff"):
        return None  # A media handoff may never reach the automated sender.
    try:
        if post["digest"]==digest(parts+[json.loads(m["binding"])]):
            review,packet=media.checked(db,now,post,m)
            return dict(media=review,packet=packet)
    except ValueError:
        pass
    return None


def _apply(db,who,context,d,now):
    actor=who["id"]
    op=d["action"]
    post=db.execute("SELECT * FROM org_public_posts WHERE id=?",
                    (store.integer(d["post_id"],0,cases.MAX_ID,"post"),)).fetchone()
    if op in ("approve","decline"):
        seen=next((r for r in context.get("post_reviews",()) if r["digest"]==d["digest"]
                   and r["id"]==d["post_id"]),None)
        if (not post or post["state"]!="review" or post["reviewer"]!=actor or post["author"]==actor
                or d["digest"]!=post["digest"] or not seen):
            raise ValueError("Choose an exact current revision from your review queue.")
        status="declined"
        if op=="approve":
            if hold_changed(db,post):
                return store.Held("Public action held. "+CHANGED)
            proof=authorization(db,now,account(db,post["provider"]),post)
            if proof is None or proof.get("media")!=seen.get("media"):
                raise ValueError("The account, grant, reviewer, evidence, media or review window changed.")
            status="handoff" if "media" in proof else "queued"
        db.execute("UPDATE org_public_posts SET state=?,reviewed=? WHERE id=?",(status,now,post["id"]))
        if status=="handoff":
            return f"Media handoff #{post['id']} ready for the custodian. Nothing published."
        return f"Public draft #{post['id']} {status}. No publication receipt yet."
    illustrated=op in ("media_draft","media_correct")
    if illustrated:
        op=op.removeprefix("media_")
    elif d.get("digest"):
        raise ValueError("Use media_draft or media_correct to bind a storyboard.")
    if op not in ("draft","correct") or (op=="draft" and d["post_id"]):
        raise ValueError("Choose a new draft or a prior post to correct.")
    a=account(db,d["provider"])
    action="correct" if op=="correct" else "publish"
    if (not a or a["member_id"]!=actor or not who["parent_id"]
            or not any(p["provider"]==a["provider"] and p["revision"]==a["revision"]
                       and action in p["permissions"] for p in context.get("project_accounts",()))):
        raise ValueError("Choose one of your authorized project identities.")
    g=grant(db,now,a,action)
    if not g or not _actor(db,who["parent_id"]):
        raise ValueError("A current grant and an independent reviewer are required.")
    if op=="correct" and (not post or not (post["state"]=="sent" or illustrated and post["state"]=="attested")
            or post["provider"]!=a["provider"]
            or post["account_id"]!=a["account_id"] or post["subreddit"]!=a["subreddit"].lower() or db.execute(
                "SELECT 1 FROM org_public_posts WHERE prior=? AND state IN ('sent','attested')",(post["id"],)).fetchone()):
        raise ValueError("Choose the latest acknowledged post on this account.")
    stage,source,body,title,text=_compose(a,d,post)
    publication=_publication(db,now,stage,source)
    if publication is None:
        raise ValueError("This release is missing from Studio's current GitHub readings. Check the tag before trying again.")
    binding=media.prepare(db,now,actor,context,d,stage,source) if illustrated else None
    # A panel correction need not rewrite already-correct copy. Only exempt its exact predecessor.
    replaced=post["id"] if post and publication and post["source"]!=source else 0
    if binding and post and (prior:=media.get(db,post["id"])):
        old=json.loads(prior["binding"])
        if (old["project_id"]==binding["project_id"] and old["language"]==binding["language"]
                and old["panels_sha256"]!=binding["panels_sha256"]):
            replaced=post["id"]
    if _same(db,now,a["provider"],body,replaced) or db.execute("""SELECT 1 FROM org_public_posts WHERE
        provider=? AND account_id=? AND state IN ('review','queued','checking','sending','unknown','handoff')""",
        (a["provider"],a["account_id"])).fetchone():
        raise ValueError("Resolve the prior submission or choose distinct educational copy.")
    citations=origins.quotations(db,context,post,copy=body,source=source)
    pin=digest([target(a),a["revision"],actor,who["parent_id"],stage,title,text,d["post_id"],g["id"],g["revision"],now]
               +publication+([binding] if binding else []))
    ident=db.execute("""INSERT INTO org_public_posts(provider,account_id,subreddit,revision,author,reviewer,
        stage,source,title,text,copy,prior,digest,state,created,grant_id,grant_revision)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'review',?,?,?)""",(a["provider"],a["account_id"],a["subreddit"].lower(),a["revision"],actor,
        who["parent_id"],stage,source,title,text,body,d["post_id"] or None,pin,now,g["id"],g["revision"])).lastrowid
    if binding:
        media.attach(db,ident,binding)
    origins.bind_public(db,ident,a["revision"],citations)
    store.event(db,now,"studio","public","Review exact public copy",f"Check public draft #{ident} and its evidence.",
                peer=who["parent_id"],notify=True)
    return f"Draft #{ident} awaits independent review. Nothing published."


def apply(db,who,context,result,now):
    d=result.get("public_post")
    answer=result.get("support_answer")
    if answer is not None:
        try:
            if (not _eligible(db,who,context) or not isinstance(answer,dict)
                    or set(answer) not in ({"case_id","revision","answer"},{"case_id","revision","answer","reference_id"})
                    or d and (not isinstance(d,dict) or d.get("action"))):
                raise ValueError("Choose just one current support question for a local draft.")
            return support.apply(db,who,context,answer,now,other_answer=result.get("other_answer"))
        except (ValueError,KeyError,TypeError) as error:
            return store.Held("Support draft held. "+(str(error) if isinstance(error,ValueError) else "Refresh the case."))
    if not isinstance(d,dict) or not d.get("action"):
        return None
    if not _eligible(db,who,context):
        return store.Held("Public action held. No publishing authority in this turn.")
    try:
        return _apply(db,who,context,d,now)
    except (ValueError,TypeError,KeyError) as error:
        return store.Held("Public action held. "+(str(error) if isinstance(error,ValueError) else "Check the draft fields."))


def collect(db,a,items,now):
    """Use only confirmed public, addressed questions. Never put provider text into model instructions."""
    lead=db.execute("""SELECT id FROM org_members WHERE active AND parent_id='coordinator'
                       AND sector='community'""").fetchone()
    if not items:
        return 0
    support.install(db)
    permission=_permission(db,now,a,"social_read")
    readings=support.library() if permission else None
    count=0
    for item in items:
        recheck=item.get("recheck",False)
        if not 0 < item["at"] <= now or (not recheck and item["at"]<=a["connected"]):
            continue
        if a["provider"]=="reddit" and not item["url"].lower().startswith(
                "https://www.reddit.com/r/"+a["subreddit"].lower()+"/comments/"):
            continue
        raw=item["url"] if a["provider"]=="reddit" else "https://x.com/i/web/status/"+item["id"]
        _,source,url=cases._public(raw)
        if publication(db,source):
            continue
        hint=support.classify(item["text"],a["handle"],None if recheck else readings)
        topic=digest(re.findall(r"\w+",re.sub(r"@\w+","",item["text"].casefold())))
        if recheck or db.execute("SELECT 1 FROM org_case_sources WHERE source=?",(source,)).fetchone():
            # The wording digest ignores mentions. An edit that adds a contact or
            # makes the sample incomplete must also invalidate a manual draft.
            db.execute("""INSERT INTO org_public_briefs(case_id,connection,permission,revision,subject,language,held)
                SELECT q.case_id,0,0,0,'','',1 FROM org_public_questions q
                LEFT JOIN org_public_briefs b ON b.case_id=q.case_id
                WHERE q.provider=? AND q.account_id=? AND q.source=?
                    AND (q.topic!=? OR ? OR (? AND coalesce(b.language,'unknown')!=''))
                ON CONFLICT(case_id) DO UPDATE SET held=1""",
                (a["provider"],a["account_id"],source,topic,hint is None or not re.search(r"[?¿？]",item["text"]),
                 hint==("","")))
            continue
        if not lead or hint is None or not re.search(r"[?¿？]",item["text"]):
            continue
        case=cases.act(db,now,dict(action="case_create",approved=True,lead_id=lead[0],url=url,
            request_id="public:"+source,title=f"Public {a['provider']} question · {item['id']}",
            criteria="Use approved public facts only. The custodian checks the original discussion and resolution.",
            next_action="Prepare a local sourced draft if available or flag it for human review. No automatic reply.",
            due_at=now+DAY,call_budget=0),assigned_by="studio")
        db.execute("""INSERT INTO org_public_questions(provider,account_id,source,at,case_id,topic)
            VALUES(?,?,?,?,?,?)""",(a["provider"],a["account_id"],source,item["at"],case["case_id"],topic))
        if permission:
            db.execute("""INSERT INTO org_public_briefs(case_id,connection,permission,revision,subject,language)
                VALUES(?,?,?,?,?,?)""",(case["case_id"],a["revision"],permission["id"],permission["revision"],*hint))
        count+=1
    return count


def confirm(db,now,data):
    """Human evidence of the requester's acknowledgement, separate from answer delivery."""
    key=store.integer(data["case_id"],1,cases.MAX_ID,"case")
    row=db.execute("""SELECT q.*,c.status,c.revision,a.handle FROM org_public_questions q
        JOIN org_cases c ON c.id=q.case_id JOIN org_case_threads t ON t.thread=q.source
        JOIN org_public_accounts a ON a.provider=q.provider AND a.account_id=q.account_id
        JOIN org_case_sources s ON s.thread=t.thread AND s.url=t.reply_url AND s.kind='reply'
        WHERE q.case_id=? AND t.status='answered' AND t.answered_at=s.created_at""",(key,)).fetchone()
    if (not row or row["status"]!="answered" or type(data["revision"]) is not int or row["revision"]!=data["revision"]
            or data["approved"] is not True):
        raise store.Conflict("Review an answered public case at its current revision.")
    root,_,url=cases._public(data["evidence"])
    if row["provider"]=="x" and root.startswith("x:"):
        if "/i/web/status/" not in url and url.split("/")[3]==row["handle"].lower():
            raise ValueError("Check the requester’s reply, not the project’s post.")
        # A different spelling of the same post must not count twice or retain a handle.
        url="https://x.com/i/web/status/"+root[2:]
    prefix=row["source"].rsplit(":",1)[0]+":"
    if not root.startswith(prefix) or publication(db,root) or db.execute("""SELECT 1 FROM org_case_sources WHERE source=?
            UNION SELECT 1 FROM org_public_questions WHERE evidence=?""",(root,url)).fetchone():
        raise ValueError("Supply a distinct public link to the requester's confirmation.")
    if not db.execute("""UPDATE org_public_questions SET confirmed=?,evidence=?
                         WHERE case_id=? AND confirmed IS NULL""",(now,url,key)).rowcount:
        raise store.Conflict("That acknowledgement was already recorded.")
    # Keep a native reply ID reserved even if the case is reopened and corrected.
    db.execute("INSERT INTO org_case_sources VALUES(?,?,?,'reply',?)",(root,row["source"],url,now))


def outcomes(db,now,a):
    """Observations over 30 days. Dollar ceilings are upper bounds, never provider bills."""
    params=(a["provider"],a["account_id"],now-30*DAY)
    counts=dict(db.execute("""SELECT count(*) AS questions,
        count(*)-count(DISTINCT topic) AS repeated_text,
        count(*) FILTER(WHERE status='answered') AS answered,
        count(*) FILTER(WHERE status='answered' AND confirmed IS NOT NULL) AS requester_confirmed
        FROM org_public_questions q JOIN org_cases c ON q.case_id=c.id
        WHERE q.provider=? AND q.account_id=? AND q.at>=?""",params).fetchone())
    counts.update(dict(db.execute("""SELECT count(*) FILTER(WHERE state='sent') AS accepted,
        count(*) FILTER(WHERE state='unknown') AS uncertain,
        count(*) FILTER(WHERE prior IS NOT NULL AND state='sent') AS corrections
        FROM org_public_posts WHERE provider=? AND account_id=? AND created>=?""",params).fetchone()))
    counts.update(dict(db.execute("""SELECT count(*) AS operations,coalesce(sum(fee),0) AS fee_ceiling
        FROM org_public_attempts WHERE provider=? AND account_id=? AND started>=?""",params).fetchone()))
    return counts


def view(db,now,*,focus=None):
    result=dict(accounts=[],posts=[],questions=[])
    from . import org_distribution
    if channels:=org_distribution.view(db):
        result["channels"]=channels
    result["operators"]=[r[0] for r in db.execute(
        "SELECT id FROM org_members WHERE id!='coordinator' AND "+cases.LEADS+" ORDER BY id")]
    if not installed(db):
        return result
    for row in db.execute("SELECT * FROM org_public_accounts ORDER BY provider"):
        a=dict(row)
        a["outcomes"]=outcomes(db,now,a)
        result["accounts"].append(a)
    for row in db.execute("""SELECT id,provider,account_id,subreddit,revision,author,reviewer,stage,title,text,
            prior,digest,state,created,reviewed,remote,url,sent,issue,candidate,next_at
            FROM org_public_posts ORDER BY state IN ('unknown','handoff') DESC,id DESC LIMIT 16"""):
        samples=[dict(at=s[0],counters=json.loads(s[1])) for s in db.execute(
            "SELECT at,counters FROM org_public_samples WHERE post=? ORDER BY at DESC LIMIT 2",(row["id"],))]
        item=dict(_status(db,row),samples=samples)
        _measurement(db,now,item)
        del item["next_at"]
        if m:=media.get(db,row["id"]):
            p=db.execute("SELECT * FROM org_public_posts WHERE id=?",(row["id"],)).fetchone()
            item["media"]=media.describe(db,now,p,m)
        result["posts"].append(item)
    result.update(questions(db,focus=focus))
    return result


def questions(db,*,provider="",page=1,focus=None):
    """The overview keeps actionable receipts. Older pages include exact drafts for review."""
    briefs="org_public_briefs" if support.installed(db) else (
        "(SELECT NULL AS case_id,NULL AS held,NULL AS draft_revision,NULL AS reply_key)")
    # Cases append and revisions increase on edit or reopen. Confirmation alone
    # also changes the ordering, without changing the case revision.
    rows=db.execute(f"""WITH recent AS (
        SELECT q.case_id,row_number() OVER activity AS position,count(*) OVER feed AS total,
            sum(c.revision) OVER feed AS revisions,count(q.confirmed) OVER feed AS confirmations,
            count(*) FILTER (WHERE c.draft!='' AND c.status!='answered') OVER activity AS draft_number
        FROM org_public_questions q JOIN org_cases c ON c.id=q.case_id WHERE :provider='' OR q.provider=:provider
        WINDOW feed AS (PARTITION BY q.provider),activity AS (feed ORDER BY
            max(c.updated_at,coalesce(q.confirmed,0)) DESC,c.revision DESC,q.at DESC,q.case_id DESC))
        SELECT q.case_id,q.provider,q.account_id,recent.total,recent.revisions,recent.confirmations,
        c.revision,c.status,CASE WHEN :page>1 OR recent.position<=16 OR t.status!='answered' OR q.case_id=:focus
            THEN c.draft ELSE '' END AS draft,
        c.citation,t.url,t.reply_url,q.confirmed,q.evidence,COALESCE(b.held,0) AS held,
        (SELECT CASE WHEN h.revision=b.draft_revision THEN h.lead_id END
         FROM org_case_history h WHERE h.case_id=q.case_id AND h.operation='draft'
         ORDER BY h.revision DESC LIMIT 1) AS drafter,
        (SELECT url FROM org_case_sources WHERE thread=q.source AND kind='reply'
         AND (b.reply_key IS NULL OR source=b.reply_key) ORDER BY rowid LIMIT 1) AS original_reply
        FROM org_public_questions q LEFT JOIN {briefs} b USING(case_id) JOIN org_cases c ON q.case_id=c.id
        JOIN org_case_threads t ON t.thread=q.source JOIN recent ON recent.case_id=q.case_id
        WHERE recent.position BETWEEN :page*16-15 AND :page*16 OR q.case_id=:focus OR
            (:page=1 AND coalesce(b.held,0)=0 AND (
            (t.status!='answered' AND original_reply IS NOT NULL)
            OR (t.status!='answered' AND c.draft!='' AND recent.draft_number<=16)
            OR (c.status='answered' AND t.status='answered' AND q.confirmed IS NULL
                AND EXISTS(SELECT 1 FROM org_public_accounts a WHERE a.provider=q.provider AND a.account_id=q.account_id)
                AND EXISTS(SELECT 1 FROM org_case_sources s WHERE s.thread=t.thread AND s.kind='reply'
                           AND s.url=t.reply_url AND s.created_at=t.answered_at))))
        ORDER BY (t.status!='answered' AND coalesce(b.held,0)=0 AND original_reply IS NOT NULL) DESC,recent.position""",
        dict(page=page,provider=provider,focus=focus))
    items,pages,versions=[],{},{}
    for row in rows:
        item=dict(row)
        total=item.pop("total")
        pages[item["provider"]]=(total+15)//16
        versions[item["provider"]]=f"{total}:{item.pop('revisions')}:{item.pop('confirmations')}"
        items.append(item)
    return dict(questions=items,question_pages=pages,question_versions=versions)


def human(db,now,data):
    """Record human comparison of the native reply. Never offer the agent a send path."""
    base={"action","case_id","revision"}
    action=data["action"]
    key=store.integer(data["case_id"],1,cases.MAX_ID,"case")
    support.install(db)
    if db.execute("SELECT 1 FROM org_public_briefs WHERE case_id=? AND held=1",(key,)).fetchone():
        raise store.Conflict("The original question changed. Do not reply from this draft.")
    if action=="confirm" and set(data)==base|{"evidence","approved"}:
        return confirm(db,now,data)
    source=db.execute("""SELECT t.url FROM org_public_questions q JOIN org_case_threads t
                       ON t.thread=q.source WHERE q.case_id=?""",(key,)).fetchone()
    if not source:
        raise ValueError("Select a public question.")
    args=dict(action="case_update",case_id=key,revision=data["revision"])
    if action=="draft_answer" and set(data)==base|{"draft","evidence"}:
        args.update(operation="draft",draft=data["draft"],evidence=data["evidence"])
    elif (action=="draft_answer" and set(data)==base|{"draft","evidence","correcting"}
            and data["correcting"] is True):
        prior=db.execute("SELECT draft,status FROM org_cases WHERE id=?",(key,)).fetchone()
        if prior["status"]!="answered" or store.clean(data["draft"],1800,"answer")==prior["draft"]:
            raise store.Conflict("Review the verified answer and supply a correction.")
        args["revision"]=cases.act(db,now,dict(args,operation="reopen",url=source[0],
            note="Prepare an in-place edit. Recheck the original reply and await fresh confirmation."))["revision"]
        args.update(operation="draft",draft=data["draft"],evidence=data["evidence"])
    elif action=="verify_answer" and set(data)==base|{"observed","reply_url","approved"}:
        args.update(operation="verify",observed=data["observed"],url=source[0],
                    reply_url=data["reply_url"],approved=data["approved"])
    else:
        raise ValueError("Choose a supported public evidence action.")
    return cases.act(db,now,args)
