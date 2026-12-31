"""Signed, opt-in exchange. A board read is data, never a job or a tool call."""
import json
from typing import Any, Literal, NotRequired, TypedDict

from . import agent_arrival as arrival, agent_store
from .agent_store import digest, encode, identifier


class Organization(TypedDict):
    purpose: str
    coordinator: str
    supervisor: NotRequired[str]


class Board(TypedDict):
    actor: str
    goal: str
    enabled: bool
    grant: str
    records: list[dict[str, Any]]
    before: int
    counts: dict[str, int]
    now: int
    direction: NotRequired[str]
    organization: NotRequired[Organization]
    role_brief: NotRequired[str]
    role: NotRequired[str]
    rank: NotRequired[str]


class Intervention(TypedDict):
    when: str
    requested: bool


class CommitmentProgress(TypedDict):
    next_action: str | None
    wake_reason: str | None
    evidence_outstanding: str | None
    blockers: str | None
    intervention: Intervention | None


class ChartAxis(TypedDict):
    start: int
    count: int
    next: int | None


class NoticeSummary(TypedDict):
    count: int
    revision: str


class PlacementView(TypedDict):
    goal: str
    grant: str
    stamp: str
    packet: dict[str, Any]
    notices: NotRequired[list[list[int | str]]]
    chart: NotRequired[dict[str, ChartAxis]]
    notice_summary: NotRequired[NoticeSummary]
    more: NotRequired[int]


class Assignment(TypedDict):
    application: str
    rank: Literal["manager", "staff", "defer"]
    role: str
    sector: str
    manager: str


class Plan(TypedDict):
    placements: list[Assignment]
    partial: NotRequired[Literal[True]]


def _placement(view, plan, operation):
    request = dict(action="apply", operation=identifier(operation), stamp=view["stamp"],
                   grant=view["grant"], plan=plan)
    if "notices" in view:
        request["standing"] = True
    return request


def _outbox(db):
    db.execute("""CREATE TABLE IF NOT EXISTS peer_outbox(
        workspace TEXT, reference TEXT, operation TEXT, epoch INTEGER NOT NULL,
        checksum TEXT NOT NULL, payload TEXT NOT NULL, result TEXT,
        PRIMARY KEY(workspace,reference,operation))""")
    db.execute("CREATE INDEX IF NOT EXISTS peer_outbox_operation ON peer_outbox(operation)")


_PASS_INDEX = "peer_outbox_current_pass"


def _index_passes(db):
    # Install only with a new local publication intent. A read-only replay
    # from an older store can keep using the original receipt query.
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
        AND name=? AND tbl_name='peer_outbox'""",(_PASS_INDEX,)).fetchone():
        db.execute(f"""CREATE INDEX IF NOT EXISTS {_PASS_INDEX} ON peer_outbox(
            workspace,reference,json_extract(payload,'$.grant'),
            json_extract(payload,'$.item.target'),json_extract(payload,'$.item.receipt'))
            WHERE json_extract(payload,'$.item.result')='pass'""")


class Client(arrival.Connection):
    """One connection to an existing signed placement, independent of hosted turns.

    Do not open a personal write transaction around a call. The local intent,
    remote transaction and local acknowledgement are independent commits.
    """
    def __init__(self, agent, transport, *, before_dispatch=None, before_retry=None):
        super().__init__(agent, transport, before_dispatch=before_dispatch)
        self.before_retry = before_retry

    def _send(self, request, *, channel="board"):
        if channel=="board" and request.get("action")=="review_tool":
            from . import agent_peer_review
            agent_peer_review.outgoing(request)
        # Only these decision receipts can settle after a pause or departure.
        settle = channel in ("board", "placement", "resource") and request.get("action") == "receipt"
        payload = dict(request, operator=self._tag) if channel == "board" else request
        return self._exchange(channel, payload, settle=settle)

    def placements(self, *, standing: bool = False) -> PlacementView:
        """Founder only. Read one current bounded chart and optional visible notices."""
        request = dict(action="preview")
        if standing:
            request["standing"] = True
        return self._send(request, channel="placement")

    @staticmethod
    def _chart_axes(view):
        chart=view.get("chart")
        if not isinstance(chart,dict) or set(chart)!={"pending","current"}:
            raise ValueError("Choose a paged current placement review.")
        for axis in chart.values():
            if (not isinstance(axis,dict) or set(axis)!={"start","count","next"}
                    or type(axis["start"]) is not int or type(axis["count"]) is not int
                    or not 0<=axis["start"]<=axis["count"]
                    or axis["next"] is not None and (type(axis["next"]) is not int
                        or not axis["start"]<axis["next"]<axis["count"])):
                raise ValueError("Invalid current placement chart position.")
        return chart

    def placement_page(self, view: PlacementView, *, pending: int | None = None,
                       current: int | None = None) -> PlacementView:
        """Deliberately browse either chart axis under the same exact reviewed stamp."""
        chart=self._chart_axes(view)
        axes=dict(pending=chart["pending"]["start"] if pending is None else pending,
                  current=chart["current"]["start"] if current is None else current)
        for name,start in axes.items():
            if type(start) is not int or not 0<=start<=chart[name]["count"]:
                raise ValueError("Choose a current placement chart position.")
        result=self._send(dict(action="chart",stamp=view["stamp"],standing="notices" in view,**axes),
                          channel="placement")
        updated=self._chart_axes(result)
        if (any(result[field]!=view[field] for field in ("stamp","goal","grant"))
                or any(updated[name]["start"]!=start or updated[name]["count"]!=chart[name]["count"]
                       for name,start in axes.items())):
            raise ValueError("The placement chart changed. Review current placements first.")
        return result

    def placement_pages(self, *, standing: bool = False):
        """Explicit complete traversal, yielding bounded signed windows, never one large model input."""
        first=self.placements(standing=standing)
        yield first
        if "chart" not in first:
            return
        chart=self._chart_axes(first)
        for name,other in (("pending","current"),("current","pending")):
            start=chart[name]["next"]
            while start is not None:
                page=self.placement_page(first,**{name:start,other:chart[other]["count"]})
                yield page
                start=page["chart"][name]["next"]

    def placement_notices(self, view: PlacementView, start: int) -> dict:
        """Open the next explicit marker page for the selected visible chart window."""
        if "notices" not in view or type(start) is not int or start<0:
            raise ValueError("Choose the current standing review position.")
        request=dict(action="notices",stamp=view["stamp"],start=start)
        if "chart" in view:
            request.update({name:axis["start"] for name,axis in self._chart_axes(view).items()})
        page=self._send(request,channel="placement")
        if (not isinstance(page.get("notices"),list) or "more" in page
                and (not page["notices"] or page["more"]!=start+len(page["notices"]))):
            raise ValueError("Invalid current placement review page.")
        return page

    def applicant(self, view: PlacementView, application: str) -> dict:
        """Read an unabridged application only while the review is current."""
        request = dict(action="profile", application=application, stamp=view["stamp"], standing="notices" in view)
        return self._send(request, channel="placement")

    def place(self, view: PlacementView, plan: Plan, *, operation: str) -> dict:
        """Apply one chart to the reviewed snapshot. A held result requires a fresh review."""
        return self._send(_placement(view, plan, operation), channel="placement")

    def placement_receipt(self, view: PlacementView, plan: Plan, *, operation: str) -> dict | None:
        """Recover counts without applying or refreshing the chart."""
        request = dict(action="receipt", operation=operation, checksum=digest(_placement(view, plan, operation)))
        saved = self._send(request, channel="placement")
        return saved["result"] if saved["committed"] else None

    def _complete_commitments(self, task, target, grant):
        more=task.pop("commitments_more",None)
        if more is None:
            return
        if (not isinstance(more,dict) or set(more)!={"version","count"}
                or not isinstance(more["version"],str) or type(more["count"]) is not int
                or not isinstance(task["commitments"],list) or more["count"]<=len(task["commitments"])):
            raise ValueError("Invalid task commitment page.")
        version,count=more["version"],more["count"]
        items=task["commitments"]
        while len(items)<count:
            start=len(items)
            part=self._send(dict(action="task_history",grant=grant,target=target,
                                 commitments=dict(version=version,start=start)))
            if (not isinstance(part,dict) or set(part)!={"target","version","start","commitments"}
                    or part["target"]!=target or part["version"]!=version or type(part["start"]) is not int
                    or part["start"]!=start or not isinstance(part["commitments"],list) or not 0<len(part["commitments"])<=count-start):
                raise ValueError("Invalid task commitment page.")
            items.extend(part["commitments"])
        if digest(task)!=version:
            raise ValueError("The current task changed. Refresh its commitments.")

    def sync(self, *, before: int = 0) -> Board:
        """One page, newest first. A grant belongs to the returned goal and assignment."""
        page=self._send(dict(action="sync",before=before))
        for row in page["records"]:
            if "task" in row:
                self._complete_commitments(row["task"],row["id"],page["grant"])
        return page

    def pages(self, *, grant=None):
        """Read beyond the first page. Do not combine grants across a role change."""
        before = 0
        while True:
            page = self.sync(before=before)
            if grant is not None and page["grant"]!=grant:
                raise ValueError("The shared goal or current placement changed.")
            grant = page["grant"]
            yield page
            after = page["before"]
            if not after:
                return
            if type(after) is not int or after<1 or before and after>=before:
                raise ValueError("Invalid board page.")
            before = after

    def fetch(self, target, *, grant, purpose="Check this contribution against my task.", version=None):
        """Read a peer contribution or its exact release without running it."""
        from .agent_release import release_key, release_parts
        if version is not None:
            target = release_key(target, version)
        elif isinstance(target, str):
            release_parts(target)
        return self._send(dict(action="fetch",grant=grant,target=target,purpose=purpose))

    def review_source(self, card, *, grant, purpose="Inspect a submission awaiting my decision."):
        """Read the exact pending tool or skill without running it."""
        return self._send(dict(action="review_source", grant=grant, target=card["id"],
                               stamp=digest(card["review"]), purpose=purpose))

    def review_tool(self, card, *, grant, operation, decision, cases=None, report=None, reason=""):
        """Sign a private review summary or an explicit decision on the current version."""
        from . import agent_peer_review, agent_wasm
        request = dict(action="review_tool", grant=grant, operation=operation,
                       target=card["id"], stamp=digest(card["review"]), decision=decision)
        if decision!="evaluate":
            if report is not None or cases is not None:
                raise ValueError("Provide review evidence only for evaluation.")
            return self.write(dict(request,reason=reason))
        if cases is not None:
            if report is not None:
                raise ValueError("Choose local examples or an existing review report.")
            # A lost acknowledgement can follow an already committed check.
            # Recover its exact outbox entry without running the worker twice.
            with self.agent.store(write=True) as db:
                self._guard(db)
                _outbox(db)
                saved = self._saved(db,operation)
            if saved:
                report = json.loads(saved["payload"]).get("report")
                if not report or report.get("suite_sha256")!=agent_wasm.digest(cases):
                    raise ValueError("An existing peer operation has different contents.")
            else:
                selected = self.review_source(card,grant=grant)
                if selected["record"]["id"]!=card["id"] or selected["record"]["review"]!=card["review"]:
                    raise ValueError("The assigned version changed.")
                report = agent_peer_review.report(selected,cases)
        return self.write(dict(request,report=report))

    def task_history(self, target, *, grant, before=0):
        page=self._send(dict(action="task_history",target=target,grant=grant,before=before))
        self._complete_commitments(page["task"],target,grant)
        return page

    def _key(self, operation):
        return self.workspace,self.reference,identifier(operation)

    def _saved(self, db, operation):
        return db.execute("""SELECT * FROM peer_outbox WHERE workspace=? AND reference=?
                            AND operation=?""", self._key(operation)).fetchone()

    def _finish(self, operation, result):
        with self.agent.store(write=True) as db:
            self._guard(db,settle=True)
            db.execute("""UPDATE peer_outbox SET result=coalesce(result,?)
                           WHERE workspace=? AND reference=? AND operation=?""",
                       (encode(result),*self._key(operation)))
        return result

    def reconcile(self, operation):
        """Read an old local/remote acknowledgement. Never attempt a new action."""
        with self.agent.store(write=True) as db:
            self._guard(db,settle=True)
            _outbox(db)
            row = self._saved(db,operation)
        if not row:
            raise ValueError("There is no such local decision.")
        cached = json.loads(row["result"]) if row["result"] else None
        if cached is not None and "lease" not in cached:
            return cached
        # A claim acknowledgement is historical, but its lease can expire
        # or be released. Only a current signed receipt can return the lease.
        try:
            check = self._send(dict(action="receipt",operation=operation,checksum=row["checksum"]))
        except OSError:
            if cached is None:
                raise
            check = {}  # Still return the committed history while offline.
        if cached is not None:
            if not check.get("committed") or check.get("result")!=cached:
                cached.pop("lease",None)
            return cached  # A missing remote receipt cannot resend a committed claim.
        if check["committed"]:
            return self._finish(operation,check["result"])

    def resume(self, operation: str) -> dict | None:
        """Resume only an explicitly selected, locally recorded board action."""
        result = self.reconcile(operation)
        if result is not None:
            return result
        if self.before_retry:
            self.before_retry()
        with self.agent.store() as db:
            self._guard(db)
            row = self._saved(db,operation)
            if not row or row["epoch"]!=self.epoch:
                raise ValueError("Choose fresh work after a personal pause.")
        return self._finish(operation,self._send(json.loads(row["payload"])))

    def write(self, request):
        if not isinstance(request,dict) or request.get("action") not in arrival._BOARD_WRITES or "operator" in request:
            raise ValueError("Use a supported peer write.")
        operation = identifier(request.get("operation"))
        payload = arrival._packet(request)
        request = json.loads(payload)
        agent_store._check(request)
        checksum = digest(request)
        with self.agent.store(write=True) as db:
            seat = self._guard(db)
            _outbox(db)
            saved = self._saved(db,operation)
            if saved:
                if saved["checksum"]!=checksum:
                    raise ValueError("An existing peer operation has different contents.")
            else:
                # A fresh private operation must not leave an unresolved
                # outbox intent after a confirmed departure. Saved intents
                # retain their exact acknowledgement/reconciliation path.
                arrival._check_terminal_request(seat, "board", request)
                db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,NULL)",
                           (*self._key(operation),self.epoch,checksum,payload.decode()))
                item=request.get("item")
                if request["action"]=="publish" and isinstance(item,dict) and item.get("result")=="pass":
                    _index_passes(db)
        if saved:
            return self.resume(operation)
        return self._finish(operation,self._send(request))

    def publish(self, item: dict, *, grant: str, operation: str, reference=None, knowledge=None) -> dict:
        return self.write(dict(action="publish",grant=grant,operation=operation,item=item,
                               **({"knowledge":knowledge} if knowledge is not None else {}),
                               **({"reference":reference} if reference is not None else {})))

    def publish_skill(self, target, artifact, *, source, grant, operation, lease=None, fork=None, replaces=None):
        """Submit a public skill for review on an existing Studio request."""
        from . import agent_skill
        return self._submit(target, agent_skill.validate(artifact), source, grant, operation, lease, fork, replaces)

    def publish_tool(self, target, artifact, *, source, grant, operation, lease=None, fork=None, replaces=None):
        """Submit public source and its runtime description without executing it."""
        from . import agent_peer_tools, agent_skill
        tool = agent_peer_tools.validate(artifact)
        if agent_skill.is_skill(tool):
            raise ValueError("Use publish_skill for a procedure.")
        return self._submit(target, tool, source, grant, operation, lease, fork, replaces)

    def _submit(self, target, artifact, source, grant, operation, lease, fork, replaces):
        item = dict(kind="contribution", format="tool", target=target, title=artifact["name"],
                    body=artifact["purpose"], source=source, artifact=artifact)
        for key, value in (("lease", lease), ("fork", fork), ("replaces", replaces)):
            if value is not None:
                item[key] = value
        return self.publish(item, grant=grant, operation=operation)

    def task(self, target, step, *, grant, operation, stamp, body, member="", reference=None,
             progress: CommitmentProgress | None = None):
        """Accept a current task choice; optionally report your own shared status."""
        return self.write(dict(action="task",target=target,step=step,grant=grant,operation=operation,
                               stamp=stamp,body=body,member=member,
                               **({"reference":reference} if reference is not None else {}),
                               **({"progress":progress} if progress is not None else {})))

    def claim(self, target, *, grant, operation, seconds=900):
        return self.write(dict(action="claim",target=target,grant=grant,operation=operation,seconds=seconds))

    def release(self, target, *, grant, operation, lease):
        return self.write(dict(action="release",target=target,lease=lease,grant=grant,operation=operation))

    def withdraw(self, target, *, grant, operation, reason=""):
        return self.write(dict(action="withdraw",target=target,grant=grant,operation=operation,reason=reason))

    def close(self, target, *, grant, operation, reason=""):
        return self.write(dict(action="close",target=target,grant=grant,operation=operation,reason=reason))
