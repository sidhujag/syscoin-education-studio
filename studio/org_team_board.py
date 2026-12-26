"""Current owner Work lanes, projected inside the caller's read-only snapshot.

An opportunity or assignment is one task. Contributions and work attachments
are evidence for it. Neither a message nor a presence report starts a task.
"""

import heapq
import re

from . import org_activity, org_coordination, org_decisions, org_lineage, org_peers
from . import org_project_sources, org_quality, org_research, org_sessions, org_work_state, org_worklog
from .agent_store import digest
from .peer_participation import reported_help


_LANES = ("ready", "working", "attention", "review", "done")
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
            match = re.fullmatch(r"([0-9a-f]{64}):([0-9]{1,19}):([a-z]+:[0-9]{1,19})", before)
            if not match or self.cursor(int(match[2]), match[3]) != before:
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
        page = dict(count=self.count, items=[row[2] for row in shown], before=before)
        if self.boundary:
            # The count before the cursor can change while the owner browses.
            page["offset"] = self.offset
        return page


def _short(text):
    if not text:
        return ""
    return text if len(text) <= 300 else text[:299] + "…"


def _card(card, *, update="", blocker="", next_action="", reviewer="", commitments=()):
    return dict(card, update=_short(update), blocker=_short(blocker), next_action=_short(next_action),
                reviewer=reviewer or "", commitments=list(commitments))


def _peer(view, board, entry):
    card = view._peer(entry, board)
    projection = org_work_state.peer(board, entry, card)
    if not projection:
        return
    lane, state, people, picked = projection
    card.update(assignees=projection.assignees(entry["claimant"]))
    if card["closed"]:
        card.update(updated=entry["changed"])
        return lane, _card(card, update=entry["reason"], commitments=people)

    update = ""
    if state in ("question", "revise"):
        update = entry["task"]["curation"]["body"]
    elif state == "approved":
        update = "Contribution approved. Task still open."
    # Never combine one contributor's blocker with someone else's next step.
    progress = picked["progress"] if picked and picked["state"] in ("working", "accepted") else {}
    if picked:
        # A different contributor may have advanced the task more recently.
        # Preserve the actual report's attribution and clock separately.
        card.update(reporter=picked.get("reviewer") or picked["member"], reported_at=picked["at"])
        if progress.get("blockers") or progress.get("next_action") or reported_help(progress):
            card["reported_at"] = picked["progress_source"]["at"]
    card.update(state=state)
    return lane, _card(card, update=picked["body"] if picked else update,
                       blocker=progress.get("blockers"), next_action=progress.get("next_action"),
                       commitments=people)


def _peers(view, start, end, lane):
    scope = view._scope
    if not scope:
        return
    # Skip closed history outside the local day *before* loading task logs.
    # Each batch is a complete set of branches, including contribution
    # replacements, lease validity, current seats and withdrawn evidence.
    with view.db.stream("""SELECT id FROM org_peer_entries
            WHERE goal=%s AND kind='opportunity'
              AND ((state IN ('open','claimed') AND %s) OR (state='closed' AND %s AND changed>=%s AND changed<%s))
            ORDER BY id""", (scope.goal, lane != "done", lane in ("", "done"), start, end)) as rows:
        while batch := rows.fetchmany(_PEER_BATCH):
            roots = [row[0] for row in batch]
            board = org_peers.Board(scope, opportunities=roots, task_order=True)
            for key in roots:
                if item := _peer(view, board, board.records.get(key)):
                    yield item


def _projects(db, now, start, end):
    # Batch the predicates of org_activity._project, Inputs.projects and
    # org_coordination.evidence_issue. Preserve all original child-project
    # inputs. A workflow checks the exact review update and both work pins.
    # A reassignment of an old completion cannot move it into today.
    with db.stream("""SELECT p.id,p.title,p.status,p.updated_at,p.proposer_id,p.manager_id,
            p.lead_id,p.work_id,p.blocker,CASE WHEN u.kind='update' THEN u.body END AS latest,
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
        LEFT JOIN LATERAL (SELECT created_at FROM org_project_updates
            WHERE project_id=p.id AND kind!='reassign' AND status='done'
            ORDER BY id DESC LIMIT 1) done ON p.status='done'
        WHERE (p.status!='done' OR b.phase='owner' OR (coalesce(done.created_at,p.updated_at)>=%s
               AND coalesce(done.created_at,p.updated_at)<%s))
          AND b.source_id IS NULL AND b.phase IS DISTINCT FROM 'archived'
          AND NOT EXISTS (SELECT 1 FROM org_reading WHERE project=p.id OR
                          member_id IN (p.proposer_id,p.manager_id,p.lead_id))
          AND NOT EXISTS (SELECT 1 FROM org_project_updates h WHERE h.project_id=p.id
                          AND h.work_id IN (SELECT id FROM org_simulated_work))
          AND NOT EXISTS (SELECT 1 FROM org_project_updates h WHERE h.project_id=p.id
                          AND h.member_id IS NULL AND h.kind='reassign' AND h.body LIKE 'Simulated reading · %%')
          AND NOT EXISTS (SELECT 1 FROM org_work w JOIN org_work n ON w.root=n.root AND n.version>w.version
                          WHERE w.id IN (b.engineering_work,b.marketing_work))""", (start, end)) as rows:
        while batch := rows.fetchmany(_BATCH):
            inputs = org_lineage.Inputs()
            held = inputs.filter(db, now, "update", (ref for row in batch for ref in row["sources"]))
            works = {row["id"]: [row["work_id"], *org_coordination.work_refs(row)] for row in batch}
            hidden = inputs.filter(db, now, "work", (ref for refs in works.values() for ref in refs))
            visible = [dict(r) for r in batch if not held.intersection(r["sources"])
                       and not hidden.intersection(works[r["id"]])]
            for row in org_project_sources.visible(db, visible, inputs.project_fields):
                state = row["status"]
                if state not in ("paused", "blocked") and row["phase"]:
                    state = row["phase"]
                reviewer = ""
                if state in ("done", "accepted"):
                    lane = "done"
                elif state in ("owner", "check_engineering", "check_marketing"):
                    lane = "review"
                    reviewer = "owner" if state == "owner" else row["manager_id"]
                elif state in ("blocked", "paused"):
                    lane = "attention"
                elif state in ("proposed", "plan"):
                    lane = "ready"
                else:
                    lane = "working"
                item = org_activity._result(f'project:{row["id"]}', row["title"], state, lane == "done",
                    row["completed"] if lane == "done" else row["updated_at"],
                    "owner" if row["phase"] else row["proposer_id"], row["manager_id"], row["lead_id"])
                yield lane, _card(item, update=row["latest"], blocker=row["blocker"], reviewer=reviewer)


def _cases(db, start, end):
    # Only support cases, under the same held-brief and public-question
    # boundaries as org_activity._case. Never surface the answer or conversation.
    held = ""
    if db.table_exists("org_public_briefs"):
        held = "AND NOT EXISTS (SELECT 1 FROM org_public_briefs WHERE case_id=c.id AND held=1)"
    automatic = ("EXISTS (SELECT 1 FROM org_public_questions WHERE case_id=c.id)"
                 if db.table_exists("org_public_questions") else "FALSE")
    with db.stream(f"""SELECT c.id,c.title,c.status,c.updated_at,c.lead_id,c.next_action,c.answered_at,
            {automatic} AS automatic,h.note,c.decision,m.active
        FROM org_cases c JOIN org_members m ON m.id=c.lead_id
        LEFT JOIN org_case_history h ON h.case_id=c.id AND h.revision=c.revision
        WHERE (c.status!='answered' OR (c.answered_at>=%s AND c.answered_at<%s))
          AND c.lead_id NOT IN (SELECT member_id FROM org_reading)
          AND EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=c.id)
          AND NOT EXISTS (SELECT 1 FROM org_coding WHERE case_id=c.id) {held}""", (start, end)) as rows:
        for row in rows:
            lane, state = org_work_state.case(row["status"], row["active"], row["decision"])
            card = org_activity._result(f'case:{row["id"]}', row["title"], state, lane == "done",
                row["answered_at"] if lane == "done" else row["updated_at"],
                "studio" if row["automatic"] else "owner", "", row["lead_id"])
            if state == "needs_assignment":
                card["assignees"] = []
            yield lane, _card(card, update=row["note"], blocker=row["decision"],
                              next_action=row["next_action"] if lane != "done" else "")


def _retained(db, now, start, end):
    # Only upgraded historical fixtures have these optional sources. Respect
    # each archive's source checks, including private notebook withdrawals.
    if org_research.scopes_installed(db):
        for row in db.execute(org_research._OPEN + """ AND m.active=1 AND m.sector=a.sector
                AND a.actor NOT IN (SELECT member_id FROM org_reading)"""):
            if row["notes"] != "[]" and not org_research._live(db, row):
                continue
            proposed = row["decision"] == "propose"
            reviewer = row["parent_id"] if proposed else row["reviewer"]
            card = org_activity._result(f'research:{row["id"]}', row["title"], row["decision"],
                False, row["decided"], row["origin"], reviewer, row["actor"])
            yield "review" if proposed else "ready", _card(card, reviewer=reviewer if proposed else "",
                                                           update=row["reason"] or org_research._waiting(db, now, row["actor"]))
    if org_sessions.policy(db):
        yield from _sessions(db, now, start, end)
    if db.table_exists("org_cloud_jobs"):
        # No current executor exists for these jobs. The existing owner
        # projection alone can validate a historical registration and receipt.
        for key, state in db.execute("""SELECT j.id,j.status FROM org_coding j
                JOIN org_cloud_jobs c ON c.job_id=j.id
                WHERE (j.status IN ('opened','uncertain','revision_requested')
                    OR (j.status='accepted' AND j.updated_at>=%s AND j.updated_at<%s))
                AND NOT EXISTS (SELECT 1 FROM org_coding n WHERE n.case_id=j.case_id AND n.id>j.id)""",
                (start, end)):
            if item := org_activity.card(db, now, f"job:{key}"):
                lane = {"accepted": "done", "opened": "review"}.get(state, "attention")
                yield lane, _card(item)


def _sessions(db, now, start, end):
    # Completion and evaluation are different records. A pending review
    # belongs in Review even if execution completed on an earlier day.
    touched = org_activity._session_updated(db)
    pending = ("""OR EXISTS (SELECT 1 FROM org_quality WHERE job=org_sessions.id
                 AND status IN ('pending','revise') AND followup IS NULL)""" if org_quality.installed(db) else "")
    detailed = db.table_exists("org_session_lookups") and db.table_exists("org_steers")
    with db.stream(f"""SELECT id,title,actor AS lead_id,actor,state AS status,kind,verify,
            session,event_id,{touched} AS touched
        FROM org_sessions WHERE {org_sessions.visible_sql(db)}
          AND actor NOT IN (SELECT member_id FROM org_reading)
          AND event_id NOT IN (SELECT id FROM org_simulated_events) AND cancel=0
          AND (state IN {org_sessions.OPEN} OR state='unresolved'
               OR state='completed' AND (({touched}>=%s AND {touched}<%s) {pending}))""",
            (start, end)) as rows:
        while batch := rows.fetchmany(_BATCH):
            inputs = org_lineage.Inputs()
            hidden = inputs.filter(db, now, "event", (row["event_id"] for row in batch))
            jobs = [dict(row) for row in batch if row["event_id"] not in hidden
                    and (not detailed or org_sessions.sources_current(db, row, now, inputs))]
            org_quality.details(db, jobs)
            scopes = [job["research_scope"]["scope_id"] for job in jobs if job.get("research_scope")]
            origins = dict(db.execute("SELECT id,origin FROM org_research_scopes WHERE id=ANY(%s::bigint[])",
                                      (scopes,))) if scopes else {}
            for job in jobs:
                quality = job.get("quality", {})
                scope = job.get("research_scope") or {}
                supervisor = quality.get("reviewer") or scope.get("reviewer")
                state, reviewer = job["status"], ""
                if state == "completed":
                    review = quality.get("status")
                    if review == "pending":
                        lane, reviewer, state = "review", quality["reviewer"], "submitted"
                    elif review == "revise":
                        lane, state = "attention", "changes"
                    elif not start <= job["touched"] < end or review == "archived":
                        continue
                    elif review not in (None, "met") or (not review and job["verify"]):
                        lane, state = "attention", review or "unscored"
                    else:
                        lane = "done"
                else:
                    # A retained hosted session can carry a stale 'running'
                    # marker. It cannot establish current agent execution.
                    lane = "ready" if state == "queued" else "attention"
                    if state in ("running", "starting", "stopping"):
                        state = "unknown"
                item = org_activity._result(f'session:{job["id"]}', job["title"], state, lane == "done",
                    job["touched"], origins.get(scope.get("scope_id"), job["actor"]), supervisor, job["actor"])
                yield lane, _card(item, reviewer=reviewer)


def read(db, now, *, day_start, day_end, lane="", before=""):
    """Read a short overview or continue one lane in this owner snapshot."""
    if (type(day_start) is not int or type(day_end) is not int or not 0 <= day_start < day_end <= 2**63 - 1
            or lane not in ("", *_LANES, "decisions") or not isinstance(before, str) or bool(lane) != bool(before)):
        raise ValueError(_REFRESH)
    view = org_worklog.View(db, now, "owner")
    scope = view._scope
    context = [day_start, day_end, scope.goal if scope else "", scope.epoch if scope else None]
    pages = {name: _Page(name, context, before) for name in _LANES if not lane or name == lane}
    if pages:
        for source in (_peers(view, day_start, day_end, lane), _projects(db, now, day_start, day_end),
                       _cases(db, day_start, day_end), _retained(db, now, day_start, day_end)):
            for name, card in source:
                if name in pages:
                    pages[name].add(card)
    result = dict(now=now, day_start=day_start, day_end=day_end)
    authors = []
    if lane in ("", "decisions"):
        decisions = _Page("decisions", context, before)
        for question in org_decisions.owner_requests(db, now):
            decisions.add({k: question[k] for k in ("id", "revision", "title", "question", "lead_id", "updated_at")})
        result["decisions"] = decisions.result()
        authors = [dict(actor=item["lead_id"]) for item in result["decisions"]["items"]]
    result["lanes"] = [dict(id=name, **page.result()) for name, page in pages.items()]
    cards = [item for group in result["lanes"] for item in group["items"]]
    people = [c for item in cards for c in item["commitments"]]
    authors.extend(dict(actor=item["reviewer"]) for item in cards if item["reviewer"])
    result["names"] = view._names(cards, commitments=people, events=authors)
    return result
