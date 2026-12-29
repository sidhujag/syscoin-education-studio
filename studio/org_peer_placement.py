"""A signed review by the designated external founder. The caller owns the transaction."""
from copy import deepcopy
import json

from . import cloud_assembly, org_coord_events, org_formation, org_founder, org_grants, org_peer_access
from . import org_peers, org_peer_tasks, org_shared_work, org_store as store, org_roster
from .agent_store import digest, encode, identifier


# The signed response also carries the chart. Keep review markers out of its
# 64 KB model input and below the 256 KB wire limit, even on long-running teams.
_NOTICE_PAGE = 1500


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_placement_receipts(
        applicant BIGINT REFERENCES org_arrivals(id), operation TEXT, checksum TEXT NOT NULL,
        result TEXT NOT NULL, created BIGINT NOT NULL, PRIMARY KEY(applicant,operation))""")


def _founder(db, row, state):
    assembly = cloud_assembly.current(db)
    if (state != "placed" or row["member"] != org_roster.coordinator(db) or row["sponsor"]
            or not org_founder.independent(db) or not assembly or assembly["state"] != "active"
            or assembly["batch"] != row["batch"] or not db.execute(
                """SELECT 1 FROM org_founder WHERE singleton=1 AND claimed=%s AND batch=%s AND reference=%s""",
                (row["id"], row["batch"], row["reference"])).fetchone()):
        raise store.Conflict("This action requires the current external founder of this Studio.")


def _tasks(board, offer, standing, evidence):
    """Use current commitments and valid judgments. Never infer intent from ordinary messages."""
    refs = {member: ref for ref, member in offer.members.items()}
    people = {offer.members[item["application"]]: item["evidence"]
              for item in offer.packet["applications"] if item["current"]}
    latest, notices = {}, []

    def observe(member, field, event):
        # Only the displayed text is latest per person. Event IDs break same-second ties.
        previous = latest.get((member, field))
        if not previous or event["id"] > previous["id"]:
            latest[member, field] = event

    for record in board.records.values():
        if record["kind"] != "opportunity" or record["state"] not in ("open", "claimed", "closed"):
            continue
        task = record["task"]
        if not task["commitments"] or (task.get("curation") or {}).get("step") == "duplicate":
            continue
        public = record["audience"] == "studio"
        active = record["state"] != "closed"
        # The projection verifies the current seats, assignment, audience,
        # reviewer and output. Resolve only the exact events it still references.
        if standing:
            rows = {r["id"]: r for r in board.task_log[record["id"]]}
        for current in task["commitments"]:
            member = current["member"]
            if member not in people:
                continue
            if active and current["state"] in ("working", "submitted", "changes"):
                counts = people[member].setdefault("task_work", {})
                counts["pending"] = counts.get("pending", 0) + 1
                evidence.append(("pending", record["id"], member, current["state"],
                                 current["output"], current.get("submission", 0)))
            if review := current.get("review_id"):
                counts = people[member].setdefault("task_work", {})
                field = "approved" if current["state"] == "approved" else "changes_requested"
                counts[field] = counts.get(field, 0) + 1
                evidence.append(("review", review, active))
                if standing:
                    event = rows[review]
                    output = board.records.get(event["output"])
                    work = output["fingerprint"] if output else ""
                    work = work or " ".join((output or rows[event["submission"]])["body"].split())
                    # Every judgment behind the counts must be checked and settled,
                    # even if a repeat on a different task supplies the latest text.
                    notices.append((review, digest([member, event["step"], [record["id"], work]]),refs[member]))
                    if public:
                        observe(member, "review", event)
            if active and public and standing:
                for key, field in (("interest", "interest"), ("volunteer_id", "volunteer")):
                    if event_id := current.get(key):
                        observe(member, field, rows[event_id])
    for (member, field), event in latest.items():
        task = people[member].setdefault("task_work", {})
        if field == "review":
            task[field] = dict(step=event["step"], manager=refs[event["actor"]],
                               body=event["body"])
        else:
            task[field] = event["body"]
            if field == "interest":
                # The same words on another opportunity are a different
                # request. Preserve the original public source and literal text.
                task["interest_task"] = f'peer:{event["target"]}'
                notices.append((event["id"], digest([member, field, event["target"], event["body"]]),refs[member]))
            else:
                evidence.append((field, event["id"]))
    return notices


def _past_public_work(board, offer):
    """Recent original public receipts, not current judgments or authority."""
    refs = {member: ref for ref, member in offer.members.items()}
    people = {offer.members[item["application"]]: item["evidence"]
              for item in offer.packet["applications"] if item["current"]}
    past = {}

    def public(record):
        return (record and record["audience"] == "studio" and not board.circles[record["id"]]
                and record["id"] not in board._drafts)

    def add(member, value, through=0):
        if member in people:
            order = (value["at"], value.get("record", through), value.get("event", 0))
            latest = past.setdefault(member, [])
            latest.append((order, value))
            latest.sort(key=lambda item: item[0], reverse=True)
            del latest[3:]

    for record in board.records.values():
        if not public(record):
            continue
        state, key, actor = record["state"], record["id"], record["actor"]
        if record["kind"] == "contribution" and state in ("held", "withdrawn", "superseded"):
            add(actor, dict(record=key, at=record["created"], action="contribution", status=state))
        elif record["kind"] == "evidence" and state in ("held", "withdrawn", "superseded"):
            parent = board.records.get(record["target"])
            if public(parent) and parent["kind"] == "contribution":
                add(parent["actor"], dict(record=key, at=record["created"], action=record["result"],
                    status=state, target=parent["id"], by=refs.get(actor, "")))
        elif record["kind"] == "opportunity":
            current = {item.get("review_id") for item in record["task"]["commitments"]}
            log = board.task_log[key]
            submissions = {row["id"]: row for row in log if row["step"] == "submit"}
            for row in log:
                if row["step"] not in ("approve", "changes") or row["id"] in current:
                    continue
                output = board.records.get(row["output"])
                if row["output"]:
                    if not public(output) or output["target"] != key or output["actor"] != row["member"]:
                        continue
                else:
                    submission = submissions.get(row["submission"])
                    if not submission or submission["actor"] != row["member"]:
                        continue
                status = output["state"] if output and output["state"] in ("held", "withdrawn", "superseded") else (
                    state if state in ("held", "withdrawn", "superseded") else "historical")
                add(row["member"], dict(event=row["id"], at=row["at"], action=row["step"], status=status,
                    target=key, by=refs.get(row["actor"], "")), row["through"])
    # The current chart stays small: just the latest three receipt pointers,
    # no content, counts, inferred score, or fresh review notice. Older rows
    # remain in the original public board/task history.
    for member, receipts in past.items():
        people[member]["past_public_work"] = [value for _, value in receipts]


def _signals(scope, offer, standing):
    """Count visible contributions, not messages. Never send posts or operator identities."""
    counts, evidence, adopters = {}, [], {}
    board = org_peers.Board(scope, defer_tasks=True, collect_adopters=True)
    # The chart consumes complete commitments and historical evidence, not
    # the per-task action menus or their authority stamps.
    org_peer_tasks.attach(board, actions=False)
    for record in board.records.values():
        if record["kind"] == "evidence":
            evidence.append((record["id"], record["state"], record["independent"]))
        if record["kind"] != "contribution" or record["state"] != "active":
            continue
        evidence.append((record["id"], record["checks"], record["uses"], record["contested"]))
        facts = counts.setdefault(record["actor"], dict(contributions=0, checked=0, used=0, contested=0))
        facts["contributions"] += 1
        facts["checked"] += int(bool(record["checks"]))
        facts["used"] += int(bool(record["uses"]))
        facts["contested"] += int(record["contested"])
        groups = adopters.setdefault(record["actor"], set())
        groups.update(board.independent_adopters(record))
        facts["adopters"] = len(groups)
    placements = org_coord_events.placements(scope.db, offer.members.values(), scope)
    for item in offer.packet["applications"]:
        actor = offer.members.get(item["application"])
        if item["current"] and (placed := placements.get(actor)):
            item["joined_at"] = placed["placed"]
        if actor in counts:
            item["evidence"]["peer_work"] = counts[actor]
    notices = _tasks(board, offer, standing, evidence)
    _past_public_work(board, offer)
    return evidence, notices


def _brief(packet):
    """Bound the display while keeping exact identities and full signed details."""
    people=packet["applications"]
    current=[dict(application=p["application"],role=p["role"],**p["assignment"])
             for p in people if p["current"]]
    # The signed request has its own smaller limit. Do not make the model
    # repeat a large unchanged chart even when its display fits the prompt.
    if packet["rules"].get("partial") and len(encode(current).encode())>24000:
        packet=dict(packet,rules=dict(packet["rules"],partial_required=True))
    if len(encode(packet).encode()) <= 64000:
        return packet
    # The full original remains available by the same stamped reference.
    # Share the space fairly across long fields, including multibyte names.
    def excerpt(item, n, labels):
        # Pending profiles contain only flat display fields; current evidence
        # has nested text and receipt pointers that must stay independent.
        brief=deepcopy(item) if item["current"] else dict(item)
        if item["current"]:
            task=brief["evidence"].get("task_work",{})
            fields=((task,"interest"),(task,"volunteer"),(task.get("review",{}),"body"))
        else:
            fields=((brief,"qualifications"),(brief,"introduction"))
        if labels:
            # Display fields are not authority; full signed profiles remain
            # available by the original reference. Preserve exact existing
            # roles if practical, and always preserve assignment departments.
            fields+=((brief,"name"),(brief,"region"))
            if not item["current"] or labels>=2:
                fields+=((brief,"role"),)
            if labels==3 and item["current"]:
                past=brief["evidence"].get("past_public_work")
                if past:
                    brief["evidence"]["past_public_work_count"]=len(past)
                    del brief["evidence"]["past_public_work"]
                    brief["excerpt"]=True
        for source,field in fields:
            value=source.get(field,"")
            if len(value)>n:
                source[field]=value[:n//2]+" … "+value[-(n-n//2):]
                brief["excerpt"]=True
                if item["current"] and field=="role" and source is brief:
                    brief["role_excerpt"]=True
        return brief
    # Prefer full display fields when trimming long prose is sufficient.
    # With many multilingual applicants, their labels alone can otherwise
    # exceed the entire model input limit even after prose truncation.
    for labels in (0,1,2,3):
        lo,hi=1,1200
        bounded=None
        while lo<=hi:
            n=(lo+hi)//2
            trial=dict(packet,applications=[excerpt(p,n,labels) for p in people])
            if any(p.get("role_excerpt") for p in trial["applications"]):
                trial["rules"]=dict(packet["rules"],partial_required=True)
            if len(encode(trial).encode())<=64000:
                bounded=trial
                lo=n+1
            else:
                hi=n-1
        if bounded:
            return bounded
    raise store.Conflict("The current placement review is too large; review fewer applications.")



def _chart(packet, pending=0, current=0):
    """Two independent, exact bounded views of the same signed chart.

    A pending window stays visible while another current/manager window is
    inspected, or vice versa. Neither offset limits the organization or the
    set of valid choices in a partial plan. The full graph remains server-side.
    """
    people=packet["applications"]
    incoming=[p for p in people if not p["current"]]
    existing=sorted((p for p in people if p["current"]),
                    key=lambda p:(p["assignment"]["rank"]!="manager",p["application"]))
    starts=[store.integer(pending,0,len(incoming),"pending position"),
            store.integer(current,0,len(existing),"current position")]
    if starts==[0,0] and len(people)<=org_formation.PLACEMENT_BATCH:
        return _brief(packet),None
    axes=(incoming,existing)
    ends=starts.copy()
    selected=[[],[]]
    text_only=set(packet["rules"]["text_only"])
    blocked=set()

    def render():
        names=("pending","current")
        chart={name:dict(start=starts[i],count=len(axis),next=ends[i] if ends[i]<len(axis) else None)
               for i,(name,axis) in enumerate(zip(names,axes))}
        rows=selected[0]+selected[1]
        refs={p["application"] for p in rows}|{p["manager"] for p in packet["leads"]}
        rules=dict(packet["rules"],partial_required=True,remaining_applications=len(incoming)-len(selected[0]),
                   text_only=sorted(refs&text_only),chart=chart)
        return dict(packet,applications=rows,rules=rules),chart

    # Alternate actual complete rows: keep a manager choice available while
    # browsing applicants, without automatically choosing either. A page may
    # contain fewer than 40 rows when original multilingual profiles are long.
    while sum(map(len,selected))<org_formation.PLACEMENT_BATCH:
        advanced=False
        for i,axis in enumerate(axes):
            if i in blocked or ends[i]>=len(axis) or sum(map(len,selected))>=org_formation.PLACEMENT_BATCH:
                continue
            selected[i].append(axis[ends[i]])
            ends[i]+=1
            candidate,_=render()
            if len(encode(candidate).encode())>64000:
                selected[i].pop()
                ends[i]-=1
                blocked.add(i)
            else:
                advanced=True
        if not advanced:
            break
    if any(ends[i]==starts[i]<len(axis) for i,axis in enumerate(axes)):
        raise store.Conflict("Choose a smaller placement review window.")
    displayed,chart=render()
    if len(encode(displayed).encode())>64000:
        raise store.Conflict("Choose a smaller placement review window.")
    return displayed,chart

def _preview(db, now, row, standing):
    ctl = store.settings(db)
    sharing = org_shared_work.access(db, ctl)
    if not (sharing["explicit"] and sharing["enabled"] and ctl["staffing"]):
        raise store.Conflict("Open shared work and staffing to review placements.")
    scope = org_peer_access.Scope(db, now, row["member"])
    # Keep the same chart and opaque references as the hosted review. Only
    # the server-side mapping can associate an entry with its current author.
    offer = org_formation._snapshot(db, row["batch"], now, True, bounded=True)
    evidence, notices = _signals(scope, offer, standing)
    grants = [list(r) for r in db.execute("""SELECT id,revision,status,expires_at,(expires_at>%s)::integer
        FROM org_grants ORDER BY id""", (now,))] if org_grants.installed(db) else []
    # Placement is the operation that binds the complete revision ledger,
    # including retired members. Ordinary authority reads never need it.
    basis = [row["batch"], scope.grant, ctl["version"], org_peer_access.position_revisions(db),
             offer.packet, evidence, grants]
    stamp = digest(basis + [notices] if standing else basis)
    result = dict(goal=scope.goal, grant=scope.grant, stamp=stamp, packet=offer.packet)
    if standing:
        result["notices"] = [(event,marker) for event,marker,_ in notices]
        result["notice_refs"] = [ref for _,_,ref in notices]
    return result



def _display(view,pending=0,current=0):
    packet,chart=_chart(view["packet"],pending,current)
    refs={p["application"] for p in packet["applications"]}
    if "notices" in view:
        original=view.pop("notice_refs")
        if chart is not None or len(view["notices"])>_NOTICE_PAGE:
            identities=sorted({marker for _,marker in view["notices"]})
            view["notice_summary"]=dict(count=len(identities),revision=digest(identities))
        if chart is not None:
            view["notices"]=[notice for notice,ref in zip(view["notices"],original) if ref in refs]
    view["packet"]=packet
    if chart is not None:
        view["chart"]=chart
    return view


def _page(view, start=0):
    notices = view["notices"]
    end = start + _NOTICE_PAGE
    view["notices"] = notices[start:end]
    if end < len(notices):
        view["more"] = end
    return view

def exchange(db, now, row, data, state):
    """Called only after verification of the signed arrival and its fresh serial."""
    _founder(db, row, state)
    action = data.get("action")
    standing = data.get("standing", False)
    if type(standing) is not bool:
        raise ValueError("Choose whether to include current role requests and reviews.")
    if action in ("preview","chart"):
        if action=="preview":
            org_peers._only(data,("action",),("standing",))
        else:
            org_peers._only(data,("action","stamp","pending","current"),("standing",))
        view=_preview(db,now,row,standing)
        if action=="chart" and view["stamp"]!=data["stamp"]:
            raise store.Conflict("The review changed. Read the current placements first.")
        _display(view,data.get("pending",0),data.get("current",0))
        return _page(view) if standing else view
    if action == "notices":
        org_peers._only(data,("action","stamp","start"),("pending","current"))
        if ("pending" in data)!=("current" in data):
            raise ValueError("Choose the same chart window.")
        view = _preview(db, now, row, True)
        if view["stamp"] != data["stamp"]:
            raise store.Conflict("The review changed. Read the current placements first.")
        _display(view,data.get("pending",0),data.get("current",0))
        start = store.integer(data["start"], 0, max(0,len(view["notices"])-1), "review position")
        return _page(dict(notices=view["notices"]), start)
    if action == "profile":
        org_peers._only(data, ("action","stamp","application"), ("standing",))
        view=_preview(db,now,row,standing)
        if view["stamp"]==data["stamp"]:
            for person in view["packet"]["applications"]:
                if person["application"]==data["application"]:
                    return person
        raise store.Conflict("Read the current placement review first.")
    if action == "receipt":
        org_peers._only(data, ("action", "operation", "checksum"))
        checksum = org_peers._hash(data["checksum"])
    elif action == "apply":
        org_peers._only(data, ("action", "operation", "grant", "stamp", "plan"), ("standing",))
        checksum = digest(data)
    else:
        raise ValueError("Choose a placement review, decision or receipt.")
    key = row["id"], identifier(data["operation"])
    prior = db.execute("""SELECT checksum,result FROM org_placement_receipts
        WHERE applicant=%s AND operation=%s""", key).fetchone()
    if prior and prior["checksum"] != checksum:
        raise store.Conflict("This placement operation already has different contents.")
    # A receipt has only historical counts. It cannot open a chart or renew access.
    if action == "receipt":
        return dict(committed=bool(prior), result=json.loads(prior["result"]) if prior else {})
    if prior:
        return json.loads(prior["result"])
    try:
        current = _preview(db, now, row, standing)
        if any(data[field] != current[field] for field in ("grant", "stamp")):
            raise store.Conflict("The review changed. Request fresh placements.")
        # A displayed role excerpt is not an exact assignment value. The
        # full signed profile remains available for an intentional edit.
        displayed,_ = _chart(current["packet"])
        role_excerpts = {p["application"]:p["role"] for p in displayed["applications"]
                         if p.get("role_excerpt")}
        plan=data["plan"]
        if (isinstance(plan,dict) and
                (displayed["rules"].get("partial_required") and plan.get("partial") is not True
                 or isinstance(plan.get("placements"),list) and any(
                     role_excerpts.get(p.get("application")) == p.get("role")
                     for p in plan["placements"] if isinstance(p,dict)
                     and isinstance(p.get("application"),str) and p["application"] in role_excerpts))):
            raise store.Conflict("Use a partial plan or open the complete role before editing.")
        outcome = org_formation.apply(db, row["batch"], now, data["plan"], reorganize=True, bounded=True)
    except ValueError:
        # The same operation cannot turn into a new placement if access is
        # reopened or an applicant later returns to the reviewed role.
        result = dict(held=True)
    else:
        result = dict(placed=outcome["placed"], declined=outcome["declined"],
                      changed=len(outcome["changed"]), active=outcome["active"])
        store.event(db, now, row["member"], "progress", "Team review",
                    f"Placed {result['placed']}. Deferred {result['declined']}. "
                    f"Changed assignments or reporting lines for {result['changed']}.")
    db.execute("INSERT INTO org_placement_receipts VALUES(%s,%s,%s,%s,%s)",
               (*key, checksum, encode(result), now))
    return result
