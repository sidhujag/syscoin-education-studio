"""Owner controls and read models for the Studio organization.

Callers must authenticate the owner first. No instruction or tool result can
operate these controls via a model response.
"""

import hashlib
import json
import re
import time
from . import org_decisions

from . import org_chat, org_direction, org_brain as brain, org_growth, org_knowledge as knowledge, org_runtime, org_work, org_readers, org_projects, org_room
from .org_store import (DAY, Conflict, clean, compact, database, event, hire, init, integer,
                        interrupt, member, remember, retire, settings)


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


def _members(db, now, key=None):
    query = """SELECT m.id,m.name,m.sector,m.rank,m.parent_id,m.region,m.role,
             b.last_at,b.focus,b.turns,b.next_at,
             (SELECT count(*) FROM org_events WHERE peer_id=m.id AND unread=1) AS pending,
             (SELECT count(*) FROM org_events WHERE member_id=m.id AND attention=1 AND resolved_at IS NULL) AS attention,
             EXISTS(SELECT 1 FROM org_turns t WHERE status='working' AND deadline>? AND t.member_id=m.id) AS working
             FROM org_members m JOIN org_minds b ON b.id=m.id WHERE """
    where, args = ("m.active ORDER BY m.rowid",(now,)) if key is None else ("m.id=?",(now,key))
    return [{**dict(r),"working":bool(r["working"])} for r in db.execute(query+where,args)]


def _events(db, where, values=(), count=24, *, owner_first=False):
    order = """EXISTS(SELECT 1 FROM org_decision_queue q WHERE q.event_id=e.id
               AND q.action IS NULL AND m.active),""" if owner_first else ""
    rows = db.execute(f"""SELECT e.*,m.name,p.name AS peer_name,
        m.rank='staff' AND m.sector='community' AS simulated FROM org_events e
        LEFT JOIN org_members m ON e.member_id=m.id LEFT JOIN org_members p ON e.peer_id=p.id
        WHERE {where} ORDER BY {order} e.id DESC LIMIT ?""", (*values,count))
    return [{**dict(r),"simulated":bool(r["simulated"]),"name":r["name"] or ("Studio" if r["member_id"]=="studio" else "Owner"),"sources":json.loads(r["sources"])} for r in rows]


def _member(db, key, now, model=org_growth.MODEL):
    from . import org_personality, org_agenda, org_recall, org_inboxes
    who = member(db,key,active=False)
    person = _members(db,now,key)[0]
    person.update({k:who[k] for k in ("personality","interests","outlook","active","reason","review_at")})
    return {"member":person, "inbox":org_inboxes.view(db,key,now), "traits":org_personality.active(db,key),"changes":org_personality.changes(db,key),
            "agenda":org_agenda.describe(db,key,now),"recall":org_recall.latest(db,key), "development":org_growth.history(db,who,model=model), "events":_events(db,"e.peer_id=? OR e.member_id=?",(key,key)),
            "notes":knowledge.search(db,"",sector=who["sector"],member_id=key,member_only=True,limit=4)}


def _notes(db, query, index=None):
    from . import org_semantic
    scope = query.get("scope","all")
    options = {}
    if scope not in ("all","personal","team","sector","shared"):
        raise ValueError("Choose a memory audience.")
    if scope in ("personal","team","sector"):
        who = member(db,_id(query.get("member_id")),active=False)
        options["sector"] = who["sector"]
        if scope in ("personal","team"):
            options["member_id"] = who["id"]
        if scope == "team":
            options["group_ids"] = [who["id"]]
    text = clean(query.get("q",""),240,"query",optional=True)
    if "standup" in query:
        from . import org_meet_memory as lessons
        if (query["standup"]!="1" or scope!="personal" or options.get("member_id")!="coordinator"
                or text!=lessons.SOURCE):
            raise ValueError("Choose Aster's personal standup lessons.")
        # Use the same read transaction and selection as the Meet panel. A short
        # older lesson may fit the remaining space after many newer ones do not.
        selected = lessons.snapshot(db).ids
        rows = db.execute(f"""SELECT n.id,n.title,n.body,n.created_at,n.kind,n.source,n.sector,n.member_id
                FROM org_notes n JOIN ({lessons._APPROVED}) approved ON approved.id=n.id
                ORDER BY n.id IN (SELECT value FROM json_each(?)) DESC,n.created_at DESC,n.id DESC""",
                (lessons.SOURCE,compact(selected)))
        items = []
        for row in rows:
            if lessons.safe_body(row["body"]):
                items.append(dict(row,scope="personal",author="Owner",group_id="",shared=False))
                if len(items)>60:
                    break
        return {"items":items[:60],"approved_ids":list(selected),"more":len(items)>60}
    options["only_scope"] = "" if scope=="all" else scope
    vector = index.query(text) if index and text else None
    items = knowledge.search(db,text,limit=60,vector=vector,**options)
    for note in items:
        row = db.execute("""SELECT CASE WHEN a.author='owner' THEN 'Owner' ELSE m.name END
                            FROM org_authors a LEFT JOIN org_members m ON a.author=m.id
                            WHERE a.note_id=?""",(note["id"],)).fetchone()
        note.update(scope="personal" if note["member_id"] else "team" if note["group_id"] else
                    "shared" if note["shared"] else "sector",shared=bool(note["shared"]),
                    author=row[0] if row and row[0] else "Unknown")
    return {"items":items,"search":org_semantic.status(db,index,vector,options=options)}


def _stats(db, now):
    start = now-DAY
    counts = dict(db.execute("""SELECT count(*) AS updates,coalesce(sum(kind='handoff'),0) AS handoffs,
         coalesce(sum(kind='hire'),0) AS hires,coalesce(sum(kind='retire'),0) AS exits,
         coalesce(sum(kind IN ('recognize','coach')),0) AS checkins
         FROM org_events WHERE created_at>=?""",(start,)).fetchone())
    counts.update(work=db.execute("SELECT count(*) FROM org_work WHERE created_at>=?",(start,)).fetchone()[0],
          memories=db.execute("""SELECT count(*) FROM org_notes WHERE withdrawn_at IS NULL AND
                                 superseded_by IS NULL AND created_at>=?""",(start,)).fetchone()[0],
          decisions=db.execute("SELECT count(*) FROM org_events WHERE attention=1 AND resolved_at IS NULL").fetchone()[0],
          turns=db.execute("SELECT count(*) FROM org_turns WHERE status='completed' AND finished_at>=?",(start,)).fetchone()[0],
          active=db.execute("SELECT count(*) FROM org_minds WHERE last_at>=?",(start,)).fetchone()[0])
    return counts


def _rejection_notice(db,ctl,now):
    if ctl["enabled"] and ctl["next_at"] <= now:
        return ""  # Expired holds remain in Activity, not in the running status.
    actor = db.execute("""SELECT m.name FROM org_counted_failures f
        JOIN org_turns t ON t.id=f.turn_id JOIN org_members m ON m.id=t.member_id
        WHERE f.event_id=(SELECT max(event_id) FROM org_counted_failures)
          AND t.result=? AND t.finished_at<=? AND t.epoch=?""",
        (ctl["issue"],now,ctl["epoch"])).fetchone()
    detail = ctl["issue"]
    if detail == "Turn rejected. No decisions were applied.":
        detail = "Turn rejected. Studio did not record the rejected field."
    return f"{actor['name']} · {detail}" if actor else detail


def _stop_notice(db, ctl):
    # Only counted interruptions participate. Event IDs follow commit
    # order even when a later receipt has the same timestamp as Stop.
    failed = db.execute("""SELECT t.id,m.name,t.result FROM org_counted_failures f
        JOIN org_turns t ON t.id=f.turn_id JOIN org_members m ON m.id=t.member_id
        WHERE t.epoch=? ORDER BY f.event_id DESC LIMIT 3""", (ctl["epoch"],)).fetchall()
    history = []
    for row in reversed(failed):
        result = row["result"].removesuffix(" Token usage was not reported.")
        if result.startswith("Turn rejected."):
            reason = "result rejected"
        elif result.startswith(("Codex","Hosted API ")) or result in org_runtime._PROVIDER_CAUSES.values():
            reason = "provider error"
        else:
            reason = "failed"
        history.append(f"#{row['id']} {row['name']} ({reason})")
    parts = [ctl["issue"]]
    if len(history) < 3:
        parts.append("Studio did not record every turn ID for this stop.")
    if history:
        parts.append(", ".join(history) + ".")
    parts.append("Queued work is saved.")
    return " ".join(parts).strip()


def state(db,now,provider,model=org_growth.MODEL):
    ctl = dict(settings(db))
    for key in ("enabled","staffing","testnet"):
        ctl[key] = bool(ctl[key])
    if ctl["issue"].startswith("Turn rejected."):
        ctl["issue"] = _rejection_notice(db,ctl,now)
    if not ctl["enabled"] and ctl["failures"] >= 3:
        ctl["issue"] = _stop_notice(db,ctl)
    active_turns = [dict(row) for row in db.execute("""SELECT member_id,started_at,status,
                     CASE WHEN result IN (?,?) OR EXISTS(
                       SELECT 1 FROM org_questions q WHERE q.turn_id=t.id
                     ) OR EXISTS(
                       SELECT 1 FROM org_reasoning r WHERE r.turn_id=t.id AND r.reason='Live spoken reply'
                     ) THEN 'voice' ELSE 'work' END AS lane
                    FROM org_turns t WHERE status IN ('preparing','working') AND deadline>? ORDER BY id""",
                    (org_runtime.VOICE_SLOT,org_runtime.MEET_REHEARSAL,now))]
    waiting = db.execute("""SELECT count(*) FROM org_turns WHERE status='interrupted' AND finished_at IS NULL
                       AND sent_at IS NOT NULL AND deadline>?""",(now,)).fetchone()[0]
    wake = db.execute("""SELECT min(CASE WHEN m.rank!='staff' AND b.review_at>0
                   THEN min(b.next_at,b.review_at) ELSE b.next_at END) FROM org_minds b
                   JOIN org_members m ON m.id=b.id WHERE m.active""").fetchone()[0]
    coordinator = _events(db,"e.member_id='coordinator' AND e.kind IN ('progress','waiting','blocked','owner')",count=1)
    decisions = _events(db,"e.attention=1 AND e.resolved_at IS NULL",owner_first=True)
    delegation = org_decisions.snapshot(db,decisions,now)
    if delegation["waiting"]:
        wake = min(wake or now,max(now,delegation["next_at"]))
    metrics = _stats(db,now)
    metrics["decisions"] -= delegation["waiting"]
    return {"now":now, "config":ctl,"members":_members(db,now),"metrics":metrics,
            "chat_unread":org_chat.unseen(db),
            "usage":org_runtime.allowance(db,now),"provider":provider,"model":model,
            "active":active_turns[0] if active_turns else None,"active_turns":active_turns,"finishing":waiting,
            "next_at":max(ctl["next_at"],wake or now) if ctl["enabled"] else None,
            "coordinator":coordinator[0] if coordinator else None,"readers":org_readers.summary(db),
            "decisions":decisions,"delegation":delegation,
            "activity":_events(db,"1",count=20),"charter":brain.CHARTER,"purpose":brain.PURPOSE,
            "markets":org_direction.overview(db),"funding":org_direction.FUNDING}


def read(swarm, page="", query=None, *, now=None):
    query = query or {}
    now = int(time.time() if now is None else now)
    hosted_model = org_runtime.api_model(swarm)
    if hosted_model and page in ("room","stage","voice","replay"):
        raise Conflict("Private calls and local execution are unavailable on the hosted worker.")
    if page == "replay":
        from . import org_instruments
        return org_instruments.replay(swarm, _cursor(query,"work_id"), now)
    if page == "voice":
        from . import org_voice
        with database(swarm.db_path) as db:
            line = org_room.selected(db, _cursor(query, "item"), now)
        # Synthesis may take seconds. Don't hold a read transaction open.
        params = {k:line[k] for k in ("language","delivery") if line.get(k)}
        audio = org_voice.speak(line["member_id"],line["answer"],**params)
        with database(swarm.db_path) as db:
            org_room.selected(db,line["id"],int(time.time()))
        return audio
    with database(swarm.db_path) as db:
        if not page:
            return state(db,now,swarm.model_provider,hosted_model or org_growth.MODEL)
        if page == "chats":
            return org_chat.index(db,now)
        if page == "chat":
            return org_chat.history(db,now,query.get("thread",""),_cursor(query,"before"))
        if page == "studio":
            from . import org_coordination, org_cases
            board = org_coordination.board(db,now,before=_cursor(query,"before"),
                history=query.get("history")=="1",reviews=query.get("reviews")=="1",project_id=_cursor(query,"project_id"))
            if org_coordination.integrated(db):
                board["cases"] = org_cases.board(db,now)
                from . import org_improve
                improvement = org_improve.snapshot(db,now)
                if improvement and not hosted_model:
                    board["cases"]["improvement"] = improvement
                if swarm.model_provider!="codex":
                    board["cases"]["coding_enabled"] = False
            return board
        if page == "handoff":
            from . import org_coordination
            return org_coordination.handoff(db,now,_cursor(query,"project_id"),_cursor(query,"revision"))
        if page == "sources":
            from . import org_coordination, org_source
            if not org_coordination.integrated(db):
                raise ValueError("Open the full Studio to select an investigation.")
            return org_source.choices(db,now,before=_cursor(query,"before"),run_id=query.get("run_id"))
        if page == "room":
            return org_room.read(db, swarm.model_provider, now)
        if page == "stage":
            return org_room.selected(db, _cursor(query, "item"), now)
        if page == "member":
            return _member(db,_id(query.get("id")),now,hosted_model or org_growth.MODEL)
        index = getattr(swarm, "org_index", None)
        if page == "notes":
            return _notes(db,query,index)
        if page == "people":
            from . import org_semantic
            text = clean(query.get("q",""),240,"description")
            vector = index.query(text) if index else None
            return {"items":org_semantic.people(db,text,vector),
                    "search":org_semantic.status(db,index,vector)}
        if page == "projects":
            return org_projects.board(db,_id(query.get("manager_id")), before=_cursor(query,"before"),
                                      project_id=_cursor(query,"project_id"),status=query.get("status",""))
        if page == "work":
            return org_work.gallery(db,sector=query.get("sector","engineering"),kind=query.get("kind",""),
                                    history=_cursor(query,"history"),before=_cursor(query,"before"))
        if page == "events":
            where, params = ["1"], []
            if "before" in query:
                params.append(integer(int(query["before"]),1,2**63-1,"event ID"))
                where.append("e.id<?")
            if "member_id" in query:
                key = _id(query["member_id"])
                where.append("(e.member_id=? OR e.peer_id=?)")
                params.extend([key,key])
            if query.get("kind")=="staffing":
                where.append("e.kind IN ('hire','retire','coach','recognize','review','returned')")
            elif query.get("kind")=="decisions":
                where.append("e.attention=1 AND e.resolved_at IS NULL")
            elif query.get("kind")=="handoffs":
                where.append("e.kind IN ('message','handoff')")
            return {"items":_events(db," AND ".join(where),params,50)}
    raise ValueError("Unknown organization view.")


def _configure(db, ctl, action, data, provider, now, *, hosted_model=None):
    if action=="stop":
        cancelled = org_room.cancel(db, now)
        interrupt(db,now)
        if ctl["enabled"] or cancelled:
            db.execute("""UPDATE org_control SET enabled=0,stopped_at=?,epoch=epoch+1,version=version+1,
                        issue='',next_at=0""",(now,))
            event(db,now,"owner","control","Organization stopped","Memories and queued messages are saved.")
        return {"enabled":False}
    if org_room.pending(db):
        raise Conflict("Finish the standup reply before changing the plan.")
    if ctl["enabled"]:
        raise Conflict("Stop first to change how the organization runs.")
    if action=="start" and provider!="codex" and not hosted_model:
        raise ValueError("Choose the Studio Codex provider first. Organization work cannot use a paid API key.")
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
        if hosted_model:
            from . import org_capacity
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


def _modify(db, ctl, data, provider, now, *, hosted_model=None, cloud_engineering=False):
    from . import org_huddle
    action = data.get("action")
    if hosted_model and (action in ("ask","open_huddle","post_huddle","invite_huddle","remove_huddle",
                                    "close_huddle","voice_invite","retry_pr","brief_code","improve_studio")
                         or (not cloud_engineering and action in ("code_issue","review_code","cancel_coding","close_improvement"))):
        raise Conflict("That action is unavailable on the hosted worker.")
    if action=="delegate_decisions":
        return org_decisions.configure(db,now,data)
    if action=="delegate_decision":
        ident = integer(data.get("event_id"),1,2**63-1,"decision ID")
        return org_decisions.queue(db,now,ident)
    if action in ("open_huddle","close_huddle","post_huddle"):
        return org_huddle.change(db,now,data)
    if action=="voice_invite":
        room = integer(data.get("huddle_id"),0,2**63-1,"room")
        private = None if room else member(db,_id(data.get("member_id")))["id"]
        return org_huddle.voice_invite(db,now,room,private,clean(data.get("body"),800,"voice command"))
    if action=="chat_seen":
        return org_chat.seen(db,data)
    if action in ("create_group","add_group","remove_group"):
        return org_chat.change(db,now,data)
    if action=="group_message":
        return org_chat.post(db,now,data)
    from . import org_coding
    if action=="close_improvement":
        from . import org_improve
        if hosted_model and not db.execute("""SELECT 1 FROM org_cloud_jobs
                WHERE job_id=? AND repo=?""",(data.get("job_id"),org_improve.REPO)).fetchone():
            raise Conflict("Select a hosted Studio assignment.")
        return org_improve.close(db,now,data)
    if action=="improve_studio":
        from . import org_improve
        if data.get("enabled") and provider!="codex":
            raise Conflict("Select Codex before enabling Studio improvements.")
        return org_improve.configure(db,ctl,data,now)
    if action in ("start","stop","configure"):
        result = _configure(db,ctl,action,data,provider,now,hosted_model=hosted_model)
        org_coding.expire(db,now)
        return result
    if action in ("code_issue","cancel_coding","retry_pr","review_code","brief_code"):
        return org_coding.act(db,ctl,data,provider,now,hosted_model=hosted_model)
    if action in ("case_create","case_update","assign_experiment","review_experiment"):
        from . import org_coordination, org_cases, org_weekly
        if not org_coordination.integrated(db):
            raise ValueError("Open the full Studio to manage cases.")
        if action=="assign_experiment":
            return org_weekly.assign(db,now,data)
        if action=="review_experiment":
            return org_weekly.review(db,now,data)
        result = org_cases.act(db,now,data)
        org_coding.expire(db,now)
        return result
    if action in ("brief","review_brief"):
        from . import org_coordination
        if action=="brief":
            return org_coordination.create(db,now,data)
        return org_coordination.owner_review(db,now,data)
    if action=="cancel_ask":
        return org_room.cancel(db,now,integer(data.get("item_id"),1,2**63-1,"question"))
    if action=="resolve":
        ident = integer(data.get("event_id"),1,2**63-1,"decision ID")
        row = db.execute("""SELECT * FROM org_events WHERE id=? AND attention=1
                            AND resolved_at IS NULL""",(ident,)).fetchone()
        if not row:
            raise Conflict("This item has already been handled.")
        db.execute("UPDATE org_events SET resolved_at=? WHERE id=?", (now,ident))
        response = clean(data.get("body",""),1200,"decision",optional=True)
        active = db.execute("SELECT active FROM org_members WHERE id=?", (row["member_id"],)).fetchone()
        if response and (not active or not active[0]):
            raise Conflict("That member has left. Dismiss this item or send a new message to their manager.")
        event(db,now,"owner","decision","Reviewed · "+row["title"],response,peer=row["member_id"],
              notify=bool(response),reply_to=ident)
        if response and not org_runtime.provider_hold(ctl,now):
            db.execute("UPDATE org_control SET next_at=0")
        return {"event_id":ident}
    if action=="withdraw":
        key = integer(data.get("note_id"),1,2**63-1,"note ID")
        if knowledge.withdraw(db,key,now=now):
            # Any pending context could contain this note. Drop its lease so
            # a stale reflection cannot recreate owner-withdrawn information.
            interrupt(db,now)
        return {"note_id":key}
    if action=="remember" and data.get("scope")=="shared":
        target = member(db,"coordinator")
    else:
        target = member(db,_id(data.get("member_id")))
    key = target["id"]
    if action in ("invite_huddle","remove_huddle"):
        return org_huddle.change(db,now,data,key)
    if action=="ask":
        if "huddle_id" in data or "floor_id" in data:
            return org_huddle.ask(db,data,target,provider,now)
        return org_room.ask(db,target,data.get("body"),provider,now,data["request_id"])
    if action=="remember":
        from . import org_meet_memory
        if str(data.get("source") or "").strip() == org_meet_memory.SOURCE:
            if key!="coordinator" or data["scope"]!="personal" or data["kind"]!="lesson":
                raise ValueError("Approve a personal lesson for the coordinator.")
            if not org_meet_memory.safe_body(data["body"]):
                raise ValueError("Use a short takeaway without contacts, links, codes or transcript data.")
        note = remember(db,now,"owner",data["scope"],target,data["kind"],data["title"],data["body"],
                        data.get("source") or "Owner")
        if db.execute("SELECT withdrawn_at IS NOT NULL OR superseded_by IS NOT NULL FROM org_notes WHERE id=?",
                      (note,)).fetchone()[0]:
            raise Conflict("This exact note was withdrawn. Record an updated note instead.")
        return {"note_id":note}
    if action in ("message","review"):
        body = clean(data["body"],1200,"message")
        recipient = key if action=="message" else target["parent_id"]
        if not recipient:
            raise ValueError("Give the coordinator feedback directly.")
        title = "Owner direction" if action=="message" else "Review "+target["name"]
        ident = event(db,now,"owner",action,title,body,peer=recipient,notify=True)
        if not org_runtime.provider_hold(ctl,now):
            db.execute("UPDATE org_control SET next_at=0")
        return {"event_id":ident}
    if action=="add":
        new = hire(db,now,target,data["rank"],data.get("name",""),data.get("role",""),
                   data.get("region",""),owner=True)
        return {"member_id":new}
    if action=="retire":
        replacement = retire(db,now,target,clean(data["body"],250,"reason"),_bool(data["replace"]),owner=True)
        return {"member_id":replacement or target["parent_id"]}
    raise ValueError("Unknown organization action.")


def act(swarm, data, *, now=None):
    now = int(time.time() if now is None else now)
    request = data.get("request_id")
    if not isinstance(request,str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}",request):
        raise ValueError("Use a stable request ID.")
    digest = hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()
    with database(swarm.db_path,write=True) as db:
        existing = db.execute("SELECT * FROM org_receipts WHERE request_id=?",(request,)).fetchone()
        if existing:
            if existing["digest"]!=digest:
                raise Conflict("Use a new request ID for a different action.")
            return json.loads(existing["response"])
        ctl = settings(db)
        # Cancellation names one immutable question. Another change to the staff
        # or plan must not prevent the owner stopping that exact pending call.
        if type(data.get("version")) is not int or (
                ctl["version"] != data["version"] and data.get("action") not in ("cancel_ask","cancel_coding")):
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
        if data.get("action")=="steer" and hosted_model and cloud_engineering:
            from . import org_steering
            if not org_runtime.api_authorized(db,swarm):
                raise Conflict("This task is no longer active.")
            result=org_steering.queue(db,now,"owner",data.get("task_id"),data.get("body"),
                                      actor=_id(data.get("member_id")))
        else:
            result = _modify(db,ctl,data,swarm.model_provider,now,hosted_model=hosted_model,
                             cloud_engineering=cloud_engineering)
        response = {**result, "ok":True,"version":settings(db)["version"]}
        db.execute("INSERT INTO org_receipts VALUES(?,?,?,?)",(request,digest,compact(response),now))
        return response
