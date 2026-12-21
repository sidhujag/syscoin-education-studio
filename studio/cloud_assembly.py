"""A one-time operator launch. Joining, placement and regular work have separate authority."""
from contextlib import closing
from hashlib import sha256
import hmac
import json
import secrets
import sqlite3
import time

from . import cloud_direct, cloud_vault, model, org_arrivals, org_clean_start, org_formation
from . import org_runtime, org_shared_work, org_store as store

MAX_CALLS = 3
_WINDOW = 1800
_CHANGED = "The roster, worker or approval changed. Refresh the team before trying again."
_RECEIPT = "Aster's last request has no confirmed result. Check the original provider receipt."
_TABLE = """CREATE TABLE IF NOT EXISTS org_assembly(
    batch TEXT PRIMARY KEY, state TEXT NOT NULL, created INTEGER NOT NULL, version INTEGER NOT NULL,
    roster TEXT NOT NULL, build TEXT NOT NULL, model TEXT NOT NULL, revision INTEGER NOT NULL,
    cap INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, turn INTEGER, lease TEXT NOT NULL DEFAULT '',
    deadline INTEGER NOT NULL DEFAULT 0, issue TEXT NOT NULL DEFAULT '', plan TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '', reorganize INTEGER NOT NULL DEFAULT 0,
    considered INTEGER NOT NULL DEFAULT 0, synced INTEGER NOT NULL DEFAULT 0,
    activity TEXT NOT NULL DEFAULT '')"""


def current(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_assembly'").fetchone():
        return db.execute("SELECT * FROM org_assembly ORDER BY created DESC,rowid DESC LIMIT 1").fetchone()


def _people(db):
    # Transfer public biographies alone. The applicant identity controls its
    # own keys, instructions and memories in a separate personal store.
    return [dict(member=key,name=name,role=role,region=region or "Global",
                 qualifications=interests or role,introduction=style or interests or name)
            for key,name,role,region,style,interests in db.execute("""SELECT id,name,role,region,personality,interests
            FROM org_members m WHERE active AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)
            ORDER BY id""")]


def _roster(db):
    ctl=store.settings(db)
    roles=list(map(tuple,db.execute("""SELECT id,parent_id,sector,rank,created_at FROM org_members
        WHERE active ORDER BY id""")))
    # Bind both sides of a conversation, including stopped replies. Formation
    # itself only records a turn until the new team is committed.
    message=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
    return sha256(store.compact([ctl["version"],ctl["epoch"],ctl["goal"],ctl["budget"],
                                 ctl["staffing"],roles,_people(db),message]).encode()).hexdigest()


def enrolling(db,batch):
    r=current(db)
    ctl=store.settings(db)
    return bool(r and r["batch"]==batch and r["state"]=="enrolling" and not ctl["enabled"]
                and ctl["version"]==r["version"] and _roster(db)==r["roster"]
                and org_clean_start.activity(db)==r["activity"])


def _identity(service):
    route=service.vault.metadata()
    return service.config.deployment,service.config.model,route["revision"],bool(route["configured"])


def _guard(db,now,identity,*,publishing=False):
    ctl=store.settings(db)
    if ctl["enabled"]:
        return "Stop routine work before forming a new team."
    if not ctl["staffing"]:
        return "Team changes are off."
    if not identity[-1] or not all(identity[:2]):
        return "Connect the host’s model first."
    if not 1<=len(_people(db))<=100:
        return "Use a pool of 1 to 100 full members."
    if not publishing and ctl["budget"] and org_runtime.allowance(db,now)["calls"]>=ctl["budget"]:
        return "No hosted calls are available in the current allowance."
    if db.execute("SELECT 1 FROM org_turns WHERE status IN ('preparing','working')").fetchone():
        return "Wait for the current request to finish."
    try:
        org_clean_start.check(db,now)
    except store.Conflict as exc:
        return str(exc)
    return ""


def _eligible(db,row,identity,now):
    ctl=store.settings(db)
    return bool(identity[-1] and tuple(row[k] for k in ("build","model","revision"))==identity[:3]
                and not ctl["enabled"] and ctl["staffing"] and ctl["version"]==row["version"]
                and row["created"]<=now<row["created"]+_WINDOW and row["roster"]==_roster(db)
                and org_clean_start.activity(db)==row["activity"])


def _sharing(service,db,row):
    ctl=store.settings(db)
    state=org_shared_work.summary(db,ctl)
    editable=not ctl["enabled"] and not db.execute(
        "SELECT 1 FROM org_turns WHERE status IN ('preparing','working')").fetchone()
    available=not row or row["state"]=="active"
    # No model account, replacement roster or paid call is needed for
    # owner-authorized exchange. Pending formation has its own consent.
    path=service.swarm.db_path
    namespace=path.record_namespace if hasattr(path,"record_namespace") else str(path)
    data=store.compact(["access",namespace,
                        row["batch"] if row else "",ctl["version"],state])
    preview=hmac.new(cloud_vault._material(service.config.encryption),data.encode(),sha256).hexdigest()
    return dict(state,can_change=available,can_edit_goal=bool(available and editable),
                preview=preview if available else "")


def _access(service,db,now,identity,old,data):
    access=old["access"]
    if (set(data)!={"action","preview","enabled","goal"} or type(data["enabled"]) is not bool
            or not access["can_change"] or not isinstance(data["preview"],str)
            or not data["preview"].isascii() or not hmac.compare_digest(data["preview"],access["preview"])):
        raise store.Conflict("Refresh shared work before changing it.")
    goal=store.clean(data["goal"],1200,"shared goal")
    if goal!=access["goal"] and (not data["enabled"] or not access["can_edit_goal"]):
        raise store.Conflict("Pause hosted work before changing the shared goal.")
    if old["state"]=="new" and not data["enabled"]:
        raise store.Conflict("Open shared work before pausing it.")
    if (access["explicit"] and data["enabled"]==access["enabled"] and goal==access["goal"]):
        return old
    org_shared_work.change(db,now,goal,data["enabled"])
    if old["state"]=="new":
        db.execute(_TABLE)
        org_arrivals.install(db)
        db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap,synced)
            VALUES(?,'active',?,?,'existing','','',0,0,1)""",
            (secrets.token_hex(16),now,store.settings(db)["version"]))
    return _status(service,db,now,identity)


def _status(service,db,now,identity):
    row=current(db)
    batch=row["batch"] if row else ""
    state=row["state"] if row else "new"
    result=dict(state=state,batch=batch,hosted=len(_people(db)),model=identity[1],cap=MAX_CALLS,
                reason="",issue=row["issue"] if row else "",preview="",invite=False,
                access=_sharing(service,db,row))
    if row:
        counts=db.execute("""SELECT count(*) FILTER(WHERE submitted>0),
            count(*) FILTER(WHERE state='placed'),count(*) FILTER(WHERE state='declined'),
            count(*) FILTER(WHERE state='submitted') FROM org_arrivals WHERE batch=?""",(batch,)).fetchone()
        result.update(zip(("submitted","placed","declined","pending"),counts))
        if state=="active":
            from . import cloud_email_invites, org_peer_compute
            result["compute"]=org_peer_compute.owner(db,now,deployment=identity[0])
            result["invite"]=bool(store.settings(db)["staffing"])
            result["email"]=cloud_email_invites.status(service,db,now,batch)
            if row["roster"]=="existing":
                from . import org_arrival_mail, org_founder
                outside=org_arrival_mail.external(db)
                people=_people(db)
                result.update(preserved=True,placed=len(people),
                              hosted=sum(person["member"] not in outside for person in people))
                org_founder.status(db,now,result)
                return result
            result["hosted"],result["placed"]=db.execute("""SELECT count(*) FILTER (WHERE a.sponsor!=''),count(*)
                FROM org_arrivals a JOIN org_members m ON a.member=m.id
                WHERE a.batch=? AND a.state='placed' AND m.active""",(batch,)).fetchone()
            return result
        if state not in ("held","new") or row["issue"]==_RECEIPT:
            return result
    publish=bool(row and row["plan"] and row["roster"]==_roster(db)
                 and tuple(row[k] for k in ("build","model","revision"))==identity[:3])
    issue=_guard(db,now,identity,publishing=publish)
    if issue:
        result["issue"]=issue
        return result
    if row:
        result["reason"]="retry"
    # Before the first Start there is no routine budget. The fresh, explicit
    # approval below is limited to this one formation, just like Reply now.
    limit=store.settings(db)["budget"]
    remain=limit-org_runtime.allowance(db,now)["calls"] if limit else MAX_CALLS
    result["cap"]=0 if publish else min(MAX_CALLS,remain)
    if publish:
        result["publish_only"]=True
    result["goal"]=store.settings(db)["goal"]
    data=store.compact(["form",service.swarm.db_path.record_namespace,_roster(db),org_clean_start.activity(db),identity,
                        result["cap"],batch,row["created"] if row else 0,row["turn"] if row else None])
    result["preview"]=hmac.new(cloud_vault._material(service.config.encryption),data.encode(),sha256).hexdigest()
    return result


def status(service):
    identity=_identity(service)
    with store.database(service.swarm.db_path) as db:
        return _status(service,db,int(time.time()),identity)


def resource_control(db,now,data,*,deployment):
    """One batch-bound action after owner reauthentication under studio_controls."""
    from . import org_founder, org_peer_compute, org_peer_resources
    row=current(db)
    if (not row or row["state"]!="active" or row["batch"]!=data.get("batch")
            or org_founder.pending(db)):
        raise store.Conflict(_CHANGED)
    action=data.get("action")
    if action in ("compute_inspect","resource_inspect") and set(data)=={"action","batch","id"}:
        if action=="resource_inspect":
            return org_peer_resources.inspect(db,now,None,data["id"])
        return org_peer_compute.inspect(db,now,data["id"],deployment=deployment)
    if action in ("compute_grant","compute_revoke"):
        fields={k:v for k,v in data.items() if k!="batch"}
        fields["action"]=action.removeprefix("compute_")
        return org_peer_compute.decide(db,now,fields,deployment=deployment)
    if (action in ("resource_restrict","resource_restore")
            and set(data)=={"action","batch","id","operation","reason"}):
        return org_peer_resources.restrict(db,None,now,data["id"],data["operation"],data["reason"],
                                           restore=action=="resource_restore")
    raise ValueError(_CHANGED)


def change(service,data,*,authorize):
    """Queue only. The Vercel function never creates an agent or calls a provider."""
    with service.pool.connection() as pg:
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
        identity=_identity(service)
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(time.time())
            if authorize() is not True:
                raise PermissionError()
            old=_status(service,db,now,identity)
            if old.get("founder_pending"):
                from . import org_founder
                result=org_founder.change(service,db,now,old,data)
                return dict(_status(service,db,now,identity),**result)
            if "founder" in data or "founder_revision" in data:
                raise store.Conflict(_CHANGED)
            if data.get("action")=="access":
                return _access(service,db,now,identity,old,data)
            action=data.get("action")
            if action in ("compute_grant","compute_revoke","compute_inspect","resource_restrict","resource_restore"):
                receipt=resource_control(db,now,data,deployment=identity[0])
                extra={"inspection":receipt} if action=="compute_inspect" else {}
                return dict(_status(service,db,now,identity),**extra)
            from . import cloud_email_invites
            if data.get("action") in cloud_email_invites.ACTIONS:
                return cloud_email_invites.change(service,db,now,old,data)
            if data.get("action")=="invite" and set(data)=={"action","batch"}:
                if not old["invite"] or data["batch"]!=old["batch"]:
                    raise store.Conflict(_CHANGED)
                return dict(invitation=org_arrivals.invite(db,now,batch=old["batch"]),expires=now+org_arrivals.TTL)
            if (set(data)!={"action","preview"} or data["action"]!="form" or not old["preview"]
                    or not isinstance(data["preview"],str) or not data["preview"].isascii()
                    or not hmac.compare_digest(data["preview"],old["preview"])):
                raise store.Conflict(_CHANGED)
            db.execute(_TABLE)
            org_arrivals.install(db)
            row=current(db)
            # Owner consent covers the material that will be removed. A saved
            # chart can still be used after a fresh approval of the cleanup.
            activity=org_clean_start.activity(db)
            if row and row["roster"]==_roster(db):
                # Enrollment and signed submissions survive a confirmed refusal.
                # Do not generate fresh identities on an explicit retry.
                if old.get("publish_only"):
                    db.execute("""UPDATE org_assembly SET state='review',created=?,lease='',deadline=0,issue='',
                        activity=? WHERE batch=?""",(now,activity,row["batch"]))
                else:
                    db.execute("""UPDATE org_assembly SET state='enrolling',created=?,build=?,model=?,revision=?,cap=?,
                        lease='',deadline=0,issue='',attempts=0,turn=NULL,plan='',answer='',activity=? WHERE batch=?""",
                        (now,*identity[:3],old["cap"],activity,row["batch"]))
            else:
                db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap,activity)
                    VALUES(?,'enrolling',?,?,?,?,?,?,?,?)""",(secrets.token_hex(16),now,store.settings(db)["version"],
                      _roster(db),*identity[:3],old["cap"],activity))
            return _status(service,db,now,identity)


def due(db,service,now):
    row=current(db)
    if row and row["state"]=="active":
        return not row["synced"] and row["deadline"]<=now
    return bool(row and row["state"] in ("enrolling","planning","review") and
                (row["deadline"]<=now or row["created"]+_WINDOW<=now) and
                (row["build"]==service.config.deployment or row["created"]+_WINDOW<=now))


def _hold(db,batch,issue):
    db.execute("UPDATE org_assembly SET state='held',issue=?,deadline=0,lease='' WHERE batch=?",(issue,batch))


def _matches(row,batch,lease):
    return row and row["batch"]==batch and row["lease"]==lease


def _claim(service,clock):
    identity=_identity(service)
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if not due(db,service,now):
            return
        row=current(db)
        batch=row["batch"]
        if row["state"]=="active":
            db.execute("UPDATE org_assembly SET deadline=? WHERE batch=?",(now+60,batch))
            return batch,None,"active",()
        if row["state"]=="planning":
            turn=db.execute("SELECT * FROM org_turns WHERE id=?",(row["turn"],)).fetchone()
            if turn and turn["status"] in ("preparing","working"):
                org_runtime._receipt(db,turn["id"],now,None,"interrupted","Team formation interrupted",
                                     unspent=not turn["charged"],uncertain=bool(turn["charged"]))
            if not turn or turn["charged"]:
                _hold(db,batch,_RECEIPT)
                return
            db.execute("UPDATE org_assembly SET state='enrolling',turn=NULL WHERE batch=?",(batch,))
            row=current(db)
        if not _eligible(db,row,identity,now):
            _hold(db,batch,_CHANGED)
            return
        lease=secrets.token_hex(16)
        db.execute("UPDATE org_assembly SET lease=?,deadline=? WHERE batch=?",(lease,now+300,batch))
        return batch,lease,row["state"],_people(db)


def _plan(service,batch,lease,clock):
    from . import org_dispatch
    swarm=service.swarm
    identity=_identity(service)
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=current(db)
        if not _matches(row,batch,lease):
            return
        if not _eligible(db,row,identity,now) or row["deadline"]<=now:
            _hold(db,batch,_CHANGED)
            return
        if problem:=_guard(db,now,identity) or cloud_direct._space(db,swarm,now):
            _hold(db,batch,problem)
            return
        if row["attempts"]>=row["cap"]:
            _hold(db,batch,"Aster could not complete a valid reporting chart within the allowance.")
            return
        packet=org_formation.packet(db,batch,now)
        spec=org_formation.schema(db,batch,now)
        if row["answer"]:
            packet["revision_request"]=row["answer"]
        ctl=store.settings(db)
        org_dispatch.install(db)
        key,_,_=org_runtime._reserve(db,ctl,"coordinator",now,model=identity[1],
                                      reasoning=("medium","Team formation"))
        db.execute("""UPDATE org_assembly SET state='planning',turn=?,deadline=?,issue='' WHERE batch=?""",
                   (key,now+org_runtime.LEASE,batch))
        from . import cloud_sponsor
        sponsor=cloud_sponsor.turn(db,key,"coordinator","studio",identity[1])

    def before_send():
        if swarm.org_shutdown.is_set():
            return False
        with service.pool.connection() as pg:
            pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
            current_identity=_identity(service)
            with store.database(swarm.db_path,write=True) as db:
                at=int(clock())
                r=current(db)
                if (not _matches(r,batch,lease) or r["state"]!="planning" or r["turn"]!=key
                        or r["attempts"]>=r["cap"] or not _eligible(db,r,current_identity,at)
                        or r["deadline"]<=at or cloud_direct._space(db,swarm,at,before=key)
                        or org_formation.packet(db,batch,at)!=
                           {k:v for k,v in packet.items() if k!="revision_request"}):
                    return False
                if not db.execute("""UPDATE org_turns SET charged=1,status='working',sent_at=?
                    WHERE id=? AND status='preparing' AND deadline>? AND charged=0""",(at,key,at)).rowcount:
                    return False
                db.execute("UPDATE org_assembly SET attempts=attempts+1 WHERE batch=?",(batch,))
        return True

    result=usage=None
    uncertain=True
    unsent=False
    try:
        request=org_runtime.api_request(swarm,sponsor,key=key,clock=clock)
        result,usage=request("organization_turn",identity[1],packet,spec,org_formation.INSTRUCTIONS,
                             output_tokens=12000,timeout=230,effort="medium",before_send=before_send)
    except model.StepError as exc:
        usage=exc.usage
        uncertain=exc.uncertain
        unsent=exc.unspent and not uncertain
    except Exception:
        pass
    current_identity=_identity(service)
    with store.database(swarm.db_path,write=True) as db:
        at=int(clock())
        r=current(db)
        turn=db.execute("SELECT * FROM org_turns WHERE id=?",(key,)).fetchone()
        if not turn:
            return
        charged=bool(turn["charged"])
        # A definite HTTP rejection can omit token counts. Keep it in the
        # ledger, but let the owner explicitly retry after resolving it.
        unknown=charged and usage is None and uncertain
        org_runtime._receipt(db,key,at,usage,"completed" if result and charged else "failed",
                             "Team formation",unspent=not charged or unsent,uncertain=unknown)
        if not _matches(r,batch,lease):
            return
        if unknown:
            _hold(db,batch,_RECEIPT)
        elif (not charged or not result or turn["status"]!="working" or r["deadline"]<=at or
              not _eligible(db,r,current_identity,at)):
            _hold(db,batch,"No chart was applied. Check the hosted model, current team and call allowance.")
        else:
            try:
                if org_formation.packet(db,batch,at)!={k:v for k,v in packet.items() if k!="revision_request"}:
                    raise store.Conflict(_CHANGED)
                org_formation.validate(db,batch,at,result)
            except store.Conflict:
                _hold(db,batch,_CHANGED)
            except ValueError as exc:
                # Only a settled inference that actually returned a chart can
                # be revised. An unconfirmed send is never attempted twice.
                if r["attempts"]<r["cap"]:
                    db.execute("""UPDATE org_assembly SET state='enrolling',lease='',deadline=0,answer=?
                        WHERE batch=?""",(str(exc)[:250],batch))
                else:
                    _hold(db,batch,"Aster could not finish a valid chart. "+str(exc)[:200])
            else:
                db.execute("""UPDATE org_assembly SET state='review',plan=?,answer='',lease='',deadline=0
                    WHERE batch=?""",(store.compact(result),batch))


def _publish(service,batch,lease,clock):
    """Swap the new SQLite image, enrollment receipts and chart in a single PostgreSQL commit."""
    from . import pg_workspace
    workspace=service.swarm.db_path
    with service.pool.connection() as pg:
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
        identity=_identity(service)
        revision,digest,image=workspace._load(pg,True,False)
        with closing(sqlite3.connect(":memory:")) as old, closing(sqlite3.connect(":memory:")) as db:
            old.deserialize(image)
            old.row_factory=sqlite3.Row
            now=int(clock())
            row=current(old)
            if not _matches(row,batch,lease):
                return
            if not _eligible(old,row,identity,now) or row["state"]!="review" or not row["plan"]:
                raise store.Conflict(_CHANGED)
            db.deserialize(org_clean_start.build(old,now))
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN")
            outcome=org_formation.apply(db,batch,now,json.loads(row["plan"]))
            db.execute("UPDATE org_control SET epoch=epoch+1 WHERE id=1")
            db.execute("""UPDATE org_assembly SET state='active',issue='',lease='',deadline=0,plan='',
                          answer='',considered=(SELECT coalesce(max(id),0) FROM org_arrivals)
                          WHERE batch=?""",(batch,))
            store.event(db,now,"coordinator","progress","Team formed",
                        f"Aster placed {outcome['active']} members. Routine work is stopped.")
            if (db.execute("PRAGMA foreign_key_check").fetchone() or store.settings(db)["enabled"]
                    or db.execute("PRAGMA integrity_check").fetchone()[0]!="ok"):
                raise store.Conflict("The new team could not be verified.")
            db.commit()
            # These are the attachments of the old conversations. Keep only
            # their tombstones, so a delayed upload retry cannot resurrect one.
            # Leave unsubmitted browser drafts to their normal expiry.
            pg.execute("UPDATE studio_media SET size=0,preview=%s WHERE event_id IS NOT NULL AND size>0",
                       (b"",))
            pg.execute("""DELETE FROM studio_media_chunk WHERE id IN
                          (SELECT id FROM studio_media WHERE event_id IS NOT NULL)""")
            if pg_workspace._persist(pg,image,db.serialize(),revision+1,prior_digest=digest):
                # A complete image swap bypasses Workspace.database's change collector.
                from . import cloud_updates
                cloud_updates.publish(pg, getattr(workspace, "record_namespace", None), "all", {})


def tick(service,*,clock=time.time):
    claim=_claim(service,clock)
    if not claim:
        return
    batch,lease,state,people=claim
    if state=="active":
        # Per-agent receipts live outside the workspace. A lost acknowledgement
        # is safe to reconcile after a worker restart, without another model call.
        from . import cloud_arrival_host
        result=cloud_arrival_host.sync(service,batch,clock=clock)
        if not result["missing"]:
            with store.database(service.swarm.db_path,write=True) as db:
                db.execute("UPDATE org_assembly SET synced=1,deadline=0 WHERE batch=? AND state='active'",(batch,))
        return
    try:
        if state=="review":
            _publish(service,batch,lease,clock)
        else:
            from . import cloud_arrival_host
            result=cloud_arrival_host.prepare(service,batch,people,clock=clock,lease=lease)
            if result["missing"] or result["submitted"]!=len(people):
                raise store.Conflict("Wait for every invited worker to finish applying.")
            _plan(service,batch,lease,clock)
    except Exception as exc:
        with store.database(service.swarm.db_path,write=True) as db:
            row=current(db)
            if _matches(row,batch,lease):
                if row["state"]=="planning":
                    # Preserve the send fence until the original ticket is settled.
                    raise
                _hold(db,batch,str(exc) if isinstance(exc,store.Conflict) else
                      "The agent host could not complete setup. The original team is still in place.")


def _shared_topic(db, now, request, *, media=None):
    """A read-only preflight. The final exchange must still verify the signed request."""
    from . import agent_history, org_agent_library, org_arrival_mail, org_peer_dialogue, org_peer_resources
    fields, _, _ = org_arrivals._verified(db, request)
    team = current(db)
    if not team or team["state"] != "active":
        return ""
    row = db.execute("""SELECT * FROM org_arrivals WHERE reference=? AND batch=?
        AND identity=? AND public_key=? AND serial<? AND sponsor='' AND state='placed'""",
        (fields["reference"], team["batch"], fields["identity"], fields["public_key"], fields["serial"])).fetchone()
    if not row or org_arrivals._state(db, row) != "placed":
        return ""
    actor, action, data = row["member"], fields["action"], fields["data"]
    scope, grants = org_agent_library._access(db, now, actor)
    permit = grants["knowledge"]
    if not permit or scope._arrivals.get(actor) != (fields["identity"], fields["reference"], "placed"):
        return ""
    query = agent_history.topic(action, data)
    if query.startswith("@") or not org_peer_dialogue.reference_safe(query):
        return ""
    if action == "resource":
        if (set(data) != {"action", "grant", "purpose", "query", "ids"}
                or data["grant"] != permit or data["ids"] != []):
            return ""
        org_peer_resources._purpose(data["purpose"])
    elif db.execute("""SELECT 1 FROM org_turns WHERE member_id=? AND deadline>?
            AND status IN ('preparing','working')""", (actor, now)).fetchone():
        return ""
    if action in ("history", "poll"):
        data, _ = agent_history.verify_intent(request)
    if action in ("poll", "deliver"):
        expected = {"event", "source", "lookup"}
        if action == "deliver":
            expected.update(("body", "check"))
            if "recall" in data:
                expected.update(("recall", "recall_check"))
        if set(data) != expected:
            return ""
        if action == "deliver":
            if not org_arrivals._hex(data["check"], 64):
                return ""
            body = org_arrival_mail._text(data["body"], 1200, optional=True)
        who = store.member(db, actor)
        event = store.integer(data["event"], 1, 2**63-1, "a message")
        msg = org_arrival_mail._question(db, now, who, row, org_shared_work.access(db), event, data, media=media)
        context = dict(you={"id":actor}, messages=[msg])
        if (msg["sender"] != "owner" or msg["kind"] != "message"
                or org_peer_dialogue._scope(db, who, context, now) != "owner"):
            return ""
        if action == "deliver" and "recall" in data:
            from . import org_arrival_context
            org_arrival_context.check_recall(db, now, who, row, msg, data, body, media=media)
    return query


def _query_vector(service, request):
    from . import agent_history, org_agent_library, org_arrival_media
    try:
        # Ordinary mail, filters and exact references need no extra transaction.
        topic = agent_history.topic(request.get("action"), request.get("data"))
        if not topic or org_agent_library.citation(topic.removeprefix("@guides:").strip()):
            return None
        with store.database(service.swarm.db_path) as db:
            query = _shared_topic(db, int(time.time()), request,
                                  media=org_arrival_media.Previews(service.swarm.db_path, request.get("data")))
    except ValueError:
        # Let the normal exchange handle denials and committed receipt retries.
        return None
    if not query:
        return None
    try:
        # Loading and encoding must never hold a workspace connection or lock.
        index = getattr(service.swarm, "org_index", None)
        if index is None:
            from . import cloud_voice
            index = cloud_voice._voice_index()
        return index.query(query) if index is not None else None
    except Exception:
        return None  # Local encoding is optional. Keep lexical search available.


def exchange(service,request):
    from functools import partial
    from . import cloud_email_invites, org_arrival_mail, org_arrival_media
    if not isinstance(request,dict):
        raise ValueError()
    if request.get("action") == "apps":
        from . import cloud_apps
        return cloud_apps.signed(service, request)
    vector = _query_vector(service, request)
    with store.database(service.swarm.db_path,write=not org_arrivals.read_only(request)) as db:
        row=current(db)
        if not row or row["state"]!="active":
            raise ValueError()
        media = org_arrival_media.Previews(service.swarm.db_path, request.get("data"))
        return cloud_email_invites.exchange(service,db,int(time.time()),row["batch"],request,
                                            handler=partial(org_arrival_mail.handle,media=media,service=service),
                                            vector=vector)


async def endpoint(request,get_service):
    """Server-to-server, signed by the applying identity. Never authorize via a portal session."""
    from starlette.concurrency import run_in_threadpool
    from .cloud import _invalid, _unique, error, response
    header=request.headers
    if (request.method!="POST" or request.query_params.multi_items()!=[("op","arrival")]
            or len(header.getlist("host"))!=1 or any(name in header for name in
                ("cookie","authorization","origin","x-studio-request","sec-fetch-site"))):
        return error(403,"Use the agent client.")
    if (header.getlist("content-encoding") not in ([],["identity"])
            or len(header.getlist("content-type"))!=1
            or header["content-type"].split(";")[0].lower().strip()!="application/json"):
        return error(415,"Use an uncompressed JSON request.")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>32768:
            return error(413,"Request too large.")
        raw.extend(chunk)
    try:
        packet=json.loads(raw.decode("utf-8"),parse_constant=_invalid,object_pairs_hook=_unique)
        if not isinstance(packet,dict):
            raise ValueError()
    except (ValueError,RecursionError):
        return error(400,"Invalid request.")
    try:
        service=await run_in_threadpool(get_service)
        if "https://"+header["host"].lower() not in (service.config.origin,service.config.alias):
            return error(403,"Use the original Studio address.")
        return response(await run_in_threadpool(exchange,service,packet))
    except store.Conflict:
        return error(409,"Check your current Studio placement.")
    except (ValueError,RecursionError,PermissionError,TypeError):
        return error(403,"Check the signed request and original application.")
    except Exception:
        return error(503,"Studio is unavailable.")
