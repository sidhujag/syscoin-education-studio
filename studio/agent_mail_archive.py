"""Retire structured mail drafts only after Studio confirms the exact delivery."""
import json

from .agent_store import digest, encode


def requests(stamp):
    """The same signed turn IDs drive compaction and private delivery accounting."""
    from . import agent_app_turn
    answer, action = "mail-answer:" + stamp, "mail-tool:" + stamp
    requests = ("mail-choose:" + stamp, answer, action,
                "mail-result-" + digest(answer), "mail-result-" + digest(action))
    return requests + agent_app_turn.requests(stamp)


def bind_words(db, model_ref, payload, checksum):
    """Bind the actual final model row, not another row with matching prose."""
    from . import agent_inference
    from .agent_mail_outbox import DeliveryConflict
    row=db.execute("""SELECT r.request_id,r.text,r.proposed FROM agent_model_runs r JOIN person USING(actor)
        WHERE r.usage_ref=? AND r.state='completed' AND r.kind='ordinary' AND r.scope='private'""",(model_ref,)).fetchone()
    if not row or not row["text"] or row["text"]!=payload.get("body"):
        return
    proposal=json.loads(row["proposed"] or "null")
    if (not isinstance(proposal,dict) or not isinstance(proposal.get("own_context"),dict)
            or agent_inference.operation_proposal(proposal).get("action")!="answer"
            or "delivery" in proposal or "attachment" in proposal):
        return
    link=dict(checksum=checksum,stamp=digest(row["text"]))
    prior=proposal.get("own_reply",link)
    if any(prior.get(key)!=value for key,value in link.items()):
        raise DeliveryConflict("Check the original authored reply.")
    proposal["own_reply"]=prior
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=(SELECT actor FROM person) AND request_id=?",
               (encode(proposal),row["request_id"]))


def reply_words(db, agent, link):
    """The current signed local reply can supply exactly the original own words."""
    from . import agent_observation_turn as attention
    if not isinstance(link,dict) or not isinstance(link.get("id"),str):
        return None
    items=attention.open_ids(db,agent,[link["id"]])
    if len(items)!=1:
        return None
    body=items[0]["body"]
    words=body.get("text")
    if (items[0]["source"]!="studio_chat" or body.get("direction")!="outgoing"
            or not isinstance(words,str) or digest(words)!=link.get("stamp")):
        return None
    return words,not attention.stale(body)


def _adopt_position(db, scope, reply, position):
    """An exact alias inherits its original order, bounded by known signed neighbours."""
    db.execute("""UPDATE arrival_observations SET position=min(position, max(?, coalesce((
        SELECT position FROM arrival_observations WHERE workspace=? AND reference=? AND member=?
        AND event<? ORDER BY event DESC LIMIT 1),0)))
        WHERE workspace=? AND reference=? AND member=? AND event=? AND payload IS NOT NULL AND position>?""",
        (position,*scope,reply,*scope,reply,position))


def _finish_words(db, scope, reply, text, proposal, position):
    """Remove the paid body only when the same actual words already exist locally."""
    from . import agent_recall
    link=proposal.get("own_reply",{})
    stored=db.execute("""SELECT payload FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND event=?""",(*scope,reply)).fetchone() if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='arrival_observations'").fetchone() else None
    if stored is None:
        return text,proposal  # The signed acknowledgement can precede its actual chat observation.
    words=reply_words(db,agent_recall._actor(db),link) if stored[0] is not None else None
    if stored[0] is None:
        proposal["own_retired"]=1
        return "",proposal
    if words is not None:
        _adopt_position(db,scope,reply,position)
        # Stale signed words stay historical through the alias's own
        # source check. Only explicit local forgetting retires the graph;
        # an independently valid reflection need not be stale itself.
        return "",proposal
    # Different actual words are different observations, never guessed aliases.
    proposal.pop("own_reply",None)
    return text,proposal


def settle_words(db, scope, item, *, checksum=None):
    """Either signed replay or acknowledgement can identify the same reply."""
    from . import agent_observation_turn as attention, agent_outcomes
    parent=item.get("reply_to")
    if (item.get("sender")!=scope[2] or type(parent) is not int or not 0<parent<item["id"]
            or db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('arrival_outgoing','arrival_reads','agent_model_runs')").fetchone()[0]!=3):
        return
    turn=db.execute("""SELECT r.stamp,p.actor,o.checksum,o.reply FROM arrival_reads r
        JOIN arrival_outgoing o USING(reference,event),person p
        WHERE o.reference=? AND o.event=? AND (o.reply=? OR (o.reply IS NULL AND o.checksum=?))""",
        (scope[1],parent,item["id"],checksum)).fetchone()
    if not turn:
        return
    stamp,actor,original_checksum,reply=turn
    keys=(*requests(stamp),*agent_outcomes.mail_children(db,actor,stamp))
    link=attention.qualify("studio_chat",item["id"],scope,{})
    bound=False
    for row in db.execute("""SELECT request_id,text,proposed,position FROM agent_model_runs WHERE actor=? AND text!=''
        AND request_id IN (SELECT value FROM json_each(?))
        AND (json_extract(proposed,'$.own_reply.id')=? OR json_extract(proposed,'$.own_reply.checksum')=?)""",
        (actor,encode(keys),link,original_checksum)):
        proposal=json.loads(row["proposed"])
        alias=proposal["own_reply"]
        text=row["text"]
        if alias.get("id",link)!=link or alias["stamp"]!=digest(item.get("text")):
            continue
        bound=bound or "id" not in alias
        alias["id"]=link
        # An observed event establishes cognition's canonical source, not
        # transport settlement. Keep the exact pending outbound body until
        # its original acknowledgement; normal recall already deduplicates.
        if reply is not None:
            text,proposal=_finish_words(db,scope,item["id"],text,proposal,row["position"])
        else:
            _adopt_position(db,scope,item["id"],row["position"])
        db.execute("UPDATE agent_model_runs SET text=?,proposed=? WHERE actor=? AND request_id=?",
                   (text,encode(proposal),actor,row["request_id"]))
    return link if bound else None


def compact(db, reference, event, reply, source, checksum):
    """Run in the transaction which pins a signed answer to its original outbox entry."""
    if (type(event) is not int or type(reply) is not int or not 0 < event <= reply < 2**63
            or reply == event and checksum != digest(dict(event=event, source=source, body=""))
            or not reference or not source or not checksum
            or db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                AND name IN ('arrival_reads','arrival_incoming','arrival_outgoing')""").fetchone()[0] != 3):
        return False
    turn = db.execute("""SELECT r.stamp,p.actor FROM arrival_reads r
        JOIN arrival_incoming i USING(reference,event)
        JOIN arrival_outgoing o USING(reference,event), person p
        WHERE o.reference=? AND o.event=? AND o.reply=? AND o.source=?
          AND o.source=i.started AND o.checksum=?""", (reference, event, reply, source, checksum)).fetchone()
    if not turn:
        return False
    stamp, actor = turn
    from . import agent_app_turn, agent_inference, agent_messages, agent_observation_turn, agent_outcomes
    scope=agent_messages._scope(db)
    # The signed ack binds this original turn. Retire only its explicit
    # continuation receipts, without reopening or reconstructing private reads.
    selected = (*requests(stamp),*agent_outcomes.mail_children(db,actor,stamp))
    # A delayed poll cannot reuse a cleared answer as a new decision. Keep the
    # source and evidence digests, including for older workers reading this DB.
    db.execute("UPDATE arrival_reads SET blocked=1 WHERE reference=? AND event=? AND NOT blocked",
               (reference, event))
    status_only = False
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_app_runs'").fetchone():
        # A delivered status message can close a turn without supplying the
        # requested result. Preserve only that distinction for model selection.
        keys = ["app-" + digest([stamp, step]) for step in agent_app_turn.EFFECTS]
        closed = db.execute("""DELETE FROM arrival_app_runs
            WHERE request IN (SELECT value FROM json_each(?)) RETURNING outcome""", (encode(keys),)).fetchall()
        status_only = any(code not in ("", "on", "off", "ack") for code, in closed)
    rows = db.execute("""SELECT request_id,text,proposed,position FROM agent_model_runs
        WHERE actor=? AND request_id IN (SELECT value FROM json_each(?)) AND scope='private'
          AND state='completed' AND ended IS NOT NULL AND (text!='' OR CASE WHEN json_valid(proposed)
              THEN json_type(proposed,'$.action') IS NOT NULL OR json_type(proposed,'$.lookup') IS NOT NULL
                OR json_type(proposed,'$.local_history') IS NOT NULL ELSE 0 END)""", (actor, encode(selected))).fetchall()
    # Compaction consumes the lookup selectors. Release the exact private
    # context pins here, even if the sender missed the first acknowledgement.
    # The receipt-bound owner decision and its recorded dependencies are
    # still needed for revalidation by memory.commit in the sender/reconciler.
    from . import agent_memory
    if rows and agent_memory._present(db):
        db.execute("""DELETE FROM agent_pending_insights
            WHERE request IN (SELECT value FROM json_each(?))
              AND ((event=0 AND checksum IN ('',?)) OR (event=? AND checksum=''))
              AND request NOT IN (SELECT value FROM agent_pending_insights p, json_each(p.data,'$.related_context')
                  WHERE p.request=? AND p.event=? AND p.checksum=?)""",
                   (encode([row["request_id"] for row in rows]), checksum, event,
                    "mail-choose:" + stamp, event, checksum))
    for request, text, proposed, position in rows:
        proposal = json.loads(proposed) if proposed else None
        if proposal and proposal.get("mail_compacted") is True:
            continue  # The exact original archive can be reconciled again.
        action=agent_inference.operation_proposal(proposal)
        receipt = agent_outcomes.APP_STATUS if status_only and request == "mail-choose:" + stamp else None
        if action and action.get("action") == "use":
            # Match the exact original dispatch, not its actor-local context.
            receipt = encode(dict(operation="action-" + digest([request, action])))
        alias=(proposal or {}).get("own_reply",{})
        canonical=agent_observation_turn.qualify("studio_chat",reply,scope,{}) if scope and scope[1]==reference and reply>event else None
        linked=bool(canonical and alias.get("checksum")==checksum and action and action.get("action")=="answer"
                    and (alias.get("stamp")==digest(text) if text else alias.get("id")==canonical))
        keep=bool((text or linked) and isinstance(proposal,dict) and isinstance(proposal.get("own_context"),dict))
        if keep:
            # Keep the original own source and no executable arguments.
            # A delivered final answer reopens through its canonical signed
            # chat record; other own words remain in their original row.
            saved=json.loads(receipt or "{}")
            saved.update({k:proposal[k] for k in ("own_context","own_retired") if k in proposal})
            saved["mail_compacted"]=True
            if linked:
                saved["own_reply"]=dict(id=canonical,stamp=alias["stamp"])
                text,saved=_finish_words(db,scope,reply,text,saved,position)
            receipt=encode(saved)
        if proposal and ("own_effects" in proposal or "own_requests" in proposal):
            saved=json.loads(receipt or "{}")
            # A private tool result can survive the signed archive even
            # when this step supplied no words of its own.
            saved["mail_compacted"]=True
            saved.update({k:proposal[k] for k in ("own_effects","own_requests") if k in proposal})
            receipt=encode(saved)
        db.execute("UPDATE agent_model_runs SET text=?,proposed=? WHERE actor=? AND request_id=?",
                   (text if keep else "",receipt,actor,request))
    return True
