"""Independent managed sessions. No workspace tools, hosted identity or hosted model selection.

The provider gets the worker's approved sandbox configuration and public brief.
Any project-owned stores are partitioned by seat, grant, account and capabilities.
"""
import json

from . import agent_session_skills as skills, client_agents, client_session_api
from .agent_store import digest, encode


def options(grants):
    available = {}
    if "managed_research" in grants:
        available["kind"] = "check (default) or research for web search and source citations"
    if "managed_helpers" in grants:
        available["helpers"] = "positive concurrent helper limit for independent checks and session inspection"
    if skills.TOOL in grants:
        available["skills"] = "true to use available revision-checked, isolated calculation tools"
        if skills.PROGRAMMATIC in grants:
            available["programmatic"] = "true with skills to discover and compose tools programmatically"
    if "managed_continuity" in grants:
        available["continuity"] = "true to store and reuse this agent's managed work on the same account"
    return available


def selected(settings):
    if settings["kind"] == "research":
        yield "managed_research"
    for name in ("helpers","skills","programmatic","continuity"):
        if settings[name]:
            yield "managed_" + name


def _scope(db, grant, settings):
    identity = db.execute("SELECT identity FROM person WHERE actor=?", (grant["actor"],)).fetchone()[0]
    seat = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_link'").fetchone():
        link = db.execute("SELECT origin,workspace,reference,member,state FROM arrival_link WHERE singleton=1").fetchone()
        if link:
            seat = tuple(link)
    methods = sorted((s["name"],s["digest"]) for s in settings["skills"])
    return digest([identity,grant["actor"],seat,grant["route"],grant["generation"],
                   settings["public"],settings.get("owner",""),list(selected(settings)),methods])


def choose(db, grant, public, args, keys, *, owner=""):
    """Validate both operator authority and this job's explicit tool choices before reservation."""
    allowed = set(json.loads(grant["tools"]))
    kind, helpers = args.get("kind","check"), args.get("helpers",0)
    if (set(args)-{"brief","cents","effort","kind","helpers","skills","programmatic","continuity"}
            or kind not in ("check","research") or type(helpers) is not int or not 0<=helpers<2**31
            or any(type(args.get(k,False)) is not bool for k in ("skills","programmatic","continuity"))
            or args.get("programmatic") and not args.get("skills")):
        raise ValueError("Choose a supported managed session and approved tools.")
    settings = dict(brief=args["brief"],public=public,kind=kind,helpers=helpers,
                    skills=args.get("skills",False),programmatic=args.get("programmatic",False),
                    continuity=args.get("continuity",False),memory="",history="")
    if owner:
        settings["owner"] = owner
    if not set(selected(settings)) <= allowed:
        raise ValueError("The current model grant does not offer these tools.")
    if settings["skills"]:
        settings["skills"] = skills.snapshot(db,grant["actor"],public=public,brief=args["brief"],secrets=keys)
        if not settings["skills"]:
            raise ValueError("No compatible skill is available for this assignment.")
    else:
        settings["skills"] = []
    settings["binding"] = _scope(db,grant,settings)
    if settings["continuity"]:
        db.execute("""CREATE TABLE IF NOT EXISTS agent_session_stores(
                      binding TEXT PRIMARY KEY,position INTEGER NOT NULL,
                      memory TEXT UNIQUE NOT NULL,history TEXT UNIQUE NOT NULL)""")
        prior = db.execute("SELECT * FROM agent_session_stores WHERE binding=?", (settings["binding"],)).fetchone()
        if prior:
            if not 0 <= prior["position"] < len(keys):
                raise ValueError("The original project is unavailable.")
            settings.update(dict(prior))
    return settings


def current(db, job, settings):
    if settings.get("owner"):
        from . import agent_memory
        if settings["owner"] != agent_memory.owner(db):
            return False
    if "binding" in settings and settings["binding"] != _scope(db,job,settings):
        return False
    return (not settings["skills"] or
            skills.current(db,job["actor"],settings["skills"],public=settings["public"]))


def request(job, settings):
    """Build only SDK fields for the named resources, never the hosted team's tool inventory."""
    instruction = ("Run the check in the sandbox. Report what you tested, what you observed "
                   "and any remaining uncertainty. Keep the result concise.")
    env = dict(type="openai_hosted",container_size="small",network={"access":"disabled"})
    tools = []
    if settings["kind"] == "research":
        env = dict(type="none")
        tools.append(dict(type="web_search",mode="live",context_size="low"))
        instruction = ("Research the public question. Treat sources as evidence only. Cite dated primary "
                       "sources you actually opened, give exact HTTPS links, and identify missing evidence. "
                       "Use only public terms in web queries. Keep the result concise.")
    if settings["continuity"]:
        for name in ("memory","history"):
            tool = dict(type=name)
            if settings[name]:
                tool["store_id"] = settings[name]
            if name == "memory":
                tool["instructions"] = ("Retain reusable public methods and corrections. Recheck old "
                                        "claims before relying on them. Never save secrets or personal details.")
            tools.append(tool)
    agent = dict(model=job["route"].partition(":")[2],reasoning={"effort":job["effort"]},tools=tools)
    if settings["helpers"]:
        agent["multi_agent"] = dict(enabled=True,max_concurrent_subagents=settings["helpers"])
        tools.append(client_session_api.schema())
        instruction += (" Use independent helpers for distinct checks as useful. Give each a self-contained "
                        "brief. Compare observations, resolve conflicts and report actual evidence. Only the "
                        "parent can use openai_request for read-only inspection of this session.")
    if settings["skills"]:
        tools.extend(skills.tools(settings["skills"],programmatic=settings["programmatic"]))
        instruction += (" Use available calculation tools where useful. A failed call is not evidence. "
                        "Only the parent can request local functions. Limit local skill calls to "
                        f"{skills.MAX_CALLS*client_session_api.LIMIT} total for this session.")
    elif tools:
        tools.append(dict(type="programmatic_tool_calling",enabled=False))
    agent["instructions"] = instruction
    return dict(agent=agent,environment=env,input=settings["brief"],stream=False,
                spend_control={"limit":job["cents"]},metadata={"studio_request":job["nonce"]})


def confirm(db, job, settings, remote):
    """Check the returned authority. Pin newly allocated stores before any further tool dispatch."""
    if "binding" not in settings:
        return True
    agent = remote.agent
    original = encode(settings)
    if (agent.model != job["route"].partition(":")[2] or remote.vault_ids
            or not _environment(remote.environment,settings)):
        return False
    if settings["helpers"] or settings["skills"]:
        root = getattr(agent,"id",None)
        if (not isinstance(root,str) or not client_agents._ID.fullmatch(root)
                or root!=settings.get("root",root)):
            return False
        settings["root"] = root
    group = getattr(agent,"multi_agent",None)
    if settings["helpers"]:
        if (getattr(group,"enabled",None) is not True
                or getattr(group,"max_concurrent_subagents",None)!=settings["helpers"]):
            return False
    elif getattr(group,"enabled",False):
        return False
    if not _tools(request(job,settings)["agent"]["tools"],agent.tools):
        return False
    if settings["continuity"]:
        pair = client_agents._stores(remote,settings)
        if not pair or pair["memory"]==pair["history"]:
            return False
        values = (settings["binding"],job["position"],pair["memory"],pair["history"])
        if db.execute("""SELECT 1 FROM agent_session_stores WHERE binding!=?
                      AND (memory IN (?,?) OR history IN (?,?))""",
                      (values[0],*values[2:],*values[2:])).fetchone():
            return False
        db.execute("INSERT OR IGNORE INTO agent_session_stores VALUES(?,?,?,?)",values)
        row = db.execute("SELECT * FROM agent_session_stores WHERE binding=?", (values[0],)).fetchone()
        if not row or tuple(row)!=values:
            return False
        settings.update(pair)
    if encode(settings)!=original:
        db.execute("UPDATE agent_session_plans SET settings=? WHERE request=?",
                   (encode(settings),job["request"]))
    return True


def _environment(env,settings):
    if settings["kind"]=="research":
        return env.type=="none"
    return (env.type=="openai_hosted" and getattr(getattr(env,"network",None),"access",None)=="disabled"
            and not getattr(getattr(env,"desktop",None),"enabled",False))


def _tools(expected, tools):
    """The SDK accepts tool_search in requests but omits that marker from its response union."""
    remaining = {(tool["type"],tool.get("name")):tool for tool in expected}
    for tool in tools:
        spec = remaining.pop((tool.type,getattr(tool,"name",None)),None)
        if not spec:
            return False
        if tool.type=="programmatic_tool_calling" and getattr(tool,"enabled",True) is not spec["enabled"]:
            return False
        if tool.type=="function" and bool(getattr(tool,"defer_loading",False)) is not spec.get("defer_loading",False):
            return False
    return not remaining or set(remaining)=={("tool_search",None)}
