"""Private Mail tools. Only the current member may compose and send.

Share the Learning desk's projection and decision handler. No arbitrary mailbox,
sender, address, grant, or provider operation enters the app interface.
"""
from . import app_worker_mail, cloud_learning, org_correspondence as mail, org_store as store
from .app_native import Action, App, Reply, Tool


_KINDS = {"inquiry": "inquiries", "contact": "contacts", "receipt": "items"}
_PAGE = 6
_ID = {"type": "integer", "minimum": 1, "maximum": 2**53 - 1, "title": "Record number"}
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
    return store.integer(args["id"], 1, 2**53 - 1, "record number")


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
    offset = store.integer(args.get("cursor", 0), 0, 2**53 - 1, "offset")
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


def _decision(ctx, args, action):
    # Core requires a fresh owner session inside this same write transaction.
    _owner(ctx)
    if args.get("confirm") is not True:
        raise ValueError("Confirm this change first.")
    data = dict(request_id=ctx.request_id, action=action, id=_number(args))
    result = cloud_learning.decide(ctx.db, ctx.now, data)["result"]
    return Reply("Contact consent withdrawn." if action == "mail_withdraw"
                 else "Email cancelled before submission.", result)


def _withdraw(ctx, args):
    return _decision(ctx, args, "mail_withdraw")


def _cancel(ctx, args):
    return _decision(ctx, args, "mail_cancel")


def offer(ctx):
    yield from app_worker_mail.offer(ctx)
    if not ctx.owner or ctx.actor != "owner":
        return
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
        yield Tool(name, title, description, handler, write=True, fresh=True,
                   inputs={"id": dict(_ID, title=label), "confirm": {"type": "boolean", "title": confirm}},
                   required=("id", "confirm"))


APP = App("studio.mail", "Mail", "Review inquiries and delivery, manage worker inboxes, or draft and submit authorized email.",
          offer, changes=_changes, off_notice=app_worker_mail.off_notice)
