"""Current owner Work lanes, projected inside the caller's read-only snapshot.

An opportunity or assignment is one task. Contributions and work attachments
are evidence for it. Neither a message nor a presence report starts a task.
"""

from contextlib import closing
import heapq
import re

from . import org_activity, org_coordination, org_decisions, org_lineage, org_peer_tasks, org_peers
from . import org_project_sources, org_work_state
from .agent_release import release_key, release_parts
from .agent_store import digest
from .client_dialogue import task_key
from .peer_participation import reported_help


_LANES = ("ready", "working", "attention", "review", "done")
_TOOLS = ("tool_reviews", "approved_tools")
_GROUPS = (*_LANES, "decisions", *_TOOLS)
_REPUTATION = ("checks", "uses", "contested", "recommended")
_PROJECT_LANE = {
    "proposed": "ready", "plan": "ready",
    "active": "working", "engineering": "working", "marketing": "working",
    "blocked": "attention", "paused": "attention",
    "owner": "review", "check_engineering": "review", "check_marketing": "review",
    "done": "done", "accepted": "done",
}
_BATCH = 256
_PEER_BATCH = 1024
_REFRESH = "Refresh Work to continue this lane."


class _Page:
    """Count every authorized item, retaining only the requested slice plus lookahead."""

    def __init__(self, name, context, before=""):
        self.name, self.context = name, context
        self.count, self.offset, self.items = 0, 0, []
        self.limit = 12 if before else 3
        self.boundary = None
        if before:
            match = re.fullmatch(r"([0-9a-f]{64}):([0-9]{1,19}):(.+)", before)
            if not match or self.cursor(int(match[2]), match[3]) != before:
                raise ValueError(_REFRESH)
            if name in _TOOLS:
                release_parts(match[3])
            elif not re.fullmatch(r"[a-z]+:[0-9]{1,19}", match[3]):
                raise ValueError(_REFRESH)
            self.boundary = int(match[2]), match[3]

    def cursor(self, at, key):
        pin = digest(["team-board", self.context, self.name, at, key])
        return f"{pin}:{at}:{key}"

    def add(self, item):
        self.count += 1
        if self.name == "decisions":
            # Match the queue's numeric receipt tie, including escalations.
            order = item["updated_at"], f'decision:{item["revision"]:019d}'
        else:
            order = item["updated"], item["key"]
        if self.boundary and order >= self.boundary:
            self.offset += 1
            return
        heapq.heappush(self.items, (*order, item))
        if len(self.items) > self.limit + 1:
            heapq.heappop(self.items)

    def result(self):
        ordered = sorted(self.items, reverse=True)
        shown = ordered[:self.limit]
        before = self.cursor(*shown[-1][:2]) if len(ordered) > len(shown) else ""
        items = [row[2] for row in shown]
        if self.name in _LANES:
            items = [dict(item, **{key: _short(item[key]) for key in _PREVIEW}) for item in items]
        page = dict(count=self.count, items=items, before=before)
        if self.boundary:
            # The count before the cursor can change while the owner browses.
            page["offset"] = self.offset
        return page


_PREVIEW = ("update", "blocker", "next_action", "help_when")


def _short(text):
    if not text:
        return ""
    return text if len(text) <= 300 else text[:299] + "…"


def _card(card, *, update="", blocker="", next_action="", reviewer="", help_request=None):
    # Preserve exact participation on Work detail. A board page carries only
    # two responsible IDs, the full count and one selected report per task.
    assignees = card["assignees"]
    return dict(card, assignees=assignees[:2], assignee_count=card.get("assignee_count", len(assignees)),
                update=update or "", blocker=blocker or "", next_action=next_action or "",
                reviewer=reviewer or "", help_requested=help_request is not None,
                help_when=(help_request[0] or "") if help_request else "")


def _peer(view, board, entry, *, summary=None):
    card = view._peer(entry, board)
    status = org_work_state.peer(board, entry, card)
    if not status:
        return
    lane, state, assignees, picked = status
    card.update(state=state, assignees=assignees)
    if summary and summary["workers"] is not None:
        card.update(assignees=summary["first_two"] or [], assignee_count=summary["workers"],
                    updated=max(card["updated"], summary["activity"]))
        if summary["workers"] > 2 and summary["departments"] is not None:
            card["department_count"] = summary["departments"]
    elif len(assignees) > 2:
        # Use the same authorized roster, including people outside the two
        # visible names. A missing seat cannot establish a department count.
        roster = board.scope._members
        sectors = {roster[m]["sector"] if m in roster else None for m in assignees}
        if all(sectors):
            card["department_count"] = len(sectors)
    if card["closed"]:
        card.update(updated=entry["changed"])
        return lane, _card(card, update=entry["reason"])

    update, progress, request = "", {}, None
    if state in ("question", "revise"):
        review = entry["task"]["curation"]
        update = review["body"]
        card.update(reporter=review["actor"], reported_at=review["at"])
    elif state == "approved":
        update = "Contribution approved. Task still open."
    elif picked:
        # A later plain update can carry an older blocker, intervention or
        # next step. Date the exact headline independently of task activity.
        update = picked["body"]
        if picked.get("truncated"):
            update = update[:299] + "…"
        if picked["state"] == "working":
            progress = picked["progress"]
            request = reported_help(progress)
        structured = (state == "blocked" or
                      state == "help_requested" and (request[0] or progress["next_action"]) or
                      not update and progress.get("next_action"))
        at = picked["progress_source"]["at"] if structured else picked["at"]
        card.update(reporter=picked.get("reviewer") or picked["member"], reported_at=at)
    return lane, _card(card, update=update, blocker=progress.get("blockers"),
                       next_action=progress.get("next_action"), help_request=request)


def _card_events(board, roots):
    """Reduce independent commitments only, in the same snapshot as visibility.

    For a direct report, only its last step and the progress it carries can
    affect the headline. Keep the newest receipt of each kind for the normal
    priority comparison. Count people and activity across *all* reporters.
    A review also needs its exact submission. Any dependency between streams
    (handoff, lease, curation, output, changed seat, etc.) keeps the full log.
    """
    scope = board.scope
    # A volunteer, submission and decision fit in three receipts. If the
    # batch fits that average, use the complete history without expanding
    # the roster. One extra receipt selects the full projection instead.
    budget = 3 * len(roots)
    rows = scope.db.execute("""
        SELECT *, NULL AS workers FROM (
            SELECT * FROM org_peer_task_events WHERE target=ANY(%s::bigint[]) LIMIT %s
        ) batch ORDER BY id""", (roots, budget + 1))
    if rows.rowcount <= budget:
        return rows
    actors = {m: seat.key for m in scope._members if (seat := scope.seat(m)) and scope.current(m, seat.key)}
    direct = [k not in board.outputs and k not in board.claims for k in roots]
    closed = [board.records[k]["state"] == "closed" for k in roots]
    return scope.db.execute("""
        SELECT e.*, s.activity,s.workers,s.first_two,s.departments
        FROM unnest(%s::bigint[], %s::boolean[], %s::boolean[]) AS root(id,direct,closed)
        LEFT JOIN LATERAL (
        WITH seats AS (
            SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]) AS s(actor,seat,sector)
        ), people AS (
            SELECT coalesce(nullif(e.member,''),e.actor) AS person,
                   max(CASE WHEN e.member='' THEN a.sector ELSE m.sector END) AS sector,
                   max(e.at) AS activity, max(e.id) AS latest, (array_agg(e.step ORDER BY e.id DESC))[1] AS step,
                   max(e.id) FILTER (WHERE e.step!='approve') AS personal,
                   max(e.id) FILTER (WHERE e.progress IS NOT NULL OR e.step IN ('volunteer','decline')) AS report,
                   (array_agg(e.progress ORDER BY e.id DESC) FILTER
                       (WHERE e.progress IS NOT NULL OR e.step IN ('volunteer','decline')))[1]::json AS progress,
                   max(e.id) FILTER (WHERE e.step='submit') AS submitted,
                   max(e.submission) FILTER (WHERE e.step='approve') AS reviewed,
                   count(*) FILTER (WHERE e.step='approve') AS reviews,
                   bool_and((a.seat=e.seat) IS TRUE AND e.reservation='' AND e.output=0 AND (
                       (e.member='' AND e.step IN ('volunteer','update','submit','decline')) OR
                       (e.step='approve' AND e.member!=e.actor AND (m.seat=e.recipient) IS TRUE))) AS independent
            FROM org_peer_task_events e
            LEFT JOIN seats a ON a.actor=e.actor
            LEFT JOIN seats m ON m.actor=e.member
            WHERE root.direct AND e.target=root.id
              -- A single acceptance, submission and decision cost less
              -- to read directly than to join against the current roster.
              AND EXISTS (SELECT 1 FROM org_peer_task_events WHERE target=root.id OFFSET 3)
            GROUP BY person
        ), heads AS (
            SELECT people.*,
                   CASE WHEN root.closed THEN step='approve'
                        ELSE step IN ('volunteer','update','submit') END AS responsible,
                   CASE WHEN step='approve' THEN latest END AS approval,
                   reviews=0 OR (reviews=1 AND step='approve' AND reviewed=personal AND personal=submitted) AS matched,
                   row_number() OVER (PARTITION BY step,
                       coalesce(progress->>'blockers','')!='',
                       coalesce(progress#>>'{intervention,requested}','')='true'
                       ORDER BY latest DESC) AS position
            FROM people
        )
            SELECT max(activity) AS activity,
                   count(*) FILTER (WHERE responsible) AS workers,
                   (array_agg(person ORDER BY approval DESC,person COLLATE "C")
                       FILTER (WHERE responsible))[1:2] AS first_two,
                   CASE WHEN bool_and(coalesce(sector,'')!='') FILTER (WHERE responsible)
                        THEN count(DISTINCT sector) FILTER (WHERE responsible) END AS departments,
                   array_agg(latest) FILTER (WHERE position=1) ||
                   array_agg(report) FILTER (WHERE position=1 AND step='update' AND report IS NOT NULL) ||
                   array_agg(personal) FILTER (WHERE position=1 AND approval IS NOT NULL) AS keep
            FROM heads HAVING bool_and(independent AND matched IS TRUE)
        ) s ON TRUE
        CROSS JOIN LATERAL (
            SELECT * FROM org_peer_task_events WHERE s.keep IS NULL AND target=root.id
            UNION ALL
            SELECT * FROM org_peer_task_events WHERE id=ANY(s.keep)
        ) e ORDER BY e.id""", (roots, direct, closed, list(actors), list(actors.values()),
                 [scope._members[m]["sector"] for m in actors]))


def _peers(view, start, end, lane, add_tool=None):
    scope = view._scope
    if not scope:
        return
    # Skip closed history outside the local day *before* loading task logs.
    # Each batch is a complete set of branches, including contribution
    # replacements, lease validity, current seats and withdrawn evidence.
    # Only _Page needs an order. Ordering roots here can force an archive scan.
    with view.db.stream("""SELECT id FROM org_peer_entries
            WHERE goal=%s AND kind='opportunity'
              AND ((state IN ('open','claimed') AND %s) OR (state='closed' AND %s AND changed>=%s AND changed<%s))
            """, (scope.goal, lane != "done", lane in ("", "done"), start, end)) as rows:
        while batch := rows.fetchmany(_PEER_BATCH):
            roots = [row[0] for row in batch]
            board = org_peers.Board(scope, opportunities=roots, task_order=True, defer_tasks=True)
            org_peer_tasks.attach(board, opportunities=roots, actions=False, owner_rows=_card_events)
            if add_tool:
                for item in _peer_tools(board, board.records, with_evidence=True):
                    add_tool(item)
            for key in roots:
                events = board.task_log[key]
                if item := _peer(view, board, board.records.get(key), summary=events and events[0]):
                    yield item


def _projects(db, now, start, end, requested, *, ref=None):
    # Batch the predicates of org_activity._project, Inputs.projects and
    # org_coordination.evidence_issue. Preserve all original child-project
    # inputs. A workflow checks the exact review update and both work pins.
    # A reassignment of an old completion cannot move it into today.
    states = [state for state, lane in _PROJECT_LANE.items() if lane == requested] if requested else None
    exact = " AND p.id=%s" if ref is not None else ""
    with db.stream("""SELECT p.id,p.title,current_state.status,p.updated_at,p.proposer_id,p.manager_id,
            p.lead_id,p.work_id,p.blocker,CASE WHEN u.kind='update' THEN u.body END AS latest,
            u.member_id AS latest_by,u.created_at AS latest_at,
            blocked.member_id AS blocked_by,blocked.created_at AS blocked_at,
            b.phase,b.engineering_work,b.marketing_work,
            b.prior_engineering,b.prior_marketing,coalesce(done.created_at,p.updated_at) AS completed,
            ARRAY(SELECT h.id FROM org_project_updates h WHERE h.project_id=p.id AND
                (b.project_id IS NULL AND EXISTS (SELECT 1 FROM org_brief_links l
                    WHERE l.family='update' AND l.ref=h.id)
                 OR b.project_id IS NOT NULL AND h.id=(
                    SELECT max(r.id) FROM org_project_updates r WHERE r.project_id=p.id
                    AND r.kind!='reassign' AND (b.phase!='accepted' OR
                      (r.member_id IN (SELECT id FROM org_members WHERE rank='coordinator')
                       AND r.status='done'))))) AS sources
        FROM org_projects p
        LEFT JOIN org_project_updates u ON u.id=p.last_update AND u.project_id=p.id
        LEFT JOIN org_briefs_workflow b ON b.project_id=p.id
        CROSS JOIN LATERAL (SELECT CASE WHEN p.status IN ('paused','blocked') THEN p.status
            ELSE coalesce(b.phase,p.status) END AS status) current_state
        LEFT JOIN LATERAL (SELECT member_id,created_at FROM org_project_updates
            WHERE project_id=p.id AND p.blocker!='' AND body=p.blocker
              AND member_id=manager_id AND status='blocked'
            ORDER BY id DESC LIMIT 1) blocked ON TRUE
        LEFT JOIN LATERAL (SELECT created_at FROM org_project_updates
            WHERE project_id=p.id AND kind!='reassign' AND status='done'
            ORDER BY id DESC LIMIT 1) done ON p.status='done'
        WHERE (p.status!='done' OR b.phase='owner' OR (coalesce(done.created_at,p.updated_at)>=%s
               AND coalesce(done.created_at,p.updated_at)<%s))
          AND (%s::text[] IS NULL OR current_state.status=ANY(%s::text[]))
          AND b.source_id IS NULL AND b.phase IS DISTINCT FROM 'archived'
          AND NOT EXISTS (SELECT 1 FROM org_reading WHERE project=p.id OR
                          member_id IN (p.proposer_id,p.manager_id,p.lead_id))
          AND NOT EXISTS (SELECT 1 FROM org_project_updates h WHERE h.project_id=p.id
                          AND h.work_id IN (SELECT id FROM org_simulated_work))
          AND NOT EXISTS (SELECT 1 FROM org_project_updates h WHERE h.project_id=p.id
                          AND h.member_id IS NULL AND h.kind='reassign' AND h.body LIKE 'Simulated reading · %%')
          AND NOT EXISTS (SELECT 1 FROM org_work w JOIN org_work n ON w.root=n.root AND n.version>w.version
                          WHERE w.id IN (b.engineering_work,b.marketing_work))""" + exact,
                   (start, end, states, states) + ((ref,) if exact else ())) as rows:
        while batch := rows.fetchmany(_BATCH):
            inputs = org_lineage.Inputs()
            held = inputs.filter(db, now, "update", (ref for row in batch for ref in row["sources"]))
            works = {row["id"]: [row["work_id"], *org_coordination.work_refs(row)] for row in batch}
            hidden = inputs.filter(db, now, "work", (ref for refs in works.values() for ref in refs))
            visible = [dict(r) for r in batch if not held.intersection(r["sources"])
                       and not hidden.intersection(works[r["id"]])]
            for row in org_project_sources.visible(db, visible, inputs.project_fields):
                state = row["status"]
                lane = _PROJECT_LANE[state]
                reviewer = ""
                if lane == "review":
                    reviewer = "owner" if state == "owner" else row["manager_id"]
                item = org_activity._result(f'project:{row["id"]}', row["title"], state, lane == "done",
                    row["completed"] if lane == "done" else row["updated_at"],
                    "owner" if row["phase"] else row["proposer_id"], row["manager_id"], row["lead_id"])
                # Attribute only surviving text. A newer lead update or a
                # reassignment must not redate the manager's blocked report.
                if state == "blocked" and row["blocker"]:
                    if row["blocked_by"]:
                        item.update(reporter=row["blocked_by"], reported_at=row["blocked_at"])
                elif row["latest"] and not reviewer and state != "paused":
                    # Match the Work timeline for an owner-returned brief.
                    reporter = row["latest_by"] or ("owner" if row["phase"] else "studio")
                    item.update(reporter=reporter, reported_at=row["latest_at"])
                yield lane, _card(item, update=row["latest"], blocker=row["blocker"], reviewer=reviewer)


def _cases(db, start, end, requested, *, ref=None):
    # Only support cases, under the same held-brief and public-question
    # boundaries as org_activity._case. Never surface the answer or conversation.
    if requested == "working":
        return
    held = ""
    if db.table_exists("org_public_briefs"):
        held = "AND NOT EXISTS (SELECT 1 FROM org_public_briefs WHERE case_id=c.id AND held=1)"
    automatic = ("EXISTS (SELECT 1 FROM org_public_questions WHERE case_id=c.id)"
                 if db.table_exists("org_public_questions") else "FALSE")
    exact = " AND c.id=%s" if ref is not None else ""
    with db.stream(f"""SELECT c.id,c.title,c.status,c.updated_at,c.lead_id,c.next_action,c.answered_at,
            {automatic} AS automatic,h.note,c.decision,m.active,
            CASE WHEN c.decision!='' THEN (SELECT at FROM org_case_history
                WHERE case_id=c.id AND revision<=c.revision AND operation='decision' AND note=c.decision
                ORDER BY revision DESC LIMIT 1) END AS decision_at
        FROM org_cases c JOIN org_members m ON m.id=c.lead_id
        LEFT JOIN org_case_history h ON h.case_id=c.id AND h.revision=c.revision
        WHERE ((c.status!='answered' AND %s) OR (c.status='answered' AND %s AND c.answered_at>=%s AND c.answered_at<%s))
          AND c.lead_id NOT IN (SELECT member_id FROM org_reading)
          AND EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=c.id)
          {held}{exact}""",
          (requested != "done", requested in ("", "done"), start, end) + ((ref,) if exact else ())) as rows:
        for row in rows:
            lane, state = org_work_state.case(row["status"], row["active"], row["decision"])
            card = org_activity._result(f'case:{row["id"]}', row["title"], state, lane == "done",
                row["answered_at"] if lane == "done" else row["updated_at"],
                "studio" if row["automatic"] else "owner", "", row["lead_id"])
            if state == "needs_assignment":
                card["assignees"] = []
            # A lead change doesn't answer the case's pending decision.
            if row["decision_at"] is not None:
                card["reported_at"] = row["decision_at"]
            yield lane, _card(card, update=row["note"], blocker=row["decision"],
                              next_action=row["next_action"] if lane != "done" else "")


def current(view, card, board):
    """One authorized owner detail, independent of timeline pagination and link receipts."""
    if not view.owner or card["closed"] or card.get("historical"):
        return
    kind, ref = task_key(card["key"])
    if kind == "peer":
        selected = _peer(view, board, board.records.get(ref)) if board else None
    elif kind == "project":
        selected = next(_projects(view.db, view.now, 0, 0, "", ref=ref), None)
    elif kind == "case":
        selected = next(_cases(view.db, 0, 0, "", ref=ref), None)
    else:
        return
    if not selected:
        return
    lane, item = selected
    if lane == "done" or item["state"] == "paused" or item["key"] != card["key"]:
        return
    fields = (*_PREVIEW, "reporter", "reported_at", "reviewer")
    report = {key:item[key] for key in fields if item.get(key)}
    if kind == "peer":
        # A plain later update may carry a previous structured progress report.
        # Give the client the source ID so it cannot marry two distinct texts.
        if item["state"] == "working":
            receipt = board.task_receipts.get((ref, item.get("reporter")))
            if receipt and receipt[0] == "task":
                report["event"] = receipt[1]
        elif item["state"] not in ("changes", "question", "revise"):
            # Active blockers and next actions already have a full, attributed
            # copy in commitments. Never repeat a submitted or accepted body.
            return
    elif kind == "project":
        if item["state"] != "blocked":
            report.pop("blocker", None)
        if item["reviewer"] or item["state"] == "blocked" and item["blocker"]:
            report.pop("update", None)
    elif kind == "case" and item["state"] in ("needs_assignment", "needs_decision"):
        report.pop("update", None)
    return report or None


def listed_peer_tool(board, row, *, reviewers=None):
    """Whether this owner-visible contribution has a current place in Tools & skills."""
    if row["kind"] != "contribution" or row["format"] != "tool":
        return False
    from . import org_library_view, org_peer_resources

    scope = board.scope
    if not scope.owner or not scope.enabled or not scope.direction or not org_library_view.studio_audience(board, row):
        return False
    if row["state"] == "active":
        return bool(row.get("published"))
    if not (review := row.get("review")):
        return False
    actor = review["awaiting"]
    if reviewers is None:
        return bool(org_peer_resources._token(scope.db, scope, "tools", actor=actor))
    if actor not in reviewers:
        # A handoff can put each draft on a different current reviewer.
        members = {r["review"]["awaiting"] for r in board.records.values() if r.get("review")}
        limits = org_peer_resources._limits(scope.db, members) if scope.db.table_exists("org_peer_limits") else {}
        for member in members:
            reviewers[member] = bool(org_peer_resources._token(scope.db, scope, "tools", actor=member, current=limits))
    return reviewers[actor]


def _peer_tools(board, keys, *, with_evidence):
    from . import org_agent_library, org_library_view

    reviewers = {}
    for key in keys:
        row = board.records.get(key)
        if not row or not listed_peer_tool(board, row, reviewers=reviewers):
            continue
        review = row.get("review", {})
        reference, evidence = "", {}
        if not review:
            if with_evidence:
                evidence = {key: row[key] for key in _REPUTATION}
            if org_agent_library._item(row, org_library_view._TEXT):
                reference = org_agent_library.reference_key("tools", row)
        yield dict(key=release_key(row["id"], row["version"]), kind="skill" if row.get("skill") else "tool",
                   title=row["title"],
                   version=row["version"], author=row["actor"], state=review.get("state","approved"),
                   updated=max(row["changed"], row["created"]), reviewer=review.get("awaiting", ""),
                   reviews_left=review.get("reviews_left", 0), reference=reference, **evidence)


def _tools(scope, covered, *, ident=None):
    """Shared releases outlive today's tasks. Review receipts, never the task log, select them."""
    if not scope or not scope.enabled or not scope.direction or not scope.db.table_exists("org_tool_reviews"):
        return
    db = scope.db
    if not db.execute("SELECT 1 FROM org_tool_reviews WHERE kind='peer' LIMIT 1").fetchone():
        return
    # On overview the current branches have already supplied their tools. Only
    # older closed parents can have additional releases. Never load their task logs.
    older = """AND EXISTS (SELECT 1 FROM org_peer_entries p WHERE p.id=c.target
                 AND p.state='closed' AND (p.changed<%s OR p.changed>=%s))""" if covered else ""
    selected = "AND c.id=%s" if ident else ""
    with db.stream(f"""SELECT c.id,c.target,CASE WHEN c.state IN ('pending','checked')
                     THEN (c.details::jsonb->>'replaces')::bigint END AS prior
            FROM org_peer_entries c WHERE c.goal=%s AND c.kind='contribution' AND c.audience='studio'
            AND c.state IN ('pending','checked','active')
            AND c.id IN (SELECT tool::bigint FROM org_tool_reviews WHERE kind='peer') {older} {selected}""",
            (scope.goal, *covered, *((ident,) if ident else ()))) as rows:
        while batch := rows.fetchmany(_BATCH):
            roots = {r["target"] for r in batch}
            versions = {r["id"] for r in batch} | {r["prior"] for r in batch if r["prior"]}
            board = org_peers.Board(scope, opportunities=roots, descendants=versions, defer_tasks=True)
            yield from _peer_tools(board, (r["id"] for r in batch), with_evidence=False)


def release_card(scope, key):
    """An owner's exact detail is available only while Team can show that release."""
    if scope and scope.owner:
        ident, _ = release_parts(key)
        with closing(_tools(scope, (), ident=ident)) as rows:
            item = next((item for item in rows if item["key"] == key), None)
        if item:
            _tool_usage(scope, [item])
            return item


def _tool_usage(scope, items):
    """Only load usage for displayed releases. Keep private trials and reports out of cards."""
    for item in items:
        for field in _REPUTATION:
            item.setdefault(field, None)
    shown = {release_parts(item["key"])[0]: item for item in items
             if item["state"] == "approved" and item["checks"] is None}
    if shown:
        db = scope.db
        roots, versions = set(), set()
        # Board counts distinct independent operators and preserves withdrawn objections.
        for root, release, report in db.execute("""SELECT c.target,c.id,e.id FROM org_peer_entries c
                JOIN org_peer_entries e ON e.target=c.id AND e.kind='evidence' AND e.goal=c.goal
                WHERE c.goal=%s AND c.id=ANY(%s::bigint[])""", (scope.goal, list(shown))):
            roots.add(root)
            versions.update((release, report))
        for ident, item in shown.items():
            if ident not in versions:
                item.update(checks=0, uses=0, contested=False, recommended=False)
        if versions:
            board = org_peers.Board(scope, opportunities=roots, descendants=versions, defer_tasks=True)
            for ident in shown.keys() & versions:
                shown[ident].update((key,board.records[ident][key]) for key in _REPUTATION)


def read(db, now, *, day_start, day_end, lane="", before="", expanded=None):
    """Refresh the overview and its visible pages, or continue a single lane."""
    from . import org_worklog

    if expanded is None:
        expanded = {}
    if (type(day_start) is not int or type(day_end) is not int or not 0 <= day_start < day_end <= 2**63 - 1
            or lane not in ("", *_GROUPS) or not isinstance(before, str) or bool(lane) != bool(before)
            or not isinstance(expanded, dict) or (lane and expanded)
            or any(name not in _GROUPS or not isinstance(value, str) or not value
                   for name, value in expanded.items())):
        raise ValueError(_REFRESH)
    view = org_worklog.View(db, now, "owner")
    scope = view._scope
    context = [day_start, day_end, scope.goal if scope else "", scope.epoch if scope else None]
    pages = {name: _Page(name, context, before) for name in _LANES if not lane or name == lane}
    # A quiet refresh reuses the same authorized rows for each displayed
    # continuation. It must not replay every commitment once per open lane.
    extra = {name: _Page(name, context, cursor) for name, cursor in expanded.items()}
    tools = {name: _Page(name, context, before) for name in _TOOLS if not lane or name == lane}

    def add_tool(item):
        name = "approved_tools" if item["state"] == "approved" else "tool_reviews"
        if name in tools:
            tools[name].add(item)
            if name in extra:
                extra[name].add(item)

    if pages:
        for source in (_peers(view, day_start, day_end, lane, add_tool if tools else None),
                       _projects(db, now, day_start, day_end, lane),
                       _cases(db, day_start, day_end, lane)):
            for name, card in source:
                if name in pages:
                    pages[name].add(card)
                    if name in extra:
                        extra[name].add(card)
    result = dict(now=now, day_start=day_start, day_end=day_end)
    authors = []
    if lane in ("", "decisions"):
        decisions = _Page("decisions", context, before)
        for question in org_decisions.owner_requests(db, now):
            item = {k: question[k] for k in ("id", "revision", "title", "question", "lead_id", "updated_at")}
            decisions.add(item)
            if "decisions" in extra:
                extra["decisions"].add(item)
        result["decisions"] = decisions.result()
        authors = [dict(actor=item["lead_id"]) for item in result["decisions"]["items"]]
    result["lanes"] = [dict(id=name, **page.result()) for name, page in pages.items()]
    cards = [item for group in result["lanes"] for item in group["items"]]
    if tools:
        for item in _tools(scope, (day_start,day_end) if pages else ()):
            add_tool(item)
        if lane or any(page.count for page in tools.values()):
            for name, page in tools.items():
                result[name] = page.result()
                authors.extend(dict(actor=r["author"], member=r["reviewer"]) for r in result[name]["items"])
    if extra:
        result["expanded"] = {name: page.result() for name, page in extra.items()}
        for name, page in result["expanded"].items():
            if name == "decisions":
                authors.extend(dict(actor=item["lead_id"]) for item in page["items"])
            elif name in _TOOLS:
                authors.extend(dict(actor=r["author"], member=r["reviewer"]) for r in page["items"])
            else:
                cards.extend(page["items"])
    if tools:
        visible = [item for group in (result, result.get("expanded", {})) for name in tools
                   if name in group for item in group[name]["items"]]
        _tool_usage(scope, visible)
    authors.extend(dict(actor=actor) for item in cards
                   for actor in (item["reviewer"], item.get("reporter")) if actor)
    result["names"] = view._names(cards, events=authors)
    return result
