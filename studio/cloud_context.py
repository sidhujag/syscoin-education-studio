"""Bounded, member-selected discovery on the existing hosted lookup."""
import re

from . import org_knowledge, org_store as store


GUIDE = """
If offered, search_studio accepts a topic, @roster, @examples (funding and outreach),
@guides or @guides:topic (also :mine or :ID) for reference notes and approved skills,
@tasks or @tasks:12 for your own managed tasks and their status,
@access for your standing permissions and missing approvals or integrations in private,
@setup or @setup:<member-id> for private onboarding, inbox options and connection status,
@core, @shared, @sector, @team, @personal, @reflections, @preferences or @notes:12,34.
Choose only what helps. Use the current question and evidence first."""


def available(db, swarm, who, now):
    """Do not drop the ordinary fallback when this role cannot request a lookup."""
    from . import cloud_provider, cloud_tools, org_sessions
    return bool(getattr(swarm,"org_cloud_engineering",False) and org_sessions.eligible(who)
                and isinstance(getattr(swarm,"org_api_request",None),cloud_provider.Provider)
                and cloud_tools.eligible(db,now,{}))


def reduce(context):
    """Leave authority, active assignments, evidence and intended recipients in place."""
    # Examples are available from the same author-defined lists on demand.
    for key in ("markets","channel_work"):
        if key in context:
            context[key].pop("platforms",None)
    if "funding" in context:
        context["funding"]={k:v for k,v in context["funding"].items() if k in ("managers","review")}
    weekly=context.get("studio",{}).get("signals",{}).get("weekly")
    if weekly and weekly.get("adoption")==context.get("shared_outcome"):
        weekly.pop("adoption",None)


def managed(person):
    """Avoid repeating the same roster in three layouts for an isolated assignment."""
    reports=person["direct_reports"]
    named={r["name"] for r in (*reports,*person["management_chain"])}
    if set(person["contacts"])==named:
        person.pop("contacts")
    tree=person.get("organization")
    if (tree and tree["head"]==person["name"] and
            tree["teams"]==[r["name"]+" · "+r["role"] for r in reports]):
        person.pop("organization")


def _private_ids(db,actor,collection):
    if collection=="@preferences":
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_agent_notes'").fetchone():
            return []
        rows=db.execute("""SELECT n.id FROM org_agent_notes a JOIN org_notes n ON a.note=n.id
            WHERE a.actor=? AND n.member_id=a.actor AND a.path LIKE 'preferences/%'
            AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL ORDER BY n.id DESC LIMIT 6""",(actor,))
    else:
        rows=db.execute("""SELECT n.id FROM org_notes n JOIN org_authors a ON a.note_id=n.id
            WHERE n.member_id=? AND a.author=n.member_id AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
            AND (n.source='Personal reflection' OR n.source LIKE 'Personal reflection · %')
            ORDER BY n.id DESC LIMIT 6""",(actor,))
    return [row[0] for row in rows]


def select(db,who,query,*,own_notes=None):
    """Exact notation, never intent classification. None keeps ordinary topical search."""
    from . import org_direction
    choice=query.strip()
    extra={}
    options={}
    if choice=="@examples":
        org_direction.attach(db,who,extra)
        return [],{k:extra[k] for k in ("funding","markets","channel_work") if k in extra}
    if choice in ("@roster","@guides") or choice.startswith("@guides:"):
        return [],extra
    if choice=="@core":
        options["kind"]="core"
    elif choice in ("@personal","@team","@sector","@shared"):
        options["only_scope"]=choice[1:]
    elif choice in ("@reflections","@preferences"):
        options["ids"]=_private_ids(db,who["id"],choice)
    elif choice.startswith("@notes:"):
        if not re.fullmatch(r"@notes:[1-9][0-9]{0,17}(?:,[1-9][0-9]{0,17}){0,5}",choice):
            return [],{"error":"Give one to six note IDs."}
        options["ids"]=[int(s) for s in choice[7:].split(",")]
    else:
        return None
    groups=store.ancestors(db,who)
    if choice=="@team" and not groups:
        return [],extra
    rows=org_knowledge.search(db,"",sector=who["sector"],member_id=who["id"],
                              group_ids=groups,limit=6,own_notes=own_notes,**options)
    return rows,extra
