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


def _checks(context):
    """Only delivered messages or current, explicit open checks can be selected."""
    if any(context.get(k) for k in ("group_request","voice_request","voice_followup","owner_followups","team_result")):
        return {}
    checks={m["id"]:m["sender"] for m in context.get("messages",())
            if m.get("kind")=="handoff" and m.get("body") and not m.get("held_event")}
    checks.update((m["id"],m["sender"]) for m in context.get("open_checks",()))
    return checks


def offer(db,who,context,schema):
    guidance=_offer(db,who,context,schema)
    if "inbox_for" in schema["properties"] and not context.get("group_request"):
        ids=org_replies.questions(context)+list(_checks(context))
        if ids:
            schema["properties"]["inbox_question"]={"type":"integer","enum":[0,*ids]}
            guidance+=("\nSet inbox_question to the ID of the owner message or colleague's check requesting "
                       "that inbox, including self-setup through email_plan. Use 0 for independent setup or no "
                       "request. Put answers to other owner questions in other_answer.")
    return guidance


def _offer(db,who,context,schema):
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
        return "\nSetup on connected inbox providers is off. Use your verified address if linked. Do not promise a new one."
    manager=who["rank"]!="staff"
    if not manager and not inbox.options(db,who["id"]):
        return "\nNo inbox connection is available for you to create an address."
    schema["properties"]["inbox_for"]={"type":"string"}
    return ("\nUse inbox_for to request one verified inbox when needed, including when asked to make one "
            "and report back. Use 'self'"+(" or the exact name or ID of someone reporting to you at any level" if manager else "")+
            ". Otherwise use ''. Check existing addresses first. Studio handles setup on a connected account, "
            "confirms the result in private. Only a separate signup_offer permits a new account. "
            "Don't poll colleagues or claim success in advance.")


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
            voice_notes TEXT NOT NULL DEFAULT '[]', handoff INTEGER,
            PRIMARY KEY(member_id,requester))""")
    else:
        if "voice_notes" not in fields:
            db.execute("ALTER TABLE org_inbox_receipts ADD COLUMN voice_notes TEXT NOT NULL DEFAULT '[]'")
        if "handoff" not in fields:
            db.execute("ALTER TABLE org_inbox_receipts ADD COLUMN handoff INTEGER")
    return True


def _answering(context,result):
    checks=_checks(context)
    chosen=result.get("inbox_question")
    if chosen is not None:
        return chosen if chosen in checks else None
    # Compatibility with older replies without a selection. Even a single
    # answered check can be unrelated to an independent setup this turn.
    answered={key for key,sender in checks.items() for mail in result.get("messages",())
              if mail.get("to")==sender and mail.get("body","").strip()
              and key in mail.get("answering",[key])}
    if answered:
        answered={m["id"] for key in ("messages","open_checks") for m in context.get(key,())
                  if m["id"] in answered and inbox._ACCOUNT.search(m.get("body") or "")}
    return next(iter(answered)) if len(answered)==1 else None


def _origin(db,now,source,ident,member=None,*,checks=None):
    """Walk back through the exact checks. Never cross a group or a shared call."""
    if not org_replies._installed(db):
        return
    try:
        path={p["id"] for p in org_roster._lineage(db,ident)}
    except ValueError:
        return
    event=source
    while event:
        row=db.execute("""SELECT r.*,e.member_id AS actor,q.kind,q.member_id AS sender,q.peer_id
            FROM org_chat_routes r JOIN org_events e ON e.id=r.event AND e.peer_id=r.member
            JOIN org_chat_log l ON l.event_id=e.id AND l.thread LIKE 'pair:%'
            LEFT JOIN org_events q ON q.id=r.question
            WHERE e.kind='handoff' AND r.event=? AND r.room IS NULL""",(event,)).fetchone()
        if (not row or member and row["member"]!=member or
                row["member"] not in path or row["actor"] not in path
                or org_chat._held(db,now,[event,row["question"],row["answer"],row["report"]])):
            return
        if checks is not None:
            checks.add(event)
        if row["voice"]:
            from . import org_lineage, org_spoken
            if (org_spoken.installed(db) and not org_lineage.Inputs().filter(db,now,"note",[row["voice"]])
                    and db.execute("""SELECT 1 FROM org_voice_tools t JOIN org_calls c ON c.id=t.call
                       JOIN org_notes n ON n.id=json_extract(t.result,'$.note') AND n.member_id=c.actor
                       WHERE c.actor=? AND c.channel='Studio call' AND n.id=? AND json_extract(t.result,'$.work')=1
                       AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL""",
                       (row["actor"],row["voice"])).fetchone()):
                return row
            return
        if row["peer_id"]!=row["actor"] or not row["question"] or row["question"]>=event:
            return
        if row["kind"] in ("message","decision") and row["sender"]=="owner":
            if db.execute("SELECT 1 FROM org_chat_log WHERE event_id=? AND thread=?",
                          (row["question"],"dm:"+row["actor"])).fetchone():
                return row
            return
        event,member=row["question"],row["actor"]


def status_target(db,now,context,result,check,recipient):
    """Resolve a private status answer without granting or provisioning anything."""
    actor=context["you"]["id"]
    if context.get("group_request") or not org_replies._installed(db):
        return
    question=db.execute("""SELECT e.body FROM org_chat_routes r JOIN org_events e ON e.id=r.event
        WHERE r.event=? AND r.member=? AND e.member_id=? AND r.room IS NULL AND r.answer IS NULL""",
        (check,actor,recipient)).fetchone()
    if not question:
        return
    root=_origin(db,now,check,actor,actor)
    if not root:
        return
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_mail_handoffs'").fetchone():
        hand=db.execute("SELECT * FROM org_mail_handoffs WHERE event=?",(root["event"],)).fetchone()
        if hand:
            # A manager can be several levels above the provisioning member.
            # Re-walk the recorded source, excluding sibling checks and stale branches.
            chain=set()
            source=dict(hand).get("source") or hand["event"]
            origin=_origin(db,now,source,hand["target"],checks=chain)
            if origin and origin["event"]==root["event"] and check in chain:
                return hand["target"]
            return
    if check not in _checks(context):
        return
    label=result.get("inbox_for","").strip()
    if not label and context.get("email_setup") and result.get("email_plan") in inbox.options(db,actor):
        label="self"
    if label and check==_answering(context,result):
        target=_target(db,actor,label)
        return target and target["id"]
    if label or "inbox_question" in result or inbox.provisioning(db,actor):
        return
    # Once the last grant is used a colleague may have no setup selector.
    # Allow only a lookup of a single verified report named in that exact check.
    query=question["body"]
    if inbox._ACCOUNT.search(query) and not inbox._PRODUCT.search(query) and not inbox._team(query):
        from . import cloud_calendar
        people=inbox._status_people(db,query)
        if len(people)==1:
            ident=people.pop()
            if ident in cloud_calendar.contacts(db) and _target(db,actor,ident):
                return ident


def _listen(db,ident,actor,question,note=None,source=None):
    _receipts(db,create=True)
    db.execute("""INSERT INTO org_inbox_receipts(member_id,requester,question,handoff) VALUES(?,?,?,?)
        ON CONFLICT(member_id,requester) DO UPDATE SET question=coalesce(excluded.question,question),
        handoff=excluded.handoff""",(ident,actor,question,source))
    if note:
        db.execute("""UPDATE org_inbox_receipts SET voice_notes=json_insert(voice_notes,'$[#]',?)
                      WHERE member_id=? AND requester=? AND ? NOT IN (SELECT value FROM json_each(voice_notes))""",
                   (note,ident,actor,note))


def _remember_handoff(db,actor,now,source,ident,*,pending=True):
    row=_origin(db,now,source,ident,actor)
    if not row or row["report"]:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_mail_handoffs(
        event INTEGER PRIMARY KEY REFERENCES org_events(id), target TEXT NOT NULL REFERENCES org_members(id),
        source INTEGER REFERENCES org_events(id))""")
    if not any(col[1]=="source" for col in db.execute("PRAGMA table_info(org_mail_handoffs)")):
        db.execute("ALTER TABLE org_mail_handoffs ADD COLUMN source INTEGER")
    db.execute("INSERT OR IGNORE INTO org_mail_handoffs(event,target,source) VALUES(?,?,?)",
               (row["event"],ident,source))
    if pending:
        _listen(db,ident,row["actor"],row["question"],row["voice"],source)


def _earlier_confirmation(db,origin,target):
    """Recognize the exact private receipt sent before delivery IDs were saved."""
    if origin["voice"]:
        # The original private call stores its own report ID even after hang-up.
        prior=db.execute("""SELECT e.id,e.body FROM org_voice_tools t JOIN org_calls c ON c.id=t.call
            JOIN org_events e ON e.id=json_extract(t.result,'$.report') AND e.member_id=c.actor
            WHERE c.actor=? AND c.channel='Studio call' AND json_extract(t.result,'$.note')=?
              AND json_extract(t.result,'$.work')=1 AND e.kind='owner' AND e.title='Inbox update'
              AND e.id>? AND e.id<?""",
            (origin["actor"],origin["voice"],origin["event"],origin["answer"])).fetchone()
    elif origin["question"]:
        prior=db.execute("""SELECT e.id,e.body FROM org_events e
            JOIN org_chat_answers a ON a.report=e.id AND a.message=e.reply_to
            JOIN org_chat_log l ON l.event_id=e.id AND l.thread='dm:'||e.member_id AND NOT l.inferred
            WHERE e.member_id=? AND e.kind='owner' AND e.title='Inbox update' AND e.reply_to=?
              AND e.id>? AND e.id<? ORDER BY e.id DESC LIMIT 1""",
            (origin["actor"],origin["question"],origin["event"],origin["answer"])).fetchone()
    else:
        return
    if prior:
        from . import cloud_calendar
        address=cloud_calendar.contacts(db).get(target)
        if address:
            subject="My" if origin["actor"]==target else store.member(db,target)["name"]+"’s"
            if prior["body"].casefold()==(subject+" verified email address is "+address+".").casefold():
                return prior["id"]


def _returned(db,actor,now,context):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_mail_handoffs'").fetchone():
        return
    rows=context.get("owner_followups",())
    if context.get("voice_followup"):
        rows=[context.get("team_result") or {}]
    linked=[]
    for row in rows:
        hand=db.execute("""SELECT h.* FROM org_mail_handoffs h JOIN org_chat_routes r USING(event)
           JOIN org_events e ON e.id=r.event WHERE e.member_id=? AND r.event=? AND r.answer=?
           AND r.room IS NULL AND r.report IS NULL""",(actor,row.get("event"),row.get("answer"))).fetchone()
        if hand:
            source=dict(hand).get("source") or hand["event"]
            origin=_origin(db,now,source,hand["target"])
            if origin and origin["event"]==hand["event"]:
                delivered=dict(hand).get("delivered") or _earlier_confirmation(db,origin,hand["target"])
                linked.append((hand["target"],origin,source,delivered))
            else:
                return None,None,None,None
    if len(linked)==1:
        return linked[0]


def request(db,actor,now,context,result,*,settled=None):
    """Resolve the current reporting chain at commit. Reuse the normal worker and its stable request."""
    label=result.get("inbox_for","").strip()
    private,question=_destination(context)
    linked_question=result.get("inbox_question")
    if not label and context.get("email_setup"):
        # A provisioning decision and the intent to answer a particular
        # message are independent. Only old packets lack a selection.
        selected=linked_question in [0,*org_replies.questions(context),*_checks(context)]
        if linked_question is None and private and (question or context.get("voice_request")):
            topic=_private_topic(context)
            selected=(inbox._ACCOUNT.search(topic) and not inbox._inventory_query(topic)
                      and not inbox._PRODUCT.search(topic) and not inbox._requested_people(db,topic)-{actor})
        if (selected and (slot:=inbox.options(db,actor).get(result.get("email_plan")))
                and db.execute("SELECT 1 FROM org_enrollment WHERE member_id=? AND plan=? AND decided_at=?",
                               (actor,slot,now)).fetchone()):
            label="self"
    source=_answering(context,result) if label else None
    standalone=bool(label and result.get("inbox_question")==0)
    if source or standalone:
        private,question=False,None
    if (label and private and type(linked_question)==int and not question and not context.get("voice_request")
            and not context.get("voice_followup") and linked_question in org_replies.questions(context)):
        question=linked_question
    follow=_returned(db,actor,now,context) if private else None
    if follow:
        label,origin,source,delivered=follow
        if not label:
            return "That earlier inbox request is no longer current. I can’t confirm an address."
        question=origin["question"]
        if delivered:
            # Verification can beat the first reply from a delegate. Keep the
            # actual private receipt as the answer to that exact route.
            if org_chat._held(db,now,[delivered]) or question and not db.execute("""SELECT 1 FROM org_chat_answers
                    WHERE report=? AND message=?""",(delivered,question)).fetchone():
                return "That earlier inbox request is no longer current. I can’t confirm an address."
            db.execute("""UPDATE org_chat_routes SET report=? WHERE event=? AND member=?
                          AND answer=? AND report IS NULL""",
                       (delivered,origin["event"],origin["member"],origin["answer"]))
            if settled is not None:
                settled.add(origin["event"])
            if len(context.get("owner_followups",()))>1 and not result.get("other_answer"):
                return result["report"].strip()
            return "I already sent the verified address in the original conversation."
    if not label:
        return
    target=_target(db,actor,label)
    if not target:
        return "I couldn’t identify one current member on my team. No inbox was requested."
    ident=target["id"]
    # The original manager owns a delegated receipt. A different DM at the
    # delegate should see only its independent answer.
    def reply(text):
        if (source or standalone) and not follow and org_replies.questions(context):
            if not result.get("other_answer"):
                return None
            try:
                return store.clean(result["other_answer"][:1500],1500,"additional answer",optional=True) or None
            except ValueError:
                return None
        if follow and len(context.get("owner_followups",()))>1 and not result.get("other_answer"):
            separate=result.get("report","").strip()
            if separate and separate!=text:
                return text+"\n\n"+separate[:1500]
        return text
    mine=ident==actor
    subject="My" if mine else target["name"]+"’s"
    linked=db.execute("SELECT 1 FROM org_accounts WHERE member_id=? AND channel='email'",(ident,)).fetchone()
    if linked:
        from . import cloud_calendar
        if source and not follow:
            _remember_handoff(db,actor,now,source,ident,pending=False)
        address=cloud_calendar.contacts(db).get(ident)
        if not address:
            return reply(subject+" existing inbox needs verification. I didn’t request a duplicate.")
        if private:
            return reply(subject+" verified address is "+address+".")
        return reply(subject+" inbox is already linked.")
    available=inbox.options(db,ident)
    previous=db.execute("""SELECT provider FROM org_mail_requests WHERE member_id=?
              UNION ALL SELECT lower(plan) FROM org_enrollment WHERE member_id=? LIMIT 1""",(ident,ident)).fetchone()
    voice=context.get("voice_request") or context.get("voice_followup")
    if previous and previous[0] in available.values():
        slot=previous[0]
    elif follow:
        if previous and previous[0]:
            # A delegation saved before the receipt migration may still need
            # its listener when the original connection becomes available.
            _listen(db,ident,actor,question,voice and voice.get("note"),source)
            return reply(subject+" earlier inbox request is on hold. I need the original connection enabled to verify it.")
        return reply(subject+" earlier inbox request could not be verified. I didn’t start another.")
    elif not available:
        return reply("I need an inbox connection enabled for "+("me" if mine else target["name"])+". No new inbox was requested.")
    elif db.execute("SELECT 1 FROM org_mail_requests WHERE member_id=?",(ident,)).fetchone():
        return subject+" earlier inbox request needs verification on its original connection. I didn’t start another."
    else:
        slot=min(available.values(),key=lambda s:(":" not in s,s))
        db.execute("""INSERT INTO org_enrollment(member_id,issued_at,plan,decided_at) VALUES(?,?,?,?)
                     ON CONFLICT(member_id) DO UPDATE SET plan=excluded.plan,decided_at=excluded.decided_at""",
                   (ident,now,slot,now))
    if private:
        _listen(db,ident,actor,question,voice and voice.get("note"),source)
    elif source:
        _remember_handoff(db,actor,now,source,ident)
    paused=db.execute("SELECT retry_at>? FROM org_mail_pool WHERE provider=?",(now,slot)).fetchone()[0]
    return reply(subject+(" inbox request is waiting for the provider." if paused else
                 " inbox request is queued for verification.")+(" I’ll follow up here." if private else ""))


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
        if row["handoff"]:
            origin=_origin(db,now,row["handoff"],ident)
            if not origin or origin["actor"]!=actor or origin["question"]!=row["question"]:
                continue
            # Only a reply on the original check schedules the private
            # follow-up. A child can answer before its manager says anything.
            if origin["answer"] and not origin["report"]:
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
            if row["handoff"] and address and not problem and not waiting and not origin["answer"]:
                # The original handoff outlives the transient provider listener.
                # Save the event ID, never a second copy of the address.
                if not any(c[1]=="delivered" for c in db.execute("PRAGMA table_info(org_mail_handoffs)")):
                    db.execute("ALTER TABLE org_mail_handoffs ADD COLUMN delivered INTEGER REFERENCES org_events(id)")
                db.execute("UPDATE org_mail_handoffs SET delivered=? WHERE event=? AND target=?",
                           (report,origin["event"],ident))
    if waiting:
        db.execute("UPDATE org_inbox_receipts SET waiting=? WHERE member_id=?",(int(waiting),ident))
    else:
        db.execute("DELETE FROM org_inbox_receipts WHERE member_id=?",(ident,))
