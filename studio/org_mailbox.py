"""Historical private invitation-address receipt and exact reporting lineage."""
from . import org_chat, org_replies, org_roster, org_store as store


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


def _listen(db,ident,actor,question,note=None,source=None):
    _receipts(db,create=True)
    db.execute("""INSERT INTO org_inbox_receipts(member_id,requester,question,handoff) VALUES(?,?,?,?)
        ON CONFLICT(member_id,requester) DO UPDATE SET question=coalesce(excluded.question,question),
        handoff=excluded.handoff""",(ident,actor,question,source))
    if note:
        db.execute("""UPDATE org_inbox_receipts SET voice_notes=json_insert(voice_notes,'$[#]',?)
                      WHERE member_id=? AND requester=? AND ? NOT IN (SELECT value FROM json_each(voice_notes))""",
                   (note,ident,actor,note))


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
