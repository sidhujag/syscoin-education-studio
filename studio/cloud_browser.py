"""Site requests from managed browser tasks. Sign-in values never enter the workspace."""
import hashlib
import json
import re

from . import org_sessions as tasks, org_store as store


_ORIGIN = re.compile(r"https://(?:[A-Za-z0-9][A-Za-z0-9-]{0,62}\.)+[A-Za-z0-9-]{2,63}(?::[0-9]{1,5})?")


def _label(text):
    if not isinstance(text,str) or not 1<=len(text)<=160 or not text.isprintable():
        raise ValueError()
    return text


def _prompt(action):
    request=action.request
    login=request.type=="browser_authentication"
    origin=request.credential_origin if login else request.origin
    if (request.type not in ("browser_authentication","browser_origin_access")
            or not isinstance(origin,str) or len(origin)>260 or not _ORIGIN.fullmatch(origin)):
        raise ValueError()
    view=dict(request=_label(action.request_id),turn=_label(action.turn_id),origin=origin,
              kind=request.type,reason=(request.reason or "")[:640])
    if login:
        attrs={_label(f.id): dict(label=_label(f.label),kind=_label(f.type),required=f.required)
               for f in request.fields}
        options={_label(o.id): dict(label=_label(o.label),fields=list(o.field_ids)) for o in request.options}
        if (len(attrs)!=len(request.fields) or len(options)!=len(request.options)
                or len(attrs)>32 or len(options)>16 or not options and len(attrs)>6
                or any(len(o["fields"])>6 or not set(o["fields"])<=attrs.keys() or
                       len(set(o["fields"]))!=len(o["fields"]) for o in options.values())):
            raise ValueError()
        view.update(fields=attrs,options=options)
    view["ticket"]=hashlib.sha256(store.compact([view]).encode()).hexdigest()
    return view


def pending(remote):
    try:
        items=tuple(_prompt(a) for a in remote.required_actions or () if a.type=="computer_use_approval_request")
        if len(items)<=16 and len({p["request"] for p in items})==len(items):
            return items
    except (AttributeError,ValueError,TypeError):
        pass
    return ()


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_browser'").fetchone()


def update(db,job,report):
    """Persist provider requests only. Repeated polls never re-arm a submitted action."""
    if not report.browser and not _exists(db):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_browser(
        job INTEGER, request TEXT, ticket TEXT, prompt TEXT, state TEXT, visible INTEGER,
        PRIMARY KEY(job,request))""")
    db.execute("UPDATE org_browser SET visible=0 WHERE job=?",(job["id"],))
    for p in report.browser:
        db.execute("""INSERT INTO org_browser VALUES(?,?,?,?,'pending',1)
                    ON CONFLICT(job,request) DO UPDATE SET visible=1 WHERE ticket=excluded.ticket""",
                   (job["id"],p["request"],p["ticket"],store.compact(p)))


def cards(db,visible,now):
    if not _exists(db):
        return
    for card in visible:
        if card["kind"]!="browser" or card["status"]!="running":
            continue
        row=db.execute("""SELECT b.prompt,b.state AS stage,s.* FROM org_browser b
            JOIN org_sessions s ON s.id=b.job JOIN org_control c ON c.enabled AND c.epoch=s.epoch
            JOIN org_members m ON m.id=s.actor AND m.active AND m.sector=s.sector
            JOIN org_session_policy p ON p.revision=s.revision AND p.daily>0
            WHERE b.job=? AND b.visible=1 AND NOT s.cancel
            ORDER BY b.state='pending' DESC,b.rowid LIMIT 1""",(card["id"],)).fetchone()
        if row and tasks.deadline(row)>now and tasks.can_continue(db,now,row):
            p=json.loads(row["prompt"])
            card["browser"]={k:v for k,v in p.items() if k not in ("request","turn")}
            card["browser"]["stage"]=row["stage"]
