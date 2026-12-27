"""Scoped, read-only observations for a signed private owner reply."""
from . import org_personal
from . import org_peer_dialogue as dialogue, org_peer_resources, org_project_sources, org_review_links
from . import org_store as store, org_worklog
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


def history(db, now, actor, lookup, *, exclude=0, intent=None, vector=None, checking=False, clock=None):
    """Read a signed participant's actual conversations, never a global oversight search."""
    from . import agent_history, org_agent_history, org_agent_library
    args = agent_history.filters(lookup)
    general = args["query"] and not agent_history.focused(args)

    def references():
        if not checking and not intent:
            raise store.Conflict("Sign the shared reference request.")
        return org_agent_library.history(db, now, actor, args["query"], limit=min(6, args["limit"]),
                                         vector=vector, intent=intent, checking=checking)

    library = None
    if db.scoped:
        # Shared signed history can rank public references while independent
        # chat is published. Keep that reference view stable until commit;
        # take the event frontier only when we need participant history.
        if general:
            db.lock_scope("board-publication", shared=True)
            library = references()
        db.lock_event_audience(actor, shared=True)
        # The event view is acquired after the public-reference read. Use
        # its actual server clock, not the older admission timestamp; the
        # independently pinned library receipt keeps its original time.
        if clock is not None and not exclude:
            now=clock()
    # A standalone signed participant search can retrieve the same deliberate
    # communications as event replay. Scoped answer context retains its
    # narrower evidence filters; a read receipt never widens its audience.
    speakers = args.get("speakers")
    if speakers:
        # Explicit archive labels are not member IDs or a broader chat search.
        org_agent_history._placement(db, now, actor)
        page = dict(items=[], before=0)
    else:
        page = org_agent_history.page(db, now, actor, exclude=exclude, wire=not exclude, **args)
    if speakers or not agent_history.focused(args):
        speech = org_agent_history.speech(db, now, actor, args["query"], limit=min(3, args["limit"]),
                                         speakers=speakers)
        if speech:
            page["speech"] = speech
    if general:
        page.update(library if library is not None else references())
    if exclude:
        page["question_at"] = db.execute("SELECT created_at FROM org_events WHERE id=%s", (exclude,)).fetchone()[0]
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
    if data["recall_check"] != check:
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
    if action == "worklog" and (set(lookup)<={"action","member","before"}
            or "item" in lookup and set(lookup)<={"action","item","before","linked_before","outputs_before"}):
        view = org_worklog.View(db, now, actor, scope=scope)
        page = view.read({k:v for k,v in lookup.items() if k!="action"})
    elif action == "conversations" and (set(lookup) == {"action","query"}
            or set(lookup) == {"action","thread"} and lookup["thread"]):
        page = dialogue.read(db, actor, now, lookup, scope=scope)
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


def install(db):
    """Install exact signed shared source-reference links."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_references(
        report BIGINT REFERENCES org_events(id) ON DELETE CASCADE,
        message BIGINT NOT NULL, PRIMARY KEY(report,message))""")


def _references(db, sent, lines):
    """Persist exact quoted provenance, never infer a claim from words."""
    sources={line["id"] for line in lines if line.get("quoted")}
    if not sources:
        return
    sources.update(r[0] for r in db.execute("""SELECT message FROM org_chat_answers
        WHERE report IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))
        UNION ALL SELECT message FROM org_arrival_references
        WHERE report IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))""", dict(ids=store.compact(sorted(sources)))))
    if len(sources)>48:
        org_personal.isolate(db,sent,{})
        return
    db.executemany("INSERT INTO org_arrival_references VALUES(%s,%s)",
                   ((sent,source) for source in sorted(sources)))


def isolate(db, who, msg, lookup, page, sent, *, prior=(), now=None):
    """Apply the same private-history exclusions and evidence holds as hosted reads."""
    earlier = [row for item in prior for row in item.get("earlier", ())]
    # Actual opened context, not guessed semantic dependence: an answer
    # can stay in private chat but cannot automatically cross its audience.
    from . import org_meet_chat
    org_meet_chat.restrict_reply(db,sent,{i["id"] for i in (*prior,*earlier)})
    speech = (not lookup and len(prior)==1 and prior[0]["id"]==msg["id"]
              and prior[0].get("speech"))
    if earlier:
        # Ordinary follow-ups stay in this DM, but the underlying evidence
        # must still be able to withdraw a dependent answer.
        jobs = {job for _, job, _ in org_review_links.links(db, {r["id"] for r in earlier})}
        org_review_links.bind(db, sent, jobs)
        if not lookup and (speech or not _separate(msg, prior)):
            _references(db, sent, earlier)
            if not speech:
                return
    if speech:
        # Keep the report isolated in ordinary history. Only the live
        # participant whose own speech was used can receive it as context.
        from . import org_meet_chat
        org_meet_chat.spoken_reply(db, sent, prior[0])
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
    from . import org_chat_sources
    hide_question = lookup and lookup.get("action") != "apps" and not org_chat_sources.amendment(db,msg["id"])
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
        WHERE part='body' AND entry IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""", (store.compact(entries),)))
    org_review_links.bind(db, sent, jobs)
