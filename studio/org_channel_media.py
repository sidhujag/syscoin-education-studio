"""Explicit permission to show a channel's visual previews, never the originals.

The channel and attachment readers independently check present access, the
message's audience and any withdrawals. Only explicit preview sharing adds a marker.
"""
from . import org_peer_access, org_store


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_channel_previews(
        event BIGINT PRIMARY KEY REFERENCES org_events(id) ON DELETE CASCADE)""")


def share(db, event):
    db.execute("INSERT INTO org_channel_previews VALUES(%s)", (event,))


def marked(db, ids):
    events = list(ids)
    if not events or not org_peer_access.installed(db, "org_channel_previews"):
        return set()
    return {r[0] for r in db.execute("""SELECT event FROM org_channel_previews
        WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""", (org_store.compact(events),))}
