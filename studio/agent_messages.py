"""Signed mail. Store delivery pointers only, with no inference or automatic reply."""
from . import agent_arrival


def poll(agent, transport, *, groups_after=None, media_previews=None):
    """Save only the pointers needed to answer this signed delivery after restart."""
    data = {} if groups_after is None else {"groups_after": groups_after}
    if media_previews is not None:
        data["media_previews"] = media_previews
    reply = agent_arrival.call(agent, "poll", data, transport)
    if groups_after is not None and any(item["kind"] != "group" for item in reply["result"]["messages"]):
        raise ValueError("Expected only addressed group posts.")
    with agent.store(write=True) as db:
        link = agent_arrival._link(db)
        if (link["id"], link["member"]) != (reply["id"], reply["member"]):
            raise ValueError("The placement changed. Check current messages.")
        _remember(db, link["reference"], reply["result"]["messages"])
    return reply


def _remember(db, reference, messages):
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_incoming(
        reference TEXT, event INTEGER, source TEXT NOT NULL, started TEXT,
        PRIMARY KEY(reference,event))""")
    db.executemany("""INSERT INTO arrival_incoming(reference,event,source) VALUES(?,?,?)
        ON CONFLICT(reference,event) DO UPDATE SET source=excluded.source""",
        ((reference, item["id"], item["source"]) for item in messages))


def deliver(agent, event, body, transport):
    """Reply to exactly one offered event, or mark a private answer read with ''."""
    with agent.store() as db:
        row = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone():
            row = db.execute("""SELECT source,workspace,reference FROM arrival_incoming
                JOIN arrival_link USING(reference) WHERE event=?""", (event,)).fetchone()
        if not row:
            raise ValueError("Check current messages before replying.")
    data = dict(event=event, body=body, source=row["source"])
    return agent_arrival.call(agent, "deliver", data, agent_arrival._bound(transport, row))


def post(agent, to, body, transport, *, operation, subject="", needs_reply=False):
    """Start a private contact. Reuse operation on every retry of that message."""
    data = dict(to=to, body=body, operation=operation, subject=subject, needs_reply=needs_reply)
    return agent_arrival.call(agent, "post", data, transport)
