"""Versioned internal documents and storyboards. Attached code is inert text."""

import json

from .org_store import clean, compact, event, integer


KINDS = ("brief", "proposal", "design", "storyboard", "funding")
TITLE_LIMIT = 125
BODY_LIMIT = 4500


def _story(raw):
    from . import org_storyboard
    data = json.loads(clean(raw,4800,"storyboard"))
    story = org_storyboard.normalize(data)
    selection = data.get("citation_source","prior")
    if selection not in ("prior","last_read"):
        raise ValueError("Keep prior storyboard citations or select last_read.")
    return story,selection


def story_sources(db, actor, spec, context, project, attachment, links):
    """Numbered sources follow the work unless the author chooses a new reading."""
    from . import org_projects, org_storyboard
    if spec["citation_source"] == "last_read":
        indexes = [frame.get("source",0) for frame in spec["story"]["frames"]]
        indexes.append(spec["story"].get("license_source",0))
        if (not links or max(indexes)>len(links)
                or org_storyboard._sources(compact(links))!=links):
            raise ValueError("Read the replacement sources first and check the frame references.")
        return links
    prior = None
    if spec["revision_of"]:
        prior = db.execute("""SELECT sources FROM org_work WHERE id=%s AND member_id=%s
                           AND kind='storyboard'""",(spec["revision_of"],actor)).fetchone()
    elif project.get("action")=="update" and attachment==-1:
        # A successor can create their own corrected version from an assigned,
        # delivered attachment. They cannot edit another author's private work.
        key = project["id"]
        prior = db.execute("""SELECT w.sources,w.id FROM org_projects p JOIN org_work w ON p.work_id=w.id
                           WHERE p.id=%s AND p.lead_id=%s AND w.member_id!=%s AND w.kind='storyboard'""",
                           (key,actor,actor)).fetchone()
        if prior:
            packet = context.get("my_work",{})
            items = [packet.get("inspect"),*packet.get("also_attached",[])]
            if not org_projects.confirmed(db,key,prior["id"]) or not any(
                    item and item["id"]==prior["id"] and not item.get("simulated")
                    and key in item.get("current_for",()) for item in items):
                raise ValueError("Review the current storyboard before replacing it.")
    if prior is None:
        return links
    saved = org_storyboard._sources(prior["sources"])
    if not saved and prior["sources"]!="[]":
        raise ValueError("Read the evidence again and select last_read to replace invalid citations.")
    return saved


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
    if kind == "storyboard":
        result["story"],result["citation_source"] = _story(spec["fixture"])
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
    if story := spec.get("story"):
        for frame in story["frames"]:
            for person in frame["member_ids"]:
                if not db.execute("SELECT 1 FROM org_members WHERE id=%s AND active=1",(person,)).fetchone():
                    raise ValueError("Use current team members in a storyboard.")
    key = db.execute("""INSERT INTO org_work(member_id,root,version,created_at,kind,title,body,
           source_code,ok,sources,reader,story) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
           (who["id"],root,version,now,spec["kind"],spec["title"],spec["body"],spec["source_code"],
            int(spec["ok"]) if spec["ok"] is not None else None,compact(links),reader,compact(story))).fetchone()[0]
    if not root:
        db.execute("UPDATE org_work SET root=id WHERE id=%s", (key,))
    else:
        # Retain the original request and recommendation for history, but
        # neither Aster nor the owner can answer for the replacement revision.
        db.execute("""UPDATE org_events SET resolved_at=%s WHERE attention=1 AND resolved_at IS NULL
                      AND work_id=%s AND id IN (SELECT event_id FROM org_decision_queue
                      WHERE action IN ('escalate','direct') OR (action IS NULL AND org_events.kind='delegate'))""",
                   (now,spec["revision_of"]))
    if story:
        from . import story_render
        story_render.record(db,key,story)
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
