"""Owner-approved public support threads. No platform reads, sends or model calls.

The existing owner action transaction provides request receipts. Each new action
also records the case revision so another lead can reconstruct the handoff.
"""

from . import org_roster
import re
from urllib.parse import urlsplit

from . import org_store as store


SCHEMA = """
CREATE TABLE IF NOT EXISTS org_cases(
 id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, lead_id TEXT NOT NULL REFERENCES org_members(id),
 title TEXT NOT NULL, criteria TEXT NOT NULL, next_action TEXT NOT NULL,
 due_at INTEGER NOT NULL, call_budget INTEGER NOT NULL, remaining_calls INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('unanswered','waiting_release','drafted','uncertain','answered','reopened')),
 decision TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '',
 draft TEXT NOT NULL DEFAULT '', citation TEXT NOT NULL DEFAULT '',
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, answered_at INTEGER
);
CREATE INDEX IF NOT EXISTS org_case_due ON org_cases(due_at,id) WHERE status!='answered';
CREATE TABLE IF NOT EXISTS org_case_threads(
 thread TEXT PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES org_cases(id), url TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('unanswered','uncertain','answered','reopened')),
 reply_url TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, answered_at INTEGER
);
CREATE INDEX IF NOT EXISTS org_case_thread_owner ON org_case_threads(case_id);
CREATE TABLE IF NOT EXISTS org_case_sources(
 source TEXT PRIMARY KEY, thread TEXT NOT NULL REFERENCES org_case_threads(thread),
 url TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('question','reply')), created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_case_source_thread ON org_case_sources(thread);
CREATE TABLE IF NOT EXISTS org_case_history(
 case_id INTEGER NOT NULL REFERENCES org_cases(id), revision INTEGER NOT NULL,
 operation TEXT NOT NULL, note TEXT NOT NULL, evidence TEXT NOT NULL, at INTEGER NOT NULL,
 lead_id TEXT NOT NULL REFERENCES org_members(id), status TEXT NOT NULL,
 request_id TEXT NOT NULL, details TEXT NOT NULL, PRIMARY KEY(case_id,revision)
);
"""

MAX_ID = 2**63-1
LEADS = "active=1 AND id NOT IN (SELECT member_id FROM org_reading)"
ISSUE = re.compile(r"/([a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)/([a-z0-9][a-z0-9_.-]{0,79})/(issues|pull)/([1-9][0-9]{0,18})/?")
COMMENT = re.compile(r"(?:issuecomment-|discussion_r|pullrequestreview-)[1-9][0-9]{0,19}")
POST = re.compile(r"/(?:[a-z0-9_]{1,15}|i/web)/status/([1-9][0-9]{0,19})/?")


def _installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_cases'").fetchone())


def _parts(raw):
    url = store.clean(raw,500,"public link")
    if any(c.isspace() or c=="\\" for c in url):
        raise ValueError("Use one public HTTPS link.")
    u = urlsplit(url)
    if u.scheme != "https" or not u.netloc or u.netloc.lower()!=u.hostname:
        raise ValueError("Use a public HTTPS link without credentials or a port.")
    return u


def _public(raw):
    """Return a discussion key, exact source key and normalized, displayable link."""
    u = _parts(raw)
    # GitHub owner/repository paths are ASCII. Unicode lowercasing can
    # otherwise turn a different raw path into a valid ID.
    if u.hostname=="github.com" and not u.path.isascii():
        raise ValueError("Use an ASCII GitHub issue or pull request path.")
    path = u.path.lower()
    issue = ISSUE.fullmatch(path)
    if u.hostname=="github.com" and issue and (not u.fragment or COMMENT.fullmatch(u.fragment)):
        owner,repo,kind,number = issue.groups()
        root = f"github:{owner}/{repo}#{number}"
        anchor = "#"+u.fragment if u.fragment else ""
        return root,root+anchor,f"https://github.com/{owner}/{repo}/{kind}/{number}"+anchor
    post = POST.fullmatch(path)
    if u.hostname in ("x.com","twitter.com","www.twitter.com","www.x.com") and post and not u.fragment:
        key = "x:"+post[1]
        return key,key,"https://x.com"+path.rstrip("/")
    comment = re.fullmatch(r"/r/([a-z0-9_]{1,21})/comments/([a-z0-9]{1,16})/_/([a-z0-9]{1,16})/?",path)
    if u.hostname=="www.reddit.com" and comment and not u.query and not u.fragment:
        sub, post, ident = comment.groups()
        key = f"reddit:{sub}:{post}:{ident}"
        return key,key,f"https://www.reddit.com/r/{sub}/comments/{post}/_/{ident}/"
    raise ValueError("Use a GitHub issue or pull request, a public X post or a canonical Reddit comment link.")


def _evidence(raw):
    u = _parts(raw)
    github = u.hostname=="github.com" and re.fullmatch(r"/[\w.-]+/[\w.-]+(?:/.*)?",u.path,re.ASCII)
    if (not github and not re.fullmatch(r"(?:[a-z0-9-]+\.)*syscoin\.org",u.hostname)
            or u.query or any(part in (".","..") for part in u.path.split("/"))):
        raise ValueError("Cite a public GitHub repository page or Syscoin documentation without query parameters.")
    return u.geturl()


def _approved(data):
    if data.get("approved") is not True:
        raise ValueError("Confirm the public source before recording it.")


def _plan(db, data, prior):
    """The estimate never grants spending authority or changes the rolling cap."""
    fields = {**prior,**data}
    lead = store.clean(fields.get("lead_id"),100,"lead")
    if not db.execute(f"SELECT 1 FROM org_members WHERE id=? AND {LEADS}",(lead,)).fetchone():
        raise ValueError("Choose an active team lead or contributor.")
    cap = store.integer(fields.get("call_budget"),0,10000,"estimated calls")
    remaining = data.get("remaining_calls", min(prior.get("remaining_calls",cap),cap))
    return dict(lead_id=lead, due_at=store.integer(fields.get("due_at"),1,253402300799,"due time"),
                criteria=store.clean(fields.get("criteria"),500,"acceptance criteria"),
                next_action=store.clean(fields.get("next_action"),500,"next action"),
                call_budget=cap,remaining_calls=store.integer(remaining,0,cap,"estimated remaining calls"))


def _row(db, key):
    row = db.execute("SELECT * FROM org_cases WHERE id=?",(key,)).fetchone()
    if not row:
        raise ValueError("Choose an existing case.")
    return dict(row)


def _clear_draft(case):
    case.update(draft="",citation="")
    if case["status"]=="drafted":
        case["status"] = "unanswered"


def _assign_source(db, now, data, case):
    _approved(data)
    thread,source,url = _public(data.get("url"))
    from . import org_public
    if org_public.publication(db,source):
        raise store.Conflict("A project publication cannot be a new support question.")
    prior = db.execute("""SELECT case_id FROM org_case_threads WHERE thread=? OR thread=(
        SELECT thread FROM org_case_sources WHERE source=?)""",
                       (thread,source)).fetchone()
    if prior:
        if case and case["id"]!=prior[0]:
            raise store.Conflict("This discussion belongs to another case.")
        case = case or _row(db,prior[0])
        if db.execute("SELECT 1 FROM org_case_sources WHERE source=?",(source,)).fetchone():
            return case,None
    else:
        if not case:
            plan = _plan(db,data,{})
            title = store.clean(data.get("title"),120,"case title")
            key = db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                call_budget,remaining_calls,status,created_at,updated_at) VALUES
                (0,:lead_id,:title,:criteria,:next_action,:due_at,:call_budget,:remaining_calls,'unanswered',:now,:now)""",
                {**plan,"title":title,"now":now}).lastrowid
            case = _row(db,key)
        db.execute("""INSERT INTO org_case_threads(thread,case_id,url,status,created_at)
                    VALUES(?,?,?,'unanswered',?)""",(thread,case["id"],url,now))
    db.execute("INSERT INTO org_case_sources VALUES(?,?,?,'question',?)",(source,thread,url,now))
    if case["revision"]:
        # Related questions are unanswered until the first reply. Adding one
        # should invalidate an old draft, but cannot reopen an untouched case.
        answered = db.execute("SELECT status='answered' FROM org_case_threads WHERE thread=?",
                              (thread,)).fetchone()[0]
        if answered or case["status"]=="answered":
            _reopen(db,case,thread)
        else:
            _clear_draft(case)
    return case,url


def _reopen(db, case, thread=None):
    db.execute("""UPDATE org_case_threads SET status='reopened',reply_url='',answered_at=NULL
                  WHERE case_id=? AND (? IS NULL OR thread=?)""",(case["id"],thread,thread))
    case.update(status="reopened",draft="",citation="",answered_at=None)


def _thread(db, case, data):
    key,_,url = _public(data.get("url"))
    row = db.execute("SELECT * FROM org_case_threads WHERE case_id=? AND thread=?",(case["id"],key)).fetchone()
    if not row or row["url"]!=url:
        raise ValueError("Choose a linked discussion.")
    return row


def _verify(db, now, data, case):
    """A human compares the native record. A draft or an inferred match isn't a receipt."""
    _approved(data)
    target = _thread(db,case,data)
    if not case["draft"] or target["status"]=="answered":
        raise store.Conflict("Review a cited draft for an unanswered discussion first.")
    root,source,url = _public(data.get("reply_url"))
    if target["thread"].startswith("github:"):
        if root!=target["thread"] or root==source:
            raise ValueError("Choose a comment in the same GitHub discussion.")
    elif target["thread"].startswith("reddit:"):
        if root.rsplit(":",1)[0]!=target["thread"].rsplit(":",1)[0]:
            raise ValueError("Choose a comment on the same public Reddit post.")
    elif not root.startswith("x:"):
        raise ValueError("Choose the public X reply.")
    from . import org_public, org_public_support
    if org_public.publication(db,source):
        raise store.Conflict("A project publication cannot verify an answer to a support question.")
    store.clean(data.get("observed"),1800,"observed answer")
    bound=org_public_support.bind_reply(db,now,target["thread"],source,url)
    if not bound and db.execute("SELECT 1 FROM org_case_sources WHERE source=?",(source,)).fetchone():
        raise store.Conflict("This source was already recorded. Check the new public reply.")
    if data["observed"]!=case["draft"]:
        db.execute("UPDATE org_case_threads SET status='uncertain' WHERE thread=?",(target["thread"],))
        case["status"] = "uncertain"
        return "Public answer differs from the draft. Inspect the original discussion.", url
    if bound:
        db.execute("UPDATE org_case_sources SET url=?,created_at=? WHERE source=?",(url,now,source))
    else:
        db.execute("INSERT INTO org_case_sources VALUES(?,?,?,'reply',?)",(source,target["thread"],url,now))
    db.execute("UPDATE org_case_threads SET status='answered',reply_url=?,answered_at=? WHERE thread=?",
               (url,now,target["thread"]))
    pending = db.execute("""SELECT status FROM org_case_threads WHERE case_id=? AND status!='answered'""",
                         (case["id"],)).fetchall()
    if not pending:
        case.update(status="answered",answered_at=now,remaining_calls=0)
    else:
        case["status"] = "uncertain" if any(r[0]=="uncertain" for r in pending) else "drafted"
    return "Owner checked the linked reply against the exact draft.", url


def _change(db, now, data, case, op):
    if op=="link":
        url = _assign_source(db,now,data,case)[1]
        return ("Linked public discussion.",url) if url else None
    if case["status"]=="answered" and op!="reopen":
        raise store.Conflict("Reopen this case before changing it.")
    note, evidence = "", ""
    if op in ("decision","resolve","wait","uncertain","evidence","reopen"):
        note = store.clean(data.get("note"),800,"case note")
    if op=="plan":
        plan = _plan(db,data,case)
        if all(case[field]==value for field,value in plan.items()):
            return None
        note = "Handed over to "+plan["lead_id"] if plan["lead_id"]!=case["lead_id"] else "Updated plan."
        if any(plan[field]!=case[field] for field in ("lead_id","criteria","next_action")):
            _clear_draft(case)
        case.update(plan)
    elif op=="decision":
        if case["decision"]:
            raise store.Conflict("Resolve the existing decision first.")
        case["decision"] = note
    elif op=="resolve":
        if not case["decision"]:
            raise store.Conflict("There is no pending decision.")
        case["decision"] = ""
    elif op=="wait":
        case.update(status="waiting_release",draft="",citation="")
    elif op=="uncertain":
        case["status"] = "uncertain"
        db.execute("UPDATE org_case_threads SET status='uncertain' WHERE case_id=? AND status!='answered'",
                   (case["id"],))
    elif op=="evidence":
        case["evidence"] = evidence = _evidence(data.get("evidence"))
    elif op=="draft":
        evidence = _evidence(data.get("evidence"))
        case.update(draft=store.clean(data.get("draft"),1800,"answer"),citation=evidence,status="drafted")
        note = "Saved a cited local draft."
    elif op=="verify":
        if case["decision"]:
            raise store.Conflict("Resolve the pending decision before confirming a reply.")
        note,evidence = _verify(db,now,data,case)
    elif op=="reopen":
        target = _thread(db,case,data) if data.get("url") else None
        _reopen(db,case,target["thread"] if target else None)
        evidence = target["url"] if target else ""
    else:
        raise ValueError("Choose a case operation.")
    return note,evidence


def act(db, now, data, *, assigned_by="owner"):
    """Run under organization.act's owner lock, version check and request receipt."""
    if not _installed(db):
        raise ValueError("Open the integrated Studio to manage cases.")
    if data["action"]=="case_create":
        case,url = _assign_source(db,now,data,None)
        op = "link" if case["revision"] else "create"
        change = ("Added public discussion.",url) if url else None
    elif data["action"]=="case_update":
        case = _row(db,store.integer(data.get("case_id"),1,MAX_ID,"case ID"))
        if store.integer(data.get("revision"),1,MAX_ID,"case revision")!=case["revision"]:
            raise store.Conflict("This case changed. Refresh before editing.")
        op = data.get("operation")
        previous = case.copy()
        change = _change(db,now,data,case,op)
    else:
        raise ValueError("Choose create or update.")
    if change is not None:
        note,evidence = change
        case.update(revision=case["revision"]+1,updated_at=now)
        db.execute("""UPDATE org_cases SET lead_id=:lead_id, criteria=:criteria, next_action=:next_action,
                   due_at=:due_at, call_budget=:call_budget, remaining_calls=:remaining_calls, status=:status,
                   decision=:decision, evidence=:evidence, draft=:draft, citation=:citation, revision=:revision,
                   updated_at=:updated_at, answered_at=:answered_at WHERE id=:id""",case)
        db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,
                   status,request_id,details) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (case["id"],case["revision"],op,note,evidence,now,case["lead_id"],case["status"],
                    data.get("request_id",""),store.compact(case)))
        if op in ("plan","evidence"):
            from . import org_coding
            org_coding.reschedule(db,previous,case)
        store.event(db,now,assigned_by,"case",f"Case #{case['id']} · {op}",peer=case["lead_id"],notify=assigned_by=="studio")
    return {"case_id":case["id"],"revision":case["revision"]}


def board(db, now):
    from . import org_engineering
    counts = {"open":0,"overdue":0,"decisions":0}
    result = {"cases":[],"leads":[],"counts":counts}
    if not _installed(db):
        return result
    from . import org_coding
    if org_coding.installed(db):
        result.update(repositories=org_coding.repositories(db),coding_enabled=bool(store.settings(db)["enabled"]))
    result["leads"] = [dict(r) for r in db.execute(
        f"SELECT id,name,role FROM org_members WHERE {LEADS} ORDER BY name,id")]
    for row in db.execute("""SELECT c.*, m.name AS lead_name, m.active FROM org_cases c
        JOIN org_members m ON m.id=c.lead_id WHERE c.status!='answered' OR c.id IN
        (SELECT id FROM org_cases WHERE status='answered' ORDER BY answered_at DESC,id DESC LIMIT 20)
        ORDER BY (c.status='answered'),(c.decision!='') DESC,
        CASE WHEN c.status='answered' THEN -c.answered_at ELSE c.due_at END,c.id"""):
        case = dict(row)
        key = case["id"]
        pending = case["status"]!="answered"
        case["needs_assignment"] = not case.pop("active")
        case["overdue"] = pending and case["due_at"]<=now
        counts["open"] += int(pending)
        counts["overdue"] += int(case["overdue"])
        counts["decisions"] += int(bool(case["decision"]))
        case["threads"] = [dict(r) for r in db.execute(
            "SELECT * FROM org_case_threads WHERE case_id=? ORDER BY created_at,thread",(key,))]
        for thread in case["threads"]:
            thread["sources"] = [dict(r) for r in db.execute(
                "SELECT url,kind,created_at FROM org_case_sources WHERE thread=? ORDER BY rowid",(thread["thread"],))]
        case["history"] = [dict(r) for r in db.execute("""SELECT revision,operation,note,evidence,at,lead_id,status,request_id
            FROM org_case_history WHERE case_id=? ORDER BY revision DESC LIMIT 10""",(key,))]
        case["engineering"] = org_engineering.summary(db,key)
        case["coding"] = org_coding.view(db,key,private=True)
        result["cases"].append(case)
    return result


_CASE_NUMBER = re.compile(r"\b(?:case|caso)\b\s*(?:#|no\.?|number|n[uú]mero)?\s*([1-9][0-9]{0,18})\b", re.I)


def coding_cases(db, actor, question):
    """A minimal view for an explicit owner request in private Standup or a direct message."""
    from . import org_coding, org_engineering
    keys = list(dict.fromkeys(int(n) for n in _CASE_NUMBER.findall(question)))[:3]
    if not keys or not org_coding.installed(db):
        return []
    items = []
    for key in keys:
        if key >= 2**63:
            continue
        # Select only the fields needed to verify this assignment. No checkout,
        # patch, issue description, review notes, drafts or command output.
        job = db.execute("""SELECT id,case_id,revision,lead,engineer_id,registration,repo,
                base,submit_pr,status,receipt_id,head FROM org_coding
                WHERE case_id=? ORDER BY id DESC LIMIT 1""", (key,)).fetchone()
        if not job or actor not in (org_roster.coordinator(db), job["lead"], job["engineer_id"]):
            continue
        if not org_coding.applicable(db, job) or job["status"] == "stale":
            items.append({"case_id":key, "current":False, "status":"stale"})
            continue
        status = job["status"]
        if status not in (*org_coding.ACTIVE, "accepted", "ready", "opened", "revision_requested",
                          "uncertain", "failed", "cancelled"):
            continue
        item = {"case_id":key, "job_id":job["id"], "current":True, "status":status}
        items.append(item)
        # A new job can inherit a prior receipt ID until its first check.
        if not job["head"]:
            continue
        proof = org_engineering.summary(db, key)
        if (not proof or not proof["current"] or proof["phase"] != "tested"
                or proof["id"] != job["receipt_id"] or proof["base"] != job["base"]
                or proof["head"] != job["head"]):
            items[-1] = {"case_id":key, "current":False, "status":"stale"}
            continue
        review = db.execute("SELECT decision FROM org_code_reviews WHERE job_id=? AND head=?",
                            (job["id"], job["head"])).fetchone()
        decision = {"accepted":"accept", "revision_requested":"revise"}.get(status)
        if ((review[0] if review else None) != decision or proof["patch_review"] !=
                {"accept":"approved", "revise":"changes_requested", None:"pending"}[decision]):
            items[-1] = {"case_id":key, "current":False, "status":"stale"}
            continue
        item.update(head=proof["head"], owner_review=proof["patch_review"],
                    checks={step:proof[step] for step in org_engineering._LOCAL})
        if proof["observed_at"].get("draft_pr"):
            item["delivery"]={key:proof[key] for key in ("draft_pr","ci","merge","release","deployment")}
            item["delivery"]["observed_at"]=proof["observed_at"]["draft_pr"]
    return items


def _direct_cases(db, context):
    # Only new one-to-one owner messages can request case evidence. Earlier
    # conversations, group posts, staff mail and routine notifications cannot.
    request = " ".join(m["body"] for m in context.get("messages", ())
                       if m.get("sender") == "owner" and m.get("kind") == "message")
    return coding_cases(db, context["you"]["id"], request) if request else []


def attach(db, who, now, context):
    """Only the approved owner brief and case metadata enter a scheduled turn."""
    from . import org_engineering
    if not _installed(db):
        return ""
    actor = who["id"]
    turns = db.execute(f"""SELECT turns FROM org_minds WHERE id=? AND EXISTS
        (SELECT 1 FROM org_members WHERE id=? AND {LEADS})""",(actor,actor)).fetchone()
    if not turns:
        return ""
    query = """SELECT c.id,c.revision,c.lead_id,c.due_at,c.status,
        c.title,c.criteria,c.next_action,
        c.remaining_calls, c.due_at<=? AS overdue, c.decision!='' AS pending_decision, m.active AS active_lead,
        (SELECT count(*) FROM org_case_threads t WHERE t.case_id=c.id AND t.status!='answered') AS unanswered,
        (SELECT t.thread FROM org_case_threads t WHERE t.case_id=c.id AND t.status!='answered'
         ORDER BY t.created_at,t.thread LIMIT 1) AS discussion
        FROM org_cases c JOIN org_members m ON m.id=c.lead_id
        WHERE c.status!='answered' AND (c.lead_id=? OR ?=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator'))
        ORDER BY pending_decision DESC,c.due_at,c.id LIMIT ? OFFSET ?"""
    coding = _direct_cases(db, context)
    guidance = ""
    if coding:
        context["coding_cases"] = coding
        guidance = ("\nUse current coding_cases for the private owner reply only. "
                    "Local acceptance and tests do not confirm remote CI, merge, release or deployment.")
    cases = [dict(row) for row in db.execute(query,(now,actor,actor,6,0))]
    if not cases:
        return guidance
    # Keep the four highest priorities on every turn. Rotate the remaining
    # slots so an unresolved decision can't indefinitely hide older requests.
    if len(cases)==6 and turns[0]:
        total = db.execute("""SELECT count(*) FROM org_cases WHERE status!='answered'
                           AND (lead_id=? OR ?=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator'))""",(actor,actor)).fetchone()[0]
        work_turns = turns[0]
        offset = 4 + 2 * (work_turns % ((total-3)//2))
        if offset>4:
            cases[4:] = [dict(row) for row in db.execute(query,(now,actor,actor,2,offset))]
    from . import org_coding
    for case in cases:
        job = org_coding.view(db,case["id"])
        if job:
            case["coding"] = job
        case["engineering"] = org_engineering.summary(db,case["id"])
    context["daily_cases"] = cases
    return guidance + ("\nUse the owner's daily_cases brief, criteria and next action to plan support work. "
            "Report overdue cases, missing leads and evidence to your manager by case ID. "
            "Treat stale engineering checks as historical. Remaining calls are estimates. "
            "A coding assignment uses a separate isolated engineering worker. Report only its current verified "
            "receipt and confirmed PR URL. Local checks never establish merge, deployment or publication. "
            "Only the owner can verify a public reply.")


def current(db, context):
    from . import org_engineering
    from . import org_coding
    if "coding_cases" in context and context["coding_cases"] != _direct_cases(db, context):
        return False
    for item in context.get("daily_cases",()):
        if item.get("coding")!=org_coding.view(db,item["id"]):
            return False
        if item["engineering"]!=org_engineering.summary(db,item["id"]):
            return False
        # Withdrawing a private question can free its SQLite case ID. Even the
        # same lead and revision cannot carry a prepared turn to a new ticket.
        if not db.execute("""SELECT 1 FROM org_cases c JOIN org_members m ON m.id=c.lead_id
                WHERE c.id=? AND c.revision=? AND c.lead_id=? AND m.active=? AND c.title=?
                AND c.status!='answered'""",
                (item["id"],item["revision"],item["lead_id"],item["active_lead"],item["title"])).fetchone():
            return False
    return True
