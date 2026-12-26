"""Voluntary commitments and management judgments on existing peer opportunities.

The board owns visibility, signed receipts and any exclusive reservation. This
log cannot move a member, close the underlying opportunity or award credit.
"""
from collections import defaultdict

import json

from . import org_peer_access as access, org_store as store, peer_participation as participation
from .agent_store import digest, encode


_ASSIGNMENT_STEPS = ("accept", "decline", "submit", "update")


def lease_event(board,entry,lease,until):
    """An existing committed reservation carries its own deadline, not a timer."""
    from . import org_coord_events
    scope=board.scope
    audience={}
    for actor in {scope.actor,entry["actor"]}:
        if placed:=org_coord_events.placement(scope.db,actor,scope):
            audience[placed["id"]]=digest([lease,scope.seat(actor).grant])
    if audience:
        org_coord_events.emit(scope.db,scope.now,scope.actor,"work.lease","work:"+str(entry["id"]),until,
                              dict(until=until),audience)


def lease_visible(db,now,applicant,payload,pin,*,scope=None):
    from . import org_coord_events
    if not access.installed(db,"org_peer_claims"):
        return False
    actor=applicant["member"]
    scope=scope or access.Scope(db,now,actor)
    placed=org_coord_events.placement(db,actor,scope)
    if not placed or placed["id"]!=applicant["id"]:
        return False
    entry=int(payload["object"].removeprefix("work:"))
    row=db.execute("""SELECT e.actor author,e.seat,e.goal,e.circle,e.state,c.actor,c.grant,c.lease,c.until
        FROM org_peer_entries e JOIN org_peer_claims c ON c.entry=e.id
        WHERE e.kind='opportunity' AND e.id=?""",(entry,)).fetchone()
    if not row or row["state"]!="open" or row["goal"]!=scope.goal or not scope.current(row["author"],row["seat"]):
        return False
    circle=json.loads(row["circle"])
    seat=scope.seat(actor)
    holder=scope.eligible_seat(row["actor"])
    return bool(actor in (row["author"],row["actor"]) and holder and holder.grant==row["grant"]
                and (not circle or circle.get(actor)==seat.key)
                and row["until"]==payload["facts"]["until"]==payload["revision"]
                and pin==digest([row["lease"],seat.grant]))


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_task_events(
        id INTEGER PRIMARY KEY, target INTEGER NOT NULL REFERENCES org_peer_entries(id),
        actor TEXT NOT NULL, seat TEXT NOT NULL, name TEXT NOT NULL, at INTEGER NOT NULL,
        step TEXT NOT NULL, member TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL,
        through INTEGER NOT NULL, output INTEGER NOT NULL, submission INTEGER NOT NULL,
        reservation TEXT NOT NULL, progress TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_peer_task ON org_peer_task_events(target,id)")
    # Owner standing discovers one member's submitted roots, not another
    # member's retained progress. Older read-only stores keep the same query.
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
        AND name='org_peer_task_submit_actor' AND tbl_name='org_peer_task_events'""").fetchone():
        db.execute("""CREATE INDEX IF NOT EXISTS org_peer_task_submit_actor
            ON org_peer_task_events(actor,target) WHERE step='submit'""")


def release(db, output, now):
    """Place a reviewed delivery at publication, even if its draft predates a task update."""
    _install(db)
    db.execute("""INSERT INTO org_peer_task_events(
            target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation)
        SELECT target,actor,seat,name,?,'release','','','',
               (SELECT MAX(id) FROM org_peer_entries),id,0,''
        FROM org_peer_entries WHERE id=?""",(now,output))


def _event(row):
    result={field:row[field] for field in
            ("id","target","actor","name","at","step","member","body","output","submission")}
    if row["progress"] is not None:
        result["progress"]=json.loads(row["progress"])
    return result


def attach(board, *, opportunities=None, actions=True):
    """One read for the entire board. The parent already enforced its audience."""
    board.task_log, board.outputs = defaultdict(list), defaultdict(list)
    for entry in board.records.values():
        if entry["kind"]=="contribution" and entry["id"] not in board._drafts:
            board.outputs[entry["target"]].append(entry)
    scope = board.scope
    roots = [key for key in (board.records if opportunities is None else dict.fromkeys(opportunities))
             if key in board.records and board.records[key]["kind"]=="opportunity"]
    rows = ()
    if roots:
        # The board already established each root's current goal and audience,
        # including supervisor oversight. Seek its history, not another team's
        # retained progress; an older indexless store keeps the original read.
        if scope.db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
            AND name='org_peer_task' AND tbl_name='org_peer_task_events'""").fetchone():
            if len(roots)==1:
                # The existing (target,id) order can stream a selected task
                # directly, without sorting its entire progress history.
                rows = scope.db.execute("""SELECT * FROM org_peer_task_events INDEXED BY org_peer_task
                    WHERE target=? ORDER BY id""", (roots[0],))
            else:
                rows = scope.db.execute("""SELECT t.* FROM json_each(?) roots
                    CROSS JOIN org_peer_task_events t INDEXED BY org_peer_task
                    WHERE t.target=roots.value ORDER BY t.id""", (store.compact(roots),))
        elif access.installed(scope.db,"org_peer_task_events"):
            params = dict(goal=scope.goal)
            branch = ""
            if opportunities is not None:
                params["roots"] = store.compact(opportunities)
                branch = "AND t.target IN (SELECT value FROM json_each(:roots))"
            rows = scope.db.execute(f"""SELECT t.* FROM org_peer_task_events t
                JOIN org_peer_entries e ON e.id=t.target WHERE e.goal=:goal {branch} ORDER BY t.id""",params)
    for row in rows:
        if row["step"]=="release" and row["output"] not in board.records:
            continue
        if row["target"] in board.records:
            board.task_log[row["target"]].append(row)
    for key in roots:
        entry = board.records[key]
        entry["task"] = _project(board,entry,actions=actions)


def _timeline(events, outputs):
    # Contribution IDs and task IDs are separate. The high water mark on each
    # action orders same-second deliveries, including work predating this log.
    published = {row["output"] for row in events if row["step"]=="release"}
    delayed = {row["id"]:row for row in outputs if row["id"] in published}
    outputs = (row for row in outputs if row["id"] not in published)
    current = next(outputs,None)
    for row in events:
        while current and current["id"]<=row["through"]:
            yield current
            current = next(outputs,None)
        if row["step"]=="release":
            if row["output"] in delayed:
                yield dict(delayed[row["output"]], created=row["at"], _release_id=row["id"])
        else:
            yield row
    if current:
        yield current
    yield from outputs


def _choices(board, entry, work, curation):
    scope, key = board.scope, entry["id"]
    if scope.owner or not scope.enabled:
        return {}
    actor, creator = scope.actor, entry["actor"]
    manager = scope.oversees(creator) or actor==creator and scope.seat(actor).rank!="staff"
    offers = {}
    if manager and actor!=creator:
        for step in ("useful","duplicate","question","revise"):
            if step!=curation and (curation!="duplicate" or step=="useful"):
                offers[step] = [""]
    if curation in ("question","revise") and actor==creator:
        offers["answer"] = [""]
    if curation=="duplicate":
        return offers
    mine = work.get(actor,{})
    state = mine.get("state")
    circle = board.circles[key]
    participant = not circle or circle.get(actor)==scope.seat(actor).key
    if participant and not mine.get("interest"):
        offers["interest"] = [""]
    if state in ("offered","working","changes"):
        offers["decline"] = [""]
    if participant and (not entry["exclusive"] or entry["claimant"]==actor):
        if state=="offered":
            offers["accept"] = [""]
        elif state in ("working","changes"):
            offers.update(update=[""],submit=[""])
        elif state not in ("submitted","approved"):
            offers["volunteer"] = [""]
    transfer = (state in ("working","changes") and not entry["exclusive"]
                and not any(c.get("from_member")==actor for c in work.values()))
    if manager or transfer:
        targets = [m for m in sorted(scope._members) if m!=actor and
                   work.get(m,{}).get("state") in (None,"interested") and
                   (s:=scope.seat(m)) and not s.reader and (not circle or circle.get(m)==s.key)
                   and (not entry["claimant"] or entry["claimant"]==m)]
        if targets and manager:
            offers["offer"] = targets
        if targets and transfer:
            offers["transfer"] = targets
    for member, item in work.items():
        if member!=actor and item["state"]=="submitted" and (manager or scope.oversees(member)):
            offers.setdefault("changes",[]).append(member)
            if curation not in ("question","revise") and not item.get("contested"):
                offers.setdefault("approve",[]).append(member)
    return offers


def _project(board,entry,*,actions=True):
    scope, key = board.scope, entry["id"]
    state = entry["state"]
    closed = state=="closed"
    if closed and key in board._stale_authors:
        state = "held"
    if state not in ("open","claimed","closed"):
        return dict(state=state,stamp="",offers={},commitments=[],last=None)
    log, outputs = board.task_log[key], board.outputs[key]
    lease = digest(board.claims[key]) if key in board.claims else ""
    work, interests, last, curation = {}, {}, None, None
    invitations, acceptance = {}, {}
    receipts = board.task_receipts

    def touch(member, row):
        if receipts is not None:
            receipts[key,member] = ("task",row["id"]) if row["id"] else ("output",row["output"])

    def retire(member):
        work.pop(member,None)
        if receipts is not None:
            receipts.pop((key,member),None)

    def put(member, status, row, **extra):
        # Revisions and replacement outputs belong to the same accepted work.
        # Only project this continuity to the current assignee, regardless
        # of the task's audience. A public commitment has the same self-work
        # scope as a team commitment, not a new permission.
        if member==scope.actor:
            if status=="working" and row["step"]=="update":
                prior=work.get(member,{})
                # Progress reports advance the work, not the unanswered
                # review. Only a new submission or ended commitment clears it.
                revision=prior.get("body") if prior.get("state")=="changes" else prior.get("revision_note")
                if revision:
                    extra["revision_note"]=revision
                if "previous_submission" in prior:
                    extra["previous_submission"]=prior["previous_submission"]
            if status=="working" and row["step"] in ("accept","volunteer"):
                acceptance.clear()
                acceptance["accepted_id"] = row["id"]
                # A current invitation can narrow the opportunity's brief.
                prior = work.get(member,{})
                if prior.get("state")=="offered":
                    acceptance["assignment_note"] = prior["body"]
            elif status not in ("working","submitted") or row["step"] not in ("update","submit"):
                acceptance.clear()
            extra.update(acceptance)
        if status in ("working","submitted"):
            prior=work.get(member,{})
            # A new acceptance is a new commitment, not a continuation of a
            # declined offer, previous submission, or different worker.
            if row["step"] in ("accept","volunteer") or prior.get("state") not in ("working","changes","submitted"):
                prior={}
            progress=prior.get("progress",participation.unknown_progress())
            source=prior.get("progress_source")
            help_id=prior.get("help_id")
            if "progress" in row.keys() and row["progress"] is not None:
                report=json.loads(row["progress"])
                # Repeating the same requested help doesn't create a new
                # manager notice merely because the actor updated other fields.
                if participation.reported_help(report)!=participation.reported_help(progress):
                    help_id=row["id"] if participation.reported_help(report) and scope.oversees(member) else None
                progress,source=report,dict(id=row["id"],at=row["at"])
            extra["progress"]=progress
            if source:
                extra["progress_source"]=source
            if help_id and status=="working":
                extra["help_id"]=help_id
        work[member] = dict(member=member,name=scope.seat(member).name,state=status,
                            body=row["body"],at=row["at"],output=row["output"],**extra)
        touch(member,row)

    def cancel_transfer(sender):
        for member, item in list(work.items()):
            if item.get("from_member")==sender:
                retire(member)

    for row in _timeline(log,outputs):
        actor = row["actor"]
        if "kind" in row.keys():  # Board contribution, no duplicate entry in the task log.
            cancel_transfer(actor)
            if row["state"]=="active":
                last = dict(id=0,target=key,actor=actor,name=row["name"],step="submit",member="",
                            at=row["created"],body=row["body"][:300],output=row["id"],submission=0)
                put(actor,"submitted",last,contested=row["contested"],truncated=len(row["body"])>300)
                if receipts is not None and row.get("_release_id"):
                    receipts[key,actor] = ("task",row["_release_id"])
            else:
                retire(actor)
                # Supersession changes the published version, not the
                # acceptance. A withdrawal ends that continuity.
                if actor==scope.actor and row["state"]!="superseded":
                    acceptance.clear()
                last = None
            continue
        step, member = row["step"],row["member"]
        current = scope.current(actor,row["seat"])
        # A valid acceptance ends the sender's commitment permanently. Pair it
        # with the last invitation to that exact seat before applying today's
        # membership filter. A later manager offer replaces a cancelled transfer.
        if step in ("offer","transfer"):
            invitations[row["recipient"]] = row
        elif step=="accept":
            request = invitations.pop(row["seat"],None)
            if (request and request["step"]=="transfer"
                    and scope.current(request["actor"],request["seat"])):
                sender = request["actor"]
                put(sender,"transferred",row)
                if not current:
                    # Retain the sender's own request, not a former seat's reply.
                    work[sender]["body"] = request["body"]
                    last = None
        if step in ("duplicate","revise"):
            # A challenge invalidates the old judgment even if the reviewer
            # later leaves. Reopening needs a fresh evaluation of the output.
            for item in work.values():
                if item["state"]=="approved":
                    item.update(state="submitted")
                    item.pop("reviewer",None)
                    item.pop("review_id",None)
        if not current or member and not scope.current(member,row["recipient"]):
            continue
        if row["reservation"] and row["reservation"]!=lease:
            # Leave the accepted offer and its updates in history. They must
            # not count as current work or revive the original invitation.
            # A subsequent submission stands on its own delivery receipt.
            retire(actor)
            if actor==scope.actor:
                acceptance.clear()
            continue
        if step in ("question","revise","duplicate","useful","answer"):
            curation = _event(row)
        elif step=="interest":
            interests[actor] = row
        elif step in ("offer","transfer"):
            if step=="transfer" and entry["audience"]!="team":
                work.get(actor,{}).pop("start_id",None)
                work.get(actor,{}).pop("progress_id",None)
            put(member,"offered",row,offer_id=row["id"],
                **({"from_member":actor} if step=="transfer" else {}))
        elif step in ("approve","changes"):
            item = work.get(member)
            if (not item or item["state"]!="submitted" or item["output"]!=row["output"]
                    or item.get("submission",0)!=row["submission"] or actor==member
                    or step=="approve" and item.get("contested")):
                continue
            item.update(state="approved" if step=="approve" else "changes",reviewer=actor,
                        review_id=row["id"],at=row["at"])
            touch(member,row)
            if step=="changes":
                if item.get("accepted_id"):
                    item["previous_submission"] = dict(body=item["body"],
                                                       truncated=bool(item.get("truncated")))
                item.update(body=row["body"],truncated=False)
        elif step=="submit":
            cancel_transfer(actor)
            put(actor,"submitted",row,submission=row["id"])
        else:
            if step=="decline":
                cancel_transfer(actor)
            volunteer = row["id"] if step=="volunteer" else work.get(actor,{}).get("volunteer_id")
            put(actor,"declined" if step=="decline" else "working",row)
            # Keep the exact current own event. A progress update replaces
            # the initial wake; only its own approved continuation can rearm.
            if actor==scope.actor:
                if step in ("volunteer","accept"):
                    work[actor]["start_id"] = row["id"]
                elif step=="update":
                    work[actor]["progress_id"] = row["id"]
            if volunteer and step!="decline":
                work[actor]["volunteer_id"] = volunteer
        last = _event(row)
    for member,row in interests.items():
        if member not in work:
            put(member,"interested",row)
            work[member]["body"] = row["body"][:100]
            work[member]["truncated"] = len(row["body"])>100
        work[member].update(interest=row["id"],interest_body=row["body"][:100])
    states = {c["state"] for c in work.values()}
    state = next((s for s in ("changes","submitted","working","offered","approved") if s in states),"open")
    status = curation["step"] if curation else ""
    if status in ("question","revise","duplicate"):
        state = status
    # Closing retires the reservation, not the record of work done under it.
    if closed:
        state = "closed"
    if entry.get("historical") and not closed:
        state = "held"
    offers = {} if not actions or closed or entry.get("historical") else _choices(board,entry,work,status)
    recipients = {m:scope.seat(m).key for ids in offers.values() for m in ids if m}
    version = [entry["id"],entry["state"],lease,log[-1]["id"] if log else 0,
               [(r["id"],r["state"],r["contested"],r["checks"],r["uses"]) for r in outputs]]
    stamp = digest([scope.grant,version,work,offers,recipients,curation]) if offers else ""
    projection = dict(state=state,stamp=stamp,offers=offers,commitments=list(work.values()),last=last,
                      curation=curation)
    # An isolated assignee sees only their own assignment, not other people's
    # commitments. Bind that narrower action to the same current authority
    # for either audience. An unrelated peer update need not invalidate it.
    own = {k:v for k,v in offers.items() if k in _ASSIGNMENT_STEPS and v==[""]}
    transferring = any(item.get("from_member")==scope.actor and item["state"]=="offered"
                       for item in work.values())
    if own and not transferring and (mine:=work.get(scope.actor)):
        source = {k:entry[k] for k in ("id","actor","audience","state","title","body","expected",
                                      "exclusive","claimant")}
        projection["assignment_stamp"] = digest(["team-assignment",scope.grant,scope.actor,
                                                 scope.seat(scope.actor).key,source,lease,mine,own])
    return projection


def summary(board,key):
    return board.get(key,kind="opportunity",states=None,oversight=True)["task"]


def _fit_commitments(packet, part, limit, *, minimum):
    while len(encode(packet).encode())>limit:
        items=part["commitments"]
        if len(items)<=minimum:
            raise store.Conflict("The task page exceeds the signed response budget.")
        part["commitments"]=items[:max(minimum,len(items)//2)]
    return packet


def bound_task(packet, task, limit):
    """Preserve the complete current task identity when its detail needs pages."""
    if len(encode(packet).encode())<=limit:
        return packet
    items=task["commitments"]
    task["commitments_more"]=dict(version=digest(task),count=len(items))
    return _fit_commitments(packet,task,limit,minimum=0)


def commitment_page(board,key,version,start,limit):
    task=summary(board,key)
    if digest(task)!=version:
        raise store.Conflict("The current task changed. Refresh its commitments.")
    items=task["commitments"]
    start=store.integer(start,0,len(items)-1,"commitment page")
    page=dict(target=key,version=version,start=start,commitments=items[start:])
    return _fit_commitments(page,page,limit,minimum=1)


def history(board,key,before=0):
    task = summary(board,key)
    before = store.integer(before,0,2**63-1,"event")
    rows = [row for row in reversed(board.task_log[key])
            if row["step"]!="release" and (not before or row["id"]<before)]
    events = [_event(row) for row in rows[:16]]
    return dict(target=key,task=task,events=events,before=events[-1]["id"] if len(rows)>16 else 0,
                people=board.people([board.records[key]]))


def apply(board,data):
    scope, key = board.scope, data["target"]
    task = summary(board,key)
    step, member = data["step"],data.get("member","")
    if (not isinstance(step,str) or not isinstance(member,str)
            or not (data["stamp"]==task["stamp"] or member=="" and step in _ASSIGNMENT_STEPS
                    and task.get("assignment_stamp") and data["stamp"]==task["assignment_stamp"])
            or member not in task["offers"].get(step,())):
        raise store.Conflict("Refresh this opportunity, assignment and current output.")
    body = store.clean(data["body"],300,"task update")
    progress=None
    if "progress" in data:
        if step not in participation.PROGRESS_STEPS or member:
            raise ValueError("Only your own acceptance or progress can report commitment status.")
        progress=store.compact(participation.progress(data["progress"]))
    seat = scope.seat(scope.actor)
    item = next((i for i in task["commitments"] if i["member"]==member),{})
    outputs = board.outputs[key]
    reservation = digest(board.claims[key]) if key in board.claims and step in (
        "accept","volunteer","update") else ""
    _install(scope.db)
    event = scope.db.execute("""INSERT INTO org_peer_task_events(
            target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation,progress)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key,scope.actor,seat.key,seat.name,scope.now,step,member,scope.seat(member).key if member else "",
             body,outputs[-1]["id"] if outputs else 0,item.get("output",0),item.get("submission",0),
             reservation,progress)).lastrowid
    board.task_log[key].append(scope.db.execute("SELECT * FROM org_peer_task_events WHERE id=?",
                                                (event,)).fetchone())
    entry = board.records[key]
    entry["task"] = _project(board,entry)
    return dict(id=event,target=key,step=step,member=member,state=entry["task"]["state"])
