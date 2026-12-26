"""Live roster facts for conversations. Seeing a person grants no contact or work permissions."""
import re

from .client_dialogue import JUDGMENT
from . import org_inboxes, org_lineage, org_projects, org_readers, org_roster, org_store as store


GUIDANCE = """
Read each message as who said it and where. Messages from the owner are DMs, handoffs
are member DMs, group_chats name their audience. In earlier dialogue Studio means
an owner DM, Studio call a private conversation, Meet a group call. You are the same
member in all of them. Separate other people's words from your own observations.
Use the current roster over earlier guesses. Your management_chain starts with your
direct manager and goes up to the head of Studio. The owner can ask anyone for work
without changing who manages them. Use the chart or search_studio for people and roles.
Choose your own approach within your role. For help, use your contacts or a group you
belong to. Ask your manager to involve a team you can't reach. A roster entry isn't a
private messaging permission. Earlier check-ins may come from a former manager.
Answer directly from available facts. Don't claim to have asked someone or promise an
update on a check that hasn't actually started. Separate role and focus from assigned,
queued and finished work. Use your own experience across conversations and choose what
to share with the people present. Use only verified addresses. An unlinked inbox may exist elsewhere.""" + JUDGMENT


def _person(row):
    return {key:row[key] for key in ("name","role","region") if row[key]}


def position(db, actor, *, members=None):
    path=org_roster._lineage(db,actor,members=members)
    # An optional roster is the same current, name-ordered lookup snapshot.
    reports=(db.execute("SELECT name,role,region FROM org_members WHERE parent_id=%s AND active=1 ORDER BY name",
                        (actor,)) if members is None else
             (row for row in members.values() if row["parent_id"]==actor))
    return {"management_chain":[_person(r) for r in path[1:]],
            "direct_reports":[_person(r) for r in reports]}


def overview(db):
    """An inexpensive map even for an unprompted turn or a large organization."""
    rows=db.execute("""SELECT head.name AS coordinator,m.name,m.role FROM org_members head
        LEFT JOIN org_members m ON m.active=1 AND m.parent_id=head.id
        WHERE head.active=1 AND head.rank='coordinator' ORDER BY m.name""").fetchall()
    return {"head":rows[0]["coordinator"] if rows else None,
            "teams":[r["name"]+" · "+r["role"] for r in rows if r["name"]]}


def orient(db,who,person,*,private):
    """Same organizational facts when no work turn and contact packet are available."""
    from . import org_brain, org_role_briefs
    person.update(position(db,who["id"]))
    person["contacts"]=[r["name"] for r in org_brain._contacts(db,who,activity=False).values()]
    if not private:
        person["organization"]=overview(db)
    if private and not org_readers.reading(who):
        person["current_priority"]=store.settings(db)["goal"]
        if brief:=org_role_briefs.current(db,who["id"]):
            person["role_brief"]=brief


def _words(text):
    return set(re.findall(r"[^\W_]+",org_roster._name_key(text)))


def lookup(db, query):
    """Resolve names and roles across branches. Do not silently pick one of two namesakes."""
    terms=_words(query)
    found=[]
    members={r["id"]:r for r in db.execute("""SELECT id,parent_id,rank,sector,name,role,region
                                            FROM org_members WHERE active=1 ORDER BY name""")}
    for row in members.values():
        name=_words(row["name"])
        role=_words(row["role"])
        terms_in_role=(role | _words(row["region"])) & terms
        # A printable symbol-only label has no search words; it cannot be an
        # exact subset match for every unrelated question or region.
        score=(bool(name) and name<=terms,len(terms & name),
               bool(role) and role<=terms,len(terms_in_role))
        if any(score):
            found.append((score,row))
    found.sort(key=lambda x:x[0],reverse=True)
    return [dict(_person(row),**position(db,row["id"],members=members)) for _,row in found[:6]]


def search(db, query):
    """Explicit browsing is separate from group address resolution."""
    return chart(db) if query=="@roster" else lookup(db,query)


def chart(db, query="", *, mentions=False):
    """Small teams fit in one compact chart. For larger teams include the requested branch."""
    rows=db.execute("""SELECT m.name,m.role,p.name AS manager FROM org_members m
        LEFT JOIN org_members p ON p.id=m.parent_id AND p.active=1 WHERE m.active=1
        ORDER BY p.name NULLS FIRST,m.name LIMIT 65""").fetchall()
    if len(rows)>64:
        return {**overview(db),"partial":True,"matches":lookup(db,query)}
    teams={}
    names=_words(query) if mentions else None
    for row in rows:
        if row["manager"] and (names is None or _words(row["name"]) & names or _words(row["manager"]) & names):
            teams.setdefault(row["manager"],[]).append(row["name"]+" · "+row["role"])
    return {"head":rows[0]["name"],"direct_reports_by_manager":teams,
            **({"partial":True,"mentions":True} if mentions else {})}


def email(db, actor):
    # Use the portal/Calendar eligibility check. Never expose an account ID, key or another address.
    from . import cloud_calendar
    address=cloud_calendar.contacts(db).get(actor)
    if address:
        return {"state":"verified","address":address}
    row=org_inboxes._email_state(db,actor)
    if row["linked"]:
        return {"state":"linked but unverified"}
    return {"state":"no linked inbox","setup":row["state"],"connected_providers":[]}


def current(db,context):
    """Fence only roster information actually available in this turn."""
    who=context["you"]
    actor=who["id"]
    if "management_chain" in who and any(who.get(k)!=v for k,v in position(db,actor).items()):
        return False
    if "email" in who and who["email"]!=email(db,actor):
        return False
    if "organization" in who and who["organization"]!=overview(db):
        return False
    if chart_used:=context.get("org_chart"):
        return chart_used==chart(db,topic(context),mentions=chart_used.get("mentions",False))
    return True


def topic(context):
    if request:=context.get("group_request"):
        return " ".join(p["body"] for g in context["group_chats"] for p in g["posts"]
                        if p["id"] in request["posts"] and p.get("body"))
    return " ".join(m["body"] for m in context["messages"] if m.get("sender")=="owner"
                    and m.get("body") and m.get("kind") in ("message","decision"))


def work(db,who,now,query="",*,recent=False):
    """Only summaries of active responsibilities and explicitly named records, never their contents."""
    from . import org_cases, org_coding, org_delivery
    if org_readers.reading(who):
        return {}
    actor=who["id"]
    refs=org_delivery.REFERENCE.findall(query)
    def keys(kind):
        return [int(key) for name,key in refs if name.casefold()==kind][:4]
    inputs=org_lineage.Inputs()
    result={}
    wanted=keys("project")
    if recent or wanted:
        projects=inputs.projects(db,now,org_projects.context(db,who,wanted))
        result["assigned_projects"]=[dict(id=p["id"],title=p["title"],status=p["status"],
            responsibility="lead" if actor==p["lead_id"] else "manager")
            for p in projects if actor in (p["lead_id"],p["manager_id"])
            and (p["id"] in wanted or recent and p["status"]!="done")]
        if len(projects)>=4:
            result["project_window"]="Recent and requested projects only. Search by Project # for older ones."
    requested=keys("work")
    if recent and not requested:
        requested=[r[0] for r in db.execute("SELECT id FROM org_work WHERE member_id=%s ORDER BY id DESC LIMIT 3",
                                             (actor,))]
    if requested:
        hidden=inputs.filter(db,now,"work",requested)
        result["my_work"]=[dict(r) for r in db.execute("""SELECT id,title,kind,version FROM org_work
            WHERE member_id=%s AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
            (actor,store.compact(requested))) if r["id"] not in hidden]
    if org_coding.installed(db):
        cases=org_cases.coding_cases(db,actor,query)
        if recent and not cases:
            active=db.execute("""SELECT case_id FROM org_coding WHERE (engineer_id=%s OR lead=%s)
                AND status IN ('queued','working','testing','submitting','ready','opened','revision_requested')
                ORDER BY id DESC LIMIT 3""",(actor,actor))
            cases=org_cases.coding_cases(db,actor," ".join(f"Case #{r[0]}" for r in active))
        for case in cases:
            if case["current"]:
                case["title"]=db.execute("SELECT title FROM org_cases WHERE id=%s",(case["case_id"],)).fetchone()[0]
        if cases:
            result["coding_cases"]=cases
    return result


def private(db, who, now, query=""):
    """First-party facts for the member and the owner. Never included in Meet or a shared task."""
    actor=who["id"]
    from . import org_sessions
    inputs=org_lineage.Inputs()
    waiting=list(db.execute("""SELECT id,title FROM org_events WHERE peer_id=%s AND unread=1
        AND kind IN ('handoff','coach') ORDER BY id LIMIT 5""",(actor,)))
    held=inputs.filter(db,now,"event",[r["id"] for r in waiting])
    pending=[r["title"] for r in waiting if r["id"] not in held and org_readers.visible(who,r["title"])]
    return dict(email=email(db,actor),org_chart=chart(db,query),pending_handoffs=pending,
                recent_tasks=org_sessions.for_call(db,who,now),
                team_enabled=bool(store.settings(db)["enabled"]),**work(db,who,now,query,recent=True))
