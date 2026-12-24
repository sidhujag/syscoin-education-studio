"""Seed only preexisting authorized Meet history for old-record read/withdraw tests.

New external Meet calls never use this path. No production history, provider
call, schema migration or implicit Studio message is created by a live relay.
"""
from studio import org_spoken, org_store


def seed(service, ticket, lines, *, now, cursors=None):
    with org_store.database(service.swarm.db_path,write=True) as db:
        call=db.execute("SELECT * FROM org_calls WHERE ticket=?",(ticket,)).fetchone()
        assert call and call["channel"]=="Meet"
        org_spoken.install(db)
        who=org_store.member(db,call["actor"])
        return org_spoken.write(db,call,who,lines,now,cursors=cursors)
