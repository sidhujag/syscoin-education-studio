"""Studio Apps for signed shared work and its owner controls.

The outer Apps call selects a specific tool. The existing domain receiver gets
the original, independently signed request. No provider or worker runs here.
"""

from dataclasses import replace

from . import cloud_assembly, org_founder, org_peer_compute as cpu, org_peer_hosts
from . import org_peer_resources as uses, org_peer_services, org_store as store
from .agent_store import digest, encode
from .app_native import Action, App, Reply, Tool
from .peer_participation import REVIEW_REASONS


def _text(title, maximum=240):
    return dict(type="string", title=title, maxLength=maximum)


def _number(title, maximum=2**53-1, minimum=1):
    return dict(type="integer", title=title, minimum=minimum, maximum=maximum)


_BATCH = _text("Team batch", 64)
_USE = _number("Use receipt ID")
_JOB = _number("Job ID")
_PERMISSION = _number("Permission ID")
_REASON = _text("Reason")
_PURPOSE = _text("Purpose")
_GRANT = _text("Current grant", 64)
_OPERATION = _text("Original request ID", 100)
_METHOD = _text("Method", 100)
_ARGUMENTS = dict(type="object", title="Method arguments")
_BEFORE = _number("Before receipt ID", minimum=0)
_JOB_TIMES = ("created", "started", "finished")


def _reply(title, result, *, actions=(), timestamps=()):
    # A large signed proof must never be shortened and presented as complete.
    if len(encode(result).encode()) > 24000:
        return Reply("Open the original resource view for the full record.", {"large": True})
    if "state" in result:
        title += " · " + result["state"]
    elif "events" in result:
        count = len(result["events"])
        title += f" · {count} receipt{'s' if count != 1 else ''}"
    return Reply(title, result, actions=tuple(actions), timestamps=timestamps)


def _key(result, args):
    # For receipt pages anchor at the first visible row, not the original query.
    if "events" in result:
        # Zero checks the latest empty page for a first use. One stays
        # before every receipt when the requested older page was empty.
        if not result["events"]:
            return 1 if args.get("before") else 0
        return result["events"][0]["id"] + 1
    if "services" in result:
        return result["services"][0]["grant_id"] if result["services"] else 0
    if "hosts" in result:
        return result["hosts"][0]["host"] if result["hosts"] else ""
    return result["id"]


def _signed(scope, name, title, description, *, command=None, channel="resource", write=False,
            optional=(), view=None, item=None, item_type=int, **inputs):
    """Only the commands explicitly registered below can reach these receivers."""
    action = command or name
    exchange = cpu.exchange if channel == "compute" else uses.exchange

    def invoke(ctx, args):
        packet = ctx.signed
        expected = dict(args, action=action)
        if write:
            expected["operation"] = ctx.request_id
        if (not ctx.placed or not packet or packet["action"] != channel
                or packet["reference"] != ctx.row["reference"]
                or digest(packet["data"]) != digest(expected)):
            raise store.Conflict("Check the original signed request.")
        result = exchange(ctx.db, ctx.now, ctx.row, packet["data"], "placed",
                          signed=packet, deployment=ctx.deployment)
        reply = _reply(title, result)
        if item:
            return replace(reply, sources=(_key(result, args), digest(result)))
        return reply

    def current(ctx, proof):
        # Only local projections. Never repeat a signed operation or expire jobs.
        try:
            if item:
                return (isinstance(proof, list) and len(proof) == 2 and type(proof[0]) is item_type
                        and digest(item(ctx, proof[0])) == proof[1])
            return digest(_reply(title, view(ctx)).data) == proof
        except store.Conflict:
            return False

    return Tool(name, title, description, invoke, inputs=inputs, recheck=current if view or item else None,
                required=tuple(k for k in inputs if k not in optional), scope=digest([channel, scope]),
                channel=channel, command=action, operation=write, write=write)


# Settings has its own live CPU inspector. Individual use proofs are Apps-only.
SETTINGS = ("compute_grant", "compute_revoke", "compute_inspect", "resource_restrict", "resource_restore")


def _team(db, *, history=False):
    row = cloud_assembly.current(db)
    if row and row["state"] == "active" and (history or not org_founder.pending(db)):
        return row["batch"]
    return ""


def control(db, now, data, *, deployment):
    """Owner Apps and Settings both require fresh auth under studio_controls."""
    fields = dict(data)
    if not (batch := _team(db)) or fields.pop("batch", None) != batch:
        raise store.Conflict(cloud_assembly._CHANGED)
    action = fields.pop("action")
    if action in ("compute_grant", "compute_revoke"):
        fields["action"] = action.removeprefix("compute_")
        return cpu.decide(db, now, fields, deployment=deployment)
    if action in ("resource_restrict", "resource_restore") and set(fields) == {"id", "operation", "reason"}:
        return uses.restrict(db, None, now, **fields, restore=action == "resource_restore")
    if set(fields) == {"id"}:
        if action == "resource_inspect":
            return uses.inspect(db, now, None, fields["id"])
        if action == "compute_inspect":
            return cpu.inspect(db, now, fields["id"], deployment=deployment)
    raise ValueError(cloud_assembly._CHANGED)


def _receipt_target(event):
    resource = {"knowledge": "Shared knowledge", "tools": "Shared tools and skills",
                "services": "Shared services and worker hosts"}[event["resource"]]
    return f"Receipt #{event['id']} · {event['name']} · {resource}"


def _times(rows, keys):
    return tuple(key for key in keys if any(row[key] > 0 for row in rows))


def _owner_tool(binding, action, title, description, **fields):
    name = action.split("_", 1)[1]
    write = name != "inspect"

    def decide(ctx, args):
        if not ctx.owner:
            raise store.Conflict("Only the owner can change team controls.")
        data = dict(args, action=action)
        if action == "compute_grant":
            # The selected recipient is checked against the current offer.
            data["actor"] = data.pop("member")
        if write:
            data["operation"] = ctx.request_id
        receipt = control(ctx.db, ctx.now, data, deployment=ctx.deployment)
        if action == "resource_inspect":
            # Only the receipt responsible for a hold can lift it. Historical
            # receipts remain readable after the original access has changed.
            actions = ()
            if receipt["allowed"] != receipt["blocked"]:
                tool = "restore" if receipt["blocked"] else "restrict"
                selection = dict(batch=args["batch"], id=receipt["id"])
                actions = (Action(tool, f"{tool.capitalize()} access", _receipt_target(receipt), selection),)
            return _reply(title, receipt, actions=actions, timestamps=("at",))
        if action == "compute_inspect":
            return _reply(title, receipt, timestamps=_times([receipt], _JOB_TIMES))
        return _reply(title, receipt)

    inputs = dict(batch=_BATCH, **fields)
    return Tool(name, title, description, decide, inputs=inputs, required=tuple(inputs),
                write=write, controls=True, fresh=True, scope=binding)


def owner_uses(db, now, *, before=0):
    """Historical owner ledger, including receipts from a prior team."""
    return dict(uses.overview(db, None, now, before=before), batch=_team(db, history=True))


def _owner_uses(ctx, args):
    if not ctx.owner or org_founder.pending(ctx.db):
        raise store.Conflict("Refresh the active team.")
    page = owner_uses(ctx.db, ctx.now, before=args.get("before", 0))
    if not (batch := page["batch"]):
        raise store.Conflict("Refresh the active team.")
    actions = [Action("inspect", "Inspect receipt", _receipt_target(event), dict(batch=batch, id=event["id"]),
                      row=i, group="events") for i, event in enumerate(page["events"])]
    if before := page["before"]:
        actions.append(Action("uses", "Next page", f"Resource use before receipt #{before}", dict(before=before)))
    return _reply("Resource use", page, actions=actions,
                  timestamps=_times(page["events"], ("at",)))


def _review(ctx):
    from . import org_peer_review
    page, offered = org_peer_review._view(ctx.db, ctx.actor, ctx.now, standing=True, deployment=ctx.deployment)
    return dict(page=page, offered=offered)


def _resources(ctx):
    if ctx.owner:
        if batch := _team(ctx.db):
            scope = digest([batch])
            yield Tool("uses", "Resource use", "Read the latest receipts or continue before a receipt ID.",
                       _owner_uses, inputs=dict(before=_BEFORE), scope=scope)
            yield _owner_tool(scope, "resource_inspect", "Inspect receipt",
                           "Check a signed use receipt. Service arguments and results stay private.", id=_USE)
            yield _owner_tool(scope, "resource_restrict", "Restrict access",
                           "Hold this member’s access to the resource on this receipt.", id=_USE, reason=_REASON)
            yield _owner_tool(scope, "resource_restore", "Restore access",
                           "Lift the hold on this receipt. Service approvals must be renewed.", id=_USE, reason=_REASON)
        return
    if not ctx.placed:
        return
    scope = ctx.shared
    manager = scope and scope.direction and scope.seat(ctx.actor).rank != "staff"
    # A lost review acknowledgement is recoverable even after sharing stops.
    if manager or ctx.db.execute("""SELECT 1 FROM org_arrival_receipts
            WHERE applicant=%s AND action='resource:supervise' LIMIT 1""", (ctx.row["id"],)).fetchone():
        yield _signed(digest([ctx.row["reference"]]), "receipt", "Review receipt",
                      "Check the original decision and checksum without repeating the action.",
                      operation=_OPERATION, checksum=_text("Decision checksum", 64))
    if not scope or not scope.direction:
        return
    yield _signed(scope.grant, "catalog", "Shared access",
                  "Check the current shared goal and permitted resource types.",
                  view=lambda c: uses._catalog(c.db, scope))
    if manager:
        yield _signed(scope.grant, "uses", "Resource use", "List use receipts in your reporting line.",
                      command="overview", before=_BEFORE, optional=("before",),
                      item=lambda c, key: uses.overview(c.db, c.actor, c.now, before=key))
        yield _signed(scope.grant, "inspect", "Inspect receipt", "Read one signed use receipt.", id=_USE,
                      item=lambda c, key: uses.inspect(c.db, c.now, c.actor, key))
        yield _signed(scope.grant, "restrict", "Restrict access",
                      "Hold this member’s access to the resource on this receipt.",
                      id=_USE, reason=_REASON, write=True)
        yield _signed(scope.grant, "review", "Review activity", "Read recent uses and CPU grants for review.",
                      command="notice", grant=_GRANT, view=_review)
        yield _signed(scope.grant, "decision", "Review decision",
                      "Restrict one offered resource or revoke one offered CPU permission.",
                      command="supervise", grant=_GRANT, target=_text("Offered target"),
                      stamp=_text("Offer stamp", 64), reason=dict(_REASON, enum=list(REVIEW_REASONS)), write=True)


def _service_result(ctx, key):
    row = org_peer_services._record(ctx.db, ctx.actor, key=key)
    return org_peer_services._result(ctx.shared, ctx.deployment, row)


def _services(ctx):
    if not (seat := org_peer_services.binding(ctx.shared, ctx.deployment)):
        return
    key = digest([seat, ctx.deployment])
    services = org_peer_services._services(ctx.db, ctx.now, ctx.actor, ctx.deployment, seat)

    yield _signed(key, "list", "Approved services", "List approved methods, prices and remaining limits.",
                  command="services", grant=_GRANT, after=_text("Next page", 64), optional=("grant", "after"),
                  item=lambda c, first: org_peer_services._page(services, seat, c.deployment, {}, first=first))
    if services:
        current = digest([key, [(s["grant_id"], s["revision"], s["target"]) for s in services]])
        fields = dict(grant=_GRANT, grant_id=_PERMISSION, revision=_number("Permission revision"),
                      target=_text("Approved target"), method=_METHOD, arguments=_ARGUMENTS, purpose=_PURPOSE)
        yield _signed(current, "preview", "Preview cost", "Check the plan and maximum cost without reserving funds.",
                      **fields)
        yield _signed(current, "request", "Request service", "Reserve the approved amount and queue this exact plan.",
                      **fields, digest=_text("Plan digest", 64), write=True)
    yield _signed(key, "result", "Service result", "Check the original operation’s receipt and permitted result.",
                  grant=_GRANT, operation=_OPERATION, item=_service_result)


def _host_result(ctx, key):
    # Existing outcomes outlive a listing heartbeat, but not the original authority.
    job = ctx.db.execute("SELECT * FROM org_peer_host_jobs WHERE id=%s AND applicant=%s AND actor=%s",
                         (key, ctx.row["id"], ctx.actor)).fetchone()
    offer = job and org_peer_hosts._authorized(ctx.db, ctx.now, job["host"])
    return org_peer_hosts._result(ctx.db, ctx.now, offer, job)


def _host_page(ctx, first):
    if not (seat := org_peer_hosts._binding(ctx.db, ctx.shared)):
        raise store.Conflict("Check the current host permission.")
    entries=list(org_peer_hosts.offers(ctx.shared,ctx.row,seat,complete=True))
    start=0 if not first else next((i for i,h in enumerate(entries) if h["host"]==first),None)
    if start is None:
        raise store.Conflict("Check the current host inventory.")
    return uses.inventory_page(entries,seat,"peer-hosts",{},"hosts",start=start)


def _hosts(ctx):
    if not (seat := org_peer_hosts._binding(ctx.db, ctx.shared)):
        return
    fields = dict(host=_text("Host ID", 64), grant=_GRANT)
    yield _signed(seat, "list", "Worker hosts", "Discover live offers without starting any work.", command="hosts",
                  grant=_GRANT, after=_text("Next page", 64), optional=("grant","after"),
                  item=_host_page, item_type=str)
    if next(org_peer_hosts.offers(ctx.shared, ctx.row, seat), None):
        yield _signed(seat, "request", "Request host work",
                      "Queue a listed method, such as capacity or launch_workers. Launch needs staffing approval.",
                      command="host_request", write=True, **fields, method=_METHOD, purpose=_PURPOSE,
                      arguments=_ARGUMENTS)
    yield _signed(seat, "result", "Host result", "Check progress or collect the original result.",
                  command="host_result", **fields, operation=_OPERATION, item=_host_result)


def _owner_cpu(ctx, args):
    if not ctx.owner or not (batch := _team(ctx.db)):
        raise store.Conflict("Refresh the active team.")
    report = cpu.owner(ctx.db, ctx.now, deployment=ctx.deployment)
    actions = [Action("inspect", "Inspect CPU job", f"CPU job #{job['id']} · {job['name']} · {job['state']}",
                      dict(batch=batch, id=job["id"]), row=i, group="jobs")
               for i, job in enumerate(report["jobs"])]
    times = _times(report["jobs"], _JOB_TIMES) + _times(report["grants"], ("expires", "revoked"))
    return _reply("CPU permissions and jobs", dict(report, batch=batch), actions=actions, timestamps=times)


def _compute(ctx):
    if ctx.owner:
        if batch := _team(ctx.db):
            scope = digest([batch, ctx.deployment])
            yield Tool("overview", "CPU permissions and jobs",
                       "Review eligible members, server availability, quotas and job status.",
                       _owner_cpu, scope=scope, controls=True)
            yield _owner_tool(scope, "compute_inspect", "Inspect CPU job",
                           "Read the program, numeric output and signed proof.", id=_JOB)
            if cpu._open(ctx.db) and ctx.deployment:
                yield _owner_tool(scope, "compute_grant", "Grant CPU time",
                               "Allow a limited number of public numeric experiments on one server.",
                               member={**_text("Recipient member ID", 100), "x-studio-picker": "member"}, scope=_text("Recipient scope", 64),
                               slot=_text("Server slot", 100), revision=_number("Server revision"),
                               limit=_number("Job limit", cpu._JOBS), minutes=_number("Minutes", cpu._MINUTES))
            yield _owner_tool(scope, "compute_revoke", "Revoke CPU access",
                           "End one permission and cancel its queued jobs.", id=_PERMISSION)
        return
    if not (ctx.placed and ctx.deployment):
        return
    view = cpu._View(ctx.db, ctx.now, ctx.deployment)
    member = view.members.get(ctx.actor)
    if not member or member[3] != ctx.row["reference"]:
        return
    scope = digest([member[1], ctx.deployment])
    yield _signed(scope, "status", "My CPU access", "Read your current quotas and jobs.", channel="compute",
                  view=lambda c: cpu._status(view, c.actor))
    if grant := next(cpu._permissions(view, ctx.actor), None):
        token = cpu._token(grant)
        yield _signed(token, "submit", "Submit CPU job", "Check status first. A new numeric job needs available quota.",
                      channel="compute", write=True, grant=_GRANT, purpose=_PURPOSE, program=_text("Program", 6000))
        yield _signed(token, "pull", "CPU result", "Collect one signed CPU job receipt and available output.",
                      channel="compute", grant=_GRANT, id=_JOB, item=lambda c, key: cpu._pull(c.db, grant, key))
    if view.scope.seat(ctx.actor).rank != "staff":
        yield _signed(scope, "overview", "Team CPU jobs", "Review CPU use in your reporting line.",
                      channel="compute", view=lambda c: cpu._report(view, c.actor))
        yield _signed(scope, "inspect", "Inspect CPU job", "Read the program, numeric output and signed proof.",
                      channel="compute", id=_JOB,
                      item=lambda c, key: cpu.inspect(c.db, c.now, key, actor=c.actor, deployment=c.deployment))
        yield _signed(scope, "revoke", "Revoke CPU access", "End one current permission in your reporting line.",
                      channel="compute", write=True, id=_PERMISSION, reason=_REASON)


APPS = (
    App("studio.resources", "Shared resources", "Check shared access, review receipts and resolve restrictions.",
        _resources, controls=True),
    App("studio.services", "Shared services", "Preview costs and request approved service operations.", _services),
    App("studio.hosts", "Worker hosts", "Find capacity, request worker launches and check progress.", _hosts),
    App("studio.compute", "Shared CPU", "Run public numeric experiments and review CPU permissions.",
        _compute, controls=True),
)
