"""One verified invite address per agent, with requests delegated down the reporting tree."""
from . import org_chat, org_inboxes as inbox, org_replies, org_roster, org_store as store


# Persist different waiting states so a removed grant supersedes a transient retry.
PAUSED = 2


def _private_topic(context):
    questions=set(org_replies.questions(context))
    topics=[m["body"] for m in context.get("messages",()) if m.get("id") in questions]
    topics.extend(m.get("body","") for m in context.get("owner_followups",()))
    voice=context.get("voice_request") or context.get("voice_followup")
    if voice and voice.get("source")=="Studio call":
        topics.append(voice.get("request",""))
    return " ".join(topics)


def offer(db,who,context,schema):
    if context.get("reading_project") or "huddle" in context:
        return ""
    if not inbox.provisioning(db,who["id"]):
        # A scoped grant may be consumed, but the owner can still ask for
        # a verified address. This lookup does not grant creation authority.
        topic=_private_topic(context)
        if topic and ("address" in topic.casefold() or inbox._ACCOUNT.search(topic)) and (
                inbox.provisioning(db) or db.execute(
                    "SELECT 1 FROM org_accounts WHERE channel='email' LIMIT 1").fetchone()):
            schema["properties"]["inbox_for"]={"type":"string"}
            return ("\nNo new inboxes are available to your team. For this private request use inbox_for "
                    "to check the named person or 'self'. Studio verifies scope before returning an address.")
        return "\nNew inbox creation is off. Use your verified address if linked. Do not promise a new one."
    manager=who["rank"]!="staff"
    if not manager and not inbox.options(db,who["id"]):
        return "\nNo inbox connection is available for you to create an address."
    schema["properties"]["inbox_for"]={"type":"string"}
    return ("\nUse inbox_for to request one verified inbox when needed, including when asked to make one "
            "and report back. Use 'self'"+(" or the exact name or ID of someone reporting to you at any level" if manager else "")+
            ". Otherwise use ''. Check existing addresses first. Studio handles setup on a connected account, "
            "confirms the result in private and never registers a new provider account. Don't poll colleagues or claim success in advance.")


def _target(db,actor,label):
    if label=="self":
        return store.member(db,actor)
    key=org_roster._name_key(label)
    matches=[r for r in db.execute("SELECT id,name FROM org_members WHERE active")
             if r["id"]==label or org_roster._name_key(r["name"])==key]
    if len(matches)!=1:
        return None
    try:
        path=org_roster._lineage(db,matches[0]["id"])
    except ValueError:
        return None
    if any(person["id"]==actor for person in path):
        return matches[0]


def _destination(context):
    """Follow the original private request across a delegation, never the colleague's reply."""
    voice=context.get("voice_request") or context.get("voice_followup")
    if context.get("group_request") or (voice and voice["source"]!="Studio call"):
        return False,None
    questions=set(org_replies.questions(context))
    questions.update(row["id"] for row in context.get("owner_followups",()))
    return bool(voice or questions),next(iter(questions)) if len(questions)==1 and not voice else None


def _receipts(db,*,create=False):
    """Keep outstanding chat requests usable when voice support is added."""
    fields={row[1] for row in db.execute("PRAGMA table_info(org_inbox_receipts)")}
    if not fields:
        if not create:
            return False
        db.execute("""CREATE TABLE org_inbox_receipts(
            member_id TEXT NOT NULL, requester TEXT NOT NULL, question INTEGER, waiting INTEGER DEFAULT 0,
            voice_notes TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY(member_id,requester))""")
    elif "voice_notes" not in fields:
        db.execute("ALTER TABLE org_inbox_receipts ADD COLUMN voice_notes TEXT NOT NULL DEFAULT '[]'")
    return True


def _remember_handoff(db,actor,context,ident):
    # Record the structured action on one actual incoming check. Do not
    # infer an origin from timing, names in a reply or a pending provider.
    if context.get("group_request") or context.get("voice_request") or context.get("voice_followup"):
        return
    checks=[m["id"] for m in context.get("messages",()) if m.get("kind")=="handoff"
            and not m.get("held_event") and inbox._ACCOUNT.search(m.get("body") or "")]
    if len(checks)!=1 or not org_replies._installed(db):
        return
    event=checks[0]
    if db.execute("""SELECT 1 FROM org_chat_routes r LEFT JOIN org_events q ON q.id=r.question
                WHERE r.member=? AND r.event=? AND r.answer IS NULL AND r.room IS NULL
                AND (r.voice IS NOT NULL OR (q.member_id='owner' AND q.kind='message'))""",
                  (actor,event)).fetchone():
        db.execute("""CREATE TABLE IF NOT EXISTS org_mail_handoffs(
            event INTEGER PRIMARY KEY REFERENCES org_events(id), target TEXT NOT NULL REFERENCES org_members(id))""")
        db.execute("INSERT OR IGNORE INTO org_mail_handoffs VALUES(?,?)",(event,ident))


def _returned(db,actor,context):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_mail_handoffs'").fetchone():
        return
    rows=context.get("owner_followups",())
    if context.get("voice_followup"):
        rows=[context.get("team_result") or {}]
    if len(rows)!=1:
        return
    row=rows[0]
    linked=db.execute("""SELECT h.target FROM org_mail_handoffs h JOIN org_chat_routes r USING(event)
       JOIN org_events e ON e.id=r.event WHERE e.member_id=? AND r.event=? AND r.answer=?
       AND r.room IS NULL AND r.report IS NULL""",(actor,row.get("event"),row.get("answer"))).fetchone()
    return linked[0] if linked else None


def request(db,actor,now,context,result):
    """Resolve the current reporting chain at commit. Reuse the normal worker and its stable request."""
    label=result.get("inbox_for","").strip()
    private,question=_destination(context)
    linked_question=result.get("inbox_question")
    if (label and private and type(linked_question)==int and not question and not context.get("voice_request")
            and not context.get("voice_followup") and linked_question in org_replies.questions(context)):
        question=linked_question
    follow=False
    if not label and private:
        label=_returned(db,actor,context)
        follow=bool(label)
        # email_plan also authorizes self-setup. Bind it only after the
        # exact choice was accepted in this turn for an inbox question.
        topic=_private_topic(context)
        if (not label and context.get("email_setup") and (question or context.get("voice_request"))
                and inbox._ACCOUNT.search(topic) and not inbox._inventory_query(topic)
                and not inbox._PRODUCT.search(topic) and not inbox._requested_people(db,topic)-{actor}
                and (slot:=inbox.options(db,actor).get(result.get("email_plan")))
                and db.execute("SELECT 1 FROM org_enrollment WHERE member_id=? AND plan=? AND decided_at=?",
                               (actor,slot,now)).fetchone()):
            label="self"
    if not label:
        return
    target=_target(db,actor,label)
    if not target:
        return "I couldn’t identify one current member on my team. No inbox was requested."
    ident=target["id"]
    mine=ident==actor
    subject="My" if mine else target["name"]+"’s"
    linked=db.execute("SELECT 1 FROM org_accounts WHERE member_id=? AND channel='email'",(ident,)).fetchone()
    if linked:
        from . import cloud_calendar
        address=cloud_calendar.contacts(db).get(ident)
        if not address:
            return subject+" existing inbox needs verification. I didn’t request a duplicate."
        if private:
            return subject+" verified address is "+address+"."
        return subject+" inbox is already linked."
    available=inbox.options(db,ident)
    if not available:
        return "I need an inbox connection enabled for "+("me" if mine else target["name"])+". No new inbox was requested."
    previous=db.execute("""SELECT provider FROM org_mail_requests WHERE member_id=?
              UNION ALL SELECT lower(plan) FROM org_enrollment WHERE member_id=? LIMIT 1""",(ident,ident)).fetchone()
    if previous and previous[0] in available.values():
        slot=previous[0]
    elif follow:
        return subject+" earlier inbox request could not be verified. I didn’t start another."
    elif db.execute("SELECT 1 FROM org_mail_requests WHERE member_id=?",(ident,)).fetchone():
        return subject+" earlier inbox request needs verification on its original connection. I didn’t start another."
    else:
        slot=min(available.values(),key=lambda s:(":" not in s,s))
        db.execute("""INSERT INTO org_enrollment(member_id,issued_at,plan,decided_at) VALUES(?,?,?,?)
                     ON CONFLICT(member_id) DO UPDATE SET plan=excluded.plan,decided_at=excluded.decided_at""",
                   (ident,now,slot,now))
    if not private:
        _remember_handoff(db,actor,context,ident)
    if private:
        _receipts(db,create=True)
        db.execute("""INSERT INTO org_inbox_receipts(member_id,requester,question) VALUES(?,?,?)
            ON CONFLICT(member_id,requester) DO UPDATE SET question=coalesce(excluded.question,question)""",
            (ident,actor,question))
        voice=context.get("voice_request") or context.get("voice_followup")
        if voice and voice.get("note"):
            db.execute("""UPDATE org_inbox_receipts SET voice_notes=json_insert(voice_notes,'$[#]',?)
                          WHERE member_id=? AND requester=?""",(voice["note"],ident,actor))
    paused=db.execute("SELECT retry_at>? FROM org_mail_pool WHERE provider=?",(now,slot)).fetchone()[0]
    return subject+(" inbox request is waiting for the provider." if paused else
                    " inbox request is queued for verification.")+(" I’ll follow up here." if private else "")


def retired(db,ident,now):
    if _receipts(db):
        db.execute("DELETE FROM org_inbox_receipts WHERE requester=?",(ident,))
        receipt(db,ident,now)


def receipt(db,ident,now,*,address=None,problem=None,waiting=False):
    """Only an explicit private request gets a follow-up. Commit it with the provider result."""
    if not _receipts(db):
        return
    for row in list(db.execute("SELECT * FROM org_inbox_receipts WHERE member_id=?",(ident,))):
        actor=row["requester"]
        if (waiting and row["waiting"]==waiting) or not db.execute(
                "SELECT 1 FROM org_members WHERE id=? AND active",(actor,)).fetchone():
            continue
        target=_target(db,actor,ident)
        if not target and not db.execute("SELECT active FROM org_members WHERE id=? AND active",(ident,)).fetchone():
            text="That member left the team. I can’t verify a new inbox for them."
        elif not target:
            text="The reporting line changed. Check with the current manager about that inbox."
        elif problem:
            text=problem
        else:
            subject="My" if actor==ident else target["name"]+"’s"
            text=subject+" verified email address is "+address+"."
        report=store.event(db,now,actor,"owner","Inbox update",text,reply_to=row["question"])
        if row["voice_notes"]!="[]":
            # The original request can outlive the private call. Keep status
            # synchronized after acknowledgment, handoff and redial.
            db.execute("""UPDATE org_voice_tools SET result=json_set(result,'$.report',?)
                WHERE call IN (SELECT id FROM org_calls WHERE actor=? AND channel='Studio call')
                AND json_extract(result,'$.work')=1
                AND json_extract(result,'$.note') IN (SELECT value FROM json_each(?))""",
                (report,actor,row["voice_notes"]))
        if row["question"]:
            org_chat.answer(db,actor,report,[{"id":row["question"],"body":text}])
    if waiting:
        db.execute("UPDATE org_inbox_receipts SET waiting=? WHERE member_id=?",(int(waiting),ident))
    else:
        db.execute("DELETE FROM org_inbox_receipts WHERE member_id=?",(ident,))
