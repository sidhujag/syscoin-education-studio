"""One scoped, read-only observation for a signed private owner reply."""
from . import org_conversation, org_delivery, org_meet_history, org_personal
from . import org_peer_dialogue as dialogue, org_peer_resources, org_project_sources, org_review_links
from . import org_public_support, org_store as store, org_worklog
from .agent_store import digest, encode


def safe_answer(msg, body):
    """A directly addressed owner can hear their own description of a task."""
    if msg["sender"] != "owner" or msg["kind"] != "message":
        return False
    if not org_meet_history._safe(body) or org_delivery.REFERENCE.search(body):
        return False
    if not org_conversation.confidential(body):
        return True
    # Screen the complete reply even when the owner used the same words.
    if "@" in body or org_public_support._PHONE.search(body):
        return False
    try:
        org_personal._text(" ".join(body.split()), 1200)
    except ValueError:
        return False
    # For each shared-history flag, require the adjacent word from this DM.
    # Other messages, memory and the looked-up page cannot authorize wording.
    question = " " + org_conversation._words(msg["body"]) + " "
    words = org_conversation._words(body)
    for match in org_conversation._PRIVATE.finditer(words):
        next_word = words[match.end():].lstrip().partition(" ")[0]
        if next_word:
            phrase = f"{match[0]} {next_word}"
        else:
            prior_word = words[:match.start()].rstrip().rpartition(" ")[2]
            phrase = f"{prior_word} {match[0]}"
        if f" {phrase} " not in question:
            return False
    return True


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


def read(db, now, who, applicant, msg, lookup):
    """The signed seat and owner message supply all authority, never the selector."""
    actor = who["id"]
    context = dict(you={"id":actor}, messages=[msg])
    scope = org_peer_resources._scope(db, now, actor)
    if (applicant["sponsor"] or not scope or not scope.direction
            or msg["sender"] != "owner" or msg["kind"] != "message"
            or dialogue._scope(db, who, context, now) != "owner"):
        raise store.Conflict("Choose a current private owner question.")
    action = lookup.get("action") if isinstance(lookup, dict) else None
    if action == "worklog" and set(lookup) in ({"action"}, {"action","item"}):
        view = org_worklog.View(db, now, actor, scope=scope)
        page = view.read({"item":lookup["item"]} if "item" in lookup else {})
    elif action == "conversations" and (set(lookup) == {"action","query"}
            or set(lookup) == {"action","thread"} and lookup["thread"]):
        page = dialogue.read(db, actor, now, lookup)
    else:
        raise ValueError("Choose one task or conversation lookup.")
    page = _fit(page)
    return dict(page=page, check=digest([msg["source"], lookup, page]))


def isolate(db, who, msg, lookup, page, sent):
    """Apply the same private-history exclusions and evidence holds as hosted reads."""
    context = dict(you={"id":who["id"]}, messages=[msg])
    conversations = page if lookup["action"] == "conversations" else page.get("links", {"items":[]})
    dialogue.View(who, context, "owner", lookup, conversations).isolate(db, sent, context)
    if lookup["action"] != "worklog" or not org_project_sources._installed(db):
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
