"""Wake a signed agent on a committed change. The mailbox remains the source of truth."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
import json
import os
from pathlib import Path
import threading
import time

from . import agent_arrival as wire, agent_arrival_mail, agent_cloud, agent_stream, agent_worker
from .agent import Agent


def _members(fleet, args, slots, host):
    """Derive the audience from this operator's current configuration, never an incoming frame."""
    eligible = {name: None for name in slots if name not in args.pending and
                (args.mail or args.mail_tools or args.participate != 0 or getattr(args, "live_route", None) or
                 host and name == host.parent)}
    from . import agent_observation_turn
    # An explicit shared observation-wake grant makes a text-only listener
    # useful even if automatic semantic replies or voluntary work stay off.
    for name in slots:
        if name not in eligible and name not in args.pending:
            try:
                agent=Agent(fleet.slot(name))
                with agent.store() as db:
                    if agent_observation_turn.enabled(db,shared=True):
                        eligible[name]=None
            except (OSError,ValueError,agent_cloud.StoreError):
                continue
    if host:
        from . import agent_hiring as team
        parent = Agent(fleet.slot(host.parent))
        team._parent(parent, host)
        with parent.store() as db:
            for row in team._slots(db):
                if (row["state"] == "placed" and row["slot"] not in slots
                        and row["terms"] == team._terms(host) and host.grants):
                    eligible[row["slot"]] = row
    return eligible


def _answer(fleet, name, row, area, args, host, *, links=None):
    """A hint can accelerate a signed delivery, never start an unrelated personal goal."""
    if row is not None:
        from . import agent_hiring as team
        parent = Agent(fleet.slot(host.parent))
        agent = team._child(fleet, parent, row)
        mail, tools = True, True
        resources = host.resources or host.owner_resources
        transport = wire.https(host.origin)
    else:
        agent = Agent(fleet.slot(name))
        mail, tools = args.mail or args.mail_tools, args.mail_tools
        resources = bool(args.resources)
        transport = None
    with agent.store() as db:
        cursor = agent_cloud._cursor(db)
        link = wire._link(db)
        if (not link or link["state"] != "placed"
                or db.execute("SELECT paused FROM person").fetchone()[0]):
            return "idle"
        if row is not None:
            transport, agent.path._sponsored = team._sponsored(db, host, row, transport)
    if row is not None:
        # Same read-only first-placement check as a scheduled turn. An old
        # operator grant does not follow a new application by the same key.
        team._start(agent, host, row)
    if area != "chat" and host and name == host.parent:
        from . import agent_host
        agent_host.serve(fleet, host, wake=area == "work")
    answer = None
    from . import agent_observation_turn
    with agent.store() as db:
        observation_wake=agent_observation_turn.enabled(db,shared=True)
    if (mail and area=="all") or (observation_wake and area in ("all","chat")):
        agent_cloud._observe_mail(agent,transport)
    if mail:
        # Startup and reconnect issue an "all" hint. Periodic worker sweeps
        # also catch up while ordinary actionable messages are processed.
        # Chat wakes retain their existing fast signed inbox; its current
        # deliveries are copied before reply, independent of event replay.
        pushed = None
        if links and area in ("chat", "all"):
            pushed = links.take_mail(name, agent)
            if row is not None:
                # A connection lock can outlive a placement, even on poll fallback.
                with agent.store() as db:
                    if not agent.path._sponsored(db):
                        return "check slot"
        answer = partial(agent_arrival_mail.idle, agent, transport, mail_tools=tools, resources=resources,
                         distinguish_wait=True, pushed=pushed,
                         decide=row is None and getattr(args, "decide", False),
                         **({"apps": True} if row is None and getattr(args, "apps", False) else {}),
                         mail_policy=None if row is not None else getattr(args, "mail_policy", None))
    # The hint supplies no authority. Use the same limits and cursor as timed polls.
    from . import agent_activity
    status = agent_activity.begin(agent, transport)
    state = "check slot"
    try:
        cfg = host if row is not None else args
        state = agent_cloud._studio_turn(agent, cursor, transport, answer, area=area,
                                        participate=cfg.participate,
                                        allow_paid_participation=cfg.allow_paid_participation,
                                        oversee_participation=cfg.oversee_participation,
                                        resources=host.resources if row is not None else args.resources == "all")
        return state
    finally:
        status.finish(state)


class Inbox:
    """Coalesce hints per local slot, including ones received during a previous answer."""
    def __init__(self, *, mail_policy=None):
        self.mail_policy = mail_policy
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.pending = {}

    def wake(self, name, area):
        with self.lock:
            if name in self.pending and self.pending[name] != area:
                area = "all"
            self.pending[name] = area
            self.event.set()

    def take(self):
        with self.lock:
            self.event.clear()
            pending, self.pending = self.pending, {}
            return pending

    def sync(self, fleet, args, slots, host):
        options = {}
        try:
            seats = _members(fleet, args, slots, host)
            names = list(seats)
            if args.live_route:
                names += [n for n in slots if n not in seats and n not in args.pending]
            for name in names:
                child = seats.get(name)
                caps = []
                if child is not None:
                    from . import agent_hiring as team
                    try:
                        parent = Agent(fleet.slot(host.parent))
                        team._start(team._child(fleet, parent, child), host, child)
                    except Exception:
                        continue
                if child is not None or args.mail_tools or args.mail:
                    caps.append("inbox")
                    if child is not None or args.mail_tools:
                        from . import agent_memory
                        with Agent(fleet.slot(name)).store() as db:
                            if agent_memory.settings(db):
                                caps.append("context")
                if (args.live_route or host and host.voice_socket and
                        (host.parent == name or child is not None and dict(child).get("voice_socket"))):
                    caps.append("voice")
                options[name] = tuple(sorted(caps))
        except Exception:
            options = {}
        self.links.sync(fleet, list(options), capabilities=options)

    def respond(self, argv, changes):
        args, slots, plan, host = agent_worker.configuration(argv)
        args.mail_policy = self.mail_policy
        with agent_cloud.deployment() as fleet:
            if plan:
                for name in slots:
                    if name in plan.slots:
                        with Agent(fleet.slot(name)).store() as db:
                            link = wire._link(db)
                            if not link or link["origin"] != plan.origin or link["state"] != "placed":
                                args.pending.add(name)
            seats = _members(fleet, args, slots, host)

            def advance(name):
                try:
                    state = _answer(fleet, name, seats[name], changes[name], args, host,
                                    links=getattr(self, "links", None))
                    # Ready means the current private answer needs a follow-up
                    # (for instance after a lookup). Completed may leave a second
                    # message pending when a burst produced just one notification.
                    if state == "answered":
                        return "completed"
                    if state in ("ready", "completed"):
                        self.wake(name, "chat")
                except Exception:
                    # Unknown or withdrawn work waits for normal reconciliation.
                    return "check slot"
                return state

            order = [name for name in changes if name in seats]
            if len(order) < 2 or args.parallel == 1:
                return list(map(advance, order))
            with ThreadPoolExecutor(max_workers=min(args.parallel, len(order))) as pool:
                return list(pool.map(advance, order))


def serve(argv, interval, stop, *, mail_policy=None):
    """Keep the timed poll independent of push traffic, even when a socket is unavailable."""
    inbox = Inbox(mail_policy=mail_policy)
    due = 0
    try:
        args, _, _, host = agent_worker.configuration(argv)
    except (ValueError, OSError):
        return 2
    options = {}
    if args.live_route or host and host.voice_socket:
        from . import agent_call
        options["voice"] = agent_call.receiver(host, args.live_route)
    with agent_stream.Connections(inbox.wake, **options) as inbox.links:
        while not stop.is_set():
            if time.monotonic() >= due:
                if agent_worker.main(argv, online=inbox, mail_policy=mail_policy) == 2:
                    return 2
                due = time.monotonic() + interval
            else:
                if not inbox.event.wait(min(1, due - time.monotonic())):
                    continue
                if stop.is_set():
                    break
                changed = inbox.take()
                try:
                    with open(os.devnull, "w") as quiet, redirect_stderr(quiet), redirect_stdout(quiet):
                        states = inbox.respond(argv, changed)
                    if states:
                        print(json.dumps({"updates": states}))
                except Exception:
                    print(json.dumps({"updates": ["check connection"]}))
            Path("/tmp/worker-poll").write_text(str(int(time.time())))
    return 0
