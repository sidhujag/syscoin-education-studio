"""Per-goal collaboration. Rank descriptions locally and pin one approved operation."""
from bisect import bisect_right
from itertools import accumulate
from unicodedata import category
import json
import re
import sqlite3

from . import agent_relay, agent_synthesis, agent_tools, agent_wasm
from .agent_store import encode, identifier, task_title, text
from .client_connector import WorkspaceOffline


METHOD_LIMIT = 6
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
_BRACKET = agent_synthesis.BRACKET
_TOKEN = rf"""(?:["']|{_BRACKET}|[^\x00-\x7f\w\s])"""
_SUFFIX = re.compile(rf"\s*(?:[=:]\s*{_TOKEN}?|{_BRACKET})\s*")
_ENDS = re.escape("".join(agent_synthesis.PAIRS.values()))
_SURFACE = re.compile(rf"{agent_synthesis.KEY}{_SUFFIX.pattern}|{_TOKEN}|[{_ENDS}]")
RECORD_HELP = "Choose the source passage for this reading, or clarify which record and value to use."


def record_line(row, scope, card):
    """Keep the original row number. Copies in other values do not create rows."""
    lines = enumerate(row["brief"].splitlines(), 1)
    if scope.get("match") == "format":
        found = [(n, line) for n, line in lines if line.strip() and not ambiguous(card, line, scoped=True)]
        return found[0] if len(found) == 1 else None
    key = row["objective"].strip()
    found = [(n, line) for n, line in lines if (content := line.lstrip()).startswith(key)
             and not agent_synthesis.cuts_key(content, len(key))]
    if len(found) == 1:
        number, line = found[0]
        if (first := _first_field(line)) is not None and line[:first].strip() == key:
            return number, line


def _reader_keys(reader):
    return reader["fields"] if "fields" in reader else [reader["field"]]


def _surface(text, *, identifiers=False, keys=()):
    """Return the original name and header spans, opener and matching end of each outer field."""
    groups = []
    scan = 0
    tokens = agent_synthesis.syntax(text, identifiers=identifiers)
    if keys and '"' in tokens:
        # An attached quote can be part of a complete declared identifier.
        # Protect only whole names at field boundaries, never suffixes.
        joined = agent_synthesis.syntax(text, identifiers=True)
        if joined != tokens:
            view = list(tokens)
            for field in re.finditer(_LABEL, joined):
                a, b = field.span(1)
                if text[a:b] in keys:
                    view[a:b] = joined[a:b]
            tokens = "".join(view)
    while hit := _SURFACE.search(tokens, scan):
        first = hit.start()
        name = slice(*hit.span(1)) if hit[1] else None
        while True:
            opener = hit.start() + len(hit[0].rstrip()) - 1
            opening = agent_synthesis.delimiter(text, opener, tokens)
            scan = hit.end()
            if not agent_synthesis.enclosure(opening):
                # Outside a group a word-final quote can be punctuation.
                if agent_synthesis.closing(opening) and not (
                        category(opening) == "Pf" and opener and text[opener-1].isalnum()):
                    return
                stop = None
                break
            stop = agent_synthesis.closing_offset(text, scan, opening, tokens)
            if stop < 0:
                return
            scan = stop + 1
            # A quoted name follows the same nesting and escaping rules as a value.
            if name or not (suffix := _SUFFIX.match(tokens, scan)):
                break
            if suffix[0].lstrip()[0] not in "=:" and not agent_synthesis.quoted(opening):
                break
            if stop == first + 1:
                return
            name = slice(first + 1, stop)
            hit = suffix
        if name or stop is not None:
            groups.append((name, slice(first, hit.end()), opener, stop))
    return groups


def _first_field(text):
    return next((head.start for name, head, _, _ in _surface(text) or () if name), None)


def passages(brief, methods):
    """Illustrate possible literal inputs. Only the worker chooses their relevance."""
    ends = list(accumulate(map(len, brief.splitlines(keepends=True))))
    for name_span, head, _, stop in _surface(brief) or ():
        if name_span and stop is not None:
            key, start = brief[name_span], head.start
            row = bisect_right(ends, start)
            if stop >= ends[row]:
                continue  # A method choice names one line.
            quote = brief[start:stop+1]
            for name, card in methods.items():
                reader = card.get("reader") or {}
                if (key == reader.get("field") and reader.get("forms")
                        and not ambiguous(card, quote, scoped=True)):
                    ref = dict(method=name.replace("use:", "select:"), start=start, quote=quote)
                    if len(ends) > 1:
                        ref["line"] = row + 1
                    yield ref


def _bind(reader, text, scoped):
    """Resolve fields on the record surface, preserving their original offsets."""
    keys = set(_reader_keys(reader))
    positions = agent_synthesis.positions(reader, text) or ()
    covered = bytearray(len(text))
    fields = {}
    quotes = {}
    allow_quotes = (scoped and reader["bounded"] and not keys and reader.get("opaque")
                    and not reader.get("field_slot") and not reader.get("partial"))
    quote_tokens = agent_synthesis.syntax(text) if allow_quotes else None
    groups = _surface(text, keys=keys)
    if groups is None:
        return
    end = 0
    for name, head, opener, stop in groups:
        key = text[name] if name else None
        enclosed = stop is not None
        if not scoped:
            if keys and (not enclosed or re.search(r"\w", text[end:head.start])):
                return
            if not enclosed and not any(a <= name.stop < b for a,b,_,_ in positions):
                return
        # A quoted name is metadata, even if it looks like an entire reading.
        if name and any(head.start <= b < name.stop for _,b,_,_ in positions):
            positions = ()
        start = end = head.stop
        if enclosed:
            # Attached quotes can also join names. Check all joins together
            # so a second name cannot hide a conflicting field.
            if agent_synthesis.infix(text, opener, text[opener]):
                alternate = text[opener-1:stop]  # include the adjoining word character
                other = _surface(alternate, identifiers=True)
                if other is None or any(n and n.start and alternate[n] in keys for n, *_ in other):
                    return
                if not keys and agent_synthesis.positions(reader, alternate):
                    return
            # A field owns the punctuation after its key. An anonymous group
            # owns only its content. A following marker may start on the close.
            inside = name.stop if name else start
            if key and reader.get("field_slot") and not text[inside:opener].strip():
                inside = start
            covered[inside:stop] = b"\1" * (stop-inside)
            if (allow_quotes and name is None and (opening := agent_synthesis.delimiter(text, opener, quote_tokens))
                    and agent_synthesis.quoted(opening)):
                quotes[opener+1] = stop
            end = stop + 1
        if key not in keys:
            continue
        if key in fields:
            return
        fields[key] = name.start, end
        if enclosed:
            value = text[start:stop]
            opening, close = text[opener], text[stop]
            # A literal reader cannot borrow a neighbour's closing delimiter.
            nested = re.finditer(_LABEL, agent_synthesis.syntax(value + close))
            if (not value.strip() or opening in value or close in value
                    or any(agent_synthesis.enclosed_field(m[0]) for m in nested)
                    or opening == close and re.match(r"[^" + close + r"\r\n]+" + close + r"\s*[:=]", text[end:])):
                return
    if keys != fields.keys() or not scoped and keys and re.search(r"\w", text[end:]):
        return
    # The record surface and the program must agree on every read.
    # Only an independent field can be retried on a narrower input.
    if positions and _agrees(text, positions, fields, 0, covered, quotes):
        return slice(None)
    if (len(fields) == 1 and reader["bounded"] and len(reader.get("forms", ())) == 1
            and not reader.get("opaque") and not reader.get("partial")):
        area = slice(*next(iter(fields.values())))
        exact = agent_synthesis.positions(reader, text[area])
        if exact and _agrees(text[area], exact, fields, area.start):
            return area


def _agrees(text, positions, fields, offset, covered=None, quotes=None):
    def exposed(first, start, stop, finish):
        if not covered:
            return True
        if covered[first]:
            return False
        # An exact exposed marker can open an anonymous quote and select
        # a subvalue within it. Its value and suffix must stay in that
        # group, or end on the closing delimiter itself.
        if quotes and start in quotes and first < start-1:
            close = quotes[start]
            return (start < stop <= close and stop < finish <= close+1
                    and not any(covered[first:start]))
        return not covered[finish-1]

    seen = set()
    for first, start, stop, finish in positions:
        if not exposed(first, start, stop, finish):
            return False
        marker = text[first:start]
        value = text[start:stop]
        close = agent_synthesis.enclosed_field(marker)
        if not value.strip() or not close and _first_field(value) is not None:
            return False
        if label := agent_synthesis.label(marker):
            index, key = label
            if key not in fields or fields[key][0] != offset + first + index:
                return False
            if close and fields[key][1] != offset + finish:
                return False
            seen.add(key)
        elif marker:
            # The program takes the first literal. Only another exposed
            # occurrence competes with that choice.
            right = text[stop:finish]
            end = stop
            for token in re.compile(re.escape(marker)).finditer(text, first + 1):
                if covered and covered[token.start()]:
                    continue
                if end < token.end():
                    end = text.find(right, token.end())
                    if end < 0:
                        break
                if end > token.end() and exposed(token.start(), token.end(), end, end+len(right)):
                    return False
    return fields.keys() == seen


def ambiguous_input(reader, text, *, scoped=False):
    return bool(reader and isinstance(text, str) and _bind(reader, text, scoped) is None)


def projection(card, record, *, scoped=False):
    """Only certified field readers can receive a strict subrange."""
    if card.get("manual_only"):
        return
    reader = card.get("reader")
    if not reader or not isinstance(record, str):
        return slice(None)
    if not scoped and (reader.get("partial") or not _reader_keys(reader)):
        return
    return _bind(reader, record, scoped)


def ambiguous(card, record, *, scoped=False):
    return projection(card, record, scoped=scoped) is None


def bind_input(row, card, record, scope):
    """A passage can select a field but cannot manufacture a key by cutting it."""
    from . import source_ref
    if card.get("reader") and scope and (start := scope.get("start")):
        value = _input(row)
        source = row["brief"] if value is None else value
        if agent_synthesis.cuts_key(source, start, card["reader"]):
            # At a joined delimiter only a complete value is unambiguous.
            if not any((opener + 1, stop) == (start, scope["end"])
                       for _, _, opener, stop in _surface(source) or ()):
                return
    area = projection(card, record, scoped=scope is not None)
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
    # Every eligible card of a given input kind checks the same local value.
    # Reuse only that validation result during this discovery, not authority.
    accepted = {}
    for card in cards:
        if row["tool"] not in ("", "auto", card["name"], card["id"]):
            continue
        if row["phase"] == "learn" and card["contract"] != dict(input="string", output="string"):
            continue
        kind = card["contract"]["input"]
        if kind not in agent_wasm.TYPES:
            continue
        if kind not in accepted:
            try:
                agent_wasm.encode(value if value is not None else "", kind)
            except ValueError:
                accepted[kind] = False
            else:
                accepted[kind] = True
        if accepted[kind]:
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
    named = task_title(goal) in (task_title(card["name"]), task_title(card["purpose"]))
    reader = card.get("reader")
    if not reader:
        return named
    keys = _reader_keys(reader)
    if not reader.get("partial") and keys == [goal]:
        return True
    # A method title cannot override a conflicting key in the input.
    return named and not any(name and (key := source[name]) not in keys and key.casefold() == goal.casefold()
                             for name, _, _, _ in _surface(source) or ())


def rank(cards, row, value=None, *, db=None, choosing=False, scope=None):
    """Search every compatible contract. Only a literal match can run without a decision."""
    goal = row["objective"].strip()
    words = _terms(goal)
    if scope is not None:
        from . import source_ref
        value = source_ref.resolve(row["brief"], value, scope)
    scoped = scope is not None or (not choosing and db is not None and selection(db, row) is not None)
    learning = row["phase"] == "learn"
    source = row["brief"] if value is None else value
    automatic = row["tool"] in ("", "auto")
    matches = []
    for card in _compatible(cards, row, value):
        if card.get("manual_only"):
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


def offered(row, ranked, value, scope=None):
    """Count usable methods per input. Passage selection and practice decide the input later."""
    options = []
    for _, card in ranked:
        binding = {}
        if value is not None and row["phase"] != "learn":
            try:
                binding = bind_input(row, card, value, scope)
            except ValueError:
                continue
            if binding is None:
                continue
        options.append((card, binding))
        if len(options) == METHOD_LIMIT:
            break
    return options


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


def _input(row):
    value = json.loads(row["arguments"])
    return value["input"] if row["phase"] == "learn" else value


def argument(db, row):
    """A replan can cite a passage without replacing or duplicating the private source."""
    value = _input(row)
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
