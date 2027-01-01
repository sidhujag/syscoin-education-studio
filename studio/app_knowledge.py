"""Private library reads and deliberate contributions to the signed Studio board.

The original board owns every version, lease, use and receipt. An acquisition
returns a public tool or skill for local inspection. It never runs the implementation.
"""
from functools import partial

from . import agent_history, agent_peer_tools, agent_release, agent_skill, agent_wasm, org_agent_library as library, org_library_view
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


_CATEGORIES = {"tool": "Tools & skills", "writing": "Notes", "guide": "Guides", "contested": "Disputed"}


def _browse(c, args):
    if not c.owner:
        raise PermissionError()
    page = org_library_view.page(c.db, c.now, search=args.get("query", ""), kind=args.get("kind", ""),
                                 before=args.get("before", ""), limit=6)
    actions = [Action("open_reference", "Open reference", _target(row), dict(query=row["key"]), row=i)
               for i, row in enumerate(page["items"])]
    if page["before"]:
        kind = args.get("kind", "")
        filters = ("Knowledge", _CATEGORIES.get(kind, ""),
                   " ".join(args.get("query", "").split()))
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
    page = library.history(c.db, c.now, c.actor, query, limit=6, vector=None,
                           intent=c.signed, checking=False)["library"]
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
                row.update(status=org_library_view.method_status(row), task_key=f"peer:{row['target']}" if row.get("target") else "")
            if row["key"] != selected:
                actions.append(Action("search", "Recheck reference", _target(row), dict(query=row["key"]),
                                      row=i, group=group))
    count = len(sources["keys"])
    summary = f"References found · {count}"
    if page["truncated"]:
        summary = f"Showing {count} references. Narrow the search for more matches."
    return _reply(summary, page, actions=actions, sources=sources)


def _public_target(scope, target, action):
    """Limit this adapter to public contributions, their opportunities and evidence.

    Check only immutable identity here. The board resolves the actor, parent,
    state, exact retry, lease, author and evidence in the same transaction.
    """
    row = None
    if org_peer_access.installed(scope.db):
        row = scope.db.execute("""SELECT kind,details::jsonb->>'format' FROM org_peer_entries
            WHERE goal=%s AND id=%s AND audience='studio' AND circle='{}'""",
            (scope.goal, org_peers._id(target))).fetchone()
    if row:
        kind, form = row
        if action in ("publish_method", "claim", "release", "method_receipt") and kind == "opportunity":
            return
        if action in ("withdraw", "method_receipt") and kind == "evidence":
            return
        if action in ("withdraw", "report_evidence", "method_receipt") and kind == "contribution" and form in ("recipe", "tool"):
            return
    raise store.Conflict("Select a current public request, contribution or evidence record.")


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


def _acquisition_current(c, proof):
    scope = _worker(c)
    if not isinstance(proof, dict) or proof.get("grant") != digest(scope.grant):
        return False
    # The existing exact-release projection checks current approval, audience,
    # dependencies and tools access. Rechecking never fetches or records a use.
    row = library.release(scope, proof["release"])
    return row["fingerprint"] == proof["fingerprint"]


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
        key = args["target"]
        if isinstance(key, str):
            agent_release.release_parts(key)
        else:
            key = "tool:" + str(org_peers._id(key))
        if not library.page(c.db, c.now, c.actor, key)["tools"]:
            raise store.Conflict("Select a current public tool or skill you can read.")
    elif command not in ("sync", "receipt"):
        record = args["item"] if command == "publish" else args
        if name == "publish_method" and (record["kind"] != "contribution" or record["format"] not in ("tool", "recipe")):
            raise ValueError("Choose a public tool, skill or note.")
        if name == "report_evidence" and record["kind"] != "evidence":
            raise ValueError("Choose evidence for a shared contribution.")
        _public_target(scope, record["target"], name)
    result = org_peers.exchange(c.db, c.now, c.row, data, "placed", signed=c.signed)
    if command == "receipt":
        # Apps retains a disposition only. Use the signed board receipt to
        # recover an exact record ID or an unexpired lease, never to act.
        old = result["result"]
        if old:
            if not {"id", "state"} <= old.keys() <= {"id", "state", "lease", "until"}:
                raise store.Conflict("Choose a public contribution receipt.")
            _public_target(scope, old["id"], name)
            if old["state"] == "claimed" and "lease" not in old:
                result["result"] = dict(id=old["id"], state="ended")
        return _reply("Original board receipt." if old else "No matching write.", result)
    if command == "sync":
        page = _opportunities(result)
        items = page["items"]
        actions = []
        if page["before"]:
            actions.append(Action("opportunities", "Next page", "Earlier public requests",
                                  dict(args, before=page["before"])))
        dates = ("until",) if any(row["until"] > 0 for row in items) else ()
        return _reply(f"Public requests on this page · {len(items)}", page, actions=actions, timestamps=dates,
                      sources=dict(before=args.get("before", 0), page=digest(page)))
    if command == "fetch":
        kind = "skill" if result["record"].get("skill") else "tool"
        record = result["record"]
        return _reply(f"Public {kind} retrieved. Check it locally before use.", result,
                      sources=dict(release=record["release"], fingerprint=record["fingerprint"],
                                   grant=digest(scope.grant)))
    if command == "claim" and not org_peers._live_receipt(scope,result).get("lease"):
        return _reply("The original reservation ended.", dict(id=result["id"], state="ended"))
    if name == "publish_method" and result["state"] == "pending":
        kind = "Skill" if agent_skill.is_skill(args["item"]["artifact"]) else "Tool"
        return _reply(f"{kind} #{result['id']} submitted. Each manager must sign before the coordinator can publish it.", result)
    if name == "report_evidence":
        return _reply("Signed evidence recorded. Reopen the contribution for its current standing.", result)
    return _reply(f"Receipt for #{result['id']} · {result['state']} at commit.", result)


def _text(size):
    return {"type": "string", "maxLength": size}


def _object(fields, *required):
    return dict(type="object", properties=fields, required=list(required) or list(fields), additionalProperties=False)


_ID = dict(type="integer", minimum=1, maximum=2**53 - 1)
_HASH = dict(type="string", pattern="^[a-f0-9]{64}$")
_TYPE = dict(type="string", enum=list(agent_wasm.TYPES))
_CONTRACT = _object(dict(input=_TYPE, output=_TYPE))
_TOOL = _object(dict(name=_text(72), purpose=_text(240), source=_text(agent_wasm.LIMITS["source_bytes"]),
                     contract=_CONTRACT, runtime=dict(_text(80), const="wasmtime==" + agent_wasm.ENGINE),
                     abi=dict(_text(80), const=agent_wasm.ABI)))
_RELEASE = dict(type="string", pattern=agent_release.KEY_PATTERN)
_SOURCE = _object(dict(name=_text(72), purpose=_text(240), source=_text(agent_wasm.LIMITS["source_bytes"]),
                       contract=_object(dict(input=_text(240), output=_text(240))),
                       runtime=_text(80), abi=dict(type="string", const=agent_peer_tools.TOOL_ABI)))
_SKILL = _object(dict(abi=dict(type="string", const=agent_skill.ABI), name=dict(_text(72), minLength=1),
                      purpose=dict(_text(240), minLength=1),
                      instructions=dict(_text(agent_skill.MAX_INSTRUCTIONS), minLength=1),
                      references=dict(type="array", uniqueItems=True, items=_RELEASE)))
_SHARED = dict(target=_ID, title=_text(100), body=_text(800),
               cost_micros=dict(type=["integer", "null"], minimum=0, maximum=2**53 - 1))
_METHOD = _object(dict(_SHARED, kind=dict(type="string", const="contribution"), source=_text(200),
                       format=dict(type="string", enum=["recipe", "tool"]), artifact=dict(oneOf=[_TOOL, _SOURCE, _SKILL]),
                       fork=_ID, replaces=_ID, lease=_HASH),
                  "kind", "target", "title", "body", "source", "format")
_METHOD["if"] = dict(properties=dict(format=dict(const="tool")))
_METHOD["then"] = dict(required=["artifact"])
_METHOD["else"] = dict(properties=dict(artifact=False))
_EVIDENCE = _object(dict(_SHARED, kind=dict(type="string", const="evidence"), receipt=_HASH,
                         sample=_HASH, validation=_HASH,
                         result=dict(type="string", enum=["pass", "fail", "used", "rejected", "stopped"])),
                    "kind", "target", "title", "body", "result", "receipt", "sample")


def offer(c):
    if c.owner:
        scope = org_library_view._scope(c.db, c.now)
        binding = digest([scope.goal, scope.epoch]) if scope else ""
        yield Tool("search", "Search Knowledge", "Find tools, skills, notes, reports and guides by topic or key.",
                   _browse, inputs=dict(query=_text(240), before=_text(80),
                   kind=dict(type="string", title="Category",
                             oneOf=[dict(const=k, title=v) for k, v in _CATEGORIES.items()])), scope=binding)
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
        yield Tool("search", "Search Knowledge", "Find shared tools, skills and notes by topic or exact reference key.",
                   _search, inputs=dict(query=_text(200)), required=("query",), channel="reference-search",
                   command="history", scope=binding, recheck=_references_current)
        if resources._token(c.db, scope, "tools"):
            yield Tool("acquire_tool", "Retrieve a tool or skill", "Read one approved release by its peer:ID:version key or contribution ID. Record its purpose.",
                       partial(_board, "acquire_tool"), inputs=dict(grant=dict(_HASH, enum=[scope.grant]),
                       target=dict(anyOf=[_ID, _RELEASE]), purpose=_text(240)),
                       required=("grant", "target", "purpose"), channel="board", command="fetch",
                       operation=True, scope=binding, recheck=_acquisition_current)

    yield Tool("opportunities", "Find public requests", "Read a page of public opportunities and your current board grant.",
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
    yield action("publish_method", "Submit a tool or skill",
                 "Use format tool to submit a tool or skill for review on an open Studio request. A recipe is an unreviewed note.",
                 dict(item=_METHOD), ("item",))
    yield action("report_evidence", "Report evidence", "Share a check, fresh use or objection with blinded case and receipt digests.",
                 dict(item=_EVIDENCE), ("item",))
    yield action("withdraw", "Withdraw your contribution", "Withdraw one of your public contributions or evidence records.",
                 dict(target=_ID, reason=_text(300)), ("target",))


APP = App("studio.knowledge", "Tools & skills",
          "Find shared tools, skills, notes and current evidence in Knowledge.", offer)
