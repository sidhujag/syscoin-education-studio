"""Seed only preexisting authorized call history for old-record read/withdraw tests.

New private and external Meet calls never use this path. No production history, provider
call, schema migration or implicit Studio message is created by a live relay.
"""
from studio import org_spoken, org_store


def seed(service, ticket, lines, *, now, cursors=None):
    return _seed(service,ticket,lines,now=now,cursors=cursors,channel="Meet")


def seed_private(service,ticket,lines,*,now):
    """Explicit synthetic prior private-call rows; not current ingress."""
    return _seed(service,ticket,lines,now=now,channel="Studio call")


def _seed(service,ticket,lines,*,now,channel,cursors=None):
    with org_store.database(service.swarm.db_path,write=True) as db:
        call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(ticket,)).fetchone()
        assert call and call["channel"]==channel
        org_spoken.install(db)
        who=org_store.member(db,call["actor"])
        return org_spoken.write(db,call,who,lines,now,cursors=cursors)
