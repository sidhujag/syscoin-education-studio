"""Optional human projects. Identity comes only from the authenticated Google principal.

An invitation is a shareable brief, never direct access to a Studio account or
worker. Only an explicit, separate exchange can reach the assigned lead.
"""

from . import org_roster
from hashlib import sha256
import json
import re
import sqlite3
from uuid import uuid4

from . import cloud_identity, org_cases, org_developers as developers, org_exposure, org_store as store

WEEK = 7 * store.DAY
MIN_PEOPLE = 5
STEPS = {"guide": "finding the guide", "network": "selecting the test network",
         "explorer": "checking the testnet explorer", "other": "another step"}
_SCHEMA = (
    """CREATE TABLE org_community_projects(
        id TEXT PRIMARY KEY, label TEXT NOT NULL, brief TEXT NOT NULL, kind TEXT NOT NULL,
        started INTEGER NOT NULL, baseline TEXT REFERENCES org_community_projects(id))""",
    """CREATE TABLE org_community_members(
        id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES org_community_projects(id),
        identity TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'invited', credit TEXT NOT NULL DEFAULT '',
        revision INTEGER NOT NULL DEFAULT 1, joined INTEGER, updated INTEGER NOT NULL,
        first_action INTEGER, attempted INTEGER, stopped TEXT, completed INTEGER, returned INTEGER,
        UNIQUE(project,identity))""",
    """CREATE TABLE org_community_posts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, author INTEGER NOT NULL REFERENCES org_community_members(id),
        kind TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
        ticket INTEGER UNIQUE REFERENCES org_cases(id), created INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending', reply TEXT NOT NULL DEFAULT '',
        repeated INTEGER NOT NULL DEFAULT 0, confirmed INTEGER, decided INTEGER)""",
    "CREATE INDEX org_community_authors ON org_community_posts(author)",
    "CREATE TABLE org_community_changes(id TEXT PRIMARY KEY, digest TEXT NOT NULL)",
)


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_community_projects'").fetchone())


def _hash(*values):
    return sha256(store.compact(values).encode()).hexdigest()


def _principal(user, viewers):
    if user.role == "owner":
        return True
    if user.role != "viewer" or not user.email or user.email not in viewers:
        raise PermissionError()
    return False


def _enrollment(kind):
    return store.DAY if kind == developers.KIND else WEEK


def _invite(db, now, data, viewers):
    email = cloud_identity._email(data.get("email"))
    if not email or email not in viewers or data.get("approved") is not True:
        raise PermissionError()
    key = data.get("project")
    if key:
        if any(k in data for k in ("label","brief","kind","baseline","observer")):
            raise ValueError("An existing invitation has a fixed scope.")
        row = db.execute("SELECT started,kind FROM org_community_projects WHERE id=?", (key,)).fetchone()
        if not row or not row[0] <= now < row[0] + _enrollment(row[1]):
            raise store.Conflict("Enrollment has closed.")
        if row[1] == developers.KIND:
            developers.plan(db,key)
    else:
        kind = data.get("kind")
        if kind not in ("es-zksys", "general", developers.KIND) or ("observer" in data and kind!=developers.KIND):
            raise ValueError("Choose a project type.")
        label = store.clean(data.get("label"), 80, "project name")
        brief = store.clean(data.get("brief"), 600, "public invitation")
        baseline = data.get("baseline") or None
        if baseline and not db.execute("""SELECT 1 FROM org_community_projects
                WHERE id=? AND kind=? AND started+?<=?""", (baseline,kind,2*WEEK,now)).fetchone():
            raise ValueError("Choose a completed comparison period for this type of project.")
        key = uuid4().hex
        db.execute("INSERT INTO org_community_projects VALUES(?,?,?,?,?,?)",
                   (key,label,brief,kind,now,baseline))
        if kind == developers.KIND:
            developers.register(db,key,brief,baseline,data.get("observer"))
    if not db.execute("""INSERT OR IGNORE INTO org_community_members(project,identity,updated)
                        VALUES(?,?,?)""", (key,_hash(key,email),now)).rowcount:
        raise store.Conflict("An invitation already exists.")


def _independent(db,ticket):
    """Community feedback cannot close a separate public or engineering obligation."""
    return db.execute("""SELECT 1 FROM org_case_history WHERE case_id=? AND operation NOT GLOB 'community_*'
                      UNION ALL SELECT 1 FROM org_case_threads WHERE case_id=? LIMIT 1""",
                      (ticket,ticket)).fetchone()


def _case(db, now, member, item, operation):
    """Only fixed task descriptions reach Aster and the lead, never a participant's raw post."""
    ticket = item["ticket"]
    spanish = member["kind"] == "es-zksys"
    if operation == "question":
        lead = db.execute("""SELECT id FROM org_members WHERE sector='community' AND rank='manager'
            AND active AND id NOT IN (SELECT member_id FROM org_reading)
            ORDER BY (region='Spanish-speaking communities' AND ?) DESC,
                     (parent_id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator')) DESC, id LIMIT 1""", (spanish,)).fetchone()
        topic = "Spanish zkSYS testnet" if spanish else "Community"
        if member["stopped"]:
            topic += " · " + STEPS[member["stopped"]]
        ticket = db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,
            due_at,call_budget,remaining_calls,status,created_at,updated_at)
            VALUES(1,?,?,?,?,?,0,0,'unanswered',?,?)""",
            (lead[0] if lead else org_roster.coordinator(db), f"{topic} question #{item['id']}",
             "Only this contributor can confirm resolution. No external post or contact.",
             "Suggest guidance for the owner. The private question is in Work → Community.",
             now+store.DAY,now,now)).lastrowid
        db.execute("UPDATE org_community_posts SET ticket=? WHERE id=?", (ticket,item["id"]))
    elif _independent(db,ticket):
        return
    else:
        state, step = {
            "answer": ("drafted", "A reply is available in Studio. Await requester confirmation."),
            "reopen": ("reopened", "The requester needs more help. Review the guidance."),
            "resolve": ("answered", "The requester confirmed resolution in Studio."),
        }[operation]
        db.execute("""UPDATE org_cases SET revision=revision+1,updated_at=?,next_action=?,status=?,
                   answered_at=? WHERE id=?""",
                   (now,step,state,now if state=="answered" else None,ticket))
    case = dict(db.execute("SELECT * FROM org_cases WHERE id=?", (ticket,)).fetchone())
    db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,
               status,request_id,details) VALUES(?,?,?,?,'',?,?,?,'',?)""",
               (ticket,case["revision"],"community_"+operation,case["next_action"],now,case["lead_id"],
                case["status"],store.compact(case)))


def _withdraw(db, now, person, state):
    """Remove the attribution, posts, participant records and outstanding private questions."""
    org_exposure.forget(db,person)
    developers.forget(db,person)
    rows = db.execute("SELECT ticket FROM org_community_posts WHERE author=? AND ticket IS NOT NULL",
                      (person,)).fetchall()
    db.execute("DELETE FROM org_community_posts WHERE author=?", (person,))  # Cascades to exchanges.
    for (ticket,) in rows:
        # Community-only tickets have no public threads. Preserve a separate owner handoff if
        # it has since acquired evidence outside this project. Case history contains no posts.
        if _independent(db,ticket):
            continue
        db.execute("SAVEPOINT remove_ticket")
        try:
            db.execute("DELETE FROM org_case_history WHERE case_id=?", (ticket,))
            db.execute("DELETE FROM org_cases WHERE id=?", (ticket,))
        except sqlite3.IntegrityError:
            db.execute("ROLLBACK TO remove_ticket")
        db.execute("RELEASE remove_ticket")
    db.execute("""UPDATE org_community_members SET state=?,credit='',joined=NULL,first_action=NULL,
        attempted=NULL,stopped=NULL,completed=NULL,returned=NULL,updated=?,revision=revision+1 WHERE id=?""",
        (state,now,person))


def _post(db, now, m, data, op):
    if db.execute("SELECT count(*) FROM org_community_posts WHERE author=?", (m["id"],)).fetchone()[0] >= 20:
        raise ValueError("This invitation is full.")
    body = store.clean(data.get("body"), 800, op)
    source = data.get("source") or ""
    if source:
        source = org_cases._public(source)[2]
    number = db.execute("""INSERT INTO org_community_posts(author,kind,body,source,created)
        VALUES(?,?,?,?,?)""", (m["id"],op,body,source,now)).lastrowid
    if op == "question":
        _case(db,now,m,{"ticket":None,"id":number},op)


def _reply(db, now, m, data, op):
    item = db.execute("SELECT * FROM org_community_posts WHERE id=? AND author=?",
                      (store.integer(data.get("post"),1,org_cases.MAX_ID,"post"),m["id"])).fetchone()
    if not item:
        raise PermissionError()
    if op=="answer":
        if item["state"] not in ("pending","reopened") or data.get("approved") is not True:
            raise store.Conflict("Review this question first.")
        body = store.clean(data.get("body"),1200,"reply")
        from . import org_contributor
        org_contributor.close(db,item["id"],now)
        state = "reviewed" if item["kind"]=="proposal" else "replied"
        db.execute("UPDATE org_community_posts SET state=?,reply=? WHERE id=?", (state,body,item["id"]))
    else:
        if item["state"]!="replied" or item["kind"]!="question":
            raise store.Conflict("Check the current reply.")
        # Late replies remain useful to the human but must not rewrite a closed trial.
        state = "resolved" if op=="resolve" else "reopened"
        db.execute("UPDATE org_community_posts SET state=? WHERE id=?", (state,item["id"]))
        if now<m["started"]+2*WEEK:
            db.execute("""UPDATE org_community_posts SET repeated=max(repeated,?),confirmed=?,decided=?
                        WHERE id=?""", (op=="reopen",op=="resolve",now,item["id"]))
    if item["kind"]=="question":
        _case(db,now,m,item,op)


def _record(db, now, m, data, op):
    if op=="join" and m["state"]=="invited":
        if data.get("consent") is not True:
            raise ValueError("Participation is optional.")
        credit = store.clean(data.get("credit",""),60,"credit name",optional=True)
        db.execute("UPDATE org_community_members SET state='active',credit=?,joined=? WHERE id=?",
                   (credit,now,m["id"]))
    elif m["state"]!="active":
        raise PermissionError()
    elif op in ("answer","resolve","reopen"):
        _reply(db,now,m,data,op)
    elif op in ("proposal","question"):
        _post(db,now,m,data,op)
    elif op=="return":
        # A new, deliberate follow-up, never a page view, a poll or a calendar event.
        if (not m["first_action"] or m["returned"] or now < max(m["started"]+WEEK,m["first_action"]+store.DAY)
                or now >= m["started"]+2*WEEK or data.get("confirmed") is not True):
            raise store.Conflict("Return during the follow-up period.")
        db.execute("UPDATE org_community_members SET returned=? WHERE id=?", (now,m["id"]))
    elif op=="confirm_tutorial" and m["kind"]=="es-zksys":
        # Consent is private. Do not change the public participation revision,
        # first action, or any of the aggregate activity timestamps.
        return org_exposure.confirm(db,m,now,data)
    elif op=="attempt" and m["kind"]=="es-zksys" and not m["attempted"]:
        db.execute("UPDATE org_community_members SET attempted=? WHERE id=?", (now,m["id"]))
    elif op=="outcome" and m["attempted"] and not m["completed"]:
        step = data.get("step")
        if step=="completed":
            db.execute("UPDATE org_community_members SET completed=? WHERE id=?", (now,m["id"]))
        elif step in STEPS and not m["stopped"]:
            db.execute("UPDATE org_community_members SET stopped=? WHERE id=?", (step,m["id"]))
        else:
            raise store.Conflict("Choose the first place you stopped.")
    else:
        raise ValueError("Choose an available action.")
    if op in ("attempt","proposal","question"):
        db.execute("UPDATE org_community_members SET first_action=coalesce(first_action,?) WHERE id=?",
                   (now,m["id"]))
    db.execute("UPDATE org_community_members SET revision=revision+1,updated=? WHERE id=?", (now,m["id"]))


def _change(db, now, data, user, owner, viewers):
    from . import org_contributor
    op = data.get("action")
    fields = {"invite":{"email","project","kind","brief","baseline","label","approved","observer"},
              "join":{"consent","credit","developer_consent"},"decline":set(),"withdraw":set(),"revoke":set(),
              "developer_result":{"receipt"},
              "question":{"body","source"},"proposal":{"body","source"},
              "answer":{"body","approved","post"},"resolve":{"post"},"reopen":{"post"},
              "attempt":set(),"outcome":{"step"},"return":{"confirmed"},
              "confirm_tutorial":{"scope","confirmed"}}
    common = {"action","request_id"} if op=="invite" else {"action","request_id","member","revision"}
    fields.update({key:{"post","scope"}|extras for key,extras in org_contributor.FIELDS.items()})
    if op not in fields or set(data)-common-fields[op]:
        raise ValueError("Use a current human action.")
    if op not in org_contributor.FIELDS and owner != (op in ("invite","revoke","answer")):
        raise PermissionError()
    if op=="invite":
        _invite(db,now,data,viewers)
        return
    m = db.execute("""SELECT m.*,p.started,p.kind FROM org_community_members m
         JOIN org_community_projects p ON m.project=p.id WHERE m.id=?""",
         (store.integer(data.get("member"),1,org_cases.MAX_ID,"invitation"),)).fetchone()
    if not m or (not owner and m["identity"]!=_hash(m["project"],user.email)):
        raise PermissionError()
    if store.integer(data.get("revision"),1,org_cases.MAX_ID,"revision") != m["revision"] or now<m["updated"]:
        raise store.Conflict("This invitation changed.")
    if op=="developer_result":
        return developers.submit(db,now,m,data)
    if m["kind"]==developers.KIND:
        if op not in ("join","decline","withdraw","revoke"):
            raise ValueError("Submit only a witnessed exercise for this project.")
        if op=="join":
            if not m["started"]<=now<m["started"]+_enrollment(m["kind"]):
                raise store.Conflict("Enrollment has closed.")
            developers.plan(db,m["project"])
            developers.consent(db,m["id"],user.email,data)
    elif "developer_consent" in data:
        raise ValueError("This project does not collect developer observations.")
    if op in org_contributor.FIELDS:
        return org_contributor.change(db,now,m,data,owner,viewers)
    if (op=="revoke" and m["state"] in ("invited","active") or
        op=="decline" and m["state"]=="invited" or op=="withdraw" and m["state"]=="active"):
        state = "cancelled" if m["state"]=="invited" else "revoked"
        _withdraw(db,now,m["id"],{"revoke":state,"decline":"declined","withdraw":"withdrawn"}[op])
        return
    if op in ("join","question","proposal","attempt","outcome","confirm_tutorial") and now>=m["started"]+WEEK:
        raise store.Conflict("The initial period ended.")
    _record(db,now,m,data,op)


def _observations(db, p, now):
    members = list(db.execute("SELECT * FROM org_community_members WHERE project=?", (p["id"],)))
    start = p["started"]
    middle, end = start+WEEK, start+2*WEEK
    active = [m for m in members if m["state"]=="active" and m["updated"]<=now]
    withdrawn = sum(m["state"] in ("withdrawn","revoked") and m["updated"]<=now for m in members)
    if not active and not withdrawn:
        return
    if p["kind"]==developers.KIND:
        # An unaccepted invitation cannot change a completed cohort receipt.
        last = max(m["updated"] for m in members if m["updated"]<=now
                   and m["state"] in ("active","withdrawn","revoked"))
        yield developers.observation(db,p,active,withdrawn,now,last)
        return
    questions = list(db.execute("""SELECT q.* FROM org_community_posts q JOIN org_community_members m
        ON q.author=m.id WHERE m.state='active' AND m.project=? AND q.kind='question' AND m.updated<=?""",
        (p["id"],now)))
    last = max(m["updated"] for m in members if m["updated"]<=now)

    def metric(name, numerator, denominator, missing, people, until, **extra):
        # Use fixed observation windows. Reading the same snapshot tomorrow cannot
        # manufacture a fresh trial. Revisions and withdrawals replace its prior result.
        final = now>=until
        # A later return or owner reply must not redate the initial period.
        observed = max([until]+[m["updated"] for m in members
                       if m["state"] in ("withdrawn","revoked") and m["updated"]<=now]) if final else last
        eligible = final and people>=MIN_PEOPLE and denominator>0 and not missing
        row = dict(subject=p["id"],metric=name,source="community",simulated=False,
                   cohort=p["kind"],baseline=p["baseline"],enrolled=len(active),
                   started_at=middle if name=="return_7d" else start,ended_at=until,
                   initial_start=start,initial_end=middle,followup_start=middle,followup_end=end,
                   observed_at=observed,
                   numerator=numerator,denominator=denominator,people=people,missing=missing,
                   withdrawn=withdrawn,status="observed" if eligible else "inconclusive",
                   value=numerator/denominator if eligible else None,**extra)
        return dict(row,id="community:"+_hash(row))

    if p["kind"]=="es-zksys":
        attempts = [m for m in active if m["attempted"]]
        known = [m for m in attempts if m["stopped"] or m["completed"]]
        yield metric("onboarding_completion",sum(bool(m["completed"]) for m in known),
                     len(known),len(active)-len(known),len(known),middle,attempts=len(attempts),
                     first_stops={step:sum(m["stopped"]==step for m in attempts) for step in STEPS})
    initial = [m for m in active if m["first_action"]]
    # Only explicit follow-ups count. After a complete week, zero means no
    # recorded return in Studio, never a claim about someone leaving a community.
    ready = initial if now>=end else []
    yield metric("return_7d",sum(bool(m["returned"]) for m in ready),len(ready),
                 len(initial)-len(ready),len(ready),end,initial=len(initial),
                 recorded=sum(bool(m["returned"]) for m in initial))
    judged = [q for q in questions if q["decided"] and q["decided"]<end]
    authors = len({q["author"] for q in judged})
    for key, n in (("question_resolution",sum(q["confirmed"] for q in judged)),
                   ("repeat_questions",sum(q["repeated"] for q in judged))):
        yield metric(key,n,len(judged),len(questions)-len(judged),authors,end)


def evidence(db, now):
    """Current, replaceable aggregate snapshots. Never join to AI roles or their simulations."""
    if not installed(db):
        return []
    return [entry for p in db.execute("SELECT * FROM org_community_projects WHERE started<=? ORDER BY id", (now,))
            for entry in _observations(db,p,now)]


def _view(db, now, user, owner, viewers):
    from . import org_contributor
    result = dict(owner=owner,can_invite=owner and bool(viewers),now=now,projects=[])
    if not installed(db):
        return result
    for p in db.execute("SELECT * FROM org_community_projects ORDER BY started DESC,id"):
        people = []
        for row in db.execute("""SELECT * FROM org_community_members WHERE project=? AND (? OR identity=?)
                               ORDER BY id""", (p["id"],owner,_hash(p["id"],user.email))):
            if not owner and row["state"] not in ("active","invited"):
                continue
            item = {k:row[k] for k in ("id","revision","state","credit","attempted","stopped",
                                        "completed","first_action","returned")}
            item["posts"] = [dict(r) for r in db.execute("""SELECT id,kind,body,source,state,reply,ticket,created
                                  FROM org_community_posts WHERE author=? ORDER BY id DESC""",(row["id"],))]
            participant=dict(row,started=p["started"],kind=p["kind"])
            if not owner and p["kind"]==developers.KIND and row["state"]=="active":
                item["developer"]=developers.card(db,row,now)
            if not owner and p["kind"]=="es-zksys" and row["state"]=="active" and now<p["started"]+WEEK:
                if tutorial:=org_exposure.card(db,row,now):
                    item["tutorial"]=tutorial
            for post in item["posts"]:
                if exchange:=org_contributor.card(db,now,participant,post,viewers,owner):
                    post["exchange"]=exchange
            people.append(item)
        if owner or people:
            project = dict(id=p["id"],label=p["label"],brief=p["brief"],kind=p["kind"],members=people,
                           start=p["started"],initial_end=p["started"]+WEEK,end=p["started"]+2*WEEK)
            if p["kind"]==developers.KIND:
                exercise=developers.plan(db,p["id"],history=True)
                project.update(protocol=json.loads(exercise["policy"]), enroll_until=p["started"]+store.DAY,
                               observer=exercise["observer"],archived=not exercise["current"])
            if owner:
                project.update(evidence=list(_observations(db,p,now)),baseline=p["baseline"])
            result["projects"].append(project)
    return result


def route(service, user, data=None, *, now=None, authorize=None, current=None, authorize_commit=None):
    """Read or change only the signed-in human's invitations in a workspace transaction."""
    import time
    now = int(time.time()) if now is None else now
    viewers = frozenset(cloud_identity._email(v) for v in service.config.viewers)
    owner = _principal(user, viewers)
    if owner and user.email != cloud_identity._email(service.config.owner):
        raise PermissionError()
    with store.database(service.swarm.db_path,write=data is not None) as db:
        changed = False
        if data is not None:
            if not installed(db):
                if not owner or data.get("action")!="invite":
                    raise PermissionError()
                for statement in _SCHEMA:
                    db.execute(statement)
            token = data.get("request_id")
            if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,80}",token):
                raise ValueError("Use a request ID.")
            identity = _hash(user.role,user.email,token)
            digest = _hash(json.dumps(data,sort_keys=True))
            prior = db.execute("SELECT digest FROM org_community_changes WHERE id=?", (identity,)).fetchone()
            if prior and prior[0]!=digest:
                raise store.Conflict("The request changed.")
            if not prior:
                if authorize and not authorize():
                    raise cloud_identity.Denied()
                _change(db,now,data,user,owner,viewers)
                db.execute("INSERT INTO org_community_changes VALUES(?,?)",(identity,digest))
                changed = True
        result = _view(db,now,user,owner,viewers)
        if changed:
            if authorize:
                if not authorize():
                    raise cloud_identity.Denied()
            elif current and not current():
                raise PermissionError()
    # Hosted owner changes still belong to the caller's outer transaction.
    if changed and authorize_commit and not authorize_commit():
        raise cloud_identity.Denied()
    # A historical receipt or projection returns current private information,
    # but does not need renewed fresh consent for a previously settled edit.
    if not changed and current and not current():
        raise PermissionError()
    return result
