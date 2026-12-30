"""Explicit historical test data, not a hosted writer or model workflow."""
from studio import org_store as store, org_work, org_review_links, org_projects, org_roster


def link_update(db,message,work):
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_update_work(
        message BIGINT PRIMARY KEY REFERENCES org_events(id),
        work_id BIGINT NOT NULL REFERENCES org_work(id))""")
    db.execute("INSERT INTO org_chat_update_work VALUES(%s,%s)",(message,work))


def owner_update(db,now,who,context,mail,work_id):
    attachment=org_work.attachment(db,context,mail.get("attach_work",0),work_id)
    sent=store.event(db,now,who["id"],"owner_update",mail["subject"],mail["body"],peer="owner",work_id=attachment)
    org_review_links.bind(db,sent,org_review_links.dependencies(db,context,mail,prior=True,attachment=attachment))
    if attachment:
        link_update(db,sent,attachment)
    return sent


def direct(db,now,ident):
    db.execute("INSERT INTO org_decision_queue(event_id,queued_at,action) VALUES(%s,%s,'direct')",(ident,now))


def reviewed(db,now,actor,*,events=(),work=()):
    from tests.historical_session_fixture import seed_completed
    job,note=seed_completed(db,now,actor,"Exact review input.")
    for event in events:
        org_review_links.bind(db,event,{job})
    for key in work:
        event=db.execute("SELECT id FROM org_events WHERE kind='work' AND work_id=%s",(key,)).fetchone()[0]
        org_review_links.bind(db,event,{job})
    return job,note


def withdraw_review(db,now,note):
    from studio import org_knowledge
    org_knowledge.withdraw(db,note,now=now)
