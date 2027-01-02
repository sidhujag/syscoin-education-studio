"""Actor-owned local files. Studio receives neither their paths nor their bytes."""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .agent_store import digest, encode, has_table

NAME = "local_file"
# The existing bounded native local history result envelope.
from .agent_recall import _BUDGET as READ_BYTES
ID = re.compile(r"file:[0-9a-f]{64}\Z")
GUIDE = ("Private local file: create(name,text or exact work-result id), append(id,sha256,offset,text), read(id,sha256,offset), "
         "search(id,sha256,offset,text=query): literal case-insensitive, no provider; list(id=cursor). Empty unused fields; UTF-8 byte offsets. Follow next_offset; context_offset opens a surrounding read. Not shared.")
PROPERTIES = dict(action=dict(type="string",enum=["create","append","read","search","list"]),
                  id=dict(type="string"),name=dict(type="string"),sha256=dict(type="string"),
                  offset=dict(type="integer"),text=dict(type="string"))


def _owner(db, actor):
    if not all(hasattr(os,name) for name in ("O_DIRECTORY","O_NOFOLLOW","O_NONBLOCK","geteuid")):
        raise ValueError("Actor files need local directory descriptors and no-follow file access.")
    row = db.execute("SELECT identity,actor,paused FROM person").fetchone()
    if not row or row["actor"] != actor or row["paused"]:
        raise ValueError("Check the current actor's local file access.")
    path = db.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        raise ValueError("Choose a local actor file.")
    return row["identity"], Path(path)


def shared_scope(db):
    from . import agent_studio_turn
    placement=agent_studio_turn.scope(db)
    if placement:
        # A reopened signed actor can run the base package without its SDK.
        # A local placement is not an installed optional dependency.
        from importlib.util import find_spec
        if find_spec("cryptography") is None:
            return None
        actor=db.execute("SELECT identity,epoch FROM person WHERE NOT paused").fetchone()
        if actor:
            return [placement,actor["identity"],actor["epoch"]]


def pending_shared(db,actor,request,key=None):
    from . import agent_local_effects
    return agent_local_effects.pending_file(db,actor,request,"_shared",key)


def contract(db, actor, *, inspect=False,semantic_routes=()):
    try:
        _owner(db, actor)
    except ValueError:
        return ()
    from .agent_decisions import native_function
    properties=PROPERTIES
    guide=GUIDE
    if inspect:
        properties=dict(PROPERTIES,action=dict(type="string",enum=[*PROPERTIES["action"]["enum"],"inspect"]))
        guide+=" Inspect(id,sha256) explicitly selects a supported file for the next ordinary OpenAI response if current."
    if semantic_routes:
        properties=dict(properties,action=dict(type="string",enum=[*properties["action"]["enum"],"semantic"]))
        guide+=(" Semantic(id,sha256,offset,text=query,name=approved embedding route): meaning-based paid bounded "
                "selected-file page. Approved routes (USD micros/1k input tokens): "+", ".join(
                    f"{route}={db.execute('SELECT input_rate FROM agent_model_grants WHERE actor=? AND route=?',(actor,route)).fetchone()[0]}"
                    for route in semantic_routes)+". Reuses exact local chunk vectors; query and missing chunks use approved embedding route. Follow next_offset for remaining bytes.")
    shared=shared_scope(db)
    if shared:
        source=dict(type="object",properties=dict(event=dict(type="integer"),slot=dict(type="integer"),sha256=dict(type="string")),
                    required=["event","slot","sha256"],additionalProperties=False)
        properties=dict(properties,action=dict(type="string",enum=[*properties["action"]["enum"],"import"]),
                        source=dict(anyOf=[source,dict(type="null")]))
        guide+=" Import(source={event,slot,sha256}) copies one authorized Studio file into private files. Use the returned local ID. Other fields empty; source null for other actions."
    function=native_function(NAME, guide, properties)
    if shared:
        function["parameters"]["required"].remove("source")
    return (function,)


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS actor_files(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
        sha256 TEXT NOT NULL, signature TEXT NOT NULL, mime TEXT NOT NULL,
        encoding TEXT NOT NULL)""")


def _metadata(row):
    return dict(id=row["id"],name=row["name"],bytes=row["size"],sha256=row["sha256"],
                mime=row["mime"],encoding=row["encoding"])


def _signature(info):
    return encode([info.st_dev,info.st_ino,info.st_ctime_ns,info.st_size])


def _directory(db, actor, *, create=False):
    identity, path = _owner(db, actor)
    directory = path.with_name(path.name+".files-"+identity)
    if create:
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
    fd = os.open(directory, os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    info = os.fstat(fd)
    if info.st_uid!=os.geteuid() or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError("Check the private file directory permissions.")
    return fd


def _open(directory, ident, flags):
    if not isinstance(ident,str) or not ID.fullmatch(ident):
        raise ValueError("Choose a local file reference.")
    fd = os.open(ident[5:],flags|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077:
        os.close(fd)
        raise ValueError("Check the original private file.")
    return os.fdopen(fd,"r+b" if flags & os.O_RDWR else "rb")


def _hash_prefix(handle, size):
    h=hashlib.sha256()
    handle.seek(0)
    remaining=size
    while remaining:
        part=handle.read(min(remaining,65536))
        if not part:
            raise ValueError("The private file is incomplete.")
        h.update(part)
        remaining-=len(part)
    return h


def _verified(handle,row):
    info=os.fstat(handle.fileno())
    if info.st_size < row["size"]:
        raise ValueError("The private file is incomplete.")
    if _signature(info)!=row["signature"] and _hash_prefix(handle,row["size"]).hexdigest()!=row["sha256"]:
        raise ValueError("The private file changed outside its original write.")
    return info


def _selected(db, ident, sha):
    if not isinstance(ident,str) or not ID.fullmatch(ident) or not has_table(db,"actor_files"):
        raise ValueError("Choose an existing local file.")
    row=db.execute("SELECT * FROM actor_files WHERE id=?",(ident,)).fetchone()
    if not row or sha!=row["sha256"]:
        raise ValueError("Read the current file metadata before using it.")
    return row


def _name(value):
    if (not isinstance(value,str) or not value.strip() or value in (".","..")
            or "/" in value or "\\" in value or len(value.encode())>240
            or any(ord(c)<32 or ord(c)==127 for c in value)):
        raise ValueError("Choose a plain filename.")
    return value


def _mime(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+",value) or len(value)>240:
        raise ValueError("Choose an exact document media type.")
    return value


def put_bytes(db,actor,*,name,mime,raw,operation,encoding="binary"):
    """Import explicitly selected opaque bytes into this same private namespace."""
    identity,_=_owner(db,actor)
    name,mime=_name(name),_mime(mime)
    if type(raw) is not bytes or encoding not in ("utf-8","binary"):
        raise ValueError("Choose bytes and a supported file encoding.")
    if encoding=="utf-8":
        raw.decode()
    ident="file:"+digest([identity,operation])
    _install(db)
    checksum=hashlib.sha256(raw).hexdigest()
    if existing:=db.execute("SELECT * FROM actor_files WHERE id=?",(ident,)).fetchone():
        if (existing["name"],existing["mime"],existing["encoding"],existing["size"],existing["sha256"])!=(
                name,mime,encoding,len(raw),checksum):
            raise ValueError("This local file operation already has another result.")
        # An import replay confirms its actual current bytes; historical native
        # receipts remain historical and never recreate a missing local file.
        read_bytes(db,actor,ident,checksum,0,0)
        return _metadata(existing)
    directory=_directory(db,actor,create=True)
    try:
        # A crash before the SQLite commit leaves only an unlisted orphan.
        # The same exact operation may recover that inode, never another file.
        with _open(directory,ident,os.O_RDWR|os.O_CREAT) as handle:
            handle.seek(0)
            handle.truncate()
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            signature=_signature(os.fstat(handle.fileno()))
        os.fsync(directory)
    finally:
        os.close(directory)
    db.execute("INSERT INTO actor_files VALUES(?,?,?,?,?,?,?)",(ident,name,len(raw),checksum,signature,mime,encoding))
    return dict(id=ident,name=name,bytes=len(raw),sha256=checksum,mime=mime,encoding=encoding)


def metadata(db,actor,ident,sha):
    _owner(db,actor)
    return _metadata(_selected(db,ident,sha))


def read_bytes(db,actor,ident,sha,offset,count):
    """Read only explicitly requested bytes from the exact current revision."""
    _owner(db,actor)
    row=_selected(db,ident,sha)
    if (type(offset) is not int or type(count) is not int or not 0<=offset<=row["size"] or count<0):
        raise ValueError("Choose a current file byte range.")
    directory=_directory(db,actor)
    try:
        with _open(directory,ident,os.O_RDONLY) as handle:
            _verified(handle,row)
            handle.seek(offset)
            return handle.read(min(count,row["size"]-offset))
    finally:
        os.close(directory)


def append_bytes(db,actor,ident,sha,offset,raw):
    _owner(db,actor)
    row=_selected(db,ident,sha)
    if type(offset) is not int or offset!=row["size"] or type(raw) is not bytes:
        raise ValueError("Read the current file size before appending.")
    if row["encoding"]=="utf-8":
        raw.decode()
    if not raw:
        return _metadata(row)
    directory=_directory(db,actor)
    try:
        with _open(directory,ident,os.O_RDWR) as handle:
            _verified(handle,row)
            h=_hash_prefix(handle,row["size"])
            # A prior interrupted append may have written bytes before SQLite
            # committed. Ignore/truncate only the uncommitted suffix.
            handle.truncate(row["size"])
            handle.seek(row["size"])
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            h.update(raw)
            checksum=h.hexdigest()
            signature=_signature(os.fstat(handle.fileno()))
            size=row["size"]+len(raw)
            db.execute("UPDATE actor_files SET size=?,sha256=?,signature=? WHERE id=?",
                       (size,checksum,signature,ident))
            return dict(_metadata(row),bytes=size,sha256=checksum)
    finally:
        os.close(directory)


def _search(handle,row,offset,query):
    """Literal Unicode casefold search with exact original UTF-8 offsets."""
    needle=query.casefold()
    if not needle or offset>row["size"]:
        raise ValueError("Choose nonempty text and a current UTF-8 byte offset.")
    # Carry only enough characters for a boundary-crossing match and a
    # surrounding read. Never load the entire selected file into memory.
    from bisect import bisect_left
    meta=_metadata(row)
    matches=[]
    carry=""
    position=offset
    keep=max(len(needle)-1,READ_BYTES//2)

    def page(next_offset):
        return dict(meta,matches=matches,next_offset=next_offset)

    while position<row["size"]:
        handle.seek(position)
        raw=handle.read(min(65536,row["size"]-position))
        if not raw:
            raise ValueError("The private file is incomplete.")
        try:
            part=raw.decode()
        except UnicodeDecodeError as err:
            if err.reason!="unexpected end of data" or err.end!=len(raw) or not err.start:
                raise ValueError("Choose a UTF-8 character boundary.") from None
            part=raw[:err.start].decode()
            raw=raw[:err.start]
        start=position-len(carry.encode())
        text=carry+part
        # Map folded-character boundaries back to original byte boundaries.
        # "STRASSE" therefore finds "Straße", without inventing byte offsets
        # inside a Unicode expansion or returning the same character twice.
        folded=[]
        bounds={0:0}
        bytes_at=[start]
        total=0
        for i,c in enumerate(text):
            value=c.casefold()
            folded.append(value)
            total+=len(value)
            bounds[total]=i+1
            bytes_at.append(bytes_at[-1]+len(c.encode()))
        folded="".join(folded)
        found=folded.find(needle)
        while found>=0:
            a,b=bounds.get(found),bounds.get(found+len(needle))
            if a is not None and b is not None and bytes_at[b]>position:
                left,right=bytes_at[a],bytes_at[b]
                context=bytes_at[bisect_left(bytes_at,max(offset,left-READ_BYTES//2))]
                item=dict(offset=left,end=right,context_offset=context,excerpt_end=right,text=text[a:b])
                matches.append(item)
                if len(encode(page(row["size"])).encode())>READ_BYTES:
                    matches.pop()
                    if matches:
                        return page(left)
                    # A single very long match is still identified exactly.
                    # Excerpt only whole characters within the existing
                    # result envelope; the full match remains readable.
                    lo,hi=0,b-a
                    while lo<hi:
                        n=(lo+hi+1)//2
                        probe=dict(item,excerpt_end=bytes_at[a+n],text=text[a:a+n])
                        matches.append(probe)
                        fits=len(encode(page(row["size"])).encode())<=READ_BYTES
                        matches.pop()
                        if fits:
                            lo=n
                        else:
                            hi=n-1
                    matches.append(dict(item,excerpt_end=bytes_at[a+lo],text=text[a:a+lo]))
            found=folded.find(needle,found+1)
        position+=len(raw)
        carry=text[-keep:] if keep else ""
    return page(row["size"])


def run(db,actor,value,*,operation,validate=lambda result: True,inspect=False,semantic_routes=(),shared_scope=None):
    """One scoped UTF-8 file operation. Caller holds the actor's transaction."""
    identity,_=_owner(db,actor)
    if type(value) is not dict or set(value)-{"source"}!=set(PROPERTIES):
        raise ValueError("Choose an exact local file action.")
    action,ident,name,sha,offset,body=(value[k] for k in ("action","id","name","sha256","offset","text"))
    if (action not in PROPERTIES["action"]["enum"] and not (inspect and action=="inspect")
            and not (action=="semantic" and name in semantic_routes) and not (action=="import" and shared_scope)
            or any(type(x) is not str for x in (ident,name,sha,body)) or type(offset) is not int or offset<0):
        raise ValueError("Choose valid local file arguments.")
    if action=="import":
        from . import agent_shared_files
        if ident or name or sha or offset or body or agent_shared_files.scope(db)!=shared_scope:
            raise ValueError("Choose a current shared file reference.")
        agent_shared_files.reference(value.get("source"))
        return dict(state="requested",_shared=value,_shared_scope=shared_scope)
    if value.get("source") is not None:
        raise ValueError("Shared source is only for import.")
    if action=="list":
        if name or sha or body or offset or ident and not ID.fullmatch(ident):
            raise ValueError("Use an empty selector or the previous file-list cursor.")
        if not has_table(db,"actor_files"):
            return dict(files=[],cursor="")
        # Fit metadata to the same bounded result, not the number of files.
        files=[]
        for row in db.execute("SELECT id,name,size,sha256,mime,encoding FROM actor_files WHERE id>? ORDER BY id",(ident,)):
            item=_metadata(row)
            if len(encode(dict(files=[*files,item],cursor=item["id"])).encode())>READ_BYTES:
                return dict(files=files,cursor=files[-1]["id"])
            files.append(item)
        return dict(files=files,cursor="")
    if action=="create":
        if sha or offset or ident and body:
            raise ValueError("Choose new text or one exact local work result.")
        if ident:
            from . import agent_recall
            body,stamp=agent_recall.file_result(db,ident)
            if not validate(body):
                raise ValueError("The selected result contains protected information.")
            result=put_bytes(db,actor,name=name,mime="text/plain",raw=body.encode(),operation=operation,encoding="utf-8")
            return dict(result,source=ident,source_stamp=stamp)
        return put_bytes(db,actor,name=name,mime="text/plain",raw=body.encode(),operation=operation,encoding="utf-8")
    if action=="semantic":
        from . import agent_semantic
        selected=agent_semantic.descriptor(db,actor,value,semantic_routes,validate=validate)
        return dict(selected,_semantic=value)
    if name or action=="read" and body:
        raise ValueError("Use the existing file reference.")
    row=_selected(db,ident,sha)
    if action=="inspect":
        if name or body or offset or row["mime"] not in ("text/plain","application/pdf"):
            raise ValueError("Choose a supported exact file for inspection.")
        return dict(_metadata(row),inspect=True)
    if row["encoding"]!="utf-8":
        raise ValueError("Use an explicit binary file reader for this document.")
    if action=="append":
        return append_bytes(db,actor,ident,sha,offset,body.encode())
    directory=_directory(db,actor)
    try:
        with _open(directory,ident,os.O_RDONLY) as handle:
            info=_verified(handle,row)
            if action=="search":
                result=_search(handle,row,offset,body)
                if _signature(os.fstat(handle.fileno()))!=_signature(info):
                    raise ValueError("The private file changed during this read.")
                return result
            if offset>row["size"]:
                raise ValueError("Choose a current UTF-8 byte offset.")
            handle.seek(offset)
            raw=handle.read(min(READ_BYTES,row["size"]-offset))
            # JSON quoting can expand sixfold. Fit actual serialized output,
            # keeping only whole Unicode characters and a forward offset.
            while raw:
                try:
                    part=raw.decode()
                    break
                except UnicodeDecodeError as err:
                    if err.reason!="unexpected end of data" or err.end!=len(raw):
                        raise ValueError("Choose a UTF-8 character boundary.") from None
                    raw=raw[:err.start]
            else:
                part=""
            meta=_metadata(row)
            lo,hi=0,len(part)
            while lo<hi:
                n=(lo+hi+1)//2
                end=offset+len(part[:n].encode())
                result=dict(meta,offset=offset,next_offset=end,text=part[:n])
                if len(encode(result).encode())<=READ_BYTES:
                    lo=n
                else:
                    hi=n-1
            text=part[:lo]
            return dict(meta,offset=offset,next_offset=offset+len(text.encode()),text=text)
    finally:
        os.close(directory)


def settle(db,actor,request,call,value,*,at,source,validate=lambda result: True,inspect=False,semantic_routes=(),shared_scope=None):
    from . import agent_local_effects
    # Live tool replay can reach this writer again. Never append a second time.
    row=db.execute("SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=?",(actor,request)).fetchone()
    if not row:
        raise ValueError("Check the original private tool receipt.")
    checksum=digest(value)
    for prior in json.loads(row["proposed"] or "{}").get(agent_local_effects.FIELD,()):
        if prior["key"]==digest(call):
            if prior["name"]!=NAME or prior["source"]!=source or prior["result"].get("_request")!=checksum:
                raise ValueError("This local file call was already handled.")
            return agent_local_effects.visible_result(prior["result"])
    result=run(db,actor,value,operation=[request,call],validate=validate,inspect=inspect,semantic_routes=semantic_routes,shared_scope=shared_scope)
    if not validate(result):
        raise ValueError("The local file result contains protected information.")
    if value["action"]=="append" and source in ("direct","group"):
        # Record only the private revision edge, never a second copy of the text.
        result=dict(result,_append_from=dict(sha256=value["sha256"],bytes=value["offset"]))
    agent_local_effects.record(db,actor,request,call,NAME,dict(result,_request=checksum),at=at,source=source,origins={})
    return agent_local_effects.visible_result(result)



def compact_result_prompt(db,actor,prompt):
    """Return the shortened prompt and the exact file revision needed to reopen it."""
    try:
        packet=json.loads(prompt)
        entry=packet["previous_local_results"][NAME]
    except (ValueError,KeyError,TypeError):
        return None
    if not isinstance(entry,dict):
        return None
    result=entry.get("result")
    if not entry.get("ok") or not isinstance(result,dict) or result.get("state") not in (None,"completed"):
        return None
    try:
        meta=metadata(db,actor,result["id"],result["sha256"])
        if meta["encoding"]!="utf-8":
            return None
    except (ValueError,KeyError,TypeError):
        return None
    changed=False
    matches=result.get("matches")
    if isinstance(matches,list) and matches:
        for match in matches:
            if (not isinstance(match,dict) or not isinstance(match.get("text"),str)
                    or type(match.get("offset")) is not int or not 0<=match["offset"]<meta["bytes"]):
                return None
        for match in matches:
            match.pop("text")
            changed=True
    elif isinstance(result.get("text"),str) and type(result.get("offset")) is int:
        result.pop("text")
        changed=True
    if not changed:
        return None
    result["text_omitted"]="Read the exact file at a selected byte offset if needed."
    return encode(packet),(result["id"],result["sha256"])


def inspection(results):
    """Only an actual previous explicit file action selects a later input."""
    entry=results.get(NAME) if isinstance(results,dict) else None
    result=entry.get("result") if isinstance(entry,dict) else None
    if (isinstance(result,dict) and result.get("inspect") is True
            and isinstance(result.get("id"),str) and ID.fullmatch(result["id"])
            and isinstance(result.get("sha256"),str) and re.fullmatch("[a-f0-9]{64}",result["sha256"])):
        return result["id"],result["sha256"]
