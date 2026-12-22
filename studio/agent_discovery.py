"""Per-goal collaboration. Rank descriptions locally and pin one approved operation."""
import json
import re
import sqlite3

from . import agent_relay, agent_synthesis, agent_tools, agent_wasm
from .agent_store import encode, identifier, text
from .client_connector import WorkspaceOffline


_QUESTION = "Can you suggest a reviewed tool I can use?"
_UNAVAILABLE = (ValueError, OSError, sqlite3.OperationalError)


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS goal_collaboration(
        goal TEXT PRIMARY KEY REFERENCES goals(id), workspace TEXT NOT NULL, actor TEXT NOT NULL,
        revision INTEGER NOT NULL, shared INTEGER NOT NULL, questions TEXT NOT NULL, exact INTEGER NOT NULL)""")


def configure(db, agent, goal, *, shared=False, contacts=None, exact=False):
    """Pin sharing to this device and the exact Studio grant the operator selected."""
    if type(shared) is not bool or type(exact) is not bool or contacts is not None and not isinstance(contacts, dict):
        raise ValueError("Choose whether to use shared tools and supply a contact mapping.")
    phase, = db.execute("SELECT phase FROM goals WHERE id=?", (goal,)).fetchone()
    if exact and phase not in ("learn", "plan"):
        raise ValueError("Exact output requires a tool or practice assignment.")
    if not shared and not contacts and not exact:
        return
    binding = getattr(agent, "_binding", None) if shared or contacts else None
    if (shared or contacts) and (not binding or binding.identity != agent.identity):
        raise ValueError("Connect to the intended Studio before choosing shared tools or contacts.")
    approved = dict(binding.peers) if binding else {}
    if contacts is None:
        contacts = {peer: _QUESTION for peer in list(approved)[:8]}
    if len(contacts) > 8:
        raise ValueError("Select at most eight collaborators.")
    questions = {}
    for peer, question in contacts.items():
        if identifier(peer) not in approved:
            raise ValueError("Choose an approved Studio contact.")
        questions[peer] = (approved[peer], text(question, 1200))
    _install(db)
    issuer = (binding.workspace, binding.actor, binding.revision) if binding else ("", "", 0)
    # Practice keeps the selected implementation local even after it moves
    # from learning to planning. A later explicit replan can opt in afresh.
    db.execute("INSERT INTO goal_collaboration VALUES(?,?,?,?,?,?,?)",
               (goal, *issuer, shared and phase != "learn", encode(questions), exact))


def exact(db, goal):
    return bool(agent_relay._present(db, "goal_collaboration") and
                db.execute("SELECT 1 FROM goal_collaboration WHERE goal=? AND exact", (goal,)).fetchone())


def reselect(db, agent, goal, *, shared=False, contacts=None):
    """Retain the requested output format. Old transfer and contact choices do not follow a replan."""
    direct = exact(db, goal)
    if agent_relay._present(db, "goal_collaboration"):
        db.execute("DELETE FROM goal_collaboration WHERE goal=?", (goal,))
    configure(db, agent, goal, shared=shared, contacts=contacts, exact=direct)


def snapshot(db):
    """Only the output format is portable. Never transfer contact or execution permission."""
    if not agent_relay._present(db, "goal_collaboration"):
        return []
    return [r[0] for r in db.execute("SELECT goal FROM goal_collaboration WHERE exact ORDER BY goal")]


def restore(db, records):
    if not isinstance(records, list) or len({identifier(goal) for goal in records}) != len(records):
        raise ValueError("Choose a valid list of exact-output goals.")
    if records:
        _install(db)
        for goal in records:
            if not db.execute("SELECT 1 FROM goals WHERE id=? AND phase!='answer'", (goal,)).fetchone():
                raise ValueError("Choose an existing tool assignment.")
            db.execute("INSERT INTO goal_collaboration VALUES(?,'','',0,0,'{}',1)", (goal,))


def _selection(db, binding, goal):
    if not binding or not agent_relay._present(db, "goal_collaboration"):
        return None
    return db.execute("""SELECT shared,questions FROM goal_collaboration
        WHERE goal=? AND workspace=? AND actor=? AND revision=?""",
        (goal, binding.workspace, binding.actor, binding.revision)).fetchone()


def _directory(db, agent):
    studio, binding = agent._studio, getattr(agent, "_binding", None)
    if not studio or not binding or not binding.relay:
        return {}
    try:
        book = agent_relay._book(db, agent)
        if (binding.workspace, binding.actor, binding.revision) != (book["workspace"], book["actor"], book["revision"]):
            return {}
        saved = json.loads(book["contacts"])
        live = studio.directory(binding)
        if studio is agent._studio and binding is agent._binding:
            return {peer: (target, role) for peer, (target, role) in live.items() if saved.get(peer) == target}
    except _UNAVAILABLE:
        pass
    return {}


def contacts(agent):
    """List the currently connected agent's eligible contact IDs and roles, without reading messages."""
    with agent.store() as db:
        return {peer: role for peer, (_, role) in _directory(db, agent).items()}


def questions(db, agent, goal):
    """A replacement or reauthorization cannot inherit a question selected for an earlier contact."""
    binding = getattr(agent, "_binding", None)
    task = _selection(db, binding, goal)
    if not task or not (selected := json.loads(task["questions"])):
        return {}
    return {peer: (selected[peer][1], role, target)
            for peer, (target, role) in _directory(db, agent).items()
            if binding is agent._binding and peer in selected and selected[peer][0] == target}


def _shared(db, agent, row, value, *, pinned=False):
    # Only an explicit argument or a line of the supplied brief may be used
    # in Studio. Planning over selected personal memories stays private.
    if not agent or row["phase"] == "learn" or (value is None and row["memories"] != "[]"):
        return [], None
    studio, binding = agent._studio, getattr(agent, "_binding", None)
    task = _selection(db, binding, row["id"])
    if not studio or not task or not task["shared"]:
        return [], None
    try:
        methods = studio.methods(binding)
        if studio is agent._studio and binding is agent._binding:
            return methods, (studio, binding)
    except _UNAVAILABLE as exc:
        if isinstance(exc, (WorkspaceOffline, OSError, sqlite3.OperationalError)):
            reason = ("Reconnect to Studio to recheck the selected method." if pinned else
                      "Reconnect to Studio to find shared methods.")
            raise WorkspaceOffline(reason) from exc
    return [], None


def _terms(source):
    return set(re.findall(r"\w+", source.casefold()))


_LABEL = agent_synthesis.LABEL
# Record structure ends at the outer delimiter. A quote inside a bracket
# is content, even when a learned extractor searches for the quote.
_KEY = rf"""(?:"([^"\r\n]+)"|'([^'\r\n]+)'|{agent_synthesis.KEY})"""
_BRACKET = agent_synthesis.BRACKET
_FIELDS = re.compile(rf"""{_KEY}\s*(?:[=:]\s*(?:["']|{_BRACKET})?|{_BRACKET})\s*""")
RECORD_HELP = "Choose the source passage for this reading, or clarify which record and value to use."


def record_key(brief, record, requested):
    """Local retrieval can attest only a unique literal row label."""
    first = _FIELDS.search(record)
    if not first or record[:first.start()].strip() != requested:
        return False
    return len(re.findall(r"(?<![\w.-])" + re.escape(requested) + r"(?![\w.-])", brief)) == 1


def _reader_keys(reader):
    return reader["fields"] if "fields" in reader else [reader["field"]]


def _bind(reader, text, scoped):
    """Resolve fields on the record surface, preserving their original offsets."""
    keys = set(_reader_keys(reader))
    openings = {}
    for size, tag in reader.get("openings", ()):
        first = agent_synthesis.opening_offset(text, size, tag)
        if first is None:
            return
        marker = text[first:first+size]
        if re.search(r"\w", marker) and (text.find(marker, first+1) >= 0 or
                first and re.match(r"\w", marker) and re.match(r"[\w.-]", text[first-1])):
            return
        openings[first] = first + size

    fields, end = {}, 0
    for label in _FIELDS.finditer(text):
        if label.start() < end:
            if label.end() >= end:
                return  # The same delimiter cannot open one field and close another.
            continue
        key = label[label.lastindex]
        close = agent_synthesis.PAIRS.get(label[0].rstrip()[-1])
        if not scoped:
            if keys and (not close or re.search(r"\w", text[end:label.start()])):
                return
            if not close and not any(a <= label.end(label.lastindex) < b for a,b in openings.items()):
                return
        start = end = label.end()
        if close:
            end = agent_synthesis.closing_offset(text, start, close) + 1
            if not end or any(start <= offset < end for offset in openings):
                return
        if key not in keys:
            continue
        if key in fields:
            return
        fields[key] = label.start(label.lastindex), end
        if close:
            value = text[start:end-1]
            opening = label[0].rstrip()[-1]
            # A literal reader cannot borrow a neighbour's closing delimiter.
            if (not value.strip() or opening in value or close in value
                    or any(agent_synthesis._close(m[0]) for m in re.finditer(_LABEL, value + close))
                    or opening == close and re.match(r"[^" + close + r"\r\n]+" + close + r"\s*[:=]", text[end:])):
                return
    if keys != fields.keys() or not scoped and keys and re.search(r"\w", text[end:]):
        return
    # Keep the supplied record if the literal searches bind exactly
    # these fields. A complete format also proves an enclosing passage.
    forms = reader.get("forms", ())
    views = [slice(None)]
    if forms and reader["bounded"] and len(fields) == 1 and not reader.get("partial"):
        views.append(slice(*next(iter(fields.values()))))
    for view in views:
        if agent_synthesis.binds(reader, text[view], fields, view.start or 0):
            return view


def ambiguous_input(reader, text, *, scoped=False):
    return bool(reader and isinstance(text, str) and _bind(reader, text, scoped) is None)


def projection(card, record, *, scoped=False):
    """Only certified field readers can receive a strict subrange."""
    reader = card.get("reader")
    if not reader or not isinstance(record, str):
        return slice(None)
    if not scoped and (reader.get("partial") or not _reader_keys(reader)):
        return
    return _bind(reader, record, scoped)


def ambiguous(card, record, *, scoped=False):
    return projection(card, record, scoped=scoped) is None


def bind_input(card, record, *, scoped):
    """A narrower input is a local reference within the chosen record."""
    from . import source_ref
    area = projection(card, record, scoped=scoped)
    if area is not None:
        return {} if area.start is None else dict(input_ref=source_ref.span(record, area.start, area.stop))


def ranked(db, actor, row, value, agent=None, *, choosing=False, scope=None):
    """Show compatible contracts from personal and explicitly selected shared collections."""
    learning = row["phase"] == "learn"
    local = agent_tools.discover(db, actor, row["objective"] if learning else "")
    cards = [card for card in local if card["author"] == actor]
    try:
        shared, _ = _shared(db, agent, row, value)
    except WorkspaceOffline:
        # A usable personal method needs no Studio. An unavailable catalogue
        # cannot establish that there is no method for an assignment.
        if local := rank(cards, row, value, db=db, choosing=choosing, scope=scope):
            return local
        raise
    return rank(cards + shared, row, value, db=db, choosing=choosing, scope=scope)


def _compatible(cards, row, value):
    for card in cards:
        if row["tool"] not in ("", "auto", card["name"], card["id"]):
            continue
        if row["phase"] == "learn" and card["contract"] != dict(input="string", output="string"):
            continue
        try:
            agent_wasm.encode(value if value is not None else "", card["contract"]["input"])
        except ValueError:
            continue
        yield card


def _accepts(card, brief, value, scoped):
    """Check each declared record independently. The plan rechecks the chosen one."""
    if scoped and value is None:
        return any(not ambiguous(card, line, scoped=True) for line in brief.splitlines() if line.strip())
    return not ambiguous(card, brief if value is None else value, scoped=scoped)


def _literal(card, goal, source):
    """Free-form requests go to the agent. A complete method or field name needs no model."""
    if not goal:
        return False
    named = goal in (card["name"].strip(), card["purpose"].strip())
    reader = card.get("reader")
    if not reader:
        return named
    keys = _reader_keys(reader)
    if not reader.get("partial") and keys == [goal]:
        return True
    # A method title cannot override a conflicting key in the input.
    return named and not any(m[1] not in keys and m[1].casefold() == goal.casefold()
                             for m in re.finditer(_LABEL, source))


def rank(cards, row, value=None, *, db=None, choosing=False, scope=None):
    """Search every compatible contract. Only a literal match can run without a decision."""
    goal = row["objective"].strip()
    words = _terms(goal)
    if scope is not None:
        from . import source_ref
        value = source_ref.resolve(row["brief"], value, scope)
    scoped = scope is not None or db is not None and selection(db, row) is not None
    learning = row["phase"] == "learn"
    source = row["brief"] if value is None else value
    automatic = row["tool"] in ("", "auto")
    matches = []
    for card in _compatible(cards, row, value):
        if automatic and card.get("manual_only"):
            continue
        title = card["name"].strip()
        terms = _terms(title + " " + card["purpose"])
        if choosing and (reader := card.get("reader")):
            # A compiled field can improve retrieval. Do not publish private examples.
            for key in _reader_keys(reader):
                terms.update(_terms(key))
        overlap = len(words & terms)
        if not choosing and learning and automatic and not overlap:
            continue
        if not choosing and not learning:
            if automatic and not _literal(card, goal, source):
                continue
            if not _accepts(card, row["brief"], value, scoped):
                continue
        # A title and word overlap are search signals. Never use them to
        # break a tie between two possible interpretations of a field.
        score = (title.casefold() == goal.casefold() if choosing or learning else False,
                 overlap if choosing or learning else 0, "operation" not in card)
        matches.append((score, card))
    return sorted(matches, key=lambda item: item[0], reverse=True)


def pin(card):
    fields = ("id", "version", "digest", "name")
    fields += tuple(k for k in ("reader", "manual_only") if k in card)
    if "operation" in card:
        fields += ("shared", "kind", "actor", "operation", "revision")
    return {key: card[key] for key in fields}


def selection(db, row, *, include_decision=True):
    """Recover the current reference. A replacement input retires older selections."""
    if row["step"]:
        for phase, value, receipt in db.execute("""SELECT phase,value,receipt FROM checkpoints
                WHERE goal=? AND phase IN ('input','replan','decision') ORDER BY step DESC""", (row["id"],)):
            if phase != "decision":
                return json.loads(receipt).get("selection")
            if include_decision:
                choice = json.loads(value)
                if choice.get("state") == "ready" and "selection" in choice:
                    return choice["selection"]


def argument(db, row):
    """A replan can cite a passage without replacing or duplicating the private source."""
    value = json.loads(row["arguments"])
    if row["phase"] == "learn":
        value = value["input"]
    if (span := selection(db, row)) is not None:
        from . import source_ref
        return source_ref.resolve(row["brief"], value, span)
    return value


def same_operation(card, selected):
    """Compare pinned authority and executable identity. Recompute reader metadata at use."""
    def identity(method):
        return dict(method, reader="reader" in method)
    return identity(pin(card)) == identity(selected)


def current(db, agent, row, selected):
    """Recheck the pinned provider and its record scope in one catalogue read."""
    value = argument(db, row)
    methods, connection = _shared(db, agent, row, value, pinned=True)
    for card in methods:
        if same_operation(card, selected) and _accepts(card, row["brief"], value, selection(db, row) is not None):
            return connection, card
