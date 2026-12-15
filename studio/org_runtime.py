"""Fair, resumable turns. Identities do not need their own process or credentials."""

import json
import logging
import time

from . import org_agenda, org_chat, org_coordination, org_lineage, org_personality, org_recall, org_room
from . import codex_runner, org_growth, org_brain as brain, org_roster as roster, org_work as work
from .org_store import DAY, clean, compact, database, event, hire, member, remember, retire, settings
from .swarm import StepError

LOG = logging.getLogger(__name__)
LEASE = 360
REVIEW = 2*DAY
MEET_REHEARSAL = "Private Meet rehearsal"

# Fixed messages only. Provider failures and exceptions may contain private input.
_PROVIDER_CAUSES = {
    "Codex reached the draft's completion budget.": "Codex reached the turn's output limit.",
    "Codex exceeded the requested completion budget.": "Codex exceeded the turn's output limit.",
    "Codex reported a temporary rate limit.": "Codex reported a rate limit.",
    "Codex reported a subscription usage limit.": "Codex reported a subscription limit.",
    "The draft exceeded the Codex context window.": "The turn exceeded the context window.",
    "Codex rejected the structured draft format.": "Codex rejected the requested reply format.",
    "The selected Codex model is unavailable.": "The selected model is unavailable.",
    "The Codex CLI did not provide valid token usage.": "Codex returned invalid usage counts.",
    "The Codex CLI did not return the requested JSON object.": "Codex returned an incomplete reply.",
    "Codex returned a draft that did not match the requested schema.": "The reply did not match the requested format.",
    "Codex timed out. Usage for that attempt is unknown.": "Codex timed out before the reply arrived.",
}
_REJECTIONS = {
    "Only an author can revise their work.": "Start new work instead of revising a colleague's attachment.",
    "Use the latest revision.": "This work has a newer revision.",
    "Keep a funding plan separate from other work.": "Use a separate revision history for a funding plan.",
    "Use a neutral personal reminder.": "The reminder must be neutral.",
    "Choose a current reminder on your own agenda.": "Choose a current personal reminder.",
    "That occurrence has already changed. Check the current agenda.": "The reminder changed before the reply arrived.",
    "Keep simulated reactions private and hypothetical.": "A simulated reaction claimed real-world experience.",
    "Keep credentials and keys out of the organization.": "The reply contained material that cannot be stored.",
    "A program or chart needs source code.": "A program or chart needs source code.",
    "The turn did not match the member's role.": "The reply did not match the member's role.",
}
for _label, _limit in (("subject",125), ("message",1200), ("title",125), ("report",2000),
        ("next objective",400), ("personal lesson",1250), ("outlook",800), ("reason for change",280),
        ("trait",160), ("reason",500), ("question",300), ("change of view",400), ("reminder",200),
        ("work title",125), ("work description",4500), ("program",9000), ("memory",2500)):
    _REJECTIONS[f"Use up to {_limit} characters for {_label}."] = (
        f"Check the {_label} field (maximum {_limit} characters).")
    _REJECTIONS[f"Use plain text for {_label}."] = f"Use plain text for the {_label} field."


def _repair_hint(db, actor, key):
    """A failed turn can guide the next scheduled attempt. Never replay saved prose."""
    row = db.execute("""SELECT t.status,t.result FROM org_turns t
        WHERE t.member_id=? AND t.id<? AND t.status IN ('completed','failed')
          AND t.result NOT IN (?, 'Meet response check', 'Standup reply')
          AND NOT EXISTS (SELECT 1 FROM org_questions q WHERE q.turn_id=t.id)
        ORDER BY t.id DESC LIMIT 1""", (actor,key,MEET_REHEARSAL)).fetchone()
    if not row or row["status"] != "failed":
        return ""
    hint = next((cause for cause in _REJECTIONS.values()
                 if row["result"] == f"Turn rejected. {cause} No changes applied."), "")
    return ("\nYour previous result was not applied. " + hint +
            " Return one short complete answer. Prefer a simple text outlook, a numeric revisit time, "
            "and only essential messages. If a full deliverable will not fit, report a precise next step.")


class Interrupted(Exception):
    pass


def allowance(db, now):
    row = db.execute("""SELECT count(*) AS calls,min(sent_at) AS first,
        coalesce(sum(input_tokens),0) AS input_tokens,coalesce(sum(output_tokens),0) AS output_tokens,
        count(*) FILTER (WHERE input_tokens IS NULL) AS awaiting,
        count(*) FILTER (WHERE sent_at>?) AS recent,min(sent_at) FILTER (WHERE sent_at>?) AS earliest
        FROM org_turns WHERE charged=1 AND sent_at>?""",(now-3600,now-3600,now-DAY)).fetchone()
    return dict(row)


def _eligible(db, ctl, now):
    used = allowance(db, now)
    if ctl["budget"] and used["calls"] >= ctl["budget"]:
        return used["first"]+DAY, "Daily limit reached. Turns resume as calls leave the rolling 24-hour window."
    burst = max(6,(ctl["budget"]+11)//12)
    if ctl["budget"] and used["recent"] >= burst and not db.execute(
            """SELECT 1 FROM org_events e JOIN org_minds b ON e.peer_id=b.id
               JOIN org_members m ON m.id=b.id WHERE e.unread=1 AND e.member_id='owner'
               AND m.active AND e.kind IN ('control','message','review','decision','project')
               AND b.next_at<=? LIMIT 1""", (now,)).fetchone():
        return used["earliest"]+3600, "Spacing out turns to keep capacity for later."
    return ctl["next_at"], ctl["issue"]


def _interactive_work(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone() and db.execute(
        """SELECT 1 FROM runs WHERE mode='openai' AND model_provider='codex'
           AND status IN ('running','queued') LIMIT 1""").fetchone()


def _expire_turns(db, now):
    db.execute("""UPDATE org_turns SET status='expired',result='No receipt before timeout'
                  WHERE status IN ('preparing','working') AND deadline<=?""", (now,))


def _claim(db, _studio_models, now):
    _expire_turns(db, now)
    ctl = settings(db)
    if db.execute("SELECT 1 FROM org_turns WHERE status IN ('preparing','working')").fetchone():
        return
    question = org_room.pending(db)
    if question:
        if question["at"]+org_room.MAX_QUEUE <= now:
            org_room.cancel(db,now,issue="Question expired before a member was free.")
            return
        if ctl["budget"] and allowance(db,now)["calls"] >= ctl["budget"]:
            org_room.cancel(db,now,issue="The rolling 24-hour limit was reached.")
            return
        if _interactive_work(db):
            return
        claim = _reserve(db,ctl,question["member_id"],now)
        db.execute("UPDATE org_questions SET turn_id=? WHERE id=?", (claim[0],question["id"]))
        return claim
    if not ctl["enabled"] or ctl["next_at"]>now:
        return
    # A long background turn can outlast every caption in a live conversation.
    # Let the participant take its next turn until it leaves or its heartbeat lapses.
    if db.execute("""SELECT 1 FROM org_voice_presence WHERE source='participant'
                     AND epoch=? AND state='joined' AND at>? AND at<=?""",
                  (ctl["epoch"], now-30, now)).fetchone():
        return
    next_at, reason = _eligible(db,ctl,now)
    if next_at>now:
        db.execute("UPDATE org_control SET next_at=?,issue=?", (next_at,reason))
        return
    org_coordination.resume_ready(db, now)
    # Oldest unserved work gains priority. A constant exchange on one branch
    # cannot permanently consume the whole allowance. Owner messages take precedence.
    chosen = db.execute("""WITH pending AS (
              SELECT peer_id, max(CASE WHEN member_id='owner' AND kind IN ('message','review','decision','control','project')
                     THEN 1 ELSE 0 END) AS direct, min(created_at) AS oldest
                FROM org_events WHERE unread=1 GROUP BY peer_id
            ), recent AS (
              SELECT member_id FROM org_turns WHERE status='completed' AND finished_at>?
              GROUP BY member_id HAVING count(*)>=2
            )
        SELECT m.id,m.rank FROM org_members m JOIN org_minds b ON m.id=b.id
        LEFT JOIN pending p ON p.peer_id=m.id
        WHERE m.active AND (b.next_at<=? OR (m.rank!='staff' AND b.review_at BETWEEN 1 AND ?))
        ORDER BY coalesce(p.direct,0) DESC,
          CASE WHEN m.id IN (SELECT member_id FROM recent) THEN 1 ELSE 0 END,
          CASE WHEN p.oldest IS NOT NULL THEN p.oldest-7200
               WHEN b.review_at BETWEEN 1 AND ? THEN b.review_at-3600
               ELSE coalesce(b.last_at,m.created_at) END,
          CASE WHEN m.rank='coordinator' THEN 0 WHEN m.parent_id='coordinator' THEN 1
               WHEN m.rank='manager' THEN 2 ELSE 3 END,m.rowid LIMIT 1""", (now-900,now,now,now)).fetchone()
    if not chosen:
        return
    # Give normal Studio work priority over this background pool.
    if _interactive_work(db):
        db.execute("UPDATE org_control SET next_at=?,issue='Waiting for an existing Studio run.'", (now+30,))
        return
    return _reserve(db,ctl,chosen["id"],now)


def _reserve(db,ctl,actor,now):
    # Organization roles share Astra regardless of model overrides for other Studio desks.
    model = org_growth.MODEL
    effort, reason = org_growth.choose(db,member(db,actor))
    key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
        VALUES(?,?,?,?,?,'preparing')""", (actor,ctl["epoch"],now,now+LEASE,model)).lastrowid
    db.execute("INSERT INTO org_reasoning VALUES(?,?,?)", (key,effort,reason))
    return key, actor, model


def _live(db, key, now, status="working", *, rehearsal=False):
    # The foreground rehearsal can use only its own tagged coordinator turn.
    # It expires on Start, even if the participant is still connected.
    row = db.execute("""SELECT t.member_id FROM org_turns t JOIN org_control c ON c.epoch=t.epoch
        JOIN org_members m ON m.id=t.member_id
        WHERE m.active AND t.id=? AND t.status=? AND t.deadline>?
        AND CASE WHEN t.result=? THEN ? AND NOT c.enabled AND t.member_id='coordinator'
                 ELSE NOT ? AND (c.enabled OR EXISTS(
                   SELECT 1 FROM org_questions q WHERE q.turn_id=t.id AND q.status='pending'))
            END""", (key,status,now,MEET_REHEARSAL,rehearsal,rehearsal)).fetchone()
    if not row:
        raise Interrupted()
    return row["member_id"]


def _sending(path, key, now, question_context=None, *, brief_context=None, inputs=None, rehearsal=False):
    with database(path,write=True) as db:
        _live(db,key,now,"preparing",rehearsal=rehearsal)
        if inputs and not inputs.current(db,now):
            raise Interrupted()
        if question_context is not None:
            org_room.assert_current(db,question_context,now)
        if brief_context is not None and (not org_coordination.current(db,now,brief_context)
                                          or not org_chat.current(db,brief_context)):
            raise Interrupted()
        ctl = settings(db)
        if _interactive_work(db) or (ctl["budget"] and allowance(db,now)["calls"] >= ctl["budget"]):
            raise Interrupted()
        db.execute("UPDATE org_turns SET status='working',charged=1,sent_at=? WHERE id=?", (now,key))


def _receipt(db, key, now, usage, status, result="", unspent=False):
    # A lost lease or Stop suppresses the answer, never the usage. Replayed
    # callbacks cannot account a second time or change the terminal outcome.
    inp, out = usage or (None,None)
    db.execute("""UPDATE org_turns SET finished_at=?,input_tokens=?,output_tokens=?,
           charged=CASE WHEN ? THEN 0 ELSE charged END,
           status=CASE WHEN status IN ('preparing','working') THEN ? ELSE status END,
           result=? WHERE id=? AND finished_at IS NULL""", (now,inp,out,unspent,status,result,key))


def _fail(path, key, now, message, *, wait=180, usage=None, unspent=False):
    with database(path,write=True) as db:
        turn = db.execute("SELECT * FROM org_turns WHERE id=?", (key,)).fetchone()
        if turn["finished_at"] is not None:
            return
        # A spoken reply is one explicit request. Never auto-retry it or delay
        # another member. Both kinds of turn must still release unused slots.
        question = db.execute("SELECT 1 FROM org_questions WHERE turn_id=?", (key,)).fetchone()
        if not question and turn["status"] in ("working","preparing") and turn["deadline"]>now:
            if unspent:
                # No call made. A busy provider is not an employee failure.
                db.execute("UPDATE org_control SET next_at=?,issue=?", (now+max(10,wait),message))
            else:
                event(db,now,turn["member_id"],"interruption","Turn needs another look",message)
                db.execute("UPDATE org_minds SET next_at=?,review_at=0 WHERE id=?", (now+900,turn["member_id"]))
                db.execute("""UPDATE org_control SET next_at=?,issue=?,failures=failures+1,
                    enabled=CASE WHEN failures>=2 THEN 0 ELSE enabled END,
                    version=version+(failures>=2),stopped_at=CASE WHEN failures>=2 THEN ? ELSE stopped_at END""",
                    (now+max(30,wait),message,now))
        _receipt(db,key,now,usage,"failed",message,unspent)
        if unspent and turn["charged"]:
            ctl = settings(db)
            # An earlier generation can release a reservation after a new Start.
            if ctl["enabled"] and ctl["issue"].startswith(("Daily limit reached","Spacing out turns")):
                db.execute("UPDATE org_control SET next_at=0,issue=''")


def _decision(db, now, who, proposal, context):
    action = proposal["action"]
    if not action:
        return
    key = who["id"]
    if who["rank"]=="staff":
        raise ValueError("Only managers can change the team.")
    reason = clean(proposal["reason"],500,"decision reason")
    if action in ("coach","recognize"):
        target = member(db,proposal["member_id"])
        if target["parent_id"]!=key:
            raise ValueError("Reviews require a direct report.")
        heading = "Manager check-in" if action=="coach" else "Work recognized"
        event(db,now,key,action,heading,reason,peer=target["id"],notify=True)
        return
    if not settings(db)["staffing"]:
        raise ValueError("Team changes are disabled by the owner.")
    if action == "hire":
        role = roster._label(clean(proposal["role"],100,"new role"),"role",100)
        region = roster._label(proposal["region"],"audience focus",80) or who["region"]
        if any(r["role"].casefold()==role.casefold() and r["region"].casefold()==region.casefold()
               for r in db.execute("SELECT role,region FROM org_members WHERE active AND parent_id=?", (key,))):
            raise ValueError("A direct report already has that role and audience.")
        new = hire(db,now,who,proposal["rank"],role=role,region=region,reason=reason)
        remember(db,now,key,"team",who,"lesson",f"Why we added {member(db,new)['name']}",reason,"Hiring decision")
        return
    if action not in ("retire","replace"):
        raise ValueError("Unknown staffing decision.")
    target = member(db,proposal["member_id"])
    if target["parent_id"]!=key:
        raise ValueError("Only a direct manager can decide on this seat.")
    if target["sector"]=="community" and target["rank"]=="staff":
        # An opt-out is a choice, never a poor performance signal.
        from . import org_readers
        if org_readers.prior(db,target["id"]).get("outcome")=="passed" and action=="retire":
            retire(db,now,target,reason,False)
            return
        raise ValueError("A simulated participant can leave voluntarily. Their opinion is independent.")
    # Require a genuine prior check-in and a subsequent turn from the member.
    previous = db.execute("""SELECT created_at FROM org_events WHERE member_id=? AND peer_id=?
              AND kind='coach' AND unread=0 ORDER BY id DESC LIMIT 1""", (key,target["id"])).fetchone()
    if any(m.get("sender")=="owner" and m.get("kind")=="review"
           and m["title"]=="Review "+target["name"] for m in context["messages"]):
        raise ValueError("A review asks for an assessment. Report it before making a staffing change.")
    if (not previous or not target["last_at"] or previous[0]>=target["last_at"]
                          or now-previous[0]<DAY):
        raise ValueError("Hold a check-in and hear back before a replacement. Give the member at least a day.")
    retire(db,now,target,reason,action=="replace")


def _finish(db, key, now, context, result, usage, observation, spec, trace=(), invited_through=0):
    actor = _live(db,key,now)
    if not org_coordination.current(db,now,context) or not org_chat.current(db,context):
        raise Interrupted()
    who = member(db,actor)
    manager = who["rank"] != "staff"
    ctl = settings(db)
    title = clean(result["title"],125,"title")
    report = clean(result["report"],2000,"report")
    signal = result["signal"]
    focus = clean(result["focus"],400,"next objective",optional=True)
    memory = clean(result["memory"],1250,"personal lesson",optional=True)
    reader = who["sector"]=="community" and not manager
    passed = reader and result["reaction"]["outcome"]=="passed"
    next_at = org_agenda.apply(db,who,now,result["revisit_minutes"],passed=passed,
                               observed=context.get("agenda",[]))
    outlook = org_personality.apply(db,who,key,now,result["outlook"],reader=reader)
    # An unread item arriving while the member was thinking is not acknowledged.
    from . import org_delivery
    org_delivery.acknowledge(db,actor,context,report,decision=result.get("project"),now=now)
    from . import org_inboxes
    org_inboxes.acknowledge(db,actor,now,context,result)
    # Prose is written before the new reading is fetched. Only a calculation
    # actually supplied with that observation may cite it as its input.
    computed = spec and spec["kind"] in ("program","chart")
    links = work.sources(observation if computed else context.get("last_read",{}))
    action = result.get("project",{})
    scoped = action.get("action") == "update" and org_coordination.brief(db,action.get("id"))
    if scoped:
        db.execute("SAVEPOINT brief_submission")
    work_id = work.save(db,now,who,spec,links,result["read"] if computed else "")
    held = ""
    project_id = None
    if result.get("project",{}).get("action"):
        from . import org_projects
        db.execute("SAVEPOINT project")
        try:
            project_id = org_projects.apply(db,who,now,result["project"],work_id,context=context)
        except ValueError as error:
            db.execute("ROLLBACK TO project")
            held = f"Project change not applied. {error}"
            event(db,now,actor,"returned","Project change held",str(error))
        finally:
            db.execute("RELEASE project")
    if scoped:
        if held:
            db.execute("ROLLBACK TO brief_submission")
            work_id = None
            event(db,now,actor,"returned","Studio submission held",held)
        db.execute("RELEASE brief_submission")
    if not held:
        org_growth.capture(db,who,now,context,work_id,project_id,result["read"],observation)
    if held:
        # A proposed status change and its success claim must never outrun the board.
        title, report, signal = "Project change held", held, "blocked"
    report_id = event(db,now,actor,signal,title,report,attention=signal=="owner",sources=links,work_id=work_id)
    org_chat.answer(db,actor,report_id,context["messages"])
    org_chat.mark_received(db,actor,context)
    reflection = None
    if memory and not held:
        reflection = remember(db,now,actor,"personal",who,"note",title,memory,"Personal reflection")
    org_recall.record(db,actor,key,context,now,trace,reflection)
    if manager and not held and result["team_lesson"].strip():
        remember(db,now,actor,"team",who,"lesson",title,result["team_lesson"],"Team review")
    recipients = {entry["id"] for entry in context["contacts"]}
    if not manager:
        recipients.intersection_update([who["parent_id"]])
    for mail in ([] if held else result["messages"][:3]):
        if mail.get("action"):
            db.execute("SAVEPOINT group_chat")
            try:
                org_chat.dispatch(db,now,who,mail,context)
            except ValueError as error:
                db.execute("ROLLBACK TO group_chat")
                event(db,now,actor,"returned","Group message held",str(error))
            finally:
                db.execute("RELEASE group_chat")
            continue
        recipient = mail["to"]
        if recipient not in recipients or not db.execute(
                "SELECT 1 FROM org_members WHERE id=? AND active",(recipient,)).fetchone():
            event(db,now,actor,"returned","Message stayed here","Choose a current contact from your reporting line.")
            continue
        text = clean(mail["body"],1200,"message")
        if work_id:
            text = f"Work #{work_id}\n"+text
        if not work_id and db.execute("""SELECT 1 FROM org_events WHERE member_id=? AND peer_id=?
                 AND kind='handoff' AND body=? AND created_at>? LIMIT 1""",(actor,recipient,text,now-3600)).fetchone():
            event(db,now,actor,"returned","Already sent","This colleague already received that message. Add new information before following up.")
            continue
        # A ping-pong loop cannot take over another member's mailbox.
        count = db.execute("""SELECT count(*) FROM org_events WHERE member_id=? AND peer_id=?
                              AND unread=1""", (actor,recipient)).fetchone()[0]
        if count>=2:
            event(db,now,actor,"returned","Waiting on a reply","Two messages are already waiting with this person.")
            continue
        received = [m["id"] for m in context["messages"] if m.get("sender")==recipient
                    and m.get("body") and not m.get("held_event") and m.get("kind")=="handoff"]
        # Supply a neutral heading without copying a private report into another conversation.
        subject = clean(mail["subject"],125,"subject",optional=True) or "Team message"
        event(db,now,actor,"handoff",subject,text,
              peer=recipient,notify=True,work_id=work_id,
              reply_to=received[0] if len(received)==1 else None)
    if manager and not held and result["management"]["action"]:
        db.execute("SAVEPOINT staffing")
        try:
            _decision(db,now,who,result["management"],context)
        except ValueError as error:
            db.execute("ROLLBACK TO staffing")
            event(db,now,actor,"returned","Staffing request held",str(error))
        finally:
            db.execute("RELEASE staffing")
    if observation:
        event(db,now,actor,"reading",observation["title"],observation["body"],sources=work.sources(observation))
        next_at = min(next_at, now+120)
    if spec and spec["ok"] is False:
        next_at = min(next_at,now+300)
    if reader:
        from . import org_readers
        org_readers.record(db,who,now,context,result)
        if passed:
            from . import org_projects
            org_projects.decline(db,who,now)
            # A pass covers remaining pages of the invitation and other mail
            # already on the desk. A new owner invitation can wake this reader.
            db.execute("""DELETE FROM org_delivery WHERE event_id IN
                       (SELECT id FROM org_events WHERE peer_id=? AND unread=1)""",(actor,))
            db.execute("""UPDATE org_events SET unread=0 WHERE peer_id=? AND unread=1
                          AND (member_id!='owner' OR id<=?)""",
                       (actor,invited_through))
            next_at = 253402300799
    if (db.execute("SELECT 1 FROM org_events WHERE peer_id=? AND unread=1", (actor,)).fetchone()
            or (not reader and org_inboxes.pending_invite(db,actor,now))):
        next_at = now
    review_at = now+REVIEW if manager and who["review_at"]<=now else who["review_at"]
    db.execute("""UPDATE org_minds SET last_at=?,focus=?,outlook=?,next_at=?,review_at=?,turns=turns+1,tool=?
        WHERE id=?""",(now,focus,outlook or who["outlook"],next_at,review_at,
                      compact(observation) if observation else who["tool"],actor))
    db.execute("UPDATE org_control SET next_at=?,issue='',failures=0", (now+5,))
    _receipt(db,key,now,usage,"completed",title)


def process_one(swarm, *, clock=time.time):
    """One real model turn, with no fallback to an API key or a pretend worker."""
    path = swarm.db_path
    now = int(clock())
    with database(path) as db:
        ctl = settings(db)
        if (swarm.model_provider != "codex" or not ctl["enabled"] or ctl["next_at"]>now) and not org_room.pending(db):
            return False
    if swarm.model_provider != "codex":
        # A provider change must not strand a previous question or let it
        # acquire a new provider. Leave a still-live Codex worker alone.
        with database(path,write=True) as db:
            pending = org_room.pending(db)
            if pending and pending["turn_id"] is None and pending["at"] + org_room.MAX_QUEUE <= now:
                org_room.cancel(db,now,issue="Question expired before a member was free.")
            elif pending and pending["turn_id"] is not None:
                db.execute("""UPDATE org_turns SET status='expired',result='No receipt before timeout'
                              WHERE id=? AND status IN ('preparing','working') AND deadline<=?""",
                           (pending["turn_id"],now))
        return False
    with database(path,write=True) as db:
        claim = _claim(db,swarm.models,now)
    if not claim:
        return False
    key, actor, model = claim
    usage = None
    phase = "preparing the turn"
    try:
        with database(path) as db:
            who = member(db,actor)
            effort = db.execute("SELECT effort FROM org_reasoning WHERE turn_id=?", (key,)).fetchone()[0]
            # A pass covers all invitations waiting at the start, including subsequent pages.
            invited_through = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            trace = []
            index = getattr(swarm,"org_index",None)
            question = db.execute("SELECT * FROM org_questions WHERE turn_id=?", (key,)).fetchone()
            if question:
                context = org_room.prepare(db,who,question,now,index,trace)
                schema, instructions = org_room.SPEC, org_room.INSTRUCTIONS
            else:
                context, schema, instructions = brain.prepare(db,who,swarm.catalog,now,
                                index=index,trace=trace)
                instructions += _repair_hint(db,actor,key)
            inputs = org_lineage.Inputs()
            inputs.prepare(db,now,context,trace)
            if not question:
                # Only list work still visible after all source and role checks.
                instructions += brain.revision_choices(db,actor,context,schema)
        phase = "checking the reply format"
        result, usage = codex_runner.request("organization_reply" if question else "organization_turn",
            model,context,schema,instructions,
            output_tokens=550 if question else 3400, timeout=90 if question else 230, effort=effort,
            before_send=lambda:_sending(path,key,int(clock()),context if question else None,
                                         brief_context=None if question else context,inputs=inputs))
        if not codex_runner._matches(result,schema):
            raise ValueError("The turn did not match the member's role.")
        if question:
            phase = "checking the standup reply"
            with database(path,write=True) as db:
                ended = int(clock())
                _live(db,key,ended)
                with inputs.recording(db,ended,question=question["id"]):
                    org_room.finish(db,key,ended,context,result,trace)
                _receipt(db,key,ended,usage,"completed","Standup reply")
            return True
        with database(path) as db:
            _live(db,key,int(clock()))
        phase = "checking a reading"
        observation = work.observe(swarm,who,result["read"],result["reference"],int(clock()))
        if observation:
            observation["observed_at"] = int(clock())
        with database(path) as db:
            _live(db,key,int(clock()))
        phase = "checking the deliverable"
        spec = work.prepare(result["deliverable"],observation)
        phase = "checking the member's proposed changes"
        with database(path,write=True) as db:
            ended = int(clock())
            with inputs.recording(db,ended,actor=who["id"]):
                _finish(db,key,ended,context,result,usage,observation,spec,trace,invited_through)
    except Interrupted:
        with database(path,write=True) as db:
            _receipt(db,key,int(clock()),usage,"interrupted")
    except StepError as exc:
        cause = _PROVIDER_CAUSES.get(str(exc), "Codex could not finish the Astra turn. See the provider status.")
        if not exc.unspent and exc.usage is None:
            cause += " Token usage was not reported."
        _fail(path,key,int(clock()),"Waiting for Codex or its allowance to use GPT-6.3 Astra." if exc.unspent
              else cause,
              wait=exc.wait or 60,usage=exc.usage,unspent=exc.unspent and not exc.usage)
    except (ValueError,TypeError,KeyError,RecursionError) as exc:
        # Never copy model or inbox text into logs or status.
        reason = _REJECTIONS.get(str(exc), f"Validation failed while {phase}.")
        LOG.warning("Turn %d rejected (%s). %s",key,type(exc).__name__,reason)
        _fail(path,key,int(clock()),f"Turn rejected. {reason} No changes applied.",usage=usage)
    except Exception:
        _fail(path,key,int(clock()),"Worker interrupted. The turn is available to retry.",usage=usage)
        raise
    return True
