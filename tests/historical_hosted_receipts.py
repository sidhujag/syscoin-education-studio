"""Explicit historical test data, not a hosted writer or model workflow."""
from studio import org_store as store, org_work, org_review_links, org_coordination, org_projects, org_roster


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


def brief(db,now,data):
    # Explicitly seed a prior hosted brief at its original phase. It is
    # exercised only through current historical read/withdrawal checks.
    if data.get("source_id") is not None or data.get("source_version") is not None:
        raise store.Conflict("The archived source is unavailable.")
    coordinator=org_roster.coordinator(db)
    key=org_projects.apply(db,store.member(db,coordinator),now,
        dict(action="create",id=0,title=data["title"],body=data["body"],status="proposed",lead_id=""))
    db.execute("INSERT INTO org_briefs_workflow(project_id,track,phase) VALUES(%s,%s,'plan')",(key,data["track"]))
    org_coordination._notify(db,now,key,"owner",coordinator,"Choose the first lead for this Studio brief.")
    return dict(project_id=key)
