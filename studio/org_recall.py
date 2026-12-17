"""Select personal and shared context for one turn. Recall is separate from retention.

The full sources never decay. After inactivity a routine reminder can be brief.
A good match, a new encounter with that lesson or a continuing project can
restore detail. Only a completed turn changes an individual's recall history.
"""

import re

from . import org_chat, org_delivery, org_knowledge as knowledge, org_readers, org_semantic as semantic
from .org_store import DAY, ancestors, compact

SPOKEN_RECALL = """
Let recognition come through in your own voice, in the language of the conversation.
When something clicks, connect the new detail to the earlier idea and explain what
it changes. A passing recognition or a brief pause can fit. Skip stock openings,
memory mechanics and repeated greetings. Speak directly when the answer is clear.
A resurfaced memory can be old and still accurate. Distinguish a first-hand statement
from your interpretation. If a key detail is tentative or conflicts with something
newer, acknowledge the uncertainty or ask one focused question. Respond to the
current speaker first. Respect the audience and keep personal material private."""


def salience(age, *, view=None, dormant=False):
    attention = (view or {}).get("attention")
    if attention in ("core","active"):
        return attention
    return "resurfaced" if dormant or age>=7*DAY else "familiar"

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_recalled (
 member_id TEXT NOT NULL REFERENCES org_members(id), family TEXT NOT NULL, ref INTEGER NOT NULL,
 uses INTEGER NOT NULL, last_at INTEGER NOT NULL, last_turn INTEGER NOT NULL REFERENCES org_turns(id),
 PRIMARY KEY(member_id,family,ref)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS org_context (
 turn_id INTEGER PRIMARY KEY REFERENCES org_turns(id), peer TEXT, project INTEGER,
 reflection INTEGER REFERENCES org_notes(id)
);
CREATE INDEX IF NOT EXISTS org_context_notes ON org_context(reflection);
CREATE TABLE IF NOT EXISTS org_latest_recall (
 member_id TEXT NOT NULL REFERENCES org_members(id), position INTEGER NOT NULL,
 family TEXT NOT NULL, ref INTEGER NOT NULL, detail TEXT NOT NULL,
 excerpt TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(member_id,position)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS org_recall_withdrawn AFTER UPDATE OF withdrawn_at,superseded_by ON org_notes
 BEGIN
   DELETE FROM org_latest_recall WHERE family='note' AND ref=NEW.id;
   DELETE FROM org_recalled WHERE family='note' AND ref=NEW.id;
 END;
"""


def _thread(context):
    messages = [m for m in context["messages"] if m.get("body")]
    peers = {m["sender"] for m in messages if m.get("sender")}
    peer = next(iter(peers)) if len(peers)==1 else None
    if context.get("simulation"):
        invitations = context.get("assigned",[])
        return peer, invitations[0]["id"] if len(invitations)==1 else None

    # Use only the visible assignment or the current portion of an owner review.
    # The first card on a board is not necessarily the subject of this turn.
    projects = context.get("projects",[])
    requested = {m["project_id"] for m in messages if m.get("project_id")}
    for msg in messages:
        if msg.get("sender")=="owner":
            refs = org_delivery._references(msg)
            if batch := msg.get("batch"):
                refs = refs[batch["start"]:batch["through"]]
            requested.update(key for kind,key in refs if kind=="project")
    if requested:
        choices = [p["id"] for p in projects if p["id"] in requested]
    else:
        choices = [p["id"] for p in projects if p.get("lead_id")==context["you"]["id"]
                   and p.get("status") in ("active","blocked")]
    return peer, choices[0] if len(choices)==1 else None


def _prompt(db, now, context, project):
    # A project invitation can predate the latest correction. Use the card
    # already included in this member's turn, never a broader project lookup.
    updates = {p["id"]:p.get("last_update") for p in context.get("projects",())}
    incoming = " ".join((updates.get(m.get("project_id")) or m["body"])[:220]
                        for m in context["messages"] if m.get("body"))
    # Group history and the member's own posts are not incoming questions.
    posts = [post for group in context.get("group_chats",()) for post in group["posts"]
             if post.get("body") and not post.get("own") and post.get("sender")!=context["you"]["id"]]
    held = org_chat._held(db,now,[post["id"] for post in posts]) if posts else set()
    groups = " ".join(post["body"][:220] for post in posts if post["id"] not in held)
    if incoming and groups:
        return incoming[:325]+" "+groups[:324]
    due = " ".join(entry["title"] for entry in context.get("agenda",[]) if entry["due"])
    # Only managers receive the owner's direction. A prior focus should not
    # displace it or the latest milestone on a continuing assignment.
    focus = " ".join(part[:215] for part in (context.get("direction"),updates.get(project),
                                            context["you"].get("focus")) if part)
    return (incoming or groups or due or focus or context.get("prior_reaction",{}).get("question","")
            or context["you"].get("role","")).strip()[:650]


def _excerpt(row, brief, query):
    text = row["body"]
    if not brief:
        return text
    # Extract whole sentences, never invent a substitute for a number or qualification.
    sentences = re.split(r"(?<=[.!?])\s+|\n+",text)
    words = set(knowledge._terms(query))
    sentence = max(sentences, key=lambda s:len(words.intersection(knowledge._terms(s))))
    if not sentence.strip() or len(sentence)>280 or len(sentence)==len(text):
        return text
    return sentence.strip()


def _relevance(db, member, item, thread, now):
    peer, project = thread
    rank = item["score"]
    why = item["reason"]
    note = item["id"]
    if project or peer:
        related = db.execute("""SELECT 1 FROM org_context c JOIN org_turns t ON t.id=c.turn_id
              WHERE c.reflection=? AND t.member_id=?
                AND (c.project=? OR (c.peer=? AND (c.project IS NULL OR ? IS NULL))) LIMIT 1""",
              (note,member,project,peer,project)).fetchone()
        if related and rank:
            rank += 3
            why += " Same project or conversation."
    history = db.execute("""SELECT uses,last_at FROM org_recalled
                          WHERE member_id=? AND family='note' AND ref=?""",(member,note)).fetchone()
    count, last_at = history if history else (0,item["created_at"])
    # Repeated use slows loss of detail. It never promotes a private note to a shared fact.
    keep = 30 if item["kind"]=="lesson" else 7
    dormant = (item["kind"]!="core" and now-max(item["created_at"],last_at)>keep*DAY*min(4,1+count))
    return rank - int(dormant), why, dormant


def _notes(db, who, context, query, vector, now, trace, thread, *, browse=False):
    from . import org_perspective
    reader = context.get("simulation")
    scope = dict(sector=who["sector"],member_id=who["id"],group_ids=ancestors(db,who))
    if reader:
        scope["member_only"] = True
    recent = [({},3)] if reader else [({"kind":"core"},3), ({"member_only":True},2)]
    if not reader and scope["group_ids"]:
        recent.append(({"only_scope":"team"},2))
    selected = {}
    # Older guiding beliefs and intentions should survive a burst of recent messages.
    front = org_perspective.foreground(db,who["id"])
    if front:
        for row in db.execute("""SELECT * FROM org_notes WHERE member_id=? AND id IN
                (SELECT value FROM json_each(?)) ORDER BY id DESC""",(who["id"],compact(front))):
            selected[row["id"]] = dict(row,score=0,reason="Current personal priority.")
    # On a searchable turn retain priorities, pins and ranked matches. Never
    # count an unseen notebook entry as recalled or as evidence for a change.
    for extra,limit in ([] if browse and not reader else recent):
        for item in knowledge.search(db,"",**scope,limit=limit,**extra):
            if not item["source"].startswith(("Personal reflection · ", "Task #")):
                selected[item["id"]] = item

    # A general editorial update must not displace a local group's preferences.
    # Keep one pin, nearest manager first, within the existing team visibility rules.
    if not reader and who["sector"] in ("community","marketing"):
        for group in scope["group_ids"]:
            pins = knowledge.search(db,"",sector=who["sector"],group_ids=(group,),
                                    only_scope="team",kind="core",limit=1)
            if pins:
                pin = pins[0]
                pin["reason"] = "Pinned for the team."
                selected[pin["id"]] = pin
                break

    def allowed(item):
        if not reader:
            return True
        if ((item["source"] != "Personal reflection" and not item["source"].startswith("Personal reflection · "))
                or not org_readers._neutral(item["body"])):
            return False
        return bool(db.execute("SELECT 1 FROM org_authors WHERE note_id=? AND author=?",
                               (item["id"], who["id"])).fetchone())

    candidates = {}
    # Separate shortlists ensure a team with many notes cannot crowd out a personal correction.
    if query:
        for extra in ([{}] if reader else [{},{"member_only":True}]):
            for row in knowledge.search(db,query,**scope,**extra,vector=vector,limit=16):
                if allowed(row):
                    candidates[row["id"]] = row
    def score(item):
        rank,why,dormant = _relevance(db,who["id"],item,thread,now)
        item.update(why=why,dormant=dormant)
        return rank,item["created_at"],item["id"]
    ordered = sorted(candidates.values(),key=score,reverse=True)
    top = ordered[:5]
    if not reader:
        personal = next((r for r in ordered if r["member_id"]),None)
        if personal and personal not in top:
            top.append(personal)
    for row in top:
        selected[row["id"]] = row
    views = org_perspective.describe(db,who["id"],selected)
    recalled = []
    for item in selected.values():
        if not allowed(item):
            continue
        if "why" not in item:
            score(item)
        scope_name = ("personal" if item["member_id"] else "team" if item["group_id"]
                      else "shared" if item["shared"] else "sector")
        view = views.get(item["id"])
        body = _excerpt(item,not view and item["dormant"] and item["score"]<8,query)
        detail = "full" if body==item["body"] else "gist"
        trace.append(("note",item["id"],detail,body,item["why"]))
        if reader:
            recalled.append({"body":body} if not view else {"id":item["id"],"title":item["title"],"body":body})
        else:
            recalled.append({**{k:item[k] for k in ("id","title","kind","source","created_at")},
                              "scope":"group" if scope_name=="team" else scope_name,
                              "body":body,"detail":detail,"why":item["why"],
                              "salience":salience(now-item["created_at"],view=view,dormant=item["dormant"])})
        if view:
            recalled[-1]["perspective"] = view
    return recalled


def _personality(db, who, context, query, vector, trace):
    key = who["id"]
    traits = context["you"]["traits"]
    if vector and traits:
        rows = db.execute("""SELECT t.id,v.part,v.vector FROM org_traits t JOIN org_vectors v
                 ON v.family='trait' AND v.ref=t.id AND v.model=?
                 WHERE t.member_id=? AND t.ended_by IS NULL""",(vector[0],key))
        hits = semantic._best(rows,vector,len(traits))
        traits.sort(key=lambda t:hits.get(t["id"],(0,))[0],reverse=True)
        for item in traits:
            if item["id"] in hits:
                item["related_to_task"] = True
    if not traits:
        context["you"].pop("traits",None)
    if not query:
        return
    similar = {}
    if vector:
        rows = db.execute("""SELECT o.id,v.part,v.vector FROM org_outlooks o JOIN org_vectors v
                 ON v.family='outlook' AND v.ref=o.id AND v.model=?
                 WHERE o.member_id=? AND o.body!=?""",(vector[0],key,who["outlook"]))
        similar = semantic._best(rows,vector,5)
    terms = set(knowledge._terms(query))
    # Exact lookup stays bounded without an encoder. The vectors reach the full history.
    from . import org_chat_cleanup
    muted=set(org_chat_cleanup.suppressed(db,"outlooks"))
    rows = db.execute("""SELECT id,body,created_at FROM org_outlooks WHERE member_id=? AND body!=? AND
          (id IN (SELECT id FROM org_outlooks WHERE member_id=? ORDER BY id DESC LIMIT 20)
          OR id IN (SELECT value FROM json_each(?)))""",(key,who["outlook"],key,compact(list(similar))))
    choices = []
    for row in rows:
        if row["id"] in muted:
            continue
        if context.get("simulation") and not org_readers._neutral(row["body"]):
            continue
        lexical = len(terms.intersection(knowledge._terms(row["body"])))
        score = min(lexical,3)*.12 + similar.get(row["id"],(0,))[0]
        if score:
            choices.append((score,row["id"],row["body"],row["created_at"]))
    if choices:
        _,ident,body,at = max(choices)
        context["earlier_view"] = {"at":at,"perspective":body}
        why = "Similar meaning." if ident in similar else "Same topic in a past reflection."
        trace.append(("outlook",ident,"full",body,why))


def prepare(db, who, context, index, now, trace, *, browse=False):
    from . import org_affect
    org_affect.attach(db,who["id"],now,context)
    thread = _thread(context)
    query = _prompt(db,now,context,thread[1])
    vector = index.query(query) if index and query else None
    context["memory"] = _notes(db,who,context,query,vector,now,trace,thread,browse=browse)
    from . import org_episodes
    org_episodes.prepare(db,context,now,index,vector)
    _personality(db,who,context,query,vector,trace)
    contacts = context["contacts"]
    if query and vector and not context.get("simulation") and contacts:
        related = semantic.people(db,query,vector,visible=[c["id"] for c in contacts],limit=3)
        by_id = {p["id"]:p["reason"] for p in related}
        for person in contacts:
            if person["id"] in by_id:
                person["relevant_experience"] = by_id[person["id"]]


def record(db, key, turn, context, now, trace, reflection, *, project_id=None):
    if reflection:
        peer, project = _thread(context)
        # The accepted change is authoritative, even if the turn also saw other cards.
        if project_id is not None:
            project = project_id
        db.execute("INSERT INTO org_context VALUES(?,?,?,?)",(turn,peer,project,reflection))
    db.execute("DELETE FROM org_latest_recall WHERE member_id=?",(key,))
    for position,(family,ident,detail,excerpt,why) in enumerate(trace):
        db.execute("""INSERT INTO org_recalled VALUES(?,?,?,1,?,?)
                ON CONFLICT(member_id,family,ref) DO UPDATE SET
                uses=uses+1,last_at=excluded.last_at,last_turn=excluded.last_turn""",
                (key,family,ident,now,turn))
        db.execute("INSERT INTO org_latest_recall VALUES(?,?,?,?,?,?,?)",
                   (key,position,family,ident,detail,excerpt,why))


def latest(db, member):
    rows = db.execute("""SELECT l.ref AS id,l.detail,l.excerpt AS text,l.reason AS why,u.uses,u.last_at,
                  coalesce(n.kind,'outlook') AS kind,coalesce(n.title,'An earlier perspective') AS title,
                  CASE WHEN l.family='outlook' OR n.member_id!='' THEN 'personal'
                    WHEN n.group_id!='' THEN 'team' WHEN n.shared THEN 'shared' ELSE 'sector' END AS scope
                FROM org_latest_recall l
                JOIN org_recalled u USING(member_id,family,ref)
                LEFT JOIN org_notes n ON l.family='note' AND l.ref=n.id
                WHERE l.member_id=? AND (l.family='outlook' OR (n.id IS NOT NULL
                    AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL)) ORDER BY l.position""",(member,))
    items = [dict(r) for r in rows]
    return {"at":items[0]["last_at"] if items else None,"items":items}
