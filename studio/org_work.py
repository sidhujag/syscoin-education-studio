"""Versioned internal documents. Attached code is inert text."""

from .org_store import clean, compact, event, integer


KINDS = ("brief", "proposal", "design", "funding")
TITLE_LIMIT = 125
BODY_LIMIT = 4500


def _required_text(value, limit, label):
    # Preserve the full plain-text and private-data checks. Only the two
    # missing fields need a distinct diagnostic from the length limit.
    text = clean(value, limit, label, optional=True)
    if not text:
        raise ValueError(f"The {label} is empty.")
    return text


def prepare(spec, observation):
    """Validate a new document."""
    kind = spec["kind"]
    if not kind:
        return None
    if kind not in KINDS:
        raise ValueError("Unknown work type.")
    result = {"kind":kind, "title":_required_text(spec["title"],TITLE_LIMIT,"work title"),
              "body":_required_text(spec["body"],BODY_LIMIT,"work description"),
              "revision_of":integer(spec["revision_of"],0,2**63-1,"previous work ID"),
              "source_code":clean(spec["code"],9000,"code",optional=True), "ok":None}
    if kind == "funding" and (result["source_code"] or spec.get("fixture","").strip()):
        raise ValueError("Use plain text for a funding plan.")
    return result


def save(db, now, who, spec, links, reader=""):
    if not spec:
        return None
    version, root = 1, None
    if spec["revision_of"]:
        prior = db.execute("SELECT * FROM org_work WHERE id=%s AND member_id=%s",
                           (spec["revision_of"],who["id"])).fetchone()
        if not prior:
            raise ValueError("Only an author can revise their work.")
        if (prior["kind"]=="funding") != (spec["kind"]=="funding"):
            raise ValueError("Keep a funding plan separate from other work.")
        version, root = prior["version"]+1, prior["root"]
        if db.execute("SELECT 1 FROM org_work WHERE root=%s AND version>=%s", (root,version)).fetchone():
            raise ValueError("Use the latest revision.")
    key = db.execute("""INSERT INTO org_work(member_id,root,version,created_at,kind,title,body,
           source_code,ok,sources,reader) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
           (who["id"],root,version,now,spec["kind"],spec["title"],spec["body"],spec["source_code"],
            int(spec["ok"]) if spec["ok"] is not None else None,compact(links),reader)).fetchone()[0]
    if not root:
        db.execute("UPDATE org_work SET root=id WHERE id=%s", (key,))
    else:
        # Retain the original request and recommendation for history, but
        # neither Aster nor the owner can answer for the replacement revision.
        db.execute("""UPDATE org_events SET resolved_at=%s WHERE attention=1 AND resolved_at IS NULL
                      AND work_id=%s AND id IN (SELECT event_id FROM org_decision_queue
                      WHERE action IN ('escalate','direct') OR (action IS NULL AND org_events.kind='delegate'))""",
                   (now,spec["revision_of"]))
    event(db,now,who["id"],"work",spec["title"],spec["body"],work_id=key,sources=links)
    return key


def attachment(db, context, choice, produced):
    """Resolve one explicit destination against the exact revisions shown to this author."""
    integer(choice,-1,2**63-1,"attachment")
    if not choice:
        return None
    if choice == -1:
        if not produced:
            raise ValueError("Save a deliverable before attaching it.")
        return produced
    if choice not in context["my_work"]["revisable_ids"] or not db.execute("""
            SELECT 1 FROM org_work w WHERE w.id=%s AND w.member_id=%s
            AND NOT EXISTS (SELECT 1 FROM org_work newer WHERE newer.root=w.root AND newer.version>w.version)
            AND NOT EXISTS (SELECT 1 FROM org_simulated_work s WHERE s.id=w.id)""",
            (choice,context["you"]["id"])).fetchone():
        raise ValueError("Choose one of your own current, available revisions.")
    return choice
