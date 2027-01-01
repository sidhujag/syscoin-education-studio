"""Advance explicit personal slots once. Enrollment requires an approved local file.

Use --parallel N to offer up to N simultaneous calls across the named slots.
Spare capacity lets a personal worker select additional ready answers within
its own grants. This may spend more than a single turn. Decisions, tool
continuations and peer work still get at most one poll per named slot.
"""
import argparse
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
from threading import Lock

from . import agent_cloud
from .agent_core import POLL_STEPS
from .agent_store import identifier


_OK = {"idle", "paused", "busy", "ready", "completed", "waiting"}
_ATTENTION = {"help", "held", "failed", "unknown", "interrupted", "queued", "check slot"}
_RETRY_DEPLOYMENT = 3  # Internal to an already-running realtime scheduler.


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes offending input, which may be sensitive.
        raise ValueError("Invalid worker arguments.")


def _advance(fleet, slot, args, answer=None):
    try:
        # Isolate even an unreadable slot without retrying earlier work.
        options = dict(steps=args.steps, decide=args.decide)
        if (args.mail or args.mail_tools) and slot not in args.pending:
            options["mail"] = True
            if getattr(args, "mail_policy", None) is not None:
                options["mail_policy"] = args.mail_policy
            if args.mail_tools:
                options["mail_tools"] = True
                if getattr(args, "apps", False):
                    options["apps"] = True
        if args.participate != 0 and slot not in args.pending:
            options.update(participate=args.participate,allow_paid_participation=args.allow_paid_participation,
                           oversee_participation=args.oversee_participation)
        if slot not in args.pending and args.resources:
            options["owner_resources" if args.resources=="owner" else "resources"] = True
        if answer:
            from . import agent_activity
            status = agent_activity.begin(answer.agent)
            state = "check slot"
            try:
                state = answer.run()
            finally:
                status.finish(state)
        else:
            state = fleet.tick([slot], **options)[slot]
        if state in _OK or state in _ATTENTION:
            return state
    except Exception:
        # Never forward adapter exceptions or provider messages to a job log.
        pass
    return "check slot"


def _overlap(fleet, slot, args, answers):
    """Per-actor maintenance on the same bounded worker lanes as its answers."""
    ready = Future()
    lock = Lock()
    remaining = len(answers)

    def run(index, answer):
        nonlocal remaining
        if index == 0:
            # The first submitted lane performs the shared receipt check.
            # Every sibling waits for it, but other actors can start normally.
            ok = False
            try:
                agent_cloud._reconcile_receipts(answer.agent)
                ok = True
            except Exception:
                pass
            finally:
                ready.set_result(ok)
        if not ready.result():
            return "check slot"
        state = _advance(fleet, slot, args, answer)
        with lock:
            remaining -= 1
            last = not remaining
        if last:
            try:
                # Only the last finished lane captures private input, once.
                agent_cloud._between_turns(answer.agent,
                    mail=(args.mail or args.mail_tools) and slot not in args.pending)
            except Exception:
                if state != "unknown":
                    state = "check slot"
        return state
    return run


def _parallel(fleet, slots, args, *, online=None, argv=None):
    from . import agent_parallel
    from .agent import Agent
    # Budget one ordinary poll per distinct slot first. Never select another
    # ordinary goal on completion, failure or an uncertain receipt. Existing
    # independent online hints may use the same genuinely spare lanes.
    spare = max(0, args.parallel - len(slots))
    groups = []
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        for slot in slots:
            answers = []
            if spare and not args.decide:
                try:
                    answers = agent_parallel.choose(Agent(fleet.slot(slot)), spare + 1)
                except Exception:
                    groups.append([])
                    continue
            spare -= max(0, len(answers) - 1)
            if answers:
                run = _overlap(fleet, slot, args, answers)
                groups.append([pool.submit(run, index, answer) for index, answer in enumerate(answers)])
            else:
                groups.append([pool.submit(_advance, fleet, slot, args)])
        if online is not None:
            online.during(pool,[job for group in groups for job in group],argv,args.parallel)
    # Preserve the private one-status-per-slot interface. An uncertain call
    # or a hold must not be hidden by a sibling's successful completion.
    priority = ("unknown", "check slot", "interrupted", "failed", "help", "held", "queued",
                "paused", "busy", "waiting", "ready", "completed", "idle")
    return [min((job.result() for job in group), key=priority.index, default="check slot") for group in groups]


def _participation(value):
    if value == "ongoing":
        return None
    count = int(value)
    if not 1 <= count <= 5000:
        raise ValueError
    return count


def configuration(argv):
    parser = _Parser(prog="studio-agent-worker", allow_abbrev=False, description=__doc__)
    parser.add_argument("slots", metavar="SLOT", nargs="+", type=identifier,
                        help="One to 100 distinct slots under one operator")
    parser.add_argument("--onboard", type=Path, metavar="PATH", action="append",
                        help="Create missing named slots and join by email only as approved in this local JSON file")
    parser.add_argument("--steps", type=int, choices=range(1, POLL_STEPS+1), metavar="N",
                        help=f"Steps per poll. Ordinary work defaults to one. Standing goals may use up to {POLL_STEPS} per poll.")
    parser.add_argument("--decide", action="store_true",
                        help="Use the selected private model for initial decisions and optional group replies")
    parser.add_argument("--mail", action="store_true",
                        help="On idle slots, answer one message from the linked Studio using the selected "
                             "personal model. Replies can spend an existing paid grant. Optionally limit "
                             "paid replies to other members with grant-model --peer-calls. No external email.")
    parser.add_argument("--mail-tools", action="store_true",
                        help="Enable signed Studio messaging (--mail), not external email, and let a private model check "
                             "one scoped Studio page for an owner DM. A lookup can cost a second model call on a later poll.")
    parser.add_argument("--apps", action="store_true",
                        help="With --mail-tools, let the private model discover and use enabled Studio "
                             "apps for owner DMs. Additional decisions can spend the existing grant.")
    parser.add_argument("--participate", type=_participation, default=0, metavar="N|ongoing",
                        help="Approve 1 to 5000 voluntary decisions or ongoing participation per new "
                             "slot on its first shared goal, including private follow-up on team tasks "
                             "it accepts. Restarting does not renew a limit.")
    parser.add_argument("--allow-paid-participation", action="store_true",
                        help="Permit --participate to spend an existing private provider grant.")
    parser.add_argument("--oversee-participation", action="store_true",
                        help="Allow eligible managers to use the same --participate limit for private "
                             "reviews and restrictions of shared resources, and replies to help requests "
                             "within their original team task audience.")
    parser.add_argument("--resources", choices=("owner","all"),
                        help="Offer granted resources while answering the owner with --mail-tools. "
                             "Use all to offer them on voluntary decisions too. Selection and a private "
                             "report can each require a further model call.")
    parser.add_argument("--serve-resources", type=Path, metavar="PATH",
                        help="Serve shared operations approved by this server's operator.")
    parser.add_argument("--live-route", default="", metavar="ROUTE",
                        help="In serve mode, answer authorized private calls through this granted OpenAI route.")
    parser.add_argument("--parallel", type=int, default=1, choices=range(1, 17), metavar="N",
                        help="Offer 1 to 16 lanes across slots (default 1). Extra answers can incur charges.")
    args = parser.parse_intermixed_args(argv)
    if args.apps and not args.mail_tools:
        raise ValueError("Use --apps with --mail-tools.")
    slots = list(dict.fromkeys(args.slots))
    if len(slots) > 100 or (args.allow_paid_participation or args.oversee_participation) and args.participate == 0:
        raise ValueError
    if args.live_route:
        from . import agent_inference, agent_models
        if args.serve_resources or agent_models.capabilities(args.live_route)["provider"] != "openai":
            raise ValueError("Choose one voice configuration and a funded Live route.")
        agent_inference._id(args.live_route.partition(":")[2])
    plan, host, args.pending = None, None, set()
    if args.serve_resources:
        from . import agent_hiring, agent_host
        host = agent_hiring.config(args.serve_resources)
        if host.parent not in slots:
            raise ValueError
    if args.onboard:
        from . import agent_onboarding
        if len(args.onboard) != 1:
            raise ValueError
        plan = agent_onboarding.load(args.onboard[0])
    return args, slots, plan, host


def main(argv=None, *, online=None, mail_policy=None, retry_deployment=False):
    try:
        args, slots, plan, host = configuration(argv)
        args.mail_policy = mail_policy
        if host:
            from . import agent_hiring, agent_host
        if plan:
            from . import agent_onboarding
    except (ValueError, OSError, RecursionError):
        print(json.dumps({"error": "invalid arguments"}))
        return 2

    states, agents = [], {}
    result = {}
    deployment_boundary=False
    try:
        # Keep driver and provider diagnostics out of the command's output.
        with open(os.devnull, "w") as quiet, redirect_stderr(quiet), redirect_stdout(quiet):
            deployment_boundary=True
            with agent_cloud.deployment() as fleet:
                deployment_boundary=False
                if plan:
                    from . import agent_arrival
                    for slot in slots:
                        if slot not in plan.slots:
                            continue
                        args.pending.add(slot)
                        try:
                            agent = agents[slot] = agent_onboarding.open_slot(fleet, slot, plan)
                            with agent.store() as db:
                                link = agent_arrival._link(db)
                                if link and link["state"] == "placed" and link["origin"] == plan.origin:
                                    args.pending.remove(slot)
                        except Exception:
                            pass
                if online is not None:
                    online.sync(fleet, args, slots, host)
                if host and host.parent not in args.pending:
                    try:
                        result["host"] = agent_host.serve(fleet, host)
                    except Exception:
                        result["host"] = "check host"
                if args.parallel > 1:
                    states = _parallel(fleet, slots, args,online=online,argv=argv)
                else:
                    for slot in slots:
                        states.append(_advance(fleet, slot, args))
                if host:
                    # Existing children have independent grants and personal work,
                    # including while the server cannot reach Studio.
                    try:
                        options = {"parallel": args.parallel} if args.parallel > 1 else {}
                        if len(slots) > 1:
                            options["exclude"] = slots
                        if online is not None and args.parallel>1:
                            options.update(online=online,argv=argv)
                        result["workers"] = agent_hiring.run_team(fleet, host, **options)
                    except Exception:
                        result["workers"] = ["check slot"]
                # An unavailable mailbox must not postpone another slot's ordinary work.
                if plan:
                    result["onboarding"] = [
                        agent_onboarding.advance(fleet, slot, plan, agent=agents[slot]) if slot in agents else
                        "check onboarding" if slot in plan.slots else "off" for slot in slots]
                deployment_boundary=True  # Only connection open or close can request a retry.
            deployment_boundary=False
    except Exception as error:
        print(json.dumps({"error": "deployment unavailable", "states": states}))
        return _RETRY_DEPLOYMENT if retry_deployment and deployment_boundary and not isinstance(error,ValueError) else 2
    print(json.dumps(dict(states=states, **result)))
    needs_help = plan and any(state not in agent_onboarding.OK for state in result["onboarding"])
    return int(any(state not in _OK for state in states) or bool(needs_help)
               or result.get("host") == "check host" or "check slot" in result.get("workers", []))


if __name__ == "__main__":
    raise SystemExit(main())
