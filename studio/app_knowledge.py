"""Private library reads and deliberate contributions to the signed Studio board.

The original board owns every version, lease, use and receipt. An acquisition
returns a public method for local inspection. It never runs the implementation.
"""
from functools import partial

from . import agent_history, agent_wasm, org_agent_library as library, org_library_view
from . import org_peer_access, org_peer_resources as resources, org_peers, org_store as store
from .agent_store import digest, encode
from .app_native import Action, App, Reply, Tool


def _reply(summary, data, *, actions=(), timestamps=(), sources=None):
    if len(encode(data).encode()) > 22_000:
        raise store.Conflict("Use the original Studio view or signed transfer for this full record.")
    return Reply(summary, data, actions=tuple(actions), timestamps=timestamps, sources=sources)


def _target(row):
    # Two visible publications can share a title. Select only by their existing keys.
    return f"{' '.join(row['title'].split())} · {row['key']}"


def _browse(c, args):
    if not c.owner:
        raise PermissionError()
    page = org_library_view.page(c.db, c.now, search=args.get("query", ""), kind=args.get("kind", ""),
                                 before=args.get("before", ""), limit=6)
    actions = [Action("open_reference", "Open reference", _target(row), dict(query=row["key"]), row=i)
               for i, row in enumerate(page["items"])]
    if page["before"]:
        filters = ("Knowledge", args.get("kind", ""), " ".join(args.get("query", "").split()))
        actions.append(Action("search", "Next page", " · ".join(filter(None, filters)),
                              dict(args, before=page["before"])))
    dates = ("timestamp",) if any(row["timestamp"] > 0 for row in page["items"]) else ()
    return _reply(f"References found · {page['total']}", page, actions=actions, timestamps=dates)


def _detail(c, args):
    if not c.owner:
        raise PermissionError()
    key = library.citation(args["query"])
    if not key:
        raise ValueError("Choose a reference key or a copied Studio citation.")
    row = org_library_view.page(c.db, c.now, item=key)["item"]
    return _reply(f"{row['title']} · {row['status']}", row, timestamps=("timestamp",) if row["timestamp"] > 0 else ())


def _worker(c):
    if not c.agent or c.row["sponsor"] or c.row["member"] != c.actor:
        raise PermissionError()
    scope = c.shared
    if (not scope or not scope.direction or
            scope._arrivals.get(c.actor) != (c.row["identity"], c.row["reference"], "placed")):
        raise store.Conflict(resources._CHANGED)
    return scope


def _references_current(c, sources, *, query=None):
    if isinstance(sources, dict):
        # A negative result or a count can change without any previous row changing.
        # Rebuild only the signed, read-only projection. Never record a second use.
        if query is None:
            return False
        selector = agent_history.selector(query)
        return (digest(selector) == sources["selector"] and
                digest(library.page(c.db, c.now, c.actor, selector["query"])) == sources["page"])
    # Earlier receipts can still establish exact positive references, never an empty page.
    if not sources:
        return False
    scope, grants = library._access(c.db, c.now, c.actor)
    for key, stamp in sources:
        page = library.cited(c.db, c.now, c.actor, scope, grants, key)
        if not any(library.reference_key(group, row) == key and digest(row) == stamp
                   for group, rows in page.items() for row in rows):
            return False
    return True


def _search(c, args):
    _worker(c)
    selector = agent_history.selector(args["query"])
    query = selector["query"]
    # The peer ledger must contain only the separately signed selector hash,
    # never this search text, private history, or the enclosing Apps request.
    if (not query or not c.signed or c.signed["action"] != "reference-search" or
            c.signed["data"] != dict(selector=digest(selector), purpose=agent_history.PURPOSE)):
        raise ValueError("Sign the exact reference search.")
    page = library.page(c.db, c.now, c.actor, query)
    library.record(c.db, c.now, c.actor, c.signed, page, purpose=agent_history.PURPOSE)
    # Derive navigation keys after recording the unchanged history projection.
    actions = []
    selected = library.citation(query.removeprefix("@guides:"))
    sources = dict(selector=c.signed["data"]["selector"], page=digest(page), keys=[])
    for group in ("notes", "guides", "contributions", "tools", "lessons"):
        for i, row in enumerate(page.get(group, ())):
            key = library.reference_key(group, row)
            sources["keys"].append(key)
            row["key"] = key
            if group in ("contributions", "tools"):
                row.update(status=org_library_view.method_status(row), task_key=f"peer:{row['target']}")
            if row["key"] != selected:
                actions.append(Action("search", "Recheck reference", _target(row), dict(query=row["key"]),
                                      row=i, group=group))
    count = len(sources["keys"])
    summary = f"References found · {count}"
    if page["truncated"]:
        summary = f"Showing {count} references. Narrow the search for more matches."
    return _reply(summary, page, actions=actions, sources=sources)


def _public_target(scope, target, action):
    """Limit this adapter to public methods, their opportunities and evidence.

    Check only immutable identity here. The board resolves the actor, parent,
    state, exact retry, lease, author and evidence in the same transaction.
    """
    row = None
    if org_peer_access.installed(scope.db):
        row = scope.db.execute("""SELECT kind,json_extract(details,'$.format') FROM org_peer_entries
            WHERE goal=? AND id=? AND audience='studio' AND circle='{}'""",
            (scope.goal, org_peers._id(target))).fetchone()
    if row:
        kind, form = row
        if action in ("publish_method", "claim", "release", "method_receipt") and kind == "opportunity":
            return
        if action in ("withdraw", "method_receipt") and kind == "evidence":
            return
        if action in ("withdraw", "report_evidence", "method_receipt") and kind == "contribution" and form in ("recipe", "tool"):
            return
    raise store.Conflict("Select the current public opportunity, method or evidence.")


def _opportunities(result):
    # Use the same filtered snapshot for the initial read and both reply checks.
    # The next cursor can change even if all visible items are unchanged.
    fields = ("id", "title", "body", "expected", "exclusive", "state", "until")
    items = [{k: row[k] for k in fields} for row in result["records"]
             if row["kind"] == "opportunity" and row["audience"] == "studio"
             and row["state"] in ("open", "claimed") and not row.get("oversight")]
    page = dict(grant=result["grant"], items=items, before=result["before"])
    while len(items) > 1 and len(encode(page).encode()) > 22_000:
        items.pop()
        page["before"] = items[-1]["id"]
    return page


def _opportunities_current(c, sources):
    if not isinstance(sources, dict):
        return False
    result = org_peers.Board(_worker(c)).page(sources["before"])
    return digest(_opportunities(result)) == sources["page"]


def _board(name, c, args):
    scope = _worker(c)
    command = {"opportunities": "sync", "publish_method": "publish",
               "report_evidence": "publish", "acquire_tool": "fetch", "method_receipt": "receipt"}.get(name, name)
    if not c.signed or c.signed["action"] != "board":
        raise PermissionError()
    data = c.signed["data"]
    expected = dict(args, action=command, operator=data.get("operator"))
    if command not in ("sync", "receipt"):
        expected["operation"] = c.request_id
    if data != expected:
        raise ValueError("Sign the exact board operation.")
    if name == "acquire_tool":
        key = "tool:" + str(org_peers._id(args["target"]))
        if not library.page(c.db, c.now, c.actor, key)["tools"]:
            raise store.Conflict("Select a current public tool with permission to read it.")
    elif command not in ("sync", "receipt"):
        record = args["item"] if command == "publish" else args
        if name == "publish_method" and (record["kind"] != "contribution" or record["format"] not in ("tool", "recipe")):
            raise ValueError("Choose a recipe or a public tool.")
        if name == "report_evidence" and record["kind"] != "evidence":
            raise ValueError("Choose evidence for a shared method.")
        _public_target(scope, record["target"], name)
    result = org_peers.exchange(c.db, c.now, c.row, data, "placed", signed=c.signed)
    if command == "receipt":
        # Apps retains a disposition only. Use the signed board receipt to
        # recover an exact record ID or an unexpired lease, never to act.
        old = result["result"]
        if old:
            if not {"id", "state"} <= old.keys() <= {"id", "state", "lease", "until"}:
                raise store.Conflict("Choose a public method receipt.")
            _public_target(scope, old["id"], name)
            if old["state"] == "claimed" and "lease" not in old:
                result["result"] = dict(id=old["id"], state="ended")
        return _reply("Original board receipt." if old else "No matching write.", result)
    if command == "sync":
        page = _opportunities(result)
        items = page["items"]
        actions = []
        if page["before"]:
            actions.append(Action("opportunities", "Next page", "Earlier public method requests",
                                  dict(args, before=page["before"])))
        dates = ("until",) if any(row["until"] > 0 for row in items) else ()
        return _reply(f"Public requests on this page · {len(items)}", page, actions=actions, timestamps=dates,
                      sources=dict(before=args.get("before", 0), page=digest(page)))
    if command == "fetch":
        return _reply("Public tool retrieved. Check it locally before use.", result)
    if command == "claim" and (not result.get("lease") or
                               org_peers.Board(scope).claims.get(result["id"]) != result["lease"]):
        return _reply("The original reservation ended.", dict(id=result["id"], state="ended"))
    if name == "publish_method" and result["state"] == "pending":
        return _reply(f"Tool #{result['id']} submitted. Each manager must sign before the coordinator can publish it.", result)
    if name == "report_evidence":
        return _reply("Signed evidence recorded. Reopen the method for its current standing.", result)
    return _reply(f"Receipt for #{result['id']} · {result['state']} at commit.", result)


def _text(size):
    return {"type": "string", "maxLength": size}


def _object(fields, *required):
    return dict(type="object", properties=fields, required=list(required) or list(fields), additionalProperties=False)


_ID = dict(type="integer", minimum=1, maximum=2**53 - 1)
_HASH = dict(type="string", pattern="^[a-f0-9]{64}$")
_TYPE = dict(type="string", enum=list(agent_wasm.TYPES))
_CONTRACT = _object(dict(input=_TYPE, output=_TYPE))
_ARTIFACT = _object(dict(name=_text(72), purpose=_text(240), source=_text(agent_wasm.LIMITS["source_bytes"]),
                         contract=_CONTRACT, runtime=dict(_text(80), const="wasmtime==" + agent_wasm.ENGINE),
                         abi=dict(_text(80), const=agent_wasm.ABI)))
_SHARED = dict(target=_ID, title=_text(100), body=_text(800),
               cost_micros=dict(type=["integer", "null"], minimum=0, maximum=2**53 - 1))
_METHOD = _object(dict(_SHARED, kind=dict(type="string", const="contribution"), source=_text(200),
                       format=dict(type="string", enum=["recipe", "tool"]), artifact=_ARTIFACT,
                       fork=_ID, replaces=_ID, lease=_HASH),
                  "kind", "target", "title", "body", "source", "format")
_EVIDENCE = _object(dict(_SHARED, kind=dict(type="string", const="evidence"), receipt=_HASH,
                         sample=_HASH, validation=_HASH,
                         result=dict(type="string", enum=["pass", "fail", "used", "rejected", "stopped"])),
                    "kind", "target", "title", "body", "result", "receipt", "sample")


def offer(c):
    if c.owner:
        scope = org_library_view._scope(c.db, c.now)
        binding = digest([scope.goal, scope.epoch]) if scope else ""
        yield Tool("search", "Search Knowledge", "Find current methods, tools, notes, reports and guides by topic or key.",
                   _browse, inputs=dict(query=_text(240), before=_text(80),
                   kind=dict(type="string", enum=["", "method", "tool", "note", "guide", "contested"])), scope=binding)
        yield Tool("open_reference", "Open a reference", "Read a key or copied citation, its source, task and evidence.",
                   _detail, inputs=dict(query=_text(240)), required=("query",), scope=binding)
        return
    if not c.agent:
        return
    try:
        scope = _worker(c)
    except (PermissionError, store.Conflict):
        return
    try:
        binding = library.binding(c.db, c.now, c.actor)
    except store.Conflict:
        # A current-only turn cannot recover earlier references.
        pass
    else:
        yield Tool("search", "Search Knowledge", "Find shared methods and tools by topic or exact reference key.",
                   _search, inputs=dict(query=_text(200)), required=("query",), channel="reference-search",
                   command="history", scope=binding, recheck=_references_current)
        if resources._token(c.db, scope, "tools"):
            yield Tool("acquire_tool", "Retrieve a public tool", "Get one current artifact privately for local checks. Record its purpose.",
                       partial(_board, "acquire_tool"), inputs=dict(grant=_HASH, target=_ID, purpose=_text(240)),
                       required=("grant", "target", "purpose"), channel="board", command="fetch",
                       operation=True, scope=binding)

    yield Tool("opportunities", "Find method requests", "Read a page of public opportunities and your current board grant.",
               partial(_board, "opportunities"), inputs=dict(before=dict(type="integer", minimum=0)),
               channel="board", command="sync", scope=scope.grant, recheck=_opportunities_current)

    yield Tool("method_receipt", "Check a board write", "Recover your original public record ID or an active reservation after a lost reply.",
               partial(_board, "method_receipt"), inputs=dict(operation=_text(100), checksum=_HASH),
               required=("operation", "checksum"), channel="board", command="receipt", scope=scope.grant)

    def action(name, title, description, fields, required):
        return Tool(name, title, description, partial(_board, name), inputs=dict(grant=_HASH, **fields),
                    required=("grant", *required), channel="board", operation=True, write=True, scope=scope.grant,
                    command="publish" if name in ("publish_method", "report_evidence") else name)

    yield action("claim", "Reserve a request", "Reserve an open exclusive request before publishing.",
                 dict(target=_ID, seconds=dict(type="integer", minimum=1, maximum=3600)), ("target",))
    yield action("release", "Release a reservation", "Return your current reservation to the open board.",
                 dict(target=_ID, lease=_HASH), ("target", "lease"))
    yield action("publish_method", "Submit a method", "Share a recipe or send a tool for review on one open Studio request.",
                 dict(item=_METHOD), ("item",))
    yield action("report_evidence", "Report evidence", "Share a check, fresh use or objection with blinded case and receipt digests.",
                 dict(item=_EVIDENCE), ("item",))
    yield action("withdraw", "Withdraw your contribution", "Withdraw one of your public methods or evidence records.",
                 dict(target=_ID, reason=_text(300)), ("target",))


APP = App("studio.knowledge", "Tools and Knowledge",
          "Find shared guidance, source references, reusable methods and current evidence.", offer)
