"""Current Studio references, with separate exact-version reads for approved tools."""
from contextlib import closing, nullcontext
from heapq import heappush, heappushpop
from itertools import islice, zip_longest
import re

from . import client_terms, org_agent_history, org_arrivals, org_delivery, org_guides
from . import org_knowledge as knowledge, org_meet_history, org_meet_memory
from . import org_peer_access, org_peer_dialogue, org_peer_resources as resources, org_peers, org_store as store
from .agent_history import PURPOSE
from .agent_release import release_key, release_parts
from .agent_store import digest, encode
from .text_rules import canonical_casefold


_LIMIT = 13_000
_LINK = re.compile(r"""https?://[^\s<>"'`]+""", re.I)
_NOTE = ("id", "kind", "title", "body", "source", "created_at")
_CONTRIBUTION = ("id", "actor", "name", "target", "format", "title", "body", "source", "created",
                 "version", "checks", "uses", "local_checks", "local_uses", "recommended", "contested")
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’", "«": "»"}
BOARD_KINDS = {"recipe": "method", "tool": "tool", "note": "note"}

def board_formats(kinds=None, grants=None):
    """Select public formats from requested categories and existing grants."""
    return tuple(fmt for fmt, category in BOARD_KINDS.items()
                 if (kinds is None or category in kinds)
                 and (grants is None or grants["tools" if fmt=="tool" else "knowledge"]))

KEY = re.compile(r"(?:method|tool|note|report|knowledge):[1-9][0-9]{0,18}|"
                 r"guide:[1-9][0-9]{0,18}:[1-9][0-9]{0,9}|starter:[a-f0-9]{24}")


def valid_key(key):
    if key.startswith("peer:"):
        try:
            release_parts(key)
            return True
        except ValueError:
            return False
    return bool(KEY.fullmatch(key))


def title_key(text):
    """Compare whole titles without removing meaningful punctuation in technical names."""
    text = text.strip()
    if len(text) >= 2 and _QUOTES.get(text[0]) == text[-1]:
        text = text[1:-1]
    return canonical_casefold(" ".join(text.split()))


def citation(query):
    """A key can select a public record. The copied label does not authorize it."""
    key = title_key(query).partition(" · ")[0]
    return key if valid_key(key) else ""


def reference_key(group, row):
    """Format an eligible source row before adding any display fields to it."""
    if group == "guides":
        if row["kind"] == "official link":
            return "starter:" + org_guides._pin(row)[:24]
        return f"guide:{row['id']}:{row['revision']}"
    if group in ("contributions", "tools"):
        family = BOARD_KINDS[row["format"]]
    else:
        # A published note and a board note can have the same numeric ID.
        family = {"notes": "knowledge", "lessons": "report"}[group]
    return f"{family}:{row['id']}"


def public_notes(db, *, actor=None):
    """Only published notes can be addressed directly by their Studio key."""
    sector = store.member(db, actor)["sector"] if actor else None
    return knowledge._scope(sector, actor, (), False, "shared", db=db)


def title_query(db, text):
    """Compare titles before SQL cuts a lexical shortlist. Do not store the query."""
    return title_key(text)


def _access(db, now, actor, *, scoped=False):
    if scoped:
        org_agent_history._placed_at(db,actor)
        scope = org_peer_access.Scope.current_actors(db,now,actor,history=True)
    else:
        _, scope = org_agent_history._placement_scope(db, now, actor)
    # The placement already validated the current seat in this transaction.
    # An older Start can permit personal history without opening shared resources.
    if not org_peer_access.active(db):
        scope = None
    live = scope if scope and scope.direction else None
    return scope, {key: resources._token(db, live, key) for key in ("knowledge", "tools")}


def binding(db, now, actor):
    """An unchanged result cannot revive an earlier placement or restored grant."""
    return _binding(*_access(db, now, actor, scoped=True))


def _binding(scope, grants):
    return digest([scope.seat(scope.actor).grant if scope else None, grants])


def _public(match):
    # Only preserve ordinary public documentation references. Never resolve a link.
    try:
        url = org_guides._card(dict(url=match[0], title="Reference", summary="Shared source"))["url"]
        if not org_meet_history._PRIVATE.search(url) and org_peer_dialogue._safe(
                url.split("://", 1)[1].replace(".", " ")):
            return url
    except ValueError:
        pass
    return "[link omitted]"


def _safe(text, *, published=False):
    if len(text) <= org_meet_memory.MAX_CHARS:
        return org_peer_dialogue.reference_safe(text, published=published)
    # Notes may exceed the chat length limit. Apply the same screens to the
    # full text so an identifier or a qualification cannot straddle excerpts.
    try:
        store.clean(text, knowledge.MAX_BODY)
    except ValueError:
        return False
    return not (org_meet_history._PRIVATE.search(text) or org_meet_memory._PRIVATE.search(text)
                or org_meet_memory._DOMAIN.search(org_meet_memory._SOURCE_FILE.sub(" ", text))
                or org_delivery.REFERENCE.search(text) or org_peer_dialogue.reference_confidential(text, published=published))


def _item(row, fields, *, search=None, published=True):
    item = {k: row[k] for k in fields}
    for key in ("title", "body", "source", "name"):
        text = item.get(key)
        if not text:
            continue
        # Unlinked text takes the same safety screen without any URL work.
        if "://" not in text:
            if not _safe(text, published=published):
                return None
            continue
        # Screen the surrounding text independently of the approved URL syntax.
        if not _safe(_LINK.sub("link", text), published=published):
            return None
        if search is None:
            item[key] = _LINK.sub(_public, text)
            continue
        # Build the ranking projection in the same URL pass, and only once
        # a link changes. Authored text, including omission labels, is kept.
        parts, offset = [], 0
        def project(match):
            nonlocal offset
            value=_public(match)
            if parts or value!=match[0]:
                parts.extend((text[offset:match.start()], "\0" if value=="[link omitted]" else value))
                offset=match.end()
            return value
        item[key] = _LINK.sub(project, text)
        if item[key]!=text:
            parts.append(text[offset:])
            search[key]="".join(parts)
    return item


def public_guide(scope, row, *, search=None):
    """A qualified call in a public example is code. Still screen its arguments."""
    if row.get("audience") != "Studio" or row["source_note"]:
        return None
    author = scope._members.get(row["author"])
    if scope.narrow and author is None:
        author=scope.db.execute("SELECT name FROM org_members WHERE id=%s AND active=1",(row["author"],)).fetchone()
    item = dict(title=row["title"], body=row["summary"], source=row["url"],
                name=author["name"] if author else "Studio")
    check = re.sub(r"\b[A-Za-z_]\w*(?:\.\w+)+(?=\s*\()", lambda m: m[0].replace(".", " "), row["example"])
    return _item(item, tuple(item), search=search) if not check or _safe(check, published=True) else None


def _guides(scope, cards):
    # A topic hit and an exact citation must expose the same public example
    # and sanitized link. Keep eligible neighbors when a card is excluded.
    for row in cards:
        if row["kind"] == "official link":
            yield row
        elif scope and (text := public_guide(scope, row)):
            yield dict(row, url=text["source"])


def matching_guides(db, now, actor, scope, grants, query, limit, vector, *, lookahead=False):
    """The signed directory and the worker's full lookup share the same screen."""
    return org_guides.references(db, now, actor, query, limit=limit,
                                 shared=bool(grants["knowledge"]), vector=vector,
                                 project=lambda rows: _guides(scope, rows), lookahead=lookahead)


def _search_field(text):
    if "://" not in text:
        return text
    # The renderer's omitted-link label is not authored searchable content.
    # A separator also prevents concepts on opposite sides of a redaction
    # from joining into a new phrase that was never present in the source.
    def link(match):
        public = _public(match)
        return "\0" if public == "[link omitted]" else public
    return _LINK.sub(link, text)


def _projected_terms(text, *, normalized=False):
    if normalized:
        yield from client_terms._normalized_terms(text)
        return
    for part in text.split("\0"):
        yield from knowledge._terms(part)


def _visible_score(fields, terms, *, matched=None):
    """Equivalent to summing _weights for queried terms on screened fields."""
    missing, score = set(terms), 0
    for field, weight in zip(fields, (12, 8, 4)):
        if not missing:
            break
        normalized = client_terms._normalized(field)
        if not any(word in normalized for word in missing):
            continue
        for term in _projected_terms(normalized, normalized=True):
            if term in missing:
                missing.remove(term)
                if matched is not None:
                    matched.add(term)
                score += weight
    return score


def _notes(db, actor, query, vector, limit, *, ids=None, search=None):
    # The private owner's term index contains original (possibly omitted)
    # links. Even using it only for ordering lets hidden words change which
    # public record appears first. Rank the screened projection instead.
    scope, args = public_notes(db, actor=actor)
    active = f"n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND {scope}"
    if ids is not None:
        active += " AND n.id = ANY(%s::bigint[])"
        args = (*args, list(ids))
    columns = ",".join("n." + key for key in _NOTE)
    with db.stream(f"SELECT {columns} FROM org_notes n WHERE {active} ORDER BY n.created_at DESC,n.id DESC", args) as rows:
        if not query.strip():
            # Browsing does not require a ranking pass or an embedding lookup.
            for row in rows:
                fields={} if search is not None else None
                if item := _item(row, _NOTE, search=fields):
                    if fields:
                        search[item["id"]]=fields
                    yield item
            return

        topic = title_key(query[:knowledge.MAX_QUERY])
        terms = set(islice(dict.fromkeys(knowledge._terms(query[:knowledge.MAX_QUERY])), knowledge.MAX_TERMS))
        count = limit + 1
        by_title, by_score = [], []
        best_terms, best_weighted = {}, {}
        hybrid = False

        def keep(heap, entry):
            if len(heap) < count:
                heappush(heap, entry)
            else:
                heappushpop(heap, entry)

        def ranks(row, exact, score, hits, semantic=None):
            if score or semantic:
                score += 2 if row["kind"] == "core" else int(row["kind"] == "lesson")
            if semantic:
                score += round(26 * semantic[0])
            created, ident = row["created_at"], row["id"]
            return (exact, len(hits), score, created, ident), (score, created, ident, exact)

        def retain(item, exact, score, hits, semantic=None):
            item["_exact_title"] = exact
            title_rank, score_rank = ranks(item, exact, score, hits, semantic)
            entry = (title_rank, item, hits)
            keep(by_title, entry)
            weighted = (score_rank, item, hits)
            if vector:
                keep(by_score, weighted)
            if limit > 1 and len(terms) > 1:
                for term in hits:
                    if term not in best_terms or title_rank > best_terms[term][0]:
                        best_terms[term] = entry
                    if vector and (term not in best_weighted or score_rank > best_weighted[term][0]):
                        best_weighted[term] = weighted

        def improves(heap, rank):
            return len(heap) < count or rank > heap[0][0]

        from . import org_semantic
        by_ids = "n.id = ANY(%s::bigint[])"
        while batch := rows.fetchmany(knowledge.MAX_RESULTS):
            projected = [(row, [_search_field(row[k]) for k in ("title", "body", "source")])
                         for row in batch]
            # A threshold check is only a prefilter, never a semantic ranking.
            # A redacted title/body is already ineligible for its original vector.
            # Enumerate *all* possible hits, then do the same full public screen
            # before the original exact ranking. Hidden vectors cannot exhaust a
            # shortlist, and a failed prefilter cannot lose an eligible match.
            possible = set()
            if vector:
                meaning_ids = [row["id"] for row, fields in projected
                               if fields[:2] == [row["title"], row["body"]]]
                if meaning_ids:
                    candidates = org_semantic.possible_notes(db, by_ids, (meaning_ids,), vector, by_refs=True)
                    possible = set(meaning_ids) if candidates is None else candidates
            eligible = []
            for row, fields in projected:
                # A title with an omitted link has a gap, not a new exact name.
                exact = bool(topic and "\0" not in fields[0] and title_key(fields[0]) == topic)
                hits = set()
                score = _visible_score(fields, terms, matched=hits)
                meaning = row["id"] in possible
                if not (exact or score or meaning):
                    continue
                if not meaning:
                    title_rank, score_rank = ranks(row, exact, score, hits)
                    # Cutoffs are established only by screened public cards. A
                    # lexical-only candidate below both cutoffs cannot affect any
                    # result unless it improves representation of a query word.
                    # Every candidate retained for that purpose is screened too.
                    represents = limit > 1 and len(terms) > 1 and any(
                        term not in best_terms or title_rank > best_terms[term][0]
                        or vector and (term not in best_weighted or score_rank > best_weighted[term][0])
                        for term in hits)
                    if not represents and not improves(by_title, title_rank) and not (vector and improves(by_score, score_rank)):
                        continue
                if not (item := _item(row, _NOTE)):
                    continue
                if search is not None:
                    item["_search"]={k:field for k,field in zip(("title","body","source"),fields)
                                     if field!=item[k]}
                if meaning and all(item[k] == row[k] for k in ("title", "body")):
                    eligible.append((item, exact, score, hits))
                elif exact or score:
                    retain(item, exact, score, hits)
            if eligible:
                # A 2,500-character note advances at least 190 characters per
                # embedding window, plus its title. Reserve up to twenty windows
                # per eligible note so dense high matches cannot displace another
                # eligible document before the global public rank is calculated.
                similar = org_semantic.notes(db, by_ids, ([item["id"] for item, _, _, _ in eligible],),
                                             vector, len(eligible) * 2, by_refs=True)
                hybrid |= bool(similar)
                for item, exact, score, hits in eligible:
                    semantic = similar.get(item["id"])
                    if exact or score or semantic:
                        retain(item, exact, score, hits, semantic)
    ordered = [(item, hits) for _, item, hits in sorted(by_score if hybrid else by_title, reverse=True)]
    if hybrid and by_title and (best := max(by_title))[0][0]:
        exact = (best[1],best[2])
        ordered = [exact] + [entry for entry in ordered if entry[0]["id"] != exact[0]["id"]]
    # Use the same rank for omitted-word representatives as the active page.
    representatives = best_weighted if hybrid else best_terms
    candidates = [(item,hits) for _,item,hits in sorted(representatives.values(),reverse=True)]
    page = knowledge.covered_page(ordered,candidates,limit,
                                  exact=lambda item: item["_exact_title"])
    def projected(item):
        item.pop("_exact_title",None)
        if search is not None and (fields:=item.pop("_search",{})):
            search[item["id"]]=fields
        return item
    yield from (projected(item) for item,_ in page)
    # Preserve one genuine lookahead even when the last page slot was
    # replaced by a word absent from the ordinary top-ranked results.
    shown = {item["id"] for item,_ in page}
    if extra := next((item for item,_ in ordered if item["id"] not in shown),None):
        yield projected(extra)


def release(scope, key):
    """Current Studio-wide metadata under the signed worker's existing tools grant."""
    ident, _ = release_parts(key)
    if (scope and not scope.owner and scope.direction and org_peer_access.active(scope.db)
            and (grant := resources._token(scope.db, scope, "tools"))):
        rows = _board(scope, {"tools": grant, "knowledge": None}, "", reference=ident)["tools"]
        for row in rows:
            if row["release"] == key:
                return row
    raise store.Conflict("This release is no longer available.")


def _board(scope, grants, query, *, reference=None, author=None, adopters=None, search=None, kinds=None):
    terms = set(islice(dict.fromkeys(knowledge._terms(query)), knowledge.MAX_TERMS))
    topic = title_key(query)
    found = {"tools": [], "contributions": []}
    formats = board_formats(kinds, grants)
    if not formats:
        return found

    # Project today's audience, parent, author, version and validation history.
    # fetch() would read the executable artifact.
    if len(formats)==len(BOARD_KINDS):
        formats = None
    board = org_peers.Board(scope, references=True, reference=reference, author=author,formats=formats,
                            collect_adopters=adopters is not None)
    for row in board.records.values():
        if (row["kind"] != "contribution" or row["state"] != "active"
                or row["audience"] != "studio" or row.get("oversight")):
            continue
        parent = board.records.get(row["target"])
        if (not parent or parent["kind"] != "opportunity" or parent["state"] not in ("open", "claimed", "closed")
                or parent["audience"] != "studio" or board.circles[parent["id"]] or board.circles[row["id"]]):
            continue
        if row["format"] == "tool" and grants["tools"]:
            category, fields = "tools", (*_CONTRIBUTION, "fingerprint")
        elif row["format"] in ("note", "recipe") and grants["knowledge"]:
            category, fields = "contributions", _CONTRIBUTION
        else:
            continue
        rank={} if query or search is not None else None
        item = _item(row, fields, search=rank)
        if not item:
            continue
        if category == "tools":
            item.update(release=release_key(item["id"], item["version"]), state="approved")
        if row.get("skill"):
            item["skill"] = True
        rank = rank or {}
        text = " ".join(rank.get(k,item[k]) for k in ("title", "body", "source", "name"))
        score = len(terms.intersection(_projected_terms(text))) if terms else 0
        title = rank.get("title",item["title"])
        exact = bool(topic and "\0" not in title and title_key(title) == topic)
        if exact or score or not query:
            if rank and search is not None:
                search[item.get("release", item["id"])] = rank
            if adopters is not None:
                adopters[row["id"]] = board.independent_adopters(row)
            found[category].append((exact, exact and not item["contested"], score,
                                    item["recommended"], item["id"], item))
    return {key: [r[-1] for r in sorted(rows, reverse=True)] for key, rows in found.items()}


def cited_note(db, actor, key):
    if not key.startswith("knowledge:") or (ref := int(key.split(":")[1])) >= 2**63:
        return []
    where, args = public_notes(db, actor=actor)
    row = db.execute(f"""SELECT n.* FROM org_notes n WHERE n.id=%s AND n.withdrawn_at IS NULL
                     AND n.superseded_by IS NULL AND {where}""", (ref, *args)).fetchone()
    return [item] if row and (item := _item(row, _NOTE)) else []


def cited(db, now, actor, scope, grants, key):
    """Open one current public card. A missing citation never becomes a topic search."""
    if key.startswith("peer:"):
        try:
            return {"tools": [release(scope, key)]} if grants["tools"] else {}
        except store.Conflict:
            return {}
    family, value, *_ = key.split(":")
    ref = None if family == "starter" else int(value)
    if ref is not None and (ref >= 2**63 or not grants["tools" if family == "tool" else "knowledge"]):
        return {}
    if family in ("starter", "guide"):
        rows = org_guides.references(db, now, actor, key, shared=bool(grants["knowledge"]), citation=key)
        rows = list(_guides(scope, rows))
        return {"guides": rows} if rows else {}
    if family == "knowledge":
        return {"notes": cited_note(db, actor, key)}
    if family == "report":
        from . import org_field_reports
        rows = org_field_reports.matches(scope, "", reference=ref)
        return {"lessons": rows} if rows else {}
    group = "tools" if family == "tool" else "contributions"
    rows = _board(scope, grants, "", reference=ref)[group]
    expected = "recipe" if family == "method" else family
    return {group: [row for row in rows if row["id"] == ref and row["format"] == expected]}


def page(db, now, actor, query, *, limit=6, vector=None):
    """One read-only, repeatable projection. Keep complete items from each category."""
    return _page(db, now, actor, query, *_access(db, now, actor, scoped=True), limit=limit, vector=vector)


def _page(db, now, actor, query, scope, grants, *, limit, vector):
    limit = store.integer(limit, 1, 20, "reference count")
    query = store.clean(query, knowledge.MAX_QUERY, "search", optional=True)
    topic = query.removeprefix("@guides:").strip()
    result = dict(notes=[], contributions=[], tools=[], truncated=False)
    if key := citation(topic):
        exact = dict(result, **cited(db, now, actor, scope, grants, key))
        return exact if len(encode(exact).encode()) <= _LIMIT else dict(result, truncated=True)
    notes = _notes(db, actor, topic, vector, limit) if grants["knowledge"] else ()
    with closing(notes) if grants["knowledge"] else nullcontext():
        candidates = dict(notes=notes, **_board(scope, grants, topic))
        if grants["knowledge"]:
            from . import org_field_reports
            reports = org_field_reports.matches(scope, query, limit+1, vector=vector)
            if reports:
                candidates["lessons"] = reports
                result["lessons"] = []
        guides = matching_guides(db, now, actor, scope, grants, query, limit, vector, lookahead=True)
        if guides:
            # Keep complete cards, balanced with field reports from actual members.
            candidates = dict(guides=guides, **candidates)
            result["guides"] = []
        for group in zip_longest(*(islice(rows, limit + 1) for rows in candidates.values())):
            for key, item in zip(candidates, group):
                if item is not None:
                    result[key].append(item)
                    if len(result[key]) > limit or len(encode(result).encode()) > _LIMIT:
                        result[key].pop()
                        result["truncated"] = True
    return result


def record(db, now, actor, signed, page, *, purpose):
    """Record the separately authenticated selector in the page transaction.

    Managers inspect the original signature. A mail, query or delivery packet
    must never be stored here. Rechecks can have fresh serials and nonces.
    """
    return _record(db, actor, signed, page, *_access(db, now, actor, scoped=True), purpose=purpose)


def _record(db, actor, signed, page, scope, grants, *, purpose):
    data = signed.get("data") if isinstance(signed, dict) else None
    if (not isinstance(data, dict) or set(signed) != org_arrivals._FIELDS | {"signature"}
            or signed["action"] != "reference-search" or signed["invitation"]
            or scope and scope._arrivals.get(actor) != (signed["identity"], signed["reference"], "placed")
            or purpose != PURPOSE or set(data) != {"selector", "purpose"} or data["purpose"] != purpose
            or not org_arrivals._hex(data["selector"], 64)):
        raise ValueError("Sign only the reference selector and its purpose.")
    groups = {"knowledge": dict(notes=page["notes"], contributions=page["contributions"]),
              "tools": page["tools"]}
    counts = dict(knowledge=len(page["notes"]) + len(page["contributions"]), tools=len(page["tools"]))
    for category in ("guides","lessons"):
        if grants["knowledge"] and page.get(category):
            groups["knowledge"][category] = page[category]
            counts["knowledge"] += len(page[category])
    if any(counts[key] and not grants[key] for key in groups):
        raise store.Conflict(resources._CHANGED)
    events = {}
    for key, items in groups.items():
        if grants[key]:
            operation = digest(["reference-search", grants[key], data["selector"], items])
            if key == "tools":
                label = "description" if counts[key] == 1 else "descriptions"
                summary = f"Read {counts[key]} {label} in Tools & skills."
            else:
                summary = f"Read {counts[key]} shared references."
            events[key] = resources._record(db, scope, key, signed, purpose, summary, items, operation=operation)
    return events


def history(db, now, actor, query, *, limit, vector, intent, checking):
    # The page, binding and verified selector receipt belong to one current
    # read snapshot. Standalone calls above still establish fresh authority.
    scope, grants = _access(db, now, actor, scoped=True)
    result = _page(db, now, actor, query, scope, grants, limit=limit, vector=vector)
    binding = _binding(scope, grants)
    if not checking:
        _record(db, actor, intent, result, scope, grants, purpose=PURPOSE)
    return dict(library=result, binding=binding)
