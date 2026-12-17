"""Return only the saved registration outcome to its exact private request.

A binding is a one-shot notification, never a mailbox request or a grant.
Recheck the reporting path and use the account ledger for status.
"""
import re

from . import org_chat, org_mailbox, org_replies, org_store as store


def _ids(context):
    return org_replies.questions(context)+list(org_mailbox._checks(context))


def offer(context,schema):
    ids=_ids(context)
    if not ids:
        return ""
    schema["properties"]["signup_question"]={"type":"integer","enum":[0,*ids]}
    return (" Set signup_question to the exact owner message or colleague check requesting this "
            "registration. Use 0 for an independent action or no signup. Studio returns the status "
            "privately. Put independent answers to other questions in other_answer.")


def source(context,result):
    if "signup_question" in result:
        return result["signup_question"]
    # Old packets did not have a selector. Never infer from timing when two
    # requests were present or attach an independent signup to unrelated work.
    ids=_ids(context)
    for msg in (*context.get("messages",()),*context.get("open_checks",())):
        if ids==[msg.get("id")] and re.search(r"\b(?:sign[ -]?up|registration|register|agentmail)\b",
                                         msg.get("body",""),re.I):
            return ids[0]
    return 0


def pending(db):
    """The committed provider operation owns just these private checks."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_signup_returns'").fetchone():
        return {row[0] for row in db.execute("""SELECT value FROM org_signup_returns,
                json_each(checks) WHERE notice IS NULL""")}
    return set()


def bind(db,now,target,requester,context,result):
    key=source(context,result)
    if type(key)!=int or key not in [0,*_ids(context)]:
        return False
    if not key:
        return True
    checks=set()
    if key in org_replies.questions(context):
        reporter,question,voice,check=requester,key,None,None
    else:
        origin=org_mailbox._origin(db,now,key,target,requester,checks=checks)
        if not origin or origin["report"] or origin["answer"]:
            return False
        reporter,question,voice,check=origin["actor"],origin["question"],origin["voice"],key
    db.execute("""CREATE TABLE IF NOT EXISTS org_signup_returns(
        actor TEXT PRIMARY KEY, reporter TEXT NOT NULL, question INTEGER,
        voice INTEGER, handoff INTEGER, checks TEXT NOT NULL, notice INTEGER)""")
    db.execute("INSERT INTO org_signup_returns VALUES(?,?,?,?,?,?,NULL)",
               (target,reporter,question,voice,check,store.compact(sorted(checks))))
    return True


_STATUS={
    "receive_only":"needs private human verification in Resources. This inbox is not active.",
    "verified":"is verified and linked.",
    "revoked":"was withdrawn before dispatch.",
    "expired":"expired before dispatch.",
    "refused":"was refused. No inbox was linked.",
    "unknown":"has an unconfirmed outcome. Check Resources before taking any further action.",
    "held":"is on hold. Review the account in Resources.",
}


def receipt(db,now,row,current_identity):
    """Commit a single human checkpoint and one final status with the ledger.

    Close delegated checks directly. Pair updates contain no address and
    never wake a worker to repeat the request or relay a second answer.
    """
    state=row["status"]
    if state not in _STATUS or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_signup_returns'").fetchone():
        return
    target=row["actor"]
    route=db.execute("""SELECT reporter,question,voice,handoff,checks,notice FROM org_signup_returns
                        WHERE actor=?""",(target,)).fetchone()
    if not route or (state=="receive_only" and route["notice"]):
        return
    db.execute("DELETE FROM org_signup_returns WHERE actor=?",(target,))
    actor,question,voice,source,bound,prior=route
    if not current_identity or org_chat._held(db,now,[i for i in (question,prior) if i]):
        return
    if question and not db.execute("""SELECT 1 FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
            WHERE e.id=? AND e.member_id='owner' AND e.peer_id=? AND e.kind IN ('message','decision')
            AND e.body!='' AND l.thread=?""",(question,actor,"dm:"+actor)).fetchone():
        return
    checks=set()
    if source:
        origin=org_mailbox._origin(db,now,source,target,row["requester"],checks=checks)
        if (not origin or origin["actor"]!=actor or origin["question"]!=question
                or origin["voice"]!=voice or store.compact(sorted(checks))!=bound
                or (prior and origin["report"]!=prior)):
            return
    text=store.member(db,target)["name"]+"’s AgentMail registration "+_STATUS[state]
    summary=text
    if state=="verified" and question:
        from . import cloud_calendar
        if address:=cloud_calendar.contacts(db).get(target):
            text+=" Its address is "+address+"."
    report=store.event(db,now,actor,"owner","Registration update",text,reply_to=question)
    if question:
        org_chat.answer(db,actor,report,[{"id":question,"body":text}])
    if voice:
        db.execute("""UPDATE org_voice_tools SET result=json_set(result,'$.report',?)
            WHERE call IN (SELECT id FROM org_calls WHERE actor=? AND channel='Studio call')
            AND json_extract(result,'$.work')=1 AND json_extract(result,'$.note')=?""",
            (report,actor,voice))
    for event in sorted(checks,reverse=True):
        sender,recipient=db.execute("SELECT peer_id,member_id FROM org_events WHERE id=?",(event,)).fetchone()
        answer=store.event(db,now,sender,"handoff","Registration update",summary,peer=recipient,reply_to=event)
        db.execute("UPDATE org_chat_routes SET answer=?,report=? WHERE event=? AND member=?",
                   (answer,report,event,sender))
    if state=="receive_only":
        db.execute("INSERT INTO org_signup_returns VALUES(?,?,?,?,?,?,?)",
                   (target,actor,question,voice,source,bound,report))
