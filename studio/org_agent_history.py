"""Private, read-only Studio history for the authenticated independent member."""
from functools import lru_cache
from itertools import islice

from . import agent_history, org_chat, org_chat_cleanup, org_continuity, org_dialogue, org_group_sources
from . import org_peer_access, org_peer_dialogue as dialogue, org_people, org_primary, org_review_links
from . import org_store as store, org_task_threads
from .agent_store import digest, encode


def _placement(db, now, actor):
    if org_peer_access.installed(db, "org_arrivals"):
        row = db.execute("""SELECT placed FROM org_arrivals WHERE member=? AND sponsor=''
            AND state='placed' ORDER BY id DESC LIMIT 1""", (actor,)).fetchone()
        if row:
            # Scope checks the active seat, blind reading and effective sharing
            # switch, including legacy workspaces where this still follows Start.
            org_peer_access.Scope(db, now, actor)
            approval = org_primary._approval(db)
            if approval:
                epoch = approval["epoch"]
                pref = org_primary._saved(db, epoch, actor, org_primary.scored(db, epoch, actor, now))
                if pref and pref["context"] == "current":
                    raise store.Conflict("This turn uses only current messages.")
            return row["placed"]
    raise store.Conflict("A current independent placement is required.")


def _resolve(selector, labels):
    if selector in labels:
        return selector
    name = dialogue._key(selector)
    matches = [key for key, label in labels.items() if dialogue._key(label) == name]
    return matches[0] if len(matches) == 1 else None


def _room(db, actor, group):
    closed = org_chat_cleanup.rooms(db)
    rooms = {row["id"]: dict(row) for row in db.execute("""SELECT g.id,g.title FROM org_chat_groups g
        JOIN org_chat_members c ON c.group_id=g.id WHERE c.member_id=?""", (actor,))
        if row["id"] not in closed}
    org_group_sources.mask(db, rooms)
    return _resolve(group, {str(k): r["title"] for k, r in rooms.items() if dialogue.reference_safe(r["title"])})


def _matches(terms, *fields):
    text = dialogue._key(" ".join(v for v in fields if v))
    return all(term in text for term in terms)


def source_filter(db):
    """Apply the same exclusions when following a quoted owner instruction."""
    extra = """ AND NOT EXISTS (SELECT 1 FROM org_chat_answers a JOIN org_events r ON r.id=a.report
                  WHERE a.message=e.id AND r.kind IN ('personal_account','private_note'))"""
    if org_peer_access.installed(db, "org_portable_relay"):
        extra += " AND e.id NOT IN (SELECT event FROM org_portable_relay)"
    return extra


def _candidates(db, params):
    # Narrow the search before resolving exact messages. Never search the
    # coordinator's oversight index or use a model-supplied conversation key.
    scope = "l.thread=:thread" if params["thread"] else """(l.thread=:direct OR
        (l.thread LIKE 'pair:%' AND :actor IN (e.member_id,e.peer_id)) OR
        l.thread IN (SELECT 'group:'||group_id FROM org_chat_members WHERE member_id=:actor))"""
    scope += org_chat.replay_filter(db) + source_filter(db)
    if params.get("ambient") and org_peer_access.installed(db, "org_private_media"):
        scope += " AND e.id NOT IN (SELECT event FROM org_private_media)"
    if "ids" in params:
        scope += " AND e.id IN (SELECT value FROM json_each(:ids))"
    forward = "after" in params
    if forward:
        scope += " AND e.id>:after"
    if params.get("recent"):
        scope += """ AND ((e.member_id='owner' AND e.kind='message') OR
            (e.member_id=:actor AND EXISTS (SELECT 1 FROM org_chat_answers WHERE report=e.id)))"""
    return db.execute(f"""SELECT e.id,e.member_id,e.peer_id,e.kind,e.reply_to,l.thread,
                CASE WHEN :search AND l.thread=:direct AND (e.member_id=:actor OR
                     (e.member_id='owner' AND e.peer_id=:actor AND e.reply_to IS NULL)) THEN e.body END AS hint,
                CASE WHEN e.kind='group' AND EXISTS (SELECT 1 FROM org_chat_groups g
                     WHERE l.thread='group:'||g.id AND g.title=e.title) THEN '' ELSE e.title END AS subject,
                NULL AS group_id, EXISTS(SELECT 1 FROM org_chat_answers WHERE report=e.id) AS answered
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE {scope} AND e.id<:before AND e.id!=:exclude AND e.created_at BETWEEN :placed AND :now
          AND NOT l.inferred AND e.work_id IS NULL AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND (:direction='both' OR (:direction='sent')=(e.member_id=:actor))
          AND (:author='' OR e.member_id=:author)
        ORDER BY l.event_id {"ASC" if forward else "DESC"}""", params)


def _resolver(db, now, actor, placed):
    # Corrections and inherited subjects must agree even on sent-only pages
    # where an original owner message is visible only as an answer's source.
    @lru_cache(maxsize=64)
    def owner_dm(event):
        return org_continuity.participant_dm(db, actor, now, event, placed)
    return owner_dm


def _corrected_exchanges(db, now, params, visible):
    """A lesson saved with an owner question also depends on its signed answer.

    Old notebooks have only the question ID. Resolve its exact delivery in
    this placement, even for an isolated answer whose body must stay private.
    A linked correction retires the exchange, even in a legacy notebook.
    """
    from . import org_dialogue_index
    questions = [key for key, row in visible.items()
                 if row["thread"] == params["direct"] and row["member_id"] == "owner"]
    if not questions or not org_peer_access.installed(db, "org_arrival_mail"):
        return set()
    args = dict(params, now=now, questions=store.compact(questions))
    # A later amendment can quote the original answer again. Reconstruct
    # that single target even when the first question is off this page.
    replies = db.execute("""WITH requested AS (SELECT value FROM json_each(:questions)),
        targets(value) AS (
            SELECT value FROM requested UNION
            SELECT r.reply_to FROM requested q CROSS JOIN org_events e ON e.id=q.value
            JOIN org_events r ON r.id=e.reply_to WHERE r.member_id=:actor AND r.kind='progress'
        )
        SELECT a.message,r.id,r.created_at FROM org_arrivals p
        CROSS JOIN targets q
        CROSS JOIN org_arrival_mail m ON m.applicant=p.id AND m.operation='reply:'||q.value
        JOIN org_chat_answers a ON a.report=m.event AND a.message=q.value
        JOIN org_events r ON r.id=a.report AND r.reply_to=a.message
        JOIN org_chat_log l ON l.event_id=r.id AND l.thread=:direct AND NOT l.inferred
        WHERE p.member=:actor AND p.sponsor='' AND p.state='placed' AND p.placed=:placed
          AND r.member_id=:actor AND r.kind='progress' AND r.peer_id IS NULL
          AND r.created_at BETWEEN :placed AND :now""", args)
    pairs, rows = {}, {}
    for message, report, at in replies:
        key = "dm", report
        pairs[key] = message
        # _relations needs only the target and its order for a member reply.
        rows[key] = org_continuity._Line(at, 2*report, 0, False, "", None, "progress", True)
    if not pairs:
        return set()
    actor = params["actor"]
    quotes = org_dialogue_index.Index(db, actor, participant=True).related(rows)
    if not quotes:
        return set()
    rows.update(org_continuity._read(db, actor, now, quotes, None, None, True,
                                     participant_since=params["placed"]))
    links = org_continuity._relations(rows)
    # Each superseded correction is itself the source of a possible lesson.
    changed = {pairs.get(key, key[1]) for key in links}
    # A later private lookup can isolate the correction itself. The index
    # links owner statements, not questions. If such a statement quotes this
    # exact report but can no longer be checked, withhold its lesson without
    # reading the isolated text or making either side replayable.
    hidden = [key for kind, key in quotes - rows.keys() if kind == "dm"]
    if hidden and org_peer_access.installed(db, "org_private_exchanges"):
        for amendment, report in db.execute("""SELECT e.id,e.reply_to FROM json_each(:hidden) h
            CROSS JOIN org_events e ON e.id=h.value
            JOIN org_private_exchanges x ON x.event=e.id
            WHERE e.member_id='owner' AND e.peer_id=:actor AND e.created_at BETWEEN :placed AND :now""",
            dict(args, hidden=store.compact(hidden))):
            if ("dm", report) in pairs:
                changed.add(pairs["dm", report])
                changed.update(k[1] for k in links.values()
                               if rows[k].parent == report and k[1] < amendment)
    return changed.intersection(questions)


def _items(db, now, params, names, terms, *, owner_dm=None):
    actor = params["actor"]
    owner_dm = owner_dm or _resolver(db, now, actor, params["placed"])
    rows = _candidates(db, params)
    if terms:
        # Skip expensive exact continuity lookups for obvious DM misses.
        # A quoted update can inherit an earlier topic, so always resolve it.
        rows = (r for r in rows if r["hint"] is None or _matches(
            terms, names.get(r["member_id"]), names[actor], r["subject"], r["hint"]))
    while batch := list(islice(rows, 4 if params.get("recent") else 20)):
        origins = {}
        ids = {r["id"] for r in batch}
        sources = """SELECT report,message FROM org_chat_answers
            WHERE report IN (SELECT value FROM json_each(:ids))"""
        if org_peer_access.installed(db, "org_arrival_references"):
            sources += """ UNION ALL SELECT report,message FROM org_arrival_references
                WHERE report IN (SELECT value FROM json_each(:ids))"""
        for report, source in db.execute(sources, dict(ids=store.compact(sorted(ids)))):
            origins.setdefault(report, set()).add(source)
            ids.add(source)
        # This is the read-only resolver used before linking a message.
        # A history lookup requires participation even for Aster. It checks
        # current group stay, isolation, inference, evidence and corrections.
        visible = org_task_threads._messages(db, now, actor, ids, history=owner_dm)
        names.update(org_people.names(db, {m["member_id"] for m in visible.values()} - names.keys()))
        for question in _corrected_exchanges(db, now, params, visible):
            del visible[question]
        # The owner may have corrected the member's answer directly. Include
        # source reports here too, so quoting an old answer cannot restore it.
        for key, msg in list(visible.items()):
            if (msg["thread"] == params["direct"] and msg["member_id"] == actor
                    and key in owner_dm(key)[1].replaced_events):
                del visible[key]
        for row in batch:
            key, sender = row["id"], row["member_id"]
            msg = visible.get(key)
            if not msg or sender not in names:
                continue
            thread = msg["thread"]
            if not thread.startswith("group:") and not org_dialogue._channel(row, actor):
                continue
            if thread.startswith("pair:") and row["peer_id"] not in names:
                continue
            # An old answer must not repeat a corrected or withdrawn owner input.
            if thread == params["direct"] and not origins.get(key, set()).issubset(visible):
                continue
            item = dict(id=key, at=msg["created_at"], thread=thread, sender=sender,
                        name=names[sender], title=msg["title"], text=msg["body"])
            if "after" in params:
                item["kind"] = row["kind"]
            if row["subject"]:
                item["subject"] = row["subject"]
            if thread == params["direct"] and sender == "owner" and row["reply_to"]:
                # A short correction can inherit a topic, never the obsolete value.
                display, stamp = owner_dm(key)
                sources = {s["id"] for s in stamp.events if s["id"] != key}
                topic = display[0].get("topic") if display else None
                if (topic and sources and params["exclude"] not in sources and not stamp.notes and dialogue.reference_safe(topic)
                        and not any(org_review_links.links(db, sources))):
                    item["topic"] = topic
            if not terms or _matches(terms, item["name"], item["title"], row["subject"],
                                     item.get("topic"), item["text"]):
                yield item


def _names(db):
    return {"owner": "Owner", **dict(db.execute("""SELECT id,name FROM org_members m WHERE active
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)"""))}


def _current_speech(db, now, actor, placed, row):
    """A spoken reply must not bring back a withdrawn or corrected owner statement."""
    if row["via"] != "Studio call":
        return True
    key = row["id"]
    if row["sender"] == "you":
        previous = db.execute("""SELECT p.note FROM org_spoken s JOIN org_spoken p ON p.call=s.call
            WHERE s.note=? AND p.speaker='user' AND (p.start_ms,p.note)<(s.start_ms,s.note)
            ORDER BY p.start_ms DESC,p.note DESC LIMIT 1""", (key,)).fetchone()
        if not previous:
            return True
        key = previous[0]
    ref = f"voice:{key}"
    display, _ = org_continuity._resolve(db, actor, now, "@dialogue:" + ref, None, None,
                                         True, True, participant_since=placed)
    return bool(display and display[0]["ref"] == ref)


def _adjacent_speech(db, row, candidates):
    """Pair a private owner line and its immediate answer, never across a hidden turn."""
    owner = row["sender"] == "owner"
    op, order = (">", "ASC") if owner else ("<", "DESC")
    # Determine adjacency before filtering by eligibility, using the same
    # transcript order as _current_speech and gap as the private call client.
    pair = db.execute(f"""SELECT p.note,p.start_ms-s.end_ms,s.start_ms-p.end_ms
        FROM org_spoken s JOIN org_spoken p ON p.call=s.call
        WHERE s.note=? AND (p.start_ms,p.note){op}(s.start_ms,s.note)
        ORDER BY p.start_ms {order},p.note {order} LIMIT 1""", (row["id"],)).fetchone()
    if pair and 0 <= pair[1 if owner else 2] <= 900:
        other = candidates.get(pair[0])
        if other and other["sender"] != row["sender"] and other["after_event"] == row["after_event"]:
            return other


def speech(db, now, actor, query, *, question=None, limit=3, live_refs=None):
    """Earlier speech, privately, after the participant history gate.

    Calls belong to the signing placement that opened them. A reused seat
    cannot inherit another person's calls, even if it has the same name.
    """
    from . import org_conversation, org_episodes, org_knowledge, org_voice_recall
    channel = org_conversation.reference_source(query)
    scope = org_episodes.scope(query)
    if (not org_peer_access.installed(db, "org_voice_call_grants")
            or channel == "Studio" or scope == "current"):
        return []
    placed = _placement(db, now, actor)
    rows = org_voice_recall.rows(db, actor, now, question=question)
    if not rows:
        return []
    # The indexed private dialogue can find a named subject beyond the
    # recent call window and a correction which didn't repeat the subject.
    topics = org_episodes._topics(query) - org_conversation._REFERENCE_FILLER
    matches, stamp = org_continuity._resolve(db, actor, now, query, None, None, True, True,
                                             participant_since=placed)
    matched = {int(r["ref"][6:]) for r in matches if r["ref"].startswith("voice:")}
    # The private dialogue index covers owner statements. The member's own
    # words and Meet use note search for IDs, never a raw note as evidence.
    ids = set(matched)
    if topics:
        sector = store.member(db, actor)["sector"]
        ids.update(r["id"] for r in org_knowledge.search(db, query, sector=sector, member_id=actor,
                                                         member_only=True, limit=12))
    older = ids - {r["id"] for r in rows}
    if older:
        rows += org_voice_recall._read(db, actor, now, older)
    # A voice follow-up already contains its original utterance. Returning
    # it again as prior evidence would isolate an ordinary direct answer.
    original = set()
    if question and org_peer_access.installed(db, "org_voice_followups"):
        original = {r[0] for r in db.execute(
            "SELECT note FROM org_voice_followups WHERE message=?", (question["id"],))}
    calls = {key:(start,end,via) for key,start,end,via in db.execute("""
        SELECT c.id,c.start,min(c.expires,coalesce(c.finished,c.expires)),c.channel FROM org_calls c
        JOIN org_voice_call_grants g ON g.call=c.id JOIN org_arrivals a ON a.id=g.applicant
        WHERE c.actor=? AND a.member=c.actor AND a.sponsor='' AND a.state='placed'
        AND c.start>=a.placed AND c.id IN (SELECT value FROM json_each(?))
        AND ((c.channel='Studio call' AND c.room='') OR (c.channel='Meet' AND c.room!=''))""",
        (actor, store.compact(sorted({r["room_id"] for r in rows}))))}
    # Reconstruct the call at the time of the question, including when
    # reopening it later. A hangup must not change a saved reference.
    live = None
    if question and not original and (scope != "studio" or channel == "Studio call"):
        live = max((key for key, (start,end,via) in calls.items()
                    if start <= question["at"] <= end and (scope != "previous" or via == "Meet")),
                   default=None)
    # Topic filtering for facts can omit a word the owner is asking about
    # literally. A named conversation can use exact terms as a fallback.
    direct = org_conversation._terms(query) if scope in ("previous", "studio") or channel else set()
    ranked, literal, adjacent = [], [], {}
    for row in rows:
        key, name = row["id"], row.get("sender_name", "")
        if (row["room_id"] not in calls or row["at"] < placed or key in stamp.replaced_notes or key in original
                or channel and row["via"] != channel
                or not dialogue.reference_safe(row["text"]) or name and not dialogue.reference_safe(name)):
            continue
        if question:
            # Apply the same boundary to out-of-window topic matches and
            # individual caption excerpts as to the initial speech page.
            delayed = row["via"] == "Meet" and row["at"] < question["at"]
            if row["at"] > question["at"] or row["after_event"] >= question["id"] and not delayed:
                continue
        score = len(topics & org_episodes._topics(row["text"] + " " + name))
        if topics and not score and key not in matched and row["room_id"] != live:
            if (direct and (scope != "studio" or row["via"] == "Studio call")
                    and (overlap := direct & org_conversation._terms(row["text"]))):
                literal.append((len(overlap),row))
            if question and row["via"] == "Studio call":
                adjacent[key] = row
            continue
        ranked.append((score or int(key in matched), row))

    result, private = [], []

    def include(row):
        if not _current_speech(db, now, actor, placed, row):
            return False
        key, name = row["id"], row.get("sender_name", "")
        source = "meet" if row["via"] == "Meet" else "voice"
        item = dict(ref=f"{source}:{key}", at=row["at"], via=row["via"],
                    sender=row["sender"], text=row["text"])
        if name:
            item["display_name"] = name
        if len(encode([*result, item]).encode()) <= 3600:
            result.append(item)
            if live_refs is not None and row["room_id"] == live:
                live_refs.append(item["ref"])
            return True
        return False

    for _, row in sorted(ranked or literal, key=lambda pair: -pair[0]):
        if include(row):
            if len(result) >= limit:
                return result
            if adjacent and row["via"] == "Studio call":
                private.append(row)
    # A short answer may not repeat the subject. Use at most one otherwise
    # spare slot, only on an automatic private follow-up, never a search.
    for row in private:
        if (other := _adjacent_speech(db, row, adjacent)) and include(other):
            break
    return result


def _earlier(db, now, params, names, owner_dm, question):
    """Reopen just the typed conversation as it stood before this question.

    Use the same current permissions and corrections as an exact lookup. Never
    follow another question's context or expand into a linked group or call.
    """
    from . import org_conversation, org_episodes
    text = question["text"]
    if (org_episodes.scope(text) in ("current", "previous")
            or org_conversation.reference_source(text) == "Studio call"):
        return []
    parent = db.execute("SELECT reply_to FROM org_events WHERE id=? AND kind='message'",
                        (question["id"],)).fetchone()
    if not parent:
        return []
    quote = parent[0]
    direct = dict(params, thread=params["direct"], before=question["id"], now=question["at"], ambient=True)
    direct.pop("ids")
    rows = _items(db, now, dict(direct, recent=True), names, (), owner_dm=owner_dm)
    selected = {row["id"]: row for row in islice(rows, 4)}
    correction = None
    if quote and quote not in selected:
        exact = dict(direct, ids=store.compact([quote]))
        cited = next(_items(db, now, exact, names, (), owner_dm=owner_dm), None)
        if cited:
            selected[quote] = cited
        elif next(_candidates(db, exact), None):
            # An old quote can point to a superseded instruction. Only its
            # current replacement may be shown, subject to the same checks.
            display, stamp = owner_dm(quote)
            if quote in stamp.replaced_events and display and display[0]["ref"].startswith("dm:"):
                correction = int(display[0]["ref"][3:])
                replacement = dict(direct, ids=store.compact([correction]))
                for row in _items(db, now, replacement, names, (), owner_dm=owner_dm):
                    selected[row["id"]] = row
        if quote not in selected and correction not in selected:
            # Do not silently substitute another exchange for an unavailable quote.
            return []
    lines = []
    for key, row in sorted(selected.items()):
        line = {k: row[k] for k in ("id", "at", "sender", "text", "topic") if k in row}
        if key == quote:
            line["quoted"] = True
        elif key == correction:
            line["corrects_quote"] = True
        lines.append(line)
    # Keep the cited line in preference to more recent unrelated conversation.
    while len(encode(lines).encode()) > 7000:
        lines.pop(1 if len(lines) > 1 and lines[0]["id"] in (quote, correction) else 0)
    return lines


def sources(db, now, actor, event, ids):
    """Recheck a signed set of references in this same read transaction."""
    for group in agent_history.pages(ids):
        yield from anchors(db, now, actor, event, group)


def anchors(db, now, actor, event, ids):
    """Return only current participant history, in the requested source order."""
    if (not isinstance(ids, list) or not 1 <= len(ids) <= agent_history.PAGE
            or any(type(key) is not int or not 1 <= key <= event for key in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("Choose up to eight distinct messages through the current question.")
    params = dict(placed=_placement(db, now, actor), now=now, search=False, actor=actor,
                  direct="dm:" + actor, thread="", direction="both", author="", before=2**63-1,
                  exclude=0, ids=store.compact(ids))
    names = _names(db)
    owner_dm = _resolver(db, now, actor, params["placed"])
    found = {item["id"]: item for item in _items(db, now, params, names, (), owner_dm=owner_dm)}
    items = [found[key] for key in ids if key in found]
    # Bind the original passages to their question. Future reflection reads
    # must reopen exactly that same evidence, including speaker corrections.
    recent = []
    for item in items:
        if item["thread"] == params["direct"] and item["sender"] == "owner":
            live = [] if item["id"] == event else None
            lines = speech(db, now, actor, item["text"], question=item, live_refs=live)
            if lines and len(encode(dict(item, speech=lines)).encode()) <= 6400:
                item["speech"] = lines
                if live and len(encode(dict(item, live_refs=live)).encode()) <= 6400:
                    item["live_refs"] = live
            earlier = _earlier(db, now, params, names, owner_dm, item)
            if earlier:
                # Preserve the original source stamp on later reads without
                # replaying the same passages for every older reflection.
                item["earlier_check"] = digest(earlier)
                if item["id"] == event:
                    recent = earlier
    size = len(encode(items).encode())
    if size > 54000:
        raise store.Conflict("Choose fewer messages for this recall.")
    # Exact references and speech take precedence. An unusually full lookup
    # can omit the optional context, but must never change its source stamp.
    if recent and size + len(b',"earlier":') + len(encode(recent).encode()) <= 54000:
        found[event]["earlier"] = recent
    return items


def page(db, now, actor, query, *, before=0, exclude=0, direct_only=False, limit=10,
         direction="both", person="", group=""):
    """Newest eligible matches first. A cursor excludes the last returned event.

    A person selects a DM pair, or the author within a selected group.
    Direction is always relative to the authenticated actor.
    """
    placed = _placement(db, now, actor)
    before = store.integer(before, 0, 2**63-1, "before")
    exclude = store.integer(exclude, 0, 2**63-1, "current message")
    limit = store.integer(limit, 1, 20, "history count")
    if type(direct_only) is not bool or direction not in ("both", "sent", "received"):
        raise ValueError("Choose a history scope.")
    terms = dialogue._key(store.clean(query, 200, "search", optional=True)).split()
    person = store.clean(person, 100, "person", optional=True)
    group = store.clean(group, 72, "group", optional=True)
    names = _names(db)
    room = _room(db, actor, group) if group else ""
    if person and room:
        # Participant names are meaningful within this channel, never as
        # selectable peers for DMs or evidence of membership elsewhere.
        names.update({p["id"]:p["name"] for p in org_people.people(db,int(room))})
    target = _resolve(person, names) if person else ""
    if (person and not target or group and not room or direct_only and (group or target not in ("", "owner"))):
        return dict(items=[], before=0)
    direct = "dm:" + actor
    thread = ""
    if room:
        thread = "group:" + room
    elif direct_only or target == "owner":
        thread = direct
    elif target:
        thread = org_chat.pair(actor, target)
    params = dict(placed=placed, now=now, search=bool(terms), actor=actor, direct=direct, thread=thread,
                  direction=direction, author=target if room else "", before=before or 2**63-1, exclude=exclude)
    items = []
    for item in _items(db, now, params, names, terms):
        if len(items) == limit or len(encode(dict(items=[*items, item], before=item["id"])).encode()) > 54000:
            if not items:
                raise store.Conflict("A complete message does not fit this history page.")
            return dict(items=items, before=items[-1]["id"])
        items.append(item)
    return dict(items=items, before=0)


def events(db, now, applicant, data):
    """Read current visible chat in event order; never mark a message answered."""
    from . import agent_arrival as wire, agent_messages, org_arrivals
    actor = applicant["member"]
    if set(data) not in ({"after", "limit"}, {"cursor", "limit"}):
        raise ValueError("Choose an event position and page size.")
    limit = store.integer(data["limit"], 1, 20, "event count")
    signer = org_arrivals._signer(db)
    workspace = wire._public(signer)
    if "cursor" in data:
        after = agent_messages.event_cursor(data["cursor"], workspace, applicant["reference"], actor)["through"]
    else:
        after = store.integer(data["after"], 0, 2**63-1, "event position")
    params = dict(placed=_placement(db, now, actor), now=now, search=False,
                  actor=actor, direct="dm:"+actor, thread="", direction="both",
                  author="", before=2**63-1, exclude=0, after=after)
    # Current inbox delivery can include an addressed private message whose
    # text must not be reopened as historical context. Include precisely the
    # existing eligible delivery, not arbitrary private historical text.
    from . import org_arrival_mail, org_shared_work
    who, names = store.member(db,actor), _names(db)
    visible = {item["id"]:item for item in islice(_items(db,now,params,names,()),limit+1)}
    for mail in org_arrival_mail._incoming(db,now,who,applicant,org_shared_work.access(db),
                                         replay_after=after,replay_limit=limit+1):
        if mail["id"] in visible:
            continue
        key,sender,kind = mail["id"],mail["sender"],mail["kind"]
        at, = db.execute("SELECT created_at FROM org_events WHERE id=?",(key,)).fetchone()
        thread = ("group:"+str(mail["group_id"]) if kind=="group" else params["direct"]
                  if sender=="owner" else org_chat.pair(actor,sender))
        visible[key] = dict(id=key,at=at,kind=kind,thread=thread,sender=sender,
                            name=names.get(sender,sender),title=mail["subject"],text=mail["body"])
    items, more = [], False
    for _,item in sorted(visible.items()):
        if len(items) == limit or len(encode([*items, item]).encode()) > 54000:
            if not items:
                raise store.Conflict("A complete message does not fit this event page.")
            more = True
            break
        items.append(item)
    through = items[-1]["id"] if items else after
    cursor = agent_messages.issue_event_cursor(signer, applicant["reference"], actor,
                                               after, through, items)
    return dict(events=items, cursor=cursor, more=more)
