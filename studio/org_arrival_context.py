"""Scoped, read-only observations for a signed private owner reply."""
from . import org_personal
from . import org_peer_dialogue as dialogue, org_peer_resources, org_project_sources, org_review_links
from . import org_store as store, org_worklog
from .client_dialogue import safe_answer
from .agent_store import digest, encode


def _fit(page):
    """Leave room for the question and instructions. Never clip a message or a number."""
    page.pop("now", None)
    # Details can include several independent timelines. Keep newest complete
    # records and indicate any omission, even for long multilingual messages.
    parts = ((page.get("links", {}), "items"), (page, "outputs"), (page, "events"), (page, "items"))
    while len(encode(page).encode()) > 54000:
        available = [(s, f) for s, f in parts if len(s.get(f, ())) > 1]
        if not available:
            raise store.Conflict("Choose a smaller task or discussion.")
        section, field = max(available, key=lambda p: len(encode(p[0][p[1]]).encode()))
        rows = section[field]
        del rows[len(rows)//2:]
        last = rows[-1]
        section["outputs_before" if field == "outputs" else "before"] = (
            f'{last["updated"]}:{last["key"]}' if "key" in last else last["id"])
        page["truncated"] = True
    return page


def history(db, now, actor, lookup, *, exclude=0, intent=None, vector=None, checking=False):
    """Read a signed participant's actual conversations, never a global oversight search."""
    from . import agent_history, org_agent_history, org_agent_library
    args = agent_history.filters(lookup)
    page = org_agent_history.page(db, now, actor, exclude=exclude, **args)
    if not agent_history.focused(args):
        speech = org_agent_history.speech(db, now, actor, args["query"], limit=min(3, args["limit"]))
        if speech:
            page["speech"] = speech
    if args["query"] and not agent_history.focused(args):
        if not checking and not intent:
            raise store.Conflict("Sign the shared reference request.")
        library = org_agent_library.page(db, now, actor, args["query"], limit=min(6, args["limit"]),
                                         vector=vector)
        page.update(library=library, binding=org_agent_library.binding(db, now, actor))
        if not checking:
            org_agent_library.record(db, now, actor, intent, library, purpose=agent_history.PURPOSE)
    if exclude:
        page["question_at"] = db.execute("SELECT created_at FROM org_events WHERE id=?", (exclude,)).fetchone()[0]
    return _fit(page)


def _private_scope(db, now, who, applicant, msg):
    """The signed seat and owner message supply all authority, never the selector."""
    actor = who["id"]
    context = dict(you={"id":actor}, messages=[msg])
    scope = org_peer_resources._scope(db, now, actor)
    if (applicant["sponsor"] or not scope or not scope.direction
            or msg["sender"] != "owner" or msg["kind"] != "message"
            or dialogue._scope(db, who, context, now, applicant=applicant) != "owner"):
        raise store.Conflict("Choose a current private owner question.")
    return scope


def recall(db, now, who, applicant, msg, ids, *, media=None):
    """Resolve signed Studio references without receiving the worker's private notes."""
    from . import org_agent_history
    _private_scope(db, now, who, applicant, msg)
    items = org_agent_history.anchors(db, now, who["id"], msg["id"], ids)
    if media:
        media.bind(db, applicant, items, history=True)
        if len(encode(items).encode()) > 54000:
            raise store.Conflict("Choose fewer messages for this recall.")
    return dict(items=items, check=digest([msg["source"], ids, items]))


def check_recall(db, now, who, applicant, msg, data, body, *, media=None):
    """Recheck all context, including ordinary lines from this same private DM."""
    from . import agent_history

    def read(group):
        view = recall(db, now, who, applicant, msg, group, media=media)
        return view["items"], view["check"]

    items, check = agent_history.reopen(data["recall"], read)
    prior = [item for item in items
             if item["id"] != msg["id"] or item.get("speech") or item.get("earlier")]
    if (data["recall_check"] != check
            or _separate(msg, prior) and not safe_answer(msg, body, history=True)):
        raise store.Conflict("Review the current evidence before answering privately.")
    return prior


def _separate(msg, prior):
    # A separate lookup or spoken passage can require isolation. An ordinary
    # typed follow-up has the same audience and reply rules as the first DM.
    return any(i["id"] != msg["id"] or i.get("speech") for i in prior)


def read(db, now, who, applicant, msg, lookup, *, intent=None, vector=None, checking=False):
    actor = who["id"]
    scope = _private_scope(db, now, who, applicant, msg)
    action = lookup.get("action") if isinstance(lookup, dict) else None
    if action == "worklog" and set(lookup) in ({"action"}, {"action","item"}):
        view = org_worklog.View(db, now, actor, scope=scope)
        page = view.read({"item":lookup["item"]} if "item" in lookup else {})
    elif action == "conversations" and (set(lookup) == {"action","query"}
            or set(lookup) == {"action","thread"} and lookup["thread"]):
        page = dialogue.read(db, actor, now, lookup)
    elif action == "resources" and set(lookup)=={"action"}:
        # Bind the original question, placement and goal. Each resource adapter
        # checks its own revision and permission again at the point of use.
        page = dict(direction=scope.direction, member=actor, role=who["role"],
                    name=who["name"], grant=scope.grant)
    elif action == "history":
        page = history(db, now, actor, lookup, exclude=msg["id"], intent=intent, vector=vector, checking=checking)
    else:
        raise ValueError("Choose one task or conversation lookup.")
    page = _fit(page)
    return dict(page=page, check=digest([msg["source"], lookup, page]))


def _technical_echo(db, question, answer, lines):
    """A repeated answer may refer to a short, explicitly named technical fact."""
    label = dialogue.technical_topic(question)
    if not label:
        return set()
    value = dialogue._key(answer)
    reports = [r["id"] for r in lines if r["sender"] != "owner" and dialogue._key(r["text"]) == value]
    if not reports:
        return set()
    # Accept just the bare subject, a single predicate and the exact answer.
    # Preserve qualifiers such as team names by declining the shortcut if
    # any other words are present. No guessed synonyms or number matching.
    name, words = dialogue._key(label).split(), value.removesuffix(".").split()
    facts = set()
    for row in lines:
        if row["sender"] == "owner":
            claim = dialogue._key(row["text"]).removesuffix(".").split()
            if claim[:len(name)] == name and claim[len(name)+1:] == words:
                facts.add(row["id"])
    if len(facts) != 1:
        return set()
    # The same visible reply must actually have answered that owner message.
    return {r[0] for r in db.execute("""SELECT report FROM org_chat_answers
        WHERE message=? AND report IN (SELECT value FROM json_each(?))""", (facts.pop(), store.compact(reports)))}


def _references(db, msg, sent, lines):
    """Keep direct provenance, not copies of private conversation.

    A quoted exchange takes priority over intervening unrelated subjects.
    For unquoted follow-ups use the conversation's topic keys, or the last
    exchange for a short question with no subject of its own.
    """
    from . import org_continuity as history
    sources = {line["id"] for line in lines if line.get("quoted") or line.get("corrects_quote")}
    question = history._topic(msg["body"])
    if not sources and not question:
        sources = {lines[-1]["id"]}
    elif not sources:
        answer = db.execute("SELECT body FROM org_events WHERE id=?", (sent,)).fetchone()[0]
        sources.update(_technical_echo(db, msg["body"], answer, lines))
        supplied = history._topic(answer) - question
        terms = question | supplied
        for line in lines:
            # A repeated stock reply is not evidence of a link between two
            # unrelated tasks. For topic matching use only owner statements
            # and require the complete subject, including qualifiers.
            if line["sender"] != "owner":
                continue
            subject = (history._topic(line.get("topic", "")) or history._field(line["text"])
                       or history._topic(line["text"]))
            if subject and subject <= terms and subject & question:
                sources.add(line["id"])
                continue
            # A message may contain a fact followed by a question or format
            # instructions. Attribute a reused fact to that exact owner ID
            # when the new question names its subject and the answer supplies
            # the rest. A shared number or reply alone does not identify it.
            for sentence in history._sentences(line["text"]):
                claim = history._topic(sentence)
                if (claim <= terms and claim & supplied and history._anchors(sentence) & question
                        and not history._tentative(sentence)):
                    sources.add(line["id"])
                    break
    if not sources:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_references(
        report INTEGER REFERENCES org_events(id) ON DELETE CASCADE,
        message INTEGER NOT NULL, PRIMARY KEY(report,message)) WITHOUT ROWID""")
    # Flatten prior source IDs at delivery, never expand a chain of replies
    # at read time. A later correction also retires a repeated quotation.
    sources.update(r[0] for r in db.execute("""SELECT message FROM org_chat_answers
        WHERE report IN (SELECT value FROM json_each(:ids))
        UNION ALL SELECT message FROM org_arrival_references
        WHERE report IN (SELECT value FROM json_each(:ids))""", dict(ids=store.compact(sorted(sources)))))
    if len(sources) > history._LIMIT:
        # Keep the reply in the owner's chat, rather than passing an
        # unbounded chain or dropping evidence from a future model read.
        org_personal.isolate(db, sent, {})
        return
    db.executemany("INSERT INTO org_arrival_references VALUES(?,?)",
                   ((sent, source) for source in sorted(sources)))


def _owner_correction(db, now, actor, msg):
    """A subsequent lookup must not undo a visible correction in the same DM."""
    from . import org_agent_history, org_continuity
    if (now is None or msg.get("sender") != "owner" or msg.get("kind") != "message"
            or not dialogue.reference_safe(msg["body"])):
        return False
    try:
        placed = org_agent_history._placement(db, now, actor)
    except store.Conflict:
        return False
    rows, _ = org_continuity.participant_dm(db, actor, now, msg["id"], placed)
    return bool(rows and rows[0]["ref"] == f'dm:{msg["id"]}'
                and rows[0].get("replaces", "").startswith("dm:"))


def isolate(db, who, msg, lookup, page, sent, *, prior=(), now=None):
    """Apply the same private-history exclusions and evidence holds as hosted reads."""
    earlier = [row for item in prior for row in item.get("earlier", ())]
    speech = (not lookup and len(prior)==1 and prior[0]["id"]==msg["id"]
              and prior[0].get("speech"))
    if earlier:
        # Ordinary follow-ups stay in this DM, but the underlying evidence
        # must still be able to withdraw a dependent answer.
        jobs = {job for _, job, _ in org_review_links.links(db, {r["id"] for r in earlier})}
        org_review_links.bind(db, sent, jobs)
        if not lookup and (speech or not _separate(msg, prior)):
            _references(db, msg, sent, earlier)
            if not speech:
                return
    if speech:
        # Keep the report isolated in ordinary history. Only the live
        # participant whose own speech was used can receive it as context.
        from . import org_meet_chat
        org_meet_chat.spoken_reply(db, sent, prior[0])
    elif prior and not lookup:
        from . import org_voice_followup
        org_voice_followup.recalled(db, who, msg, sent, prior)
    context = dict(you={"id":who["id"]}, messages=[msg])
    conversations = page.get("links", {"items":[]}) if lookup.get("action") == "worklog" else page
    if lookup.get("action") == "resources":
        # A resource view contains seat and grant metadata, no conversation rows.
        conversations = {"items":[]}
        if not _separate(msg, prior):
            from . import org_voice_followup
            org_voice_followup.answered(db, msg, sent, page["grant"])
    if prior:
        conversations = dict(items=[*conversations.get("items", ()), *prior])
    # A recalled lesson or explicit read can refer to a private attachment
    # even when the new question has no file. Retain that boundary for quotes.
    from . import org_arrival_media
    if org_arrival_media._marked(db, [r["id"] for r in conversations.get("items", ())]):
        org_arrival_media.mark(db, sent)
    # Keep ordinary recall and already-established owner corrections intact.
    # The lookup answer itself is always isolated, even on an empty result.
    hide_question = lookup and lookup.get("action") != "apps" and not _owner_correction(db, now, who["id"], msg)
    dialogue.View(who, context, "owner", lookup, conversations).isolate(db, sent, context if hide_question else {})
    if lookup.get("action") != "worklog" or not org_project_sources._installed(db):
        return
    # Project headings, creation text and individual updates have independent
    # sources. A list view sees headings only.
    cards = [page["card"]] if "card" in page else page["items"]
    projects = [dict(id=int(c["key"].removeprefix("project:")), title=c["title"], body=page.get("summary"))
                for c in cards if c["key"].startswith("project:")]
    if not projects:
        return
    watch = set()
    org_project_sources.visible(db, projects, watch)
    jobs = {job for _, _, job in watch}
    entries = [e["id"] for e in page.get("events", ())]
    jobs.update(r[0] for r in db.execute("""SELECT job FROM org_project_sources
        WHERE part='body' AND entry IN (SELECT value FROM json_each(?))""", (store.compact(entries),)))
    org_review_links.bind(db, sent, jobs)
