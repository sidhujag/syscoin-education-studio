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
    from . import agent_app_turn, agent_inference, agent_outcomes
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
    rows = db.execute("""SELECT request_id,text,proposed FROM agent_model_runs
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
                   (encode([request for request, _, _ in rows]), checksum, event,
                    "mail-choose:" + stamp, event, checksum))
    for request, text, proposed in rows:
        proposal = json.loads(proposed) if proposed else None
        if proposal and proposal.get("mail_compacted") is True:
            continue  # The exact original archive can be reconciled again.
        action=agent_inference.operation_proposal(proposal)
        receipt = agent_outcomes.APP_STATUS if status_only and request == "mail-choose:" + stamp else None
        if action and action.get("action") == "use":
            # Match the exact original dispatch, not its actor-local context.
            receipt = encode(dict(operation="action-" + digest([request, action])))
        keep=bool(text and isinstance(proposal,dict) and isinstance(proposal.get("own_context"),dict)
                  and action.get("action")!="answer")
        if keep:
            # The signed outgoing answer has its canonical chat record. The
            # agent's earlier undelivered words are a different experience.
            # Keep their original source pin and no executable arguments.
            saved=json.loads(receipt or "{}")
            saved.update({k:proposal[k] for k in ("own_context","own_retired") if k in proposal})
            saved["mail_compacted"]=True
            receipt=encode(saved)
        db.execute("UPDATE agent_model_runs SET text=?,proposed=? WHERE actor=? AND request_id=?",
                   (text if keep else "",receipt,actor,request))
    return True
