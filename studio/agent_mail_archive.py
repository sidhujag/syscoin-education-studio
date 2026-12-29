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


def memory_requests(db, actor, stamp, evidence):
    """Validate the original lookup chain and identify its exact next receipt."""
    if not isinstance(evidence,str) or not evidence.startswith("local1|"):
        return ()
    from . import agent_mail_context
    try:
        related = tuple(request for request, _, _ in agent_mail_context._memory_receipts(db,actor,stamp,evidence))
    except (TypeError,AttributeError,RecursionError):
        raise ValueError("Check the original memory lookup receipt.") from None
    return (*related,agent_mail_context._memory_request(stamp,evidence))


def pending_link(raw):
    """An authenticated portable backup keeps linkage, not delivery authority."""
    try:
        value = json.loads(raw or "null")
        if (not isinstance(value,dict) or set(value)!={"mail_pending","original"}
                or encode(value)!=raw or not isinstance(value["mail_pending"],str)
                or len(value["mail_pending"])!=64 or any(c not in "0123456789abcdef" for c in value["mail_pending"])):
            return
        original = value["original"]
        if original is not None and (not isinstance(original,str) or not isinstance(json.loads(original),dict)):
            return
        return value["mail_pending"],original
    except (ValueError,TypeError,RecursionError):
        return


def compact(db, reference, event, reply, source, checksum):
    """Run in the transaction which pins a signed answer to its original outbox entry."""
    if (type(event) is not int or type(reply) is not int or not 0 < event < reply < 2**63
            or not reference or not source or not checksum
            or db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                AND name IN ('arrival_reads','arrival_incoming','arrival_outgoing')""").fetchone()[0] != 3):
        return False
    turn = db.execute("""SELECT r.stamp,p.actor,r.evidence FROM arrival_reads r
        JOIN arrival_incoming i USING(reference,event)
        JOIN arrival_outgoing o USING(reference,event), person p
        WHERE o.reference=? AND o.event=? AND o.reply=? AND o.source=?
          AND o.source=i.started AND o.checksum=?""", (reference, event, reply, source, checksum)).fetchone()
    if not turn:
        return False
    stamp, actor, evidence = turn
    selected = requests(stamp)
    # Include only this delivered turn's complete original lookup chain
    # and the final answer derived from its last page. Never reopen data.
    try:
        related = memory_requests(db,actor,stamp,evidence)
    except ValueError:
        related = ()  # An old compacted or incomplete chain cannot prove other receipts.
    selected += related
    # A delayed poll cannot reuse a cleared answer as a new decision. Keep the
    # source and evidence digests, including for older workers reading this DB.
    db.execute("UPDATE arrival_reads SET blocked=1 WHERE reference=? AND event=? AND NOT blocked",
               (reference, event))
    from . import agent_app_turn, agent_outcomes
    status_only = False
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_app_runs'").fetchone():
        # A delivered status message can close a turn without supplying the
        # requested result. Preserve only that distinction for model selection.
        keys = ["app-" + digest([stamp, step]) for step in agent_app_turn.EFFECTS]
        closed = db.execute("""DELETE FROM arrival_app_runs
            WHERE request IN (SELECT value FROM json_each(?)) RETURNING outcome""", (encode(keys),)).fetchall()
        status_only = any(code not in ("", "on", "off", "ack") for code, in closed)
    rows = db.execute("""SELECT request_id,proposed FROM agent_model_runs
        WHERE actor=? AND request_id IN (SELECT value FROM json_each(?)) AND scope='private'
          AND state='completed' AND ended IS NOT NULL AND text!=''""", (actor, encode(selected))).fetchall()
    for request, proposed in rows:
        proposal = json.loads(proposed) if proposed else None
        receipt = agent_outcomes.APP_STATUS if status_only and request == "mail-choose:" + stamp else None
        if request.startswith("mail-memory:") and request in related:
            # Keep only the exact turn linkage for portable outcome accounting;
            # no local selector, page pin, arguments or answer text survives.
            receipt = encode(dict(mail_turn=stamp))
        elif proposal and proposal.get("action") == "use":
            # Mirror agent_resource_turn.advance. The job can still be inspected
            # using this operation, without keeping its arguments or purpose.
            receipt = encode(dict(operation="action-" + digest([request, proposal])))
        db.execute("UPDATE agent_model_runs SET text='',proposed=? WHERE actor=? AND request_id=?",
                   (receipt, actor, request))
    return True
