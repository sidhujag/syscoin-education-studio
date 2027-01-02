"""One local discovery page. A result identifies a source, never a permission to use it."""
from contextlib import ExitStack, closing
from dataclasses import dataclass
from itertools import islice

from . import agent_history, agent_store, app_discovery, app_semantics, org_agent_library as library
from . import org_apps, org_arrival_mail, org_field_reports, org_library_view as owner
from . import org_people, org_people_view, org_store as store


_BOARD = {"method", "tool", "note"}
_REFERENCES = {"note", "guide", "method", "tool", "solution"}
_KINDS = _REFERENCES | {"person", "app", "operation"}
_HYBRID = 1 << 52
_POSITION = 1 << 24
_PAGE = 12
_RESTART = "Search order changed. Start again from the first page."


def _binding(ctx, intent, kinds):
    if ctx.owner:
        return ("owner",)
    if ctx.human:
        rooms = org_people.channels(ctx.db, ctx.actor)
        if not rooms or not org_people.names(ctx.db, [ctx.actor]):
            raise PermissionError()
        return ctx.actor, sorted((r["id"], r["revision"], r["joined_after"]) for r in rooms)
    # The ingress verifies both signatures and the exact outer serial. Keep
    # the same placement, shared-work consent and grants across model work.
    row = org_apps.placement(ctx.db, ctx.actor)
    if (not ctx.agent or not row or row["id"] != ctx.row["id"] or not intent
            or intent.get("identity") != ctx.row["identity"]
            or any(intent.get(k) != row[k] for k in ("public_key", "reference"))):
        raise PermissionError()
    if not kinds.difference(("app", "operation")):
        return ctx.actor, row["id"], None
    try:
        shared = library.binding(ctx.db, ctx.now, ctx.actor)
    except store.Conflict:
        # Current-context-only limits Studio reads. An independently authorized
        # app listing still comes from the ingress's fresh access check.
        shared = None
    return ctx.actor, row["id"], shared


def _operation_id(app, name):
    # App identifiers contain no colon. Keep a readable exact lookup where
    # possible, and a disjoint short key for long names or library citations.
    key = f"{app}:{name}"
    if len(key) <= 160 and key == key.strip() and not library.citation(key) and "join1_" not in key:
        try:
            return agent_store.text(key, 640)
        except ValueError:
            pass
    return "op@" + agent_store.digest([app, name])[:32]


def _directory(ctx, listings, kinds, *, scope=None):
    if "person" in kinds:
        people = (org_arrival_mail._contacts(ctx.db, store.member(ctx.db, ctx.actor)) if ctx.agent
                  else org_people_view._members(ctx.db))
        eligible = {}
        if ctx.agent and scope:
            # Match signed Chat contacts, including its exact current
            # placement and visible-manager mask. Reuse the existing
            # library scope; no independent authority or private preference.
            from . import org_coord_events
            placed = org_coord_events.placements(ctx.db, people, scope, capture=True)
            eligible = {item["id"]:item for item in org_arrival_mail._eligible_contacts(
                people, {key:scope.seat(key).grant for key in placed}, ctx.actor)}
        for person in people.values():
            row=dict(kind="person", id=person["id"], title=person["name"], description=person["role"])
            if ctx.agent and "joined_at" in person:
                row["joined_at"]=person["joined_at"]
            if current := eligible.get(person["id"]):
                row.update({key:current[key] for key in
                            ("rank", "sector", "relation", "manager") if key in current})
                row["_search_terms"]=" ".join(current[key] for key in ("rank","sector","relation"))
            yield row
    if not kinds.intersection(("app", "operation")):
        return
    for profile in listings:
        # Never enumerate a remote provider. Disabled apps can be found by an
        # allowed name, but only enabled apps disclose individual operations.
        base = dict(app=profile["id"], name=profile["name"], revision=profile["revision"],
                    enabled=profile["enabled"], provider=profile.get("provider", "Studio"),
                    native=bool(profile.get("native", "_tools" in profile)))
        tools = {row["name"]: row for row in profile.get("_tools", ())}
        names = dict.fromkeys((*profile.get("_operations", ()), *tools))
        if "app" in kinds:
            yield dict(base, kind="app", id=base["app"], title=base["name"],
                       description=profile["description"], _operations=tuple(names))
        if "operation" in kinds and base["enabled"]:
            for name in names:
                tool = tools.get(name, {})
                row = dict(base, kind="operation", id=_operation_id(base["app"], name), operation=name,
                           title=tool.get("title") or name, description=tool.get("description") or base["name"])
                if tool.get("version"):
                    row["version"] = tool["version"]
                yield row


def _card(key, title, body, source="", byline="", status="reference"):
    family = key.partition(":")[0]
    kind = {"knowledge": "note", "report": "solution", "starter": "guide", "peer": "tool"}.get(family, family)
    return dict(kind=kind, id=key, reference=key, title=title, source=source, byline=byline,
                description=owner._summary(body),
                status="unverified" if kind == "solution" else status)


def _contribution(card, row):
    # These counters come from the live peer board, not activity or private inventory.
    if "author" in row or "actor" in row:
        card.update(author=row.get("author", row.get("actor")), version=str(row["version"]),
                    checks=row["checks"], uses=row["uses"])
    if row.get("skill"):
        card["skill"] = True
    if "release" in row:
        card.update(release=row["release"], state=row["state"])
    return card


def _worker_card(group, row, scope):
    key = library.reference_key(group, row)
    if group == "guides":
        if row["kind"] == "official link":
            return _card(key, row["title"], row["summary"], row["url"], "Starter library")
        if text := library.public_guide(scope, row):
            return _card(key, text["title"], text["body"], text["source"], text["name"])
        return
    if group in ("notes", "lessons"):
        return _card(key, row["title"], row["body"], row.get("source", row.get("topic", "")), row.get("name", ""))
    return _contribution(_card(key, row["title"], row["body"], row["source"], row["name"],
                               owner.method_status(row)), row)


def _rank_projection(card, fields):
    # Display and receipt keep the human-readable omissions. Rank only the
    # screened source text, before the renderer inserts its own words.
    if "title" in fields or "body" in fields:
        card["_search"]={"title":fields["title"]} if "title" in fields else {}
        if "body" in fields:
            card["_search"]["description"]=owner._summary(fields["body"])
    return card


def _rank_card(card):
    return dict(card,**card["_search"]) if card.get("_search") else card


def _published(ctx, query, kinds, vector, *, board_only=False, author=None, adopters=None, access=None):
    """Use current library projections. Do not open history, speech or a tool artifact."""
    db, now, actor = ctx.db, ctx.now, ctx.actor
    key = library.citation(query)
    if ctx.owner:
        scope = owner._scope(db, now)
        entries = (owner._contributions(scope, "", "", None, author=author, categories=kinds) if scope else ()) if board_only and not key else owner._entries(db, now, scope, "", key, categories=kinds)
        for row in entries:
            if not key or row["key"] == key:
                card = _card(row["key"], row["title"], row["summary"], row["source"], row["byline"], row["status"])
                if card["kind"] in kinds:
                    fields=row.get("_search",{})
                    yield _rank_projection(_contribution(card,row),fields), None, row, fields
    elif ctx.agent:
        scope, grants = access if access is not None else library._access(db, now, actor, scoped=True)
        board_search, note_search={},{}
        with ExitStack() as stack:
            if key:
                groups = library.cited(db, now, actor, scope, grants, key)
            else:
                # The signed library's source readers allow a compact page of
                # titles without loading a conversation or sending full bodies.
                groups = {}
                if kinds.intersection(("method", "note", "tool")):
                    groups = library._board(scope, grants, "", author=author, adopters=adopters, search=board_search, kinds=kinds)
                if not board_only and grants["knowledge"] and "note" in kinds:
                    groups["notes"] = stack.enter_context(closing(library._notes(db, actor, query, vector, 100, search=note_search)))
                if not board_only and grants["knowledge"] and "solution" in kinds:
                    groups["lessons"] = org_field_reports.matches(scope, query, 100, vector=vector)
                if not board_only and "guide" in kinds:
                    groups["guides"] = library.matching_guides(db, now, actor, scope, grants, query, 100, vector)
            for group, rows in groups.items():
                for row in rows:
                    card = _worker_card(group, row, scope)
                    if card and card["kind"] in kinds:
                        ident = row.get("release", row.get("id"))
                        fields=(note_search if group=="notes" else board_search).get(ident,{}) if group in ("notes","tools","contributions") else {}
                        if group=="guides" and not row["url"].startswith("https://"):
                            # A validated guide URL always has this scheme; a
                            # rendered omission cannot stand for a source word.
                            fields={"source":""}
                        yield _rank_projection(card,fields), group, row, fields


def _sources(ctx, listings, kinds, query, author, vector=None):
    """Use only eligible public rows; author is a filter, not a new grant."""
    key = library.citation(query)
    find_people = "person" in kinds and not key and not author and not ctx.human
    refs = kinds & (_BOARD if author else _REFERENCES)
    access = library._access(ctx.db, ctx.now, ctx.actor, scoped=not find_people) if ctx.agent and (refs or find_people) else None
    rows = [] if key or author else list(_directory(ctx, listings, kinds, scope=access[0] if access else None))
    empty_standing = dict(publications=0, checked=0, used=0, contested=0, adopters=0)
    if ctx.agent and find_people and query == ctx.actor and access and access[0]:
        # An exact own-ID read uses the same current public evidence as any
        # person result, without making the caller their own contact.
        scope = access[0]
        if scope.eligible_seat(ctx.actor):
            member = scope._members[ctx.actor]
            rows.append(dict(kind="person", id=ctx.actor, title=member["name"], description=member["role"],
                             standing=empty_standing.copy()))
    receipts, fallback = {}, []
    counts = {"guides": 0, "lessons": 0, "notes": 0}
    people = {r["id"]:r for r in rows if r["kind"] == "person"}
    evidence = {}
    adopters,groups_by_author={},{}
    if refs or find_people:
        rank = owner._ranker(library.title_key(query))
        exact_author = owner._ranker("")
        with closing(_published(ctx, query, refs | (_BOARD if find_people else set()),
                                          vector, board_only=not refs or bool(author), author=author,
                                          adopters=adopters if ctx.agent and find_people else None, access=access)) as published:
            for card, group, raw, rank_fields in published:
                if author and card.get("author") != author:
                    continue
                if group and card["kind"] in refs:
                    receipts[card["id"]] = group, raw
                entry = dict(card, key=card["id"], body=raw.get("body", ""), example=raw.get("example", ""), timestamp=0,
                             _search={("byline" if k=="name" else k):v for k,v in rank_fields.items()})
                matched = rank(entry) if group not in counts else None
                if card["kind"] in refs:
                    rows.append(card)
                    if group in counts:
                        counts[group] += 1
                        fallback.append(card)
                    elif matched:
                        fallback.append(card)
                if ctx.agent and find_people and card.get("author") in people:
                    # Count only intact publicly disclosed contributions from the
                    # same signed source projection, never owner-only review or
                    # spending records. These are evidence counts, not a score.
                    person=people[card["author"]]
                    standing=person.setdefault("standing",empty_standing.copy())
                    standing["publications"]+=1
                    standing["checked"]+=bool(card.get("checks"))
                    standing["used"]+=bool(card.get("uses"))
                    standing["contested"]+=card["status"]=="contested"
                    groups=groups_by_author.setdefault(card["author"],set())
                    groups.update(adopters.get(raw["id"],()))
                    standing["adopters"]=len(groups)
                if find_people and card["status"] in ("checked", "proven") and card.get("author"):
                    # The UI reopens a person by exact opaque ID, not the topic
                    # that first found them. Recheck the current publication.
                    if card["author"] == query:
                        matched = exact_author(entry)
                    if matched:
                        # Only the strongest three contributions can become
                        # this person's evidence. Keep source receipts with
                        # those candidates, not every match in retained history.
                        matches = evidence.setdefault(card["author"], [])
                        quality = (card["uses"], card["checks"], matched)
                        if len(matches) < 3 or quality > matches[-1][0]:
                            matches.append((quality, card, group, raw))
                            matches.sort(key=lambda entry:entry[0], reverse=True)
                            del matches[3:]
    for member, matches in evidence.items():
        # Publication already disclosed author ID and name. A peer outside
        # the directory may be discoverable by this evidence, not given a
        # role/private details or the right to DM, invoke, or manage anyone.
        best = []
        for _, card, group, raw in matches:
            best.append(card)
            if group:
                receipts[card["id"]] = group, raw
        row = people.get(member)
        if row is None:
            row = dict(kind="person", id=member, title=best[0]["byline"], description="Published contributor")
            rows.append(row)
        row["evidence"] = [{k:card[k] for k in ("reference", "title", "status", "checks", "uses", "version")}
                           for card in best]
        fallback.append(row)
    return rows, receipts, fallback, counts


def _metadata(ctx, listings, kinds, query, author):
    # Keep the bounded scoring pass streaming; person evidence is matched
    # against current full authorized records during finish, not cached.
    if not author:
        yield from _directory(ctx, listings, kinds)
    refs = kinds & (_BOARD if author else _REFERENCES)
    if refs:
        with closing(_published(ctx, query, refs, None, board_only=bool(author), author=author)) as published:
            for card, _, _, _ in published:
                if not author or card.get("author") == author:
                    yield _rank_card(card)


def _exact(row, query, title):
    return (query == row["id"] or query == row.get("release") or query == row.get("operation") or query in row.get("_operations", ())
            or title == library.title_key(row["title"]))


def _matches(rows, query, semantic, fallback):
    """Keep exact names first, then show one operation per app before its siblings."""
    title = library.title_key(query)
    exact = (r for r in rows if _exact(_rank_card(r), query, title))
    ids = (r for r in rows if r["id"] == query)
    names = (r for r in rows if r.get("operation") == query)
    distinct, siblings, seen = {}, {}, set()
    for source in (ids, names, exact):
        for row in source:
            distinct[row["kind"], row["id"]] = row
    ranked_rows=(dict(_rank_card(row),_display=row) if row.get("_search") else row for row in rows)
    for ranked in app_discovery._rank(ranked_rows, query, semantic, ()):
        key = ranked["kind"], ranked["id"]
        row=ranked.get("_display",ranked)
        if key in distinct:
            continue
        if row["kind"] == "operation":
            if row["app"] in seen:
                siblings[key] = row
                continue
            seen.add(row["app"])
        distinct[key] = row
    for row in fallback:
        distinct.setdefault((row["kind"], row["id"]), row)
    distinct.update(siblings)
    return distinct


@dataclass(frozen=True)
class Search:
    query: str
    kinds: frozenset
    cursor: int
    author: str | None
    binding: tuple
    intent: dict | None
    metadata: list | None

    def score(self, index, *, progress=None):
        """Optional CPU work outside the workspace transaction."""
        if not self.query or self.metadata is None or not app_semantics._local(index):
            return
        vector = None
        if self.intent and self.kinds.intersection(("note", "solution", "guide")):
            try:
                pair = index.query(self.query)
                app_semantics._vector(pair)
                vector = pair
            except Exception:
                return  # A failed query leaves all sources in text mode.
        scores = app_semantics.prepare(self.metadata, self.query, index, vector=vector,
                                       preload=progress is not None, progress=progress)
        return (scores, vector) if scores or vector else None

    def finish(self, ctx, listings, scores):
        if _binding(ctx, self.intent, self.kinds) != self.binding:
            raise store.Conflict("Check current access and search again.")
        if self.cursor >= _HYBRID and not scores:
            return dict(items=[], next=None, restart=_RESTART, truncated=False)
        semantic, vector = scores or ({}, None)
        key = library.citation(self.query)
        rows, receipts, fallback, counts = _sources(ctx, listings, self.kinds, self.query, self.author, vector)
        # Keep full-title matches before every other result. Preserve body
        # matches found below the short preview by the source's own index.
        unique = _matches(rows, key or self.query, semantic, fallback)
        # Pin the same authorized result order for either ranking. A lexical
        # continuation stays lexical on index warm-up, but a changed visible
        # order must restart rather than skip or repeat a result.
        prefix = (_HYBRID if scores else 0) + int(agent_store.digest(list(unique))[:7], 16) * _POSITION
        if self.cursor and self.cursor // _POSITION != prefix // _POSITION:
            return dict(items=[], next=None, restart=_RESTART, truncated=False)
        start = self.cursor % _POSITION
        items, size = [], 0
        for row in islice(unique.values(), start, start+_PAGE):
            public = {k:v for k,v in row.items() if not k.startswith("_")}
            size += len(agent_store.encode(public).encode())
            if size > 22_000:
                break
            items.append(public)
        if self.intent and (self.kinds.intersection(_REFERENCES) or any(r.get("evidence") for r in items)):
            page = dict(notes=[], contributions=[], tools=[])
            referenced = dict.fromkeys(row["reference"] for row in items if "reference" in row)
            referenced.update(dict.fromkeys(card["reference"] for row in items for card in row.get("evidence", ())))
            for ref in referenced:
                group, raw = receipts[ref]
                page.setdefault(group, []).append(raw)
            library.record(ctx.db, ctx.now, ctx.actor, self.intent, page, purpose=agent_history.PURPOSE)
        end = start + len(items)
        after = end + prefix if end < len(unique) else None
        return dict(items=items, next=after, truncated=after is not None or max(counts.values()) >= 100)


def prepare(ctx, data, listings, intent=None, *, owner_dm=None):
    """Ingress supplies the authenticated actor, verified intent and current eligible app listings."""
    org_apps.fields(data, "query", "cursor kinds author")
    author = agent_store.identifier(data["author"]) if "author" in data else None
    query = agent_store.text(data["query"], 640, empty=bool(author)).strip()
    if data["action"] != "discover" or len(data["query"]) > 160 or "join1_" in query:
        raise ValueError("Choose a search up to 160 characters.")
    kinds = data.get("kinds", list(_KINDS))
    if (not isinstance(kinds, list) or not kinds or any(not isinstance(k, str) or k not in _KINDS for k in kinds)
            or len(kinds) != len(set(kinds))):
        raise ValueError("Choose distinct discovery categories.")
    cursor = store.integer(data.get("cursor", 0), 0, 2*_HYBRID-1, "search position")
    signed = data if owner_dm is None else dict(data, owner_dm=owner_dm)
    if ctx.agent and (not isinstance(intent, dict) or intent.get("action") != "reference-search"
                      or intent.get("data") != dict(purpose=agent_history.PURPOSE, selector=agent_store.digest(signed))):
        raise ValueError("Sign the discovery selector.")
    if not ctx.agent and intent is not None:
        raise PermissionError()
    kinds = frozenset(kinds)
    if author:
        kinds &= _BOARD
    binding = _binding(ctx, intent, kinds)
    if ctx.agent and binding[-1] is None:
        kinds &= {"app", "operation"}
    metadata = None
    own = ctx.agent and query == ctx.actor and "person" in kinds and not author
    if query and not own and not 0 < cursor < _HYBRID and not library.citation(query):
        metadata, operations = [], []
        title = library.title_key(query)
        with closing(_metadata(ctx, listings, kinds, query, author)) as rows:
            for row in rows:
                if _exact(row, query, title):
                    metadata = None
                    break
                # An app with thousands of actions must not push every provider,
                # person and reference into text-only mode. Drop the entire
                # operation cohort from vector scoring first, keeping text search.
                if operations is not None and len(metadata) + len(operations) >= app_semantics._CAPACITY:
                    operations = None
                target = operations if row["kind"] == "operation" else metadata
                if target is None:
                    continue
                if len(target) >= app_semantics._CAPACITY:
                    metadata = None
                    break
                target.append({k:v for k,v in row.items() if k in
                               ("id", "app", "title", "name", "description", "revision", "version", "provider")})
        if metadata is not None and operations:
            metadata.extend(operations)
    return Search(query, kinds, cursor, author, binding, intent, metadata)
