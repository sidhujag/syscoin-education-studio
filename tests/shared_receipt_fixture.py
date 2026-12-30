"""Explicit shared receipt fixtures, with no hosted writer or model workflow."""
from studio import org_store as store, org_work


def link_update(db,message,work):
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_update_work(
        message BIGINT PRIMARY KEY REFERENCES org_events(id),
        work_id BIGINT NOT NULL REFERENCES org_work(id))""")
    db.execute("INSERT INTO org_chat_update_work VALUES(%s,%s)",(message,work))


def owner_update(db,now,who,context,mail,work_id):
    attachment=org_work.attachment(db,context,mail.get("attach_work",0),work_id)
    sent=store.event(db,now,who["id"],"owner_update",mail["subject"],mail["body"],peer="owner",work_id=attachment)
    if attachment:
        link_update(db,sent,attachment)
    return sent


def direct(db,now,ident):
    db.execute("INSERT INTO org_decision_queue(event_id,queued_at,action) VALUES(%s,%s,'direct')",(ident,now))
