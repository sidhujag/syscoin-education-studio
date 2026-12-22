"""Per-goal collaboration. Rank descriptions locally and pin one approved operation."""
import calendar
import json
import re
import sqlite3

from . import agent_relay, agent_synthesis, agent_tools, agent_wasm, client_terms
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


def _word(pattern):
    """Only standalone words delimit prose. A dot or dash can join parts of a field."""
    return rf"(?<![\w.-])(?:{pattern})(?!\w|[.-]+\w)"


_REQUEST = re.compile(_word("what|which|return|extract|read|find|give|report|show|tell|identify|need|get"))
_CONTEXT = re.compile(r"[?!;]|" + _word("from|for|in|on|using|given|when|where|did|does"))
_OUTPUT_TYPE = re.compile(_word("as (?:an? )?(integer|boolean|string|strings|list of strings|text)"))
_COMPOUND = re.compile(r"[|,+]|" + _word("and|or|with"))
_OPENER = agent_synthesis.OPENER
_LABEL = agent_synthesis.LABEL
_PREPOSITIONS = ("for", "from", "on", "in", "of", "about")
_DASHES = r"\u00ad\u2010-\u2015\u2212-"
_ID_CHAR = rf"[\w.{_DASHES}]"
_HEADER_TOKEN = re.compile(_ID_CHAR + r"+(?=[ \t]*:)")
_VALUE_END = re.compile(r"""["'”’»`]?\s*(?:[\]})>,.;]|$)""")
# A date or a numbered change may introduce a newer value for the
# selected record. Recognize the label independently of the ID format.
_CALENDAR = {name[:n].casefold() for name in (*calendar.month_name, *calendar.day_name)
             for n in range(3, len(name) + 1)} | {"yesterday", "today", "tomorrow"}
_CHANGE = re.compile(r"\b(?:rev(?:isions?|ised)?|versions?|correct(?:ions?|ed)|amend(?:ments?|ed)|"
                     r"updat(?:es?|ed)|edit(?:s|ed)?|errat(?:a|um)|chang(?:es?|ed))\b", re.I)
# The colon in an ISO timestamp can look like the end of a heading.
_NUMERIC_DATE = re.compile(r"\d{1,4}[-.]\d{1,2}[-.]\d{1,4}(?:t\d{1,2})?")
_TIME_PREPOSITIONS = frozenset(("at", "to", "from", "by", "until", "after", "before", "since", "around",
                                "between", "through", "past"))
_REFERENT = re.compile(r"\b(?:" + "|".join(_PREPOSITIONS) + rf")\s+(?:the\s+)?([\w.-]+)(?:\s+#?({_ID_CHAR}+))?"
                      rf"(?=$|[,;:]|\s+(?:\w+\s+)*{_REQUEST.pattern})")
# A sentence ending in a quantity ("24 kg. Correction: ...") is
# still part of the same record. Dots and dashes join tokens internally.
_HEADER = re.compile(r"(?<![\w.-])([\w.-]{0,63}\w)[ \t]+#?" + rf"({_ID_CHAR}{{1,64}})[ \t]*:")
# A pasted time may include fractional seconds, a day period and a
# spelled-out zone. Mask only this span, preserving all source offsets.
_PERIOD = r"[^\S\r\n]*[ap]\.?[^\S\r\n]*m\b\.?"
_CLOCK = re.compile(
    r"(?<![\w#])(?:((?:[01]?\d|2[0-3]):)[0-5]\d(?::[0-5]\d(?:[.,]\d+)?)?(?!\d)"
    rf"(?:{_PERIOD})?|(?:0?[1-9]|1[0-2]){_PERIOD})"
    # A zone can be separated from the time by punctuation or a region
    # such as U.S. Match the complete phrase, leaving later records alone.
    r"(?:,?(?:[^\S\r\n]+(?:[^\W\d_]\.){2,})?"
    r"(?:[^\S\r\n]+[^\W\d_]+){1,4}[^\S\r\n]+time\b)?"
    r"(?:[^\S\r\n]*(?:utc|gmt)?[+-]\d{1,2}(?::?[0-5]\d)?\b)?"
    r"(?:,?[^\S\r\n]+(?-i:[A-Z]{2,5})(?=[,:;.]))?:?", re.I)
RECORD_HELP = "Choose one record. Name its identifier or provide just that record as the tool input."
_FILLER = {"failed", "failing", "fail", "field", "value", "only", "output", "result"}
_ALIASES = {"id": "identifier", "arch": "architecture", "cpu": "processor", "pkg": "package",
            "crate": "package"}


def _new_record(current, previous, header, clock):
    """A change of kind needs more than two capitalized words and a colon."""
    kind, code = header.groups()
    if (kind.casefold() in _PREPOSITIONS or kind.casefold() in _TIME_PREPOSITIONS
            or kind.casefold() in ("this", "that", "same", "number", "no", "no.", "id")):
        return False
    # A hash sign can number either a record or an amendment. Check the
    # meaning of the heading before using punctuation to infer a boundary.
    for label in (kind, code):
        word = label.casefold().rstrip(".")
        if (_CHANGE.fullmatch(word) or _NUMERIC_DATE.fullmatch(word)
                or _CALENDAR.intersection(re.split(r"[-.]", word))):
            return False
    # A heading can sit inside an amendment or introduce one.
    if _CHANGE.search(re.split(r"[.;!?\n]", previous)[-1]):
        return False
    # A separately marked identifier can follow any complete field, even
    # when its final dot also belongs to an abbreviation such as p.m.
    if header.string[header.start(2)-1] == "#":
        return True
    if previous and previous[-1] not in "\n.;!?])}":
        # Compact tables can run numbered entries together without any
        # punctuation. Require a consistent numbering style in both rows.
        return (not clock and kind.islower() and current[2].isdecimal()
                and code.isdecimal() and not kind.endswith("ed"))
    if code.casefold() == current[2].casefold():
        return True
    if code.isalpha():
        # Unmarked names need a label/name contrast, as in "run Red".
        return (len(code) == 1 and code.isupper()) or (kind.islower() and code.istitle())
    if clock:
        # A compact hour is also prose after a dated action. Keep this
        # ambiguous unless it has the form of a label followed by an ID.
        return kind.islower() and not kind.endswith("ed")
    return True


# A long dash can join words to an ID without intervening spaces. Keep
# complete IDs as written, including a dash inside a compound identifier.
_PROSE_DASH = re.compile(r"[\u2012-\u2015](?=\w)")
_REFERENCE = re.compile(rf"#?\w(?:{_ID_CHAR}*\w)?")
# A declared name can also be an article. It is safer to keep the
# reference unless another noun actually fills the role of subject.
# In "A box weighed ...", box is the noun. In "A weighed just ...",
# A itself is a possible subject, whatever quantity or qualifier follows.
_AFTER_ARTICLE = re.compile(r"\s+([\w-]+)\b")
_ARTICLE_OBJECT = re.compile(r"\s+(?:an?|the|its)\s+", re.I)
_NOUN_PHRASE = re.compile(
    r"\s+(?:new|another|second|separate|other|different|single|small|large|recent|fresh|"
    r"third|previous|distinct|regular|similar|further|later|former|prior|additional)\s+[\w-]+"
    r"|\s+(?:[\w-]+\s+){0,3}(?:adjustment|revision|version|correction|amendment|update|edit|change)\b", re.I)
_VERB_AFTER_NOUN = re.compile(
    r"(?:\s+\w+ly)?\s+(?:[\w-]+(?:s|ed)|is|was|will|can|may|could|might|would|must|should|had|"
    r"came|went|got|took|hit|cost|sold|became|made)\b", re.I)
_MODIFIER = re.compile(r"(?:[\w-]+ly|now|then|again|still|alone|also|too|itself|only|just|even|never|once|"
                       r"by|on|along|together|already|almost|nearly|each|both|at|no)\b", re.I)
_NOUN_LINK = re.compile(r"\s+(?:and|or|for|of|from|with|in|by|to)\b", re.I)
_AUXILIARY = re.compile(r"(?:is|was|has|had|will|can|must|should|could|would|may|might|did|does|went|"
                        r"got|took|put|came|cost|hit|sold|became|made|read)\b", re.I)


def _name_or_article(body, end):
    """Resolve an upper-case name without guessing the words after a verb."""
    head = _AFTER_ARTICLE.match(body, end)
    if not head:
        return True
    word = head[1].casefold()
    if _MODIFIER.fullmatch(word) or _AUXILIARY.fullmatch(word):
        return True
    if _NOUN_PHRASE.match(body, end) and not _ARTICLE_OBJECT.match(body, head.end()):
        return False
    # A singular subject can introduce a verb with an -s ending, or a
    # regular past-tense verb. Leave its complements unrestricted.
    if word.endswith("ed") or (word.endswith("s") and not word.endswith(("ss", "us"))):
        return True
    after = head.end()
    if _VERB_AFTER_NOUN.match(body, after) or _NOUN_LINK.match(body, after):
        return False
    return True


# A heading applies to every member, whether the author uses a noun
# ("order numbers"), a modifier ("orders numbered") or both. Read these
# only between the subject and its first value, never inside the list.
_LIST_NOUN = re.compile(r"(?:id|identifier|no|num(?:ber)?|ref(?:erence)?|code|name|label|key)s?")
_LIST_MODIFIER = re.compile(
    r"with|having|under|bearing|the|these|following|as|by|of|"
    r"\w+(?:ed|en)|known|below|above|here|next")
_LIST_INTRO = re.compile(r"(?:\s|[:：,–—]|\.(?=\s))")
# Strip wrappers only when comparing punctuation between two references.
# Preserve every character of an ID and of the record passed to a reader.
_LIST_WRAPPERS = str.maketrans("", "", """()[]{}<>"'“”‘’«»`""")
_LIST_JOIN = re.compile(r"(?:as\s+well\s+as|(?:together|along)\s+with|and|or|plus)\b", re.I)
_LIST_LINK = re.compile(rf"(?:,?\s*(?:{_LIST_JOIN.pattern}|&)|,|/|;|\+)", re.I)


def _paired_names(body, identifier, siblings, plural):
    """A list can follow a value, as in 'Moved crates to bay[9]: (A), (B)'."""
    chosen = peer = group = False
    wrapped_count = end = join_end = 0
    for item in _REFERENCE.finditer(body):
        if item.start() < join_end:
            continue
        word = item[0].lstrip("#").casefold()
        join = _LIST_JOIN.match(body, item.start())
        if join and word != identifier and word not in siblings:
            join_end = join.end()
            continue
        between = body[end:item.start()]
        bare = between.translate(_LIST_WRAPPERS).strip()
        if not _LIST_LINK.fullmatch(bare):
            chosen = peer = False
            wrapped_count = 0
        if re.search(r"[.!?;]", between):
            group = False
        if word in plural:
            group = True
        # The opening of a data value is not the start of an enumeration.
        # Distinguish "tag(A)" and "tag=[ B ]" from ": (A), (X) and (B)".
        prefix = between.rstrip()
        wrapped = prefix.endswith(("(", "[", "{", "<"))
        literal = wrapped and (end and len(prefix) == 1 or "=" in prefix)
        end = item.end()
        if literal:
            chosen = peer = False
            wrapped_count = 0
            continue
        if wrapped:
            wrapped_count += 1
        # Bare numbers can be quantities ("invoice 17 and 7 items").
        # A separately bracketed number is a distinct member of the list.
        if word == identifier and (wrapped or not identifier.isdecimal()):
            chosen = True
        if word in siblings and (wrapped or not identifier.isdecimal()):
            peer = True
        # Other list members need not have their own entries. Without
        # declared peers, require both a heading and coordinated names.
        if chosen and (peer or (group and wrapped_count >= 2)):
            return True
    return False


def _refers_back(current, body, implicit, identifiers=(), siblings=()):
    """A sibling changes the implied subject, never the meaning of a named reference."""
    subject, identifier = (part.casefold() for part in current.groups())
    plural = {subject+"s"}
    if subject.endswith(("s","x","z","ch","sh")):
        plural.add(subject+"es")
    elif subject.endswith("y") and subject[-2:-1] not in "aeiou":
        plural.add(subject[:-1]+"ies")
    kinds = plural | {subject}
    cues = {*_PREPOSITIONS, *kinds, "to", "number", "no", "id"}
    # Neither the hour nor the minutes in "moved to 2:30" name a record.
    # Preserve compact IDs such as 3PM and the break after a timestamp.
    if not _CLOCK.fullmatch(identifier):
        body = _CLOCK.sub(" ; ", body)
    # Retain the boundary even after splitting prose from a short name
    # that is also a common word (e.g. "A—its status changed").
    attached = set()
    if _PROSE_DASH.search(body):
        def segment(match):
            token = match[0]
            if token.lstrip("#").casefold() in identifiers:
                return token
            # In "P—Q—use ..." preserve the longest declared compound ID.
            # Either side of a dash can be prose. At each boundary keep the
            # longest declared compound, replacing only the separating dash.
            def boundary(mark):
                # A numeric suffix often extends an identifier (Bay—4).
                # Before a number split only for a declared name of this
                # kind, including a complete compound such as 17—11.
                begin = mark.end()
                if not token[begin].isdecimal():
                    return True
                def known(pos):
                    piece = token[begin:pos].casefold()
                    return piece == identifier or piece in siblings
                return (len(token)-begin <= 64 and known(len(token)) or
                        any(known(gap.start()) for gap in _PROSE_DASH.finditer(token, begin, begin+66)))
            breaks = [m.start() for m in _PROSE_DASH.finditer(token) if boundary(m)]
            chunks, start, i = [], 0, 0
            while i < len(breaks):
                if len(token)-start <= 65 and token[start:].lstrip("#").casefold() in identifiers:
                    break
                end = breaks[i]
                j = i
                while j < len(breaks) and breaks[j] - start <= 65:
                    if token[start:breaks[j]].lstrip("#").casefold() in identifiers:
                        attached.add(match.start()+start)
                        end = breaks[j]
                        i = j
                    j += 1
                chunks.append(token[start:end])
                start = end+1
                i += 1
            return " ".join([*chunks,token[start:]])
        body = _REFERENCE.sub(segment, body)
    article = identifier in ("a", "an", "the")
    # An article next to a second declared name can be the name itself.
    # Numbers still need the quantity checks below (e.g. "box 8 and 7 items").
    if (article or identifier in cues or any(delim in body for delim in "([{<")) and (
            _paired_names(body, identifier, siblings, plural)):
        return True
    previous, prior, offset = "", "", 0
    # Punctuation can enclose a name. Keep separators inside an ID,
    # but do not read a trailing dash or period as part of that ID.
    listing = False
    heading = False
    for match in _REFERENCE.finditer(body):
        raw = match[0]
        word = raw.lstrip("#").casefold()
        # Keep a set of coordinated IDs together ("orders 7 and 8 only").
        # A conjunction before an unrelated quantity gives no such evidence.
        # Labels such as "IDs" describe the entire coordinated group.
        # Either the record kind or the label can carry the plural.
        separator = body[offset:match.start()]
        joined = listing and _LIST_LINK.fullmatch(separator.translate(_LIST_WRAPPERS).strip())
        if prior in kinds:
            listing = "plural" if prior in plural else "singular"
            heading = True
        elif heading and (_LIST_NOUN.fullmatch(prior) or _LIST_MODIFIER.fullmatch(prior)):
            if prior.endswith("s") and _LIST_NOUN.fullmatch(prior):
                listing = "plural"
        else:
            heading = False
            if not (joined or prior in ("and", "or") or word in ("and", "or")):
                listing = False
        if implicit and _CHANGE.fullmatch(word) and body[match.end():match.end()+1] not in ("[", "]"):
            # A declared sibling can be the subject of a transition.
            # A sentence break still starts an independent correction.
            if not (prior in siblings and body[offset:match.start()].isspace()
                    and word.endswith("ed") and re.match(r"\s+(?:from|to|its)\b", body[match.end():], re.I)):
                return True
        if implicit and word == subject and prior in ("this", "that", "same"):
            return True
        if word == identifier:
            gap = body[offset:match.start()].strip()
            after = body[match.end():match.end()+2].casefold()
            if raw.startswith("#") or after in ("'s", "’s") or (prior in cues and not gap):
                return True
            # Names in prose follow the same case-insensitive comparison
            # as a record header. Quotation marks need not match the
            # punctuation in the original heading.
            before = gap.rstrip("\"'“‘«`").rstrip()
            quoted = before != gap
            # Exclude a stored value such as state[IN] or code=[ "7" ].
            literal = before.endswith(("[", "{", "(", "<", "=")) and _VALUE_END.match(body, match.end())
            if literal and (prior in cues or listing) and not before.endswith("="):
                # In 'cases (B), (A) and (C)' a comma and surrounding
                # wrappers still join two names. Attached field values
                # like tag(B7) remain data, including after a list.
                intro = separator.lstrip(")]}>”’»")
                literal = not (joined or "=" not in before and _LIST_INTRO.match(intro))
            if article:
                named = listing or raw.isupper() and (
                    match.start() in attached or _name_or_article(body, match.end()))
            elif word.isdecimal():
                # Distinguish a bare subject from a quantity ("and 7 items")
                # or another numbered entity ("for account 7").
                other = (previous in _PREPOSITIONS or previous == "to" or _CHANGE.fullmatch(previous)) and prior not in cues
                quantity = prior in ("and", "or", "plus") and re.match(r"\s+\w+[.!,;]?\s*$", body[match.end():])
                # A singular record can be followed by an unrelated count
                # ("order 38 and 17 packages"). Plural headers govern the
                # whole list, including a trailing adverb ("... 17 only").
                count = quantity and re.match(r"\s+\w+s\b", body[match.end():], re.I)
                grouped = listing and (listing == "plural" or not count)
                named = bool(before) or grouped or not (other or quantity)
            else:
                named = identifier not in cues or raw.isupper() or (not prior and raw.istitle())
            if not literal and (quoted or named):
                return True
        previous, prior, offset = prior, word, match.end()
    return False


def record_input(question, source, *, legacy=False):
    """Keep a named record verbatim. Repeated fields without a unique selection need clarification."""
    if not isinstance(source, str):
        return source
    goal = question.casefold()

    def repeated(text):
        # Repeated hours or offsets are not duplicate field labels.
        keys = re.findall(_LABEL, _CLOCK.sub(" ", text).casefold())
        return len(keys) != len(set(keys))

    # A line may contain several records. Match complete header tokens, never
    # a substring of another identifier or a value inside a field.
    # No header starts inside a time ("30 PM:", "PM UTC:"). Preserve
    # the first colon to detect ambiguous record IDs like "job 14:30".
    # Offsets still index the original, unmodified source.
    def mask(m):
        # A single token before a colon may be an identifier (e.g. 3PM).
        # Preserve that boundary, even if the value resembles a clock.
        if not m[1] and _HEADER_TOKEN.match(source,m.start()):
            return m[0]
        prefix = m[1] or ""
        return prefix + "\0" * (len(m[0]) - len(prefix))

    headings = _CLOCK.sub(mask, source)
    # A time after a preposition ("moved to 2:30 PM") describes the
    # existing record. A potential ID after a noun still needs checking.
    heads = [h for h in _HEADER.finditer(headings)
             if not (h[1].casefold() in _TIME_PREPOSITIONS and _CLOCK.match(source, h.start(2)))]
    if not heads:
        return None if repeated(source) else source
    tokens = [word.rstrip(".") for word in re.findall(_ID_CHAR + "+", _OUTPUT_TYPE.sub("", goal))]
    # Record references are literal. Neither the kind nor the ID should
    # lose words ignored by the field search, e.g. the A in "for run A".
    descriptions = {"record", *(head[1].casefold() for head in heads)}
    descriptions.update(re.findall(_LABEL, _HEADER.sub("", source.casefold())))
    names = set()
    start = 0
    if prefix := _HEADER.match(goal.lstrip()):
        names.add(prefix.groups())
        start = 2
    for i, (prep, kind, ident) in enumerate(zip(tokens, tokens[1:], tokens[2:])):
        if i < start or prep not in _PREPOSITIONS:
            continue
        start = i + 3
        # Pointing to this record, its kind or a supplied field names no ID.
        if kind in ("the", "this", "that") and ident in descriptions:
            continue
        if start < len(tokens) and tokens[start] in ("and", "or"):
            return None
        names.add((kind, ident))
    # A trailing ID alone may identify just one header. If it has no
    # match, do not silently use the only record that was supplied.
    if len(tokens) >= start + 2 and tokens[-2] in _PREPOSITIONS:
        candidates = [h for h in heads if h[2].casefold() == tokens[-1]]
        if len(candidates) != 1:
            return None
        names.add((candidates[0][1].casefold(), tokens[-1]))
    pairs = set(zip(tokens, tokens[1:]))
    pairs.update(names)
    matches = [i for i, head in enumerate(heads) if (head[1].casefold(), head[2].casefold()) in pairs]
    if len(heads) == 1 and not matches and not repeated(source):
        kind = heads[0][1].casefold()
        return None if names or any(k == kind for k, _ in pairs) else source
    if len(matches) != 1:
        return None
    index, = matches
    head = heads[index]
    # An incidental pair like "crate name" cannot override a named record.
    if names and names != {(head[1].casefold(), head[2].casefold())}:
        return None
    remaining = set(tokens[start:] if names else tokens)
    if any(other is not head and other[1].casefold() == head[1].casefold()
           and other[2].casefold() in remaining for other in heads):
        return None
    # A differently named record is still a boundary. A reader may receive
    # the selected record, never the neighbouring job or its fields.
    if legacy and index + 1 < len(heads) and heads[index + 1][1].casefold() != head[1].casefold():
        # Earlier argument plans ran to the next header of the same kind.
        # Never replay an existing operation with a different argument.
        return None
    end = len(source)
    if index + 1 < len(heads):
        other = heads[index + 1]
        end = other.start()
        # "job 14:30" could be a clock or a new record. Never pass a
        # possible neighbour, or truncate an update on a guessed boundary.
        stamp = _CLOCK.match(source, other.start(2))
        if stamp and stamp[1]:
            return None
        ambiguous = other[1].casefold() != head[1].casefold()
        if ambiguous and not _new_record(head, headings[head.end():end].rstrip(" \t"), other, stamp):
            return None
        # Nested captions and timestamps do not end a reference. Check
        # whole entries, excluding genuine sibling IDs from the prose.
        identifiers = {h[2].casefold() for h in heads}
        siblings = {h[2].casefold() for h in heads if h[1].casefold() == head[1].casefold()}
        siblings.discard(head[2].casefold())
        start = other.end()
        for h in heads[index + 2:]:
            when = _CLOCK.match(source, h.start(2))
            if when and when[1]:
                continue
            if not _new_record(head, source[start:h.start()].rstrip(" \t"), h, when):
                continue
            if _refers_back(head, source[start:h.start()], ambiguous, identifiers, siblings):
                return None
            start = h.end()
            if h[1].casefold() == head[1].casefold():
                ambiguous = False
        if _refers_back(head, source[start:], ambiguous, identifiers, siblings):
            return None
    record = source[head.start():end].rstrip()
    # Shared authorizations cover one line. Never drop a continuation or
    # choose the first of two values on the same record.
    if not source[head.end():end].strip() or len(record.splitlines()) > 1 or repeated(record):
        return None
    if record != source:
        subject = _subject(goal)
        wanted = _concepts(subject)
        present, _ = _record_keys(source, wanted)
        if present:
            available, _ = _record_keys(record, wanted)
            if not available or (_COMPOUND.search(subject) and not present <= available):
                return None
    return record


def _subject(text):
    """Separate a requested or declared output from the input it comes from."""
    phrase = _REQUEST.split(text.casefold(), maxsplit=1)[-1]
    return _CONTEXT.split(phrase, maxsplit=1)[0]


def _concepts(text):
    return {_ALIASES.get(t, t) for t in client_terms._terms(text) if t not in _FILLER}


def _embedded(record, marker):
    start = record.find(marker)
    return start > 0 and bool(re.match(r"[\w.-]", record[start - 1]))


def _reader_keys(reader):
    return reader["fields"] if "fields" in reader else [reader["field"]]


def _labels(db, card, records):
    """Return demonstrated keys, an empty list for unknown, or None for a known collision."""
    if reader := card.get("reader"):
        return _reader_keys(reader)
    if (db is None or "operation" in card
            or card["contract"] != dict(input="string", output="string")):
        return []
    version, manifest = agent_tools._version(db, card["id"], card["version"])
    cases = manifest["tests"]
    bounds = agent_synthesis._slice([case["input"] for case in cases], [case["output"] for case in cases])
    if bounds and (match := re.search(_LABEL + "$", bounds[0])):
        # A synthesized slice takes the first literal match. Even a named
        # parser cannot safely read "id[" if it lands inside "order_id[".
        if version["origin"] == "examples-v1" and match.start(1) == 0:
            for record in records:
                if _embedded(record, bounds[0]):
                    return None
        return [match[1]]
    return []


def _key_parts(text):
    """Match aliases in order while retaining the original field spelling."""
    return tuple((words, _ALIASES.get(term, term)) for words, term in client_terms._phrases(text))


def _record_keys(source, wanted):
    explicit, keys = set(), {}
    if wanted and isinstance(source, str):
        for key in set(re.findall(_LABEL, source)):
            if overlap := _concepts(key) & wanted:
                explicit.update(overlap)
                parts = _key_parts(key)
                canonical = tuple(term for _, term in parts)
                keys.setdefault(canonical, set()).add(key)
                # Every component can be a key in its own right. A missing
                # one cannot be supplied by a longer qualified key.
                for term in overlap:
                    keys.setdefault((term,), set())
                # Qualified tokens can also appear within a longer alias
                # (“previous order transaction_id”). The longest key wins.
                for i in range(2, len(canonical)):
                    keys.setdefault(canonical[:i], set())
                    keys.setdefault(canonical[-i:], set())
    return explicit, keys


def _named_keys(text, keys):
    """Prefer a qualified key at this position. A separate mention still counts."""
    if not keys:
        return set()
    parts = _key_parts(text)
    words = tuple(term for _, term in parts)
    sizes = sorted({len(key) for key in keys}, reverse=True)
    # Word matching tolerates aliases in prose. Explicit field tokens
    # preserve punctuation, including two different keys with the same words.
    tokens = {}
    for name in re.findall(r"\w+(?:[.-]+\w+)*", text):
        if re.search(r"[._-]", name):
            # An absent qualified field is not a request for one of its
            # components, even if the other word is normally ignored.
            key = tuple(term for _, term in _key_parts(name))
            if key not in keys and any(t in key for candidate in keys for t in candidate):
                return None
            tokens.setdefault(tuple(client_terms._words(name)), set()).add(name.casefold())
    found = set()
    i = 0
    while i < len(words):
        for size in sizes:
            key = words[i:i + size]
            if len(key) == size and key in keys:
                # A record can have distinct literal keys for the same concept.
                # Only a literal mention can disambiguate those keys.
                spellings = keys[key]
                literal = tuple(word for phrase, _ in parts[i:i + size] for word in phrase)
                if selected := tokens.get(literal):
                    matches = {name for name in spellings if name.casefold() in selected}
                    if len(matches) != len(selected):
                        return None
                else:
                    matches = {name for name in spellings if tuple(client_terms._words(name)) == literal}
                    if not matches:
                        matches = spellings
                    if len(matches) != 1:
                        return None
                found.update(matches)
                i += size
                break
        else:
            i += 1
    return found


# Use the same ordered vocabulary as discovery. Literal keys and record
# selection stay exact. Only prose comparisons expand the aliases.
_PROSE_TERMS = {" ".join(words): term.casefold() for words, term in client_terms._ALIASES.items()}
_PROSE_TERMS.update(_ALIASES)
# A multiword alias can use punctuation between its terms. Do not
# discard punctuation outside those names or between literal fields.
_PROSE_ALIAS = re.compile(_word("|".join(
    rf"[ ._/{_DASHES}]+".join(map(re.escape, name.split()))
    for name in sorted(_PROSE_TERMS, key=len, reverse=True))))


def _prose(value):
    # Compare a question, a learned field and its corrections using the
    # same aliases as discovery. The executable still needs its exact opening.
    value = re.sub(r"\s+", " ", value.casefold())
    value = re.sub(r"(?<=\w)['’]s(?= )", "", value)
    return _PROSE_ALIAS.sub(lambda m: _PROSE_TERMS[" ".join(client_terms._words(m[0]))], value)


def _record_subject(head, goal):
    """A reference to a selected record may use its noun, identifier or both."""
    # A note may identify the record in the question instead of a heading.
    reference = head or _HEADER.match(goal.lstrip()) or _REFERENT.search(
        _OUTPUT_TYPE.sub("", goal.casefold()).rstrip(" .?!"))
    if not reference:
        return None
    owner = re.escape(_prose(reference[1]))
    if reference[2]:
        token = r"#?" + re.escape(_prose(reference[2]))
        owner = rf"(?:{owner}(?:\s+{token})?|{token})"
    return rf"{owner}(?:['’]s)?"


def _field_boundary(subject):
    """Start of a standalone reference, excluding other field qualifiers."""
    return rf"(?:^|[^\w\s.-] ?|[.-] |\b(?:{subject}) )"


def _different_field(phrase, goal, owner, text, declared, compound):
    """Require the compound field, even if the tool title matches."""
    label = _prose(phrase)
    if owner:
        label = re.sub(rf"^{owner}\s+", "", label, flags=re.I)
    # A learned opening can also be a verb phrase. Only check a noun
    # phrase with a visible field separator.
    named = re.match(r"([\w.-]+(?:\s+[\w.-]+)*?)(?:\s+(?:is|was|are|were)\b|[^\w\s.-])", label)
    if not named:
        return False
    wanted = _prose(_subject(_OUTPUT_TYPE.sub("", goal.casefold()))).strip()
    if owner:
        wanted = re.sub(_word(owner) + r"\s+", "", wanted, count=1)
    field = named[1]
    if _COMPOUND.search(wanted) and not compound:
        return True
    # Without a heading the first word may itself identify the subject.
    # Dropping that word is safe only if the shortened label is unique.
    if not owner and " " in field and _concepts(wanted) == _concepts(field.partition(" ")[2]):
        shortened = field.partition(" ")[2]
        return len(re.findall(_word(re.escape(shortened)), _prose(text))) != 1
    match = re.search(_word(re.escape(field)), wanted)
    if not match and " " in field:
        return True
    if compound:
        return False  # The complete declaration is checked in rank().
    if match and _concepts(wanted[:match.start()]):
        return True  # "Previous tax code" cannot silently reduce to "tax code".
    # Allow a declared meaning for an opaque label, but never infer one
    # from a tool title or ignore another explicit field in the record.
    requested = _concepts(wanted)
    missing = requested - _concepts(field)
    if not missing:
        return False
    evidence = _prose(text)
    # A shortened declaration may stand for the output. A different
    # qualifier before that name identifies a sibling, not an update.
    subject = "the|its" if not owner else rf"(?:the\s+)?{owner}|the|its"
    boundary = _field_boundary(subject)
    # Retain the order and all qualifiers of a requested name, even
    # when none of them occur in the method's literal opening.
    phrase = " ".join(term.casefold() for _, term in _key_parts(wanted) if term in requested)
    separator = r"(?:\s+(?:is|was|are|were)\b|\s*[:=])"
    if phrase and re.search(_word(re.escape(phrase)) + separator, evidence):
        return True
    if any(re.search(boundary + re.escape(word.casefold()) + separator, evidence)
           for word in missing):
        return True
    return declared is not None and not requested <= _concepts(_subject(declared))


def _ambiguous_field(field, text, subject):
    """Compare references, keeping distinct qualified fields apart."""
    # Authors may switch between words and punctuation in a correction.
    # Compare the label independently of how the value is introduced.
    separator = r"(?:\s+(?:is|was|are|were)\b|\s*[:=])\s*"
    field, text = (re.sub(separator, " = ", _prose(s)) for s in (field, text))
    ends = {m.end() for m in re.finditer(r"(?<![\w.-])" + re.escape(field), text)}
    # A correction can drop a subject ("booking status is" becomes
    # "its status is"). Count the same reference just once. "The shipping
    # code is" does not supply a second occurrence of "the tax code is".
    while len(field.split()) > 2:
        qualifier, _, field = field.partition(" ")
        # The record's name can replace itself in a correction, not an
        # unrelated qualifier such as "payment" in "payment status".
        aliases = subject if re.fullmatch(subject, qualifier, re.I) else "the|its"
        boundary = _field_boundary(aliases)
        ends.update(m.end() for m in re.finditer(boundary + re.escape(field), text, re.I))
    return len(ends) != 1


def ambiguous_input(reader, text, goal="", *, declared=None):
    """A literal search will use its first occurrence, even inside a different key."""
    if not reader or not isinstance(text, str):
        return False
    # A missing closer must never let a reader borrow the end of a
    # neighbouring field. Check the selected input before dispatch.
    keys = set(_reader_keys(reader))
    if keys:
        for label in re.finditer(_LABEL, text):
            if label[1] not in keys or not (close := agent_synthesis._close(label[0])):
                continue
            end = text.find(close, label.end())
            if end < 0:
                return True
            value = text[label.end():end]
            # A second opener would take the first closer. Quoted
            # siblings may instead lend us their opening quote.
            opening = label[0].rstrip()[-1]
            if (not value.strip() or opening in value
                    or any(agent_synthesis._close(m[0]) for m in re.finditer(_LABEL, value + close))
                    or opening == close and re.match(r"[^" + close + r"\r\n]+" + close + r"\s*[:=]", text[end+1:])):
                return True
    for size, tag in reader.get("openings", ()):
        first = agent_synthesis.opening_offset(text, size, tag)
        if first is None:
            return True
        # The entire opening must match the program. To detect a correction
        # elsewhere, separate its field from shared punctuation, a clipped
        # header or a determiner the examples happened to have in common.
        head = _HEADER.match(text)
        owner = _record_subject(head, goal)
        subject = r"the|its"
        if owner:
            subject = rf"(?:the\s+)?{owner}|{subject}"
        phrase = re.split(r"[:;!?\n](?=\W*\w)", text[first:first+size])[-1]
        phrase = re.sub(r"^\W*(?:(?:the|its)\s+(?=\w))?", "", phrase, flags=re.I)
        # Training across different subjects can leave an opening
        # beginning with just the possessive suffix. Its owner still
        # qualifies the field and must match the selected record.
        end = first + size
        if text[:end - len(phrase)].endswith(("'", "’")):
            phrase = re.sub(r"^s\s+(?=\w)", "", phrase, flags=re.I)
        # A complete owner in the selector is still a qualifier. Compare
        # it to the record instead of trusting the examples' subject.
        field = re.sub(r"^.*?['’]s\s+(?=\w)", "", phrase, flags=re.I)
        if (head or goal) and _different_field(phrase, goal, owner, text, declared, reader.get("partial")):
            return True
        first = end - len(field if head else phrase)
        if first and re.match(r"[\w.-]", text[first - 1]):
            return True
        # A qualifier in the same phrase can change the meaning. Allow
        # the record's own subject, including its possessive form.
        prefix = text[:first]
        if re.search(r"\w\s+\Z", prefix):
            qualifier = prefix[head.end():] if head else prefix
            qualifier = re.split(r"(?<=[.!?;,])\s+", qualifier)[-1]
            if not re.fullmatch(subject, _prose(qualifier.strip()), re.I):
                return True
        if _ambiguous_field(phrase, text, subject):
            return True
    return False


def _shared_collision(card, goal, record):
    """A shared reader may use a literal slice. Its private examples cannot prove a separator here."""
    if not isinstance(record, str) or card["contract"] != dict(input="string", output="string"):
        return False
    if reader := card.get("reader"):
        fields = _reader_keys(reader)
        # A brief can still offer a choice of lines. The selected line
        # is checked again before execution and before delivery.
        if all(ambiguous_input(reader, line, goal, declared=card["purpose"])
               for line in record.splitlines()):
            return True
        keys = set(re.findall(_LABEL, record))
        if keys and not keys.issuperset(fields):
            return True
        # A literal-only executable cannot skip an earlier qualified field.
        return not reader["bounded"] and any(_embedded(record, m) for field in fields
                                             for m in re.findall(re.escape(field) + _OPENER, record))
    if "operation" not in card:
        return False
    # A field mentioned in the question alone does not turn a document tool into a reader.
    name, purpose = card["name"], _subject(card["purpose"])
    _, keys = _record_keys(record, _concepts(name) | _concepts(purpose))
    for description in (_subject(goal), name, purpose):
        named = _named_keys(description, keys)
        if named is None:
            return True
        if named:
            break
    else:
        return False
    # Check the first literal match for each possible opening delimiter.
    # The parser may include padding after the delimiter or stop just before it.
    for key in set(re.findall(_LABEL, record)):
        if key not in named:
            continue
        for marker in set(re.findall(re.escape(key) + _OPENER, record, re.I)):
            if _embedded(record, marker) or _embedded(record, marker.rstrip("\"' \t\n\r")):
                return True
    return False


def _field_score(card, goal, wanted, label, explicit, evidence):
    """Never establish *what to return* from words in the argument."""
    name, purpose = card["name"].casefold(), card["purpose"].casefold()
    subject = _subject(purpose)
    declared = _concepts(subject)
    fields = _concepts(name) | declared | label
    # If the requested key is present in this record, a parser demonstrated
    # on a different key is unsafe to select, even with a promising name.
    if label and not explicit <= label:
        return None
    # Returning several fields together is a different operation from
    # extracting one of them, even when both accept the same input.
    if _COMPOUND.search(subject) and not declared <= wanted:
        return None
    # A target may also be an address, date or version. Require a hardware
    # description before treating a target as a machine architecture.
    if "target" in fields and fields & {"hardware", "processor"} and (not label or "target" in label):
        fields.update(("architecture", "processor"))
        declared.add("architecture")
    # Context in a title cannot overrule an example and a matching declaration.
    if label & declared and not wanted & (label | declared):
        return None
    if not wanted or not wanted <= fields:
        return None
    # A learned method's purpose can include a format tag after its objective.
    # Use format hints only among methods for the same requested output.
    hints = purpose.removeprefix(goal) if purpose.startswith(goal) else purpose.partition(" from ")[2]
    return (len(label & wanted), len(declared & wanted), bool(_terms(hints) & evidence))


def ranked(db, actor, row, value, agent=None):
    """Filter by type before ranking. A matching format in the input can separate similar tools."""
    learning = row["phase"] == "learn"
    local = agent_tools.discover(db, actor, row["objective"] if learning else "")
    cards = [card for card in local if card["author"] == actor]
    try:
        shared, _ = _shared(db, agent, row, value)
    except WorkspaceOffline:
        # A usable personal method needs no Studio. An unavailable catalogue
        # cannot establish that there is no method for an assignment.
        if local := rank(cards, row, value, db=db):
            return local
        raise
    return rank(cards + shared, row, value, db=db)


def _compatible(cards, row, value, kind):
    for card in cards:
        if row["tool"] not in ("", "auto", card["name"], card["id"]):
            continue
        if kind and card["contract"]["output"] != kind:
            continue
        if row["phase"] == "learn" and card["contract"] != dict(input="string", output="string"):
            continue
        try:
            agent_wasm.encode(value if value is not None else "", card["contract"]["input"])
        except ValueError:
            continue
        yield card


def _reader(card, labels=()):
    """Only demonstrated record readers receive a selected part of a document."""
    return bool(card.get("reader") or labels)


def rank(cards, row, value=None, *, db=None):
    """Use the same compatibility, relevance and tie rules when volunteering and running."""
    learning = row["phase"] == "learn"
    goal = row["objective"].strip().casefold()
    objective = _terms(goal)
    source = row["brief"] if value is None else value
    selected = source if learning else record_input(goal, source)
    scoped = selected != source
    if selected is not None:
        # Format hints and key collisions must concern this record alone.
        source = selected
    evidence = _terms(source) - objective if isinstance(source, str) else set()
    cast = _OUTPUT_TYPE.search(goal)
    requested = bool("?" in goal or _REQUEST.search(goal) or cast)
    automatic = not learning and (row["tool"] == "auto" or (not row["tool"] and requested))
    kind = ""
    if automatic and cast:
        kind = {"text": "string", "list of strings": "strings"}.get(cast[1], cast[1])
    cards = list(_compatible(cards, row, value, kind))
    if automatic:
        if requested and re.search(r"\b(?:not|never|except|instead|without)\b|n['’]t\b", goal):
            return []
        subject = _subject(_OUTPUT_TYPE.sub("", goal))
        wanted = _concepts(subject)
        explicit, keys = _record_keys(source, wanted)
        named = _named_keys(subject, keys)
        if named is None:
            return []
        # A literal title is also a catalogue search. Preserve other related
        # suggestions in the structured menu, after the exact title.
        catalogue = not requested and any(c["name"].strip().casefold() == goal for c in cards)
    records = source.splitlines() if value is None else (source,)
    matches = []
    for card in cards:
        name = card["name"].strip().casefold()
        labels = _labels(db, card, records) if not learning else []
        if labels is None or _shared_collision(card, goal, selected):
            continue
        if scoped and _reader(card, labels):
            card = dict(card, select_record=True)
        if automatic:
            if card.get("manual_only"):
                continue
            # A word shared by two distinct record keys cannot substitute
            # for the requested field, even if its parser has been retired.
            partial = card.get("reader", {}).get("partial")
            if not catalogue and (partial or (len(labels) > 1 and not named)):
                # Inferring one field cannot establish a compound request.
                # Opaque source keys may have a matching declared output.
                declared = _subject(card["purpose"])
                if not (_COMPOUND.search(subject) and _COMPOUND.search(declared)
                        and wanted == _concepts(declared)):
                    continue
            if named and labels:
                if named != set(labels):
                    continue
            elif named:
                supplied = _named_keys(_subject(card["purpose"]), keys)
                if supplied == set():
                    supplied = _named_keys(name, keys)
                if supplied is None or (supplied and not named <= supplied):
                    continue
            title = not requested and not _COMPOUND.search(goal) and re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", goal)
            if catalogue or title:
                overlap = len(_concepts(name) & wanted)
                if not overlap and name != goal:
                    continue
                score = (name == goal, overlap, 0, 0)
            else:
                field = _field_score(card, goal, wanted, _concepts(" ".join(labels)), explicit, evidence)
                if field is None and name != goal:
                    continue
                score = (name == goal, *(field or (0, 0, 0)))
        else:
            terms = _terms(card["name"] + " " + card["purpose"])
            score = (name == goal, len(terms & objective), len(terms & evidence))
            if row["tool"] == "auto" and not any(score):
                continue
        # Prefer an equally relevant local implementation, including the
        # personal copy of a version this agent has contributed to Studio.
        matches.append(((*score, "operation" not in card), card))
    return sorted(matches, key=lambda item: item[0], reverse=True)


def pin(card):
    fields = ("id", "version", "digest", "name")
    fields += tuple(k for k in ("reader", "manual_only") if k in card)
    if "operation" in card:
        fields += ("shared", "kind", "actor", "operation", "revision")
    return {key: card[key] for key in fields}


def current(db, agent, row, selected):
    """Recheck the pinned provider and its record scope in one catalogue read."""
    value = json.loads(row["arguments"])
    methods, connection = _shared(db, agent, row, value, pinned=True)
    for card in methods:
        if pin(card) == selected:
            source = row["brief"] if value is None else value
            goal = row["objective"].casefold()
            record = record_input(goal, source)
            if not _shared_collision(card, goal, record):
                return connection, record != source and _reader(card)
