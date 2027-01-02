"""Reference-local attention to existing observations, never a provider poll.

A private standing decision may see a bounded exact local source page and
choose which observations to retain/discard. An ordinary board decision sees
only the availability/count and can request a wholly separate private goal.
The event receipts, not generated text, authorize local dispositions.
"""
from importlib.util import find_spec
import json

from . import agent_store, client_expenses

SOURCES=("studio_chat","studio_callbacks","studio_calls","meet_calls","personal_mail")
_STUDIO_PENDING="studio_pending"  # Internal union of both approved shared sources.
_CALL_CHANNELS={"studio_calls":"Studio call","meet_calls":"Meet"}
OBJECTIVE="Consider your own pending local observations and decide what to retain. Leave others pending."
_MAX_ITEMS=20
_MAX_BYTES=8000
BUDGET_REASON="The exact local observation page exceeds its original spend allowance; smaller pages may still fit."


def sources(spec):
    """An explicit standing approval. Other runtimes retain their own policies."""
    allowed=spec.get("observation_sources",[])
    if (type(allowed) is not list or any(type(s) is not str or s not in SOURCES for s in allowed)
            or len(set(allowed))!=len(allowed)):
        raise ValueError("Choose approved local observation sources.")
    return allowed


def wake_enabled(spec):
    enabled=spec.get("observation_wake",False)
    if type(enabled) is not bool or enabled and not sources(spec):
        raise ValueError("Choose observation sources before enabling their independent wake.")
    return enabled


def _safe_prose(values):
    # Actor-owned source content is data, not a model instruction. Apply only
    # structural text and credential boundaries; audience comes from the
    # signed source scope, never from its wording.
    from .agent_recall import _safe
    return all(_safe("observation",v) for v in values)


def _body(original,source="studio_chat"):

    from .agent_recall import _safe
    body={k:original.get(k) for k in ("id","kind","thread","sender","name","title","text")}
    # Channel metadata belongs to this existing communication source. Other
    # typed event sources need their own explicit local context contract.
    if original.get("kind")=="coordination":
        from .agent_messages import coordination
        event=coordination(original)
        if (event["type"].startswith("channel.") or event["type"] in ("work.lease","meet.started")) and source=="studio_chat":
            body["coordination"]=event
        elif event["type"]=="card.response" and source=="studio_callbacks":
            # The signed envelope already bound this to the original author
            # placement. The fields are untrusted data, never an invocation.
            if not _safe_prose(v for v in event["facts"]["values"].values() if type(v) is str):
                return dict(id=original["id"],withheld=True)
            body["coordination"]=event
        else:
            return dict(id=original["id"],withheld=True)
    if original.get("attachment") and original.get("kind") in ("group","progress"):
        # The signed replay placeholder is not the author's literal prose.
        # The exact own delivery receipt can additionally include authored
        # display data in this same canonical observation.
        from . import client_cards
        if body["text"]==client_cards.BODY:
            body["text"]=""
            body["attachment"]=original["attachment"]
            if "card_content" in original:
                try:
                    card=original["card_content"]
                    client_cards.reply_attachment(card,"self",0)
                    body.update(title=card["title"],text=card["text"],card_data=card["data"])
                    if card.get("actions"):
                        body["card_actions"]=card["actions"]
                except (ValueError,TypeError,KeyError):
                    return dict(id=original["id"],withheld=True)
    if source=="studio_chat" and original.get("files"):
        from . import client_files
        files=client_files.descriptors(original["files"])
        body["files"]=dict(event=original["id"],files=[file for file in files
            if _safe("observation",file["filename"])])
    if source=="studio_chat" and original.get("superseded_sources"):
        from .agent_messages import corrected_sources
        body["superseded_sources"]=corrected_sources(original)
    if original.get("event_subject"):
        body["subject"]=original["event_subject"]
    if (type(body["id"]) is not int or any(type(v) is not str for k,v in body.items()
                                            if k not in ("id","coordination","attachment","card_data","card_actions","superseded_sources","files"))
            or not _safe("observation",*(v for v in body.values() if isinstance(v,str)))
            or len(agent_store.encode(body).encode())>_MAX_BYTES-512):
        # Do not let unsafe or indivisible text pin the intake queue forever.
        # This exact receipt-bound marker is not a view of the original text.
        return dict(id=original["id"],withheld=True)
    return body


def stale(body):
    """The message itself or an explicit source has been corrected."""
    return bool(body.get("superseded") or body.get("superseded_sources"))


def scope(db):
    # The standalone base worker has no signed external observation authority.
    if find_spec("cryptography") is None:
        return None
    from . import agent_messages, agent_mailbox
    if placement:=agent_messages._scope(db):
        return placement
    try:
        policy=agent_mailbox._policy(db)
        identity=db.execute("SELECT identity FROM person").fetchone()[0]
        return ("local-mail",identity,policy["permission"])
    except ValueError:
        return None


def _source_scope(db,agent,source):
    if find_spec("cryptography") is None:
        return None
    from . import agent_messages, agent_mailbox
    if source=="personal_mail":
        try:
            policy,_,_=agent_mailbox._current(db,agent)
            return ("local-mail",agent.identity,policy["permission"])
        except ValueError:
            return None
    placement=agent_messages._scope(db)
    return placement if placement and agent_messages._active(db,agent,placement) else None


def _retired(db,agent,item):
    """Only an exact, positively retired source may release a settled hold."""
    source=item["source"]
    previous=tuple(item["scope"])
    if binding:=_source_scope(db,agent,source):
        return previous!=binding
    if source=="personal_mail" and len(previous)==3 and previous[:2]==("local-mail",agent.identity):
        from . import agent_mailbox
        return agent_mailbox.permission_retired(db,previous[2])
    return False


def _active(db,agent,scope_key,source):
    return bool(scope_key and tuple(scope_key)==_source_scope(db,agent,source))


def qualify(source,source_id,scope,original):
    """Native IDs can collide, or be reused by bounded caption storage."""
    receipt=[list(scope),original.get("ticket"),original.get("event")]
    return f"{source}:{source_id}:"+agent_store.digest(receipt)


def _call_body(original):
    from . import agent_call_memory
    # A caption is local, source-scoped and attributed, not a verified fact.
    # Never turn timing metadata or unconfirmed output into authority.
    body={k:original[k] for k in ("id","channel","role","start","end","text")}
    if body["role"] in ("user","user_complete","user_partial"):
        body["speech"]="complete" if body["role"]=="user_complete" else "fragment"
        if body["role"] in ("user_complete","user_partial") and body["end"]==body["start"]:
            body["timing"]="unobserved"
        body["role"]="user"
    elif body["role"] in agent_call_memory.OUTPUT_ROLES:
        agent_call_memory.output_status(body,body["role"],body["start"],body["end"])
        body.update(role="draft",speech="playback_unconfirmed")
    elif body["role"]=="room_input":
        body.update(role="context",speech="context_received")
    if not _safe_prose([body["text"]]):
        return dict(id=original["id"],withheld=True)
    return body


def _projection(original,source):
    if source=="personal_mail":
        # Keep adapter-issued redaction and hidden routing metadata. Ordinary
        # source prose remains visible in the actor's local context.
        body=dict(id=original["id"],source="untrusted_mail",title=original["title"],text=original["text"])
        if original["redacted"] or not _safe_prose([body["title"],body["text"]]):
            return dict(id=original["id"],withheld=True)
        if original.get("direction")=="outgoing":
            body["recipient"]=original["recipient"]
        elif original.get("origin") and _safe_prose([original["reply_purpose"]]):
            body["reply_allowed"]=True
            body["reply_purpose"]=original["reply_purpose"]
        return body
    return _call_body(original) if source in _CALL_CHANNELS else _body(original,source)


def _shared_source(source, *, indexed=False):
    # A signed callback is a distinct source even when only chat attention
    # is approved. Never give the same original a different disposition ID.
    from .agent_messages import OBSERVATION_CARD as card
    if indexed:
        return f"({card})={int(source=='studio_callbacks')}"
    return card if source=="studio_callbacks" else "NOT ("+card+")"


def _source_rows(db,agent,scope,source,*,pending=True,exact=None,recent=None,exclude_ticket=None,count_only=False,exists_only=False,thread=None):
    from . import agent_messages as events
    if source=="personal_mail":
        from . import agent_mailbox
        rows=agent_mailbox._observations(db,agent,pending=pending is True,event=exact,
                    retained=pending is False,all_rows=True,recent=recent,chronological=pending is True,count_only=count_only,exists_only=exists_only)
        if count_only or exists_only:
            yield rows
            return
        for row in rows:
            original=dict(json.loads(row["payload"]),id=row["id"])
            if pending is not True:
                original.pop("preview",None)
            yield row["id"],original,original.get("observed",original["at"]),bool(row["pending"]),row["position"]
    elif source in _CALL_CHANNELS:
        from . import agent_call_memory as calls
        rows=calls._select(db,agent,_CALL_CHANNELS[source],pending_only=pending is True,key=exact,
                            recent=recent,retained_only=pending is False,
                            exclude_ticket=exclude_ticket,all_pending=True,count_only=count_only,exists_only=exists_only)
        if count_only or exists_only:
            yield rows
            return
        for row in rows:
            if pending is None or (row["retained"] is None)==pending:
                yield row["id"],calls._original(row),row["observed"],row["retained"] is None,row["position"]
    elif schema:=events._observation_schema(db):
        args=list(scope)
        where=" AND payload IS NOT NULL"
        if pending is not None:
            where+=" AND pending=?"
            args.append(int(pending))
        if exact is not None:
            where+=" AND event=?"
            args.append(exact)
        if thread is not None:
            where+=" AND json_extract(payload,'$.thread')=?"
            args.append(thread)
        # Split sources before ordering or any bounded recent lookup; an
        # approved callback must not be hidden behind unrelated chat records.
        # The recent mixed-status and unprocessed chronological indices
        # can seek the exact source expression. Keep the original plan for
        # retained-only reads, even when many other rows are pending.
        indexed = recent is not None and pending is None and exact is None
        if source!=_STUDIO_PENDING:
            where+=" AND "+_shared_source(source,indexed=bool(indexed or pending is True))
        where=" FROM arrival_observations o WHERE workspace=? AND reference=? AND member=?"+where
        if exists_only:
            yield bool(db.execute("SELECT 1"+where+" LIMIT 1",args).fetchone())
            return
        if count_only:
            yield db.execute("SELECT count(*)"+where,args).fetchone()[0]
            return
        chronological=events.OBSERVATION_TIME
        if recent is not None and pending is not True and exact is None:
            order=f" ORDER BY {chronological} DESC,event DESC LIMIT ?"
            args.append(recent)
        elif pending is True:
            # Match _chronological's source tie: callbacks before chat.
            partition=f",({events.OBSERVATION_CARD}) DESC" if source==_STUDIO_PENDING else ""
            order=f" ORDER BY {chronological},observed{partition},event"
        else:
            order=" ORDER BY event"
        for row,original in events._observation_rows(db,scope,schema,where+order,args):
            yield row["event"],original,row["observed"],bool(row["pending"]),row["position"]


def _audience(original,source):
    if source=="personal_mail":
        return "mailbox"
    if source in _CALL_CHANNELS:
        return "private_call" if source=="studio_calls" else "meeting"
    kind=original.get("coordination",{}).get("type")
    if kind=="channel.mention":
        return "targeted"  # The separate notification is not the room post.
    if kind in ("card.response","work.lease","channel.invited","channel.invitation_state","meet.started"):
        # These signed receipts are for exact recipient placements, not the
        # whole room or board named by the source object.
        return "direct"
    thread=original.get("thread","")
    return "group" if thread.startswith("group:") else "direct" if thread.startswith(("dm:","pair:")) else "studio"


def _direction(original,source,scope):
    """Presentation only: exact existing actor/source attribution, not inferred prose."""
    if source=="personal_mail":
        return "outgoing" if original.get("direction")=="outgoing" else "incoming"
    if source in _CALL_CHANNELS:
        from . import agent_call_memory
        role=original["role"]
        if role in ("user","user_complete","user_partial"):
            return "incoming"
        if role in agent_call_memory.OUTPUT_ROLES:
            return "outgoing"
        return "context"  # Forwarded context is not an authored/played utterance.
    if original.get("kind")=="coordination":
        return "observed"
    return "outgoing" if original.get("sender")==scope[2] else "incoming"


def _item(source,scope,key,original,observed,*,pinned=None):
    # Bind mail to the stable reference, never to a second body in memory.
    preview=None
    if source=="personal_mail":
        # Reopening a retained link after key renewal preserves its original
        # citation. A current permission only governs new provider actions.
        if "permission" in original:
            scope=(*scope[:2],original["permission"])
        if "preview" in original:
            original=dict(original)
            preview=original.pop("preview")
    ident=qualify(source,key,scope,original)
    body=_projection(original,source)
    at=original.get("at",observed)
    body.update(id=ident,source=source,at=at,observed=observed,audience=_audience(original,source))
    if original.get("superseded_by") or original.get("superseded"):
        body["superseded"]=True
    # Quiet controls scheduling only; it never changes an observed source's
    # identity, reflection or ordinary private memory.
    content={k:v for k,v in original.items() if k!="quiet"} if "quiet" in original else original
    links={}
    if source=="studio_chat" and "at" in original and original.get("kind")!="coordination":
        from .agent_messages import observed_chat
        content=observed_chat(original)
        # History and inbox can disclose different parents of the same
        # message. A saved view binds every link it saw. Corrections of
        # this message still change the underlying evidence.
        for relation in ("reply_to","supersedes"):
            if relation in content:
                parent=content.pop(relation)
                if pinned is None or relation in pinned.get("links",{}):
                    links[relation]=parent
    item=dict(id=ident,source=source,source_id=key,scope=list(scope),observed=observed,
              stamp=agent_store.digest(content),body_stamp=agent_store.digest(body),body=body)
    if links:
        item["links"]=links
    if original.get("quiet"):
        item["quiet"]=True
    if type(links.get("supersedes")) is int and not body.get("withheld"):
        body["supersedes"]=qualify(source,links["supersedes"],scope,{})
    body["direction"]=_direction(original,source,scope)
    if source=="personal_mail" and body["direction"]=="incoming" and not body.get("withheld"):
        if preview is not None:
            if agent_store.digest(preview)!=original["preview_stamp"] or not _safe_prose([preview]):
                raise ValueError("The screened mailbox excerpt changed.")
            body["text"]=preview
        # The screened From address is a claim, never an authenticated person
        # or reply authorization. The original immutable mail stamp already
        # binds it; this is additive presentation metadata like direction.
        sender=original.get("sender")
        body["claimed_sender"]=sender if isinstance(sender,str) and _safe_prose([sender]) else "Unknown sender"
    return item


def _chronological(item):
    order=item.get("local_order",item["source_id"])
    if "position" in item:
        # Signed predecessors can share a slot after out-of-order catch-up.
        signed=order if item["source"] in ("studio_chat","studio_callbacks") else 0
        return (item["body"]["at"],item["position"],signed,item["source"],order,item["id"])
    return (item["body"]["at"],item["observed"],0,item["source"],order,item["id"])


def _source_items(db,agent,binding,source,*,pending,**options):
    for key,original,observed,is_pending,position in _source_rows(db,agent,binding,source,pending=pending,**options):
        actual=source
        if source==_STUDIO_PENDING:
            coordination=original.get("coordination")
            actual=("studio_callbacks" if isinstance(coordination,dict)
                    and coordination.get("type")=="card.response" else "studio_chat")
        item=_local_item(_item(actual,binding,key,original,observed),is_pending)
        if pending is not True:
            item["position"]=position
        yield item


def _items(db,agent,config,*,pending=True,exact=None,recent=None,exclude_ticket=None):
    for source in sources(config):
        if not (binding:=_source_scope(db,agent,source)):
            continue
        yield from _source_items(db,agent,binding,source,pending=pending,exact=exact,recent=recent,
                                 exclude_ticket=exclude_ticket)


def _pending_sources(db,agent,config,*,combine=True):
    # These two source predicates partition the same captured rows. Merge
    # only when both were approved and resolve to the same current binding.
    approved={source:binding for source in sources(config)
              if (binding:=_source_scope(db,agent,source))}
    if combine and approved.get("studio_chat") and approved["studio_chat"]==approved.get("studio_callbacks"):
        yield _STUDIO_PENDING,approved.pop("studio_chat")
        del approved["studio_callbacks"]
    yield from approved.items()


def _attention_view(item):
    """Fit only the intake presentation; the full safe source stays in history."""
    body=item["body"]
    def fits(value,_):
        return len(agent_store.encode([value]).encode())<=_MAX_BYTES
    if fits(body,0):
        return item
    from . import agent_recall
    if part:=agent_recall._fit_source_slice(body,0,_MAX_BYTES,fits):
        view,_=part
        return dict(item,body=view,body_stamp=agent_store.digest(view))
    return item  # A page cannot consume indivisible metadata beyond its limit.


def _pending_items(db,agent,config):
    """Merge the same source-ordered pending rows for bounded local reads."""
    from heapq import merge
    # The signed sources partition the same rows. Their independent ordered
    # seeks are already disjoint, and the merge supplies the original tie.
    streams=(_source_items(db,agent,binding,source,pending=True) for source,binding in _pending_sources(db,agent,config,combine=False))
    return (_attention_view(item) for item in merge(*streams,key=_chronological))


def _pending_exists(db,agent,config):
    """No history scan is needed to allocate an empty current source queue."""
    return any(next(_source_rows(db,agent,binding,source,exists_only=True),False)
               for source in sources(config) if (binding:=_source_scope(db,agent,source)))


def _pending_count(db,agent,config):
    """Exact authorized count without materializing any source body."""
    return sum(next(_source_rows(db,agent,binding,source,count_only=True),0)
               for source,binding in _pending_sources(db,agent,config))


def _pages(db,agent,config,*,byte_limit=_MAX_BYTES):
    """One bounded chronological stream; a reply-eligible email stays alone."""
    if not (scope_key:=scope(db)):
        return
    items=[]
    size=2  # JSON array; only the visible projection consumes inference context.
    def page(source="mixed"):
        return dict(source=source,scope=list(scope_key),items=items)
    limit=min(_MAX_BYTES,byte_limit)
    # Stream source-ordered rows instead of accumulating the whole inbox.
    # Each model page remains bounded even as passive history grows.
    for item in _pending_items(db,agent,config):
        reply=item["source"]=="personal_mail" and item["body"].get("reply_allowed")
        length=len(agent_store.encode(item["body"]).encode())
        if items and (reply or size+1+length>limit):
            yield page()
            items=[]
            size=2
        if length+2>limit:
            continue
        size+=length+int(bool(items))
        items.append(item)
        if reply or len(items)==_MAX_ITEMS:
            yield page("personal_mail" if reply else "mixed")
            items=[]
            size=2
    if items:
        yield page()


def _failed_receipt(db,agent,goal):
    """The exact original attention decision, not an unrelated model failure."""
    from . import agent_local
    return db.execute("""SELECT coalesce(cost,reserve) AS spent,reconciled FROM agent_model_runs
        WHERE actor=? AND request_id=? AND state='failed'""",
        (agent.actor,agent_local.decision_key(agent.identity,goal,0))).fetchone()


def _affordable_pages(db,agent,config,*,byte_limit=_MAX_BYTES):
    """Split an exact page only after a confirmed, zero-dispatch size hold.

    The original approval, scope and receipt-bound item pins do not change.
    Reopening the same page uses the same partition, and a single item which
    cannot fit remains pending rather than hiding later independent items.
    """
    from . import agent_iterative as loop
    saved=loop._standing(db)
    placement=scope(db)
    oversized=set()
    exposed=set()
    considered=False
    scope_key=""
    if saved and placement:
        scope_key=agent_store.encode(list(placement))
        considered=bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_attention_considered'").fetchone())
        # Only unfinished goals can hold an unspent oversized page.
        oversized={row[0] for row in db.execute("""SELECT json_extract(l.config,'$.attention_page')
            FROM agent_goal_loops l JOIN goals g ON g.id=l.goal
            WHERE json_extract(l.config,'$.local_attention')=1
              AND json_extract(l.config,'$.standing')=?
              AND json_extract(l.config,'$.attention_scope')=?
              AND g.state NOT IN ('completed','failed')
              AND g.state='help' AND g.step=0 AND g.reason=?""",
            (saved["generation"],scope_key,BUDGET_REASON))}
        # A model reservation is an unresolved exposure, even at zero
        # cost. Completed results can lose their later disposition checkpoint;
        # paid failures also remain exact original exposures. The outer page
        # placement may change without changing a device-owned source. Fence
        # just those original source pins, not unrelated new observations.
        # Recovery of the original goal restores its durable offer directly.
        # A reviewed approval can reconsider settled sources, not an
        # unknown call or an unreconciled result still missing its disposition
        # checkpoint. The same exact current decision rule covers the first
        # page and later native-read consideration; later steps also require
        # the original pinned offer. Start with attention goals, not run history.
        from . import agent_local, agent_outcomes
        if agent_outcomes.installed(db):
            for goal,step,offer,approval,request in db.execute("""SELECT g.id,g.step,l.offer,l.config,r.request_id
                FROM agent_goal_loops l CROSS JOIN goals g ON g.id=l.goal
                CROSS JOIN agent_model_steps s ON s.goal=g.id AND s.actor=? AND s.task='iteration'
                CROSS JOIN agent_model_runs r ON r.actor=s.actor AND r.usage_ref=s.usage_ref
                WHERE json_extract(l.config,'$.local_attention')=1 AND l.offer!=''
                  AND (g.step=0 OR (g.step>0 AND g.phase='iterate'))
                  AND (r.state='unknown' OR (r.state='completed' AND r.reconciled IS NULL)
                       OR (json_extract(l.config,'$.standing')=? AND (r.state='completed' OR
                            (r.state='failed' AND coalesce(r.cost,r.reserve)>0))))""",
                (agent.actor,saved["generation"])):
                if request!=agent_local.decision_key(agent.identity,goal,step):
                    continue
                if page:=json.loads(offer).get("local_observations"):
                    if step:
                        original=json.loads(approval)
                        if (page!=original.get("attention_pin")
                                or agent_store.digest(page)!=original.get("attention_page")):
                            continue
                    exposed.update(agent_store.digest(item) for item in page["items"])
    def split(page):
        items=page["items"]
        if len(items)>1 and agent_store.digest(pin(page)) in oversized:
            middle=len(items)//2
            yield from split(dict(page,items=items[:middle]))
            yield from split(dict(page,items=items[middle:]))
        else:
            yield page
    for page in _pages(db,agent,config,byte_limit=byte_limit):
        # Preserve the regular chronological page boundaries before ignoring
        # considered items. Otherwise an unrelated earlier deletion can
        # silently change the membership of a selected later page.
        stamps={agent_store.digest(pin_item(item)):item for item in page["items"]}
        previous=exposed.intersection(stamps)
        if considered:
            # The exact item pin includes its own source, scope and receipt.
            # The outer page scope protects dispatch, not private experience
            # deduplication when the same actor joins or leaves Studio.
            previous.update(r[0] for r in db.execute("""SELECT stamp FROM agent_attention_considered
                WHERE generation=? AND stamp IN (SELECT value FROM json_each(?))""",
                (saved["generation"],agent_store.encode(list(stamps)))))
        items=[item for stamp,item in stamps.items() if stamp not in previous]
        if items:
            yield from split(dict(page,items=items))


def considered(db,config,page):
    """Record only exact input fingerprints after a settled decision.

    Deferred items stay pending and source-readable. A new item pin or a
    new reviewed standing generation can be considered independently. The
    receipt and the local disposition commit in this same transaction.
    """
    db.execute("""CREATE TABLE IF NOT EXISTS agent_attention_considered(
        generation TEXT NOT NULL, scope TEXT NOT NULL, stamp TEXT NOT NULL,
        PRIMARY KEY(generation,scope,stamp)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS agent_attention_source_pin ON agent_attention_considered(generation,stamp)")
    db.executemany("INSERT OR IGNORE INTO agent_attention_considered VALUES(?,?,?)",
        ((config["standing"],agent_store.encode(page["scope"]),agent_store.digest(item)) for item in page["items"]))


def offer(db,agent,config,*,byte_limit=_MAX_BYTES):
    """Resolve only the exact page chosen for this private attention goal."""
    wanted=config.get("attention_page")
    if bound:=config.get("attention_pin"):
        # A continuation reopens its own already considered source, not a
        # fresh scheduler page or another agent's observation.
        if wanted!=agent_store.digest(bound) or not current(db,agent,bound,pending=True):
            return None
        try:
            return restore(db,agent,bound)
        except (ValueError,KeyError,TypeError):
            return None
    return next((page for page in _affordable_pages(db,agent,config,byte_limit=byte_limit)
                 if wanted==agent_store.digest(pin(page))),None)


def pin(page):
    """Keep exact source-qualified IDs, receipt scope and digests, not another transcript."""
    return dict(page,items=[pin_item(item) for item in page["items"]])


def pin_item(item):
    return {k:v for k,v in item.items() if k not in ("body","pending","quiet","position")}


def _row(db,agent,item):
    source=item["source"]
    event=item["source_id"]
    if source=="personal_mail":
        from . import agent_mailbox
        return agent_mailbox.observation(db,agent,event,local=True)
    if source in _CALL_CHANNELS:
        from . import agent_call_memory as calls
        return calls.observation(db,agent,_CALL_CHANNELS[source],event)
    from . import agent_messages as events
    return db.execute("""SELECT payload,pending,observed,position FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND event=? AND """+_shared_source(source),
        (*item["scope"],event)).fetchone() if events._has_observations(db) else None


def open_observation(db,agent,item,*,retained=False,pending=False):
    """Reopen exactly one private source pin; neither restore nor lookup fetches the network."""
    source=item["source"]
    if source not in SOURCES or source!="personal_mail" and not _active(db,agent,item["scope"],source):
        return None
    row=_row(db,agent,item)
    if not row or row["payload"] is None or pending and not row["pending"] or retained and row["pending"]:
        return None
    if source=="personal_mail" and row["scope"]!=tuple(item["scope"]):
        return None
    from . import agent_messages
    original=(agent_messages._observation(db,item["scope"],row["payload"])
              if item["source"]=="studio_chat" else json.loads(row["payload"]))
    observed=row["observed"] if "observed" in row.keys() else original.get("observed",original.get("at"))
    if pending and item["source"]=="personal_mail":
        original["preview"]=row["preview"]
    fresh=_item(source,item["scope"],item["source_id"],original,observed,pinned=item)
    # A bounded attention view pins its exact text range as well as the
    # entire original source. Reopen that view only for the unchanged source.
    if fresh["stamp"]==item.get("stamp") and pin_item(fresh)!=pin_item(item):
        fresh=_attention_view(fresh)
    if pin_item(fresh)!=pin_item(item):
        return None
    if not pending:
        fresh["position"]=row["position"]
    return _local_item(fresh,row["pending"])


def _local_item(item,pending):
    if item["source"]=="personal_mail" and not pending:
        item["body"].pop("reply_allowed",None)
        item["body"].pop("reply_purpose",None)
    return dict(item,pending=bool(pending))


def restore(db,agent,saved):
    if not current(db,agent,saved):
        raise ValueError("The original local observation scope changed.")
    items=[]
    for item in saved["items"]:
        if not (fresh:=open_observation(db,agent,item,pending=item["source"]=="personal_mail")):
            raise ValueError("The original local observation changed.")
        fresh.pop("position",None)  # Intake pages omit history ranking.
        items.append(fresh)
    return dict(saved,items=items)


def _page_shape(page):
    if not page or page["source"] not in ("mixed","personal_mail") or not page["items"]:
        return False
    if (page["source"]=="personal_mail" and (len(page["items"])!=1 or page["items"][0]["source"]!="personal_mail")):
        return False
    return len({i["id"] for i in page["items"]})==len(page["items"])


def current(db,agent,page,*,pending=False):
    return _page_shape(page) and all(_active(db,agent,item["scope"],item["source"]) and
               (not pending or open_observation(db,agent,item,pending=True)) for item in page["items"])


def dispositions(ids,value):
    if (type(value) is not list or len(value)>len(ids) or any(
            type(v) is not dict or set(v)!={"id","retain"} or type(v["id"]) is not str
            or v["id"] not in ids or type(v["retain"]) is not bool for v in value)
            or len({v["id"] for v in value})!=len(value)):
        raise ValueError("Consider only distinct offered local observations.")
    return value


def managed_ids(ids,discard,defer):
    def selected(value):
        if (not isinstance(value,(list,tuple)) or any(type(k) is not str or k not in ids for k in value)
                or len(set(value))!=len(value)):
            raise ValueError("Choose only distinct offered local observations.")
        return list(value)
    discard,defer=selected(discard),selected(defer)
    if set(discard).intersection(defer):
        raise ValueError("Choose either discard or defer for one source.")
    return discard,defer


def finish(db,agent,page,discard=(),defer=()):
    """Close an actually considered page; existing sources remain recorded by default."""
    ids={item["id"] for item in page["items"]}
    discard,defer=map(set,managed_ids(ids,discard,defer))
    apply(db,agent,page,[dict(id=item["id"],retain=item["id"] not in discard)
                         for item in page["items"] if item["id"] not in defer])


def apply(db,agent,page,value):
    """Commit disposition with the confirmed decision checkpoint; no wire call."""
    if not current(db,agent,page):
        raise ValueError("The original local observation scope changed.")
    offered={item["id"]:item for item in page["items"]}
    discarded=[]
    for entry in dispositions(offered,value):
        item=offered[entry["id"]]
        if not open_observation(db,agent,item,pending=True):
            continue
        _dispose(db,agent,item,entry["retain"])
        if not entry["retain"]:
            discarded.append(item["id"])
    if discarded:
        from . import agent_memory
        agent_memory.forget_observations(db,discarded)


def _dispose(db,agent,item,retain,*,discard_retained=False):
    event=item["source_id"]
    if item["source"]=="personal_mail":
        from . import agent_mailbox
        agent_mailbox.consider(db,agent,event,retain,discard_retained=discard_retained)
    elif item["source"] in _CALL_CHANNELS:
        from . import agent_call_memory as calls
        calls.consider(db,agent,_CALL_CHANNELS[item["source"]],event,retain,discard_retained=discard_retained)
    else:
        db.execute("UPDATE arrival_observations SET pending=0"+
            ("" if retain else ",payload=NULL")+
            " WHERE workspace=? AND reference=? AND member=? AND event=?",
            (*item["scope"],event))


def iter_observations(db,agent,approved,*,retained=None,recent=None,exclude_ticket=None):
    """One current-source iterator; do not silently cap old searchable history."""
    return _items(db,agent,dict(observation_sources=list(approved)),
                  pending=None if retained is None else not retained,recent=recent,exclude_ticket=exclude_ticket)


def thread_observations(db,agent,approved,source,thread,*,limit):
    """A bounded exact shared conversation page, independent of other rooms."""
    if (source not in approved or source not in ("studio_chat","studio_callbacks")
            or not isinstance(thread,str) or not thread or type(limit) is not int or not 1<=limit<=128):
        return []
    if not (binding:=_source_scope(db,agent,source)):
        return []
    return list(_source_items(db,agent,binding,source,pending=None,recent=limit,thread=thread))


def observations(db,agent,approved,query="",limit=20,retained=None,*,exclude_ticket=None,literal=True,
                 per_source=False):
    """Generic source-labelled local recall. No provider, network or shared projection.

    Keep bounded recent candidates from each source when the caller needs
    to filter and diversify them before imposing the overall limit.
    """
    from heapq import nlargest
    from . import agent_recall, client_terms
    if (type(limit) is not int or not 1<=limit<=128 or type(query) is not str
            or len(query)>2000 or retained not in (None,True,False)):
        raise ValueError("Choose a topic and a bounded history count.")
    query=query.strip()
    if per_source and (query or retained is not None):
        raise ValueError("Per-source pages require unfiltered recent history.")
    if literal:
        terms,identifiers,soft=client_terms._literal_query(query)
    else:
        terms,identifiers=client_terms._query_words(query)
        soft=()
    if query and not terms:
        return []
    def relevance(item):
        return client_terms._match_score(agent_recall.observation_search_text(item),terms,identifiers,soft)
    items=iter_observations(db,agent,approved,retained=retained,recent=None if terms else limit,exclude_ticket=exclude_ticket)
    if not terms:
        return list(items) if per_source else nlargest(limit,items,key=_chronological)
    scored=((score,item) for item in items if not item["body"].get("withheld") and (score:=relevance(item)))
    return [item for _,item in nlargest(limit,scored,key=lambda pair:(pair[0],_chronological(pair[1])))]


def retained_observations(db,agent,approved,query="",limit=20):
    return [i for i in observations(db,agent,approved,query,limit,retained=True,literal=False)
            if not i["body"].get("withheld")]


def open_ids(db,agent,ids,*,with_position=False):
    """Current exact source identifiers; no guessed native IDs or cross-placement access."""
    if (not isinstance(ids,(list,tuple)) or not 1<=len(ids)<=128
            or any(type(i) is not str or len(i)>128 for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError("Choose distinct local observation references.")
    result=[]
    for ident in ids:
        source,sep,native=ident.partition(":")
        key,sep2,_=native.partition(":")
        if source not in SOURCES or not sep or not sep2 or not key.isascii() or not key.isdecimal():
            continue
        key=int(key)
        if not 0<key<2**63:
            continue
        if source=="personal_mail":
            from . import agent_mailbox
            if row:=agent_mailbox.observation(db,agent,key,local=True):
                original=json.loads(row["payload"])
                item=_item(source,row["scope"],key,original,original.get("observed",original["at"]))
                if item["id"]==ident:
                    if with_position:
                        item["position"]=row["position"]
                    result.append(_local_item(item,row["pending"]))
            continue
        if not (binding:=_source_scope(db,agent,source)):
            continue
        for candidate,original,observed,pending,position in _source_rows(db,agent,binding,source,pending=None,exact=key):
            item=_item(source,binding,candidate,original,observed)
            if item["id"]==ident:
                if with_position:
                    item["position"]=position
                result.append(dict(item,pending=pending))
    return result


def inbox(agent,*,limit=20):
    """One bounded oldest-first queue of this actor's unconsidered observations."""
    if type(limit) is not int or not 1<=limit<=20:
        raise ValueError("Choose a positive observation count up to 20.")
    from itertools import islice
    config=dict(observation_sources=list(SOURCES))
    with agent.store() as db:
        pending=_pending_count(db,agent,config)
        result=[]
        for item in islice(_pending_items(db,agent,config),limit):
            body=item["body"]
            if len(agent_store.encode([*result,body]).encode())>_MAX_BYTES:
                break
            result.append(body)
        return dict(items=result,pending=pending,more=len(result)<pending)


def open_records(db,agent,ids):
    """The same exact source open for SDK, CLI and local model reasoning."""
    from . import agent_recall
    opened={i["id"]:dict(i["body"],pending=i["pending"]) for i in open_ids(db,agent,ids)}
    items=[]
    for ident in ids:
        if ident in opened:
            items.append(opened[ident])
        elif ident.partition(":")[0] not in SOURCES:
            if record:=agent_recall.open_local_record(db,ident):
                items.append(record)
    if len(agent_store.encode(items).encode())>64000:
        raise ValueError("Choose fewer exact local observations.")
    return dict(items=items)


def open_local(agent,ids):
    """Open these exact local identifiers, never a remote history request."""
    with agent.store() as db:
        return open_records(db,agent,ids)


def consume(agent,ids,*,retain=True):
    if type(retain) is not bool:
        raise ValueError("Choose whether to retain the exact local observations.")
    with agent.store(write=True) as db:
        items=open_ids(db,agent,ids)
        if len(items)!=len(ids) or retain and not all(i["pending"] for i in items):
            raise ValueError("Choose current local observations.")
        for item in items:
            _dispose(db,agent,item,retain,discard_retained=not retain)
        if not retain:
            from . import agent_memory
            agent_memory.forget_observations(db,ids)
        pending=_pending_count(db,agent,dict(observation_sources=list(SOURCES)))
        return dict(pending=pending,retained=retain)


def _plan(db,agent,route,generation,*,automatic=False):
    """Return the current allocation and its exact local page pin."""
    from . import agent_iterative as loop
    saved=loop._standing(db)
    if not saved or saved["config"]=="null":
        return None
    base=json.loads(saved["config"])
    if not sources(base) or base["routes"].get(route)!=generation:
        return None
    active=loop._routes(db,agent.actor,base)
    if route not in active or base["route"] not in active:
        return None
    placement=scope(db)
    if not placement or not _pending_exists(db,agent,base):
        return None
    # An unresolved allocation for this exact current standing placement
    # must settle first. Old retired seats do not block.
    scope_key=agent_store.encode(list(placement))
    binding="""WHERE json_extract(l.config,'$.local_attention')=1 AND json_extract(l.config,'$.standing')=?
       AND json_extract(l.config,'$.attention_scope')=? AND """
    keys=(saved["generation"],scope_key)
    # Start with the existing unfinished-goal index, not settled loop history.
    unresolved="""SELECT g.id,g.step,g.state,g.lease,g.deadline,l.offer,l.config
       FROM goals g CROSS JOIN agent_goal_loops l ON g.id=l.goal """
    for goal in db.execute(unresolved+binding+"g.state NOT IN ('completed','failed') AND g.state NOT IN ('completed','help','failed')",keys):
        # A continuation that already committed its first exact exposure
        # may later be held or unknown. Its original source stays fenced;
        # unrelated new pages need not wait for explicit reconciliation.
        if goal["state"] in ("held","unknown") and goal["step"]>0:
            from . import agent_local
            config=json.loads(goal["config"])
            bound=config.get("attention_pin")
            if (bound and config["attention_page"]==agent_store.digest(bound)
                    and (not goal["lease"] or goal["deadline"]<=agent_local.now())):
                stamps=[agent_store.digest(item) for item in bound["items"]]
                count=db.execute("""SELECT count(*) FROM agent_attention_considered
                    WHERE generation=? AND scope=? AND stamp IN (SELECT value FROM json_each(?))""",
                    (saved["generation"],scope_key,agent_store.encode(stamps))).fetchone()[0]
                if count==len(stamps):
                    continue
        # A known failed original attention receipt no longer represents
        # an unresolved allocation. Leave its goal for explicit recovery;
        # only the later independent page may be chosen by this standing
        # scheduler. _affordable_pages retains the paid exact input pins.
        if goal["state"]=="unknown" and goal["step"]==0 and goal["offer"]:
            from . import agent_local
            if not goal["lease"] or goal["deadline"]<=agent_local.now():
                failed=_failed_receipt(db,agent,goal["id"])
                if failed and failed["reconciled"]:
                    continue
        # A held mixed page can contain a source whose independent grant has
        # since been replaced. An old result cannot apply to that page, but
        # should not strand unrelated current observations. Require positive
        # retirement and a settled original receipt, or an unleased first
        # decision with no reservation (the model receipt is written before
        # dispatch). Unknown receipts and current/unavailable sources still
        # block. Keep the original goal and fingerprint for exact recovery.
        if goal["state"]!="held" or not goal["offer"]:
            return None
        from . import agent_inference, agent_local
        try:
            page=json.loads(goal["offer"]).get("local_observations")
            retired=bool(page and any(_retired(db,agent,item) for item in page["items"]))
            receipt=agent_inference.receipt(db,agent.actor,
                agent_local.decision_key(agent.identity,goal["id"],goal["step"]))
            unspent=(receipt is None and goal["step"]==0 and not goal["lease"]
                     and agent_store.digest(page)==json.loads(goal["config"]).get("attention_page"))
        except (KeyError,TypeError,ValueError):
            return None
        if not retired or not (unspent or receipt and receipt["state"] in ("completed","failed")):
            return None
    # Unconsidered exact pages remain available, across the durable mixed inbox.
    from . import agent_messages
    quiet_intents=agent_messages._quiet_intents(db,agent_messages._scope(db)) if automatic else set()
    for page in _affordable_pages(db,agent,base):
        if automatic and not any(_wake_status(db,agent,item,quiet_intents)=="eligible" for item in page["items"]):
            continue
        bound=pin(page)
        fingerprint=agent_store.digest(bound)
        # The closed interval is exact equality on the fingerprint. It
        # remains an index seek even after highly duplicated archive statistics.
        if db.execute("""SELECT 1 FROM agent_goal_loops l JOIN goals g ON g.id=l.goal """+binding+
            "json_extract(l.config,'$.attention_page')>=? AND json_extract(l.config,'$.attention_page')<=? AND g.reason!=?",
            (*keys,fingerprint,fingerprint,QUIET_REASON)).fetchone():
            continue
        return (dict(generation=saved["generation"],route=route,scope=page["scope"],page=fingerprint,
                     source=page["source"],count=len(page["items"])),bound)


def plan(db,agent,route,generation,*,automatic=False):
    """Only count/standing pin may enter the existing board choice."""
    if allocation:=_plan(db,agent,route,generation,automatic=automatic):
        return allocation[0]


def queue(db,agent,run,key,*,automatic=False):
    """Chosen local action in an existing decision's settlement transaction."""
    from . import agent_iterative as loop
    old=run.get("attention")
    allocation=_plan(db,agent,run["route"],run["generation"],automatic=automatic) if old else None
    if not allocation:
        return None
    fresh,bound=allocation
    if any(old[k]!=fresh[k] for k in ("generation","scope","route","page")):
        return None
    if old.get("source",fresh["source"])!=fresh["source"]:
        return None
    base=json.loads(loop._standing(db)["config"])
    # A natural consideration ends in one turn unless the actor chooses an
    # approved read. Reuse the existing standing step and spend allowances.
    spec=dict(route=run["route"],effort=run["effort"],steps=base["steps"],budget_micros=base["budget_micros"],
              observation_sources=base["observation_sources"])
    from . import agent_studio_turn
    caps=agent_studio_turn.capabilities(base)
    if ("changes" in caps and base["steps"]>=2
            and base.get("studio_scope")==agent_studio_turn.scope(db)
            and "studio_chat" in sources(base)):
        spec.update(studio_actions=["channels","changes"])
    if ("channels" in caps and base["steps"]>=3
            and base.get("studio_scope")==agent_studio_turn.scope(db)
            and current(db,agent,bound,pending=True)
            and any(agent_studio_turn.attention_cards(restore(db,agent,bound)))):
        spec.update(steps=base["steps"],studio_actions=list(dict.fromkeys([*spec.get("studio_actions",[]),"channels"])))
    if ("apps" in caps and base["steps"]>=3 and fresh["source"]=="mixed"
            and base.get("studio_scope")==agent_studio_turn.scope(db)):
        spec.update(steps=base["steps"],studio_actions=[*spec.get("studio_actions",[]),"apps"])
    try:
        config=loop.resolve(db,agent.actor,client_expenses.objective_id(OBJECTIVE),spec)
    except ValueError:
        return None
    if not config or config.get("standing")!=old["generation"]:
        return None
    config.update(local_attention=True,attention_scope=old["scope"],attention_page=old["page"],
                  attention_source=fresh["source"])
    if automatic:
        config["attention_automatic"]=True
    if spec["steps"]>=2:
        if not current(db,agent,bound,pending=True):
            return None
        config["attention_pin"]=bound
    return loop.create_local_goal(db,agent,config,OBJECTIVE,"attention:"+agent_store.digest(key))



def enabled(db,*,shared=False):
    """Read-only check: a generic new-event wake is separately opted in."""
    from . import agent_iterative as loop
    saved=loop._standing(db)
    if not saved or saved["config"]=="null":
        return False
    config=json.loads(saved["config"])
    return wake_enabled(config) and (not shared or any(s in sources(config) for s in ("studio_chat","studio_callbacks")))


QUIET_REASON="The automatic observation wake was muted."


def _wake_status(db,agent,item,intents):
    if item.get("quiet"):
        return "muted"
    if intents and item["source"]=="studio_chat":
        row=_row(db,agent,item)
        raw=json.loads(row["payload"]) if row and row["payload"] else {}
        peer=raw.get("sender")
        if (peer in intents and raw.get("kind")=="handoff"
                and raw.get("thread")=="pair:"+":".join(sorted((item["scope"][2],peer)))):
            return "pending"
    return "eligible"


def _automatic(db,agent,goal,config):
    if config.get("attention_automatic"):
        return True
    if not config.get("local_attention"):
        return False
    # The original host-created automatic allocation has one exact operation
    # key, not a caller-supplied label or a different manual task.
    key="event-wake:"+agent_store.digest([agent.identity,config["standing"],
                                         config["attention_scope"],config["attention_page"]])
    return bool(db.execute("SELECT 1 FROM goal_operations WHERE goal=? AND operation=?",
                           (goal,"attention:"+agent_store.digest(key))).fetchone())


def wake_block(db,agent,goal,config,page):
    """Only an unspent automatic trigger may wait or retire, never cognition."""
    if not page or not _automatic(db,agent,goal,config):
        return ""
    from . import agent_messages
    intents=agent_messages._quiet_intents(db,agent_messages._scope(db))
    pending=False
    for item in page["items"]:
        if fresh:=open_observation(db,agent,item,pending=True):
            status=_wake_status(db,agent,fresh,intents)
            if status=="eligible":
                return ""
            pending |= status=="pending"
    return "pending" if pending else "muted"


def wake(agent, *, advance=False, steps=None):
    """Schedule one local consideration, not an inference or Studio action.

    Only an explicitly approved standing event wake can allocate this goal.
    Exact source/page deduplication survives a worker restart. No board need
    change. A scheduler with an available worker lane may advance the exact
    allocated consideration after the transaction, never another goal.
    """
    from . import agent_iterative as loop, agent_inference as ai, agent_local
    with agent.store(write=True) as db:
        saved=loop._standing(db)
        if not saved or saved["config"]=="null":
            return "idle"
        base=json.loads(saved["config"])
        if not wake_enabled(base):
            return "idle"
        route=base["route"]
        generation=base["routes"].get(route)
        # Do not permanently pin an allocation that already has no call or
        # money available. The exact final input and reservation are checked
        # again at dispatch; no speculative provider call is made here.
        option=ai.choose(db,agent.actor,route=route,effort=base["effort"],context="private",
                         now=agent_local.now(),for_decision=True,input_bound=1)
        if not option["available"] or option["reserve_micros"]>base["budget_micros"]:
            return "idle"
        if not (pending:=plan(db,agent,route,generation,automatic=True)):
            return "idle"
        key="event-wake:"+agent_store.digest([agent.identity,pending["generation"],pending["scope"],pending["page"]])
        goal=queue(db,agent,dict(attention=pending,route=route,effort=base["effort"],generation=generation),key,automatic=True)
    if not goal:
        return "idle"
    return agent.run(goal=goal,steps=steps).get("state","idle") if advance else "ready"


def reflection_pin(db,goal,prompt):
    """The visible subset of the already selected private page, never withheld text."""
    from . import agent_iterative as loop
    row=loop.policy(db,goal)
    if not row or not json.loads(row["config"]).get("local_attention") or not row["offer"]:
        return None
    page=json.loads(row["offer"]).get("local_observations")
    visible={item["id"] for item in json.loads(prompt).get("local_observations",[]) if not item.get("withheld")}
    if not page or not visible or not visible<={i["id"] for i in page["items"]}:
        return None
    return dict(page,items=[i for i in page["items"] if i["id"] in visible])


def origins_current(db,pages,*,retained=False):
    """Validate source lineage in the current private local store."""
    if find_spec("cryptography") is None:
        return False
    from types import SimpleNamespace
    if not isinstance(pages,dict) or not 1<=len(pages)<=4:
        return False
    agent=SimpleNamespace(identity=db.execute("SELECT identity FROM person").fetchone()[0],path=None)
    try:
        for key,page in pages.items():
            if key!=agent_store.digest(page) or not _page_shape(page):
                return False
            for item in page["items"]:
                if not (fresh:=open_observation(db,agent,item,retained=retained)) or fresh["body"].get("withheld"):
                    return False
        return True
    except (KeyError,TypeError,ValueError):
        return False
