"""Compact a plain automatic reply only after its signed Studio receipt."""
import json

from . import agent_store


def compact(db, reference, event, reply, source, checksum):
    """The caller verified the delivery and owns this personal transaction.

    Completion alone is not delivery. A failed send, changed audience or
    operator-held draft still needs its original inputs and answer to recover.
    """
    from .agent_arrival_mail import _operation
    if (type(event) is not int or type(reply) is not int or not 0 < event < reply
            or not source or not reference or db.execute("""SELECT count(*) FROM sqlite_master
                WHERE type='table' AND name IN ('arrival_incoming','arrival_outgoing','goal_operations')
                """).fetchone()[0] != 3):
        return False
    row = db.execute("""SELECT g.id,g.result,c.step,c.receipt,m.objective,m.usage_ref
        FROM goal_operations op JOIN goals g ON g.id=op.goal
        JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1 AND c.phase='answer'
        JOIN agent_model_runs m ON m.usage_ref=json_extract(c.receipt,'$.usage_ref')
        JOIN person p ON p.actor=m.actor
        WHERE op.operation=? AND g.state='completed' AND g.phase='done' AND g.result!=''
          AND g.context='private' AND g.memories='[]' AND g.tool=''
          AND m.kind='ordinary' AND m.state='completed' AND m.text=g.result
          AND m.proposed IS NULL AND json_extract(c.value,'$')=g.result
          AND EXISTS (SELECT 1 FROM arrival_incoming i JOIN arrival_outgoing o USING(reference,event)
                      WHERE o.reference=? AND o.event=? AND o.reply=?
                        AND o.source=? AND i.started=o.source AND o.checksum=?)
          AND NOT EXISTS (SELECT 1 FROM selected WHERE ref=g.id AND kind IN ('result','publication'))""",
        (_operation(reference, event), reference, event, reply, source, checksum)).fetchone()
    if not row or agent_store.digest(dict(event=event, body=row["result"], source=source)) != checksum:
        return False

    # Keep the original charge association even across a private export/restore.
    # Never substitute the pointer for an answer which a worker might send.
    receipt = json.loads(row["receipt"])
    receipt["mail"] = dict(event=event, reply=reply, objective=row["objective"])
    db.execute("UPDATE goals SET objective=?,brief='',result='' WHERE id=?",
               (f"Studio message #{event}, reply #{reply}", row["id"]))
    db.execute("UPDATE checkpoints SET value=?,receipt=? WHERE goal=? AND step=?",
               (agent_store.encode(""), agent_store.encode(receipt), row["id"], row["step"]))
    db.execute("UPDATE agent_model_runs SET text='' WHERE usage_ref=?", (row["usage_ref"],))
    return True
