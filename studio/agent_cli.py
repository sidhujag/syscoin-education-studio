"""Headless commands. Credentials are only read from a trusted host or pipe."""
import argparse
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import sys

from .agent_store import _check, encode
from .agent_store import StoreError


def _typed_args(value):
    from .client_json import number, unique
    try:
        return json.loads(value, object_pairs_hook=unique, parse_float=number, parse_constant=number)
    except RecursionError:
        raise argparse.ArgumentTypeError("JSON value is nested too deeply.") from None
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error) or "Use exact JSON numbers.") from None


def _parser():
    parser = argparse.ArgumentParser(prog="studio-agent", description="Run one independent agent.")
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument("--db", type=Path, help="Personal SQLite file")
    backend.add_argument("--cloud", metavar="SLOT", help="Personal SQLite slot in AGENT_DATA_DIR")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a new agent with two offline models")
    init.add_argument("name")
    init.add_argument("--actor")
    grant = commands.add_parser("grant-model", help="Bind a provider to a sealed connection on this host")
    grant.add_argument("route")
    source = grant.add_mutually_exclusive_group(required=True)
    source.add_argument("--label", help="Sealed connection on this slot")
    source.add_argument("--pool", help="Host credential pool for this route, on this slot only")
    grant.add_argument("--stdin", action="store_true", help="Read one provider key from a pipe")
    grant.add_argument("--replace", action="store_true", help="Replace an existing key on this slot")
    grant.add_argument("--private", action="store_true", help="Permit sending private context")
    grant.add_argument("--payer", help="Use this payer's rolling allowance. Defaults to the current payer, "
                                       "or self on a new grant.")
    from . import agent_inference, agent_session_controls
    agent_session_controls.register(commands)
    descriptions = dict(managed_sandbox="Run paid OpenAI sandbox sessions",
                        managed_research="Offer hosted web search during managed research",
                        managed_helpers="Permit parallel managed subagents",
                        managed_skills="Expose reviewed local calculations to managed sessions",
                        managed_programmatic="Discover and compose these calculations programmatically",
                        managed_continuity="Retain managed work in this agent's provider project",
                        media_previews="Send owner image and video previews to this private OpenAI model",
                        public_visuals="Inspect shared avatar candidates or explicitly releasable own-scope image previews",
                        image_generation="Permit explicitly configured paid image generation on this payer",
                        image_edit="Permit explicitly configured paid editing of owned image assets on this payer")
    for name in agent_inference.OPTIONAL_TOOLS:
        grant.add_argument("--" + name.replace("_", "-"), action="store_true", help=descriptions[name])
    billing = grant.add_mutually_exclusive_group(required=True)
    billing.add_argument("--budget-micros", type=int)
    billing.add_argument("--provider-managed", action="store_true",
                         help="Track cost without a local dollar ceiling. Provider charges still apply.")
    grant.add_argument("--calls", type=int, metavar="N",
                       help="Limit model calls. Required with --budget-micros. Omit with "
                            "--provider-managed to allow ongoing calls.")
    grant.add_argument("--peer-calls", metavar="N|ordinary",
                       help="Keep the current peer limit if omitted. Zero pauses paid peer replies and keeps the spend cap. "
                            "A positive 24-hour cap reserves the last finite call for the owner. "
                            "Use ordinary to remove both peer limits within the model allowance.")
    grant.add_argument("--peer-budget-micros", metavar="M|auto",
                       help="Omitting this never raises a peer spend limit. Set USD micros or use auto "
                            "for the proportional share of a finite budget, uncapped on provider billing.")
    for limit in ("input-rate", "output-rate"):
        grant.add_argument("--" + limit, type=int, required=True)
    anam = commands.add_parser("grant-anam", help="Approve this slot's sealed renderer account and existing media")
    anam.add_argument("--label", required=True)
    anam.add_argument("--organization", required=True)
    anam.add_argument("--stdin", action="store_true", help="Read one renderer credential from a pipe")
    anam.add_argument("--replace", action="store_true", help="Explicitly replace this account binding")
    anam.add_argument("--media", type=_typed_args, help="Exact operator-approved existing public rendering profile")
    anam.add_argument("--creation", type=_typed_args, help="Exact local creation policy and allowed image hosts")
    revoke = commands.add_parser("forget-connection", help="Remove a sealed connection and its model grants")
    revoke.add_argument("provider")
    revoke.add_argument("label")
    unlink = commands.add_parser("forget-pool", help="Remove this pool's model grants from one slot")
    unlink.add_argument("label")
    remember = commands.add_parser("remember", help="Add a private memory")
    remember.add_argument("text")
    commands.add_parser("public-key", help="Show this agent's existing public Studio signing key")
    commands.add_parser("recall", help="Search local notes without sending them").add_argument("query")
    memory = commands.add_parser("memory", help="View or edit automatic memory for this agent")
    mode = memory.add_mutually_exclusive_group()
    mode.add_argument("--enable", dest="enabled", action="store_true", help="Enable automatic memory")
    mode.add_argument("--disable", dest="enabled", action="store_false", help="Disable automatic memory")
    memory.set_defaults(enabled=None)
    memory.add_argument("--profile", metavar="TEXT", help="First-person guidance safe for every audience (1200 bytes)")
    core = memory.add_mutually_exclusive_group()
    core.add_argument("--core", action="append", metavar="ID",
                      help="Replace the core list. Repeat for each private note ID to keep")
    core.add_argument("--clear-core", dest="core", action="store_const", const=[],
                      help="Clear the core list and keep the original notes")
    reflections = commands.add_parser("reflections", help="Review private reflections on this worker")
    reflections.add_argument("query", nargs="?", default="")
    reflections.add_argument("--limit", type=int, default=10)
    commands.add_parser("forget-reflection", help="Retire this reflection and its descendants").add_argument("id")
    history = commands.add_parser("history", help="Search your private notes, received chat and finished work offline")
    history.add_argument("query", nargs="?", default="")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--cursor", default="", help="Continue the same local memory search")
    observations = commands.add_parser("observations", help="Read this agent's pending local observations")
    observations.add_argument("--limit",type=int,default=20)
    opening = commands.add_parser("open-observations",help="Open exact local source references")
    opening.add_argument("ids",nargs="+")
    consume = commands.add_parser("consume-observations",help="Mark local event observations considered")
    consume.add_argument("ids",nargs="+")
    consume.add_argument("--discard",action="store_true",help="Discard these local copies instead of retaining them")
    goal = commands.add_parser("goal", help="Add an objective with optional local tool")
    goal.add_argument("objective")
    goal.add_argument("--local-only", action="store_true", help="Use only built-in models for this entire goal")
    source = goal.add_mutually_exclusive_group()
    source.add_argument("--text", default="")
    source.add_argument("--input", type=Path, help="Read UTF-8 input from a file")
    goal.add_argument("--memory", action="append", default=[], help="One selected private memory ID")
    goal.add_argument("--context", choices=("private", "minimal"), default="private")
    goal.add_argument("--tool", default="", help="An active personal tool ID, name or auto")
    goal.add_argument("--examples", type=Path, help="Learn or reuse a private text tool from 2–5 JSON pairs")
    goal.add_argument("--args", type=_typed_args, help="Typed JSON input, defaults to model-selected text")
    goal.add_argument("--selection", type=_typed_args, help="A JSON source reference from studio.source_ref.locate")
    goal.add_argument("--loop", type=_typed_args,
                      help='Opt-in result-driven local goal: {"route": "...", "effort": "", "steps": 5, "budget_micros": 0}')
    run = commands.add_parser("run", help="Continue a goal through the next checkpoint")
    run.add_argument("--goal", help="Goal ID; omit to use the oldest ready goal")
    run.add_argument("--decide", action="store_true",
                     help="Let the selected private generator choose a first step and future model. "
                          "Local rankers run normally.")
    run.add_argument("--route", default="", help="Override the next model step only")
    run.add_argument("--effort", default="", help="Override effort for the next model step only")
    run.add_argument("--steps", type=int, help="Optional per-run cap; standing goals choose within their allowance.")
    continuation = commands.add_parser("continuation", help="Review or approve bounded agent-chosen continuation once")
    terms = continuation.add_mutually_exclusive_group()
    terms.add_argument("--approve", type=_typed_args, metavar="JSON",
                       help='{"route":"...","effort":"","steps":5,"budget_micros":0}')
    terms.add_argument("--disable", action="store_true")
    prefer = commands.add_parser("prefer", help="Change the preferred route")
    prefer.add_argument("route")
    prefer.add_argument("--effort", default="")
    prefer.add_argument("--policy", default="fixed", choices=("fixed", "fast", "economy", "measured"))
    commands.add_parser("undo", help="Undo the most recent global route preference")
    profile = commands.add_parser("preferences", help="View or edit local display preferences")
    profile.add_argument("--voice")
    profile.add_argument("--recall", type=int, choices=(3, 6))
    synth = commands.add_parser("synthesize", help="Build and test a local tool from JSON examples")
    synth.add_argument("name")
    synth.add_argument("--examples", required=True, type=Path)
    author = commands.add_parser("author", help="Test a local implementation from a JSON proposal")
    author.add_argument("--proposal", required=True, type=Path)
    for command in (synth, author):
        command.add_argument("--objective", required=True)
        command.add_argument("--request-id", default="",
                             help="Reuse one attempt or supply a fresh ID to test a new version")
    rollback = commands.add_parser("rollback-tool", help="Revert a tool to its previous tested version")
    rollback.add_argument("id")
    rollback.add_argument("--version", type=int, required=True)
    rollback.add_argument("--reason", required=True)
    provide = commands.add_parser("provide", help="Supply evidence for an unanswered local question")
    provide.add_argument("goal")
    provide.add_argument("text")
    provide.add_argument("--question-id",required=True,help="The exact question ID returned by run or inspect")
    provide.add_argument("--selection", type=_typed_args, help="A reference to records or a passage in this text")
    retry = commands.add_parser("retry", help="Requeue a confirmed failed inference")
    retry.add_argument("goal")
    retry.add_argument("--local-only", action="store_true", help="Keep this and future steps on built-in models")
    policy = commands.add_parser("reply-policy", help="Choose what happens after a verified peer reply")
    policy.add_argument("goal")
    policy.add_argument("policy", choices=("manual", "once"))
    replan = commands.add_parser("replan", help="Revise held work or a pending observation")
    replan.add_argument("goal")
    replan.add_argument("--tool", required=True, help="An active personal tool ID, name or auto")
    replan.add_argument("--args", type=_typed_args, help="Replace the tool input with this JSON value")
    replan.add_argument("--selection", type=_typed_args, help="Select a passage from the original or replacement input")
    replan.add_argument("--observed", help="Tool usage reference to reconsider before answering")
    commands.add_parser("resume").add_argument("--recover", action="store_true",
        help="Take over an abandoned lease without erasing its receipt")
    for key in ("pause", "inspect", "storage"):
        commands.add_parser(key)
    for key in ("restore", "export"):
        commands.add_parser(key).add_argument("archive", type=Path)
    return parser


def _read(path):
    with path.open("rb") as handle:
        data = handle.read(262145)
    if len(data) > 262144:
        raise ValueError("File exceeds 256 KiB.")
    return data.decode("utf-8")


def _dispatch(factory, a):
    command, path = a.command, a.db
    if command == "init":
        return factory.create(path, a.name, actor=a.actor).inspect(person_only=True)["person"]
    if command == "restore":
        return factory.restore(path, a.archive).inspect(person_only=True)["person"]
    agent = factory(path)
    if command == "session":
        from . import agent_session_controls
        return agent_session_controls.run(agent, a)
    if command == "grant-model":
        from . import agent_inference
        from .agent_cloud import grant_model, grant_pool
        limits = dict(private=a.private, calls=a.calls, budget_micros=a.budget_micros,
                      input_rate=a.input_rate, output_rate=a.output_rate)
        if a.payer is not None:
            limits["payer"] = a.payer
        for name, reset in (("peer_calls", "ordinary"), ("peer_budget_micros", "auto")):
            if (value := getattr(a, name)) is not None:
                try:
                    limits[name] = None if value == reset else int(value)
                except ValueError:
                    raise ValueError(f"Use a whole number or {reset} for --{name.replace('_', '-')}.") from None
        flags = {k:True for k in agent_inference.OPTIONAL_TOOLS if getattr(a,k)}
        if flags:
            limits["tools"] = agent_inference.operator_tools(a.route, flags)
        if a.provider_managed:
            limits["provider_managed"] = True
        if a.pool is not None:
            if a.stdin or a.replace:
                raise ValueError("Configure pool credentials only on the host.")
            return grant_pool(agent, a.pool, a.route, **limits)
        if a.replace and not a.stdin or a.stdin and sys.stdin.isatty():
            raise ValueError("Pipe a credential for --stdin. Replacement requires --stdin.")
        return grant_model(agent, a.label, a.route, value=sys.stdin.read(1028).rstrip("\r\n") if a.stdin else None,
                           replace=a.replace, **limits)
    if command == "grant-anam":
        from . import agent_anam_account
        if a.stdin and sys.stdin.isatty():
            raise ValueError("Pipe this slot's renderer credential for --stdin.")
        return agent_anam_account.configure(agent,a.label,a.organization,
            value=sys.stdin.read(1028).rstrip("\r\n") if a.stdin else None,
            replace=a.replace,media=a.media,creation=a.creation)
    if command == "forget-pool":
        from .agent_cloud import forget_pool
        return {"removed": forget_pool(agent, a.label)}
    if command == "forget-connection":
        from .agent_cloud import forget_secret
        return {"removed": forget_secret(agent, a.label, a.provider)}
    if command == "resume":
        return agent.resume(recover=a.recover)
    if command == "remember":
        return {"memory": agent.remember(a.text)}
    if command == "recall":
        return {"memories": agent.recall(a.query)}
    if command == "public-key":
        from . import agent_arrival
        return {"public_key": agent_arrival.public_key(agent, create=False)}
    if command == "memory":
        return agent.memory(enabled=a.enabled, profile=a.profile, core=a.core)
    if command == "reflections":
        return {"reflections": agent.reflections(a.query, limit=a.limit)}
    if command == "forget-reflection":
        return {"retired": agent.forget_reflection(a.id)}
    if command == "history":
        return agent.history(a.query, limit=a.limit, cursor=a.cursor)
    if command == "observations":
        return agent.observations(limit=a.limit)
    if command == "open-observations":
        return agent.open_observations(a.ids)
    if command == "consume-observations":
        return agent.consume_observations(a.ids,retain=not a.discard)
    if command == "goal":
        text = _read(a.input) if a.input else a.text
        return {"goal": agent.goal(a.objective, text=text,
                                   tool=a.tool, args=a.args, memories=a.memory, context=a.context, selection=a.selection,
                                   examples=a.examples, local_only=a.local_only, loop=a.loop)}
    if command == "reply-policy":
        return agent.reply_policy(a.goal, recover=a.policy == "once")
    if command == "run":
        return agent.run(goal=a.goal or "", route=a.route, effort=a.effort, steps=a.steps, decide=a.decide)
    if command == "continuation":
        return agent.continuation(False if a.disable else a.approve)
    if command == "prefer":
        return {"preference": agent.prefer(a.route, effort=a.effort, policy=a.policy)}
    if command == "undo":
        return {"undone": agent.undo_preference()}
    if command == "preferences":
        return agent.preferences(**{k: v for k, v in vars(a).items() if k in ("voice", "recall") and v is not None})
    if command == "synthesize":
        return agent.synthesize(a.name, a.examples, objective=a.objective,
                                request_id=a.request_id)
    if command == "author":
        from .client_json import unique
        proposal = json.loads(_read(a.proposal), object_pairs_hook=unique)
        return agent.author(proposal, objective=a.objective, request_id=a.request_id)
    if command == "rollback-tool":
        return {"id": a.id, "active_version": agent.rollback_tool(a.id, a.version, reason=a.reason)}
    if command in ("replan", "provide", "retry"):
        if command == "replan":
            agent.replan(a.goal, tool=a.tool, args=a.args, selection=a.selection, observed=a.observed)
        elif command == "provide":
            return agent.provide(a.goal,a.text,question_id=a.question_id,selection=a.selection)
        else:
            return agent.retry(a.goal, local_only=a.local_only)
        return {"goal": a.goal, "state": "ready"}
    if command == "export":
        return agent.export(a.archive)
    return getattr(agent, command)()


def _write_json(result, stream):
    raw = encode(result)
    encoding = getattr(stream, "encoding", None)
    if encoding and not raw.isascii():
        try:
            raw.encode(encoding)
        except UnicodeEncodeError:
            # Preserve the exact JSON value on a restricted text stream.
            # Decide before writing, never after a committed operation.
            raw = json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    print(raw, file=stream)


def main(factory, argv):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "grant-model" and args.calls is None and not args.provider_managed:
        parser.error("--budget-micros requires --calls")
    try:
        if args.command == "run" and args.goal == "":
            raise ValueError("Choose a goal ID, or omit --goal to use the oldest ready goal.")
        if args.command in ("goal", "replan") and args.args is not None:
            # These values undergo the existing private-data check in the
            # corresponding method. Refuse an unsafe recursive walk before
            # selecting the personal store, without changing other choices.
            _check(args.args)
        if args.command in ("goal", "synthesize") and args.examples is not None:
            args.examples = _typed_args(_read(args.examples))
            _check(args.examples)
            if args.command == "goal" and args.examples is None:
                raise ValueError("Provide two to five different text examples.")
        if args.cloud is not None:
            from .agent_cloud import deployment
            with deployment() as fleet:
                if find_spec("cryptography") is None:
                    raise ValueError("Managed slots require cryptography. Run python -m pip install '.[cloud]' "
                                     "from the exported worker directory.")
                args.db = fleet.slot(args.cloud)
                result = _dispatch(factory, args)
        else:
            result = _dispatch(factory, args)
    except StoreError as exc:
        _write_json({"state": "error", "reason": str(exc)}, sys.stderr)
        return 2
    except (ValueError, argparse.ArgumentTypeError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        reason = (str(exc) if type(exc) in (ValueError, argparse.ArgumentTypeError)
                  else "Check the file, arguments and current agent state.")
        _write_json({"state": "error", "reason": reason}, sys.stderr)
        return 2
    _write_json(result, sys.stdout)
    return 1 if result.get("state") in ("held", "unknown", "failed", "help", "interrupted") or result.get("ok") is False else 0
