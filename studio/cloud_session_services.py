"""Retained managed-session grant source pins and historical wire contract.

No dispatcher or central service admission. Existing historical result
visibility still depends on exact current source grants.
"""
import json
from typing import NamedTuple

from . import org_grants, org_requests as requests, org_store as store


NAME="registered_service"


def schema():
    fields=dict(action=dict(type="string",enum=["discover","preview","request"]),
                connection=dict(type="string"),operation=dict(type="string"),arguments=dict(type="string"))
    return dict(type="function",name=NAME,parameters=dict(type="object",properties=fields,
        required=list(fields),additionalProperties=False),description=(
        'Discover with empty names and arguments "{}". Specify a connection and operation ID to '
        'inspect its signature. Preview validates flat JSON arguments locally. Request waits for '
        'the receipt. One request per connection in this task. No writes or raw HTTP.'))


class Call(NamedTuple):
    session: str
    parent: str
    action: str
    connection: str
    operation: str
    arguments: str


def arguments(remote,helpers,action):
    from . import cloud_session_api
    fields=action.arguments
    group=getattr(remote.agent,"multi_agent",None)
    cap=getattr(group,"max_concurrent_subagents",None)
    if (getattr(action,"subagent_id",None) is not None or getattr(action,"caller",None) is not None
            or not any(t.type=="function" and getattr(t,"name",None)==NAME for t in remote.agent.tools)
            or helpers and (getattr(group,"enabled",False) is not True or type(cap) is not int or cap!=helpers)
            or not helpers and getattr(group,"enabled",False)
            or set(fields)!={"action","connection","operation","arguments"}
            or fields["action"] not in ("discover","preview","request")
            or any(not isinstance(v,str) or len(v)>n for v,n in
                   ((fields["connection"],32),(fields["operation"],240),(fields["arguments"],4096)))):
        raise ValueError("Choose a registered service operation.")
    return Call(cloud_session_api._id(remote.id),cloud_session_api._id(getattr(remote.agent,"id",None)),**fields)


def pin(db,job,who,context):
    """Only capture grants actually offered on this private assignment turn."""
    if not requests._private(context):
        return
    offers={s["target"]:[s["grant_id"],s["revision"]] for s in context.get("services",())
            if s.get("managed") and s["action"] in org_grants.MANAGED_SERVICES}
    if not offers:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_session_services(
        job INTEGER PRIMARY KEY REFERENCES org_sessions(id),role TEXT NOT NULL,offers TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_session_service_calls(
        job INTEGER REFERENCES org_session_services(job),call TEXT,signature TEXT NOT NULL,grants TEXT NOT NULL,
        request INTEGER,output TEXT,PRIMARY KEY(job,call)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS org_session_service_request ON org_session_service_calls(request)")
    db.execute("INSERT INTO org_session_services VALUES(?,?,?)",(job,requests.role(who),store.compact(offers)))


def _pin(db,job):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_session_services'").fetchone():
        return db.execute("SELECT * FROM org_session_services WHERE job=?",(job["id"],)).fetchone()


def inventory(db,job,now):
    saved=_pin(db,job)
    if not saved or requests.role(store.member(db,job["actor"],active=False))!=saved["role"]:
        return []
    offers=json.loads(saved["offers"])
    opted=org_grants.managed(db)
    return [s for s in requests.discover(db,job["actor"],now)
            if s["action"] in org_grants.MANAGED_SERVICES and s["grant_id"] in opted
            and offers.get(s["target"])==[s["grant_id"],s["revision"]]]


def current(db,job,now):
    """Recheck only the grants this task has seen, including discovered signatures."""
    if not _pin(db,job):
        return True
    used={r[0] for r in db.execute("""SELECT DISTINCT item.value FROM org_session_service_calls c,
            json_each(c.grants) item WHERE c.job=?""",(job["id"],))}
    return not used or used.issubset(s["grant_id"] for s in inventory(db,job,now))
