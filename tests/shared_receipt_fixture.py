"""Explicit shared receipt fixtures, with no hosted writer or model workflow."""


def direct(db,now,ident):
    db.execute("INSERT INTO org_decision_queue(event_id,queued_at,action) VALUES(%s,%s,'direct')",(ident,now))
