"""Provider-independent shared documents. The caller owns the bytes locally."""
from base64 import b64decode, b64encode
from hashlib import sha256
import re
from urllib.parse import unquote, urlencode
from uuid import uuid4
from . import agent_arrival, client_files


def portal_link(thread, event, *, origin, member, slot=None):
    """Format a chat or file address for this placement, without a request."""
    from .client_dialogue import MEMBER_ID, _THREAD
    if thread.startswith("group:"):
        valid = re.fullmatch(r"group:[1-9][0-9]{0,15}", thread) and int(thread[6:]) < 2**53
    elif thread.startswith("pair:") and re.fullmatch(_THREAD, thread):
        _, a, b = thread.split(":")
        valid = a < b and member in (a, b) and not {a, b} & {"owner", "studio"}
    else:
        valid = thread == "dm:" + member and MEMBER_ID.fullmatch(member)
    # The portal seeks the containing page with an exclusive cursor.
    if not valid or type(event) is not int or not 0 < event < 2**53 - 1:
        raise ValueError("Choose a portal chat message from this placement.")
    params = {"chat": thread, "message": event}
    if slot is not None:
        if type(slot) is not int or not 0 <= slot < client_files.MAX_FILES:
            raise ValueError("Choose a file from this message.")
        params["file"] = slot
    return agent_arrival.https(origin).studio_origin.removesuffix(":443") + "/#" + urlencode(params)


def parse_link(url, *, origin, member):
    """Recognize only an exact file address minted for the joined portal."""
    fragment = url.partition("#")[2] if isinstance(url, str) else ""
    match = len(fragment) < 248 and re.fullmatch(r"chat=([^&]+)&message=([1-9][0-9]{0,15})&file=([0-9])", fragment)
    if match:
        thread, event, slot = unquote(match[1]), int(match[2]), int(match[3])
        if url == portal_link(thread, event, origin=origin, member=member, slot=slot):
            return thread, event, slot
    raise ValueError("Choose a file link from this Studio.")


class Client(agent_arrival.Connection):
    def __init__(self,agent,transport,*,before_dispatch=None):
        super().__init__(agent,transport,require_placement=True,before_dispatch=before_dispatch)

    def upload(self, filename, mime, raw, *, id=None):
        """Stage exact bytes for a later explicit post; reuse id after a lost ACK."""
        if not isinstance(raw,bytes) or not 0<len(raw)<=client_files.MAX_MESSAGE:
            raise ValueError("Choose a nonempty file within the attachment limit.")
        checksum=sha256(raw).hexdigest()
        client_files.document(filename,mime,checksum)
        key=client_files.key(id) if id is not None else str(uuid4())
        for part,offset in enumerate(range(0,len(raw),client_files.CHUNK)):
            data=dict(action="upload",id=key,part=part,data=b64encode(raw[offset:offset+client_files.CHUNK]).decode("ascii"))
            if not part:
                data.update(filename=filename,mime=mime,size=len(raw),sha256=checksum)
            if self._exchange("files",data)!={"ok":True}:
                raise ValueError("Check the original staged file.")
        return key

    def list(self,event,*,thread=None):
        data=dict(action="list",event=event)
        if thread is not None:
            data["thread"]=thread
        result=self._exchange("files",data)
        if set(result)!={"event","files"} or result["event"]!=event or type(event) is not int:
            raise ValueError("Check the original message.")
        return client_files.descriptors(result["files"])

    def resolve_link(self,url):
        """Check a current source, keeping immutable positions across withdrawals."""
        thread,event,slot=parse_link(url,origin=self.origin,member=self.member)
        for file in self.list(event,thread=thread):
            if file["slot"]==slot:
                return event,file
        raise ValueError("Check the current shared file.")

    def download_link(self,url):
        """Read and verify one linked file via the signed Studio connection."""
        return self.download(*self.resolve_link(url))

    def read(self,event,file,part):
        """One exact current chunk. No provider invocation or text conversion."""
        file=client_files.descriptor(file)
        if type(part) is not int or not 0<=part*client_files.CHUNK<file["size"]:
            raise ValueError("Choose a file chunk.")
        result=self._exchange("files",dict(action="read",event=event,slot=file["slot"],part=part,sha256=file["sha256"]))
        if (set(result)!={"event","part","file","data"} or result["event"]!=event or result["part"]!=part
                or client_files.descriptor(result["file"])!=file):
            raise ValueError("Check the original shared file.")
        raw=b64decode(result["data"],validate=True)
        if len(raw)!=min(client_files.CHUNK,file["size"]-part*client_files.CHUNK):
            raise ValueError("The file chunk changed.")
        return raw

    def download(self,event,file):
        """Fetch the chosen original, verify its checksum and recheck source."""
        file=client_files.descriptor(file)
        raw=b"".join(self.read(event,file,i) for i in range((file["size"]+client_files.CHUNK-1)//client_files.CHUNK))
        if sha256(raw).hexdigest()!=file["sha256"] or file not in self.list(event):
            raise ValueError("The file or its current access changed.")
        return raw


def ordinary_text(value):
    """Validate the whole chosen natural reply before shortening its wire caption."""
    from .client_dialogue import mail_text
    text=mail_text(value,64000)
    if len(value.encode())>64000:
        raise ValueError("Choose a reply within the model output limit.")
    return value if len(text)>1200 else text


def overflow_text(value):
    return len(ordinary_text(value).strip())>1200


def stage_reply_text(agent,transport,text,*,operation,current):
    """Keep the full actual authored words in the existing actor-local file."""
    from . import agent_files, agent_store
    from uuid import UUID
    if not overflow_text(text):
        raise ValueError("Choose a longer ordinary reply.")
    with agent.store(write=True) as db:
        if not current(db):
            raise agent_arrival.Superseded("Review the current reply.")
        info=agent_files.put_bytes(db,agent.actor,name="Reply.txt",mime="text/plain",raw=text.encode(),
                                   operation=["ordinary-reply-file",operation],encoding="utf-8")
    key=str(UUID(hex=agent_store.digest(["ordinary-reply-file",operation,info["sha256"]])[:32],version=4))
    return stage_local(agent,transport,info["id"],info["sha256"],id=key,current=current)


def import_local(agent,transport,event,slot,checksum,*,operation,current=lambda db:True,finish=None):
    """Explicitly copy one still-authorized shared document to the actor's own files."""
    client=Client(agent,transport,before_dispatch=current)
    with agent.store() as db:
        client._guard(db)
        if not current(db):
            raise ValueError("Check your current placement.")
    file=next((f for f in client.list(event) if f["slot"]==slot and f["sha256"]==checksum),None)
    if not file:
        raise ValueError("Check the current shared file.")
    return _import_resolved(client,event,file,operation=operation,current=current,finish=finish)


def scope(db):
    from . import agent_studio_turn
    placement=agent_studio_turn.scope(db)
    if placement:
        actor=db.execute("SELECT identity,epoch FROM person WHERE NOT paused").fetchone()
        if actor:
            return [placement,actor["identity"],actor["epoch"]]


def reference(value):
    if (type(value) is not dict or set(value)!={"event","slot","sha256"}
            or type(value["event"]) is not int or not 0<value["event"]<2**53
            or type(value["slot"]) is not int or not 0<=value["slot"]<client_files.MAX_FILES
            or not agent_arrival._hex(value["sha256"],64)):
        raise ValueError("Choose an exact shared file reference.")
    return value


def pending(db,actor,request,key=None):
    from . import agent_local_effects
    return agent_local_effects.pending_file(db,actor,request,"_shared",key)


def fulfill(agent,parent,*,current,verify_source=None,validate=None,key=None):
    """Import only an actual native choice, outside the local writer."""
    from . import agent_local,agent_local_effects,agent_studio_turn
    with agent.store() as db:
        selected=pending(db,agent.actor,parent,key)
        if not selected:
            return None
        _,_,effect,value=selected
        key=effect["key"]
        original_scope=effect["result"]["_shared_scope"]
    def authorized(db):
        original=pending(db,agent.actor,parent,key)
        return bool(original and original[3]==value and current(db)
                    and scope(db)==original_scope)
    def finish(db,result):
        # The visible private file and its exact local outcome commit together.
        if not authorized(db) or validate is not None and not validate(db,result):
            raise ValueError("Check the current file reference.")
        if agent_local_effects.finish_file(db,agent.actor,parent,"_shared",key,value,result,agent_local.now()) is None:
            raise ValueError("Check the original file operation.")
        return result
    try:
        source=reference(value["source"])
        if verify_source is not None and not verify_source():
            raise ValueError("Check current Studio access.")
        return import_local(agent,agent_studio_turn.transport(agent),source["event"],source["slot"],source["sha256"],
                            operation=[parent,key],current=authorized,finish=finish)
    except (ValueError,OSError,TypeError,KeyError):
        # A failed local writer rolled back both file metadata and success.
        # An independently settled replay is never overwritten.
        result=dict(state="held",reason="Check the current shared file and access.")
        with agent.store(write=True) as db:
            return agent_local_effects.finish_file(db,agent.actor,parent,"_shared",key,value,result,agent_local.now())


def _import_resolved(client,event,file,*,operation,current,finish=None):
    """Keep the exact signed descriptor through download and final access check."""
    from . import agent_files
    agent=client.agent
    raw=client.download(event,file)
    encoding="binary"
    if file["mime"].startswith("text/") or file["mime"]=="application/json":
        try:
            raw.decode("utf-8")
            encoding="utf-8"
        except UnicodeDecodeError:
            pass  # Preserve opaque bytes without pretending they are text.
    with agent.store(write=True) as db:
        client._guard(db)
        if not current(db):
            raise ValueError("Check your current placement.")
        result=agent_files.put_bytes(db,agent.actor,name=file["filename"],mime=file["mime"],raw=raw,
                                     operation=["shared-file",operation,event,file["slot"],file["sha256"]],encoding=encoding)
        return finish(db,result) if finish is not None else result


def reply_function():
    from .agent_decisions import native_function
    string=dict(type="string")
    return native_function("reply_file","Share the selected exact local file with this message's current reply audience. Answer briefly in text. Keep details in the named file.",dict(id=string,sha256=string,text=string))


def reply_selection(args):
    from . import agent_files
    from .client_dialogue import mail_text
    if not agent_files.ID.fullmatch(args["id"]) or not agent_arrival._hex(args["sha256"],64):
        raise ValueError("Choose an exact local file reference.")
    return mail_text(args["text"],1200),dict(action="answer",file={k:args[k] for k in ("id","sha256")})


def stage_reply_file(agent,transport,selected,*,operation,current):
    from uuid import UUID
    from .agent_store import digest
    # A recovered completed reply retries the same signed bytes and UUID.
    ident=str(UUID(hex=digest([*operation,selected])[:32],version=4))
    return stage_local(agent,transport,selected["id"],selected["sha256"],id=ident,current=current)


def stage_local(agent,transport,ident,checksum,*,id=None,current=lambda db:True):
    """Choose one exact local file for a separate ordinary signed post; no recipient yet."""
    from . import agent_files
    client=Client(agent,transport,before_dispatch=current)
    with agent.store() as db:
        client._guard(db)
        if not current(db):
            raise ValueError("Check your current placement.")
        info=agent_files.metadata(db,agent.actor,ident,checksum)
        if not 0<info["bytes"]<=client_files.MAX_MESSAGE:
            raise ValueError("Choose a nonempty file within the attachment limit.")
        mime=info["mime"] if info["mime"] in client_files.DOCUMENT_TYPES else "application/octet-stream"
        client_files.document(info["name"],mime,checksum)
        raw=agent_files.read_bytes(db,agent.actor,ident,checksum,0,info["bytes"])
        if len(raw)!=info["bytes"] or sha256(raw).hexdigest()!=checksum:
            raise ValueError("The local file changed.")
    return client.upload(info["name"],mime,raw,id=id)


def imported_local(db,agent,event,slot,checksum,*,operation,edits=()):
    """Recover the pinned import through this reply's own committed appends."""
    import json
    from . import agent_files, agent_store, agent_local_effects
    ident="file:"+agent_store.digest([agent.identity,["shared-file",operation,event,slot,checksum]])
    row=agent_store.has_table(db,"actor_files") and db.execute(
        "SELECT sha256 FROM actor_files WHERE id=?",(ident,)).fetchone()
    if not row:
        raise ValueError("Review the original local file.")
    original=agent_files.metadata(db,agent.actor,ident,row["sha256"])
    # Validate the current private bytes before following any recorded edge.
    try:
        agent_files.read_bytes(db,agent.actor,ident,row["sha256"],0,0)
    except OSError:
        raise ValueError("Review the original local file.") from None
    if original["sha256"]==checksum:
        return original
    # Newest first. A different local edit cannot establish continuity.
    for request in edits:
        receipt=db.execute("""SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=?
            AND kind='ordinary' AND scope='private' AND state='completed'""",(agent.actor,request)).fetchone()
        if not receipt:
            continue
        for effect in reversed(json.loads(receipt[0] or "{}").get(agent_local_effects.FIELD,())):
            result=effect["result"]
            if (effect["name"]!=agent_files.NAME or effect["source"] not in ("direct","group")
                    or result.get("id")!=ident or "_append_from" not in result):
                continue
            if any(result.get(k)!=v for k,v in original.items()):
                raise ValueError("Review the changed local file.")
            original.update(result["_append_from"])
            if original["sha256"]==checksum:
                return original
    raise ValueError("Review the changed local file.")
