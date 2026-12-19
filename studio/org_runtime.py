"""Fair, resumable turns. Identities do not need their own process or credentials."""

import logging
import re
import time
import unicodedata

from . import org_experiments, org_agenda, org_chat, org_coordination, org_decisions, org_direction, org_lineage, org_personality, org_recall, org_replies
from . import cloud_sponsor, model as contract, org_capacity, org_dispatch, org_growth, org_brain as brain, org_roster as roster, org_work as work
from . import org_primary_history
from .org_store import DAY, Held, clean, compact, database, event, hire, member, remember, retire, settings
from .model import StepError

LOG = logging.getLogger(__name__)
LEASE = 360
REVIEW = 2*DAY
_RESERVED = "Keeping the remaining calls for voice and private owner messages."
_SPACING = "Spacing out background turns across the rolling 24-hour window."
_HOURLY = "Spacing out turns to keep capacity for later."
_PACING = (_RESERVED, _SPACING, _HOURLY)
_API_WAIT = "Waiting for hosted API capacity."

# Fixed messages only. Provider failures and exceptions may contain private input.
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
        ("program",9000), ("memory",2500)):
    _REJECTIONS[f"Use up to {_limit} characters for {_label}."] = (
        f"Check the {_label} field (maximum {_limit} characters).")
    _REJECTIONS[f"Use plain text for {_label}."] = f"Use plain text for the {_label} field."


# Only these field errors are local to a member. Missing and excessive text
# shared a receipt before the validator started checking emptiness separately.
_WORK_FORMAT = {}
_OLD_WORK_ERRORS = set()
for _label, _limit in (("work title",work.TITLE_LIMIT), ("work description",work.BODY_LIMIT)):
    _WORK_FORMAT[f"The {_label} is empty."] = f"The {_label} is empty."
    _WORK_FORMAT[f"Use up to {_limit} characters for {_label}."] = f"The {_label} exceeds {_limit} characters."
    _WORK_FORMAT[f"Use plain text for {_label}."] = f"Use plain text for the {_label} field."
    _OLD_WORK_ERRORS.add(f"Check the {_label} field (maximum {_limit} characters).")
_REJECTIONS.update(_WORK_FORMAT)


def _repair_hint(db, actor, key):
    """A failed turn can guide the next scheduled attempt. Never replay saved prose."""
    # A busy provider produces no reply and cannot supersede a prior rejection.
    row = db.execute("""SELECT t.status,t.result FROM org_turns t
        WHERE t.member_id=? AND t.id<? AND (t.status='completed' OR (t.status='failed' AND t.charged=1))
        ORDER BY t.id DESC LIMIT 1""", (actor,key)).fetchone()
    if row and row["status"] == "completed" and row["result"] == "Project change held":
        return ("\nA previous project update was held. Answer any pending owner messages. "
                "Check the current assignment and project ID. A lead submits work for review with "
                "action update, a concrete body, and empty status, title and lead_id. "
                "Only the project manager can change status. Do not repeat a rejected change.")
    if not row or row["status"] != "failed":
        return ""
    # A transport outage is not feedback about the member's writing.
    if row["result"].startswith(("Codex lost the connection", "Codex reported a service interruption",
                                 "Codex reported a rate limit", "Codex reported a subscription limit",
                                 "Codex ended without", "Codex stopped during local communication")):
        return ""
    hint = next((cause for cause in (*_REJECTIONS.values(), *_OLD_WORK_ERRORS)
                 if row["result"] == f"Turn rejected. {cause} No changes applied."), "")
    if (hint in _WORK_FORMAT.values() or hint in _OLD_WORK_ERRORS
            or row["result"] in ("Turn rejected. No decisions were applied.",
                                 "Turn rejected. Validation failed while checking the deliverable. No changes applied.")):
        # A legacy receipt does not establish which limit, if any, was hit.
        return ("\nYour previous result was not applied. " + hint +
                " Check both deliverable.title and deliverable.body. Write an original title of 1–100 characters "
                "and a complete plain-text description of 1–3000 characters, even for code or a storyboard. "
                "If you cannot supply both, return no deliverable and report the next step.")
    return ("\nYour previous result was not applied. " + hint +
            " Return one short complete answer. Prefer a simple text outlook, a numeric revisit time, "
            "and only essential messages. If a full deliverable will not fit, report a precise next step.")


class Interrupted(Exception):
    pass


class _SupportChanged(Interrupted):
    """A known change ended an early check before the next provider send."""


def api_model(swarm):
    """Only a hosted model with its request handler can run organization turns."""
    model = getattr(swarm, "org_api_model", None)
    if (getattr(swarm, "model_provider", None) == "api"
            and callable(getattr(swarm, "org_api_request", None))
            and isinstance(model, str) and contract._MODEL_NAME.fullmatch(model)):
        return model
    return None


def _api_pin(db):
    # Require explicit owner approval for this model, budget and epoch.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_api_start'").fetchone():
        return db.execute("SELECT epoch,model,budget FROM org_api_start WHERE id=1").fetchone()


def api_authorized(db, swarm):
    """Check the active owner authorization, including the exact model and rolling limit."""
    model = api_model(swarm)
    pin = _api_pin(db)
    ctl = settings(db)
    return bool(model and pin and ctl["enabled"] and org_capacity.matches(db,swarm) and 1 <= ctl["budget"] <= 10000
                and (pin["epoch"],pin["model"],pin["budget"]) == (ctl["epoch"],model,ctl["budget"]))


def maintenance_allowed(db, swarm, *, epoch=None):
    """A standby worker may settle stopped or obsolete work, never the current owner's queue."""
    ctl = settings(db)
    return (not ctl["enabled"] or (epoch is not None and epoch != ctl["epoch"])
            or api_authorized(db, swarm))


def api_request(swarm, identity, *, key, clock):
    """Route the operator of the reserved turn, independent of its prompt."""
    from .cloud_provider import Provider
    request = swarm.org_api_request
    if not isinstance(request,Provider):
        return request

    def observe(delay):
        if delay:
            with database(swarm.db_path,write=True) as db:
                org_capacity.observe(db,key,int(clock()),delay)
    def block(issue):
        with database(swarm.db_path,write=True) as db:
            turn=db.execute("SELECT epoch FROM org_turns WHERE id=? AND charged=1",(key,)).fetchone()
            if turn:
                org_capacity.block(db,turn[0],int(clock()),issue)
    if type(identity) is not cloud_sponsor.Member:
        raise Interrupted()
    return request.routed(identity,observe,block)


def _provider_current(db, swarm, model):
    return bool(model and api_model(swarm) == model and api_authorized(db, swarm))


def allowance(db, now):
    row = db.execute("""SELECT count(*) AS calls,min(sent_at) AS first,
        coalesce(sum(input_tokens),0) AS input_tokens,coalesce(sum(output_tokens),0) AS output_tokens,
        count(*) FILTER (WHERE input_tokens IS NULL) AS awaiting,
        count(*) FILTER (WHERE sent_at>?) AS recent,min(sent_at) FILTER (WHERE sent_at>?) AS earliest
        FROM org_turns WHERE charged=1 AND sent_at>?""",(now-3600,now-3600,now-DAY)).fetchone()
    return dict(row)


def _paced(ctl, used):
    return ctl["budget"] and used["recent"] >= max(6,(ctl["budget"]+11)//12)


def _reserve_hold(db, ctl, now, used, *, pending=0):
    """Keep rolling headroom and pace the rest in roughly hourly batches."""
    capacity = ctl["budget"] - ctl["reserve"]
    if capacity <= 0:
        return now+DAY, _RESERVED
    # E.g. 72 ordinary slots allow three at a time each hour. A smaller
    # allowance of 12 permits one every two hours. Count voice usage too.
    batch = (capacity+23)//24
    period = (batch*DAY+capacity-1)//capacity
    def resume(count, window):
        if count<=pending:
            return now+window
        if used["calls"]+pending < count:
            return now
        # Extra direct calls may have crossed the threshold. Wait until
        # enough, not just the oldest, leave the rolling window.
        row = db.execute("""SELECT sent_at FROM org_turns WHERE charged=1 AND sent_at>?
                            ORDER BY sent_at DESC LIMIT 1 OFFSET ?""",(now-window,count-1-pending)).fetchone()
        return row[0]+window if row else now
    daily = resume(capacity,DAY)
    hourly = resume(batch,period)
    return max(daily,hourly), _RESERVED if daily>now else _SPACING


def _priority_recipients(db, now, *, private_only, after=(0,0)):
    """Limit late arrivals by event and note ID, preserving the normal delivery window."""
    # A reader can receive only an ID for a filtered invitation. Counting
    # that placeholder as urgent would reserve and abort on every poll.
    from . import org_readers
    rows = db.execute("""SELECT * FROM (
            SELECT e.id,e.peer_id,e.kind,e.body,e.title,m.id IN (SELECT member_id FROM org_reading) AS reader,
                   row_number() OVER(PARTITION BY e.peer_id ORDER BY e.id) AS position
            FROM org_events e JOIN org_minds b ON e.peer_id=b.id JOIN org_members m ON m.id=b.id
            WHERE e.member_id='owner' AND e.unread=1 AND (NOT ? OR e.kind IN ('message','decision'))
              AND b.next_at<=? AND m.active) WHERE position<=6 AND id>? AND
            (kind IN ('message','decision') OR (NOT reader AND kind IN ('control','review','project')))""",
                      (private_only,now,after[0]))
    requests = {r["id"]:r["peer_id"] for r in rows if not r["reader"] or (
        org_readers._neutral(r["body"]) and (not r["title"] or org_readers._neutral(r["title"])))}
    if requests and org_coordination.integrated(db):
        for key in org_lineage.Inputs().filter(db,now,"event",requests):
            del requests[key]
    from . import org_spoken
    recipients=set(requests.values())
    due=set(org_spoken.requested(db,now,private_only=private_only,after_note=after[1]))
    if not private_only:
        due.update(org_replies.due(db,owner_only=True,now=now))
    if due:
        recipients.update(r[0] for r in db.execute("""SELECT id FROM org_minds WHERE next_at<=?
            AND id IN (SELECT value FROM json_each(?))""",(now,compact(sorted(due)))))
    return sorted(recipients - org_dispatch.blocked(db))


def _ready(db, ctl, now):
    if not ctl["enabled"]:
        return False
    if ctl["next_at"]<=now:
        return True
    # A provider error, Stop or an exhausted budget still wins.
    return ((ctl["issue"] in _PACING or (not ctl["issue"] and not ctl["failures"])) and
            (bool(_priority_recipients(db,now,private_only=bool(ctl["reserve"])))
             or (ctl["issue"]==_HOURLY and org_capacity.reserved_calls(db,now=now)>0)))


def provider_hold(ctl, now):
    # A local formatting failure counts toward the stop guard but cannot
    # turn ordinary pacing into a provider outage. An unspent refusal can
    # impose a real pause even when no charged failure has occurred.
    issue = ctl["issue"]
    return ctl["next_at"]>now and (issue == _API_WAIT or
        (ctl["failures"]>0 and issue!="" and issue not in _PACING))


def _wait_reasons():
    from . import cloud_provider as api
    return {"settings":api._CONFIG, "size":api._SIZE, "credential":api._KEY,
            "connection":api._NETWORK, "cancelled":api._STOP}


def unspent_status(db, now):
    """Owner settings only. An active pre-send delay, including on older workspaces."""
    ctl = settings(db)
    if not ctl["enabled"] or ctl["issue"] != _API_WAIT or ctl["next_at"] <= now:
        return None
    detail = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_unspent_wait'").fetchone():
        detail = db.execute("SELECT turn,reason FROM org_unspent_wait WHERE retry_at=?",
                            (ctl["next_at"],)).fetchone()
    # Prefer the last writer when two preparations failed in the same second.
    # A legacy worker can still impose a later hold without recording its cause.
    key = detail["turn"] if detail else None
    last = db.execute("""SELECT t.id,m.id AS member_id,count(*) FILTER (WHERE t.finished_at>?) OVER () AS recent
        FROM org_turns t LEFT JOIN org_members m ON m.id=t.member_id
        WHERE t.epoch=? AND t.status='failed' AND t.charged=0 AND t.result=?
          AND (t.finished_at>? OR t.id=?)
        ORDER BY t.finished_at DESC,t.id=? DESC,t.id DESC LIMIT 1""",
        (now-900,ctl["epoch"],_API_WAIT,now-900,key,key)).fetchone()
    reason = _API_WAIT
    if last and detail and last["id"] == key:
        reason = _wait_reasons().get(detail["reason"],_API_WAIT)
    actor = last["member_id"] if last else None
    return dict(retry_at=ctl["next_at"],reason=reason,recent=last["recent"] if last else 0,
                member_id=actor if isinstance(actor,str) and re.fullmatch(r"[a-z0-9_-]{1,100}",actor) else None)


def _owner_request(db, actor, context, *, private_only):
    if context.get("voice_request") and (not private_only or context["voice_request"]["source"]!="Meet"):
        return True
    if not private_only and (context.get("group_request",{}).get("owner") or context.get("owner_followups")):
        return True
    # A message that arrived during preparation is not in this packet.
    # Reader contexts may hide sender identity, so check IDs in the ledger.
    ids = [m["id"] for m in context.get("messages",()) if m.get("body") and not m.get("held_event")]
    return ids and db.execute("""SELECT 1 FROM org_events WHERE peer_id=? AND member_id='owner'
                             AND unread=1 AND (kind IN ('message','decision') OR
                                (NOT ? AND kind IN ('control','review','project')))
                             AND id IN (SELECT value FROM json_each(?)) LIMIT 1""",
                             (actor,private_only,compact(ids))).fetchone()


def _eligible(db, ctl, now):
    used = allowance(db, now)
    if ctl["budget"] and used["calls"] >= ctl["budget"]:
        return used["first"]+DAY, "Daily limit reached. Turns resume as calls leave the rolling 24-hour window."
    if ctl["budget"] and ctl["reserve"]:
        return _reserve_hold(db,ctl,now,used)
    if _paced(ctl,used):
        return used["earliest"]+3600, _HOURLY
    return ctl["next_at"], ctl["issue"]


def _expire_turns(db, now):
    db.execute("""UPDATE org_turns SET status='expired',result='No receipt before timeout'
                  WHERE status IN ('preparing','working') AND deadline<=?""", (now,))


def _shutdown(swarm):
    stop = getattr(swarm,"org_shutdown",None)
    return stop is not None and stop.is_set() is True


def _active_slots(db):
    return {row["result"]:row["member_id"] for row in db.execute(
        "SELECT member_id,result FROM org_turns WHERE status IN ('preparing','working')")}


def _busy_engineers(db, now):
    from . import org_coding
    return [r[0] for r in db.execute("""SELECT engineer_id FROM org_coding
        WHERE status IN ('working','testing','submitting') AND deadline>?""",(now,))] if org_coding.installed(db) else []


def _new_private_work(db, now, actor, after):
    """Only yield to a member who could take the slot, including this member on a fresh turn."""
    waiting=set(_priority_recipients(db,now,private_only=True,after=after))
    if not waiting:
        return False
    waiting.difference_update(set(_active_slots(db).values())-{actor})
    waiting.difference_update(_busy_engineers(db,now))
    waiting.difference_update(r[0] for r in db.execute("SELECT member_id FROM org_reading WHERE project IS NOT NULL"))
    return bool(waiting)


def _claim(db, now, *, swarm, hosted_model):
    if _shutdown(swarm):
        return
    org_dispatch.install(db)
    _expire_turns(db, now)
    ctl = settings(db)
    ceiling = getattr(swarm,"org_parallelism",1)
    if not org_capacity.available(db,now,ceiling):
        return
    slots = org_capacity.SLOTS
    limit = org_capacity.status(db,now,ceiling)["effective"]
    active = _active_slots(db)
    if active and (limit == 1 or any(s not in slots for s in active)):
        return
    # A lower-priority worker must not take the last call from an earlier
    # claim still preparing its request. This hold ends with the lease.
    # Only _sending charges the call, after rechecking the rolling limit.
    preparing = db.execute("""SELECT count(*) FROM org_turns
        WHERE epoch=? AND status='preparing' AND charged=0 AND deadline>?""",
        (ctl["epoch"],now)).fetchone()[0]
    reserved = preparing + org_capacity.reserved_calls(db,now=now)
    if reserved and allowance(db,now)["calls"] + reserved >= ctl["budget"]:
        return
    if not _ready(db,ctl,now):
        return
    slot = next((s for s in slots[:limit] if s not in active),None)
    if not slot:
        return
    # A new Start replaces the previous direction. Preserve the audit trail,
    # but don't spend a turn on superseded instructions in a six-item packet.
    db.execute("""UPDATE org_events SET unread=0
                  WHERE peer_id='coordinator' AND member_id='owner' AND kind='control' AND unread=1
                  AND id < (SELECT max(id) FROM org_events WHERE peer_id='coordinator'
                            AND member_id='owner' AND kind='control' AND unread=1)""")
    next_at, reason = _eligible(db,ctl,now)
    priority_only = next_at>now and (reason in _PACING or (not reason and not ctl["failures"]))
    if next_at>now and not priority_only:
        # An active worker may return an unspent slot or still have an
        # unread owner request when it finishes. Check again on release.
        if not active:
            db.execute("UPDATE org_control SET next_at=?,issue=?", (next_at,reason))
        return
    org_replies.recover_tags(db, now)
    org_coordination.resume_ready(db, now)
    recipients = compact(_priority_recipients(db,now,private_only=bool(ctl["reserve"]))) if priority_only else None
    # Oldest unserved work gains priority. A constant exchange on one branch
    # cannot permanently consume the whole allowance. Owner messages take precedence.
    from . import org_primary
    from . import org_arrival_mail
    held_routes = set(org_primary.unavailable(db,swarm,now)) | org_arrival_mail.external(db)
    unavailable = sorted(org_dispatch.blocked(db).union(_busy_engineers(db,now),held_routes))
    decision = org_decisions.pending(db,now)
    from . import org_improve, org_spoken, org_attendance
    from . import org_economy, org_skills
    recoveries = (org_attendance.due(db,now) | org_skills.due(db,now)) if not priority_only else set()
    due = set(org_spoken.requested(db,now)) | org_replies.due(db,now=now) | recoveries
    studies_due=set()
    if not priority_only:
        org_experiments.tick(db,now)
        studies_due=org_experiments.due(db,now)
    from . import cloud_maintenance
    coordinator_due = decision is not None or (not priority_only
            and cloud_maintenance.authorized(db,hosted_model) and org_improve.due(db,now))
    ordinary = not priority_only and not coordinator_due and org_economy.installed(db)
    queue = db.execute("""WITH pending AS (
              SELECT peer_id, max(CASE WHEN member_id='owner' AND kind IN ('message','review','decision','project')
                     THEN 1 ELSE 0 END) AS direct, min(created_at) AS oldest
                FROM org_events WHERE unread=1 GROUP BY peer_id
            ), recent AS (
              SELECT member_id FROM org_turns WHERE status='completed' AND finished_at>?
              GROUP BY member_id HAVING count(*)>=2
            )
        SELECT m.id,m.rank,p.oldest,b.review_at,coalesce(b.last_at,m.created_at) AS last_seen,
               m.id IN (SELECT member_id FROM recent) AS busy, m.parent_id='coordinator' AS lead
        FROM org_members m JOIN org_minds b ON m.id=b.id
        LEFT JOIN pending p ON p.peer_id=m.id
        WHERE m.active AND (b.next_at<=? OR (m.rank!='staff' AND b.review_at BETWEEN 1 AND ?)
                            OR (m.id='coordinator' AND ?) OR m.id IN (SELECT value FROM json_each(?)))
          AND m.id NOT IN (SELECT value FROM json_each(?))
          AND (? IS NULL OR m.id IN (SELECT value FROM json_each(?)))
          AND NOT EXISTS(SELECT 1 FROM org_turns t WHERE t.member_id=m.id AND t.status IN ('preparing','working'))
        ORDER BY coalesce(p.direct,0) DESC,
          CASE WHEN m.id IN (SELECT value FROM json_each(?)) THEN 0 ELSE 1 END,
          CASE WHEN ? AND m.id='coordinator' THEN 0 ELSE 1 END,
          CASE WHEN m.id IN (SELECT member_id FROM recent) THEN 1 ELSE 0 END,
          CASE WHEN p.oldest IS NOT NULL THEN p.oldest-7200
               WHEN b.review_at BETWEEN 1 AND ? THEN b.review_at-3600
               ELSE coalesce(b.last_at,m.created_at) END,
          CASE WHEN m.rank='coordinator' THEN 0 WHEN m.parent_id='coordinator' THEN 1
               WHEN m.rank='manager' THEN 2 ELSE 3 END,m.rowid LIMIT ?""",
               (now-900,now,now,coordinator_due,compact(sorted(recoveries|studies_due)),compact(unavailable),recipients,recipients,
                compact(sorted(due)),coordinator_due,now,64 if ordinary else 1))
    chosen = queue.fetchone()
    if (not priority_only and not coordinator_due and not reserved and
            (not chosen or (chosen["oldest"] is None and chosen["id"] not in due
                            and not 0 < chosen["review_at"] <= now))):
        from . import org_assembly_review
        review=org_assembly_review.candidate(db,swarm,now,ctl,unavailable)
        if review:
            return (*_reserve(db,ctl,review.actor,now,slot=slot,model=hosted_model),review)
    if not chosen and not priority_only and not active and not reserved:
        from . import org_calendar_updates, org_checkins
        review=org_calendar_updates.candidate(db,swarm,now,ctl,unavailable)
        if review:
            return (*_reserve(db,ctl,review.actor,now,slot=slot,model=hosted_model),review)
        lead = org_checkins.candidate(db,now,ctl,allowance(db,now)["calls"])
        if lead and lead not in held_routes:
            claim = _reserve(db,ctl,lead,now,slot=slot,model=hosted_model)
            org_checkins.reserve(db,now,claim[0],lead)
            return claim
    if not chosen:
        if priority_only and not active:
            db.execute("UPDATE org_control SET next_at=?,issue=?", (next_at,reason))
        return
    # A contribution can break an otherwise identical ordinary-work tie.
    # It cannot displace a pending message, scheduled review or owner turn.
    def tie(row):
        if row["oldest"] is None and row["id"] not in due and not 0 < row["review_at"] <= now:
            return row["rank"],row["lead"],row["busy"],row["last_seen"]
    if ordinary and (first := tie(chosen)):
        candidates = [chosen["id"]]
        for other in queue:
            if tie(other) != first:
                break
            candidates.append(other["id"])
        if winner := org_economy.preferred(db,now,candidates,limit-len(active)):
            claim = _reserve(db,ctl,winner,now,slot=slot,model=hosted_model)
            if not org_economy.consume(db,winner,now,claim[0]):
                raise Interrupted()
            return claim
    return _reserve(db,ctl,chosen["id"],now,slot=slot,model=hosted_model)


def _reserve(db,ctl,actor,now,*,slot="",model=org_growth.MODEL,reasoning=None):
    effort, reason = reasoning or org_growth.choose(db,member(db,actor))
    key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,result)
        VALUES(?,?,?,?,?,'preparing',?)""", (actor,ctl["epoch"],now,now+LEASE,model,slot)).lastrowid
    db.execute("INSERT INTO org_reasoning VALUES(?,?,?)", (key,effort,reason))
    return key, actor, model


def _live(db, key, now, status="working", *, identity=None, model=None):
    row = db.execute("""SELECT t.member_id,m.sector,t.model FROM org_turns t JOIN org_control c ON c.epoch=t.epoch
        JOIN org_members m ON m.id=t.member_id
        WHERE m.active AND t.id=? AND t.status=? AND t.deadline>? AND c.enabled""", (key,status,now)).fetchone()
    if not row or identity is not None and tuple(row)!=(identity.actor,identity.sector,model):
        raise Interrupted()
    return row["member_id"]


def _project_revisions(db, context):
    # Keep the exact update IDs outside the prompt. Timestamps can tie, and
    # a manager's wider branch includes projects they cannot act on.
    actor = context["you"]["id"]
    keys = [p["id"] for p in context.get("projects",()) if actor in (p["manager_id"],p["lead_id"])]
    keys.extend(p["id"] for p in context.get("assigned",()))
    revisions=dict(db.execute("""SELECT id,last_update FROM org_projects
                              WHERE id IN (SELECT value FROM json_each(?))""",(compact(keys),))) if keys else {}
    if "email_followup" in context:
        from . import org_inboxes
        revisions["reports"]=org_inboxes.report_states(db,actor)
    return revisions


def _check_context(db, now, context, revisions):
    from . import org_cases, org_directory, org_quality, org_requests
    if (member(db,context["you"]["id"])["reading_project"]!=context.get("reading_project")
            or revisions != _project_revisions(db,context) or not org_cases.current(db,context)
            or not org_experiments.current(db,now,context)
            or not org_requests.current(db,now,context)
            or not org_quality.current(db,context,now) or not org_directory.current(db,context)
            or not org_coordination.current(db,now,context) or not org_chat.current(db,context)
            or not org_direction.current(db,context) or not org_decisions.current(db,context,now)):
        raise Interrupted()


def _offer_search(db,ctl,now,key,swarm,used,*,reserved,priority,held,infer=False):
    # Leave one call for each concurrent preparation and each waiting
    # owner conversation which can start in a free slot. A preparing search
    # continuation is already covered by its answer reservation.
    preparing=db.execute("""SELECT count(*) FROM org_turns t WHERE t.epoch=? AND t.status='preparing'
        AND t.id!=? AND t.deadline>? AND NOT EXISTS
        (SELECT 1 FROM org_pending_sends s WHERE s.turn_id=t.id AND s.follows_lookup)""",
        (ctl["epoch"],key,now)).fetchone()[0]
    free=org_capacity.available(db,now,getattr(swarm,"org_parallelism",1))
    waiting=0
    if free:
        others=set(_priority_recipients(db,now,private_only=bool(ctl["reserve"])))
        waiting=min(free,len(others-set(_active_slots(db).values())))
    remaining=ctl["budget"]-used["calls"]-reserved
    if remaining<preparing+waiting+2:
        return 0
    # Keep the initial hourly burst usable by every approved worker, even
    # when one worker reaches the transport before its siblings claim.
    def fits(extra):
        if priority:
            return True
        pending=held+preparing+free+extra
        if ctl["reserve"]:
            return _reserve_hold(db,ctl,now,used,pending=pending)[0]<=now
        return not _paced(ctl,dict(used,recent=used["recent"]+pending))
    # Preserve an ordinary search and answer for each competing conversation
    # before allowing a separate private model call.
    if infer and remaining>=2*(preparing+waiting)+3 and fits(2):
        return 2
    return int(fits(1))


def _sending(path, key, now, *, identity, turn_model, brief_context=None, inputs=None,
             swarm=None, revisions=None, early_improvement=False,
             hosted_model=None, coding=False, lookup=False, offer_lookup=False, offer_infer=False,
             claimed_through=None, exchange=None):
    with database(path,write=True) as db:
        if callable(now):
            now = int(now())
        if _shutdown(swarm):
            raise Interrupted()
        if ((brief_context is None and not coding)
                             or (coding and (inputs is None or not getattr(swarm,"org_cloud_engineering",False)))
                             or not org_capacity.available(db,now,getattr(swarm,"org_parallelism",1),
                                                           before=key,job_id=inputs.key if coding else None)
                             or not _provider_current(db,swarm,hosted_model)):
            raise Interrupted()
        actor = _live(db,key,now,"preparing",identity=identity,model=turn_model)
        if brief_context is not None and brief_context["you"]["id"]!=actor:
            raise Interrupted()
        if inputs and not inputs.current(db,now):
            raise Interrupted()
        if brief_context is not None:
            _check_context(db,now,brief_context,revisions)
            if brief_context.get("private_engineering"):
                from . import org_initiative
                if not org_initiative.current(db,actor,brief_context,now):
                    raise Interrupted()
            from . import org_checkins
            if org_checkins.early(db,key) and not org_checkins.current(db,now,actor,brief_context):
                raise _SupportChanged()
            if ((info:=brief_context.get("meet",{})).get("state")=="decide" and
                    not any(brief_context.get(k) for k in ("messages","voice_request","group_request",
                                                            "owner_followups","review_cycle","team_check"))):
                from . import org_attendance
                if not org_attendance.current_decision(db,actor,now,info):
                    raise _SupportChanged("Meet invitation changed")
        ctl = settings(db)
        used = allowance(db,now)
        if used["calls"] >= ctl["budget"]:
            raise Interrupted()
        if brief_context is not None and provider_hold(ctl,now):
            raise Interrupted()
        offered=False
        if brief_context is not None:
            reserved=org_capacity.reserved_calls(db,now=now,turn=key)
            if used["calls"]+reserved>=ctl["budget"]:
                raise Interrupted()
            private_only = bool(ctl["reserve"])
            priority=_owner_request(db,actor,brief_context,private_only=private_only)
            held=org_dispatch.answers(db,now,turn=key)
            paced=(_reserve_hold(db,ctl,now,used,pending=held)[0]>now if private_only
                   else _paced(ctl,dict(used,recent=used["recent"]+held)))
            # The first send already reserved this answer against the pace.
            # A new urgent DM can use its exception between the two sends.
            if paced and not priority and not lookup:
                raise Interrupted()
            # A routine packet may have been prepared before an owner request arrived.
            # Let the scheduler choose again before spending the last free call. Never
            # abandon a paid lookup or displace an owner request already in this packet.
            if (not lookup and claimed_through is not None and used["calls"]+reserved+1==ctl["budget"]
                    and not _owner_request(db,actor,brief_context,private_only=True)
                    and _new_private_work(db,now,actor,claimed_through)):
                raise Interrupted()
            if offer_lookup:
                offer_infer=offer_infer and getattr(inputs,"delegate_inference",True)
                urgent=priority and _owner_request(db,actor,brief_context,private_only=True)
                offered=_offer_search(db,ctl,now,key,swarm,used,reserved=reserved,priority=urgent,
                                      held=held,infer=offer_infer)
        if brief_context and (decision := brief_context.get("decision_request")):
            db.execute("UPDATE org_decision_queue SET attempt_id=? WHERE event_id=?",(key,decision["event_id"]))
        elif brief_context is not None and actor=="coordinator":
            from . import org_improve
            if not org_improve.offered(db,now,brief_context,early=early_improvement) and early_improvement:
                raise Interrupted()
        if brief_context is not None:
            from . import cloud_presence
            if not org_dispatch.bind(db,actor,key,lookup=offered):
                raise Interrupted()
            if exchange and not exchange.claim(db,swarm,actor,now,key):
                raise Interrupted()
            if not exchange and not lookup and brief_context.get("experiments"):
                if brief_context["experiments"].get("waking") and actor not in org_experiments.due(db,now):
                    raise _SupportChanged("Study opportunity changed")
                org_experiments.sent(db,member(db,actor),now,brief_context,turn=key)
            cloud_presence.turn(db,actor,key,brief_context,lookup=lookup)
        from . import org_expenses
        org_expenses.bind(db,now,f"turn:{key}","ordinary",actor)
        if getattr(inputs,"primary_turn",None)==key:
            org_primary_history.begin(db,key,brief_context,exchange)
        db.execute("UPDATE org_turns SET status='working',charged=1,sent_at=? WHERE id=?", (now,key))
        if offer_lookup and not offered:
            from .cloud_provider import WITHOUT_LOOKUP
            return WITHOUT_LOOKUP
        if offer_infer and offered<2:
            from .cloud_provider import WITHOUT_INFER
            return WITHOUT_INFER


def _receipt(db, key, now, usage, status, result="", unspent=False, *, uncertain=False):
    # A lost lease or Stop suppresses the answer, never the usage. Replayed
    # callbacks cannot account a second time or change the terminal outcome.
    # Only a confirmed local response can explicitly return a zero-cost
    # receipt. Nonzero usage always wins over a conflicting refund flag.
    unspent = unspent and usage in (None, (0,0))
    inp, out = usage or (None,None)
    changed = db.execute("""UPDATE org_turns SET finished_at=?,input_tokens=?,output_tokens=?,
           charged=CASE WHEN ? THEN 0 ELSE charged END,
           status=CASE WHEN status IN ('preparing','working') THEN ? ELSE status END,
           result=? WHERE id=? AND finished_at IS NULL""", (now,inp,out,unspent,status,result,key))
    if changed.rowcount and not uncertain:
        # A superseded check ended before the next send. Even if its search
        # was paid, the answer is known unsent and needs no retry.
        org_dispatch.settle(db,key,now,completed=status=="completed" or (unspent and status=="superseded"))
    if usage is not None and not unspent:
        # A later provider callback can fill absent usage or a missing price
        # without reopening a settled turn, repeating it or changing its status.
        from . import cloud_usage
        cloud_usage.record(db,key,usage,now=now,late=not changed.rowcount)
    if changed.rowcount and status=="completed" and usage and not unspent:
        org_capacity.observe(db,key,now,0)
    if changed.rowcount and status=="failed" and not unspent:
        from . import org_improve
        org_improve.signal(db)


def _provider_delay(db, turn, now, wait):
    # Count only recent consecutive refusals of *background* work. The
    # existing receipts survive restarts. A successful send or a new Start
    # clears the streak. Never shorten a longer provider-specified delay.
    delay = max(10, wait)
    # Compare gaps between receipts, not total time since the first refusal.
    # Older reservations may finish last. Only terminal rows count.
    previous = db.execute("""SELECT t.charged,t.status,t.result,t.finished_at FROM org_turns t
        WHERE t.epoch=? AND t.id > (SELECT max(id)-64 FROM org_turns) AND t.finished_at IS NOT NULL
          AND t.status IN ('completed','failed')
        ORDER BY t.finished_at DESC,t.id DESC LIMIT 5""", (turn["epoch"],))
    later = now
    for row in previous:
        if (later-row["finished_at"] > 900 or row["charged"] or row["status"] != "failed"
                or row["result"] != _API_WAIT):
            break
        later = row["finished_at"]
        delay = min(300, delay*2)
    return max(wait, delay)


def _fail(path, key, now, message, *, wait=180, usage=None, unspent=False, member_only=False, uncertain=False,
          measured=None, preserve_agenda=False, wait_cause=None):
    with database(path,write=True) as db:
        turn = db.execute("SELECT * FROM org_turns WHERE id=?", (key,)).fetchone()
        if turn["finished_at"] is not None:
            return
        ctl = settings(db)
        if (ctl["enabled"] and ctl["epoch"] == turn["epoch"]
                and turn["status"] in ("working","preparing") and turn["deadline"]>now):
            # Pacing is recomputed at claim time. Never convert a long
            # background schedule into a provider outage for priority mail.
            hold = ctl["next_at"] if provider_hold(ctl,now) else 0
            if unspent:
                # No call made. A busy provider is not an employee failure.
                issue = ctl["issue"] if hold else message
                retry = max(hold, now + _provider_delay(db,turn,now,wait))
                db.execute("UPDATE org_control SET next_at=?,issue=?", (retry,issue))
                if issue == message == _API_WAIT:
                    # The shared backoff counts the original, fixed receipt. Keep
                    # just one diagnostic code without saving any exception text.
                    reason = next((code for code,text in _wait_reasons().items() if text == wait_cause),"")
                    db.execute("""CREATE TABLE IF NOT EXISTS org_unspent_wait(
                        id INTEGER PRIMARY KEY CHECK(id=1), turn INTEGER NOT NULL REFERENCES org_turns(id),
                        retry_at INTEGER NOT NULL, reason TEXT NOT NULL)""")
                    db.execute("INSERT OR REPLACE INTO org_unspent_wait VALUES(1,?,?,?)",(key,retry,reason))
            else:
                interruption = event(db,now,turn["member_id"],"interruption","Turn needs another look",message)
                db.execute("INSERT INTO org_counted_failures(event_id,turn_id) VALUES(?,?)", (interruption,key))
                if measured:
                    # Keep fixed rejection receipts for guidance and recurring-cause detection.
                    db.execute("""CREATE TABLE IF NOT EXISTS org_work_lengths(
                        turn INTEGER PRIMARY KEY REFERENCES org_turns(id), field TEXT NOT NULL,
                        measured INTEGER NOT NULL, maximum INTEGER NOT NULL)""")
                    db.execute("INSERT INTO org_work_lengths VALUES(?,?,?,?)",
                               (key,measured.label,measured.length,measured.limit))
                # A side review never owned the agenda. Keep even a new wake
                # arriving mid-request. Global backoff still applies.
                if not preserve_agenda:
                    from . import org_reviews
                    org_reviews.defer(db,turn["member_id"],now,now+900)
                if turn["member_id"]=="coordinator":
                    db.execute("UPDATE org_decision_queue SET retry_at=? WHERE attempt_id=?",(now+900,key))
                # Keep the member's natural retry and the three-failure stop.
                # A malformed work field does not impose a new provider hold
                # or replace an active one. On stop, show the deciding error.
                next_at = ctl["next_at"] if member_only else max(hold, now+max(30,wait))
                issue = message
                if member_only and ctl["failures"] < 2:
                    issue = ctl["issue"] if next_at > now else ""
                db.execute("""UPDATE org_control SET next_at=?,issue=?,failures=failures+1,
                    enabled=CASE WHEN failures>=2 THEN 0 ELSE enabled END,
                    version=version+(failures>=2),stopped_at=CASE WHEN failures>=2 THEN ? ELSE stopped_at END""",
                    (next_at,issue,now))
        _receipt(db,key,now,usage,"failed",message,unspent,uncertain=uncertain)
        if unspent and turn["charged"]:
            ctl = settings(db)
            # An earlier generation can release a reservation after a new Start.
            if ctl["enabled"] and ctl["issue"].startswith(("Daily limit reached","Spacing out turns",_SPACING,_RESERVED)):
                db.execute("UPDATE org_control SET next_at=0,issue=''")


def _decision(db, now, who, proposal, context):
    action = proposal["action"]
    if not action:
        return
    source=proposal.get("for_owner",0)
    if type(source) is not int or (source and source not in org_replies.questions(context)):
        raise ValueError("The staffing request did not match a current owner question.")
    key = who["id"]
    if who["rank"]=="staff":
        raise ValueError("Only managers can change the team.")
    reason = clean(proposal["reason"],500,"decision reason")
    if action=="organize":
        from . import org_assembly_review
        if (key!="coordinator" or not context.get("team_review") or
                not org_assembly_review.request(db,now)):
            raise ValueError("The current team is not available for review.")
        return "Aster requested a new review of the team and its reporting lines."
    if proposal.get("candidate") or action in ("refer","decline"):
        from . import org_candidates
        if action!="hire":
            return org_candidates.review(db,now,who,proposal,context)
    if action in ("coach","recognize"):
        target = member(db,proposal["member_id"])
        if target["parent_id"]!=key:
            raise ValueError("Reviews require a direct report.")
        heading = "Manager check-in" if action=="coach" else "Work recognized"
        event(db,now,key,action,heading,reason,peer=target["id"],notify=True)
        return f"{heading} · {target['name']}"
    if not settings(db)["staffing"]:
        raise ValueError("Team changes are disabled by the owner.")
    if action == "hire":
        role = roster._label(clean(proposal["role"],100,"new role"),"role",100)
        region = roster._label(proposal["region"],"audience focus",80) or who["region"]
        if any(r["role"].casefold()==role.casefold() and r["region"].casefold()==region.casefold()
               for r in db.execute("SELECT role,region FROM org_members WHERE active AND parent_id=?", (key,))):
            raise ValueError("A direct report already has that role and audience.")
        senior=proposal["rank"]=="expert"
        if proposal.get("candidate"):
            new = org_candidates.hire(db,now,who,proposal,context,role=role,region=region,reason=reason)
        else:
            new = hire(db,now,who,"staff" if senior else proposal["rank"],role=role,region=region,reason=reason)
        if senior:
            from . import org_reviews
            org_reviews.expert(db,key,new,now,reason)
        if not proposal.get("candidate"):
            remember(db,now,key,"team",who,"lesson",f"Why we added {member(db,new)['name']}",reason,"Hiring decision")
        return f"{member(db,new)['name']} joined as {role}."
    if action not in ("retire","replace"):
        raise ValueError("Unknown staffing decision.")
    target = member(db,proposal["member_id"])
    if target["parent_id"]!=key:
        raise ValueError("Only a direct manager can decide on this seat.")
    if target["reading_project"] is not None:
        # An opt-out is a choice, never a poor performance signal.
        from . import org_readers
        if org_readers.prior(db,target["id"]).get("outcome")=="passed" and action=="retire":
            retire(db,now,target,reason,False)
            return f"{target['name']} left the team."
        raise ValueError("A simulated participant can leave voluntarily. Their opinion is independent.")
    # A task or an owner DM is not a response to the manager's latest check-in.
    previous = db.execute("""SELECT c.id,c.created_at,(SELECT r.id FROM org_events r
            WHERE r.member_id=c.peer_id AND r.peer_id=c.member_id AND r.kind='handoff'
              AND r.reply_to=c.id AND r.unread=0 AND r.id>c.id
              AND EXISTS (SELECT 1 FROM org_chat_log l WHERE l.event_id=r.id AND l.thread LIKE 'pair:%')
              AND NOT EXISTS (SELECT 1 FROM org_held_events h WHERE h.event_id=r.id)
              ORDER BY r.id LIMIT 1) AS answered
        FROM org_events c WHERE c.member_id=? AND c.peer_id=? AND c.kind='coach'
        ORDER BY c.id DESC LIMIT 1""",(key,target["id"])).fetchone()
    if any(m.get("sender")=="owner" and m.get("kind")=="review"
           and m["title"]=="Review "+target["name"] for m in context["messages"]):
        raise ValueError("A review asks for an assessment. Report it before making a staffing change.")
    if (not previous or not previous["answered"] or now-previous["created_at"]<DAY
            or not org_replies.coaching_read(db,previous["answered"])
            or org_chat._held(db,now,[previous["id"],previous["answered"]])):
        raise ValueError("Hold a check-in, read the member’s reply and allow at least a day before changing the role.")
    successor=retire(db,now,target,reason,action=="replace")
    if successor:
        return f"{member(db,successor)['name']} took over from {target['name']}."
    return f"{target['name']} left the team."


def _complete_held(db,actor,key,ctl,now,context,usage,title,report,invited_through,*,resume_at=None,group_receipt=""):
    """A rejected proposal is a result for the request that caused this turn."""
    from . import org_reviews, org_spoken
    waiting=org_spoken.acknowledge(db,actor,now,context,key,report)
    group,_=org_replies.finish(db,now,member(db,actor),context,{},report,held=True,correction=group_receipt)
    if group_receipt:
        from . import org_review_links
        org_review_links.responses(db,context,report,group)
    org_chat.answer(db,actor,report,context.get("owner_followups",()))
    org_reviews.defer(db,actor,now,now+300)
    # finish settled only the routes in this turn. Keep the next due time
    # for every other room, including posts already queued at preparation.
    if (wake:=org_replies.next_wake(db,actor,now)) is not None:
        resume_at=min(resume_at if resume_at is not None else now+300,wake)
    # A retained DM may be the proposal itself. Only later arrivals
    # override the backoff for a rejected, unread proposal.
    if not waiting:
        waiting=bool(db.execute("""SELECT 1 FROM org_events WHERE member_id='owner'
            AND peer_id=? AND unread=1 AND id>?""",(actor,invited_through)).fetchone())
    db.execute("""UPDATE org_minds SET last_at=?,turns=turns+1,
               next_at=CASE WHEN ? THEN ? ELSE coalesce(?,next_at) END WHERE id=?""",
               (now,waiting,now,resume_at,actor))
    _complete_turn(db,ctl,key,now,usage,title)


def _staffing_target(context,result):
    """A legacy reply without a target cannot claim a batch of owner questions."""
    ids=org_replies.questions(context)
    source=result["management"].get("for_owner")
    if source is None and result["management"].get("candidate"):
        # Intake is independent of owner mail unless the reviewer identified an explicit request.
        return 0
    if source is None and len(ids)<2:
        return None
    return source if type(source) is int and source in ids else 0


_UNSENT_HANDOFF="I did not send the separate team message."


def _separate_attendance(db,actor,now,context,result,receipt,marked,*,unsent=None):
    """Keep attendance for a separate owner DM out of a staffing or mail receipt."""
    source=result.get("meet_request")
    if not receipt or context.get("group_request"):
        return False
    reserved={m["id"] for m in marked}
    selected=[m for m in context["messages"] if m["id"] not in reserved and m.get("kind")=="message"
              and m.get("sender")=="owner" and m.get("body") and not m.get("held_event")]
    if source:
        selected=[m for m in selected if m["id"]==source]
    elif result.get("meet_action")=="none" and result.get("meet_status"):
        # Earlier packets requested zero for status. If several questions
        # remain, leave them unread for their own turn instead of guessing.
        if len(selected)>1:
            return True
    else:
        return False
    if not selected:
        return False
    from . import org_attendance, org_delivery, org_review_links
    if unsent and selected[0]["id"] in unsent:
        receipt+=" "+_UNSENT_HANDOFF
        unsent.remove(selected[0]["id"])
    body=org_attendance.with_answer(receipt,{},dict(other_answer=_independent_answer(result)))
    org_delivery.acknowledge(db,actor,{"messages":selected},body,now=now)
    reply=event(db,now,actor,"progress","Meet attendance",body)
    org_chat.answer(db,actor,reply,selected)
    org_review_links.responses(db,context,reply,None)
    return True


def _staffing_held(db,who,key,ctl,now,context,usage,error,result,invited_through,attendance=None):
    """Give the owner the actual outcome, without filing a proposed change as a fact."""
    from . import org_attendance, org_delivery
    actor=who["id"]
    title="Staffing request held"
    # The whole proposal was rolled back. Keep this receipt independent of
    # the requested tools and of whether the member also asked for approval.
    outcome="The team is unchanged. Other proposed requests were not sent."
    text=f"{outcome} {error}"
    source=_staffing_target(context,result)
    owner=[m for m in context["messages"] if m.get("sender")=="owner"
           and m["kind"] in ("message","decision","review") and (source is None or source==m["id"])]
    if not attendance and result.get("meet_status") and result.get("meet_action")=="none":
        attendance=org_attendance.apply(db,actor,now,context,result)
    group=context.get("group_request")
    shared="The team is unchanged." if group else ""
    if attendance and not _separate_attendance(db,actor,now,context,result,attendance,owner):
        # Only the verified action and a distinct answer may survive rollback.
        # Don't forward the private staffing explanation to a group.
        extra=dict(other_answer=_independent_answer(result))
        if not group:
            text=org_attendance.with_answer(attendance+" "+text,{},extra)
        shared=org_attendance.with_answer(attendance+" The team is unchanged.",{},extra,limit=1200)
    org_delivery.acknowledge(db,actor,{"messages":owner},text,now=now)
    report=event(db,now,actor,"waiting",title,text)
    org_chat.answer(db,actor,report,owner)
    if group:
        # A nested check can also have owner priority. Only an actual owner
        # post earns a private personnel receipt, with no second assignment.
        db.execute("""INSERT OR IGNORE INTO org_chat_log(event_id,thread)
            SELECT ?,? WHERE EXISTS(SELECT 1 FROM org_events WHERE member_id='owner'
                AND kind='group' AND id IN (SELECT value FROM json_each(?)))""",
            (report,"dm:"+actor,compact(group["posts"])))
    event(db,now,actor,"returned",title,str(error))
    resume_at=None
    if owner or source is not None:
        # The request now has a final answer. Retry an overdue review independently,
        # but do not buy a five-minute retry for a completed staffing decision.
        # Agenda edits were rolled back with the proposal. Keep existing reminders.
        revisit=result["revisit_minutes"]
        resume_at=org_agenda.apply(db,who,now,revisit if type(revisit) is int else 60,
                                   observed=context.get("agenda",[]))
        if db.execute("SELECT 1 FROM org_events WHERE peer_id=? AND unread=1",(actor,)).fetchone():
            resume_at=now
    _complete_held(db,actor,key,ctl,now,context,usage,title,report,invited_through,
                   resume_at=resume_at,group_receipt=shared)


def _staged_receipt(result):
    """Only after successful staging, when another receipt displaces the report."""
    if (result.get("task") or {}).get("kind"):
        return "Task queued."
    if (result.get("steer") or {}).get("task_id"):
        return "Task direction queued."
    if (result.get("compute") or {}).get("action"):
        return "Compute request accepted."
    return ""


def _independent_answer(result):
    """Do not turn a copied proposal into confirmation of an action."""
    if result.get("other_answer_for")==0:
        return ""
    try:
        answer=clean(result.get("other_answer",""),2000,"additional answer",optional=True)
    except ValueError:
        return ""
    if answer and any(result.get(k,"").strip()==answer for k in ("report","group_reply")):
        return ""
    return answer


def _quotes_answer(question,answer):
    """Match complete words, versions and times even when final punctuation changes."""
    if not answer:
        return False
    private=" ".join(unicodedata.normalize("NFKC",answer).casefold().split())
    if not private:
        return False
    private=private.lstrip(' ¿¡«“"').rstrip(' .!?؟。»”"') or private
    # “No” is independent of “notes”. Neither “1” nor “2” is the value 1.2.
    before=r"(?<!\w)" if re.match(r"\w",private[0]) else ""
    after=r"(?!\w)" if re.match(r"\w",private[-1]) else ""
    if private[0].isdecimal():
        before+=r"(?<!\d[.,:‒–])"
    if private[-1].isdecimal():
        after+=r"(?![.,:‒–]\d)"
    return bool(re.search(before+re.escape(private)+after," ".join(question.casefold().split())))


def _separate_question(body,answer):
    """Keep an independent question separate from any draft of the action's status."""
    # Compare equivalent punctuation without changing the actual question.
    # Decimal points, versions, numeric ranges and times stay in one clause.
    normalized=unicodedata.normalize("NFKC",body)
    text=re.sub(r"(?<=\d)[.,:‒–](?=\d)","",normalized)
    return (len(text)>1 and text[-1] in "?؟"
            and not re.search(r"[.?!;:,‒–—―。؛؟،]|\s[‐-]+\s",text[:-1])
            and len(text.splitlines())==1 and not _quotes_answer(normalized,answer))


def _decision_status(result,correction,outcomes):
    """Only fixed outcomes can accompany a decision outside the private receipt."""
    parts=[]
    if correction:
        if (result.get("task") or {}).get("kind"):
            parts.append("No task started.")
        if (result.get("steer") or {}).get("task_id"):
            parts.append("Task direction held.")
        if (result.get("compute") or {}).get("action"):
            parts.append("No new compute run started.")
    for key,receipt,label in outcomes:
        # A refused execution also skips selected proposals. An idle study
        # is "none", an idle rollout is "", and the other choices use action.
        choice=result.get(key)
        selected=choice.get("action",True) if isinstance(choice,dict) else choice
        selected=bool(selected) and selected!="none"
        if isinstance(receipt,Held) or (correction and selected):
            parts.append(label+" held.")
    return " ".join(parts)


def _mail_delivery(context,delivery,result):
    """Keep private account receipts on their own questions, before advancing unread cursors."""
    pause=result.get("pause_grant") and not (result.get("signup") or result.get("correspondence"))
    # Both account offers may be declined. A separate execution and its
    # explicit answer still belong to just that owner's question.
    if not (pause or result.get("signup") or result.get("correspondence") or
            (result.get("other_answer_for") and _staged_receipt(result) and _independent_answer(result))):
        return delivery,{},set()
    from . import org_signup_returns
    ids=set(org_replies.questions(delivery))
    source=org_signup_returns.source(context,result) if result.get("signup") else 0
    other=ids-{source}
    # Account actions suppress outbound team messages, including a request
    # explicitly bound to another owner DM. Never send pre-execution claims.
    single=next(iter(ids)) if len(ids)==1 and (source in ids or result.get("correspondence")) else None
    unsent={m.get("for_owner",single) for m in result["messages"] if m.get("action")
            or m.get("attendance_for") or m.get("subject","").strip() or m.get("body","").strip()} & ids
    separate=set()
    if result.get("meet_status") or result.get("meet_action","none")!="none":
        # Leave this message for _separate_attendance and its own exact receipt.
        requested=result.get("meet_request")
        if requested in other and (result.get("signup") or len(ids)>1):
            separate.add(requested)
        elif not requested and result.get("signup") and result.get("meet_action")=="none":
            separate=other.copy()
    # Bind only to owner DMs in this packet. A receipt for a different
    # operation (including Meet) cannot settle an unrelated question.
    answer=_independent_answer(result)
    target=result.get("other_answer_for") if answer else None
    # A Meet request sharing the exact email or answer DM gets one receipt.
    shared=separate & {result.get("email_question")} & {result.get("meet_request")} if result.get("correspondence") else set()
    if target in separate and target==result.get("meet_request"):
        shared.add(target)
    separate-=shared
    remaining=other-separate
    email=set()
    if result.get("correspondence"):
        if "email_question" in result:
            email=remaining & {result["email_question"]}
        else:
            # Earlier replies knew only the registration, Meet and handoff
            # sources. Preserve the combined email reply when ambiguous.
            email=(remaining-unsent-{target}) or remaining
            if len(email)>1 and not answer and separate:
                # No source tells us which DM requested the mail. The
                # status alone cannot mark the rest of the batch read.
                email=set()
    answered=set()
    if answer:
        if target:
            answered=ids & {target}
        else:
            # Keep a combined Meet answer only if no other question
            # remains. An explicit handoff has its own outcome as well.
            free=remaining-email
            answered=(free-unsent) or free
            if not answered and (not separate or len(email)>1):
                answered=remaining
    # An independent registration cannot take the task receipt away from
    # an explicitly selected email question. Older turns have no selector.
    primary={source} if result.get("signup") else email
    if result.get("signup_question")==0 and result.get("email_question") in email:
        primary=email
    if pause:
        # A copied report is not a second answer. Keep that DM unread.
        # Older two-message replies may identify only the independent DM.
        primary=ids
        if "pause_question" in result:
            primary=ids & {result["pause_question"]}
        elif len(ids)==2 and result.get("other_answer_for") in ids:
            primary=ids-{result["other_answer_for"]}
    covered=primary | answered | email | unsent
    if not result.get("signup") and "email_question" not in result and not target:
        primary=covered
    messages=[m for m in delivery["messages"] if m["id"] not in ids or
              m["id"] in covered and m["id"] not in separate]
    # One receipt per set of matching outcomes, with no duplicate answers.
    outcomes={"email":email,"handoff":unsent,"answer":answered,"meet":shared}
    # Independent account actions leave the main report unbound. Keep a
    # refused task on the explicitly answered DM, never an inferred sibling.
    if target in answered and not source and not email:
        outcomes["task"]={target}
    extra={}
    for msg in messages:
        key=msg["id"]
        if key in other and key not in primary:
            parts=frozenset(label for label,requests in outcomes.items() if key in requests)
            extra.setdefault(parts,[]).append(msg)
    return dict(delivery,messages=messages),extra,unsent


def _append_task_answer(db,report_id,group_answer,answer):
    """Delivery can replace either receipt. Amend only the final bound chat answer."""
    from . import org_attendance
    key=group_answer or report_id
    row=db.execute("""SELECT body FROM org_events WHERE id=? AND
                   EXISTS(SELECT 1 FROM org_chat_answers WHERE report=?)""",(key,key)).fetchone()
    if not row or answer==row["body"] or answer in row["body"].splitlines() or row["body"].endswith((" "+answer,"\n"+answer)):
        return
    body=org_attendance.with_answer(row["body"],{},dict(other_answer=answer),limit=1200 if group_answer else 2000)
    if body!=row["body"]:
        db.execute("UPDATE org_events SET body=? WHERE id=?",(body,key))


def _finish(db, key, now, context, result, usage, observation, spec, trace=(), invited_through=0, *,
            revisions, early_improvement=False, inputs=None, identity=None, model=None):
    actor = _live(db,key,now,identity=identity,model=model)
    _check_context(db,now,context,revisions)
    who = member(db,actor)
    from . import org_checkins
    check_only = org_checkins.early(db,key)
    if check_only and not org_checkins.current(db,now,actor,context):
        # Another worker supplied the answer during inference. Keep the usage
        # receipt, with no stale handoff, learning, or change to the calendar.
        return _complete_turn(db,settings(db),key,now,usage,"Support request changed")
    # The original DM is still unread here. Check audience before accepting
    # its edit, under the same write lock as the answer and delivery cursor.
    private_note=bool(inputs and (inputs.private_views or inputs.private_lookup)) or result.get("private_note") is not None
    directory=private_note or bool(inputs and inputs.personal_views) or result.get("personal_account") is not None
    account=None
    if directory:
        from . import org_personal
        if not inputs or not inputs.personal_scope or not org_personal.worker_private(db,who,context,now):
            raise Interrupted()
        if result.get("private_question")==0:
            account=Held("No changes made. I couldn't match the private request to one message.")
        elif private_note:
            from . import org_private_notes
            account=org_private_notes.apply(db,who,context,result,now,inputs=inputs,records=inputs.private_records)
        else:
            account=org_personal.apply(db,who,context,result,now,inputs=inputs)
    from . import org_inboxes
    result=org_inboxes.coordinate(db,context,result,now)
    manager = who["rank"] != "staff"
    ctl = settings(db)
    title = clean(result["title"],125,"title")
    report = clean(result["report"],2000,"report")
    signal = result["signal"]
    plan = result["focus"]
    focus = clean(plan["step"] if isinstance(plan,dict) else plan,400,"next objective",optional=True)
    memory = result["memory"]
    if not isinstance(memory,dict):
        memory = clean(memory,1250,"personal lesson",optional=True)
    reader = bool(context.get("simulation"))
    passed = reader and not who["reading_project"] and result["reaction"]["outcome"]=="passed"
    # Apply an offered departure once, outside the savepoints for unrelated
    # changes. The same owner, occurrence and ordering checks still apply.
    from . import org_attendance
    departure=org_attendance.apply(db,actor,now,context,result) if result.get("meet_action")=="leave" else None
    staffing = manager and result["management"]["action"]
    if staffing:
        db.execute("SAVEPOINT managed_turn")
    proposal = result.get("improve_studio")
    if actor=="coordinator" and proposal and proposal.get("issue"):
        from . import org_improve
        receipt=org_improve.apply(db,who,now,proposal,context)
        if not receipt:
            if staffing:
                db.execute("RELEASE managed_turn")
            # No part of the proposed handoff is evidence that it happened.
            # Leave the inbox intact and avoid repeating this paid turn immediately.
            title = "Studio assignment held"
            failure="No job was created. Recheck the current permission, evidence and proposal before assigning."
            report_id=event(db,now,actor,"blocked",title,(departure+" " if departure else "")+failure)
            return _complete_held(db,actor,key,ctl,now,context,usage,title,report_id,invited_through,
                                  group_receipt=departure or "")
        report=f"Engineering received case #{receipt['case_id']} for a tested Studio patch.\n"+report
    declined = early_improvement and not (proposal and proposal.get("issue"))
    if who["reading_project"]:
        # An invited reading has no access to the member's routine or goals.
        next_at, focus, outlook = now, who["focus"], who["outlook"]
    else:
        returning = context.get("meet",{}).get("state")=="decide" and who["next_at"]>now
        returning = returning or (context.get("experiments",{}).get("task") and who["next_at"]>now)
        next_at = org_agenda.apply(db,who,now,result["revisit_minutes"],passed=passed,
                                   observed=context.get("agenda",[]),keep_routine=declined or check_only or returning)
    if not directory:
        org_inboxes.acknowledge(db,actor,now,context,result)
    elif result.get("email_plan") in ("manager","defer"):
        # Acknowledge only the explicit local choice, never unrelated inbox
        # notifications. Recheck the offer before confirming it to the owner.
        if not org_inboxes.acknowledge(db,actor,now,{"email_setup":context["email_setup"]},result):
            raise Interrupted()
    # Prose is written before the new reading is fetched. Only a calculation
    # actually supplied with that observation may cite it as its input.
    computed = spec and spec["kind"] in ("program","chart")
    links = work.sources(observation if computed else context.get("last_read",{}))
    action = dict(result.get("project",{}))
    project_choice = action.pop("attach_work",0)
    scoped = action.get("action") == "update" and org_coordination.brief(db,action.get("id"))
    storyboard = spec and spec["kind"]=="storyboard"
    media_submission = bool(storyboard and action.get("action") and (project_choice==-1 or spec["revision_of"]))
    if scoped:
        # A Marketing lead can finish a draft, never the brief. Keep every
        # existing assignment, evidence, revision and coordinator review check.
        if (actor == scoped["lead_id"] and scoped["phase"] == "marketing"
                and scoped["status"] == "active" and action["status"] == "done"
                and project_choice == -1 and spec and spec["kind"] in ("brief","design","storyboard","proposal")):
            action = dict(action,status="")
    if scoped or media_submission:
        # A new version supersedes the old preview. Commit it with the attachment.
        db.execute("SAVEPOINT brief_submission")
    # Acknowledge before saving new work so the original invitation keeps
    # its historical attachment. A held submission rolls this back as well.
    from . import org_delivery, org_projects, org_project_sources
    shown = org_projects.offered(db,actor,context["projects"]) if not reader and context.get("projects") else None
    retry = None
    delivery = context
    source=result.get("private_question") if directory else None
    if staffing in ("retire","replace"):
        source=_staffing_target(context,result)
    if source is not None:
        # A private or succession receipt replaces the whole report.
        # Keep other questions and their attachment cursors intact. Use the
        # full original context for staffing checks and all other actions.
        pending = set(org_replies.questions(context)) - {source}
        delivery = dict(context,messages=[m for m in context["messages"] if m["id"] not in pending])
    delivery,mail_answers,unsent=_mail_delivery(context,delivery,result)
    separate_email=any("email" in parts for parts in mail_answers)
    # Wait for the vote before advancing an unrelated owner's attachment cursor.
    # A held project already has a separate rollback and correction path.
    review_mail=[]
    if not (scoped or media_submission or staffing) and context.get("quality_inbox"):
        questions=set(org_replies.questions(delivery))
        review_mail=[m for m in delivery["messages"] if m["id"] in questions]
    early=(dict(delivery,messages=[m for m in delivery["messages"] if m not in review_mail])
           if review_mail else delivery)
    org_delivery.acknowledge(db,actor,early,report,decision=action,now=now)
    held = ""
    work_id = None
    try:
        if storyboard:
            links = work.story_sources(db,actor,spec,context,action,project_choice,links)
        work_id = work.save(db,now,who,spec,links,result["read"] if computed else "")
    except ValueError as error:
        if not media_submission:
            raise
        held = f"Project change not applied. {error}"
    failed_calculation = False
    project_id = changed_text = None
    if not held and action.get("action"):
        db.execute("SAVEPOINT project")
        try:
            context=org_project_sources.snapshot(db,context)
            project_before=db.execute("SELECT coalesce(max(id),0) FROM org_project_updates").fetchone()[0]
            if scoped and project_choice not in (0,-1):
                raise ValueError("Submit a new deliverable for this Studio assignment.")
            submission = work.attachment(db,context,project_choice,work_id)
            if not scoped and action["action"]=="update":
                card = next((p for p in context.get("projects",()) if p["id"]==action["id"]),None)
                if not card and not any(p["id"]==action["id"] for p in context.get("assigned",())):
                    raise ValueError("Review this project before updating it.")
                if (action["status"]=="done" and not submission
                        and (not card or card["work_id"] not in org_coordination.attachment_ids(context))):
                    raise ValueError("Review the current project submission before marking it done.")
            project_id = org_projects.apply(db,who,now,action,submission,context=context)
            if project_id and not scoped:
                changed_text=org_project_sources.recorded(db,project_id,project_before,actor)
        except ValueError as error:
            db.execute("ROLLBACK TO project")
            failed_calculation = isinstance(error,org_coordination.CalculationFailure)
            held = f"Project change not applied. {error}"
            event(db,now,actor,"returned","Project change held",str(error))
        finally:
            db.execute("RELEASE project")
    if scoped or media_submission:
        if held:
            db.execute("ROLLBACK TO brief_submission")
            retry = org_delivery.acknowledge(db,actor,delivery,report,decision=action,now=now,
                                             held=bool(scoped and not reader))
            work_id = None
            scratch = None
            if media_submission:
                links = []
            if scoped and failed_calculation:
                # A failed revision must not replace the last usable work.
                # Keep the private expression for this engineer to repair.
                scratch = work.save(db,now,who,dict(spec,revision_of=0),links,result["read"])
                db.execute("INSERT INTO org_brief_links VALUES(?,?,?)",
                           ("calculation:"+str(scoped["revision"]),scratch,scoped["project_id"]))
            event(db,now,actor,"returned","Studio submission held" if scoped else "Project change held",held,work_id=scratch)
        db.execute("RELEASE brief_submission")
    # Preserve the question for its actual decision maker before composing
    # the verified outcomes for the requester.
    delegation=(title,report) if signal in ("delegate","owner") else None
    team_receipt=""
    if staffing:
        try:
            if not held:
                team_receipt=_decision(db,now,who,result["management"],context)
                if staffing in ("retire","replace"):
                    # Succession depends on live reporting capacity. The roster's
                    # receipt replaces guesses about a vacancy or a successor.
                    title="Team change"
                    report=memory=team_receipt
                    result=dict(result,team_lesson=team_receipt,messages=[])
                    if delegation:
                        # The authored request is separate from the actual
                        # succession, which may include an automatic backfill.
                        label="Manager request · Verified roster · "+team_receipt
                        delegation=(label if len(label)<=125 else "Manager request · Check the current roster",delegation[1])
                else:
                    report=team_receipt+"\n"+report
        except ValueError as error:
            db.execute("ROLLBACK TO managed_turn")
            return _staffing_held(db,who,key,ctl,now,context,usage,error,result,invited_through,departure)
        finally:
            db.execute("RELEASE managed_turn")
    correction = None
    staged = task_answer = ""
    private_decision=bool(delegation and not context.get("group_request") and not context.get("decision_request")
                          and org_replies.questions(delivery))
    review_held = False
    pending_answer = None
    review_job = None
    if held and (task:=result.get("task") or {}).get("kind"):
        # A failed project signoff has no authority to start work. A separate
        # public proposal from the owner's DM can still await its own review.
        notice="No task started."
        if task["kind"]=="research" and task.get("targets"):
            notice="No research proposal was recorded. "+notice
            if (action.get("action")=="update" and action.get("status")=="done"
                    and not (scoped or media_submission or project_choice or spec or staffing or passed or reader)
                    and org_replies.questions(delivery) and not context.get("group_request")):
                from . import cloud_turn
                notice=cloud_turn.stage(db,who,key,now,context,result,trace=trace,proposal_only=True).detail
        held+=" "+notice
    if not held:
        if context.get("quality_inbox") or context.get("quality_followup"):
            from . import org_quality
            decision=result.get("quality") or {}
            if org_quality.review(db,who,now,context,decision):
                review_job=decision["task_id"]
            elif org_quality.attempted(context,decision,report):
                # Do not publish an approval, delegation or lesson when the
                # review ledger refused the vote. A blank vote simply defers.
                review_held=True
                # A refusal answers an explicit approval claim. It cannot
                # stand in for an unrelated private or directed group reply.
                # Hold the entire draft, then offer that question once more.
                group=context.get("group_request") or {}
                sources=([m["id"] for m in review_mail] or
                         (group["posts"] if group.get("owner") and not context.get("team_result") else []))
                if sources and not org_quality.attempted(context,{},report+" "+(result.get("group_reply") or "")):
                    pending_answer=sources[0]
                held="Studio could not record this review. Check the full evidence and criteria before deciding."
                result=dict(result,other_answer="",follow_up="",team_lesson="",messages=[])
                memory=""
        if not held and not passed:
            if "compute" in result or "task" in result or "steer" in result or "research_review" in result:
                from . import cloud_turn
                correction=cloud_turn.stage(db,who,key,now,context,result,trace=trace,inputs=inputs)
                if not correction:
                    staged=_staged_receipt(result)
            # Other private offers can request a separate answer even if the
            # member declined both mail and the optional execution slot.
            mail_question=("signup_offer" in context or "mail_choices" in context) and org_replies.questions(delivery)
            if not reader and (staged or correction or
                    (not staffing and ("task" not in result or private_decision or mail_question))):
                task_answer=_independent_answer(result)
            if correction:
                # The offer can expire while a different member commits a task.
                # Never circulate the planned launch as a completed action.
                held = correction.detail
                if result.get("signup") and result.get("signup_question")!=0:
                    held+=" No registration was queued."
                if result.get("correspondence") and result.get("email_question")!=0 and not separate_email:
                    held+=" No email was queued."
                result=dict(result,other_answer=held,follow_up="",team_lesson="",messages=[])
                memory=""
        if not held:
            org_growth.capture(db,who,now,context,work_id,project_id,result["read"],observation,
                               replay=spec.get("_replay") if spec else None)
        elif project_id:
            # The project change committed before the unrelated task or vote
            # was held. Record only its pinned, independent signoff.
            from . import org_signoffs
            org_signoffs.capture(db,who,now,project_id)
    if review_mail and not pending_answer:
        org_delivery.acknowledge(db,actor,{"messages":review_mail},held or report,decision=action,now=now)
    if held:
        # A proposed status change and its success claim must never outrun the board.
        focus,outlook=who["focus"],who["outlook"]
        title, report, signal = ("Review held" if review_held else
                                 "Task held" if correction else "Project change held"), held, "blocked"
        if correction and correction.state!="held":
            title,signal="Compute status","progress"
    if not held and actor=="coordinator":
        outcome = org_decisions.answer(db,now,context,result,review_job=review_job)
        if signal=="owner" and outcome=="escalate":
            signal = "blocked"  # The original question already carries Aster's escalation.
    elif held and context.get("decision_request"):
        db.execute("UPDATE org_decision_queue SET retry_at=? WHERE attempt_id=?",(max(now+300,next_at),key))
    # Give this exact packet one early correction. A repeated hold goes to
    # the owner once and keeps the original messages for a normal future turn.
    repeats = 0
    if retry:
        repeats = db.execute("""SELECT count(*) FROM org_events WHERE member_id=? AND reply_to=?
                              AND kind='blocked' AND title='Project change held'""",(actor,retry)).fetchone()[0]
        if repeats == 1:
            report += " Check the current assignment and send a correction or return the brief."
    from . import org_mailbox
    attendance=departure or (None if held and not correction else org_attendance.apply(db,actor,now,context,result))
    # A task refusal replaces other_answer for the task receipt only.
    attendance_result=dict(result,other_answer=task_answer) if correction else result
    reserved=any("answer" in parts for parts in mail_answers) or (
        result.get("other_answer_for") and result["other_answer_for"] in org_replies.questions(delivery))
    if reserved:
        attendance_result=dict(attendance_result,other_answer="")
    # A private receipt doesn't identify a sibling DM as an attendance question.
    attendance_context=delivery if directory and not result.get("meet_request") else context
    if _separate_attendance(db,actor,now,attendance_context,attendance_result,attendance,delivery["messages"],unsent=unsent):
        attendance=None
        if not reserved:
            task_answer=""
            result=dict(result,other_answer="")
    settled=set()
    mailbox=None if held else org_mailbox.request(db,actor,now,context,result,settled=settled)
    from . import org_skills, org_economy, org_routes, org_guides
    if not held:
        org_routes.choose(db,actor,now,context,result)
    from . import org_generated_tools
    executing = not held and (result.get("agent_tool") or result.get("skill"))
    with org_primary_history.tool_charges(db,executing and getattr(inputs,"primary_turn",None),actor):
        generated = None if held else org_generated_tools.apply(db,who,context,result,now,key,inputs)
        guide = None if held else org_guides.apply(db,who,context,result,now)
        skill = None if held else org_skills.apply(db,who,context,result,now,
            looked_up=inputs.skill_choices.get(actor,()) if inputs else ())
    contribution = None if held else org_economy.apply(db,who,context,result,now)
    experiment=None if held else org_experiments.apply(db,who,now,context,result)
    from . import org_access,org_operations,org_public,org_requests,org_correspondence,org_enrollment_signup
    pause=None if held else org_access.apply(db,who,context,result,now,key,inputs)
    post=None if held else org_public.apply(db,who,context,result,now)
    rollout=None if held else org_operations.apply(db,who,context,result,now)
    request=None if held else org_requests.apply(db,who,context,result,now)
    correspondence=None if held else org_correspondence.apply(db,who,context,result,now)
    registration=None if held else org_enrollment_signup.apply(db,who,context,result,now)
    from . import org_initiative
    proposal=None if held else org_initiative.apply(db,who,context,result,now,key)
    invitation=None
    if not held and result.get("propose_invitation"):
        from . import cloud_email_invites
        invitation=cloud_email_invites.propose(db,who,now,context,result)
    # Keep each private receipt paired with a fixed label safe for the decider.
    outcomes=(("study",experiment,"Study"),("public_post",post,"Public action"),
              ("rpc_rollout",rollout,"RPC rollout"),("service_request",request,"Service request"),
              ("signup",registration,"Registration"),("correspondence",correspondence,"Email"),
              ("pause_grant",pause,"Permission pause"),("repo_change",proposal,"Engineering proposal"),
              ("propose_invitation",invitation,"Invitation proposal"),
              ("agent_tool",generated,"Local tool"),
              ("guide",guide,"Guide"),("skill",skill,"Skill"),("economy",contribution,"Credit"))
    external=(pause,experiment,post,rollout,request,proposal,invitation,account)
    tools=(generated,guide,skill,contribution)
    if any(external) or correspondence or registration:
        # These actions have their own delivery/review path. Do not circulate
        # the model's pre-execution claim as an independent status receipt.
        answer=_independent_answer(result)
        if pause and not org_replies.questions(delivery):
            answer=""
        result=dict(result,messages=[],other_answer=answer)
    rejected=any(isinstance(item,Held) for item in (*external,correspondence,registration,*tools))
    if rejected:
        # An uncommitted action cannot be announced or passed on as knowledge.
        signal="blocked"
        focus,outlook=who["focus"],who["outlook"]
        result=dict(result,other_answer=_independent_answer(result),messages=[])
    decision_notice=""
    if delegation and (registration or correspondence or request or post or rollout or proposal) and not rejected:
        # A draft or queue entry can still be awaiting review or delivery.
        # Only the private action receipt can confirm what actually happened.
        if _separate_question(delegation[1],_independent_answer(result)):
            pending=[]
            if registration:
                pending.append("Registration queued, unverified")
            if correspondence:
                pending.append("Email delivery unconfirmed")
            if request or post or rollout or proposal:
                pending.append("Action unconfirmed")
            delegation=("Decision needed · "+" · ".join(pending),delegation[1])
        else:
            signal="blocked"
            decision_notice="I held the decision request because I couldn't separate it from the proposed action."
    elif private_decision and (rejected or correction):
        # Even a standalone question can assume the action succeeded. Keep the
        # author's question intact and place the actual outcome first.
        status=_decision_status(result,correction,outcomes)
        qualified=status+"\n\n"+delegation[1]
        if status and len(qualified)<=2000 and _separate_question(delegation[1],task_answer or _independent_answer(result)):
            delegation=("Decision needed",qualified)
            signal=result["signal"]
        else:
            decision_notice="I also held the decision request because I couldn't separate it from the proposed action."
    if signal=="delegate" and not org_decisions.enabled(db):
        signal = "owner"
    separate=[]
    if (registration or correspondence or correction or pause) and mail_answers:
        answer=task_answer if correction else _independent_answer(result)
        email_receipt="No email was queued." if correction else correspondence
        for parts,questions in mail_answers.items():
            prefix=" ".join(filter(None,(attendance if "meet" in parts else "",
                correction.detail if correction and "task" in parts else "",
                email_receipt if "email" in parts else "",_UNSENT_HANDOFF if "handoff" in parts else "")))
            text=answer if "answer" in parts else ""
            body=org_attendance.with_answer(prefix,{},dict(other_answer=text)) if prefix else text
            if body:
                separate.append((questions,body))
                unsent.difference_update(m["id"] for m in questions)
        if any("meet" in parts for parts in mail_answers):
            attendance=None
        if separate_email:
            correspondence=None
        if any("answer" in parts for parts in mail_answers):
            task_answer=""
            # On refusal this field now holds the task receipt, which can
            # still accompany a Meet status on the primary question.
            if not correction:
                result=dict(result,other_answer="")
    # Keep independent actions in their own ledgers. Only combine the
    # receipts when the owner requested both on the same message.
    if registration and correspondence:
        if result.get("email_question")==0:
            correspondence=None
        elif result.get("signup_question")==0 and result.get("email_question"):
            registration=None
    if correction and unsent:
        held=report=held+" "+_UNSENT_HANDOFF
    withheld=_UNSENT_HANDOFF if unsent and (registration or correspondence) else ""
    if signal not in ("delegate","owner"):
        delegation=None
    action_receipt=""
    receipts=(*external,correspondence,registration,*tools,withheld)
    other_receipts=(attendance,mailbox,*receipts)
    if any(other_receipts) or (staged and signal=="owner") or (team_receipt and (delegation or staged or held)):
        if not reader and not held:
            task_answer=_independent_answer(result)
        if held and departure:
            # An unrelated rejected action must not hide either outcome.
            result=dict(result,other_answer=held)
        team=team_receipt
        if team:
            # A combined turn cannot revive a guessed roster outcome via
            # the legacy report fallback or disclose staffing in a group.
            result=dict(result,other_answer=held or task_answer)
            if context.get("group_request"):
                team="Team action recorded."
        action_receipt=" ".join(filter(None,(staged,team,*other_receipts)))
        title=("Private notes" if private_note else "Private accounts" if account else "Permission pause" if pause else "Meet attendance" if attendance else "Inbox request" if mailbox else
               "Study decision" if experiment else "Project account" if post else "RPC rollout" if rollout else
               "Service request" if request else "Email" if correspondence else
               "Account registration" if registration else
               "Invitation proposal" if invitation else
               "Engineering proposal" if proposal else "Local tool" if generated else
               "Reference guide" if guide else "Shared tool" if skill else "Contribution" if contribution else "Team change")
        # A late return can still answer an independent question. Apply the
        # usual length and content checks without repeating a settled receipt.
        prefix=" ".join(filter(None,(staged,team,attendance,*receipts))) if settled else action_receipt
        if decision_notice:
            prefix+=" "+decision_notice
        report=org_attendance.with_answer(prefix,context,result,
                limit=1200 if context.get("group_request") else 2000).strip() or action_receipt
        memory=team_receipt if staffing in ("retire","replace") else ""
        result=dict(result,follow_up="",team_lesson=memory)
        if context.get("group_request"):
            result["group_reply"]=report
            # Independent answers to the group stay on its post.
            report=prefix
            if correction:
                # Held turns publish only this verified fallback. Retain the
                # execution outcome without sharing private task details.
                report+=" "+_decision_status(result,correction,outcomes)
    elif decision_notice:
        report+=" "+decision_notice
    from . import org_review_links
    org_review_links.bind_work(db,context,work_id,spec)
    if changed_text:
        org_project_sources.bind(db,context,changed_text)
    report_work = work_id
    decision_held=False
    if signal in ("owner","delegate"):
        try:
            report_work = work.attachment(db,context,result.get("decision_work",0),work_id)
        except ValueError as error:
            title,signal = "Decision held","blocked"
            decision_held=True
            report=" ".join(filter(None,(action_receipt or staged,str(error))))
            if context.get("group_request"):
                result["group_reply"]=report
            delegation = None
            report_work = None
            memory = ""
            result = dict(result,follow_up="",team_lesson="")
    event_title,event_body=delegation or (title,report)
    report_id = event(db,now,actor,"private_note" if private_note else "personal_account" if directory else signal,event_title,event_body,
                      attention=signal in ("owner","delegate") or repeats == 1,
                      sources=links,work_id=report_work,reply_to=retry or pending_answer)
    if directory:
        org_personal.isolate(db,report_id,delivery)
    elif inputs and inputs.conversation_view:
        inputs.conversation_view.isolate(db,report_id,delivery)
    if review_job is not None and signal in ("owner","delegate"):
        org_decisions.bind_review(db,report_id,review_job)
    if signal=="delegate":
        org_decisions.queue(db,now,report_id)
    followups=context.get("owner_followups",[])
    if settled and not attendance and (len(followups)>1 or report==mailbox):
        followups=[m for m in followups if m["event"] not in settled]
    chat_report=report_id
    if delegation and (action_receipt or correction or (private_decision and staged)
                        or (task_answer and not context.get("group_request")
                                           and (org_replies.questions(delivery) or followups))):
        private_report=report
        if not action_receipt and not correction:
            # Owner questions are already visible in this DM. Delegated ones
            # reach Aster separately and need their own local acknowledgement.
            if signal=="owner":
                private_report=task_answer
            elif staged:
                private_report=staged+"\n\n"+report
                # The decision has its own intact record. If space is tight,
                # keep the private answer instead of repeating the question.
                if len(private_report)+(len(task_answer)+2 if task_answer else 0)>2000:
                    private_report=staged
        chat_report=event(db,now,actor,"progress",title,private_report,sources=links,work_id=report_work)
        org_lineage.inherit(db,"event",report_id,chat_report)
    group_answer,group_hint=(None,None) if pending_answer else org_replies.finish(db,now,who,context,result,chat_report,held=bool(held),
                                               correction=report if correction or review_held or departure else "")
    if retry:
        org_chat.answer(db,actor,report_id,followups)
    elif not pending_answer:
        org_chat.mark_received(db,actor,context)
    failures=[]
    def failed_message(title,reason):
        event(db,now,actor,"returned",title,reason,reply_to=report_id if signal in ("owner","delegate") else None)
        failures.append(reason)
    recipients = {entry["id"] for entry in context["contacts"]}
    if not manager:
        recipients.intersection_update([who["parent_id"]])
    from . import org_setup, org_arrival_mail
    recipients.update(org_setup.recipients(db,who,context,inputs,now))
    # An unused private slot can still contain a schema-required contact ID.
    # It has no content to deliver and must not displace a real message.
    actions = 0
    agreed_here = []
    update=None
    for mail in (() if held else result["messages"]):
        if not mail.get("action") and not mail.get("attendance_for") and not mail["subject"].strip() and not mail["body"].strip():
            continue
        if actions >= 3:
            failed_message("Message limit reached",
                  "Only the first three message actions were processed. Send any remaining requests on a later turn.")
            break
        actions += 1
        if mail.get("action"):
            db.execute("SAVEPOINT group_chat")
            try:
                if mail in agreed_here:
                    # Only votes for the current membership revision and last
                    # post appear in votes. A changed room must go through dispatch.
                    from . import org_groups
                    room=mail["group_id"]
                    group=org_groups.groups(db,now,[room]).get(room)
                    if (group and actor in group["members"] and actor in group["votes"]
                            and not (group["held"] or group["last_held"] or group["pending"])):
                        continue
                posted=org_chat.dispatch(db,now,who,mail,context)
                if isinstance(posted,dict) and posted.get("event_id"):
                    from . import org_group_sources
                    org_group_sources.bind(db,context,posted,mail)
                if mail["action"]=="conclude_group" and posted:
                    agreed_here.append(mail)
            except ValueError as error:
                db.execute("ROLLBACK TO group_chat")
                failed_message("Group message held",str(error))
            finally:
                db.execute("RELEASE group_chat")
            continue
        recipient = mail["to"]
        if recipient=="owner" and manager and not reader:
            # Keep an FYI out of handoff routing. The private reply and any
            # decision need to exist first so an echo can be skipped safely.
            if update is None:
                update=mail
            continue
        if recipient not in recipients or not db.execute(
                "SELECT 1 FROM org_members WHERE id=? AND active",(recipient,)).fetchone():
            failed_message("Message stayed here","Choose a current contact from your reporting line.")
            continue
        try:
            attachment=work.attachment(db,context,mail.get("attach_work",0),work_id)
            if attachment and recipient in org_arrival_mail.external(db):
                raise ValueError("This contact can receive text only. Send a message without an attachment.")
            reply=org_replies.reply_target(context,mail)
            text=org_attendance.private_answer(db,actor,now,context,result,mail,attendance)
            reply=mail.get("attendance_for") or reply
            from . import org_agent_relay
            reply,destination=org_agent_relay.hosted_target(db,now,actor,recipient,mail,reply,attachment,context)
            org_replies.answering_check(db,actor,recipient,mail,reply)
            jobs=org_review_links.dependencies(db,context,mail,reply=reply,prior=True,attachment=attachment)
        except ValueError as error:
            failed_message("Message held",str(error))
            continue
        # Validate even a duplicate before recording a successful turn.
        subject = clean(mail["subject"],125,"subject",optional=True) or "Team message"
        if attachment:
            text = f"Work #{attachment}\n"+text
        # Independent checks can have identical automatically generated
        # answers. The attendance ID was validated against the recipient above.
        check=mail.get("attendance_for")
        if check is not None and db.execute("""SELECT 1 FROM org_events WHERE member_id=? AND peer_id=?
                AND kind='handoff' AND reply_to=? LIMIT 1""",(actor,recipient,check)).fetchone():
            failed_message("Already answered","This attendance check already has an answer.")
            continue
        prior=db.execute("""SELECT id FROM org_events WHERE member_id=? AND peer_id=?
                 AND kind='handoff' AND body=? AND work_id IS ? AND reply_to IS ? AND created_at>?
                 ORDER BY id DESC LIMIT 1""",(actor,recipient,text,attachment,reply,now-3600)).fetchone()
        if prior and (reply is not None or not org_replies.repeated_check(db,recipient,context,mail,prior[0])):
            failed_message("Already sent","This colleague already received that message. Add new information before following up.")
            continue
        # A ping-pong loop cannot take over another member's mailbox.
        count = db.execute("""SELECT count(*) FROM org_events WHERE member_id=? AND peer_id=?
                              AND unread=1""", (actor,recipient)).fetchone()[0]
        if count>=2:
            failed_message("Waiting on a reply","Two messages are already waiting with this person.")
            continue
        sent=event(db,now,actor,"handoff",subject,text,
                   peer=recipient,notify=destination is None,work_id=attachment,reply_to=reply)
        org_review_links.bind(db,sent,jobs)
        org_inboxes.record_support(db,context,recipient,sent)
        if destination:
            org_agent_relay.from_hosted(db,now,destination,sent,actor,recipient,reply,context,mail)
        else:
            org_replies.handoff(db,now,sent,actor,recipient,reply,context,mail)
    if failures:
        # The model wrote its report before delivery. Don't use a rejected
        # action as a fact in the owner's chat, a lesson or a reflection.
        title="Message delivery incomplete"
        report="I couldn't deliver every message. "+" ".join(dict.fromkeys(failures))
        receipt=action_receipt or staged or ("Team action recorded." if team_receipt and group_answer else team_receipt)
        if receipt:
            report=receipt+" "+report
        # An actionable question is the decision record itself. Keep its
        # wording and revision intact. The linked return records the failure.
        if signal not in ("owner","delegate") or chat_report!=report_id:
            db.execute("UPDATE org_events SET title=?,body=? WHERE id=?",(title,report[:2000],chat_report))
        elif private_decision and len(org_replies.questions(delivery))>1:
            # A decision by itself cannot confirm another DM's handoff.
            # Keep the reason private and the original decision intact.
            chat_report=event(db,now,actor,"progress",title,report[:2000],sources=links,work_id=report_work)
            org_lineage.inherit(db,"event",report_id,chat_report)
        if group_answer:
            # All linked follow-ups read this same event. Keep the delivery
            # details in the private receipt, even if the sender left the room.
            db.execute("UPDATE org_events SET body=? WHERE id=?",
                       ((receipt+" " if receipt else "")+
                        "I couldn't deliver every message, so I can't confirm the result.",group_answer))
        focus,outlook=who["focus"],who["outlook"]
        memory=None
        result=dict(result,team_lesson="")
    reports=[chat_report,report_id]
    if not retry and not pending_answer:
        # Bind once, after the outgoing messages have their final outcomes.
        messages=delivery["messages"]+followups
        for questions,body in separate:
            independent=event(db,now,actor,"progress","Additional answer",body)
            reports.append(independent)
            org_lineage.inherit(db,"event",report_id,independent)
            org_review_links.bind(db,independent,set(org_review_links.copied(db,context,body)))
            org_chat.answer(db,actor,independent,questions)
            messages=[m for m in messages if m not in questions]
        org_chat.answer(db,actor,chat_report,messages)
    if task_answer and (not action_receipt or correction or failures or decision_held):
        _append_task_answer(db,chat_report,group_answer,task_answer)
    elif not failures and group_answer:
        org_chat.suggest(db,group_answer,group_hint)
    elif (not failures and not held and not retry and not context.get("group_request") and result.get("follow_up")
          and report==result["report"].strip() and db.execute(
              "SELECT 1 FROM org_chat_answers WHERE report=?",(report_id,)).fetchone()):
        org_chat.suggest(db,report_id,result["follow_up"])
    if group_answer and not held:
        org_replies.settle_group(db,now,actor,context,group_answer)
    # Bind what was actually delivered, including quoted evidence that
    # survived a separate action being held or a message failing to send.
    org_review_links.responses(db,context,report_id,group_answer)
    if getattr(inputs,"primary_turn",None) and org_primary_history.commit(db,inputs.primary_turn,
            context,reports,group_answer,not (held or failures or rejected or pending_answer)):
        from . import org_primary
        org_primary.evaluate(db,inputs.primary_turn,chat_report,inputs.generated_tools)
    if chat_report!=report_id:
        org_review_links.responses(db,context,chat_report,None)
    if not held and not rejected and not failures and not who["reading_project"]:
        outlook = org_personality.apply(db,who,key,now,result["outlook"],reader=reader)
    if signal in ("owner","delegate") and not held and not failures:
        org_inboxes.record_notice(db,report_id,event_body)
        # A queued task has its own receipt and deadline. The original
        # owner question can still be answered independently of that task.
        if signal=="owner" and not (any(other_receipts) or staffing or pending_answer or retry):
            org_decisions.direct(db,now,report_id,context,result)
    if update and not (held or failures or rejected or correction or pending_answer):
        try:
            sent=org_chat.owner_update(db,now,who,context,update,work_id,reports=(chat_report,report_id))
            if sent and inputs and inputs.conversation_view:
                inputs.conversation_view.isolate(db,sent,delivery)
        except ValueError as error:
            # The optional message must never replace an independent answer.
            event(db,now,actor,"returned","Private update held",str(error))
    if not (held or failures or rejected or correction or pending_answer or directory):
        if result.get("peer") is not None:
            from . import org_peer_turns
            org_peer_turns.apply(db,who,context,result["peer"],now,key,inputs)
        if result.get("peer_restriction") is not None:
            from . import org_peer_review
            org_peer_review.apply(db,who,result["peer_restriction"],now,key,inputs.peer_view)
    # A repeated reflection or lesson can reuse a pre-existing notebook row.
    # Bind only notes first created by this turn, under the same write lock.
    boundary=None
    if not held and staffing not in ("retire","replace") and (memory or result.get("team_lesson")):
        boundary=db.execute("SELECT coalesce(max(id),0) FROM org_notes").fetchone()[0]
    reflection = None
    if memory and not held:
        if isinstance(memory,dict):
            from . import org_perspective
            reflection = org_perspective.record(db,who,key,now,memory,context,trace,reader=reader)
        else:
            reflection = remember(db,now,actor,"personal",who,"note",title,memory,"Personal reflection")
    org_recall.record(db,actor,key,context,now,trace,reflection,project_id=project_id)
    lesson = None
    if manager and not held and result["team_lesson"].strip():
        lesson = remember(db,now,actor,"team",who,"lesson",title,result["team_lesson"],"Team review")
    if not held and not rejected and not failures:
        from . import org_perspective
        origin=org_perspective.influence(db,actor,key,now,plan,trace,team_lesson=lesson,work=work_id)
        if boundary is not None:
            org_perspective.link_results(db,context,result,boundary,reflection,lesson,origin)
    if observation:
        event(db,now,actor,"reading",observation["title"],observation["body"],sources=work.sources(observation))
        next_at = min(next_at, now+120)
    if spec and spec["ok"] is False:
        next_at = min(next_at,now+300)
    if reader:
        from . import org_readers
        org_readers.record(db,who,now,context,result)
        if who["reading_project"]:
            org_projects.finish_reading(db,who,now,result["reaction"])
        if passed:
            org_projects.decline(db,who,now)
            # A pass covers remaining pages of the invitation and other mail
            # already on the desk. A new owner invitation can wake this reader.
            db.execute("""DELETE FROM org_delivery WHERE event_id IN
                       (SELECT id FROM org_events WHERE peer_id=? AND unread=1)""",(actor,))
            db.execute("""UPDATE org_events SET unread=0 WHERE peer_id=? AND unread=1
                          AND (member_id!='owner' OR id<=?)""",
                       (actor,invited_through))
            next_at = 253402300799
    # A retained packet cannot keep waking the same actor every five seconds.
    # New mail can still interrupt the wait, including an owner correction.
    ordinary = next_at
    cutoff = invited_through if retry or (directory and result.get("private_question")==0) else 0
    if retry:
        next_at = max(now+3600,ordinary) if repeats else min(now+900,ordinary)
    # Group cursors cover only posts actually supplied. Preserve directed
    # questions across a full page and arrivals during inference.
    from . import org_spoken
    voice_waiting = org_spoken.acknowledge(db,actor,now,context,key,chat_report)
    reply_at = org_replies.next_wake(db,actor,now)
    if reply_at is not None:
        next_at = min(next_at,reply_at)
    if (db.execute("SELECT 1 FROM org_events WHERE peer_id=? AND unread=1 AND id>?", (actor,cutoff)).fetchone()
            or pending_answer or voice_waiting
            or (not reader and org_inboxes.pending_invite(db,actor,now))):
        next_at = now
    review_at = now+REVIEW if manager and not declined and who["review_at"]<=now else who["review_at"]
    if manager and "review_cycle" in context:
        from . import org_reviews
        review_at=org_reviews.record(db,who,now,key,context,{} if held else result,review_at)
    if manager and not held:
        org_checkins.record(db,now,key,actor,context)
    if shown and not held and not failures:
        org_projects.presented(db,actor,shown)
    db.execute("""UPDATE org_minds SET last_at=?,focus=?,outlook=?,next_at=?,review_at=?,turns=turns+1,tool=?
        WHERE id=?""",(now,focus,outlook or who["outlook"],next_at,review_at,
                      compact(observation) if observation else who["tool"],actor))
    _complete_turn(db,ctl,key,now,usage,title)
    if retry and now < next_at < ordinary:
        return next_at, ordinary


def _complete_turn(db,ctl,key,now,usage,title):
    """Even a held proposal is a completed provider turn."""
    # An owner-directed success breaks a local failure streak even when
    # ordinary work is still paced. Keep the schedule itself intact.
    if ctl["failures"] and (not ctl["issue"] or ctl["issue"] in _PACING):
        db.execute("UPDATE org_control SET failures=0")
    # A sibling may have set a backoff or reached a limit while this turn
    # was in flight. Only a turn started after that hold can clear it.
    db.execute("""UPDATE org_control SET next_at=?,issue='',failures=0
                  WHERE next_at <= (SELECT started_at FROM org_turns WHERE id=?)""", (now+5,key))
    _receipt(db,key,now,usage,"completed",title)


def _hosted_scope(context, schema, *, capacity=False):
    from .cloud_turn import scope
    return scope(context,schema,capacity=capacity)


def process_one(swarm, *, clock=time.time):
    """Run one turn using only the provider selected for this organization."""
    if _shutdown(swarm):
        return False
    path = swarm.db_path
    now = int(clock())
    hosted_model = api_model(swarm)
    with database(path) as db:
        ctl = settings(db)
        if not _ready(db,ctl,now) or not _provider_current(db,swarm,hosted_model):
            return False
    from . import org_coding
    with database(path) as db:
        coding = (getattr(swarm,"org_cloud_engineering",False) is True
                  and org_coding.installed(db)
                  and db.execute("""SELECT 1 FROM org_coding WHERE status='queued'
                       OR (status IN ('working','testing','submitting') AND deadline<=?) LIMIT 1""",(now,)).fetchone())
    if coding:
        from . import org_builder
        if org_builder.process(swarm,clock):
            return True
    with database(path,write=True) as db:
        if not _provider_current(db,swarm,hosted_model):
            return False
        claim = _claim(db,now,swarm=swarm,hosted_model=hosted_model)
        if not claim:
            return False
        calendar_review=claim[3] if len(claim)>3 else None
        from . import org_primary
        profile=org_primary.resolve(db,swarm,claim[1],now)
        # Credentials can rotate between ranking candidates and preparing a packet.
        if isinstance(profile,org_primary.Selection) and not profile.available:
            _receipt(db,claim[0],now,None,"superseded",profile.reason,unspent=True)
            return False
        org_primary.bind(db,claim[0],profile)
        if profile and profile.model!=hosted_model:
            claim=(claim[0],claim[1],profile.model)
            db.execute("UPDATE org_turns SET model=? WHERE id=?",(profile.model,claim[0]))
        # Retain the reason for an early wake across the preparation boundary.
        chosen=member(db,claim[1])
        from . import org_pods
        pod=org_pods.open_turn(db,swarm,claim[0],claim[1],chosen["sector"],claim[2],clock,profile=profile)
        study_wake=(chosen["next_at"]>now and not 0<chosen["review_at"]<=now
                    and chosen["id"] in org_experiments.due(db,now))
        # Event and notebook IDs distinguish arrivals even in the same second.
        claimed_through=db.execute("""SELECT coalesce((SELECT max(id) FROM org_events),0),
                                           coalesce((SELECT max(id) FROM org_notes),0)""").fetchone()
    return _run_pod(pod,swarm,clock,now,hosted_model,profile,study_wake,claimed_through,calendar_review)


def _run_pod(pod,swarm,clock,now,hosted_model,profile,study_wake,claimed_through,calendar_review):
    """One isolated member context, sharing the scheduler's existing accounting and tools."""
    path=swarm.db_path
    identity=pod.identity
    key,actor,model=pod.turn,identity.actor,pod.model
    usage = None
    looked_up = False
    recording = selection = None
    public_reviews = ()
    phase = "preparing the turn"
    try:
        if calendar_review:
            # Independent private review. No work, group, lookup or attendance
            # actions, and no change to any outstanding assignment or alarm.
            from . import org_primary
            with database(path) as db:
                who=pod.current_member(db)
                effort=db.execute("SELECT effort FROM org_reasoning WHERE turn_id=?",(key,)).fetchone()[0]
                packet,schema,instructions=calendar_review.request(who,now)
                internal=dict(packet,contacts=list(brain._contacts(db,who,[]).values()))
            inputs=org_lineage.Inputs()
            if isinstance(profile,org_primary.Selection):
                inputs.primary_turn=key
            inputs.calendar_current=lambda db,at: calendar_review.current(db,swarm,pod.current_member(db),at)
            if profile:
                inputs.member_route=lambda db,at: org_primary.current(db,swarm,actor,at,profile)
            def send_review():
                return _sending(path,key,clock,identity=identity,turn_model=model,brief_context=internal,
                    inputs=inputs,claimed_through=claimed_through,exchange=calendar_review,
                    swarm=swarm,revisions={},hosted_model=hosted_model)
            result,usage=pod.request(key)("organization_turn",model,packet,schema,instructions,
                output_tokens=getattr(calendar_review,"output_tokens",600),timeout=230,
                effort=effort,before_send=send_review)
            if not contract._matches(result,schema):
                raise ValueError("Invalid review response.")
            with database(path,write=True) as db:
                ended=int(clock())
                if (_live(db,key,ended,identity=identity,model=model)!=actor
                        or not _provider_current(db,swarm,hosted_model) or not inputs.current(db,ended)):
                    raise Interrupted()
                calendar_review.finish(db,who,packet,ended,result)
                if getattr(inputs,"primary_turn",None):
                    org_primary_history.delivered(db,inputs.primary_turn)
                _complete_turn(db,settings(db),key,ended,usage,getattr(calendar_review,"title","Private calendar review"))
            return True
        with database(path) as db:
            # A reporter can refresh between claiming and opening this snapshot.
            # Judge availability against the preparation time, keeping the
            # original claim boundary for concurrent owner messages.
            now = max(now,int(clock()))
            who = pod.current_member(db)
            reasoning = tuple(db.execute("SELECT effort,reason FROM org_reasoning WHERE turn_id=?", (key,)).fetchone())
            effort = reasoning[0]
            # A pass covers all invitations waiting at the start, including subsequent pages.
            invited_through = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            trace = []
            index = getattr(swarm,"org_index",None)
            early_improvement = False
            from . import cloud_context, cloud_media, org_primary
            primary=isinstance(profile,org_primary.Selection)
            browse=(not primary or profile.lookup) and cloud_context.available(db,swarm,who,now)
            # Decide what to recall before recording sources or granting reply targets.
            history=not primary or profile.context=="full"
            context, schema, instructions = brain.prepare(db,who,swarm.catalog,now,
                            index=index,trace=trace,media=cloud_media.window(path,db,actor),browse=browse,
                            include_history=history,staff_direction=True)
            from . import cloud_turn, cloud_tools, org_routes
            available,offer_lookup = cloud_turn.offer(db,swarm,who,now,context,schema,browse=browse)
            routes=org_routes.offer(db,swarm,who) if offer_lookup else ()
            instructions += available
            from . import org_checkins
            support = org_checkins.early(db,key)
            if support and not context.get("team_check"):
                raise Interrupted()
            from . import org_attendance
            if (actor=="coordinator" and not study_wake and who["next_at"]>now and not 0<who["review_at"]<=now
                    and "decision_request" not in context and not context.get("skill_review")
                    and not support and actor not in org_attendance.due(db,now)):
                # Early turns need a still-current decision or improvement offer.
                if "improve_studio" not in schema["properties"]:
                    raise Interrupted()
                early_improvement = True
            instructions += _repair_hint(db,actor,key)
            inputs = org_lineage.Inputs()
            inputs.prepare(db,now,context,trace)
            if primary:
                inputs.primary_turn=key
                inputs.delegate_inference=profile.delegate
            if profile:
                inputs.member_route=lambda db,at,pin=profile: org_primary.current(db,swarm,actor,at,pin)
            instructions+=org_replies.offer(db,who,now,context,schema,inputs,browse=offer_lookup)
            if profile:
                instructions+=org_primary.offer(db,profile,context,schema)
            instructions+=cloud_tools.private_dialogue(db,who,now,context,inputs,trace,browse=offer_lookup,
                                                        include_history=history)
            if offer_lookup:
                # Group requests and reported checks now have their audience.
                from . import org_access
                instructions+=org_access.offer(db,who,context,schema,now)
            instructions+=org_attendance.offer(db,actor,now,context,schema)
            from . import org_mailbox
            instructions+=org_mailbox.offer(db,who,context,schema)
            if "inbox_for" in schema["properties"]:
                schema["properties"]["other_answer"]={"type":"string"}
                instructions+=("\nIf requesting an inbox, put any answer to other questions in other_answer. "
                               "In a group it must be suitable for the group. Otherwise leave it empty.")
            if "other_answer" in schema["properties"] and {"task","compute","steer"} & schema["properties"].keys():
                instructions+=("\nWith a task, compute or steering request, use other_answer only for an independent "
                               "answer in this chat. For group_request it goes to the group. Keep status claims out.")
            if (context.get("group_request",{}).get("owner") if context.get("group_request") else
                    context.get("owner_followups") or any(m.get("sender")=="owner" and m.get("body")
                    and m.get("kind")=="message" for m in context["messages"])):
                schema["properties"]["follow_up"]={"type":"string"}
                instructions+=org_chat.QUESTION
            from . import org_sessions, org_quality
            org_sessions.recall(db,who,now,context,inputs)
            instructions+=org_quality.offer(db,who,now,context,schema,inputs)
            instructions+=org_experiments.offer(db,who,now,context,schema,inputs=inputs)
            from . import org_operations,org_public,org_requests,org_correspondence,org_enrollment_signup
            for capability in (org_operations,org_public,org_requests,org_correspondence,org_enrollment_signup):
                instructions+=capability.offer(db,who,context,schema,now)
            if getattr(swarm,"org_cloud_engineering",False):
                from . import org_initiative
                instructions+=org_initiative.offer(db,who,context,schema,now)
            if actor=="coordinator":
                from . import cloud_email_invites
                instructions+=cloud_email_invites.offer(db,who,now,context,schema)
            if any(key in schema["properties"] for key in ("service_request","public_post","rpc_rollout","study","correspondence","signup","repo_change","pause_grant","propose_invitation")):
                schema["properties"].setdefault("other_answer",{"type":"string"})
                instructions+="\nUse other_answer for independent answers separate from the proposed action."
            if {"signup","correspondence","pause_grant"} & schema["properties"].keys() and len(ids:=org_replies.questions(context))>1:
                schema["properties"]["other_answer_for"]={"type":"integer","enum":[0,*ids]}
                instructions+=("\nSet other_answer_for to the exact owner DM ID answered by other_answer, "
                               "even if it also requests an action. Use 0 for no answer.")
                if "correspondence" in schema["properties"]:
                    schema["properties"]["email_question"]={"type":"integer","enum":[0,*ids]}
                    instructions+=" Set email_question to the owner DM ID requesting correspondence, or 0 for none."
                if "pause_grant" in schema["properties"]:
                    schema["properties"]["pause_question"]={"type":"integer","enum":[0,*ids]}
                    instructions+=" Set pause_question to the owner DM ID requesting this permission pause, or 0 for none."
            if study_wake and not (support or any(context.get(k) for k in ("messages","voice_request",
                    "group_request","review_cycle","decision_request","meet","owner_followups"))):
                if not context.get("experiments",{}).get("task"):
                    raise Interrupted()
                context["experiments"]["waking"]=True
            # Match only after source filtering, group routing and scheduled work selection.
            if "skill" in schema["properties"]:
                from . import org_skills
                org_skills.select(db,who,context,now)
            from . import org_reference_sources
            public_reviews=org_reference_sources.observe_public(db,inputs,context.get("post_reviews",()))
            inputs.observe_skills(context)
            for source in ("skills","skill_review","my_skills","skill_measurements"):
                org_reference_sources.observe(db,inputs,"skill",context.get(source,()))
            # The filtered trace includes recalled notes whose IDs stay out of the prompt.
            inputs.note_ids = [ref for family,ref,*_ in trace if family=="note"]
            revisions = _project_revisions(db,context)
            from . import org_contributor
            exchange=None if support or study_wake else org_contributor.prepare(db,swarm,who,context,now)
            if exchange:
                offer_lookup=False
            # Only list work still visible after all source and role checks.
            instructions += brain.revision_choices(db,actor,context,schema)
            images = cloud_media.previews(path,context)
            if images:
                from . import cloud_understand
                def current_media(db,at):
                    _live(db,key,at,identity=identity,model=model)
                    _check_context(db,at,context,revisions)
                    return (not _shutdown(swarm) and _provider_current(db,swarm,hosted_model)
                            and inputs.current(db,at))
                selection=cloud_understand.plan(db,swarm,actor,key,clock,images,model,current_media)
                recording,images=selection.recording,selection.images
                instructions+=selection.guidance
                if recording:
                    offer_lookup=False # Hosted video cannot share a turn with client tools.
            if any(not i.withheld for i in images) and not recording:
                instructions += ("\nUse attached previews with their matching messages. Video frames are samples "
                                 "without sound. Say when you need more detail.")
            if not exchange:
                # Wait for group routing, staff checks and the final tool allowance.
                from . import org_candidates, org_personal
                from . import org_generated_tools
                instructions+=org_generated_tools.offer(db,who,context,schema,inputs,now,lookup=offer_lookup)
                instructions+=org_candidates.offer(db,now,who,context,schema)
                if actor=="coordinator" and "management" in schema["properties"]:
                    from . import org_assembly_review
                    if org_assembly_review.available(db):
                        context["team_review"]=True
                        actions=schema["properties"]["management"]["properties"]["action"]["enum"]
                        if "organize" not in actions:
                            actions.append("organize")
                        instructions+=("\nYou also manage onboarding. Use management.action=organize when a new "
                                       "team review is useful. You'll see qualifications, reporting lines and verified "
                                       "contributions and can change assignments then. New applications prompt their own review.")
                instructions+=org_personal.offer(db,who,context,schema,now,worker=inputs,browse=offer_lookup)
                from . import org_calendar_updates
                instructions+=org_calendar_updates.offer(db,swarm,who,context,inputs,now)
                if inputs.personal_scope and (records:=pod.notes()) is not None:
                    from . import org_private_notes
                    inputs.private_records=records
                    instructions+=org_private_notes.offer(db,who,context,schema,now,records=records,
                                                          worker=inputs,browse=offer_lookup)
                if not (support or study_wake or early_improvement or recording or images):
                    from . import org_peer_access, org_peer_dialogue, org_peer_turns
                    instructions+=org_peer_turns.offer(db,who,context,schema,inputs,now,key,browse=offer_lookup)
                    # A private DM can suppress the board prompt even though
                    # the member still has access to the linked task.
                    if offer_lookup and (actor=="coordinator" or context.get("projects") or
                                         org_peer_access.installed(db) and org_peer_access.active(db)):
                        instructions+=org_peer_dialogue.offer(db,who,context,inputs,now)
        phase = "checking the reply format"
        from .agent_core import Step, Turn
        from .agent_hosted import Hosted
        turn = Turn(Step(key))
        def before_send(turn_model=model):
            return _sending(path,turn.key,clock,identity=identity,turn_model=turn_model,
                     brief_context=context,inputs=inputs,lookup=turn.continued,
                     claimed_through=claimed_through,exchange=exchange,
                     offer_lookup=offer_lookup and (not turn.continued or adapter.another_batch),
                     offer_infer=offer_lookup and not turn.continued,
                     swarm=swarm,revisions=revisions,early_improvement=early_improvement,
                     hosted_model=hosted_model)
        packet = context
        if exchange:
            packet,schema,instructions=exchange.request()
        def checkpoint(step,action,usage,observation):
            return cloud_tools.continuation(swarm,step,clock,action,usage,who,context,
                                            revisions,inputs,trace,reasoning=reasoning,reply=observation)
        adapter=Hosted(pod,before_send,checkpoint,packet,schema,instructions,
                       effort,images,recording,routes,offer_lookup,exchange=bool(exchange))
        try:
            result=turn.run(adapter)
        finally:
            # An exception can land after a charged helper and before the next send.
            # Report against the step that still owns the slot.
            key,usage,looked_up=turn.key,turn.usage,turn.continued
        if exchange:
            with database(path,write=True) as db:
                ended=int(clock())
                if (_live(db,key,ended,identity=identity,model=model)!=actor or not _provider_current(db,swarm,hosted_model)
                        or not inputs.current(db,ended)
                        or not exchange.finish(db,swarm,actor,ended,key,result)):
                    raise Interrupted()
                if primary:
                    org_primary_history.delivered(db,inputs.primary_turn)
                _complete_turn(db,settings(db),key,ended,usage,"Community exchange")
            return True
        # A daemon drain stops new sends. Owner Stop, lease expiry and changed
        # inputs still fence the commit of a reply already paid for.
        if inputs.conversation_view:
            result=inputs.conversation_view.reply(result)
        elif (inputs.personal_views or inputs.private_views or inputs.private_lookup or result.get("personal_account") is not None
                or result.get("private_note") is not None):
            result=org_personal.private_reply(who,result,inputs=inputs)
        with database(path) as db:
            _live(db,key,int(clock()),identity=identity,model=model)
        phase = "checking a reading"
        observation = work.observe(swarm,who,result["read"],result["reference"],int(clock()))
        if observation:
            observation["observed_at"] = int(clock())
        with database(path) as db:
            _live(db,key,int(clock()),identity=identity,model=model)
        phase = "checking the deliverable"
        spec = work.prepare(result["deliverable"],observation)
        from . import org_repairs
        org_repairs.prepare(path,actor,spec)
        phase = "checking the member's proposed changes"
        with database(path,write=True) as db:
            ended = int(clock())
            if recording and not recording.available(db,ended):
                raise Interrupted()
            if selection:
                selection.finish(db)
            from . import org_directory
            if (result.get("meet_action")=="leave" and "meet" in context and inputs.personal_scope
                    and (inputs.calendar_current and not inputs.calendar_current(db,ended)
                         or "email" in context["you"] and context["you"]["email"]!=org_directory.email(db,actor))):
                # A changing display must not veto an owner's departure. Discard the
                # entire proposal. Only the separately verified leave receipt survives.
                _live(db,key,ended,identity=identity,model=model)
                # Verification and disconnect also change the member's displayed email.
                # Keep the owner message, role, source and lease checks intact.
                profile={k:v for k,v in context["you"].items() if k!="email"}
                _check_context(db,ended,dict(context,you=profile),revisions)
                if not inputs.current(db,ended,departure_only=True):
                    raise Interrupted()
                from . import org_delivery
                receipt=org_attendance.apply(db,actor,ended,context,result)
                text=receipt+" "+org_lineage.CALENDAR_CHANGED
                title="Meet attendance"
                # Match apply's legacy single-message default. Keep sibling DMs unread.
                questions=org_replies.questions(context)
                source=result.get("meet_request",min(questions,default=None))
                owner=[m for m in context["messages"] if m["id"]==source and source in questions]
                org_delivery.acknowledge(db,actor,{"messages":owner},text,now=ended)
                report=event(db,ended,actor,"progress",title,text)
                org_chat.answer(db,actor,report,owner)
                _complete_held(db,actor,key,settings(db),ended,context,usage,title,report,invited_through,
                               resume_at=ended if owner and len(questions)>1 else None)
                return True
            with inputs.recording(db,ended,actor=who["id"]):
                # Preserve the IDs of the chat excerpts selected for this turn
                # only during commit. Do not put private bookkeeping on the wire.
                if inputs.episodes and context.get("earlier_studio"):
                    shown=context["earlier_studio"]
                    context=dict(context,_chat_sources=[row for row in inputs.episodes[1].get("chat",())
                                 if any(i.get("text")==row["text"] for i in shown)])
                if inputs.dialogue_views:
                    from . import org_review_links
                    context=org_review_links.with_dialogue(context,inputs.dialogue_views)
                if inputs.reference_sources:
                    context=dict(context,_reference_sources=org_reference_sources.relay(inputs))
                recovery = _finish(db,key,ended,context,result,usage,observation,spec,trace,
                                   invited_through,revisions=revisions,early_improvement=early_improvement,
                                   inputs=inputs,identity=identity,model=model)
                if not exchange:
                    org_calendar_updates.acknowledge(db,actor,ended,context)
            if recovery:
                # Recording consumed the prior wake. An archive or reassignment
                # can now cancel this correction without advancing ordinary work.
                db.execute("INSERT OR REPLACE INTO org_brief_wakes VALUES(?,?,?)",(actor,*recovery))
    except _SupportChanged as exc:
        with database(path,write=True) as db:
            _receipt(db,key,int(clock()),None,"superseded",str(exc) or "Support request changed",unspent=True)
    except Interrupted:
        with database(path,write=True) as db:
            for post in public_reviews:
                org_public.hold_changed(db,post)
            # A sibling's provider error can stop the team without advancing
            # the epoch. A paid lookup can also be interrupted before its
            # guard moves to the follow-up. Neither permits an implicit retry.
            # Once an original left Studio, a reduced preview-only answer
            # is a different request. Require an explicit Resume to try again.
            hold = (looked_up or bool(recording and recording.claimed)
                    or _shutdown(swarm) or not settings(db)["enabled"])
            _receipt(db,key,int(clock()),usage,"interrupted",uncertain=hold)
    except StepError as exc:
        unspent = exc.unspent and exc.usage is None
        from .cloud_provider import SAFE_ERRORS, _RATE
        consumed=bool(recording and recording.claimed)
        if recording and unspent and str(exc)==cloud_understand.ERROR:
            # Failure before inference is local to this message. Do not
            # pause other members, count a failure or replay this upload.
            with database(path,write=True) as db:
                _receipt(db,key,int(clock()),None,"failed",str(exc),unspent=True,uncertain=True)
            return True
        if str(exc)==_RATE:
            # Shared pacing is independent of a member's failure streak.
            # Retain a charged send even if the service omitted its receipt.
            with database(path,write=True) as db:
                _receipt(db,key,int(clock()),exc.usage,"failed",_RATE,unspent=unspent,uncertain=consumed)
            return True
        cause = str(exc) if str(exc) in SAFE_ERRORS else "Hosted API failed to return a usable reply."
        waiting = _API_WAIT
        if not unspent and exc.usage is None:
            cause += " Token usage was not reported."
        _fail(path,key,int(clock()),waiting if unspent else cause,
              wait=exc.wait or 60,usage=exc.usage,unspent=unspent,preserve_agenda=bool(calendar_review),
              uncertain=exc.uncertain or looked_up or consumed,wait_cause=cause)
    except (ValueError,TypeError,KeyError,RecursionError) as exc:
        # Never copy model or inbox text into logs or status.
        from .org_store import TextLengthError
        reason = _REJECTIONS.get(str(exc), f"Validation failed while {phase}.")
        measured=(exc if phase=="checking the deliverable" and isinstance(exc,TextLengthError)
                  and str(exc) in _WORK_FORMAT else None)
        LOG.warning("Turn %d rejected (%s). %s",key,type(exc).__name__,reason)
        _fail(path,key,int(clock()),f"Turn rejected. {reason} No changes applied.",usage=usage,
              member_only=phase=="checking the deliverable" and str(exc) in _WORK_FORMAT,
              uncertain=looked_up or bool(recording and recording.claimed),measured=measured,
              preserve_agenda=bool(calendar_review))
    except Exception:
        _fail(path,key,int(clock()),"Worker interrupted. Check Remote work before retrying.",
              usage=usage,uncertain=True,preserve_agenda=bool(calendar_review))
        raise
    return True
