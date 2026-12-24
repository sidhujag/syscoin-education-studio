"""Mail registry and owner controls. Only a placed signer gets private worker tools."""
from functools import cache
from itertools import islice

from . import app_worker_mail, cloud_learning, org_grants, org_peer_access, org_worker_mail as inbox
from . import org_correspondence as mail, org_store as store
from .agent_store import digest
from .app_native import Action, App, Reply, Tool


_MAX = 2**53 - 1
_HOURS = dict(type="integer", minimum=1, maximum=inbox.MAX_HOURS, title="Hours, up to inbox expiry")
_CONTACT_HOURS = mail.MAX_CONSENT // 3600
_SELECTION = dict(type="string", title="Selection from Inbox permissions", maxLength=64)
_KINDS = {"inquiry": "inquiries", "contact": "contacts", "receipt": "items"}
_PAGE = 6
_ID = {"type": "integer", "minimum": 1, "maximum": _MAX, "title": "Record number"}
_KIND = {"type": "string", "enum": list(_KINDS), "title": "Record type"}
_UNAVAILABLE = "Choose a current Mail record."


def _owner(ctx):
    if not ctx.owner or ctx.actor != "owner":
        raise PermissionError


def _view(ctx):
    _owner(ctx)
    return mail.view(ctx.db, ctx.now)


def _changes(ctx):
    # Never include a sender, consent text or receipt in a change notification.
    if ctx.agent:
        return app_worker_mail.changes(ctx)
    return mail._hash(_view(ctx))


def _number(args):
    return store.integer(args["id"], 1, _MAX, "record number")


def _records(item, row=None):
    """Actions only describe the owner's visible record. The normal handlers recheck it."""
    kind, key = item["kind"], item["id"]
    if kind == "inquiry":
        label = f"Inquiry #{key} · {item['actor']} · {item['sender']}"
    elif kind == "contact":
        label = f"Contact #{key} · {item['actor']} · {item['address']} · {item['name']}"
    else:
        action = {"email_reply": "Reply", "email_send": "Contact email", "meeting": "Calendar reply"}
        label = f"Email #{key} · {item['actor']} · {action.get(item['action'], 'Email')} · {item['status']}"
    target = app_worker_mail.label(label)
    if row is not None:
        yield Action("read", "View record", target, dict(kind=kind, id=key), row=row)
    if kind == "contact" and item["withdrawn"] is None:
        # A pending email can make the contact unavailable but consent is still withdrawable.
        yield Action("withdraw", "Withdraw consent", target, dict(id=key), row=row)
    if kind == "receipt" and item["status"] in ("queued", "checking") and item["finished"] is None:
        yield Action("cancel", "Cancel unsent email", target, dict(id=key), row=row)


_TIMES = ("at", "confirmed_at", "expires_at", "withdrawn", "created", "finished")


def _search(ctx, args):
    rows = _view(ctx)
    term = store.clean(args.get("query", ""), 120, "search", optional=True).casefold()
    offset = store.integer(args.get("cursor", 0), 0, _MAX, "offset")
    matches = []
    # Search AFTER the normal projection and its limits. A hidden subject,
    # full inbox or internal route must not change pages or match counts.
    for kind, group in _KINDS.items():
        for item in rows[group]:
            if not term or term in kind or any(
                    term in str(v).casefold() for v in item.values() if v is not None):
                matches.append(dict(kind=kind, **item))
    page = matches[offset:offset + _PAGE]
    end = offset + len(page)
    summary = (f"Mail records {offset + 1}–{end} of {len(matches)}."
               if page else "No matching Mail records on this page.")
    actions = [action for row, item in enumerate(page) for action in _records(item, row)]
    more = end if end < len(matches) else None
    if more is not None:
        actions.append(Action("search", "Next page", f"Mail records from {more + 1}", dict(args, cursor=more)))
    return Reply(summary, dict(items=page, next=more), actions=tuple(actions), timestamps=_TIMES)


def _read(ctx, args):
    rows = _view(ctx)
    kind, key = args["kind"], _number(args)
    if kind not in _KINDS:
        raise store.Conflict(_UNAVAILABLE)
    for row in rows[_KINDS[kind]]:
        if row["id"] == key:
            summary = f"{kind.capitalize()} #{key}."
            if kind == "receipt":
                summary = f"Email #{key} is {row['status']}. " + {
                    "accepted": "Provider acceptance does not confirm delivery.",
                    "unknown": "Check the provider before any further action. No automatic retry."
                }.get(row["status"], "Delivery is unconfirmed.")
            item = dict(kind=kind, **row)
            return Reply(summary, item, actions=tuple(_records(item)), timestamps=_TIMES)
    raise store.Conflict(_UNAVAILABLE)


def _status(ctx, args):
    return _read(ctx, {"kind": "receipt", "id": args["id"]})


def _decide(ctx, **action):
    data = dict(request_id=ctx.request_id, **action)
    return cloud_learning.decide(ctx.db, ctx.now, data, deployment=ctx.deployment)["result"]


def _withdraw(ctx, args):
    result = _decide(ctx, action="mail_withdraw", id=_number(args))
    return Reply("Contact consent withdrawn.", result)


def _cancel(ctx, args):
    result = _decide(ctx, action="mail_cancel", id=_number(args))
    return Reply("Email cancelled before submission.", result)


def _review(ctx):
    """Share one inbox check per member within this owner request only."""
    @cache
    def approved(actor):
        return inbox.current(ctx.db, ctx.now, actor, ctx.deployment, ctx.service.apps)

    return mail.owner_mail(ctx.db, ctx.now), approved


def _targets(ctx, review, approved):
    if not review.targets:
        return
    # Bind to exactly the same reviewed roster and revision as Learning.
    scope = cloud_learning._scope(ctx.db, ctx.now, deployment=ctx.deployment, mail=review)["scope"]
    for target, _ in review.targets:
        row = approved(target["operator"])
        if not row or row["expires"] and row["expires"] < ctx.now + 3600:
            continue
        contact = review.contacts.get(target["target"])
        if contact and contact["source"] <= row["floor"]:
            continue
        yield row, target, scope, digest([row["id"], target, scope]), contact


def _inquiries(review, approved):
    for item in review.inquiries:
        row = approved(item["actor"])
        if row and item["id"] > row["floor"] and item["at"] > row["opened"]:
            yield item, row


def _permissions(ctx):
    _owner(ctx)
    members = {}
    for actor, option in inbox.selections(ctx):
        members[actor] = option["member"]
        yield dict(option, seat=actor)
    review, approved = _review(ctx)
    view = mail.view(ctx.db, ctx.now, review)
    visible = {c["id"]: c["address"] for c in view["contacts"]}
    for row, target, _, selection, contact in _targets(ctx, review, approved):
        item = dict(action=target["action"], label=target["label"],
                    member=members.get(row["actor"], row["actor"]))
        if row["expires"]:
            item["expires"]=row["expires"]
        else:
            item["standing"]=True
        if contact:
            item["consent_expires"] = contact["expires_at"]
            # Same-name contacts need a distinct review target. Stay inside the owner's projection.
            if contact["id"] in visible:
                item["contact"] = f"Contact #{contact['id']} · {visible[contact['id']]}"
        prior = org_grants.installed(ctx.db) and ctx.db.execute("""SELECT g.id,g.status,g.expires_at,b.inbox
            FROM org_grants g LEFT JOIN org_worker_mail_grants b ON g.id=b.grant_id
            WHERE g.action=? AND g.target=? AND g.status!='revoked' AND g.expires_at>?""",
            (target["action"],target["target"],ctx.now)).fetchone()
        if prior:
            state = prior["status"] if prior["inbox"] == row["id"] else "Revoke previous permission first"
            yield dict(item, permission=prior["id"], status=state, grant_expires=prior["expires_at"])
        else:
            yield dict(item, selection=selection)
    for item, _ in _inquiries(review, approved):
        yield dict(action="confirm_contact", member=members.get(item["actor"], item["actor"]), **item)


def _actions(items):
    for i, item in enumerate(items):
        action = item.get("action")
        if action in ("provision", "recheck"):
            title = "Approve inbox" if action == "provision" else "Recheck inbox"
            provider = {"agentmail": "AgentMail", "botsinbox": "BotsInbox"}[item["provider"]]
            if item["receive_only"]:
                provider += " (receive only)"
            target = (f"{item['seat']} · {item['member']} · {item['connection'].title()} {provider}"
                      f" · Connection {item['revision']}")
            yield Action("open_inbox", title, app_worker_mail.label(target), dict(selection=item["selection"]), row=i)
        elif "stop" in item:
            target = f"Inbox #{item['stop']} · {item['seat']} · {item['member']}"
            yield Action("stop_inbox", "Stop inbox", app_worker_mail.label(target), dict(id=item["stop"]), row=i)
            if "mailbox" in item:
                target += f" · {item['mailbox']}"
            if "read_selection" in item:
                yield Action("grant_read", "Allow reading", app_worker_mail.label(target),
                             dict(selection=item["read_selection"]), row=i)
            elif "read_id" in item:
                yield Action("revoke_read", "Stop reading", app_worker_mail.label(f"{target} · {item['reading']}"),
                             dict(id=item["read_id"]), row=i)
        elif action == "confirm_contact":
            target = f"Inquiry #{item['id']} · {item['actor']} · {item['sender']} · {item['member']}"
            yield Action("confirm_contact", "Review opt-in", app_worker_mail.label(target), dict(id=item["id"]), row=i)
        elif "selection" in item:
            if action == "email_reply":
                title, target = "Grant replies", f"Replies to eligible inquiries · {item['member']} · {item['label']}"
            elif action == "email_send" and "contact" in item:
                title, target = "Grant contact email", f"{item['contact']} · {item['member']} · {item['label']}"
            else:
                continue
            yield Action("grant_mail", title, app_worker_mail.label(target), dict(selection=item["selection"]), row=i)


def _list(ctx, args):
    start = store.integer(args.get("cursor", 0), 0, _MAX, "start position")
    rows = list(islice(_permissions(ctx), start, start+9))
    items = rows[:8]
    more = start+8 if len(rows)>8 else None
    actions = list(_actions(items))
    if more is not None:
        actions.append(Action("inboxes", "Next page", f"Inbox permissions from {more + 1}", dict(cursor=more)))
    return Reply("Inbox access alone cannot send. Manage grants in Standing permissions.",
                 dict(items=items, next=more), actions=tuple(actions),
                 timestamps=("expires", "read_expires", "grant_expires", "consent_expires", "at"))


def _enable(ctx, args):
    result = inbox.approve(ctx,args["selection"],hours=args.get("hours",inbox.DEFAULT_HOURS),
                           standing=args.get("standing",False))
    if result.get("standing"):
        return Reply("Standing inbox check approved until revoked or its original authority changes. Reading and sending permissions are unchanged.",result)
    duration = "1 hour" if result["hours"] == 1 else f"{result['hours']} hours"
    return Reply(f"Inbox approved for {duration}. Check Inbox permissions after verification.",
                 result, timestamps=("expires",))


def _stop(ctx, args):
    return Reply("Inbox stopped. An email already submitted cannot be recalled.",
                 inbox.stop(ctx, store.integer(args["id"], 1, _MAX, "inbox number")))


def _grant_read(ctx, args):
    grant = inbox.allow_read(ctx, args["selection"], args["hours"], args["preview"])
    return Reply("Reading approved for new screened inquiries. Sending permissions are unchanged.",
                 grant, timestamps=("expires",))


def _revoke_read(ctx, args):
    return Reply("Separate reading and preview access ended. Check Standing permissions for any send access.",
                 inbox.stop_read(ctx, store.integer(args["id"], 1, _MAX, "reading permission")))


def _contact(ctx, args):
    key = store.integer(args["id"], 1, _MAX, "inquiry number")
    hours = store.integer(args["hours"], 1, _CONTACT_HOURS, "hours")
    for item, row in _inquiries(*_review(ctx)):
        if item["id"] == key:
            result = _decide(ctx, action="mail_contact", actor=row["actor"], source=key, name=args["name"],
                             purpose=args["purpose"], expires_at=inbox.deadline(row,ctx.now+3600*hours),
                             confirm=True)
            return Reply("Consent recorded. A named-contact grant is still required.", result)
    raise store.Conflict(inbox.CHANGED)


def _grant(ctx, args):
    hours = store.integer(args["hours"], 1, inbox.MAX_HOURS, "hours")
    for row, target, scope, selection, _ in _targets(ctx, *_review(ctx)):
        if selection != args["selection"]:
            continue
        # The App ledger replays a completed request before this handler. Never
        # adopt an earlier Learning-only grant, even under the same request ID.
        if ctx.db.execute("SELECT 1 FROM org_receipts WHERE request_id=?", (ctx.request_id,)).fetchone():
            raise store.Conflict("Choose a new request ID.")
        limits = {name: args[name] for name in ("day_limit", "limit_micros", "max_micros",
                                                "included", "evidence", "remedy", "confirm")}
        result = _decide(ctx, action="grant", actor=row["actor"], team=False, operation=target["action"],
                         target=target["target"], scope=scope, expires_at=inbox.deadline(row,ctx.now+3600*hours),
                         **limits)
        ctx.db.execute("INSERT INTO org_worker_mail_grants(grant_id,inbox) VALUES(?,?)",
                       (result["id"], row["id"]))
        return Reply("Permission granted. Pause or revoke it in Standing permissions.", result)
    raise store.Conflict(inbox.CHANGED)


def _confirmed(name, title, description, handler, inputs, *, confirm=None, **optional):
    """All owner mutations require a fresh session and explicit confirmation."""
    def apply(ctx, args):
        _owner(ctx)
        if args.get("confirm") is not True:
            raise ValueError("Confirm this action first.")
        return handler(ctx, args)

    fields = dict(inputs, **optional, confirm=dict(type="boolean", title=confirm or title))
    return Tool(name, title, description, apply, inputs=fields, required=(*inputs, "confirm"),
                write=True, fresh=True)


def _inbox_tools():
    yield Tool("inboxes", "Inbox permissions",
               "Check placed members, verification and grant choices. Choose an inbox provider in Resources first.",
               _list, inputs=dict(cursor=dict(type="integer", title="Start position", minimum=0)))
    yield _confirmed("open_inbox", "Approve a worker inbox",
        "Provision or recheck the selected provider mailbox and poll it until expiry. Provider fees may apply. No sending.",
        _enable, dict(selection=_SELECTION),
        hours=dict(_HOURS, title="Inbox access in hours", default=inbox.DEFAULT_HOURS,
                   description=f"Choose 1 to {inbox.MAX_HOURS:,} hours. Blank means 24 hours. Ignored for a standing check."),
        standing=dict(type="boolean",title="Standing check until revoked",default=False,
                      description="Only an existing linked mailbox. Does not authorize private reading, sending or provisioning."))
    yield _confirmed("stop_inbox", "Stop worker inbox access",
        "Stop verification, polling and pending submissions. This does not delete the provider inbox.",
        _stop, dict(id=dict(type="integer", title="Stop number from Inbox permissions", minimum=1)))
    yield _confirmed("grant_read", "Allow private reading",
        "Allow this worker to read new screened inquiries. No older mail or sending. No automatic renewal.",
        _grant_read, dict(selection=_SELECTION, hours=_HOURS,
                          preview=dict(type="boolean", title="Also allow unsaved reply previews?")))
    yield _confirmed("revoke_read", "Stop private reading",
        "End this reading permission and its previews. Separate send permissions still allow their own choices.",
        _revoke_read, dict(id=dict(type="integer", title="Reading permission number", minimum=1)))
    yield _confirmed("confirm_contact", "Confirm the sender opted in",
        "Record explicit consent for a named contact from a verified inquiry. Never enter an address.",
        _contact, dict(id=dict(type="integer", title="Inquiry number", minimum=1),
                       name=dict(type="string", maxLength=64), purpose=dict(type="string", maxLength=160),
                       hours=dict(_HOURS, maximum=_CONTACT_HOURS,
                                  description="Consent ends no later than seven days after the inquiry.")))
    yield _confirmed("grant_mail", "Grant this email permission",
        "Authorize the selected worker to reply to eligible inquiries or email one opted-in contact.",
        _grant, dict(selection=_SELECTION, hours=_HOURS, day_limit=dict(type="integer", minimum=1, maximum=1000),
                     max_micros=dict(type="integer", minimum=0, title="Maximum USD micros per email"),
                     limit_micros=dict(type="integer", minimum=0, title="Total USD micros"),
                     included=dict(type="boolean", title="My provider includes this action at no extra charge"),
                     evidence=dict(type="string", maxLength=240, title="Evidence required"),
                     remedy=dict(type="string", maxLength=240, title="Correction plan")))


def offer(ctx):
    if not ctx.owner:
        yield from app_worker_mail.offer(ctx)
        return
    if inbox.supported(ctx.db) and (ctx.db.execute(
            "SELECT 1 FROM org_mail_pool WHERE enabled IN (1,2)").fetchone()
            or org_peer_access.installed(ctx.db, "org_worker_inboxes")):
        yield from _inbox_tools()
    if not (mail.installed(ctx.db) or ctx.db.execute(
            "SELECT 1 FROM org_accounts WHERE channel='email' LIMIT 1").fetchone()):
        return
    yield Tool("search", "Find mail records",
               "Search visible inquiries, opt-in contacts and delivery receipts. No message bodies.",
               _search, inputs={
                   "query": {"type": "string", "title": "Find a record", "maxLength": 120},
                   "cursor": {"type": "integer", "minimum": 0, "title": "Start at offset", "default": 0}})
    yield Tool("read", "View a mail record", "Check a current inquiry, contact or receipt by type and number.",
               _read, inputs={"kind": _KIND, "id": _ID}, required=("kind", "id"))
    yield Tool("status", "Check email status", "Check the current submission status by receipt number.",
               _status, inputs={"id": _ID}, required=("id",))
    for name, title, description, label, confirm, handler in (
        ("withdraw", "Withdraw contact consent",
         "Withdraw permission for this contact and cancel unsent mail for the inquiry.",
         "Contact number", "Withdraw this contact’s consent", _withdraw),
        ("cancel", "Cancel unsent email", "Stop a queued email before submission. Sent email cannot be recalled.",
         "Email number", "Cancel this unsent email", _cancel),
    ):
        yield _confirmed(name, title, description, handler, {"id": dict(_ID, title=label)}, confirm=confirm)


APP = App("studio.mail", "Mail", "Review inquiries and delivery, manage worker inboxes, or draft and submit authorized email.",
          offer, changes=_changes, off_notice=app_worker_mail.off_notice)
