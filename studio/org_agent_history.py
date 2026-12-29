"""Private, read-only Studio history for the authenticated independent member."""
from heapq import merge
from itertools import islice, pairwise
import json
import re

from . import agent_history, org_chat, org_chat_cleanup, org_chat_sources, org_dialogue, org_group_sources
from . import org_peer_access, org_peer_dialogue as dialogue, org_people, org_review_links
from . import org_store as store, org_task_threads
from .agent_store import digest, encode


def _placement_record(db, actor):
    if org_peer_access.installed(db, "org_arrivals"):
        row = db.execute("""SELECT placed,placed_after FROM org_arrivals WHERE member=%s AND sponsor=''
            AND state='placed' ORDER BY id DESC LIMIT 1""", (actor,)).fetchone()
        if row:
            return row
    raise store.Conflict("A current independent placement is required.")


def _placed_at(db, actor):
    return _placement_record(db,actor)["placed"]


def _placement_scope(db, now, actor, *, communication=False):
    # Scope checks the active seat, blind reading and effective sharing
    # switch, including legacy workspaces where this still follows Start.
    return _placed_at(db, actor), org_peer_access.Scope(db, now, actor, read_only=communication)


def _placement(db, now, actor, *, communication=False):
    placed=_placed_at(db,actor)
    org_peer_access.Scope.current_actors(db,now,actor,read_only=communication)
    return placed


def _resolve(selector, labels):
    if selector in labels:
        return selector
    name = dialogue._key(selector)
    matches = [key for key, label in labels.items() if dialogue._key(label) == name]
    return matches[0] if len(matches) == 1 else None


def _room(db, actor, group, *, wire=False):
    def labels(room_id=None):
        scope = "" if room_id is None else " AND g.id=%s"
        args = (actor,) if room_id is None else (actor,room_id)
        rooms = {row["id"]: dict(row) for row in db.execute("""SELECT g.id,g.title FROM org_chat_groups g
            JOIN org_chat_members c ON c.group_id=g.id WHERE c.member_id=%s"""+
            org_chat_cleanup.exclude_closed(db,"g.id")+scope, args)}
        org_group_sources.mask(db, rooms)
        # Explicit participant history uses the current communication text
        # boundary, just as unfiltered wire replay does. The exact per-event
        # authoring, placement and branch checks still run in _items; scoped
        # model-context history keeps its stricter reference-safe selector.
        return {str(k): r["title"] for k, r in rooms.items()
                if dialogue.reference_safe(r["title"])
                or wire and org_task_threads._communication_text(r["title"])}

    # _resolve gives an eligible exact ID precedence over all title matches.
    # A numeric title or unavailable ID still uses the original ambiguity rule.
    if len(group)<=19 and group.isascii() and group.isdecimal():
        key = int(group)
        if 0<key<2**63 and str(key)==group and group in labels(key):
            return group
    return _resolve(group, labels())


def _matches(terms, *fields):
    text = dialogue._key(" ".join(v for v in fields if v))
    return all(term in text for term in terms)


def source_filter(db):
    """Apply the same exclusions when following a quoted owner instruction."""
    # Check linked reports by ID. A join can make PostgreSQL scan the
    # entire event archive for private reports on each history page.
    extra = """ AND NOT EXISTS (SELECT 1 FROM org_chat_answers a WHERE a.message=e.id
                  AND (SELECT kind FROM org_events WHERE id=a.report) IN ('personal_account','private_note'))"""
    if org_peer_access.installed(db, "org_portable_relay"):
        extra += " AND e.id NOT IN (SELECT event FROM org_portable_relay)"
    return extra


def _pair_threads(db, params, names, indexed):
    pairs = [org_chat.pair(params["actor"], other) for other in names if other != params["actor"]]
    if not indexed or not pairs:
        return pairs
    # One covering seek discards empty pair intervals before preparing their
    # full history cursors. Only the existing stream decides event visibility.
    # Keep the exclusive edge on the same composite key as the exact
    # canonical thread. A scalar event edge can prefer a broad primary-key
    # scan when another candidate has no recent pair events.
    floor = " AND (l.thread,l.event_id)>(p.value,%s)" if "after" in params else ""
    args = [pairs, params["before"]]
    if floor:
        args.append(params["after"])
    return [row[0] for row in db.execute(f"""SELECT p.value FROM unnest(%s::text[]) p(value)
        CROSS JOIN LATERAL (SELECT 1 FROM org_chat_log l
             WHERE l.thread=p.value AND starts_with(l.thread,'pair:')
             AND (l.thread,l.event_id)<(p.value,%s){floor} LIMIT 1) candidate""", args)]


def _group_key(thread):
    # Only trusted SQL references are passed here. Keep the exact canonical
    # thread equality at the caller; a cast alone accepts alternate spellings.
    # Cast after CASE: a constant explicit thread can otherwise make the
    # planner fold an invalid cast in an unselected arm before execution.
    return (f"(CASE WHEN starts_with({thread},'group:') "
            f"AND pg_input_is_valid(substr({thread},7),'bigint') "
            f"THEN substr({thread},7) END)::bigint")


def _candidates(db, params, names):
    # Narrow the search before resolving exact messages. Never search the
    # coordinator's oversight index or use a model-supplied conversation key.
    common = org_chat.replay_filter(db) + source_filter(db)
    if params.get("visit"):
        common += """ AND EXISTS (SELECT 1 FROM org_meet_chat c WHERE c.message=e.id
            AND c.call=%(visit_call)s AND c.reference=%(visit_reference)s)"""
    if params.get("ambient") and org_peer_access.installed(db, "org_private_media"):
        common += " AND e.id NOT IN (SELECT event FROM org_private_media)"
    if "ids" in params:
        # Every exact history path below uses this same typed event anchor.
        params=dict(params,exact_ids=json.loads(params["ids"]))
    forward = "after" in params
    if forward:
        common += " AND e.id>%(after)s"
    if params.get("recent"):
        common += """ AND ((e.member_id='owner' AND e.kind='message') OR
            (e.member_id=%(actor)s AND EXISTS (SELECT 1 FROM org_chat_answers WHERE report=e.id)))"""
    def stream(scope,values,thread=None):
        exact = "ids" in values
        if exact:
            # An exact reply or own post starts at its requested event IDs.
            source="""unnest(%(exact_ids)s::bigint[]) i(id)
                    CROSS JOIN LATERAL (SELECT * FROM org_events WHERE id=i.id LIMIT 1) e
                    CROSS JOIN LATERAL (SELECT * FROM org_chat_log WHERE event_id=e.id AND inferred=0 LIMIT 1) l"""
        else:
            # Every ordinary stream names one authorized thread. Seek the
            # ordered room log first, then its exact source event. Check
            # inferred rows at the lookup so missing column statistics
            # cannot make the log look sparse before the page limit.
            source="""org_chat_log l CROSS JOIN LATERAL
                    (SELECT * FROM org_events WHERE id=l.event_id AND l.inferred=0 LIMIT 1) e"""
            values=dict(values,stream_thread=thread,edge=values["after"] if forward else values["before"])
            comparison=">" if forward else "<"
            scope+=f" AND l.thread=%(stream_thread)s AND l.event_id{comparison}%(edge)s"
            scope+=" AND l.event_id<%(before)s"
        # A committed raw event cursor advances by ID, even if a server
        # clock moves backward. Chronological history retains its time bound.
        time_scope=("e.id > %(placed_after)s" if values.get("replay")
                    else "e.created_at BETWEEN %(placed)s AND %(now)s")
        query=f"""SELECT e.id,e.member_id,e.peer_id,e.kind,e.reply_to,l.thread,
                CASE WHEN %(search)s AND l.thread=%(direct)s AND (e.member_id=%(actor)s OR
                     (e.member_id='owner' AND e.peer_id=%(actor)s AND e.reply_to IS NULL)) THEN e.body END AS hint,
                CASE WHEN e.kind='group' AND (SELECT true FROM org_chat_groups g
                     WHERE g.id={_group_key("l.thread")} AND l.thread='group:'||g.id
                           AND g.title=e.title LIMIT 1) IS TRUE THEN '' ELSE e.title END AS subject,
                NULL::bigint AS group_id, EXISTS(SELECT 1 FROM org_chat_answers WHERE report=e.id) AS answered
        FROM {source}
        WHERE {scope}{common} AND e.id<%(before)s AND e.id!=%(exclude)s AND {time_scope}
          AND e.work_id IS NULL AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND (%(direction)s='both' OR (%(direction)s='sent')=(e.member_id=%(actor)s))
          AND (%(author)s='' OR e.member_id=%(author)s)
        ORDER BY l.event_id {"ASC" if forward else "DESC"}"""
        if exact:
            yield from db.execute(query,values)
            return
        # This is a per-stream SQL page, not a total history limit. The same
        # read snapshot and SQL eligibility apply to each successive page.
        size=values.get("batch",20)
        values=dict(values,batch=size)
        while batch:=db.execute(query+" LIMIT %(batch)s",values).fetchall():
            yield from batch
            if len(batch)<size:
                break
            values["edge"]=batch[-1]["id"]

    if params["thread"]:
        scope="l.thread=%(thread)s"
        if params["thread"].startswith("group:"):
            scope += f""" AND l.event_id>(SELECT joined_after FROM org_chat_members
                WHERE group_id={_group_key("%(thread)s::text")} AND %(thread)s='group:'||group_id
                      AND member_id=%(actor)s)"""
        yield from stream(scope,params,params["thread"])
        return
    if "ids" in params:
        # Exact source checks already have their event keys. Retain the
        # direct, group join watermark and current pair prefilters.
        actor=params["actor"]
        scope=f"""(l.thread=%(direct)s OR (SELECT true FROM org_chat_members c
            WHERE c.group_id={_group_key("l.thread")} AND l.thread='group:'||c.group_id
              AND c.member_id=%(actor)s AND l.event_id>c.joined_after LIMIT 1) IS TRUE
            OR (starts_with(l.thread,'pair:') AND %(actor)s IN (e.member_id,e.peer_id)))"""
        for row in stream(scope,params):
            thread=row["thread"]
            if thread==params["direct"] or thread.startswith("group:"):
                yield row
            elif actor in (row["member_id"],row["peer_id"]):
                other=row["peer_id"] if row["member_id"]==actor else row["member_id"]
                if other!=actor and other in names and thread==org_chat.pair(actor,other):
                    yield row
        return
    # The final history projection already requires both current peer names.
    # Seek only those exact pair threads and current group memberships, then
    # merge each existing thread index lazily in event order. No shared
    # conversation outside this actor's scope needs to be scanned.
    indexed = True  # Native current schema always installs the history index.
    streams=[stream("l.thread=%(direct)s",params,params["direct"])]
    for room,after in db.execute("SELECT group_id,joined_after FROM org_chat_members WHERE member_id=%s",
                                 (params["actor"],)):
        # A pre-join event cannot pass the final membership check.
        streams.append(stream("l.thread=%(selected)s AND l.event_id>%(joined)s",dict(
            params,selected="group:"+str(room),joined=after),"group:"+str(room)))
    for selected in _pair_threads(db, params, names, indexed):
        streams.append(stream("l.thread=%(selected)s AND %(actor)s IN (e.member_id,e.peer_id)",
            dict(params,selected=selected),selected))
    yield from merge(*streams,key=lambda r:r["id"],reverse=not forward)


def _items(db, now, params, names, terms, *, annotate=True):
    actor = params["actor"]
    rows = _candidates(db, params, names)
    if terms:
        # Match literal words only; a reply never inherits a guessed subject.
        rows = (r for r in rows if r["hint"] is None or _matches(
            terms, names.get(r["member_id"]), names[actor], r["subject"], r["hint"]))
    size=params.get("batch",4 if params.get("recent") else 20)
    while batch := list(islice(rows,size)):
        origins = {}
        ids = {r["id"] for r in batch}
        ids.update(r["reply_to"] for r in batch if r["reply_to"])
        sources = """SELECT report,message FROM org_chat_answers
            WHERE report IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))"""
        if org_peer_access.installed(db, "org_arrival_references"):
            sources += """ UNION ALL SELECT report,message FROM org_arrival_references
                WHERE report IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))"""
        for report, source in db.execute(sources, dict(ids=store.compact(sorted(ids)))):
            origins.setdefault(report, set()).add(source)
            ids.add(source)
        # Raw participant history is conversation, not a central fact resolver.
        # Existing explicit privacy/lineage holds continue to gate every row.
        visible = org_task_threads._messages(db, now, actor, ids, history=True, retain_authors=True,
                    wire=params.get("wire",False),committed=params.get("replay",False))
        names.update(org_people.names(db, {m["member_id"] for m in visible.values()} - names.keys()))
        # Keep former authors out of the contact and direct conversation directory.
        from . import org_people_view
        group_names = org_people_view.former_names(db, {m["member_id"] for m in visible.values()
                    if m["thread"].startswith("group:")} - names.keys())
        superseded=org_chat_sources.replaced(db,{source for group in origins.values() for source in group})
        projected = []
        for row in batch:
            key, sender = row["id"], row["member_id"]
            msg = visible.get(key)
            if not msg:
                continue
            author_name = names.get(sender)
            if author_name is None and msg["thread"].startswith("group:"):
                author_name = group_names.get(sender)
            if author_name is None:
                continue
            if params.get("visit"):
                from . import org_meet_chat
                if not org_meet_chat.context_current(db,params["visit_call"],params["visit_reference"],key,now):
                    continue
            thread = msg["thread"]
            if not thread.startswith("group:") and not org_dialogue._channel(row, actor):
                continue
            if thread.startswith("pair:") and row["peer_id"] not in names:
                continue
            # Privacy and source withdrawal still fence dependent replies.
            if thread == params["direct"] and not origins.get(key, set()).issubset(visible):
                continue
            item = dict(id=key, at=msg["created_at"], thread=thread, sender=sender,
                        name=author_name, title=msg["title"], text=msg["body"])
            if "after" in params:
                item["kind"] = row["kind"]
            if row["subject"]:
                item["subject"] = row["subject"]
            if stale:=origins.get(key,set()) & superseded & visible.keys():
                item["superseded_sources"]=sorted(stale)
            if row["reply_to"] and row["reply_to"] in visible:
                item["reply_to"]=row["reply_to"]
            if not terms or _matches(terms, item["name"], item["title"], row["subject"], item["text"]):
                projected.append(item)
        if annotate:
            org_chat_sources.annotate(db,now,actor,projected,committed=params.get("replay",False),
                                      retain_authors=True)
        yield from projected


def own_post(db,now,applicant,event,kind,*,admission=None):
    """Project only an already proven own committed post, under current access."""
    if type(event) is not int or not 0<event<2**63 or kind not in ("group","handoff"):
        return
    actor=applicant["member"]
    row=db.execute("""SELECT l.thread,e.peer_id FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE e.id=%s AND e.member_id=%s AND e.kind=%s AND l.inferred=0""",(event,actor,kind)).fetchone()
    if not row:
        return
    # New scoped DMs already admitted the exact pair before taking the
    # event fence. Reuse only that transaction-local current seat proof;
    # receipt replay, groups and any mismatch use the canonical fresh read.
    names=None
    if admission is not None and kind=="handoff" and db.scoped and db.in_transaction:
        scope,sender,target=admission
        peer=row["peer_id"]
        if (scope.db is db and scope.now==now and scope.actor==actor and not scope.owner
                and isinstance(peer,str) and peer!=actor
                and sender["member"]==actor and target["member"]==peer and row[0]==org_chat.pair(actor,peer)
                and sender["state"]==target["state"]=="placed" and not sender["sponsor"] and not target["sponsor"]
                and all(sender[k]==applicant[k] for k in ("id","member","identity","reference","state","sponsor","batch","placed","placed_after"))
                and scope._arrivals.get(actor)==(sender["identity"],sender["reference"],"placed")
                and scope._arrivals.get(peer)==(target["identity"],target["reference"],"placed")
                and (own:=scope.seat(actor)) and not own.reader
                and (other:=scope.seat(peer)) and not other.reader):
            placed=sender["placed"]
            names={"owner":"Owner",actor:own.name,peer:other.name}
    if names is None:
        try:
            placed=_placement(db,now,actor,communication=True)
        except (ValueError,PermissionError):
            return
        names={"owner":"Owner",**dict(db.execute("""SELECT id,name FROM org_members m WHERE id IN (%s,%s) AND active=1
            AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)""",(actor,row["peer_id"])))}
    params=dict(placed=placed,placed_after=applicant["placed_after"],now=now,search=False,actor=actor,direct="dm:"+actor,
                thread=row[0],direction="sent",author=actor,before=2**63-1,
                exclude=0,after=0,wire=True,replay=True,ids=store.compact([event]))
    item=next(_items(db,now,params,names,()),None)
    if not item or item["sender"]!=actor or item["kind"]!=kind:
        return
    if kind=="group":
        from . import org_interactive, org_shared_work
        if org_shared_work.access(db)["enabled"] and item["text"]==org_interactive.BODY and org_interactive.available(db):
            try:
                card_row,card=org_interactive.current(db,now,actor,event,committed=True)
                source=org_interactive._source(card_row)
                if source["applicant"]==applicant["id"] and card_row["thread"]==item["thread"]:
                    item.update(attachment=dict(type="interactive",event=event,revision=card["revision"]),
                                card_content=org_interactive.display(source["body"]))
            except (ValueError,PermissionError):
                pass
    return item

def _names(db):
    return {"owner": "Owner", **dict(db.execute("""SELECT id,name FROM org_members m WHERE active=1
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)"""))}


def _adjacent_speech(db, row, candidates):
    """Pair a private owner line and its immediate answer, never across a hidden turn."""
    owner = row["sender"] == "owner"
    op, order = (">", "ASC") if owner else ("<", "DESC")
    # Determine adjacency before filtering by eligibility, using the same
    # transcript order as _current_speech and gap as the private call client.
    pair = db.execute(f"""SELECT p.note,p.start_ms-s.end_ms,s.start_ms-p.end_ms
        FROM org_spoken s JOIN org_spoken p ON p.call=s.call
        WHERE s.note=%s AND (p.start_ms,p.note){op}(s.start_ms,s.note)
        ORDER BY p.start_ms {order},p.note {order} LIMIT 1""", (row["id"],)).fetchone()
    if pair and 0 <= pair[1 if owner else 2] <= 900:
        other = candidates.get(pair[0])
        if other and other["sender"] != row["sender"] and other["after_event"] == row["after_event"]:
            return other


_ARCHIVE_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


def _archive_tokens(text):
    """Keep internal apostrophes in names and never index a grammatical
    ending after an apostrophe as an independent word."""
    from . import client_roster, client_terms, org_conversation
    text = client_terms._unmarked(text).translate(client_roster._APOSTROPHES)
    for match in _ARCHIVE_TOKEN.finditer(text):
        stem, _, ending = match[0].rpartition("'")
        yield stem if stem and ending.casefold() in org_conversation._FILLER else match[0]


def _subject_parts(query, speakers):
    """Keep topic phrases on either side of a complete selected label separate."""
    tokens = list(_archive_tokens(query))
    words = [token.casefold() for token in tokens]
    labels = [[word.casefold() for word in _archive_tokens(name)] for name in speakers]
    i = start = 0
    while i < len(words):
        size = max((len(label) for label in labels if words[i:i+len(label)] == label), default=0)
        if size:
            yield " ".join(tokens[start:i])
            i += size
            start = i
        else:
            i += 1
    yield " ".join(tokens[start:])


def _archive_words(text):
    """Every literal word, including short words and lowercase identifiers."""
    return tuple(token.casefold() for token in _archive_tokens(text))


def _archive_segments(words):
    """Retain phrase boundaries when comparing normalized topics."""
    from . import client_terms, org_conversation, org_episodes
    segment = []
    for word in words:
        if word in org_conversation._FILLER and (org_conversation._ASK.fullmatch(word) or
                word in org_episodes._CONNECTIVES and word not in client_terms._STOP):
            if segment:
                yield segment
                segment = []
        else:
            segment.append(org_conversation._ALIASES.get(word, word))
    if segment:
        yield segment


def _archive_evidence(segments, topics, filler):
    """Compare adjacent words only within phrases containing a subject."""
    from . import org_conversation
    terms, adjacent, phrases = set(), set(), set()
    for segment in segments:
        if topics.isdisjoint(segment):
            continue
        terms.update(segment)
        adjacent.update(pairwise(segment))
        phrases.update(pairwise(word for word in segment if word not in filler))
    return terms - org_conversation._EXCHANGE, adjacent, phrases


def _archive_search(query, speakers):
    """Rank literal matches inside the already selected archive."""
    from . import client_terms, org_conversation, org_episodes
    words = _archive_words(query)
    parts = list(_subject_parts(query, speakers))
    # Only a gap between complete labels can join a list of speakers.
    # The same word alone, before the list or after it is a literal query.
    spans = []
    for i, part in enumerate(parts):
        tokens = _archive_words(part)
        if len(speakers) > 1 and 0 < i < len(parts) - 1 and len(tokens) == 1:
            word, = tokens
            if word not in client_terms._CONJUNCTIONS:
                spans.append((org_conversation._ALIASES.get(word, word),))
        else:
            spans.extend(_archive_segments(tokens))
    terms = set().union(*spans)
    if len(parts) == 1 and not terms:
        terms = set(words)  # A literal-only query still requires a match.
    # Keep connective words within titles. Ignore shared grammatical
    # filler only when there is some other evidence to match.
    filler = (client_terms._STOP & org_conversation._FILLER) - org_episodes._CONNECTIVES
    topics = terms - client_terms._STOP or terms - filler or terms
    literal, adjacent, phrases = _archive_evidence(_archive_segments(words), topics, filler)
    identifiers = set(client_terms._identifier_words(query))

    def rank(text):
        if not topics:
            return ()
        body = _archive_words(text)
        overlap = topics.intersection(org_conversation._ALIASES.get(w, w) for w in body)
        if not overlap:
            return None
        matched, pairs, normalized = _archive_evidence(_archive_segments(body), topics, filler)
        # Words on opposite sides of a selected label cannot make one
        # subject. Compare the original wording, including names, on ties.
        coverage = max((len(overlap.intersection(span)) for span in spans), default=0)
        return (coverage, len(overlap), len((literal & matched) - client_terms._STOP),
                len(adjacent & pairs) + len(phrases & normalized),
                client_terms._match_score(text, topics, identifiers))

    return topics, rank


def speech(db, now, actor, query, *, question=None, limit=3, live_refs=None, visit_call=None, speakers=None):
    """Earlier speech, privately, after the participant history gate.

    Calls belong to the signing placement that opened them. A reused seat
    cannot inherit another person's calls, even if it has the same name.
    """
    from . import client_terms, org_conversation, org_episodes, org_knowledge, org_voice_recall
    if speakers:
        labels = {agent_history.speaker_label(label) for label in speakers}
        topics, archive_rank = _archive_search(query, speakers)
        channel = scope = ""
    else:
        channel = org_conversation.reference_source(query)
        scope = org_episodes.scope(query)
    if (not org_peer_access.installed(db, "org_voice_call_grants")
            or channel == "Studio" or scope == "current"):
        return []
    placed = _placement(db, now, actor)
    rows = org_voice_recall.rows(db, actor, now, question=question)
    if not rows:
        return []

    if not speakers:
        topics = org_episodes._topics(query) - org_conversation._REFERENCE_FILLER
        words = client_terms._words(query)
    ids=set()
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
            "SELECT note FROM org_voice_followups WHERE message=%s", (question["id"],))}
    calls = {key:(start,end,via) for key,start,end,via in db.execute("""
        SELECT c.id,c.start,least(c.expires,coalesce(c.finished,c.expires)),c.channel FROM org_calls c
        JOIN org_voice_call_grants g ON g.call=c.id JOIN org_arrivals a ON a.id=g.applicant
        WHERE c.actor=%s AND a.member=c.actor AND a.sponsor='' AND a.state='placed'
        AND c.start>=a.placed AND c.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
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
    speaker_terms = set()
    for row in rows:
        key, name = row["id"], row.get("sender_name", "")
        if (row["room_id"] not in calls or visit_call is not None and row["room_id"]!=visit_call
                or row["at"] < placed or key in original
                or channel and row["via"] != channel
                or speakers and agent_history.speaker_label(name) not in labels
                or not dialogue.reference_safe(row["text"]) or name and not dialogue.reference_safe(name)):
            continue
        if question:
            # Apply the same boundary to out-of-window topic matches and
            # individual caption excerpts as to the initial speech page.
            delayed = row["via"] == "Meet" and row["at"] < question["at"]
            if row["at"] > question["at"] or row["after_event"] >= question["id"] and not delayed:
                continue
        if speakers:
            rank = archive_rank(row["text"])
            if rank is not None:
                ranked.append((rank, row))
            continue
        body_topics = org_episodes._topics(row["text"])
        name_topics = org_episodes._topics(name)
        score = len(topics & (body_topics | name_topics))
        # Treat the actual displayed speaker's name as literal text, even
        # if a word elsewhere would have little lexical weight.
        label=client_terms._words(name)
        exact=bool(label and any(words[i:i+len(label)]==label for i in range(len(words))))
        if exact:
            speaker_terms.update(name_topics)
        speaker=(int(exact),len(topics & name_topics))
        if topics and not score and not exact and row["room_id"] != live:
            if (direct and (scope != "studio" or row["via"] == "Studio call")
                    and (overlap := direct & org_conversation._terms(row["text"]))):
                literal.append((len(overlap),row))
            if question and row["via"] == "Studio call":
                adjacent[key] = row
            continue
        ranked.append(((*speaker,score), row, body_topics))

    # A displayed name can also be a subject word. Do not erase literal
    # body evidence because an eligible label happens to contain that word.
    # Only an all-label query retains the names-only fallback.
    if not speakers:
        subject=topics if topics-speaker_terms else set()
        ranked=[((len(subject & body),*rank),row) for rank,row,body in ranked]
    result, private = [], []

    def projection(row):
        key, name = row["id"], row.get("sender_name", "")
        source = "meet" if row["via"] == "Meet" else "voice"
        item = dict(ref=f"{source}:{key}", at=row["at"], via=row["via"],
                    sender=row["sender"], text=row["text"])
        if name:
            item["display_name"] = name
        return item

    def include(row):
        item=projection(row)
        if len(encode([*result, item]).encode()) <= 3600:
            result.append(item)
            if live_refs is not None and row["room_id"] == live:
                live_refs.append(item["ref"])
            return True
        return False

    ordered=sorted(ranked or literal, key=lambda pair: pair[0], reverse=True)
    if speakers:
        # A deliberate label selector, not natural-language words, requests
        # distinct speakers. Reserve the smallest complete excerpt per label
        # where possible, then choose the best fitting evidence. Never clip.
        projected=[projection(row) for _,row in ordered]
        names=[agent_history.speaker_label(item["display_name"]) for item in projected]
        sizes=[len(encode(item).encode())+1 for item in projected]
        minimum={}
        for label,size in zip(names,sizes):
            minimum[label]=min(size,minimum.get(label,size))
        # For a JSON array, sum each complete item with its separator, plus
        # one byte for the surrounding brackets (for nonempty arrays).
        spare=3599
        reserved={}
        for label,size in sorted(minimum.items(),key=lambda entry:entry[1]):
            if size<=spare and len(reserved)<limit:
                reserved[label]=size
                spare-=size
        chosen=set()
        for i,(label,size) in enumerate(zip(names,sizes)):
            if label in reserved and size<=spare+reserved[label]:
                spare+=reserved.pop(label)-size
                chosen.add(i)
        for i,size in enumerate(sizes):
            if len(chosen)>=limit:
                break
            if i not in chosen and size<=spare:
                chosen.add(i)
                spare-=size
        # Selection does not change relevance order or source provenance.
        for i,(_,row) in enumerate(ordered):
            if i in chosen:
                include(row)
        return result
    for _, row in ordered:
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


def _earlier(db, now, params, names, question):
    """Reopen just the typed conversation as it stood before this question.

    Use the same current permissions and corrections as an exact lookup. Never
    follow another question's context or expand into a linked group or call.
    """
    from . import org_conversation, org_episodes
    text = question["text"]
    restricted = (org_episodes.scope(text) in ("current", "previous")
                  or org_conversation.reference_source(text) == "Studio call")
    parent = db.execute("SELECT reply_to FROM org_events WHERE id=%s AND kind='message'",
                        (question["id"],)).fetchone()
    if not parent:
        return []
    quote = parent[0]
    if restricted and not quote:
        return []
    direct = dict(params, thread=params["direct"], before=question["id"], now=question["at"], ambient=True)
    direct.pop("ids")
    # Wording can narrow ambient recall, but not erase an explicit quote.
    # Reopen only its exact authorized source within the original visit.
    selected = {}
    if not restricted:
        rows = _items(db, now, dict(direct, recent=True), names, ())
        selected = {row["id"]: row for row in islice(rows, 4)}
    if quote and quote not in selected:
        exact = dict(direct, ids=store.compact([quote]))
        cited = next(_items(db, now, exact, names, ()), None)
        if not cited:
            return []
        selected[quote] = cited
    lines = []
    for key, row in sorted(selected.items()):
        line = {k: row[k] for k in ("id", "at", "sender", "text", "supersedes", "superseded_by", "superseded", "superseded_sources") if k in row}
        if key == quote:
            line["quoted"] = True
        lines.append(line)
    # Keep the cited line in preference to more recent unrelated conversation.
    while len(encode(lines).encode()) > 7000:
        lines.pop(1 if len(lines) > 1 and lines[0]["id"] == quote else 0)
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
    from . import org_meet_chat
    visit=org_meet_chat.context(db,actor,event)
    if visit:
        params.update(visit=True,visit_call=visit["call"],visit_reference=visit["reference"])
    names = _names(db)
    found = {item["id"]: item for item in _items(db, now, params, names, ())}
    items = [found[key] for key in ids if key in found]
    # Bind the original passages to their question. Future reflection reads
    # must reopen exactly that same evidence, including speaker corrections.
    recent = []
    for item in items:
        if item["thread"] == params["direct"] and item["sender"] == "owner":
            live = [] if item["id"] == event else None
            # A later private recall reopens the source as originally scoped,
            # rather than widening an old Meet transcript's context.
            source_visit=visit or org_meet_chat.context(db,actor,item["id"])
            source_params=params
            if source_visit and not visit:
                source_params=dict(params,visit=True,visit_call=source_visit["call"],
                                   visit_reference=source_visit["reference"])
            lines = speech(db, now, actor, item["text"], question=item, live_refs=live,
                           visit_call=source_visit["call"] if source_visit else None)
            if lines and len(encode(dict(item, speech=lines)).encode()) <= 6400:
                item["speech"] = lines
                if live and len(encode(dict(item, live_refs=live)).encode()) <= 6400:
                    item["live_refs"] = live
            earlier = _earlier(db, now, source_params, names, item)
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


def _bounded_page(rows, limit, *, history=False):
    # Compact JSON arrays add only their brackets and a comma between items.
    # History also bounds the exact cursor envelope, while replay binds the
    # array separately. Serialize each projected message just once.
    items, size = [], 2
    for item in rows:
        if len(items) == limit:
            return items, True
        cost = len(encode(item).encode()) + int(bool(items))
        envelope = len(encode(dict(items=[], before=item["id"])).encode()) - 2 if history else 0
        if size + cost + envelope > 54000:
            if not items:
                kind = "history" if history else "event"
                raise store.Conflict(f"A complete message does not fit this {kind} page.")
            return items, True
        size += cost
        items.append(item)
    return items, False


def page(db, now, actor, query, *, before=0, exclude=0, direct_only=False, limit=10,
         direction="both", person="", group="", wire=False):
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
    room = _room(db, actor, group, wire=wire) if group else ""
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
                  direction=direction, author=target if room else "", before=before or 2**63-1, exclude=exclude, wire=wire)
    items, more = _bounded_page(_items(db, now, params, names, terms), limit, history=True)
    return dict(items=items, before=items[-1]["id"] if more else 0)


def _event_view(db,now,applicant,after,limit,*,ids=None,scope=None):
    actor=applicant["member"]
    # The paused signed inbox dispatcher already proved this exact read-only
    # placement. Keep the original placement cutoff and all replay checks.
    if scope is not None and (scope.db is not db or scope.now!=now or scope.actor!=actor or scope.owner
            or scope.enabled or getattr(scope,"grant",None)
            or scope._arrivals.get(actor)!=(applicant["identity"],applicant["reference"],"placed")):
        scope=None
    if scope is None:
        scope = org_peer_access.Scope.current_actors(db,now,actor,read_only=True)
    if scope._arrivals.get(actor)!=(applicant["identity"],applicant["reference"],"placed"):
        raise store.Conflict("A current independent placement is required.")
    after = max(after,applicant["placed_after"])
    params = dict(placed=applicant["placed"], placed_after=applicant["placed_after"], now=now, search=False,
                  actor=actor, direct="dm:"+actor, thread="", direction="both",
                  author="", before=2**63-1, exclude=0, after=after, wire=True,replay=True)
    if ids is not None:
        params["ids"]=store.compact(ids)
    else:
        # The signed caller already requests its visible lookahead. Each
        # internal stream and source-check batch need not prefetch beyond it;
        # continue paging past rejected sources until the same visible limit.
        params["batch"]=max(1,min(20,limit))
    # Current inbox delivery can include an addressed private message whose
    # text must not be reopened as historical context. Include precisely the
    # existing eligible delivery, not arbitrary private historical text.
    from . import org_arrival_mail, org_shared_work
    who, names = store.member(db,actor), _names(db)
    # Replay annotates the combined history and incoming-only delivery once.
    visible = {item["id"]:item for item in islice(_items(db,now,params,names,(),annotate=False),limit)}
    for mail in org_arrival_mail._incoming(db,now,who,applicant,org_shared_work.access(db),
                                         replay_after=after,replay_limit=limit,scope=scope,candidates=ids):
        if mail["id"] in visible:
            continue
        key,sender,kind = mail["id"],mail["sender"],mail["kind"]
        at, = db.execute("SELECT created_at FROM org_events WHERE id=%s",(key,)).fetchone()
        thread = ("group:"+str(mail["group_id"]) if kind=="group" else params["direct"]
                  if sender=="owner" else org_chat.pair(actor,sender))
        visible[key] = dict(id=key,at=at,kind=kind,thread=thread,sender=sender,
                            name=names.get(sender,sender),title=mail["subject"],text=mail["body"])
    org_chat_sources.annotate(db,now,actor,list(visible.values()),committed=True,retain_authors=True)
    from . import org_coord_events
    visible.update((item["id"],item) for item in org_coord_events.items(db,now,applicant,after,limit,scope=scope,ids=ids))
    from . import org_interactive
    if org_shared_work.access(db)["enabled"]:
        org_interactive.pointers(db,now,actor,visible.values(),committed=True)
    org_arrival_mail.quiet_events(db,applicant,visible.values())
    return visible


def events(db, now, applicant, data, *, scope=None):
    """Read current visible chat in event order, or exact shared source stamps."""
    from . import agent_arrival as wire, agent_messages, org_arrivals
    actor=applicant["member"]
    signer=org_arrivals._signer(db)
    workspace=wire._public(signer)
    if set(data)=={"ids"}:
        ids=agent_messages.event_ids(data["ids"])
        stamp_scope=(workspace,applicant["reference"],actor)
        visible=_event_view(db,now,applicant,0,len(ids),ids=ids,scope=scope)
        return dict(stamps={str(key):agent_messages.event_body_stamp(stamp_scope,item)
                            for key,item in visible.items()})
    if set(data) not in ({"after","limit"},{"cursor","limit"}):
        raise ValueError("Choose an event position and page size.")
    limit=store.integer(data["limit"],1,20,"event count")
    after=(agent_messages.event_cursor(data["cursor"],workspace,applicant["reference"],actor)["through"]
           if "cursor" in data else store.integer(data["after"],0,2**63-1,"event position"))
    visible=_event_view(db,now,applicant,after,limit+1,scope=scope)
    items, more = _bounded_page((item for _, item in sorted(visible.items())), limit)
    through = items[-1]["id"] if items else after
    cursor = agent_messages.issue_event_cursor(signer, applicant["reference"], actor,
                                               after, through, items)
    return dict(events=items, cursor=cursor, more=more)
