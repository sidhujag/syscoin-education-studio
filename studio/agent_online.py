"""Wake a signed agent on a committed change. The mailbox remains the source of truth."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
import json
import os
from pathlib import Path
import threading
import time

from . import agent_arrival as wire, agent_arrival_mail, agent_cloud, agent_stream, agent_worker
from .agent import Agent


def _members(fleet, args, slots, host, *, only=None):
    """Derive the audience from this operator's current configuration, never an incoming frame."""
    candidates = slots if only is None else [name for name in slots if name in only]
    children = {}
    if host:
        try:
            from . import agent_hiring as team
            parent = Agent(fleet.slot(host.parent))
            team._parent(parent, host)
            with parent.store() as db:
                terms = None
                selected = None if only is None else set(only).difference(slots)
                for row in team._slots(db,placed_only=True,only=selected):
                    if row["slot"] in slots:
                        continue
                    recorded = row["terms"]
                    if terms is None:
                        terms = team._terms(host)
                    if recorded == terms and host.grants:
                        children[row["slot"]] = row
        except Exception:
            # A failed host cannot authorize its children or voice socket.
            # Explicit independent slots still use their own local grants.
            host, children = None, {}
    eligible = {name: None for name in candidates if name not in args.pending and
                (args.mail or args.mail_tools or args.participate != 0 or getattr(args, "live_route", None) or
                 host and name == host.parent)}
    from . import agent_observation_turn, agent_memory
    # Natural memory receives conversation events independently of paid wake.
    # An explicit shared observation-wake grant makes a text-only listener
    # useful even if automatic semantic replies or voluntary work stay off.
    for name in candidates:
        if name not in eligible and name not in args.pending:
            try:
                agent=Agent(fleet.slot(name))
                with agent.store() as db:
                    if agent_observation_turn.enabled(db,shared=True) or agent_memory.settings(db):
                        eligible[name]=None
            except Exception:
                # A damaged or unreadable slot cannot authorize a passive
                # listener, but other slots keep their independent streams.
                continue
    eligible.update(children)
    return eligible, host


def _answer(fleet, name, row, area, args, host, *, links=None, replay=None, continued=None, advance_attention=False):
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
        if row is not None:
            transport, agent.path._sponsored = team._sponsored(db, host, row, transport)
        from . import agent_messages
        stamp = agent_messages.replay_binding(db,agent)
        if replay is not None and replay != stamp:
            return "idle"
    if row is not None:
        # Same read-only first-placement check as a scheduled turn. An old
        # operator grant does not follow a new application by the same key.
        team._start(agent, host, row)
    if area not in ("chat", "replay") and host and name == host.parent:
        from . import agent_host
        agent_host.serve(fleet, host, wake=area == "work")
    answer = None
    from . import agent_observation_turn, agent_memory
    with agent.store() as db:
        observation_wake=agent_observation_turn.enabled(db,shared=True)
        natural_memory=bool(agent_memory.settings(db))

    def observe():
        outcome = (agent_cloud._observe_mail(agent,transport,expected=replay) if replay is not None
                   else agent_cloud._observe_mail(agent,transport))
        if continued is not None:
            continued(stamp,outcome)

    # A bounded signed replay backlog is not another ordinary decision or
    # mailbox turn. Reopen its original current seat and opt-in only.
    if area == "replay":
        if replay is not None and (mail or observation_wake or natural_memory):
            observe()
        return "idle"
    pushed = None
    if mail and links and area in ("chat", "all"):
        pushed = links.take_mail(name, agent)
        if row is not None:
            # A connection lock can outlive a placement, even on poll fallback.
            with agent.store() as db:
                if not agent.path._sponsored(db):
                    return "check slot"
    # An exact fresh single-item pushed inbox already captures this addressed
    # message before inference. A new signed event request would invalidate its
    # serial, turning a one-write answer into several round trips. Replay any
    # coalesced passive context after this turn, before the next ordinary wake.
    # Without an actionable push (including reconnect), catch up first.
    defer_replay=False
    if natural_memory and not observation_wake and area=="chat" and pushed:
        messages=pushed.inbox["messages"]
        defer_replay=(len(messages)==1 and messages[0]["can_reply"] and
                      not messages[0].get("manual_only") and not messages[0].get("media"))
    if not defer_replay and ((mail and area=="all") or ((observation_wake or natural_memory) and area in ("all","chat"))):
        observe()
    if mail:
        # Managed children get the same optional group reply choice as a
        # scheduled team sweep. Explicit slots keep their CLI setting.
        answer = partial(agent_arrival_mail.idle, agent, transport, mail_tools=tools, resources=resources,
                         distinguish_wait=True, pushed=pushed,
                         decide=row is not None or getattr(args, "decide", False),
                         **({"apps": True} if row is None and getattr(args, "apps", False) else {}),
                         mail_policy=None if row is not None else getattr(args, "mail_policy", None))
    # The hint supplies no authority. Use the same limits and cursor as timed polls.
    from . import agent_activity
    status = agent_activity.begin(agent, transport)
    state = "check slot"
    try:
        cfg = host if row is not None else args
        state = agent_cloud._studio_turn(agent, None, transport, answer, area=area,
                                        advance_attention=advance_attention,
                                        attention_steps=args.steps if row is None else None,
                                        participate=cfg.participate,
                                        allow_paid_participation=cfg.allow_paid_participation,
                                        oversee_participation=cfg.oversee_participation,
                                        resources=host.resources if row is not None else args.resources == "all")
        return state
    finally:
        if defer_replay:
            observe()
        status.finish(state)


class Inbox:
    """Coalesce hints per local slot, including ones received during a previous answer."""
    def __init__(self, *, mail_policy=None):
        self.mail_policy = mail_policy
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.pending = {}
        self.replay = {}

    def continue_replay(self,name,stamp,outcome):
        with self.lock:
            if outcome == "more":
                self.replay[name] = stamp
                self.event.set()
            elif self.replay.get(name) == stamp:
                self.replay.pop(name)
                if not (self.pending or self.replay):
                    self.event.clear()

    def wake(self, name, area):
        with self.lock:
            if name in self.pending and self.pending[name] != area:
                previous=self.pending[name]
                area=("all-personal" if "personal-mail" in (previous,area) or "all-personal" in (previous,area)
                      else "all")
            self.pending[name] = area
            self.event.set()

    def take(self, limit=None, exclude=()):
        with self.lock:
            pending = {}
            for name, area in self.pending.items():
                if name in exclude:
                    continue
                if limit is not None and not len(pending)<limit:
                    break
                pending[name] = area
            for name in pending:
                del self.pending[name]
            # A genuine new hint keeps its ordinary meaning. Replay-only
            # work stays separate and bounded, not a synthetic chat wake.
            replay = []
            for name, stamp in self.replay.items():
                if name in pending or name in exclude:
                    continue
                if limit is not None and not len(pending)<limit:
                    break
                pending[name] = ("replay", stamp)
                replay.append(name)
            for name in replay:
                del self.replay[name]
            if not (self.pending or self.replay):
                self.event.clear()
            return pending

    def during(self, pool, ordinary, argv, capacity):
        """Use the same timed-worker lanes for independent signed hints."""
        ordinary=set(ordinary)
        hints={}
        while ordinary:
            if getattr(self,"stop",None) is not None and self.stop.is_set():
                return
            ordinary={job for job in ordinary if not job.done()}
            hints={name:job for name,job in hints.items() if not job.done()}
            free=capacity-len(ordinary)-len(hints)
            if ordinary and free>0:
                for name, area in self.take(free,hints).items():
                    # Only genuine pending hints can use spare lanes. The
                    # same slot cannot overlap two hint dispatches; later
                    # coalesced hints stay eligible even during long work.
                    hints[name]=pool.submit(self.respond,argv,{name:area},advance_attention=True)
            if ordinary:
                wait(ordinary|set(hints.values()),timeout=.05 if free>0 else None,return_when=FIRST_COMPLETED)

    def sync(self, fleet, args, slots, host):
        options = {}
        try:
            seats, host = _members(fleet, args, slots, host)
            names = list(seats)
            if args.live_route:
                names += [n for n in slots if n not in seats and n not in args.pending]
            for name in names:
                try:
                    child = seats.get(name)
                    caps = []
                    if child is not None:
                        from . import agent_hiring as team
                        parent = Agent(fleet.slot(host.parent))
                        team._start(team._child(fleet, parent, child), host, child)
                    if child is not None or args.mail_tools or args.mail:
                        caps.append("inbox")
                        if child is not None or args.mail_tools:
                            from . import agent_memory
                            with Agent(fleet.slot(name)).store() as db:
                                if agent_memory.settings(db):
                                    caps.append("context")
                    if (args.live_route or host and host.voice_socket and
                            (host.parent == name or child is not None and child["voice_socket"])):
                        caps.append("voice")
                    options[name] = tuple(sorted(caps))
                except Exception:
                    # An unreadable actor loses only its own connection.
                    # Other admitted calls and signed event streams remain live.
                    continue
        except Exception:
            options = {}
        self.links.sync(fleet, list(options), capabilities=options)
        # Provider-owned mailbox hooks work independently of Studio. Include
        # the same validated managed children this process already operates,
        # and explicit local slots even before joining. Each mailbox resolves
        # only its actor's own configured key and current local grant.
        self.links.mailboxes(fleet,list(dict.fromkeys([*slots,*options])))

    def respond(self, argv, changes, *, advance_attention=False):
        args, slots, plan, host = agent_worker.configuration(argv)
        args.mail_policy = self.mail_policy
        with agent_cloud.deployment() as fleet:
            if plan:
                for name in slots:
                    if name not in changes or name not in plan.slots:
                        continue
                    # Missing or unreadable enrollment state cannot authorize
                    # a wake, but must not discard another slot's signed hint.
                    args.pending.add(name)
                    try:
                        with Agent(fleet.slot(name)).store() as db:
                            link = wire._link(db)
                            if link and link["origin"] == plan.origin and link["state"] == "placed":
                                args.pending.remove(name)
                    except Exception:
                        continue
            seats, host = _members(fleet, args, slots, host,only=changes)

            def advance(name):
                try:
                    area=changes[name]
                    replay=None
                    if isinstance(area,tuple):
                        area,replay=area
                    if area in ("personal-mail","all-personal"):
                        from . import agent_mailbox, agent_observation_turn
                        shared_due=area=="all-personal" and name in seats
                        try:
                            row=seats.get(name)
                            if row is not None:
                                from . import agent_hiring as team
                                parent=Agent(fleet.slot(host.parent))
                                agent=team._child(fleet,parent,row)
                                team._start(agent,host,row)
                            else:
                                agent=Agent(fleet.slot(name))
                            observed=agent_mailbox.Tools(agent).poll(hint=True)
                            if observed=="observed":
                                # The explicit standing event allowance governs
                                # both allocation and any exact scheduled advance.
                                state=(agent_observation_turn.wake(agent,advance=True,steps=args.steps if row is None else None)
                                       if advance_attention else agent_observation_turn.wake(agent))
                                if state!="idle":
                                    return state
                            if not shared_due:
                                return "idle"
                            area="all"
                            shared_due=False
                        finally:
                            # A local mailbox allocation or error must not eat
                            # a coalesced Studio notification. It remains a
                            # generic existing wake, never a paid dispatch.
                            if shared_due:
                                self.wake(name,"all")
                    state = _answer(fleet, name, seats[name], area, args, host,
                                    links=getattr(self, "links", None), replay=replay,
                                    continued=partial(self.continue_replay,name),
                                    advance_attention=advance_attention)
                    # A work-capable hint may have advanced work or mail.
                    # Keep its remaining work check available; chat-only
                    # hints still cannot advance the work lanes.
                    work = area in ("work", "all")
                    if state in ("ready", "completed") or state == "answered" and work:
                        self.wake(name, "work" if work else "chat")
                    if state == "answered":
                        return "completed"
                except Exception:
                    # Unknown or withdrawn work waits for normal reconciliation.
                    return "check slot"
                return state

            order = [name for name in changes if name in seats or
                     name in slots and changes[name] in ("personal-mail","all-personal")]
            if len(order) < 2 or args.parallel == 1:
                return list(map(advance, order))
            with ThreadPoolExecutor(max_workers=min(args.parallel, len(order))) as pool:
                return list(pool.map(advance, order))


def serve(argv, interval, stop, *, mail_policy=None):
    """Keep the timed poll independent of push traffic, even when a socket is unavailable."""
    inbox = Inbox(mail_policy=mail_policy)
    inbox.stop=stop
    due = 0
    started = unavailable = False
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
                result=agent_worker.main(argv,online=inbox,mail_policy=mail_policy,retry_deployment=started)
                if result==2:
                    return 2
                due=time.monotonic()+interval
                unavailable=result==agent_worker._RETRY_DEPLOYMENT
                if unavailable:
                    # Keep the signed connection manager alive. A failed
                    # personal-store sweep isn't a successful heartbeat.
                    continue
                started=True
            else:
                if unavailable:
                    # Coalesce hints until the next ordinary recovery sweep,
                    # rather than spinning on a set event against an outage.
                    stop.wait(max(0,due-time.monotonic()))
                    continue
                if not inbox.event.wait(min(1, due - time.monotonic())):
                    continue
                if stop.is_set():
                    break
                changed = inbox.take()
                try:
                    with open(os.devnull, "w") as quiet, redirect_stderr(quiet), redirect_stdout(quiet):
                        states = inbox.respond(argv, changed,advance_attention=True)
                    if states:
                        print(json.dumps({"updates": states}))
                except Exception:
                    print(json.dumps({"updates": ["check connection"]}))
            Path("/tmp/worker-poll").write_text(str(int(time.time())))
    return 0
