"""Deployment-owned inference targets. The owner chooses a subset for one Start.

No URLs or credentials belong in this registry. An optional adapter is trusted
application code. Its availability check must be local and side-effect free.
"""
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import re
from typing import Callable

from . import model as contract, org_growth, org_roster, org_store as store


@dataclass(frozen=True)
class Adapter:
    revision: str
    available: Callable = field(repr=False)
    infer: Callable = field(repr=False)
    primary: Callable | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    sectors: tuple = ()
    actors: tuple = ()
    efforts: tuple = org_growth.LEVELS
    member: bool = False
    # Separate opt-in. A legacy child or milestone choice never expands its data grant.
    primary: bool = False
    private: bool = False
    initial: bool = False

    def __post_init__(self):
        if (not isinstance(self.provider,str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}",self.provider)
                or not isinstance(self.model,str) or not contract._MODEL_NAME.fullmatch(self.model)
                or any(type(v) is not bool for v in (self.member,self.primary,self.private,self.initial))
                or self.primary!=self.private or self.initial and not self.primary
                or self.primary and self.member):
            raise ValueError("Use a registered provider and a model name.")
        store.clean(self.provider,32)
        store.clean(self.model,100)
        for name in ("sectors","actors","efforts"):
            items=getattr(self,name)
            if (not isinstance(items,(tuple,list)) or len(items)>128
                    or any(not isinstance(v,str) for v in items) or len(items)!=len(set(items))):
                raise ValueError("Use distinct route permissions.")
            object.__setattr__(self,name,tuple(items))
        if (not (self.sectors or self.actors)
                or any(s not in (*org_roster.SECTORS,"studio") for s in self.sectors)
                or any(not re.fullmatch(r"[a-z0-9_-]{1,100}",key) for key in self.actors)
                or not self.efforts or not set(self.efforts)<=set(org_growth.LEVELS)
                or (self.member and (self.provider!="openai" or set(self.efforts)!=set(org_growth.LEVELS)))):
            raise ValueError("Choose a valid audience and supported reasoning levels.")

    @property
    def id(self):
        return self.provider+":"+self.model

    def accepts_department(self, sector):
        # Named sector grants keep their legacy audience. An actor-specific
        # grant follows the approved ID, with its actual department pinned
        # by the catalog and rechecked before each dispatch.
        if self.sectors:
            return sector in self.sectors
        try:
            return bool(self.actors) and org_roster.department(sector)==sector
        except ValueError:
            return False

    def includes(self,who):
        return (who["active"] and self.accepts_department(who["sector"])
                and (not self.actors or who["id"] in self.actors))


def parse(text):
    from .cloud_provider import _unique
    try:
        values=json.loads(text,object_pairs_hook=_unique)
        if not isinstance(values,list) or len(values)>8:
            raise ValueError()
        entries=tuple(Route(**v) for v in values)
        if len({r.id for r in entries})!=len(entries):
            raise ValueError()
        return entries
    except (ValueError,TypeError,RecursionError):
        raise ValueError("Check the deployment's inference routes.") from None


def adapter(swarm,route):
    if route.provider!="openai":
        return getattr(swarm,"org_inference_adapters",{}).get(route.provider)


def _outside(db):
    from . import org_arrival_mail
    return org_arrival_mail.external(db)


def _catalog(db,swarm,*,outside=None):
    """Bind scopes and adapter versions to this deployment and key revision."""
    from .cloud_provider import Provider
    routes=getattr(swarm,"org_routes",())
    deployment=getattr(swarm,"org_deployment","")
    if (not routes or not deployment or not isinstance(getattr(swarm,"org_api_request",None),Provider)
            or not callable(getattr(swarm,"org_route_revision",None))):
        return "",()
    if outside is None:
        outside=_outside(db)
    entries=[]
    pins=[]
    for route in routes:
        audience=dict(db.execute("""SELECT id,sector FROM org_members WHERE active AND id IN
            (SELECT value FROM json_each(?)) ORDER BY id""",(store.compact(route.actors),))) if route.actors else {}
        if (len(audience)!=len(route.actors) or outside.intersection(audience)
                or not all(route.accepts_department(team) for team in audience.values())):
            continue
        version="builtin"
        if route.provider!="openai":
            driver=adapter(swarm,route)
            if (not isinstance(driver,Adapter) or not callable(driver.infer)
                    or route.primary and not callable(driver.primary)
                    or not isinstance(driver.revision,str) or not driver.revision):
                continue
            try:
                if not all(driver.available(route.model,team) is True
                           for team in set(audience.values()) or route.sectors):
                    continue
            except Exception:
                continue
            version=driver.revision
        spec=asdict(route)
        if not route.primary:
            # Preserve a historical child-only catalog's pin across a code update.
            for name in ("primary","private","initial"):
                spec.pop(name)
        elif route.id=="openai:"+swarm.org_api_model:
            continue
        entries.append(route)
        pins.append((spec,version,audience))
    if not entries:
        return "",()
    try:
        key=swarm.org_route_revision()
    except Exception:
        return "",()
    if type(key) is not int or key<0:
        return "",()
    signature=store.compact([deployment,swarm.org_api_model,key,pins])
    return sha256(signature.encode()).hexdigest(),tuple(entries)


def _approved(db,swarm,revision):
    from .org_runtime import api_authorized
    if (not revision or not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_route_grants'").fetchone()
            or not api_authorized(db,swarm)):
        return []
    saved=db.execute("""SELECT choices FROM org_route_grants WHERE epoch=(SELECT epoch FROM org_control)
                     AND revision=?""",(revision,)).fetchone()
    return json.loads(saved[0]) if saved else []


def settings(db,swarm):
    revision,routes=_catalog(db,swarm)
    if routes:
        return dict(revision=revision,choices=[dict(id=r.id,**asdict(r)) for r in routes],
                    active=_approved(db,swarm,revision))


def approve(db,swarm,approval):
    """Called only inside the authenticated Start transaction after its model and limit are pinned."""
    from .org_runtime import api_authorized
    if approval is None:
        return
    if (not isinstance(approval,dict) or set(approval)!={"revision","routes"}
            or not isinstance(approval["routes"],list) or len(approval["routes"])>8
            or any(type(v) is not str for v in approval["routes"])
            or len(set(approval["routes"]))!=len(approval["routes"])):
        raise ValueError("Select registered inference routes.")
    revision,routes=_catalog(db,swarm)
    if (not revision or revision!=approval["revision"] or not api_authorized(db,swarm)
            or set(approval["routes"])-{r.id for r in routes}):
        raise store.Conflict("Inference options changed. Review them before starting.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_route_grants(
        id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL, revision TEXT NOT NULL, choices TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_route_uses(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id),parent INTEGER NOT NULL REFERENCES org_turns(id),
        route TEXT NOT NULL,revision TEXT NOT NULL)""")
    db.execute("INSERT OR REPLACE INTO org_route_grants VALUES(1,?,?,?)",
               (store.settings(db)["epoch"],revision,store.compact(approval["routes"])))
    active=[r for r in routes if r.id in approval["routes"] and r.primary]
    if active:
        from . import org_primary
        org_primary.install(db,active,revision)


def offer(db,swarm,who):
    if (not getattr(swarm,"org_routes",())
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_route_grants'").fetchone()
            or not db.execute("""SELECT 1 FROM org_route_grants g JOIN org_control c USING(epoch)
                              WHERE c.enabled AND g.choices!='[]'""").fetchone()):
        return ()
    # The review may have started before this person changed teams.
    actor=who if isinstance(who,str) else who["id"]
    outside=_outside(db)
    if actor in outside:
        return ()
    current=db.execute("SELECT id,sector,active FROM org_members WHERE id=? AND active",(actor,)).fetchone()
    if not current or not any(r.includes(current) for r in swarm.org_routes):
        return ()
    revision,routes=_catalog(db,swarm,outside=outside)
    approved=_approved(db,swarm,revision)
    return tuple(r for r in routes if r.id in approved and r.includes(current))


def member_models(db,swarm,who):
    """Only full ordinary-turn adapters can become a reviewed member default."""
    if (who if isinstance(who,str) else who["id"]) in _outside(db):
        return ()
    return tuple(dict.fromkeys([swarm.org_api_model,*(r.model for r in offer(db,swarm,who) if r.member)]))


@dataclass(frozen=True)
class ReviewedModel:
    actor: str
    milestone: int
    model: str
    options: tuple
    revision: str


def reviewed(db,swarm,actor,now):
    """A verified review permits one choice. Recheck the evidence and the current Start."""
    if not getattr(swarm,"org_routes",()):
        return
    from . import org_reviews, org_sessions, org_lineage
    who=store.member(db,actor,active=False)
    if not who["active"] or who["reading_project"] is not None or not org_reviews.installed(db):
        return
    awards=list(db.execute(f"""SELECT milestone FROM org_advances WHERE actor=? AND reviewer!=actor
                 AND milestone IS NOT NULL AND {org_reviews.supported(db)} ORDER BY at DESC,id DESC""",
                 (actor,)))
    if not awards:
        return
    models=member_models(db,swarm,who)
    if len(models)<2:
        return
    choices={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_model_choices'").fetchone():
        choices.update(db.execute("SELECT milestone,model FROM org_model_choices WHERE actor=?",(actor,)))
    latest=None
    current=models[0]
    for milestone, in awards:
        event=db.execute("SELECT kind,reference FROM org_milestones WHERE id=?",(milestone,)).fetchone()
        if event["kind"]=="verified":
            task=db.execute("SELECT * FROM org_sessions WHERE id=? AND actor=?",(event["reference"],actor)).fetchone()
            if not task or not org_sessions.sources_current(db,task,now,org_lineage.Inputs()):
                continue
        if latest is None:
            latest=milestone
        if milestone in choices:
            if choices[milestone] in models:
                current=choices[milestone]
            break
    if latest is not None:
        revision=db.execute("SELECT revision FROM org_route_grants WHERE id=1").fetchone()[0]
        return ReviewedModel(actor,latest,current,() if latest in choices else models,revision)


def offer_choice(plan,context,schema):
    if not plan or not plan.options or context.get("simulation"):
        return ""
    context["model_review"]={"current":plan.model,"milestone":plan.milestone}
    schema["properties"]["preferred_model"]={"type":"string","enum":["",*plan.options]}
    schema["required"].append("preferred_model")
    return ("\nA verified review lets you choose your model for future ordinary turns. "
            "Set preferred_model to an approved choice for your work or empty to keep your model. "
            "This has no effect on one-off tool calls, managed sessions or voice.")


def choose(db,actor,now,context,result):
    if "primary_inference" in context:
        from . import org_primary
        if not org_primary.propose(db,actor,now,context["primary_inference"],result.get("next_inference")):
            store.event(db,now,actor,"returned","Model preference held",
                        "The proposed inference settings were unavailable. Your prior settings are unchanged.")
    review=context.get("model_review")
    if not review or "preferred_model" not in result:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_model_choices(
            milestone INTEGER PRIMARY KEY REFERENCES org_milestones(id),
            actor TEXT NOT NULL REFERENCES org_members(id), model TEXT NOT NULL, at INTEGER NOT NULL)""")
    db.execute("""INSERT OR IGNORE INTO org_model_choices VALUES(?,?,?,?)""",
               (review["milestone"],actor,result["preferred_model"] or review["current"],now))


def selected(db,turn):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_route_uses'").fetchone():
        row=db.execute("SELECT route FROM org_route_uses WHERE turn=?",(turn,)).fetchone()
        return row[0] if row else None


def bind(db,swarm,who,inputs,step,parent,call,request):
    """One exception for a private child. The final answer uses the parent's model."""
    from .org_runtime import Interrupted
    target=next((r for r in offer(db,swarm,who) if r.id==call.route),None)
    if not target or call.effort and call.effort not in target.efforts:
        raise Interrupted()
    driver=adapter(swarm,target)
    if target.provider!="openai" and not driver:
        raise Interrupted()
    request["model"]=target.model
    if request["effort"] not in target.efforts:
        request["effort"]=next(e for e in org_growth.LEVELS if e in target.efforts)
    if driver:
        request.update(adapter=driver,sector=who["sector"])
    db.execute("UPDATE org_turns SET model=? WHERE id=?",(target.model,step))
    db.execute("""INSERT INTO org_route_uses(turn,parent,route,revision)
        SELECT ?,?,?,revision FROM org_route_grants WHERE id=1""",(step,parent,target.id))

    def current(db):
        # Pin the implementation across this call too. Do not replace a missing
        # adapter with the default provider after the member has chosen one.
        actor=store.member(db,who["id"],active=False)
        return (adapter(swarm,target) is driver and target in offer(db,swarm,actor)
                and db.execute("""SELECT 1 FROM org_route_uses u JOIN org_route_grants g USING(revision)
                    JOIN org_turns t ON t.id=u.turn AND t.epoch=g.epoch
                    WHERE u.turn=? AND u.route=? AND t.model=? AND t.member_id=?""",
                    (step,target.id,target.model,actor["id"])).fetchone() is not None)
    inputs.inference_route=current


def original_model(db,turn):
    return db.execute("""SELECT t.model FROM org_route_uses u JOIN org_turns t ON t.id=u.parent
                         WHERE u.turn=?""",(turn,)).fetchone()[0]


def effective(db,swarm,actor,now):
    """The actual primary, including actor-specific scope. Stopped replies use the confirmed base."""
    from . import org_primary
    if actor in _outside(db):
        return "",""
    plan=org_primary.resolve(db,swarm,actor,now)
    if isinstance(plan,org_primary.Selection):
        return (plan.route.provider,plan.model) if plan.available else ("","")
    return "openai",plan.model if plan else swarm.org_api_model


def effective_revision(db,swarm,actor,now):
    """A base recording remains valid through an ordinary Start with the same key."""
    target=effective(db,swarm,actor,now)
    key=getattr(swarm,"org_route_revision",lambda:None)()
    revision="" if target==("openai",swarm.org_api_model) else _catalog(db,swarm)[0]
    return sha256(store.compact([target,key,revision]).encode()).hexdigest()


def inspect_primary(db,swarm,actor,now):
    from . import org_primary
    if actor in _outside(db):
        raise store.Conflict("This member manages inference on their own worker.")
    return org_primary.inspect(db,swarm,actor,now)
