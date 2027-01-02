"""Signed, current message document access over the existing attachment store."""
from base64 import b64encode
from . import client_files, cloud_media, org_store as store, pg_org


def describe(db, items):
    # The caller supplies only its already-authorized visible event page.
    current={m["id"]:m for m in items if not m.get("superseded")
             and m.get("kind") in ("message","group","handoff","progress")}
    if not current:
        return
    for item in current.values():
        item.pop("files",None)
    for key,slot,filename,mime,size,checksum in db.execute(
            """SELECT event_id,position,filename,mime,size,checksum FROM studio_media
               WHERE event_id=ANY(%s) AND filename<>'' ORDER BY event_id,position""",
            (list(current),)):
        files=current[key].setdefault("files",[])
        if size:
            files.append(dict(slot=slot,filename=filename,mime=mime,size=size,sha256=checksum))


def attach_owned(db,uploader,ids,event):
    # Posting and binding are one transaction, including a lost-ACK retry.
    cloud_media.classify(db,client_files.ids(ids),uploader=uploader)
    cloud_media.bind(db,ids,event,uploader=uploader)


def _current(db,now,applicant):
    from . import org_peer_access
    actor=applicant["member"]
    scope=org_peer_access.Scope.current_actors(db,now,actor,read_only=True)
    if (applicant["sponsor"] or scope._arrivals.get(actor)!=(applicant["identity"],applicant["reference"],"placed")
            or not (seat:=scope.seat(actor)) or seat.reader):
        raise store.Conflict("A current independent placement is required.")


def attach(db,now,applicant,ids,event):
    _current(db,now,applicant)
    attach_owned(db,"agent:"+str(applicant["id"]),ids,event)


def participant_uploader(actor, grant):
    return "participant:"+actor+":"+str(grant["id"])+":"+str(grant["joined_after"])


def _visible(db, now, applicant, event, media):
    from . import org_agent_history, org_arrival_mail, org_shared_work
    actor=applicant["member"]
    item=org_agent_history._event_view(db,now,applicant,0,1,ids=[event]).get(event)
    if item is None:
        # An explicitly addressed pending private question can legitimately be
        # excluded from ambient replay. Use its existing current delivery
        # authority, never its prior answer/history or another message.
        item=next(org_arrival_mail._incoming(db,now,store.member(db,actor),applicant,
                         org_shared_work.access(db),event,media=media),None)
    if not item or item.get("id")!=event or item.get("superseded") or item.get("withheld"):
        raise store.Conflict("Check the current shared file source.")
    return item


def exchange(db,now,applicant,data,*,media):
    action=data.get("action")
    if applicant["sponsor"]:
        raise store.Conflict("Check your current independent placement.")
    if action=="upload":
        _current(db,now,applicant)
        return cloud_media.upload_document(db,{k:v for k,v in data.items() if k!="action"},"agent:"+str(applicant["id"]))
    if action=="list" and set(data) in ({"action","event"},{"action","event","thread"}):
        event=store.integer(data["event"],1,2**63-1,"message")
        slot=part=None
    elif action=="read" and set(data)=={"action","event","slot","part","sha256"}:
        event=store.integer(data["event"],1,2**63-1,"message")
        slot=store.integer(data["slot"],0,client_files.MAX_FILES-1,"attachment")
        part=store.integer(data["part"],0,(client_files.MAX_MESSAGE-1)//client_files.CHUNK,"part")
    else:
        raise ValueError("Choose a current shared file.")
    # Keep the same removal fence through admission and read. The enclosing
    # signed request has current placement and membership authority.
    pg_org.fence(db,"media",event,shared=True)
    item=_visible(db,now,applicant,event,media)
    if "thread" in data:
        thread=item.get("thread")
        if thread is None and "sender" in item:
            # Pending inbox delivery omits the thread it already checked.
            from . import org_chat
            actor=applicant["member"]
            thread=("group:"+str(item["group_id"]) if item["kind"]=="group" else
                    "dm:"+actor if item["sender"]=="owner" else org_chat.pair(actor,item["sender"]))
        if not thread or data["thread"]!=thread:
            raise store.Conflict("Check the current shared file source.")
    files=item.get("files",[])
    if slot is None:
        return dict(event=event,files=files)
    return read(db,event,slot,part,data["sha256"],files)


def read(db,event,slot,part,checksum,files):
    selected=next((v for v in files if v["slot"]==slot and v["sha256"]==checksum),None)
    if not selected or part*client_files.CHUNK>=selected["size"]:
        raise store.Conflict("Check the current file reference.")
    row=db.execute("""SELECT c.data FROM studio_media m JOIN studio_media_chunk c ON c.id=m.id
                  WHERE m.event_id=%s AND m.position=%s AND m.checksum=%s
                    AND m.filename<>'' AND m.size>0 AND c.part=%s""",
                  (event,slot,checksum,part)).fetchone()
    if not row or len(row[0])!=min(client_files.CHUNK,selected["size"]-part*client_files.CHUNK):
        raise store.Conflict("The current attachment is unavailable.")
    return dict(event=event,part=part,file=selected,data=b64encode(row[0]).decode("ascii"))
