"""Signed, revisioned agent appearance proposals. A review never grants a call or provider spend."""
from base64 import b64decode, b64encode
import json
import os
import re

from . import appearance_bytes as image, client_dialogue, client_live, org_store as store, org_roster, org_appearance_render as rendering
from .agent_store import digest, encode, text


def enabled():
    return os.getenv("STUDIO_CANONICAL_APPEARANCE", "1") == "1"


def _installed(db):
    return db.table_exists("org_arrival_appearance")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_appearance(
        applicant BIGINT REFERENCES org_arrivals(id) ON DELETE CASCADE,
        revision BIGINT NOT NULL, proposer BIGINT NOT NULL, asset TEXT NOT NULL,
        sha256 TEXT NOT NULL, size BIGINT NOT NULL, rights TEXT NOT NULL,
        media TEXT NOT NULL, state TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
        worker_ready TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(applicant,revision))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS org_appearance_active
        ON org_arrival_appearance(applicant) WHERE state='active'""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_appearance_anchor(
        applicant BIGINT PRIMARY KEY REFERENCES org_arrivals(id) ON DELETE CASCADE,
        asset TEXT NOT NULL,sha256 TEXT NOT NULL,size BIGINT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_call_appearance(
        call BIGINT PRIMARY KEY REFERENCES org_calls(id) ON DELETE CASCADE,pin TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_performance(
        applicant BIGINT PRIMARY KEY REFERENCES org_arrivals(id) ON DELETE CASCADE,
        revision BIGINT NOT NULL,style TEXT NOT NULL)""")


def _anchor(db,applicant):
    if db.table_exists("org_arrival_appearance_anchor"):
        found=db.execute("SELECT asset,sha256,size FROM org_arrival_appearance_anchor WHERE applicant=%s",
                         (applicant,)).fetchone()
        return dict(found) if found else None


def _pin_anchor(db,applicant,row):
    if not row:
        return
    db.execute("INSERT INTO org_arrival_appearance_anchor VALUES(%s,%s,%s,%s) ON CONFLICT(applicant) DO NOTHING",
               (applicant,row["asset"],row["sha256"],row["size"]))


def _current(db, application, *, active=False):
    if _installed(db):
        return db.execute("""SELECT * FROM org_arrival_appearance WHERE applicant=%s
            AND (%s=0 OR state='active') ORDER BY revision DESC LIMIT 1""",(application,int(active))).fetchone()


def _seats(db, actors):
    if not db.table_exists("org_arrivals"):
        return {}
    from . import cloud_assembly
    team=cloud_assembly.current(db)
    if not team:
        return {}
    seats, ambiguous = {}, set()
    for row in db.execute("""SELECT a.* FROM org_arrivals a JOIN org_members m ON m.id=a.member
                    WHERE a.member IN (SELECT value FROM jsonb_array_elements_text(%s::jsonb)) AND a.sponsor='' AND a.state='placed'
                    AND m.active=1 AND a.batch=%s""", (encode(list(actors)),team["batch"])):
        actor = row["member"]
        if actor in seats:
            ambiguous.add(actor)
        seats[actor] = row
    return {actor:row for actor,row in seats.items() if actor not in ambiguous}


def _seat(db, actor):
    return _seats(db,(actor,)).get(actor)


def _eligible_seats(db, actors):
    """Current unambiguous placed targets; a reader cannot manage an appearance."""
    seats = _seats(db, actors)
    if not seats:
        return {}
    readers = {row[0] for row in db.execute(
        "SELECT member_id FROM org_reading WHERE member_id IN (SELECT value FROM jsonb_array_elements_text(%s::jsonb))",
        (encode(list(seats)),))}
    return {actor: row["id"] for actor, row in seats.items() if actor not in readers}


def _eligible(row, seats):
    return (row["state"] == "submitted"
            or row["state"] == "placed" and seats.get(row["member"]) == row["id"])


def _view(db,row,now=None):
    if row:
        result = dict(revision=row["revision"], state=row["state"], asset=row["asset"],
                    source="agent" if row["applicant"]==row["proposer"] else "founder",
                    sha256=row["sha256"], size=row["size"], rights=row["rights"],
                    media=_pair(db,row), proposed_media=json.loads(row["media"]),note=row["note"])
        if render:=rendering.view(db,row,now):
            result["render"]=render
        return result

def _pair(db,row):
    return rendering.media(db,row) or json.loads(row["media"])



def portrait(db, actor):
    """None is the untouched legacy path; empty means a managed portrait is pending."""
    if not enabled() or not (seat:=_seat(db,actor)):
        return None
    return ("a"+row["asset"]) if (row:=_current(db,seat["id"],active=True)) else ""


def _progress(db,row,now):
    if render:=rendering.view(db,row,now):
        if row["state"]=="active":
            return "Agent-managed appearance" if render["state"]=="ready" else "Appearance renderer unavailable"
        return {"requested":"Awaiting approved avatar","busy":"Waiting for avatar capacity",
                "unknown":"Awaiting provider confirmation","pending":"Registering avatar",
                "ready":"Awaiting activation","blocked":"Avatar setup blocked"}[render["state"]]


def portraits(db, actors):
    """One current roster projection; never return an ambiguous or former seat."""
    if not enabled() or not actors or not (seats:=_seats(db,actors)):
        return {}
    result={actor:("",None) for actor in seats}
    if not _installed(db):
        return result
    members={seat["id"]:actor for actor,seat in seats.items()}
    latest = "null AS job"
    if rendering.installed(db):
        latest = """(SELECT j.applicant FROM org_arrival_render_jobs j
            WHERE j.applicant=p.applicant AND j.revision=p.revision) AS job"""
    now=int(__import__("time").time())
    for row in db.execute(f"""SELECT p.applicant,p.revision,p.state,active.asset,{latest}
        FROM org_arrival_appearance p
        LEFT JOIN org_arrival_appearance active ON active.applicant=p.applicant AND active.state='active'
        WHERE p.applicant IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
        AND p.revision=(SELECT max(q.revision) FROM org_arrival_appearance q WHERE q.applicant=p.applicant)""",
        (encode(list(members)),)):
        result[members[row["applicant"]]]=(("a"+row["asset"]) if row["asset"] is not None else "",
                                          _progress(db,row,now) if row["job"] is not None else None)
    return result


def binding(db, actor):
    if enabled() and (seat:=_seat(db,actor)):
        row = _current(db,seat["id"],active=True)
        if row:
            media=_media(db,row,actor)
            ready=_worker_pin(db,seat,row,media) if media else ""
            return digest([seat["id"],row["revision"],row["sha256"],row["media"],media,ready,row["worker_ready"]])
        return digest([seat["id"],0])
    return ""


def _media(db,row,actor):
    if rendering.job(db,row):
        return rendering.approved_media(db,row)
    if not row or not (media:=json.loads(row["media"])):
        return
    # The agent's own current signed public inventory binds saved media,
    # whether the target or founder proposed the exact image.
    expected=dict(media,appearance_digest=row["sha256"],appearance_revision=str(row["revision"]))
    target=db.execute("SELECT * FROM org_arrivals WHERE id=%s",(row["applicant"],)).fetchone()
    if target and expected in rendering.inventory(db,target,row["revision"]):
        return expected


def persona(db, actor):
    if not enabled() or not (seat:=_seat(db,actor)):
        return None
    return _media(db,_current(db,seat["id"],active=True),actor)


def require_renderer(db,actor):
    """An approved video identity must never silently become a different voice/provider."""
    if enabled() and (seat:=_seat(db,actor)):
        row=_current(db,seat["id"],active=True)
        if row and (_pair(db,row) or rendering.job(db,row)):
            media=_media(db,row,actor)
            pin=_worker_pin(db,seat,row,media) if media else ""
            if not pin or pin!=row["worker_ready"]:
                raise store.Conflict("The approved worker appearance renderer is unavailable.")


def bind_call(db, call, actor):
    if pin:=binding(db,actor):
        db.execute("INSERT INTO org_call_appearance VALUES(%s,%s)",(call,pin))


def call_current(db,call):
    row=None
    if db.table_exists("org_call_appearance"):
        row=db.execute("SELECT pin FROM org_call_appearance WHERE call=%s",(call["id"],)).fetchone()
    return (row[0] if row else "")==binding(db,call["actor"])


def visible(db, asset):
    """Only activated images on a current roster seat are browser-visible."""
    if not enabled() or not _installed(db):
        return None
    row = db.execute("""SELECT a.member,p.asset FROM org_arrival_appearance p
        JOIN org_arrivals a ON a.id=p.applicant JOIN org_members m ON m.id=a.member
        WHERE p.asset=%s AND p.state='active' AND a.state='placed' AND a.sponsor='' AND m.active=1""",(asset,)).fetchone()
    if row and (seat:=_seat(db,row["member"])) and (active:=_current(db,seat["id"],active=True)) and active["asset"]==asset:
        return row["member"]


def _founder(db, now, row):
    from . import org_peer_placement, org_peer_access
    org_peer_placement._founder(db,row,row["state"])
    if not (store.settings(db)["staffing"] and org_peer_access.sharing(db)):
        raise store.Conflict("Open staffing and shared work for appearance review.")


def _target(db, now, caller, data):
    from . import cloud_assembly
    team = cloud_assembly.current(db)
    target = db.execute("SELECT * FROM org_arrivals WHERE id=%s",
                        (store.integer(data.get("application",caller["id"]),1,2**53-1,"application"),)).fetchone()
    if (not team or team["state"]!="active" or caller["batch"]!=team["batch"] or caller["sponsor"]
            or not target or target["batch"]!=team["batch"] or target["sponsor"]):
        raise PermissionError()
    seats = _eligible_seats(db, {row["member"] for row in (caller,target) if row["state"]=="placed"})
    if not all(_eligible(row, seats) for row in (caller,target)):
        raise PermissionError()
    if caller["id"]!=target["id"]:
        _founder(db,now,caller)
    return target


def _performance(db,target):
    if db.table_exists("org_arrival_performance"):
        row=db.execute("SELECT revision,style FROM org_arrival_performance WHERE applicant=%s",(target["id"],)).fetchone()
        if row:
            return dict(revision=row["revision"],style=client_dialogue.performance_style(json.loads(row["style"])))
    return dict(revision=0,style=None)


def performance(db,actor):
    """Signed seat preference alone, never private memory or a provider grant."""
    if enabled() and (seat:=_seat(db,actor)):
        return _performance(db,seat)["style"]


def _performance_view(db,target,active):
    media=_media(db,active,target["member"]) if active else None
    return dict(_performance(db,target),capabilities=client_dialogue.performance_capabilities(media))


def performance_offer(db,target):
    return _performance_view(db,target,_current(db,target["id"],active=True))


def _performance_change(db,caller,target,data):
    if caller["id"]!=target["id"]:
        raise PermissionError()  # Even the founder cannot set another agent's delivery.
    previous=data["previous"]
    if type(previous) is not int or previous<0 or previous>=2**53-1:
        raise ValueError("Refresh your delivery preference.")
    style=client_dialogue.performance_style(data["style"])
    current=_performance(db,target)
    if current["revision"]==previous+1 and current["style"]==style:
        return performance_offer(db,target)  # Lost acknowledgement, exact replay.
    if current["revision"]!=previous:
        raise store.Conflict("Refresh your delivery preference.")
    db.execute("""INSERT INTO org_arrival_performance VALUES(%s,%s,%s) ON CONFLICT(applicant)
        DO UPDATE SET revision=excluded.revision,style=excluded.style""",(target["id"],previous+1,encode(style)))
    return performance_offer(db,target)


def _media_preference(has_live):
    """The organization's desired outcome is evidence, never a provider grant."""
    import os
    value=os.getenv("STUDIO_APPEARANCE_MEDIA_PREFERENCE","")
    if value in ("prefer-live","prefer-static","agent-choice"):
        return value
    if not value and has_live:
        return "prefer-live"
    return "agent-choice"


def _queue(db, now, caller, after):
    _founder(db,now,caller)
    # Evaluate the same placed-seat boundary as one target read, before
    # paging or considering a proposal. Submitted applicants remain eligible.
    seats = _eligible_seats(db, (row[0] for row in db.execute(
        f"SELECT id FROM {org_roster.active_source(db)} WHERE active=1")))
    if not _eligible(caller, seats):
        raise PermissionError()
    output=[]
    where,params,limit = "",(caller["batch"],after),""
    if db.repeatable_snapshot or db.write and not db.scoped:
        # The signed queue owns exclusive workspace admission. Seek the same
        # eligible placements and their latest state before opening candidates.
        where = " AND (a.state='submitted' OR a.id=ANY(%s::bigint[]))"
        params = (*params,list(seats.values()))
        if _installed(db):
            where += """ AND coalesce((SELECT p.state FROM org_arrival_appearance p
                WHERE p.applicant=a.id ORDER BY p.revision DESC LIMIT 1),'pending')
                IN ('pending','accepted','revision')"""
        limit = " LIMIT 13"
    for target in db.execute(f"""SELECT a.* FROM org_arrivals a WHERE a.batch=%s AND a.sponsor=''
                    AND a.state IN ('submitted','placed') AND a.id>%s{where} ORDER BY a.id{limit}""",params):
        if not _eligible(target, seats):
            continue
        latest=_current(db,target["id"])
        if latest and latest["state"] not in ("pending","accepted","revision"):
            continue
        if len(output)==12:
            return dict(candidates=output,after=output[-1]["application"])
        old=_current(db,target["id"],active=True)
        ready = bool(latest and latest["state"]=="accepted" and target["state"]=="placed"
                     and _can_activate(db,now,target,latest,old))
        approved=rendering.inventory(db,target,1) if not latest and target["member"] else ()
        if approved and _installed(db):
            approved=tuple(opt for opt in approved if not (
                rendering._duplicate(db,target,{"sha256":opt["appearance_digest"]})
                or rendering._media_conflict(db,target,opt)))
        options=rendering.options(db,now,caller,target,latest) if not latest or latest["state"]=="pending" and not json.loads(latest["media"]) else []
        output.append(dict(application=target["id"],member=target["member"],name=target["name"],
                           candidate=_view(db,latest,now),canonical=_view(db,old,now),anchor=_anchor(db,target["id"]),ready=ready,inventory=list(approved),
                           image_conflict=bool(latest and latest["state"]=="pending" and rendering._duplicate(db,target,latest)),
                           media_conflict=bool(latest and latest["state"]=="pending" and rendering._media_conflict(db,target,json.loads(latest["media"]))),
                           render_options=options,performance=_performance_view(db,target,old),media_preference=_media_preference(bool(approved or options or
                               latest and _media(db,latest,target["member"])))))
    return dict(candidates=output,after=0)


def _discard(db, assets, key):
    if (not db.execute("SELECT 1 FROM org_arrival_appearance WHERE asset=%s",(key,)).fetchone()
            and not (db.table_exists("org_arrival_appearance_anchor")
                     and db.execute("SELECT 1 FROM org_arrival_appearance_anchor WHERE asset=%s",(key,)).fetchone())):
        assets.discard(key)


def _worker_pin(db,target,candidate,media):
    """The independent worker declares the same local renderer under its current voice grant."""
    from . import org_voice_access
    if not db.table_exists("org_voice_grants"):
        return ""
    grant=db.execute("SELECT revision,seat FROM org_voice_grants WHERE applicant=%s",(target["id"],)).fetchone()
    if grant and rendering._worker_mode(db,target["id"]):
        generation=rendering.capability_pin(db,target,candidate,media)
        if generation is not None:
            return digest([target["identity"],target["reference"],candidate["revision"],
                           client_live.media_id(media),grant["revision"],grant["seat"],generation])
    return ""


def _has_call(db,now,target):
    return bool(target["member"] and db.table_exists("org_calls")
                and db.execute("SELECT 1 FROM org_calls WHERE actor=%s AND status IN ('opening','live') AND expires>%s",
                               (target["member"],now)).fetchone())


def _can_activate(db, now, target, candidate, previous):
    if _has_call(db,now,target):
        return False
    job=rendering.job(db,candidate)
    media=_pair(db,candidate)
    if job and (not media or not rendering.approved_media(db,candidate)):
        return False
    if media:
        approved=_media(db,candidate,target["member"])
        if not approved or not (pin:=_worker_pin(db,target,candidate,approved)) or pin!=candidate["worker_ready"]:
            return False
    if previous and (old_media:=_pair(db,previous)):
        if not media or (client_live.provider(old_media)==client_live.provider(media) and old_media["avatar_id"]==media["avatar_id"] and previous["sha256"]!=candidate["sha256"]):
            return False  # Retain the existing face until an independently registered new image is ready.
    for other in db.execute("""SELECT p.* FROM org_arrival_appearance p
            JOIN org_arrivals a ON a.id=p.applicant JOIN org_members m ON m.id=a.member
            WHERE p.state='active' AND a.state='placed' AND m.active=1 AND a.batch=%s AND p.applicant!=%s""",
            (target["batch"],target["id"])):
        pair=_pair(db,other)
        if candidate["sha256"]==other["sha256"] or media and pair and client_live.provider(pair)==client_live.provider(media) and any(
                pair[k]==media[k] for k in ("avatar_id","voice_id")):
            return False
    return True


def _active(db,now,target,candidate,assets):
    previous=_current(db,target["id"],active=True)
    if not _can_activate(db,now,target,candidate,previous):
        return False
    if image.check(assets.read(candidate["asset"]))!=candidate["sha256"]:
        raise store.Conflict("The approved asset is unavailable.")
    _pin_anchor(db,target["id"],previous or candidate)
    if previous and previous["revision"]!=candidate["revision"]:
        db.execute("DELETE FROM org_arrival_appearance WHERE applicant=%s AND revision=%s",
                   (target["id"],previous["revision"]))
        _discard(db,assets,previous["asset"])
    db.execute("UPDATE org_arrival_appearance SET state='active' WHERE applicant=%s AND revision=%s",
               (target["id"],candidate["revision"]))
    if target["member"] and db.table_exists("org_meet_visuals"):
        db.execute("UPDATE org_meet_visuals SET camera=0,present=0,revision=revision+1 WHERE actor=%s",
                   (target["member"],))
    return True


def exchange(db, now, caller, data, assets):
    """Caller verified by the signed arrival. Only the original founder reviews others."""
    if not enabled():
        raise store.Conflict("Canonical appearance is not enabled.")
    from . import agent_arrival, org_arrivals
    observed=agent_arrival.host_probe("appearance",data)
    if observed:
        if org_arrivals._state(db,caller)!="placed":
            raise PermissionError()
        # The existing signed read-only probe is only for the caller's
        # current active canonical asset. No founder cross-target review.
        data={k:v for k,v in data.items() if k!="observe"}
    action=data.get("action")
    if action=="queue" and set(data) in ({"action"},{"action","after"}):
        return _queue(db,now,caller,store.integer(data.get("after",0),0,2**53-1,"appearance cursor"))
    try:
        target=_target(db,now,caller,data)
    except PermissionError:
        # A current founder must distinguish a retired/ineligible target
        # from an interrupted upload. Reveal no bytes or old application
        # fields, and never convert a lost transport into a tombstone.
        from . import org_arrivals
        if (action=="status" and set(data)=={"action","application"} and type(data["application"]) is int
                and data["application"]!=caller["id"] and org_arrivals._state(db,caller)=="placed"
                and _seat(db,caller["member"]) and not db.execute(
                    "SELECT 1 FROM org_reading WHERE member_id=%s",(caller["member"],)).fetchone()):
            _founder(db,now,caller)
            return dict(candidate=None,canonical=None,anchor=None,retired=True)
        raise
    latest=_current(db,target["id"])
    old=latest["revision"] if latest else 0
    fields={"action","application"} if "application" in data else {"action"}
    if action=="render-policy":
        return rendering.declare(db,caller,target,data)
    if action=="status" and set(data)==fields:
        canonical=_view(db,_current(db,target["id"],active=True),now)
        if observed:
            return dict(canonical=canonical)
        candidate=_view(db,latest,now)
        if candidate and caller["id"]==target["id"]:
            media=_media(db,latest,target["member"])
            pin=_worker_pin(db,target,latest,media) if media else ""
            candidate["worker_ready"]=bool(pin and pin==latest["worker_ready"])
        return dict(candidate=candidate,canonical=canonical,anchor=_anchor(db,target["id"]))
    if action=="performance" and set(data)==fields:
        return performance_offer(db,target)
    if action=="performance" and set(data)==fields|{"style","previous"}:
        return _performance_change(db,caller,target,data)
    if action=="begin":
        if (set(data)!=fields|{"previous","sha256","size","rights","media"}
                or data["rights"] not in ("synthetic","self","licensed")
                or not isinstance(data["sha256"],str) or not re.fullmatch("[a-f0-9]{64}",data["sha256"])
                or type(data["previous"]) is not int):
            raise ValueError("Approve the exact prepared image and its rights.")
        media=data["media"]
        if media:
            if client_live.profiles(encode({"proposal":media}))!={"proposal":media} or set(media)&{"appearance_digest","appearance_revision"}:
                raise ValueError("Choose public rendering IDs only.")
        elif media!={}:
            raise ValueError("Choose a rendering identity or none.")
        size=store.integer(data["size"],1,image.LIMIT,"image size")
        key=digest([target["identity"],target["reference"],data["sha256"]])
        if latest and (latest["proposer"],latest["asset"],latest["size"],latest["rights"],latest["media"])==(
                caller["id"],key,size,data["rights"],encode(media)) and data["previous"]==old-1:
            return _view(db,latest)
        if data["previous"]!=old:
            raise store.Conflict("Refresh the current appearance.")
        if caller["id"]!=target["id"] and latest and (latest["proposer"]==target["id"] or latest["state"]=="active"):
            raise PermissionError()  # The agent's own proposal takes precedence.
        _pin_anchor(db,target["id"],_current(db,target["id"],active=True))
        # A retired or replaced identity no longer owns shared image storage.
        # Keep current pending/active revisions only, not abandoned uploads.
        db.execute("""DELETE FROM org_arrival_appearance WHERE applicant IN (
            SELECT a.id FROM org_arrivals a LEFT JOIN org_members m ON m.id=a.member
            WHERE a.batch!=%s OR a.state NOT IN ('submitted','placed')
               OR (a.state='placed' AND coalesce(m.active,0)=0))""",(target["batch"],))
        if latest and latest["state"]!="active":
            db.execute("DELETE FROM org_arrival_appearance WHERE applicant=%s AND revision=%s",(target["id"],old))
        keep={r[0] for r in db.execute("SELECT asset FROM org_arrival_appearance")} | {key}
        if db.table_exists("org_arrival_appearance_anchor"):
            db.execute("""DELETE FROM org_arrival_appearance_anchor WHERE applicant IN (
                SELECT a.id FROM org_arrivals a LEFT JOIN org_members m ON m.id=a.member
                WHERE a.batch!=%s OR a.state NOT IN ('submitted','placed')
                   OR (a.state='placed' AND coalesce(m.active,0)=0))""",(target["batch"],))
            keep.update(r[0] for r in db.execute("SELECT asset FROM org_arrival_appearance_anchor"))
        assets.reserve(key,size,data["sha256"],retain=keep)
        db.execute("""INSERT INTO org_arrival_appearance(applicant,revision,proposer,asset,sha256,size,rights,media,state)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'upload')""",(target["id"],old+1,caller["id"],key,data["sha256"],size,data["rights"],encode(media)))
        return _view(db,_current(db,target["id"]))
    if action=="read-anchor" and set(data)==fields|{"sha256","part"}:
        anchor=_anchor(db,target["id"])
        if not anchor or data["sha256"]!=anchor["sha256"]:
            raise store.Conflict("Review the original identity anchor.")
        part=store.integer(data["part"],0,(anchor["size"]-1)//image.CHUNK,"image part")
        return dict(part=part,bytes=b64encode(assets.part(anchor["asset"],part)).decode("ascii"))
    if action=="read" and set(data)==fields|{"revision","part"} and type(data["revision"]) is int:
        chosen=db.execute("SELECT * FROM org_arrival_appearance WHERE applicant=%s AND revision=%s",
                          (target["id"],data["revision"])).fetchone() if latest else None
        if (not chosen or chosen["state"]=="upload" or observed and
                (chosen["state"]!="active" or chosen!=_current(db,target["id"],active=True))):
            raise store.Conflict("Choose the exact current or pending image.")
        part=store.integer(data["part"],0,(chosen["size"]-1)//image.CHUNK,"image part")
        raw=assets.part(chosen["asset"],part)
        return dict(part=part,bytes=b64encode(raw).decode("ascii"))
    if not latest or type(data.get("revision")) is not int or latest["revision"]!=data["revision"]:
        raise store.Conflict("Review the exact appearance revision.")
    fields.add("revision")
    if action=="part" and set(data)==fields|{"part","bytes"}:
        if latest["state"]!="upload" or latest["proposer"]!=caller["id"]:
            raise PermissionError()
        index=store.integer(data["part"],0,(latest["size"]-1)//image.CHUNK,"image part")
        raw=b64decode(data["bytes"],validate=True)
        if not raw or len(raw)!=min(image.CHUNK,latest["size"]-index*image.CHUNK):
            raise ValueError("Choose the exact image part.")
        assets.put(latest["asset"],index,raw)
        return dict(part=index)
    if action=="finish" and set(data)==fields:
        if latest["proposer"]!=caller["id"]:
            raise PermissionError()
        if latest["state"]=="upload":
            if image.check(assets.read(latest["asset"]))!=latest["sha256"]:
                raise ValueError("The original image changed.")
            db.execute("UPDATE org_arrival_appearance SET state='pending' WHERE applicant=%s AND revision=%s",
                       (target["id"],old))
        return _view(db,_current(db,target["id"]))
    if (action in ("render-next","render-inspect") and set(data)==fields or
            action=="render-result" and set(data)==fields|{"attempt","name","sha256","result","avatar","pixels"}):
        return rendering.exchange(db,now,caller,target,latest,action,data)
    if action=="ready" and set(data)==fields|{"media_id"}:
        if caller["id"]!=target["id"] or target["state"]!="placed" or latest["state"] not in ("pending","accepted","active"):
            raise PermissionError()
        if _has_call(db,now,target):
            raise store.Conflict("Finish the current call before changing worker rendering settings.")
        if (not (media:=_media(db,latest,target["member"]))
                or data["media_id"]!=client_live.media_id(media)):
            raise store.Conflict("Use the exact approved rendering identity.")
        pin=_worker_pin(db,target,latest,media)
        if not pin:
            raise store.Conflict("This appearance does not require worker readiness.")
        db.execute("UPDATE org_arrival_appearance SET worker_ready=%s WHERE applicant=%s AND revision=%s",
                   (pin,target["id"],old))
        return dict(revision=old,ready=True)
    if action in ("review","activate"):
        _founder(db,now,caller)
        if action=="review" and set(data) in (fields|{"sha256","decision","note"},fields|{"sha256","decision","note","renderer"}):
            if data["sha256"]!=latest["sha256"] or data["decision"] not in ("accept","revise"):
                raise store.Conflict("Review the exact image and provider identity.")
            choice=data.get("renderer")
            prior_render=rendering.job(db,latest)
            if latest["state"] in ("accepted","active") and data["decision"]=="accept":
                if choice!=(json.loads(prior_render["request"]) if prior_render else None):
                    raise store.Conflict("Review the original renderer request.")
                return _view(db,latest)
            note=text(data["note"],800,empty=True)
            if latest["state"]=="revision" and data["decision"]=="revise" and note==latest["note"]:
                return _view(db,latest)
            if latest["state"]!="pending":
                raise store.Conflict("Choose the pending image.")
            state="accepted" if data["decision"]=="accept" else "revision"
            if state=="accepted":
                if rendering._duplicate(db,target,latest):
                    raise store.Conflict("Another reviewed agent already owns this exact image.")
                if rendering._media_conflict(db,target,json.loads(latest["media"])):
                    raise store.Conflict("Another reviewed agent already reserved this rendering identity.")
            if choice is not None:
                if state!="accepted":
                    raise ValueError("A renderer requires acceptance of the source image.")
                rendering.request(db,now,caller,target,latest,choice)
            db.execute("UPDATE org_arrival_appearance SET state=%s,note=%s WHERE applicant=%s AND revision=%s",
                       (state,note,target["id"],old))
        elif action=="activate" and set(data)==fields:
            if latest["state"] not in ("accepted","active"):
                raise store.Conflict("Approve the exact appearance before activation.")
        else:
            raise ValueError("Choose a review or activation.")
        latest=_current(db,target["id"])
        if latest["state"]=="accepted" and target["state"]=="placed":
            _active(db,now,target,latest,assets)
        return _view(db,_current(db,target["id"]))
    raise ValueError("Choose an appearance action.")
