"""Owner's read-only view of material published to the whole Studio."""
from datetime import datetime, timezone
from heapq import nlargest
from itertools import islice

from . import org_agent_library as library, org_guides, org_knowledge as knowledge
from . import org_peer_access as access, org_peers, org_store as store
from .agent_store import digest


_PAGE = 20
_CARD = ("key", "kind", "title", "summary", "byline", "scope", "timestamp", "source", "task_key", "status", "published")
_TEXT = ("title", "body", "source", "name")


def _summary(body):
    # A 180-codepoint preview needs at most 91 complete words: even
    # one-codepoint words separated by spaces then occupy 181 codepoints.
    # split's last part is the unprocessed remainder, not another full word.
    words = body.split() if len(body) <= 180 else body.split(None, 91)
    if len(words) > 91:
        words.pop()
    summary = " ".join(words)
    return summary if len(summary)<=180 else summary[:179].rstrip()+"…"


def _entry(key, kind, text, at, *, scope="Studio", status="reference", task_key="",
           version="", checked="", revision=0, example="", published=False, search=None):
    item = dict(key=key, kind=kind, title=text["title"], byline=text["name"],
                summary=_summary(text["body"]),
                body=text["body"], source=text["source"], scope=scope, timestamp=int(at),
                status=status, task_key=task_key, version=version, revision=revision,
                published=published, checked=checked, example=example, evidence=[], checks=0, uses=0,
                local_checks=0, local_uses=0)
    if search:
        item["_search"]={("byline" if k=="name" else k):v for k,v in search.items()}
    return item


def _evidence(board, row, item):
    checks, uses, objections = board._validators(row)
    # Count distinct independent operators separately from the members under
    # the same or an unverified operator. Multiple members can share a host.
    local = {u for u in checks if not board.scope.independent(row["actor"], u)}
    item.update(checks=row["checks"], uses=row["uses"], local_checks=len(local),
                local_uses=len(local & uses))
    # Preserve a visible, still-contested objection even after many newer
    # successes. A withdrawn challenge can hold a method but never expose text.
    recent = item["evidence"]
    outstanding = bool(objections)
    for key in reversed(board.feedback.get(row["id"], ())):
        e = board.records[key]
        if e["state"]!="active" or e["audience"]!="studio" or board.circles[key]:
            continue
        objection = e["actor"] in objections and e["result"] in ("fail","rejected","stopped")
        if len(recent)==6 and not objection:
            continue
        if text := library._item(e, ("name", "title", "body")):
            if len(recent)==6:
                recent.pop()
            recent.append(dict(result=e["result"], independent=e["independent"], title=text["title"],
                               timestamp=e["created"], byline=text["name"], body=text["body"]))
            outstanding = outstanding and not objection
            if len(recent)==6 and not outstanding:
                break


def method_status(row):
    """Independent operator use, local checks and objections have different weight."""
    if row.get("release", "").startswith(("wasm:", "skill:")):
        return "reference"
    return ("contested" if row["contested"] else "proven" if row["uses"] else
            "checked" if row["checks"] else "local" if row["local_checks"] else "untested")


def studio_audience(board, row):
    """The current opportunity and the exact contribution must both be Studio-wide."""
    parent = board.records.get(row["target"])
    return (parent and parent["kind"]=="opportunity" and parent["state"] in ("open","claimed","closed")
            and all(r["audience"]=="studio" and not board.circles[r["id"]] for r in (row, parent)))


def _registry(scope, *, key="", author=None):
    for row, search, _ in library.registry(scope, key=key, author=author):
        item = _entry(row["release"], "tool", row, row["created"], revision=row["version"],
                      version=str(row["version"]), published=True, search=search)
        item.update(author=row["actor"], release=row["release"], state=row["state"])
        if row.get("skill"):
            item["skill"] = True
        yield item


def _contributions(scope, kind, detail, ref, *, author=None, categories=None):
    # This projection checks the actual author, parent and current objective.
    # It never fetches a tool or materializes unrelated tasks and invitations.
    # Older written recipes are unreviewed references. Keep their original
    # citation keys while including them with notes in the owner library.
    selected = ("note", "method") if kind == "writing" else (kind,)
    if not kind or kind == "contested":
        selected = categories
    formats = library.board_formats(selected)
    if not formats:
        return
    if ref is None and "tool" in formats and kind != "contested":
        yield from _registry(scope, author=author)
    if len(formats)==len(library.BOARD_KINDS):
        formats = None
    board = org_peers.Board(scope, references=True, reference=ref, author=author,formats=formats)
    for row in board.records.values():
        if row["kind"]!="contribution" or row["state"]!="active":
            continue
        category = library.BOARD_KINDS.get(row["format"])
        if not category or (selected is not None and category not in selected):
            continue
        if kind=="contested" and not row["contested"]:
            continue
        key = library.reference_key("contributions", row)
        if detail and detail!=key:
            continue
        if not studio_audience(board, row):
            continue
        search={}
        text = library._item(row, _TEXT, search=search)
        if not text:
            continue
        item = _entry(key, category, text, row["created"], status=method_status(row), task_key=f"peer:{row['target']}",
                      revision=row["version"], version=str(row["version"]), published=row.get("published", False), search=search)
        item.update(author=row["actor"], checks=row["checks"], uses=row["uses"])
        if category == "tool":
            item.update(release=library.typed_key("peer", row["id"], row["version"]), state="approved")
        if row.get("skill"):
            item["skill"] = True
        if detail:
            _evidence(board, row, item)
        yield item


def _notes(db, family, ref):
    # Only public, current publications. Meeting fragments and restricted
    # project text remain in their own audience-checked views.
    if family!="report":
        where, args = library.public_notes(db)
        if ref:
            where += " AND n.id=%s"
            args += (ref,)
        for row in db.execute(f"""SELECT n.id,n.title,n.body,n.source,n.created_at,
            CASE WHEN a.author='owner' THEN 'Owner' ELSE coalesce(m.name,'Studio') END name
            FROM org_notes n LEFT JOIN org_authors a ON a.note_id=n.id
            LEFT JOIN org_members m ON m.id=a.author
            WHERE n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND {where}""", args):
            search={}
            if text := library._item(row, _TEXT, search=search):
                yield _entry(library.reference_key("notes", row), "note", text, row["created_at"], search=search)
    if family!="knowledge" and access.installed(db, "org_field_reports"):
        # Explicitly published field reports outlive a goal change.
        for row in db.execute("""SELECT f.id,f.title,f.body,f.topic AS source,e.name,f.created
                FROM org_field_reports f JOIN org_peer_entries e ON e.id=f.id
                WHERE f.withdrawn IS NULL AND e.state='active' AND e.kind='lesson'
                AND e.audience='studio' AND e.circle='{}'""" + (" AND f.id=%s" if ref else ""), (ref,) if ref else ()):
            search={}
            if text := library._item(row, _TEXT, search=search):
                yield _entry(library.reference_key("lessons", row), "note", text, row["created"], scope="Field report", search=search)


def _guides(db, now, scope, ref):
    cards = org_guides._visible(db, None, now, key=ref) if scope else org_guides._official(now, db)
    for row in cards:
        if row["kind"]=="official link":
            if ref:
                continue
            text = dict(title=row["title"], body=row["summary"], source=row["url"], name="Starter library")
            checked = row["checked"] if row["checked"]!="unknown" else ""
            at = datetime.fromisoformat(checked).replace(tzinfo=timezone.utc).timestamp() if checked else 0
            yield _entry(library.reference_key("guides", row), "guide", text, at,
                         scope="Public guide", version=row["version"], checked=checked, example=row["example"])
        else:
            search={}
            text=library.public_guide(scope,row,search=search)
            if not text:
                continue
            # Member guide edits reuse the same row. Pin a citation to
            # the published revision, including a still-approved fallback.
            yield _entry(library.reference_key("guides", row), "guide", text, row["updated"],
                         revision=row["revision"], example=row["example"], search=search)


def _entries(db, now, scope, kind, detail, *, categories=None):
    family = detail.partition(":")[0]
    if detail.startswith(library.RELEASES):
        if not scope or kind not in ("", "tool", "contested") or categories is not None and "tool" not in categories:
            return
        family, ident, _ = library.release_parts(detail)
        if family == "peer":
            for item in _contributions(scope, kind, f"tool:{ident}", ident, categories=categories):
                if item.get("release") == detail:
                    yield dict(item, key=detail)
        elif kind != "contested":
            yield from _registry(scope, key=detail)
        return
    ref = None
    if detail and family!="starter":
        ref = int(detail.split(":")[1])
        if ref>=2**63:
            return
    if scope:
        if kind!="guide" and (not detail or family in library.BOARD_KINDS.values()):
            yield from _contributions(scope, kind, detail, ref, categories=categories)
        if (kind in ("", "note", "writing") and (not detail or family in ("knowledge", "report"))
                and (categories is None or categories.intersection(("note", "solution")))):
            notes_family = family
            if not detail and categories is not None:
                if "note" not in categories:
                    notes_family = "report"
                elif "solution" not in categories:
                    notes_family = "knowledge"
            yield from _notes(db, notes_family, ref)
    if (kind in ("", "guide") and (not detail or family in ("starter", "guide"))
            and (categories is None or "guide" in categories)):
        yield from _guides(db, now, scope if family!="starter" else None, ref)


def _ranker(query):
    """Prepare lexical terms once for the caller's current reference search."""
    terms = set(islice(dict.fromkeys(knowledge._terms(query)), knowledge.MAX_TERMS)) if query else set()

    def rank(item):
        exact = score = 0
        if query:
            search=item.get("_search",{})
            title = library.title_key(search.get("title",item["title"]))
            exact = "\0" not in title and title==query
            # Stopword-only titles and punctuation can still match a
            # displayed title, but cannot gain any lexical field score.
            if terms:
                for field, weight in (("title", 4), ("byline", 3), ("source", 2), ("body", 1), ("example", 1)):
                    text = search.get(field,item[field])
                    if text:
                        score += weight * len(terms.intersection(library._projected_terms(text)))
            if not exact and not score and query not in title:
                return None
        return exact, score, item["timestamp"], item["key"]

    return rank


def _rank(entries, query):
    rank = _ranker(query)
    for item in entries:
        if match := rank(item):
            yield match, item


def _scope(db, now):
    if access.active(db):
        scope = access.Scope(db, now, "owner", owner=True, read_only=True)
        if scope.enabled and scope.direction:
            return scope


def _detail(db, now, scope, key, *, required=True):
    if library.valid_key(key):
        for row in _entries(db, now, scope, "", key):
            if row["key"] == key:
                revision = f"Revision {row['revision']}" if row["revision"] else row["version"]
                # Keep the visible title on one line without creating a tag.
                parts = (key, row["title"], revision)
                line = " · ".join(" ".join(p.split()) for p in parts if p)
                row.pop("_search",None)
                return dict(row, citation=line.replace("@", "＠"))
    if required:
        raise store.Conflict("This reference is no longer available.")


def _release_detail(db, now, scope, key):
    """Team approval and availability as a shareable Knowledge reference are separate."""
    from . import org_team_board

    if not library.valid_key(key) or not (team := org_team_board.release_card(scope, key)):
        raise store.Conflict("This tool version is no longer available.")
    approved = team["state"] == "approved"
    row = _detail(db, now, scope, key, required=False) if approved else None
    if row is None:
        # Keep the current Team record inspectable without exposing screened
        # text, individual reports or a citation for a missing reference.
        text = dict(title=team["title"], body="", source="", name=scope._members[team["author"]]["name"])
        row = _entry(key, "tool", text, team["updated"], version=str(team["version"]), revision=team["version"])
        row.update(author=team["author"], release=key, state=team["state"], citation="")
        if approved:
            row.update(checks=team["checks"], uses=team["uses"], published=True)
            row["status"] = method_status(dict(row, contested=team["contested"]))
        if team["kind"] == "skill":
            row["skill"] = True
    row.update(reviewer=team["reviewer"], reviewer_name=scope._members.get(team["reviewer"], {}).get("name", ""),
               reviews_left=team["reviews_left"], runs=team["runs"], reusers=team["reusers"])
    return row


def valid_citations(rows):
    return (isinstance(rows, list) and 1 <= len(rows) <= 8
            and all(isinstance(c, dict) and set(c)=={"key", "status"}
                    and isinstance(c["key"], str) and library.valid_key(c["key"])
                    and c["status"] in ("reference","untested","contested","local","checked","proven")
                    for c in rows)
            and len({c["key"] for c in rows}) == len(rows))


def check_citations(db, now, body, rows):
    """Check only references inserted by the composer, inside the send transaction.

    Return the owner's own wording for implicit group routing. A cited name is
    neither a new recipient nor a reason to change access to the reference.
    """
    if not isinstance(body, str) or len(body.strip())>1200 or not valid_citations(rows):
        raise ValueError("Check the message and its knowledge references.")
    scope = _scope(db, now)
    lines = body.splitlines()
    present = {line.strip() for line in lines}
    citations = set()
    for receipt in rows:
        row = _detail(db, now, scope, receipt["key"])
        if row["status"]!=receipt["status"] or row["citation"] not in present:
            raise store.Conflict("Review this reference.")
        citations.add(row["citation"])
    return "\n".join(line for line in lines if line.strip() not in citations)


def _card(row):
    card = {key: row[key] for key in _CARD}
    if "release" in row:
        card.update(release=row["release"], state=row["state"], revision=row["revision"], version=row["version"])
        if row["release"].startswith("peer:"):
            card.update(checks=row["checks"], uses=row["uses"])
    if row.get("skill"):
        card["skill"] = True
    return card


def page(db, now, *, search="", kind="", before="", item="", limit=_PAGE):
    """A cursor or saved key only selects among references still visible now."""
    limit = store.integer(limit, 1, _PAGE, "library page size")
    if kind not in ("", "method", "tool", "note", "writing", "guide", "contested"):
        raise ValueError("Choose a library category.")
    query = library.title_key(store.clean(search, 240, "search", optional=True))
    if any(not isinstance(s, str) or len(s)>80 for s in (before, item)):
        raise ValueError("Check the library selection.")
    scope = _scope(db, now)
    if item:
        detail = _release_detail if item.startswith(library.RELEASES) else _detail
        return dict(items=[], before="", item=detail(db, now, scope, item))
    # Accept either the key or the full plain-text citation copied from Studio.
    cited = library.citation(query)
    if cited and not before:
        rows = [r for r in _entries(db, now, scope, kind, cited) if r["key"]==cited]
        return dict(items=[_card(r) for r in rows], before="", total=len(rows),
                    disputed=sum(r["status"]=="contested" for r in rows))

    scope_key = [scope.goal, scope.epoch] if scope else None
    def cursor(key):
        return digest([scope_key, query, kind, key])[:24] + ":" + key

    start = None
    if before:
        key = before.partition(":")[2]
        if before==cursor(key) and library.valid_key(key):
            current = _rank(_entries(db, now, scope, kind, key), query)
            start = next((order for order, _ in current if order[-1]==key), None)
        if start is None:
            raise store.Conflict("Refresh the library to see current references.")
    total = disputed = 0
    def eligible():
        nonlocal total, disputed
        for order, row in _rank(_entries(db, now, scope, kind, ""), query):
            total += 1
            disputed += row["status"] == "contested"
            if not start or order<start:
                yield order, row
    rows = nlargest(limit+1, eligible(), key=lambda pair: pair[0])
    items = [_card(row) for _, row in rows[:limit]]
    return dict(items=items, before=cursor(items[-1]["key"]) if len(rows)>limit else "",
                total=total, disputed=disputed)
