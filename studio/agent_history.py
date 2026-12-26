"""An agent's private search. Only explicit Studio selectors cross the wire."""
import unicodedata

from . import agent_store


PURPOSE = "Find shared references and tool descriptions."
DIRECTIONS = ("both", "sent", "received")
_FIELDS = {"query", "person", "group", "limit", "before", "direction"}


PAGE = 8
MAX_REFERENCES = 128


def pages(ids):
    """Opening several pages must not bypass the limit on distinct references."""
    if (not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= MAX_REFERENCES
            or any(type(k) is not int or not 0 < k < 2**63 for k in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("Choose distinct message references.")
    for start in range(0, len(ids), PAGE):
        yield list(ids[start:start + PAGE])


def reopen(ids, read):
    """Bind the ordered pages together, preserving existing single-page receipts."""
    items, checks = [], []
    for group in pages(ids):
        rows, check = read(group)
        items.extend(rows)
        checks.append(check)
    return items, checks[0] if len(checks) == 1 else agent_store.digest(checks)


def speaker_label(label):
    """A recorded display label, never an authenticated member identity."""
    return unicodedata.normalize("NFC", label.casefold())


def selector(query="", *, person="", group="", direction="both", limit=10, before=0, speakers=None):
    """No model, message content, agent ID, access token or private result in a selector."""
    if (direction not in DIRECTIONS or type(limit) is not int or not 1 <= limit <= 20
            or type(before) is not int or not 0 <= before < 2**63):
        raise ValueError("Choose the direction, a count from 1 to 20 and a valid earlier page.")
    for field, size in ((query, 200), (person, 100), (group, 72)):
        agent_store.text(field, size * 4, empty=True)
        if len(field) > size or "join1_" in field:
            raise ValueError("Use a short topic, person or group.")
    result = dict(action="history", query=query.strip(), person=person.strip(), group=group.strip(),
                  direction=direction, limit=limit, before=before)
    if speakers is not None:
        if (not isinstance(speakers, list) or not 1 <= len(speakers) <= min(3, limit)
                or person or group or before or direction != "both"
                or any(not isinstance(label, str) or not 0 < len(label.strip()) <= 100
                       or label != label.strip() or "join1_" in label for label in speakers)
                or len({speaker_label(label) for label in speakers}) != len(speakers)):
            raise ValueError("Choose distinct recorded speaker labels without message filters.")
        for label in speakers:
            agent_store.text(label, 400)
        result["speakers"] = list(speakers)
    return result


def filters(data):
    if not isinstance(data, dict) or set(data) not in (_FIELDS | {"action"}, _FIELDS | {"action", "speakers"}) or data["action"] != "history":
        raise ValueError("Choose a signed history search.")
    args = {key: data[key] for key in _FIELDS}
    if "speakers" in data:
        args["speakers"] = data["speakers"]
    if data != selector(**args):
        raise ValueError("Check the topic, person or group.")
    return args


def focused(options):
    return any(options.get(k) for k in ("person", "group", "before", "speakers")) or options["direction"] != "both"


def topic(action, data):
    """Only a general Studio topic needs shared references and semantic ranking."""
    if not isinstance(data, dict):
        return ""
    if action == "resource" and data.get("action") == "knowledge":
        query = data.get("query")
        return query.strip() if isinstance(query, str) and len(query) <= 240 and not data.get("ids") else ""
    if action in ("poll", "deliver"):
        selection = data.get("lookup")
    elif action == "history":
        selection = {k:v for k,v in data.items() if k != "intent"}
    else:
        return ""
    if not isinstance(selection, dict) or selection.get("action") != "history":
        return ""
    options = filters(selection)
    return "" if focused(options) else options["query"]


def _intent(fields, data):
    # A manager can verify the purpose and requesting key without seeing the
    # search text, current chat, or answer. Not a routable application action.
    return dict(fields, action="reference-search",
                data=dict(purpose=PURPOSE, selector=agent_store.digest(data)))


def sign_intent(key, fields):
    from . import agent_arrival as wire
    data = fields["data"]
    discover = fields["action"] == "apps" and data.get("action") == "discover"
    if discover or fields["action"] in ("history", "poll") and topic(fields["action"], data):
        if "intent" in data:
            raise ValueError("The worker signs its own search.")
        data["intent"] = wire._signed(key, b"request", _intent(fields, data))


def verify_intent(signed):
    """Call only after verifying the outer packet and its placement."""
    from . import agent_arrival as wire
    fields = {k:v for k,v in signed.items() if k != "signature"}
    data = dict(fields["data"])
    intent = data.pop("intent", None)
    if (not isinstance(intent, dict)
            or wire._verify(fields["public_key"], b"request", intent) != _intent(fields, data)):
        raise ValueError("Check the signed search intent.")
    return data, intent


def shared(client, request):
    page = client._exchange("history", request)
    agent_store._check(page)
    if not isinstance(page.get("items"), list) or type(page.get("before")) is not int:
        raise ValueError("Check the signed history page.")
    return presentation(page)


def search(agent, query="", *, transport=None, cursor="", **options):
    """Combine private results on this worker. A personal-only search needs no Studio."""
    from . import agent_recall
    request = selector(query, **options)
    if cursor and focused(request):
        raise ValueError("A local memory cursor cannot select a signed Studio page.")
    result = {}
    if transport is not None:
        from . import agent_arrival as wire
        client = wire.Connection(agent, transport)
        result["studio"] = shared(client, request)
    if not focused(request):
        with agent.store() as db:
            if transport is not None:
                client._guard(db)
            result["personal"] = agent_recall.page(db, request["query"], limit=request["limit"], agent=agent, cursor=cursor)
    elif transport is None:
        raise ValueError("Choose a Studio connection for message filters.")
    return result


def presentation(page):
    """The revalidation stamp stays off the model and CLI surfaces."""
    return {key: value for key, value in page.items() if key != "binding"}
