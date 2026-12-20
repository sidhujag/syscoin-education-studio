"""Owner controls and read models for the Studio organization.

Callers must authenticate the owner first. No instruction or tool result can
operate these controls via a model response.
"""

import hashlib
import json
import re
import time

from . import org_chat, org_runtime
from .org_store import (Conflict, clean, compact, database, event, integer,
                        interrupt, member, settings)


class CitationChanged(Conflict):
    message = "A knowledge reference changed. Review it, then remove it or cite it again."


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[a-z0-9_-]{1,100}",value):
        raise ValueError("Choose a member.")
    return value


def _cursor(query, name):
    value = query.get(name)
    if value is None:
        return None
    if not isinstance(value,str) or not re.fullmatch(r"[1-9][0-9]{0,17}",value):
        raise ValueError("Choose a valid entry.")
    return int(value)


def _bool(value):
    if type(value) is not bool:
        raise ValueError("Make an explicit choice.")
    return value


def _configure(db, ctl, action, data, provider, now, *, hosted_model=None):
    if action=="stop":
        interrupt(db,now)
        if ctl["enabled"]:
            db.execute("""UPDATE org_control SET enabled=0,stopped_at=?,epoch=epoch+1,version=version+1,
                        issue='',next_at=0""",(now,))
            event(db,now,"owner","control","Organization stopped","Memories and queued messages are saved.")
        return {"enabled":False}
    if ctl["enabled"]:
        raise Conflict("Stop first to change how the organization runs.")
    if not hosted_model:
        raise Conflict("Configure a hosted provider before starting.")
    goal = clean(data.get("goal",ctl["goal"]),1200,"direction")
    if hosted_model and action=="start":
        limit = integer(data.get("budget"),1,10000,"hosted 24-hour call budget")
    else:
        limit = integer(data.get("budget",ctl["budget"]),0,10000,"optional limit")
    reserve = integer(data.get("reserve",ctl["reserve"] if limit else 0),0,limit,"reserved calls")
    staffing = _bool(data.get("staffing",bool(ctl["staffing"])))
    testnet = _bool(data.get("testnet",bool(ctl["testnet"])))
    start = action=="start"
    db.execute("""UPDATE org_control SET epoch=epoch+1,version=version+1,enabled=?,goal=?,budget=?,reserve=?,
               staffing=?,testnet=?,next_at=0,started_at=CASE WHEN ? THEN ? ELSE started_at END,
               failures=0,issue=''""",(start,goal,limit,reserve,staffing,testnet,start,now))
    if start:
        from . import org_capacity,org_experiments
        org_experiments.install(db)
        org_capacity.start(db, data["concurrency"], now,
                           deployment=data["_deployment"],ceiling=data["_ceiling"])
        # A fresh hosted team takes routine internal decisions up to Aster.
        # Keep any deliberate prior delegation setting across restarts.
        db.execute("INSERT OR IGNORE INTO org_decision_policy(id,enabled,revision) VALUES(1,1,1)")
        db.execute("""CREATE TABLE IF NOT EXISTS org_api_start(
            id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL,
            model TEXT NOT NULL, budget INTEGER NOT NULL CHECK(budget BETWEEN 1 AND 10000))""")
        db.execute("INSERT OR REPLACE INTO org_api_start VALUES(1,?,?,?)",
                   (ctl["epoch"]+1,hosted_model,limit))
        db.execute("UPDATE org_minds SET next_at=0 WHERE id='coordinator'")
    event(db,now,"owner","control","Organization started" if start else "Direction saved",goal,
          peer="coordinator",notify=start)
    return {"enabled":start}


def _modify(db, ctl, data, provider, now, *, hosted_model=None, cloud_engineering=False,
            validate_previews=None, directory_text=None):
    action = data.get("action")
    from . import org_founder
    if action != "stop" and org_founder.independent(db):
        if action in ("start", "configure"):
            raise Conflict("These agents run privately. Use shared work to change the team’s goal or access.")
        if org_founder.pending(db):
            raise Conflict("The first coordinator must accept your Shared work invitation before you can send work.")
    if action in ("code_issue","review_code","cancel_coding","close_improvement") and not cloud_engineering:
        raise Conflict("That action is unavailable on the hosted worker.")
    if action=="chat_seen":
        return org_chat.seen(db,data)
    if action=="research_scope":
        from . import org_research
        return org_research.owner(db,now,data)
    if action=="decision":
        from . import org_decisions
        return org_decisions.owner_answer(db,now,data)
    from . import org_groups
    if action in org_groups.OWNER_ACTIONS:
        return org_groups.owner(db,now,data)
    if action in ("create_group","add_group","remove_group"):
        return org_chat.change(db,now,data)
    if action=="group_message":
        if "share_previews" not in data:
            return org_chat.post(db,now,data,directory_text=directory_text)
        if data["share_previews"] is not True or "analyze" in data or not validate_previews:
            raise ValueError("Only image previews and silent video stills can be shared in channels.")
        from . import org_channel_media
        validate_previews(data.get("media"))
        post = org_chat.post(db,now,data,directory_text=directory_text)
        org_channel_media.share(db,post["event_id"])
        return post
    from . import org_coding
    if action=="close_improvement":
        from . import org_improve
        if hosted_model and not db.execute("""SELECT 1 FROM org_cloud_jobs
                WHERE job_id=? AND repo=?""",(data.get("job_id"),org_improve.REPO)).fetchone():
            raise Conflict("Select a hosted Studio assignment.")
        return org_improve.close(db,now,data)
    if action in ("start","stop","configure"):
        result = _configure(db,ctl,action,data,provider,now,hosted_model=hosted_model)
        org_coding.expire(db,now)
        return result
    if action in ("code_issue","cancel_coding","review_code"):
        return org_coding.act(db,ctl,data,provider,now,hosted_model=hosted_model)
    if action=="message":
        target=member(db,_id(data.get("member_id")))
        body = clean(data["body"],1200,"message")
        recipient=target["id"]
        direct=data.get("direct",False)
        if type(direct) is not bool:
            raise ValueError("Choose a delivery mode.")
        from . import org_arrival_mail, org_delivery
        independent = recipient in org_arrival_mail.external(db)
        if independent:
            if direct:
                raise Conflict("Send a normal message. This member’s own worker checks it when shared work is open.")
            if "analyze" in data:
                raise Conflict("This member’s worker can see supported previews only. Remove the original file request.")
            if "media" in data:
                from . import org_arrival_media
                if ("meet_reference" in data or not validate_previews
                        or not org_arrival_media.available(db,recipient)):
                    raise Conflict("Check preview support or send a private text message.")
                validate_previews(data["media"])
            if "meet_reference" in data:
                from . import org_meet_chat, org_voice_access
                call=org_meet_chat._visit(db,recipient,now,data["meet_reference"])
                if not call or not org_voice_access.current(db,call,call["deployment"]):
                    raise Conflict("Check this member's current Meet visit or send plain text.")
            org_arrival_mail._text(body,1200)
            if org_delivery._references(dict(sender="owner",body=body)):
                raise Conflict("Describe the item without a Studio reference.")
        if direct and (not hosted_model or ctl["enabled"]):
            raise Conflict("Check the team status before sending.")
        title = "Owner direction"
        ident = event(db,now,"owner",action,title,body,peer=recipient,notify=not direct,
                      reply_to=org_chat.reply_target(db,now,"dm:"+recipient,data))
        if independent and "media" in data:
            org_arrival_media.mark(db,ident)
        if "meet_reference" in data and not ("media" in data or "analyze" in data):
            from . import org_meet_chat
            org_meet_chat.queue(db,now,recipient,ident,data["meet_reference"])
        if direct:
            # Never let Start automatically process a conversational message,
            # even if the browser closes between saving and requesting a reply.
            from . import cloud_direct
            cloud_direct.register(db,ident)
            return {"event_id":ident}
        # event() woke this recipient. _ready admits that owner request early
        # without letting a second worker skip the ordinary schedule.
        return {"event_id":ident}
    raise ValueError("Unknown owner action.")


def act(swarm, data, *, now=None, validate_previews=None):
    now = int(time.time() if now is None else now)
    request = data.get("request_id")
    if not isinstance(request,str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}",request):
        raise ValueError("Use a stable request ID.")
    digest = hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()
    if data.get("action") == "calculation_check":
        from . import org_repairs
        checked = org_repairs.prepare_owner(swarm.db_path, data)
    with database(swarm.db_path,write=True) as db:
        existing = db.execute("SELECT * FROM org_receipts WHERE request_id=?",(request,)).fetchone()
        if existing:
            if existing["digest"]!=digest:
                raise Conflict("Use a new request ID for a different action.")
            return json.loads(existing["response"])
        directory_text = None
        if "citations" in data:
            from . import org_library_view
            if data.get("action") not in ("message","group_message","steer"):
                raise ValueError("Citations belong to messages.")
            try:
                directory_text = org_library_view.check_citations(db, now, data.get("body"), data["citations"])
            except Conflict:
                raise CitationChanged(CitationChanged.message) from None
        ctl = settings(db)
        if type(data.get("version")) is not int or (
                ctl["version"] != data["version"] and data.get("action") not in ("cancel_coding",)):
            raise Conflict("The organization changed. Review the latest state before trying again.")
        hosted_model = org_runtime.api_model(swarm)
        cloud_engineering = getattr(swarm,"org_cloud_engineering",False) is True
        if hosted_model and data.get("action")=="start":
            ceiling = getattr(swarm,"org_parallelism",1)
            count = data.get("concurrency",min(2,ceiling))
            if type(count) is not int or not 1 <= count <= ceiling:
                raise ValueError("Choose a valid number of simultaneous turns.")
            data = dict(data,concurrency=count,_deployment=getattr(swarm,"org_deployment",""),_ceiling=ceiling)
        if hosted_model and cloud_engineering and data.get("action")=="code_issue" and not org_runtime.api_authorized(db,swarm):
            raise Conflict("Start the hosted organization before assigning work.")
        if data.get("action") == "calculation_check":
            result = org_repairs.owner(db, now, data, checked)
        elif data.get("action")=="resume_turn":
            from . import org_dispatch
            if not org_runtime.api_authorized(db,swarm):
                raise Conflict("Start the organization before resuming this member.")
            result=org_dispatch.resume(db,now,data)
        elif data.get("action")=="steer" and hosted_model and cloud_engineering:
            from . import org_steering
            if not org_runtime.api_authorized(db,swarm):
                raise Conflict("This task is no longer active.")
            result=org_steering.queue(db,now,"owner",data.get("task_id"),data.get("body"),
                                      actor=_id(data.get("member_id")))
        else:
            result = _modify(db,ctl,data,swarm.model_provider,now,hosted_model=hosted_model,
                             cloud_engineering=cloud_engineering, validate_previews=validate_previews,
                             directory_text=directory_text)
            if hosted_model and data.get("action")=="start":
                from . import org_routes
                org_routes.approve(db,swarm,data.get("inference_routes"))
        if data.get("action") in ("message","group_message") and "analyze" in data:
            from . import cloud_understand
            cloud_understand.install_grant(db,now,swarm,data,result["event_id"])
        response = {**result, "ok":True,"version":settings(db)["version"]}
        db.execute("INSERT INTO org_receipts VALUES(?,?,?,?)",(request,digest,compact(response),now))
        return response
