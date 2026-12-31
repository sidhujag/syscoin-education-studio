"""Coarse reference-worker telemetry. Never schedules, reserves or runs work."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading
import time

_current = ContextVar("agent_activity", default=None)
_changed = threading.Condition()
_reporters = {}
_last = {}


def install(db):
    # The idle reporter needs only outstanding work. Keep its unchanged
    # existence checks independent of completed goals and settled receipts.
    db.execute("""CREATE INDEX agent_activity_leases ON goals(deadline)
        WHERE lease!=''""")
    # The constant key keeps the original rowid scan within unfinished goals.
    # Ordering by deadline or state could scan every declined help item before
    # an earlier genuine wait, or mix expired terminal leases into this check.
    db.execute("""CREATE INDEX agent_activity_unfinished
        ON goals((state NOT IN ('completed','failed')))
        WHERE state NOT IN ('completed','failed')""")
    db.execute("""CREATE INDEX agent_activity_unknown ON agent_model_runs(actor)
        WHERE state='unknown'""")


def _state(result):
    if result in ("idle", "completed", "answered"):
        return "idle"
    if result == "paused":
        return "paused"
    if result in ("ready", "waiting", "held", "help", "busy", "unknown", "failed", "queued", "interrupted"):
        return "waiting"
    return "unknown"


def _waiting(db,actor):
    # Every queued state is an ordinary waiting fact. Seek that sparse index
    # before checking the remaining unfinished states, including settled declines.
    from .agent_store import _queue_predicate
    return bool(db.execute(f"""SELECT 1 FROM goals WHERE {_queue_predicate()}
        UNION ALL SELECT 1 FROM goals g
        WHERE g.state NOT IN ('completed','failed')
        AND NOT (g.state='help' AND EXISTS (
            SELECT 1 FROM checkpoints c WHERE c.goal=g.id AND c.step=g.step-1
            AND (c.phase='iterate' OR (c.phase='decision' AND json_extract(c.value,'$.state')=g.state))
            AND json_extract(c.value,'$.text')=g.reason
            AND json_extract(c.value,'$.action')='decline')) LIMIT 1""").fetchone()
        or (db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone()
            and db.execute("SELECT 1 FROM agent_model_runs WHERE actor=? AND state='unknown' LIMIT 1",(actor,)).fetchone())
        or (db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mail_replies'").fetchone()
            and db.execute("SELECT 1 FROM personal_mail_replies WHERE state='ready' OR state='sending' LIMIT 1").fetchone()))


def local_status(db,actor,now):
    """Existing local activity facts sampled before the next model dispatch."""
    if db.execute("SELECT paused FROM person").fetchone()[0]:
        return "paused"
    if db.execute("SELECT 1 FROM goals WHERE lease!='' AND deadline>? LIMIT 1",(now,)).fetchone():
        return "working"
    # The existing process-local worker tracker also knows ordinary
    # dispatches without a goal lease. An unresolved cold receipt alone is
    # still waiting; never consult Studio presence or infer work from it.
    if _reporters:
        from . import agent_arrival as wire
        if (link:=wire._link(db)) and link["state"]=="placed":
            placement=tuple(link[k] for k in ("workspace","reference","id","member"))
            identity=db.execute("SELECT identity FROM person WHERE actor=?",(actor,)).fetchone()
            with _changed:
                reporter=_reporters.get(placement)
                if (identity and reporter and reporter.agent.identity==identity[0]
                        and reporter.agent.actor==actor and "working" in reporter.sessions.values()):
                    return "working"
    return "waiting" if _waiting(db,actor) else "idle"


class _Reporter:
    # Keep one sender per currently tracked placement, even when the worker
    # overlaps independent answers. No transport waits on a model thread.
    def __init__(self, agent, placement, transport):
        self.agent, self.placement, self.transport = agent, placement, transport
        self.sessions = {}
        self.finished = None
        self.desired = self.pending = self.thread = None
        self.heartbeat = 0

    def change(self, state):
        if state != self.desired:
            self.desired = state
            self.pending = (state, time.time_ns())
            self.heartbeat = time.monotonic()+30
        if not self.thread:
            try:
                thread = threading.Thread(target=self.send, daemon=True)
                thread.start()
                self.thread = thread
            except RuntimeError:
                # Status is never a prerequisite for actual work.
                self.pending = self.desired = None
        _changed.notify_all()

    def send(self):
        from . import agent_arrival as wire
        while True:
            with _changed:
                if self.pending:
                    state, stamp = self.pending
                    self.pending = None
                elif not self.sessions:
                    _reporters.pop(self.placement, None)
                    return
                else:
                    # Long genuine work can renew its bounded presence. A
                    # receipt-only check never earns a working heartbeat.
                    if self.desired == "working" and "working" in self.sessions.values():
                        remaining = self.heartbeat-time.monotonic()
                        if remaining <= 0:
                            self.pending = ("working", time.time_ns())
                            self.heartbeat = time.monotonic()+30
                            continue
                        _changed.wait(remaining)
                    else:
                        _changed.wait()
                    continue
            try:
                # A local pause can arrive while the previous provider call
                # is draining. Stop advertising it as working immediately.
                with self.agent.store() as db:
                    if db.execute("SELECT paused FROM person").fetchone()[0]:
                        state = "paused"
                    elif state == "idle":
                        if db.execute("""SELECT 1 FROM goals WHERE lease!='' AND deadline>?
                                       LIMIT 1""", (int(time.time()),)).fetchone():
                            # Another worker process may own this lease. Its
                            # own report must expire or resolve on its terms.
                            continue
                        # As in settled_decision, new evidence can replace a
                        # decline with a different help reason at the same step.
                        # A committed reply can also outlive its dispatch tick.
                        if _waiting(db,self.agent.actor):
                            state = "waiting"
                # Coalesce rapid identical reports across short separate polls.
                # Use the transition's timestamp, never the eventual send time.
                with _changed:
                    now = time.monotonic()
                    for key, prior in tuple(_last.items()):
                        if now-prior[1]>120:
                            del _last[key]
                    prior = _last.get(self.placement)
                    if prior and state == prior[0] and now-prior[1]<10:
                        continue
                    # A rapid state change may share a millisecond. Order it
                    # locally without refreshing an older delayed observation.
                    if prior and stamp//1_000_000<=prior[2]//1_000_000 and prior[2]-stamp<1_000_000_000:
                        stamp = (prior[2]//1_000_000+1)*1_000_000
                    _last[self.placement] = (state,now,stamp)
                wire.report_activity(self.agent, self.transport, state,
                                     placement=self.placement, clock=lambda: stamp)
            except Exception:
                # Old deployments, withdrawal and connection loss are not a
                # reason to repeat, block or start ordinary work.
                pass


class _Track:
    def __init__(self, reporter=None):
        self.reporter = reporter
        self.context = _current.set(self if reporter else None)

    def finish(self, result):
        _current.reset(self.context)
        reporter = self.reporter
        if not reporter:
            return result
        with _changed:
            reporter.sessions.pop(self, None)
            # A sibling's wait is not hidden by another answer finishing.
            order = ("unknown", "paused", "waiting", "idle")
            reporter.finished = min(reporter.finished or _state(result), _state(result), key=order.index)
            if not reporter.sessions:
                reporter.change(reporter.finished)
                reporter.finished = None
                if not reporter.thread:
                    _reporters.pop(reporter.placement, None)
            elif "working" not in reporter.sessions.values():
                reporter.change("waiting")
            thread = reporter.thread if not reporter.sessions else None
        # Give a fast final report a chance to leave a one-shot worker.
        if thread:
            thread.join(.1)
        return result


def begin(agent, transport=None):
    try:
        from . import agent_arrival as wire
        with agent.store() as db:
            link = wire._link(db)
            if not link or link["state"] != "placed":
                return _Track()
            placement = tuple(link[k] for k in ("workspace", "reference", "id", "member"))
            origin = link["origin"]
            if transport is None:
                if not origin:
                    return _Track()
                transport = wire.https(origin)
            if getattr(transport, "studio_origin", "") != origin:
                return _Track()
        with _changed:
            reporter = _reporters.get(placement)
            if not reporter:
                reporter = _reporters[placement] = _Reporter(agent, placement, transport)
            track = _Track(reporter)
            reporter.sessions[track] = None
            return track
    except Exception:
        return _Track()


@contextmanager
def working(actor=None):
    """Announce actual dispatch/execution, not a queue or an assignment."""
    track = _current.get()
    reporter = track and track.reporter
    if not reporter or actor is not None and actor != reporter.agent.actor:
        yield
        return
    with _changed:
        before = reporter.sessions.get(track)
        reporter.sessions[track] = "working"
        reporter.change("working")
    try:
        yield
    finally:
        with _changed:
            reporter.sessions[track] = before
            if "working" not in reporter.sessions.values():
                reporter.change("waiting")
