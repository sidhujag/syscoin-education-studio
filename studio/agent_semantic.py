"""Explicit actor-local semantic file search. No automatic indexing or hosted store."""
from collections.abc import Sequence
from contextlib import closing
from http.client import HTTPSConnection
import json
import math
import struct
import sqlite3

from . import agent_store, model
from .agent_store import encode

# One bounded selected-file page. Byte bounds also conservatively bound
# the number of input tokens in the provider's UTF-8 tokenizer.
CHUNK_BYTES = 3000
PAGE_CHUNKS = 8
QUERY_BYTES = 2048
ROUTES = {"openai:text-embedding-3-small":1536,"openai:text-embedding-3-large":3072}


def _utf8(raw):
    try:
        return raw.decode()
    except UnicodeDecodeError as error:
        if error.reason!="unexpected end of data" or error.end!=len(raw):
            raise ValueError("Choose a current UTF-8 character boundary.") from None
        return raw[:error.start].decode()


def page(db, actor, ident, sha, offset, query):
    """Only an explicitly selected current file, with exact byte coverage."""
    from . import agent_files
    agent_store.text(query,QUERY_BYTES)
    meta=agent_files.metadata(db,actor,ident,sha)
    if meta["encoding"]!="utf-8" or type(offset) is not int or not 0<=offset<=meta["bytes"]:
        raise ValueError("Choose a current UTF-8 file and byte offset.")
    raw=agent_files.read_bytes(db,actor,ident,sha,offset,CHUNK_BYTES*PAGE_CHUNKS)
    remaining=_utf8(raw)
    chunks=[]
    cursor=offset
    while remaining and len(chunks)<PAGE_CHUNKS:
        # Fit serialized whole spans, not an assumed character count.
        lo,hi=0,min(len(remaining),CHUNK_BYTES)
        while lo<hi:
            mid=(lo+hi+1)//2
            if len(encode(dict(offset=cursor,text=remaining[:mid])).encode())<=CHUNK_BYTES:
                lo=mid
            else:
                hi=mid-1
        part=remaining[:lo]
        if not part:
            raise ValueError("Choose a valid file span.")
        agent_store.text(part,CHUNK_BYTES,empty=True)
        chunks.append(dict(offset=cursor,text=part))
        cursor+=len(part.encode())
        remaining=remaining[lo:]
    return dict(id=ident,sha256=sha,offset=offset,next_offset=cursor,bytes=meta["bytes"],
                query=query,chunks=chunks)


def _packet(value):
    from .agent_files import ID
    if (type(value) is not dict or set(value)!={"id","sha256","offset","next_offset","bytes","query","chunks"}
            or not isinstance(value["id"],str) or not ID.fullmatch(value["id"])
            or not isinstance(value["sha256"],str) or len(value["sha256"])!=64
            or any(c not in "0123456789abcdef" for c in value["sha256"])
            or any(type(value[key]) is not int for key in ("offset","next_offset","bytes"))
            or not 0<=value["offset"]<=value["next_offset"]<=value["bytes"]
            or type(value["chunks"]) is not list or len(value["chunks"])>PAGE_CHUNKS):
        raise ValueError("Choose one semantic file page.")
    agent_store.text(value["query"],QUERY_BYTES)
    cursor=value["offset"]
    for item in value["chunks"]:
        if (type(item) is not dict or set(item)!={"offset","text"} or type(item["offset"]) is not int
                or item["offset"]!=cursor or not isinstance(item["text"],str) or not item["text"]
                or len(encode(item).encode())>CHUNK_BYTES):
            raise ValueError("Choose contiguous exact file spans.")
        agent_store.text(item["text"],CHUNK_BYTES,empty=True)
        cursor+=len(item["text"].encode())
    if cursor!=value["next_offset"] or not value["chunks"] and cursor!=value["bytes"]:
        raise ValueError("Choose current file coverage.")
    return value


def rank(value, vectors):
    """Provider-neutral cosine retrieval over one selected-file page."""
    from .agent_files import READ_BYTES
    value=_packet(value)
    if not isinstance(vectors,Sequence) or len(vectors)!=len(value["chunks"])+1:
        raise ValueError("Expected one vector per input.")
    dimensions=len(vectors[0])
    if not dimensions:
        raise ValueError("Expected nonempty vectors.")
    unit=[]
    for vector in vectors:
        if (not isinstance(vector,Sequence) or len(vector)!=dimensions
                or any(type(n) not in (int,float) or not math.isfinite(n) for n in vector)):
            raise ValueError("Expected finite vectors of one dimension.")
        norm=math.hypot(*vector)
        if not math.isfinite(norm) or not norm:
            raise ValueError("Expected a nonzero finite vector.")
        unit.append(tuple(n/norm for n in vector))
    scores=[math.fsum(a*b for a,b in zip(unit[0],vector)) for vector in unit[1:]]
    result={key:value[key] for key in ("id","sha256","offset","next_offset","bytes")}
    result.update(complete=value["offset"]==0 and value["next_offset"]==value["bytes"],matches=[])
    for i in sorted(range(len(scores)),key=scores.__getitem__,reverse=True):
        item=value["chunks"][i]
        match=dict(item,end_offset=item["offset"]+len(item["text"].encode()))
        result["matches"].append(match)
        if len(encode(dict(state="completed",**result)).encode())>READ_BYTES:
            result["matches"].pop()
            break
    return result


# Derived actor-local cache only. A bounded FIFO limits retained vectors to
# at most 48 MiB of float64 data for the currently supported largest model.
_CACHE_CHUNKS = 2048


class _Cache:
    """One admitted selected page, never a second search or durable request."""
    def __init__(self, db, actor, route, value):
        self.actor,self.route,self.value=actor,route,value
        self.grant=_grant(db,actor,route)
        self.generation=self.grant["generation"] if self.grant else None
        self.cached={}
        self.fetched={}
        self.keys=[(item["offset"],agent_store.digest(item["text"])) for item in value["chunks"]]
        if self.generation is None or not agent_store.has_table(db,"actor_file_embeddings"):
            return
        for i,key in enumerate(self.keys):
            try:
                row=db.execute("""SELECT vector FROM actor_file_embeddings WHERE actor=? AND id=? AND sha256=?
                    AND route=? AND generation=? AND offset=? AND chunk=?""",
                    (actor,value["id"],value["sha256"],route,self.generation,*key)).fetchone()
                if row:
                    vector=struct.unpack(f"<{ROUTES[route]}d",row[0])
                    if all(math.isfinite(n) for n in vector) and math.isfinite(norm:=math.hypot(*vector)) and norm:
                        self.cached[i]=vector
            except (sqlite3.Error,struct.error,TypeError):
                # A missing/corrupt derived cache never substitutes a vector.
                pass

    def input(self, route, value):
        if route!=self.route or value!=self.value:
            raise ValueError("Check the original selected file page.")
        missing=[i for i in range(len(self.keys)) if i not in self.cached]
        return missing,[value["query"],*[value["chunks"][i]["text"] for i in missing]]

    def bound(self):
        _,inputs=self.input(self.route,self.value)
        return len(encode(dict(model=self.route.partition(":")[2],input=inputs,encoding_format="float")).encode())

    def vectors(self, missing, received):
        query,*chunks=received
        self.fetched=dict(zip(missing,chunks))
        full=dict(self.cached)
        full.update(self.fetched)
        return [query,*[full[i] for i in range(len(self.keys))]]

    def retain(self, db):
        if not self.fetched:
            return
        db.execute("""CREATE TABLE IF NOT EXISTS actor_file_embeddings(
            actor TEXT NOT NULL,id TEXT NOT NULL,sha256 TEXT NOT NULL,route TEXT NOT NULL,
            generation TEXT NOT NULL,offset INTEGER NOT NULL,chunk TEXT NOT NULL,vector BLOB NOT NULL,
            PRIMARY KEY(actor,id,sha256,route,generation,offset,chunk))""")
        # Drop only derived records whose original local revision or approved
        # embedding model/grant no longer exists. Never affect file/history.
        db.execute("""DELETE FROM actor_file_embeddings AS c WHERE c.actor=? AND (
            NOT EXISTS (SELECT 1 FROM actor_files f WHERE f.id=c.id AND f.sha256=c.sha256)
            OR NOT EXISTS (SELECT 1 FROM agent_model_grants g WHERE g.actor=c.actor
                AND g.route=c.route AND g.generation=c.generation AND g.private=1))""",(self.actor,))
        for i,vector in self.fetched.items():
            db.execute("""INSERT OR REPLACE INTO actor_file_embeddings VALUES(?,?,?,?,?,?,?,?)""",
                (self.actor,self.value["id"],self.value["sha256"],self.route,self.generation,*self.keys[i],
                 struct.pack(f"<{ROUTES[self.route]}d",*vector)))
        db.execute("""DELETE FROM actor_file_embeddings WHERE rowid IN
            (SELECT rowid FROM actor_file_embeddings WHERE actor=? ORDER BY rowid DESC LIMIT -1 OFFSET ?)""",
            (self.actor,_CACHE_CHUNKS))


def openai(route, prompt, key, *, accounts=False, on_throttle=None, before_post=None, cache=None):
    """Stateless embeddings; the existing inference caller owns authorization and receipts."""
    from . import agent_model_pool as pools
    from .client_provider import _unique
    try:
        value=_packet(json.loads(prompt,object_pairs_hook=_unique))
        if route not in ROUTES or not value["chunks"] or not key or not callable(before_post):
            raise ValueError
        name=route.partition(":")[2]
        missing,inputs=cache.input(route,value) if cache is not None else (
            list(range(len(value["chunks"]))),[value["query"],*[item["text"] for item in value["chunks"]]])
        body=encode(dict(model=name,input=inputs,encoding_format="float")).encode()
        if key.encode() in body or len(body)>model.MAX_REQUEST_BYTES:
            raise ValueError
    except (ValueError,KeyError,TypeError,RecursionError):
        raise model.StepError("Check the selected file search and embedding settings.",unspent=True) from None
    with closing(HTTPSConnection("api.openai.com",timeout=90)) as connection:
        connection.set_debuglevel(0)
        pools.connect(connection)
        before_post()
        connection.request("POST","/v1/embeddings",body=body,
            headers={"Authorization":"Bearer "+key,"Content-Type":"application/json",
                     "Accept":"application/json","Accept-Encoding":"identity"})
        with connection.getresponse() as response:
            status=response.status
            headers=dict(response.headers.items())
            if accounts:
                pools.throttle(status,headers,on_throttle)
            if (response.getheader("Content-Type","").split(";")[0].strip()!="application/json"
                    or response.getheader("Content-Encoding","identity").lower()!="identity"):
                raise model.StepError("No confirmed embedding response.",uncertain=True)
            raw=response.read(model.MAX_RESPONSE_BYTES+1)
    counts=None
    try:
        if len(raw)>model.MAX_RESPONSE_BYTES:
            raise ValueError
        reply=json.loads(raw.decode(),object_pairs_hook=_unique)
        if not isinstance(reply,dict):
            raise ValueError
        if accounts:
            pools.check_openai(status,headers,reply)
        usage=reply.get("usage")
        if (isinstance(usage,dict) and type(usage.get("prompt_tokens")) is int
                and type(usage.get("total_tokens")) is int
                and usage["prompt_tokens"]==usage["total_tokens"]):
            counts=model._usage(dict(input_tokens=usage["prompt_tokens"],output_tokens=0))
        if (not counts or status!=200 or reply.get("error") is not None or reply.get("object")!="list"
                or reply.get("model")!=name or type(reply.get("data")) is not list
                or len(reply["data"])!=len(inputs)):
            raise ValueError
        vectors={}
        for item in reply["data"]:
            if (type(item) is not dict or item.get("object")!="embedding"
                    or type(item.get("index")) is not int or item["index"] in vectors
                    or type(item.get("embedding")) is not list or len(item["embedding"])!=ROUTES[route]):
                raise ValueError
            vectors[item["index"]]=item["embedding"]
        if set(vectors)!=set(range(len(inputs))):
            raise ValueError
        received=[vectors[i] for i in range(len(vectors))]
        full=cache.vectors(missing,received) if cache is not None else received
        result=rank(value,full)
        return encode(result),counts
    except (ValueError,KeyError,TypeError,RecursionError,OverflowError):
        raise model.StepError("No usable embedding response. Check the receipt.",usage=counts,
                              uncertain=not counts) from None

def _grant(db,actor,route):
    return db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?",(actor,route)).fetchone()


def generation(db,actor,route):
    row=_grant(db,actor,route)
    return row["generation"] if row else None


def _pair(db,actor,route,anchor,peer_reply=False):
    from . import agent_inference as ai
    selected,original=_grant(db,actor,route),_grant(db,actor,anchor)
    if (route not in ROUTES or not selected or not original or not selected["private"]
            or selected["payer"]!=original["payer"] or not ai._ready(db,selected)):
        return False
    if peer_reply:
        option=dict(selected,peer_budget_micros=selected["peer_budget"])
        pinned=dict(original,peer_budget_micros=original["peer_budget"])
        if (not ai.peer_offer(option,pinned) or selected["peer_calls"] is None
                and ai.peer_limits(option,ai.discover(db,actor))):
            return False
    return True


def _goal_room(db,goal,config,used,*,after_decision):
    """A selected paid result needs one subsequent decision in this goal."""
    row=db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()
    if not row or config["steps"]-row["step"]<2:
        return False
    assignment=config.get("assignment")
    if assignment is None:
        return True
    if not assignment.get("allow_paid"):
        return False
    limit=assignment.get("decisions")
    return limit is None or limit-used>=(2 if after_decision else 3)


def _answer_room(db,actor,anchor,now,needed,peer_reply):
    # The ordinary model and helper share a payer, but their call
    # ceilings can differ. The result needs a subsequent model decision.
    from . import agent_inference as ai
    terms=ai.own_allowance(db,actor,now,route=anchor,peer_reply=peer_reply)
    left=terms.get(anchor,{}).get("remaining_calls",0)
    return left is None or left>=needed


def answer_reserve(db,actor,parent,now,extra,peer_reply):
    """Keep one earlier quoted ordinary turn on this same payer, not a new reservation."""
    from . import agent_inference as ai
    original=db.execute("SELECT kind,route,reserve FROM agent_model_runs WHERE actor=? AND request_id=?",(actor,parent)).fetchone()
    if not original or original["kind"]!="ordinary":
        return True
    terms=ai.own_allowance(db,actor,now,route=original["route"],peer_reply=peer_reply)
    money=terms.get(original["route"],{}).get("remaining_micros")
    # The next exact result prompt cannot be priced until it exists.
    return money is None or money>=extra+(original["reserve"] or 0)


def routes(db,actor,anchor,*,goal="",peer_reply=False,now=None,after_decision=False,live=False):
    """Only currently compatible explicit embedding grants, never a model preference."""
    from . import agent_inference as ai, agent_iterative, agent_assignment, agent_local, agent_public_scope
    if not anchor or not db.execute("SELECT 1 FROM agent_model_grants WHERE actor=? AND private=1 AND route IN (?,?)",
                                    (actor,*ROUTES)).fetchone():
        return ()
    if goal:
        saved=agent_iterative.policy(db,goal)
        if not saved or agent_store.local_only(db,goal) or agent_public_scope.scope(db,goal):
            return ()
        config=json.loads(saved["config"])
        if not agent_iterative.remaining(db,actor,goal):
            return ()
        used,unknown=agent_assignment._counts(db,actor,goal)
        if unknown or not _goal_room(db,goal,config,used,after_decision=after_decision):
            return ()
    if not live and not _answer_room(db,actor,anchor,agent_local.now() if now is None else now,
                                     2 if after_decision else 3,peer_reply):
        return ()
    offered=[]
    for route in ROUTES:
        if _pair(db,actor,route,anchor,peer_reply):
            option=ai.choose(db,actor,route=route,effort="low",context="private",modality="embedding",
                 now=agent_local.now() if now is None else now,input_bound=1,output_limit=16,peer_reply=peer_reply)
            if (option["available"] and (option["remaining_calls"] is None or
                    option["remaining_calls"]>=(1 if after_decision else 2))):
                offered.append(route)
    return tuple(offered)


def descriptor(db,actor,value,allowed,*,validate=lambda value:True):
    """The ordinary local writer records the exact requested search, not an external result."""
    route=value["name"]
    if route not in allowed:
        raise ValueError("Choose a currently offered embedding route.")
    selected=page(db,actor,value["id"],value["sha256"],value["offset"],value["text"])
    if not validate(selected):
        raise ValueError("The selected file contains protected information.")
    return dict(state="requested",id=selected["id"],sha256=selected["sha256"],
                offset=selected["offset"],_semantic_generation=generation(db,actor,route))


def _pending(db,actor,request,key=None):
    from . import agent_local_effects,agent_files
    row=db.execute("""SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?
        AND scope='private' AND kind IN ('ordinary','live')""",(actor,request)).fetchone()
    if not row or row["kind"]=="ordinary" and row["state"]!="completed":
        return None
    proposal=json.loads(row["proposed"] or "{}")
    if not isinstance(proposal,dict):
        return None
    for effect in proposal.get(agent_local_effects.FIELD,()):
        result=effect.get("result",{})
        if (effect.get("name")==agent_files.NAME and result.get("state")=="requested" and "_semantic" in result
                and (key is None or effect.get("key")==key)):
            selected=result["_semantic"]
            if result.get("_request")==agent_store.digest(selected):
                return row,proposal,effect,selected


def parent_for_goal(db,actor,goal):
    last=db.execute("""SELECT receipt FROM checkpoints WHERE goal=? AND phase='iterate'
        ORDER BY step DESC LIMIT 1""",(goal,)).fetchone()
    if last and (usage:=json.loads(last[0]).get("usage_ref")):
        row=db.execute("SELECT request_id FROM agent_model_runs WHERE actor=? AND usage_ref=?",(actor,usage)).fetchone()
        if row and _pending(db,actor,row[0]):
            return row[0]


def goal_allowed(db,actor,goal,parent,route,reserve,operation):
    """Use the existing cumulative task and assignment-attempt ledger."""
    from . import agent_iterative as loop, agent_public_scope
    pending=_pending(db,actor,parent)
    saved=loop.policy(db,goal)
    if (not pending or not saved or agent_store.local_only(db,goal) or agent_public_scope.scope(db,goal)
            or pending[3]["name"]!=route or operation!="semantic:"+agent_store.digest([parent,pending[2]["key"]])
            or not db.execute("""SELECT 1 FROM agent_model_steps WHERE actor=? AND goal=? AND usage_ref=?""",
                              (actor,goal,pending[0]["usage_ref"])).fetchone()):
        return False
    config=json.loads(saved["config"])
    grant=_grant(db,actor,route)
    if not grant or grant["payer"]!=config["payer"]:
        return False
    prior=db.execute("SELECT usage_ref FROM agent_model_runs WHERE actor=? AND request_id=?",(actor,operation)).fetchone()
    if prior and not db.execute("SELECT 1 FROM agent_model_steps WHERE actor=? AND goal=? AND usage_ref=?",
                               (actor,goal,prior["usage_ref"])).fetchone():
        return False
    # The pending helper itself is already charged to the goal after reservation.
    spent=loop._spent(db,actor,goal)
    if spent+(0 if prior else reserve)+(pending[0]["reserve"] or 0)>config["budget_micros"]:
        return False
    used,unknown=db.execute("""SELECT count(*),coalesce(max(r.state='unknown'),0)
        FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
        WHERE s.actor=? AND s.goal=? AND r.request_id!=?""",(actor,goal,operation)).fetchone()
    return not unknown and _goal_room(db,goal,config,used,after_decision=True)


def fulfill(agent,parent,*,current,goal="",peer_reply=False,verify_source=None,validate=None,key=None):
    """Resolve one actual local selection outside the writer, then settle its own receipt."""
    from . import agent_local,agent_local_effects
    with agent.store() as db:
        selected=_pending(db,agent.actor,parent,key)
        if not selected:
            return None
        row,_,effect,value=selected
        anchor=row["route"]
        key=effect["key"]
        approved=effect["result"]["_semantic_generation"]
        operation="semantic:"+agent_store.digest([parent,key])
    def authorized(tx):
        original=_pending(tx,agent.actor,parent,key)
        if row["kind"]=="ordinary":
            helper=tx.execute("SELECT state,ended FROM agent_model_runs WHERE actor=? AND request_id=?",
                              (agent.actor,operation)).fetchone()
            # Admission counts our reservation once; a completed exact
            # receipt still returns its paid result if later work uses room.
            if helper is None or helper["state"]=="unknown" and helper["ended"] is None:
                now=agent_local.now()
                if (not _answer_room(tx,agent.actor,anchor,now,1 if helper else 2,peer_reply)
                        or helper and not answer_reserve(tx,agent.actor,parent,now,0,peer_reply)):
                    return False
        return bool(original and original[2]["key"]==key and original[3]==value
                    and current(tx) and generation(tx,agent.actor,value["name"])==approved
                    and _pair(tx,agent.actor,value["name"],anchor,peer_reply))
    try:
        receipt=Tools(agent).search(ident=value["id"],sha256=value["sha256"],offset=value["offset"],
            query=value["text"],route=value["name"],operation=operation,objective=row["objective"],
            before_send=authorized,verify_source=verify_source,validate=validate,
            _goal=goal,_parent=parent,_peer_reply=peer_reply)
    except (ValueError,OSError,TypeError):
        receipt=dict(state="held",reason="Check the current selected file and embedding grant.")
    result=(dict(state=receipt["state"],**receipt["result"]) if "result" in receipt
            else dict(state=receipt["state"],reason=receipt.get("reason","No confirmed semantic search result.")))
    with agent.store(write=True) as db:
        if receipt["state"]=="unknown":
            helper=db.execute("""SELECT state,ended FROM agent_model_runs
                WHERE actor=? AND request_id=?""",(agent.actor,operation)).fetchone()
            # An in-flight replay returns unknown before the originating
            # dispatch settles. Do not retire its still-pending local effect
            # or replace a newly completed helper with the stale observation.
            if not helper or helper["state"]!="unknown" or helper["ended"] is None:
                return result
        original=_pending(db,agent.actor,parent,key)
        if not original or original[2]["key"]!=key or original[3]!=value:
            return None
        _,proposal,found,_=original
        # Settle the existing local request, retaining the original immutable
        # arguments privately for exact replay. No new action or history store.
        at=agent_local.now()
        position=agent_store.observation_position(db)
        found.update(result=dict(result,_request=found["result"]["_request"],_semantic=value,
                                 _semantic_generation=approved),at=at,position=position)
        for attempt in proposal.get("own_requests",()):
            if attempt["key"]==key:
                attempt.update(at=at,position=position)
        db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
                   (encode(proposal),agent.actor,parent))
    return result


class Tools:
    """Optional worker-owned SDK; an explicit search uses the existing payer ledger."""
    def __init__(self, agent):
        self.agent=agent

    def discover(self):
        from . import agent_inference as ai
        with self.agent.store() as db:
            return [item for item in ai.discover(db,self.agent.actor)
                    if "embedding" in item["modalities"] and item["private"]]

    def search(self, *, ident, sha256, offset, query, route, operation, objective, before_send=None,
               verify_source=None,validate=None,_goal="",_parent="",_peer_reply=False):
        from . import agent_inference as ai, agent_local
        from .client_json import contains_key
        agent=self.agent
        agent_store.identifier(operation)
        agent_store.identifier(objective)
        if route not in ROUTES:
            raise ValueError("Choose the explicitly granted embedding route.")
        with agent.store() as db:
            epoch,paused=db.execute("SELECT epoch,paused FROM person").fetchone()
            if paused:
                return ai._hold(route,"Check the current actor.")
            value=page(db,agent.actor,ident,sha256,offset,query)
            cache=_Cache(db,agent.actor,route,value)
        def current(tx):
            try:
                identity,actor,now,paused=tx.execute("SELECT identity,actor,epoch,paused FROM person").fetchone()
                return (identity==agent.identity and actor==agent.actor and now==epoch and not paused
                        and (not before_send or before_send(tx))
                        and cache.grant is not None and ai._grant_current(tx,cache.grant)
                        and page(tx,agent.actor,ident,sha256,offset,query)==value
                        and not contains_key(value,ai._disclosure_keys(tx,None,(),actor=agent.actor))
                        and (not validate or validate(value)))
            except (ValueError,OSError,TypeError):
                return False
        # Empty remaining file: no external request and no manufactured charge.
        if not value["chunks"]:
            return dict(state="empty",result=rank(value,[[1.0]]))
        with agent_store.database(agent.path,detached=True) as db:
            receipt=ai.infer(db,agent.actor,encode(value),objective=objective,request_id=operation,
                now=agent_local.now(),route=route,effort="low",kind="helper",context="private",
                modality="embedding",output_limit=16,before_send=current,verify_source=verify_source,
                peer_reply=_peer_reply,_embedding_goal=_goal,_embedding_parent=_parent,_embedding_cache=cache)
        if receipt["state"]=="completed":
            if not receipt["text"]:
                return dict(receipt,state="held",reason="The original local search result is unavailable.")
            try:
                with agent.store(write=bool(cache.fetched)) as db:
                    if not current(db):
                        return dict(receipt,state="held",reason="The selected file changed. Search its current revision.",text="")
                    cache.retain(db)
            except sqlite3.Error:
                # Cache retention is optional. A failed derived write cannot
                # invalidate a usable paid receipt or authorize stale bytes.
                with agent.store() as db:
                    if not current(db):
                        return dict(receipt,state="held",reason="The selected file changed. Search its current revision.",text="")
            return dict(receipt,result=json.loads(receipt["text"]))
        return receipt
