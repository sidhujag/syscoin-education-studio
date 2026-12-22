"""Call-local demonstration content and owner consent to an outgoing Meet stage."""
from hashlib import sha256
import json
import re

from . import org_peer_access, org_portraits, org_store as store, org_voice_access
from .call_assets import clips, motion_keys


# Indices match the seven return-to-rest takes after the opening shot.
GESTURES = ("quiet", "glance", "curious", "acknowledge", "emphasis", "focus", "relax")


def _identity(db, actor):
    person = store.member(db, actor)
    # A move, new operator, voice re-grant or different portrait needs a new choice.
    revision = grant = None
    if org_peer_access.installed(db, "org_peer_positions"):
        revision = db.execute("SELECT revision FROM org_peer_positions WHERE actor=?", (actor,)).fetchone()
    if org_peer_access.installed(db, "org_voice_grants"):
        grant = db.execute("""SELECT a.id,v.revision FROM org_arrivals a
            JOIN org_voice_grants v ON a.id=v.applicant
            WHERE a.state='placed' AND a.member=?""", (actor,)).fetchone()
    portrait = org_portraits.current(db, actor)
    binding = [actor, person["created_at"], person["parent_id"], person["role"], portrait,
               revision[0] if revision else 0, list(grant) if grant else None,
               motion(portrait), clips()]
    return portrait, sha256(store.compact(binding).encode()).hexdigest()


def motion(portrait):
    """Return only the selected performance for the assigned portrait."""
    if portrait not in org_portraits.CHOICES:
        return
    pairs, articulated = motion_keys()
    if portrait in articulated:
        return dict(portrait=portrait, articulation=f"/motion/{portrait}-articulation.webm")
    if portrait in pairs:
        return dict(portrait=portrait, listening=f"/motion/{portrait}-listening.webm",
                    speaking=f"/motion/{portrait}-speaking.webm")


def media_options(db, actor):
    portrait, binding = _identity(db, actor)
    saved = None
    if org_peer_access.installed(db, "org_meet_visuals"):
        saved = db.execute("SELECT * FROM org_meet_visuals WHERE actor=?", (actor,)).fetchone()
    current = bool(saved and saved["binding"] == binding)
    revision = saved["revision"] if saved else 0
    return dict(camera=current and bool(saved["camera"]), present=current and bool(saved["present"]),
                portrait=portrait, motion=motion(portrait), revision=revision, binding=binding)


def settings(service, data, *, authorize):
    """Owner only. Selecting an output never joins a meeting or authorizes a voice session."""
    actor = data.get("member")
    write = set(data) != {"action","member"}
    if not isinstance(actor, str) or (write and (
            set(data) != {"action","member","revision","binding","camera","present"}
            or type(data["revision"]) is not int
            or any(type(data[key]) is not bool for key in ("camera","present")))):
        raise ValueError("Review the current Meet choices.")
    with store.database(service.swarm.db_path,write=write) as db:
        # An owner can sign out or lose confirmation while waiting for the writer.
        if authorize is not None and not authorize():
            raise PermissionError()
        if write:
            org_peer_access.install(db)
        current = media_options(db, actor)
        if write:
            if data["revision"] != current["revision"] or data["binding"] != current["binding"]:
                raise store.Conflict("The member or visual settings changed. Check them again.")
            if data["camera"] or data["present"]:
                org_voice_access.require(db, actor, service.config.deployment, meeting=True)
            db.execute("""CREATE TABLE IF NOT EXISTS org_meet_visuals(
               actor TEXT PRIMARY KEY, binding TEXT NOT NULL, revision INTEGER NOT NULL,
               camera INTEGER NOT NULL, present INTEGER NOT NULL) WITHOUT ROWID""")
            db.execute("""INSERT INTO org_meet_visuals VALUES(?,?,?,?,?)
                ON CONFLICT(actor) DO UPDATE SET binding=excluded.binding,revision=excluded.revision,
                camera=excluded.camera,present=excluded.present""",
                (actor,current["binding"],current["revision"]+1,int(data["camera"]),int(data["present"])))
            current = media_options(db, actor)
        return {key:current[key] for key in ("revision","binding","camera","present","portrait")}


def offer(profile, *, camera=False, share=True):
    from . import cloud_toolkit
    backend = profile["delegation"]["responses"]
    backend["tools"].append(cloud_toolkit.schema(cloud_toolkit.present_steps))
    guide = ("\nWhen asked to show or demonstrate something, use present_steps for a short walkthrough. "
             "Only present information appropriate for everyone in this call. Use public examples in Meet. "
             "Never show private history, credentials, messages, or text taken from another person's screen. "
             "Use an empty object to stop your demonstration on request. A prepared view does not prove "
             "that it was seen. Give the caller time to try the step and adapt to their questions.")
    if camera:
        guide += (' When asked to come on camera, you may show your own video using '
                  'present_steps with {"camera":true}. Turn it off with {"camera":false}. '
                  'These actions do not turn on anyone else’s devices or stop screen sharing. '
                  'With camera on, the optional "gesture" field selects one movement at the next '
                  'natural transition. Choices are ' + ', '.join(GESTURES) + '.')
    else:
        guide += ' Your camera is unavailable in this call.'
    if not share:
        guide += ' Screen sharing is unavailable. Use only the camera option.'
    elif (available := clips()):
        guide += (' To offer an approved silent clip by its exact name, use a deck like '
                  '{"clip":"name"}. Available clips: ' + ", ".join(available) + ".")
    profile["instructions"] += guide
    backend["instructions"] += guide
    return profile


def _text(s, limit):
    return (isinstance(s,str) and 0 < len(s) <= limit and s.strip()
            and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]",s))


def _valid(step):
    return (isinstance(step,dict) and not set(step)-{"title","text","visual","items"}
            and _text(step.get("title"),64) and _text(step.get("text"),240)
            and step.get("visual","steps") in ("steps","flow","code")
            and isinstance(step.get("items",[]),list) and len(step.get("items",[]))<=4
            and all(_text(item,36) for item in step.get("items",[])))


def presentation(db, call, request, raw, receipt, *, ready):
    """Retry the response on this call only. Never store slides, open a URL or start another job."""
    from .cloud_presentation import _unique
    try:
        deck = json.loads(raw,object_pairs_hook=_unique)
        clip = isinstance(deck, dict) and set(deck)=={"clip"} and deck["clip"] in clips()
        camera = isinstance(deck,dict) and type(deck.get("camera")) is bool
        if camera and set(deck) != {"camera"}:
            if set(deck) != {"camera","gesture"} or not deck["camera"] or deck["gesture"] not in GESTURES:
                return {"error":"Choose one available gesture with camera on, or omit the gesture."}
        valid = camera or clip or deck == {} or (isinstance(deck,dict) and set(deck)=={"title","steps"}
            and _text(deck["title"],80) and isinstance(deck["steps"],list)
            and 1<=len(deck["steps"])<=10 and all(_valid(step) for step in deck["steps"]))
    except (RecursionError, ValueError):
        valid = False
    if not valid:
        return {"error":"Use a short, plain text walkthrough with one to ten steps."}
    if call["room"]:
        options = media_options(db,call["actor"])
        allowed = options["camera"] if camera else options["present"]
        # During a transition the previous output may still be visible.
        # A stop needs the same grant, but no new frame acknowledgement.
        gate = {"camera": True} if camera else {}
        if not (deck["camera"] if camera else deck):
            gate["stop"] = True
        if not allowed or not (ready(options, **gate) if callable(ready) else ready):
            return {"error":"The Meet display is unavailable. Continue by voice."}
    if camera and deck["camera"]:
        source = motion(org_portraits.current(db,call["actor"]))
        if not source:
            return {"error":"Your camera is unavailable. Continue by voice."}
        if "gesture" in deck and "articulation" not in source:
            return {"error":"This camera has no gestures. Omit the gesture."}
    channel = "camera" if camera else "presentation"
    digest = sha256(store.compact([channel,deck]).encode()).hexdigest()
    old = db.execute("SELECT digest,result FROM org_voice_tools WHERE call=? AND request=?",
                     (call["id"],request)).fetchone()
    last = db.execute("""SELECT coalesce(max(json_extract(result,'$.visual_order')),0)
        FROM org_voice_tools WHERE call=? AND json_extract(result,'$.visual')=?""",
                      (call["id"],channel)).fetchone()[0]
    if old:
        if old[0] != digest:
            raise store.Conflict("This call request has already been used.")
        result = json.loads(old[1])
        if result["visual_order"] != last:
            return {"status":"Superseded by a later display request."}
    else:
        status = "Requested screen sharing." if deck else "Requested a stop to screen sharing."
        if camera:
            status = "Requested camera on." if deck["camera"] else "Requested camera off."
        result = dict(visual=channel, visual_order=last+1, status=status)
        db.execute("INSERT INTO org_voice_tools(call,request,digest,result) VALUES(?,?,?,?)",
                   (call["id"],request,digest,store.compact(result)))
    if camera:
        receipt.update(agent_camera=deck["camera"], agent_camera_id=request)
        if "gesture" in deck:
            receipt["agent_gesture"] = 1 + GESTURES.index(deck["gesture"])
    else:
        receipt.update(presentation=deck or None, presentation_id=request)
    return result
