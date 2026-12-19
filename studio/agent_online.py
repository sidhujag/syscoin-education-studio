"""Wake a signed agent on a committed change. The mailbox remains the source of truth."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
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
                (args.mail or args.mail_tools or args.participate or host and name == host.parent)}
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


def _answer(fleet, name, row, area, args, host):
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
        link = wire._link(db)
        if (not link or link["state"] != "placed"
                or db.execute("SELECT paused FROM person").fetchone()[0]):
            return "idle"
    if area != "chat" and host and name == host.parent:
        from . import agent_host
        agent_host.serve(fleet, host)
    if mail:
        result = agent_arrival_mail.idle(agent, transport, mail_tools=tools, resources=resources)
        if result not in ("idle", "waiting"):
            return result
    if area != "chat":
        # Honor the same opt-ins as the scheduled sweep. A socket signal
        # carries neither work instructions nor activation permissions.
        from . import agent_placement, agent_initiative
        outcome = agent_placement.idle(agent, transport=transport)
        if outcome != "idle":
            return outcome
        cfg = host if row is not None else args
        return agent_initiative.idle(agent, transport=transport,
                                     participate=cfg.participate or 0,
                                     allow_paid_participation=cfg.allow_paid_participation,
                                     oversee_participation=cfg.oversee_participation,
                                     resources=host.resources if row is not None else args.resources == "all")
    return "idle"


class Inbox:
    """Coalesce hints per local slot, including ones received during a previous answer."""
    def __init__(self):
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
        try:
            names = list(_members(fleet, args, slots, host))
        except Exception:
            names = []
        self.links.sync(fleet, names)

    def respond(self, argv, changes):
        args, slots, plan, host = agent_worker.configuration(argv)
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
                    state = _answer(fleet, name, seats[name], changes[name], args, host)
                    # Ready means the current private answer needs a follow-up
                    # (for instance after a lookup). Completed may leave a second
                    # message pending when a burst produced just one notification.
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


def serve(argv, interval, stop):
    """Keep the timed poll independent of push traffic, even when a socket is unavailable."""
    inbox = Inbox()
    due = 0
    with agent_stream.Connections(inbox.wake) as inbox.links:
        while not stop.is_set():
            if time.monotonic() >= due:
                if agent_worker.main(argv, online=inbox) == 2:
                    return 2
                due = time.monotonic() + interval
            else:
                if not inbox.event.wait(min(1, due - time.monotonic())):
                    continue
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
