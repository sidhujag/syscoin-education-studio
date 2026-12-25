"""Owner-only historical correspondence receipts and revocation controls."""

from . import cloud_learning, org_peer_access, org_worker_mail as inbox
from . import org_correspondence as mail, org_store as store
from .app_native import Action, App, Reply, Tool


_MAX = 2**53 - 1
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
    target = _label(label)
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


def _label(value):
    text = "".join(ch for ch in value if ch.isprintable())
    return text if len(text) <= 360 else text[:359] + "…"


def _list(ctx, args):
    _owner(ctx)
    start = store.integer(args.get("cursor", 0), 0, _MAX, "start position")
    reads = org_peer_access.installed(ctx.db, "org_worker_mail_reads")
    columns = ",r.id AS read_id" if reads else ""
    join = "LEFT JOIN org_worker_mail_reads r ON r.inbox=w.id AND r.closed IS NULL" if reads else ""
    rows = list(ctx.db.execute(f"""SELECT w.id AS stop,w.actor AS seat,m.name AS member,w.closed{columns}
        FROM org_worker_inboxes w JOIN org_members m ON m.id=w.actor {join}
        WHERE w.closed IS NULL {"OR r.id IS NOT NULL" if reads else ""}
        ORDER BY w.id LIMIT 9 OFFSET ?""", (start,)))
    items = [dict(row,status="retired") for row in rows[:8]]
    actions = []
    for i,item in enumerate(items):
        target=_label(f"Inbox #{item['stop']} · {item['seat']} · {item['member']}")
        if item["closed"] is None:
            actions.append(Action("stop_inbox","Stop inbox",target,dict(id=item["stop"]),row=i))
        if item.get("read_id"):
            actions.append(Action("revoke_read","Stop reading",target,dict(id=item["read_id"]),row=i))
    more = start+8 if len(rows)>8 else None
    if more is not None:
        actions.append(Action("inboxes","Next page","Retired inbox approvals",dict(cursor=more)))
    return Reply("Central mailbox access is retired. These saved approvals can only be withdrawn.",
                 dict(items=items,next=more),actions=tuple(actions))


def _stop(ctx, args):
    return Reply("Inbox stopped. An email already submitted cannot be recalled.",
                 inbox.stop(ctx, store.integer(args["id"], 1, _MAX, "inbox number")))


def _revoke_read(ctx, args):
    return Reply("Separate reading and preview access ended. Check Standing permissions for any send access.",
                 inbox.stop_read(ctx, store.integer(args["id"], 1, _MAX, "reading permission")))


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
    yield Tool("inboxes", "Retired inbox approvals", "Review and withdraw saved historical permissions.",
               _list, inputs=dict(cursor=dict(type="integer", title="Start position", minimum=0)))
    yield _confirmed("stop_inbox", "Stop worker inbox access",
        "Withdraw the original approval. This does not delete any provider inbox.",
        _stop, dict(id=dict(type="integer", title="Stop number from Inbox approvals", minimum=1)))
    yield _confirmed("revoke_read", "Stop private reading",
        "Withdraw a historical reading approval.", _revoke_read,
        dict(id=dict(type="integer", title="Reading permission number", minimum=1)))


def offer(ctx):
    if not ctx.owner:
        return
    # An empty retired schema or a verified invitation address is not mail
    # history. Keep actual historical approvals (including closed rows) and
    # receipts discoverable so existing exact operation receipts still open.
    if org_peer_access.installed(ctx.db, "org_worker_inboxes") and ctx.db.execute(
            "SELECT 1 FROM org_worker_inboxes LIMIT 1").fetchone():
        yield from _inbox_tools()
    if not mail.installed(ctx.db) or not any(ctx.db.execute(
            "SELECT 1 FROM "+table+" LIMIT 1").fetchone() for table in ("org_mail_contacts","org_mail_outbox")):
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


APP = App("studio.mail", "Mail history", "Review historical delivery receipts and withdraw old permission.",
          offer, changes=_changes)
