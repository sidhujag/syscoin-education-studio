"""Opt-in project publication. Trusted callers authenticate the owner and acting member.

No automatic destination discovery. An agent may ask for a project identity.
Custodian approval and the existing, scoped standing permissions are separate.
Network and filesystem operations always run outside workspace transactions.
"""
from hashlib import sha256
import json
import re
import time
from uuid import uuid4

from . import org_grants as grants, org_public as public, org_public_media as media
from . import org_public_support as support, org_runtime, org_store as store, project_channels as providers


class Handoff(ValueError):
    """Stop here. The named custodian must resolve the missing authority or evidence."""


_SCHEMA=(
    """CREATE TABLE IF NOT EXISTS org_channels(
        binding TEXT PRIMARY KEY, account TEXT NOT NULL, provider TEXT NOT NULL, handle TEXT NOT NULL,
        destination TEXT NOT NULL, uid TEXT NOT NULL,
        operator TEXT NOT NULL REFERENCES org_members(id), responder TEXT REFERENCES org_members(id),
        revision INTEGER NOT NULL, custodian TEXT, fee INTEGER, modes TEXT, state TEXT NOT NULL,
        provision_claim INTEGER,
        UNIQUE(account,revision))""",
    """CREATE TABLE IF NOT EXISTS org_channel_consent(
        binding TEXT REFERENCES org_channels(binding), parent TEXT, proof TEXT NOT NULL, expires INTEGER NOT NULL,
        PRIMARY KEY(binding,parent)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS org_channel_jobs(
        id INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES org_channels(binding),
        account TEXT NOT NULL, mode TEXT NOT NULL, author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id), grant_id INTEGER NOT NULL REFERENCES org_grants(id),
        grant_revision INTEGER NOT NULL, epoch INTEGER NOT NULL, created INTEGER NOT NULL, reviewed INTEGER,
        data TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, operation TEXT NOT NULL,
        state TEXT NOT NULL, claim INTEGER UNIQUE REFERENCES org_grant_claims(id),
        remote TEXT, media TEXT, polls INTEGER DEFAULT 0, attempted INTEGER, sent INTEGER, verified INTEGER,
        counters TEXT, closure TEXT, transfer TEXT UNIQUE,
        UNIQUE(account,remote))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_channel_once ON org_channel_jobs(operation)
        WHERE state NOT IN ('declined','held')""",
)
_ACTIONS={"provision":"publish","observe":"social_read","text":"publish","media":"publish",
          "reply":"publish","correct":"correct"}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_channels'").fetchone())


def _target(row,mode):
    return row["provider"]+":"+row["binding"]+":"+mode


def targets(db,now):
    """Named, revision-specific grants. An ordinary publishing grant cannot send a reply."""
    if not installed(db):
        return
    for row in db.execute("SELECT * FROM org_channels WHERE state IN ('allowed','ready')"):
        for mode in json.loads(row["modes"]):
            operator=row["responder"] if mode=="reply" else row["operator"]
            if not public._actor(db,operator):
                continue
            label=(f"{row['destination']} · @{row['handle']} ({row['uid']}) · {mode} · "
                   f"{operator} · v{row['revision']}")
            yield dict(action=_ACTIONS[mode],target=_target(row,mode),operator=operator,
                       minimum_micros=row["fee"],label=label),row["binding"]


def view(db):
    if not installed(db):
        return []
    return [dict(r,counters=json.loads(r["counters"]) if r["counters"] else None)
            for r in db.execute("""SELECT a.provider,a.handle,a.uid AS account_id,a.destination,a.operator,
              a.revision,a.state AS account_state,j.id,
              j.mode,j.state,j.author,j.reviewer,j.reviewed,j.attempted,j.sent,j.verified,j.counters,j.remote,j.media
              FROM org_channels a LEFT JOIN org_channel_jobs j ON a.binding=j.binding
              ORDER BY j.state IN ('unknown','sending','uploading','processing','checking') DESC,j.id DESC LIMIT 16""")]


def _require(condition,notice):
    if not condition:
        raise Handoff(notice)


def _role(db,actor):
    who=public._actor(db,actor)
    _require(who and who["parent_id"] and public._actor(db,who["parent_id"]),
             "Choose an active operator with a separate reviewer.")
    return who


def _check_story(db,now,actor,story):
    pin,frames,_=media._render(db,now,actor,story["project_id"],story["work_id"],story["language"])
    _require(pin==story and all(f["source"]==pin["source"] for f in frames),
             "Use a reviewed lesson with a single matching public source.")
    return " ".join(f["caption"] for f in frames)


def _facts(card):
    reference=support.library().resolve(card)
    _require(reference,"Choose a bundled reference for this explanation.")
    return reference[2][0]


class Channel:
    """A narrow, programmatic operator interface. Never expose a driver or its token to a model."""
    def __init__(self,swarm,driver,*,clock=time.time):
        if type(driver) not in (providers.Folder,providers.Mastodon):
            raise ValueError("Use a configured project destination.")
        self.swarm=swarm
        self.driver=driver
        self.identity=driver.identity
        self.clock=clock

    def _db(self,write=False):
        return store.database(self.swarm.db_path,write=write)

    def _now(self):
        return int(self.clock())

    def request(self,actor):
        """The active member requests this deployment's preconfigured identity. No provider call."""
        a=self.identity
        with self._db(True) as db:
            for stmt in _SCHEMA:
                db.execute(stmt)
            _role(db,actor)
            name=a.origin if a.provider=="mastodon" else "Local folder "+a.origin[:12]
            db.execute("""INSERT OR IGNORE INTO org_channels(binding,account,provider,handle,destination,uid,
                          operator,revision,state) VALUES(?,?,?,?,?,?,?,?,'requested')""",
                       (a.binding,a.account,a.provider,a.handle,name,a.uid,actor,a.revision))
            row=self._account(db)
            _require(row["operator"]==actor,"An account request cannot be reassigned.")
            return a.binding

    def _account(self,db):
        row=installed(db) and db.execute("SELECT * FROM org_channels WHERE binding=?",
                                        (self.identity.binding,)).fetchone()
        _require(row,"Ask for the configured project identity first.")
        _role(db,row["operator"])
        return row

    def approve_account(self,*,custodian,policy_confirmed,modes,responder=None,fee_micros):
        """Owner only. Platform permission, bot disclosure and account custody must already be checked."""
        _require(policy_confirmed is True and set(modes)<={"text","media","correct","reply"},
                 "Complete account verification and check platform policy with the custodian.")
        fee=store.integer(fee_micros,0,100_000_000,"confirmed per-operation ceiling")
        scope=set(modes)|{"observe"}
        if self.identity.provider=="folder":
            scope.add("provision")
        with self._db(True) as db:
            row=self._account(db)
            if "reply" in modes:
                _require(_role(db,responder)["sector"]=="community","Name a Community responder.")
            else:
                responder=None
            _require(row["state"]=="requested" and not db.execute("""SELECT 1 FROM org_channels
                WHERE account=? AND state!='requested' AND revision>=?""",
                (row["account"],row["revision"])).fetchone(),"Check the account revision.")
            _require(not db.execute("""SELECT 1 FROM org_channel_jobs WHERE account=?
                AND state IN ('checking','uploading','processing','sending','unknown','accepted')""",
                (row["account"],)).fetchone(),"Reconcile the earlier connection with its custodian.")
            db.execute("""UPDATE org_channels SET state='retired' WHERE account=? AND revision<?""",
                       (row["account"],row["revision"]))
            db.execute("""UPDATE org_channels SET state='allowed',custodian=?,responder=?,fee=?,modes=?
                          WHERE binding=?""",(store.clean(custodian,80,"custodian"),responder,fee,
                                            store.compact(sorted(scope)),row["binding"]))

    def _active(self,db,mode):
        a=self._account(db)
        _require(not org_runtime._shutdown(self.swarm) and org_runtime.api_authorized(db,self.swarm),
                 "Start the authorized workspace before using a project account.")
        _require(a["state"]=="ready" or a["state"]=="allowed" and mode in ("provision","observe"),
                 "Verify this project account with its custodian.")
        _require(mode in json.loads(a["modes"]),"Ask the custodian to check this channel's permissions.")
        return a

    def _reserve(self,db,a,mode,proof,*,grant=None):
        who=a["responder"] if mode=="reply" else a["operator"]
        claim=grants.claim(db,self._now(),who,_ACTIONS[mode],_target(a,mode),proof,
                           max_micros=a["fee"],evidence=proof,grant_id=grant)
        _require(claim,"Check this operator’s standing permission, remaining allowance and earlier receipts.")
        return claim

    def _check(self,db,mode,claim,epoch):
        a=self._active(db,mode)
        _require(store.settings(db)["epoch"]==epoch and grants.current(db,self._now(),claim),
                 "The permission or running workspace changed.")
        return a

    def _finish(self,db,claim,fee,state,receipt):
        # An accepted operation does not establish the price on a metered account.
        grants.finish(db,self._now(),claim,state,spent_micros=None if fee else 0,receipt=receipt)

    def _inspect(self,inspect,commit,*,setup=False):
        mode="provision" if setup and self.identity.provider=="folder" else "observe"
        with self._db(True) as db:
            a=self._active(db,mode)
            if setup and a["state"]=="ready":
                return "ready"
            # A lost local creation receipt permits a read of the exact account, never another create.
            if mode=="provision" and a["provision_claim"]:
                mode="observe"
            epoch=store.settings(db)["epoch"]
            claim=self._reserve(db,a,mode,("account:"+a["binding"]) if mode=="provision" else uuid4().hex)
            if mode=="provision":
                db.execute("UPDATE org_channels SET provision_claim=? WHERE binding=?",(claim,a["binding"]))
        def guard():
            with self._db() as db:
                self._check(db,mode,claim,epoch)
        try:
            driver=self.driver.session()
            driver.verify(guard,provision=mode=="provision")
            result=inspect(driver,guard)
            with self._db(True) as db:
                self._check(db,mode,claim,epoch)
                value=commit(db,result)
                self._finish(db,claim,a["fee"],"succeeded",public.digest(result))
                if setup and a["provision_claim"]:
                    self._finish(db,a["provision_claim"],a["fee"],"succeeded",public.digest(result))
                return value
        except Exception:
            with self._db(True) as db:
                self._finish(db,claim,a["fee"],"unknown" if mode=="provision" else "failed","check-account")
            raise Handoff("Check the native account and exact evidence with its custodian.") from None

    def provision(self):
        """Only the folder supports creation. Mastodon checks an existing bot's credentials."""
        def ready(db,_):
            db.execute("UPDATE org_channels SET state='ready' WHERE binding=?",(self.identity.binding,))
            return "ready"
        return self._inspect(lambda driver,guard:self.identity.binding,ready,setup=True)

    def inspect_question(self,parent):
        """Custodian checks this public request on the provider before allowing a single reply."""
        return self._inspect(lambda driver,guard:driver.question(parent,guard),lambda db,value:value)

    def consent(self,parent,proof,*,allowed):
        """Owner/custodian only. Revoke immediately, including between review and submission."""
        providers._id(parent)
        _require(type(allowed) is bool and isinstance(proof,str) and len(proof)==64,"Check the original request.")
        with self._db(True) as db:
            a=self._account(db)
            if allowed:
                self._active(db,"reply")
            db.execute("INSERT OR REPLACE INTO org_channel_consent VALUES(?,?,?,?)",
                       (a["binding"],parent,proof,self._now()+store.DAY if allowed else 0))

    def _consent(self,db,parent):
        account=self._account(db)
        _require(grants.find(db,self._now(),account["operator"],"social_read",_target(account,"observe")),
                 "Ask the operator to restore permission to recheck the original request.")
        row=db.execute("SELECT * FROM org_channel_consent WHERE binding=? AND parent=? AND expires>?",
                       (self.identity.binding,parent,self._now())).fetchone()
        _require(row,"Confirm current requester consent for this exact discussion.")
        return row["proof"]

    def draft(self,actor,mode,copy,*,reference="networks",story=None,video=None,parent="",prior=0):
        """Bind one disclosed message and the exact supporting evidence. No send on review."""
        _require(mode in ("reply","media","text","correct"),"Choose a supported publication.")
        _require(bool(story)==bool(video)==(mode=="media") and bool(parent)==(mode=="reply")
                 and bool(prior)==(mode=="correct"),"Check the publication kind and attachment.")
        now=self._now()
        with self._db(True) as db:
            a=self._active(db,mode)
            _require(a["state"]=="ready" and actor==(a["responder"] if mode=="reply" else a["operator"]),
                     "Use the authorized operator for this account.")
            reviewer=_role(db,actor)["parent_id"]
            grant=grants.find(db,now,actor,_ACTIONS[mode],_target(a,mode))
            _require(grant and grant["max_micros"]>=a["fee"],"Request permission for this exact operation.")
            proof=self._consent(db,parent) if mode=="reply" else ""
            if prior:
                old=db.execute("""SELECT * FROM org_channel_jobs WHERE account=? AND id=?
                      AND state='verified' AND mode!='reply'""",(a["account"],prior)).fetchone()
                _require(old,"Verify the original publication before issuing a correction.")
                parent=old["remote"]
            facts=_facts(reference)
            stage=story["stage"] if story else "guide"
            body=public._copy(stage,copy)
            allowed=support._numbers(facts["facts"])
            _require(not support._sensitive(body,allowed) and not support._numbers(body)-allowed,
                     "Remove sensitive details and check the numbers against the cited reference.")
            source=public.source_url(stage,facts["source"])
            label={"reply":"Answer","correct":"Correction","media":"Lesson","text":"Guide"}[mode]
            text=f"{label} · Syscoin automated project account\n{body}\n{source}"
            _require(len(text)<=500,"Shorten the post and retain its disclosure.")
            description=sha=""
            if story:
                description=_check_story(db,now,actor,story)
                numbers=re.sub(r"\b0x[\da-f]{1,5}\b",lambda m:str(int(m[0],16)),description,flags=re.I)
                _require(not support._sensitive(description,allowed)
                         and not support._numbers(numbers,story["language"])-allowed,
                         "Review the captions and their numbers against the same cited source.")
                _require(story["source"]==source and story["rights"]=="original" and
                         isinstance(video,bytes) and video.startswith(b"\x1aE\xdf\xa3")
                         and len(video)<=8*1024*1024,"Use the exact reviewed original lesson and WebM.")
                sha=sha256(video).hexdigest()
            data=dict(text=text,body=body,reference=reference,facts=facts,parent=parent,consent=proof,story=story,
                      description=description,sha256=sha)
            epoch=store.settings(db)["epoch"]
            # A new connection or grant cannot repeat a prior reply or correction.
            operation=public.digest([a["account"],mode,parent or " ".join(text.casefold().split())])
            digest=public.digest([operation,a["binding"],actor,reviewer,grant["id"],grant["revision"],epoch,data])
            old=db.execute("""SELECT * FROM org_channel_jobs WHERE operation=?
                              AND (state NOT IN ('declined','held') OR digest=?)""",(operation,digest)).fetchone()
            if old:
                _require(old["digest"]==digest,"Review the earlier operation before changing the draft.")
                return old["id"]
            return db.execute("""INSERT INTO org_channel_jobs(binding,account,mode,author,reviewer,grant_id,
                 grant_revision,epoch,created,data,digest,operation,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'draft')""",
                (a["binding"],a["account"],mode,actor,reviewer,grant["id"],grant["revision"],epoch,now,
                 store.compact(data),digest,operation)).lastrowid

    def _job(self,db,key):
        row=db.execute("SELECT * FROM org_channel_jobs WHERE id=? AND binding=?",
                       (key,self.identity.binding)).fetchone()
        _require(row,"Check the exact account and message.")
        return row

    def _current(self,db,row):
        mode=row["mode"]
        a=self._active(db,mode)
        now=self._now()
        grant=grants.find(db,now,row["author"],_ACTIONS[mode],_target(a,mode))
        _require(a["state"]=="ready" and grant and grant["id"]==row["grant_id"]
                 and grant["revision"]==row["grant_revision"] and row["created"]<=now<row["created"]+store.DAY
                 and _role(db,row["author"])["parent_id"]==row["reviewer"]
                 and store.settings(db)["epoch"]==row["epoch"],"Review the role, permission and current version.")
        data=json.loads(row["data"])
        digest=public.digest([row["operation"],a["binding"],row["author"],row["reviewer"],
                              grant["id"],grant["revision"],row["epoch"],data])
        _require(digest==row["digest"] and _facts(data["reference"])==data["facts"],"Refresh the cited source.")
        if data["story"]:
            _require(data["description"]==_check_story(db,now,row["author"],data["story"]),
                     "Refresh the captioned lesson.")
        if mode=="reply":
            _require(self._consent(db,data["parent"])==data["consent"],"Review the changed discussion.")
        if row["transfer"]:
            Publication.check_access(db,row,now)
        return a,data

    def proposal(self,key,reviewer):
        with self._db() as db:
            row=self._job(db,key)
            _require(row["reviewer"]==reviewer and row["author"]!=reviewer,"Use an independent reviewer.")
            a,data=self._current(db,row)
            return dict(data,digest=row["digest"],provider=a["provider"],handle=a["handle"],mode=row["mode"],
                        destination=a["destination"],account_id=a["uid"],revision=a["revision"],
                        author=row["author"],reviewer=reviewer,ceiling_micros=a["fee"])

    def review(self,key,reviewer,digest,*,approved):
        with self._db(True) as db:
            row=self._job(db,key)
            _require(type(approved) is bool and row["state"]=="draft" and row["reviewer"]==reviewer and
                     reviewer!=row["author"] and row["digest"]==digest,"Check the exact independent review.")
            if approved:
                self._current(db,row)
            db.execute("UPDATE org_channel_jobs SET state=?,reviewed=? WHERE id=?",
                       ("approved" if approved else "declined",self._now(),key))

    def status(self,key):
        with self._db() as db:
            row=self._job(db,key)
            result=dict(id=key,state=row["state"],provider=self.identity.provider,
                        remote=row["remote"],media=row["media"],verified=row["verified"],
                        observations=json.loads(row["counters"]) if row["counters"] else None)
            if row["state"]=="processing" and row["closure"]==providers.DESCRIPTION_MISMATCH:
                result["hold"]=providers.DESCRIPTION_MISMATCH
            return result

    def cancel(self,key,actor):
        """Retire an unsent draft before a new review. Never release an ambiguous operation."""
        with self._db(True) as db:
            job=self._job(db,key)
            _require(job["author"]==actor and job["state"] in ("draft","approved"),
                     "Only the author can cancel an unsent draft.")
            db.execute("UPDATE org_channel_jobs SET state='declined' WHERE id=?",(key,))

    def retire_unpublished(self,key,*,custodian,proof,confirmed_absent):
        """Owner-only manual resolution after the worker is stopped and the native account checked.

        Never retry this operation, including after the archived decision. A prior charge can still
        be unknown. Retain only a hash of the custodian's evidence reference.
        """
        with self._db(True) as db:
            job=self._job(db,key)
            a=db.execute("SELECT * FROM org_channels WHERE binding=?",(job["binding"],)).fetchone()
            _require(confirmed_absent is True and custodian==a["custodian"] and not store.settings(db)["enabled"]
                     and job["state"] in ("checking","uploading","processing","sending","unknown"),
                     "Stop, confirm no worker is active and check the original account with its custodian.")
            receipt=public.digest([custodian,self._now(),store.clean(proof,240,"evidence reference"),job["digest"]])
            db.execute("UPDATE org_channel_jobs SET state='archived',closure=? WHERE id=?",(receipt,key))
            self._finish(db,job["claim"],a["fee"],"failed",receipt)

    def deliver(self,key,*,video=None,transfer=None):
        """One dispatch. Only an acknowledged async upload can resume processing."""
        with self._db(True) as db:
            job=self._job(db,key)
            if job["state"] not in ("approved","processing"):
                return job["state"]
            if job["state"]=="approved":
                _require(transfer==job["transfer"],"Use the selected publication through its connector.")
            a,data=self._current(db,job)
            _require(not db.execute("""SELECT 1 FROM org_channel_jobs WHERE id!=? AND account=?
                AND state IN ('checking','uploading','processing','sending','unknown')""",
                (key,a["account"])).fetchone(),"Reconcile the earlier submission first.")
            mode=job["mode"]
            asset=job["media"] or ""
            if mode=="media" and not asset:
                _require(isinstance(video,bytes) and sha256(video).hexdigest()==data["sha256"],
                         "Use the reviewed video bytes.")
            claim=job["claim"] or self._reserve(db,a,mode,job["digest"],grant=job["grant_id"])
            db.execute("UPDATE org_channel_jobs SET state='checking',claim=? WHERE id=?",(claim,key))

        phase="checking"
        def guard():
            with self._db() as db:
                self._check(db,mode,claim,job["epoch"])
                row=self._job(db,key)
                _require(row["state"]==phase,"Check the in-flight operation.")
                self._current(db,row)

        def move(state):
            nonlocal phase
            with self._db(True) as db:
                self._check(db,mode,claim,job["epoch"])
                self._current(db,self._job(db,key))
                at=self._now() if state=="sending" else None
                _require(db.execute("UPDATE org_channel_jobs SET state=?,media=?,attempted=?,closure=NULL WHERE id=? AND state=?",
                            (state,asset or None,at,key,phase)).rowcount,"Check the submission state.")
            phase=state

        try:
            driver=self.driver.session()
            driver.verify(guard)
            if mode=="reply":
                _require(driver.question(data["parent"],guard)==data["consent"],"The request changed.")
            if mode=="media":
                ready=False
                if not asset:
                    move("uploading")
                    asset,ready=driver.upload(video,data["description"],guard)
                    move("checking")
                # Keep the existing claim and upload ID. An explicit conflict
                # needs a later check of that attachment, never an inline retry.
                if ready is False:
                    ready=driver.ready(asset,guard,description=data["description"],
                                       require_description=job["closure"]==providers.DESCRIPTION_MISMATCH)
                if not ready:
                    _require(job["polls"]<2,"Check the attachment on the project account.")
                    hold=providers.DESCRIPTION_MISMATCH if ready is None else job["closure"]
                    with self._db(True) as db:
                        _require(db.execute("""UPDATE org_channel_jobs SET state='processing',polls=polls+1,closure=?
                            WHERE id=? AND state='checking'""",(hold,key)).rowcount,"Check the processing state.")
                    return "processing"
            move("sending")
            remote=driver.submit(data["text"],data["parent"],asset,job["digest"],guard)
            with self._db(True) as db:
                db.execute("""UPDATE org_channel_jobs SET state='accepted',sent=?,remote=? WHERE id=?
                                AND state='sending'""",(self._now(),remote,key))
                self._finish(db,claim,a["fee"],"succeeded",remote)
            return "accepted"
        except Exception:
            # Unknown writes are terminal until reconciled, even across an epoch change.
            uncertain=phase in ("uploading","sending") or bool(asset)
            state="unknown" if uncertain else "held"
            with self._db(True) as db:
                db.execute("UPDATE org_channel_jobs SET state=?,media=? WHERE id=? AND state=?",
                           (state,asset or None,key,phase))
                self._finish(db,claim,a["fee"],"unknown" if uncertain else "failed",state)
            return state

    def observe(self,key,*,candidate=None):
        """Reconcile a missing status ID or sample an acceptance. No write or resend on this path."""
        with self._db() as db:
            job=self._job(db,key)
            if candidate is None:
                _require(job["state"] in ("accepted","verified"),"Obtain the platform receipt first.")
            else:
                _require(job["state"] in ("sending","unknown") and job["attempted"] is not None,
                         "Only an uncertain status with confirmed attachments can be matched.")
            remote=providers._id(candidate or job["remote"])
            if self.identity.provider=="folder":
                _require(remote==str(int(job["digest"],16)%(10**38)+1),"Check the original local file ID.")
            data=json.loads(job["data"])

        def commit(db,result):
            if candidate is not None and self.identity.provider=="mastodon":
                _require(job["attempted"]<=result["created"]<=self._now(),"Check the original submission time.")
            if self.identity.provider=="mastodon" and data["sha256"]:
                _require(result.get("description",data["description"])==data["description"],
                         "Check the reviewed media description.")
            _require(result["text"]==data["text"] and result["parent"]==data["parent"] and
                     result["media"]==(job["media"] or "") and result.get("sha256",data["sha256"])==data["sha256"],
                     "The published copy, parent or reviewed attachment differs.")
            _require(db.execute("""UPDATE org_channel_jobs SET state='verified',remote=?,verified=?,counters=?
                WHERE id=? AND state=? AND (remote IS NULL OR remote=?)""",
                (remote,self._now(),store.compact(result["counters"]),key,job["state"],remote)).rowcount,
                "Check the earlier observation.")
            if candidate is not None:
                self._finish(db,job["claim"],self._account(db)["fee"],"succeeded",remote)
            return result["counters"]
        return self._inspect(lambda driver,guard:driver.read(remote,guard),commit)


class Publication:
    """A portable agent can select one exact reviewed job under the same workspace authority.

    Construct and retain on the trusted side of agent_connector.Studio. The connector and
    the grant ledger use a single operation:<claim> cost record. No credential, channel
    address or private workspace material is transferred to the personal store.
    """
    accounted_by_grant=True

    def __init__(self,channel,key,*,video=None):
        self.channel=channel
        self.key=key
        self.video=video

    @staticmethod
    def _digest(row,objective):
        from .agent_store import digest
        return digest(dict(text=json.loads(row["data"])["body"],objective=objective))

    def authorize(self,db,actor,digest,now):
        from . import org_expenses
        job=self.channel._job(db,self.key)
        if (job["author"]!=actor or job["state"]!="approved" or job["transfer"]
                or digest!=self._digest(job,org_expenses.current(db))):
            return None
        _,data=self.channel._current(db,job)
        if data["sha256"] and (not isinstance(self.video,bytes) or sha256(self.video).hexdigest()!=data["sha256"]):
            return None
        ticket=uuid4().hex
        # This update and the connector reservation commit in the caller's one write transaction.
        if db.execute("UPDATE org_channel_jobs SET transfer=? WHERE id=? AND transfer IS NULL",
                      (ticket,self.key)).rowcount:
            return ticket

    @staticmethod
    def check_access(db,job,now):
        """Recheck the original portable association at every external write, even on async resume."""
        from . import org_expenses
        active=db.execute("""SELECT o.* FROM org_portable_operations o JOIN org_portable_access a
              ON o.actor=a.actor AND o.identity=a.identity AND o.revision=a.revision
              WHERE o.actor=? AND o.kind='publication' AND o.state='unknown'
              AND json_extract(o.receipt,'$.approval')=? AND a.expires>?
              AND EXISTS(SELECT 1 FROM json_each(a.kinds) WHERE value='publication')""",
              (job["author"],job["transfer"],now)).fetchone()
        _require(active and active["objective"]==org_expenses.current(db)
                 and active["digest"]==Publication._digest(job,active["objective"]),
                 "Refresh the portable member's permission and exact selection.")

    def _match(self,db,fields):
        job=self.channel._job(db,self.key)
        op=db.execute("SELECT * FROM org_portable_operations WHERE operation=? AND kind='publication'",
                      (fields["operation"],)).fetchone()
        _require(op and op["state"]=="unknown" and op["actor"]==job["author"]==fields["actor"]
                 and fields["digest"]==op["digest"]==self._digest(job,op["objective"])
                 and json.loads(op["receipt"])["approval"]==job["transfer"]==fields["approval"],
                 "Check the original publication receipt.")
        return job

    def submit(self,*,text,**fields):
        with self.channel._db() as db:
            job=self._match(db,fields)
            _require(json.loads(job["data"])["body"]==text,"The approved message changed.")
        try:
            self.channel.deliver(self.key,video=self.video,transfer=fields["approval"])
        except ValueError:
            # No grant reservation committed. A new selection needs fresh authorization.
            with self.channel._db(True) as db:
                self._match(db,fields)
                db.execute("""UPDATE org_channel_jobs SET state='held' WHERE id=? AND state='approved'
                              AND claim IS NULL""",(self.key,))
        return self.lookup(**fields)

    def _receipt(self,db,fields):
        job=self._match(db,fields)
        if job["state"] in ("accepted","verified"):
            state="accepted"
        elif job["state"] in ("declined","archived","held"):
            state="refused"
        else:
            return None
        receipt=dict(fields,state=state,reference="channel:"+str(self.key))
        if job["claim"]:
            receipt["usage_ref"]="operation:"+str(job["claim"])
        return receipt

    def lookup(self,**fields):
        # Never dispatch or poll an external account during a connector replay.
        # A custodian can reconcile separately via Channel.observe.
        with self.channel._db() as db:
            return self._receipt(db,fields)

    def verify(self,db,receipt):
        fields={k:receipt[k] for k in ("operation","actor","digest","approval")}
        return receipt==self._receipt(db,fields)
