"""Choose a reasoning budget from responsibility, working style and observed practice.

The ledger records what happened, never a personality score or a model's private reasoning.
A milestone needs an identifiable interaction or artifact. Posting more often earns nothing.
"""

import re

from . import org_readers


MODEL = "gpt-6.3-astra"
LEVELS = ("low", "medium", "high", "xhigh")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_reasoning(
 turn_id INTEGER PRIMARY KEY REFERENCES org_turns(id),
 effort TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS org_turn_history ON org_turns(member_id,id DESC);
CREATE TABLE IF NOT EXISTS org_milestones(
 id INTEGER PRIMARY KEY,
 member_id TEXT NOT NULL REFERENCES org_members(id),
 kind TEXT NOT NULL, reference TEXT NOT NULL,
 title TEXT NOT NULL, detail TEXT NOT NULL,
 created_at INTEGER NOT NULL, work_id INTEGER REFERENCES org_work(id),
 UNIQUE(member_id,kind,reference)
);
CREATE INDEX IF NOT EXISTS org_progress ON org_milestones(member_id,id DESC);
"""
# Work style is a starting preference only. A person who starts with sketches
# can later develop the habit of testing assumptions, and vice versa.
_ANALYTICAL = re.compile(r"\b(precise|skeptical|methodical|mathematical|counterexample|assumptions?|"
                         r"disconfirm\w*|compar(?:e[ds]?|ing|isons?)|tradeoffs?|evidence|"
                         r"test(?:s|ed|ing)?|verif(?:y|ied|ies|ying|ication)|timelines?)\b", re.I)


# Explicit attribution in the submitted body. Ordinary references in messages
# may be deferrals or requests, and are insufficient for a citation.
_USED_WORK = re.compile(r"^[ \t]*(?:using(?: only)?|based on|built on) work #([1-9]\d{0,14})\b", re.I|re.M)


def _record(db, now, key, kind, reference, title, detail, work_id=None):
    # A private panel is never trained to seek approval or agreement.
    if kind != "inquiry" and db.execute("""SELECT 1 FROM org_reading WHERE member_id=?""", (key,)).fetchone():
        return
    db.execute("""INSERT INTO org_milestones(member_id,kind,reference,title,detail,created_at,work_id)
                  VALUES(?,?,?,?,?,?,?) ON CONFLICT(member_id,kind,reference) DO NOTHING""",
               (key,kind,str(reference),title,detail,now,work_id))


def capture(db, who, now, context, work_id, project_id, read, observation):
    """Record distinct, committed changes only. Never accept a self-reported skill level."""
    key = who["id"]
    if work_id:
        item = db.execute("SELECT root,version,title,body,ok FROM org_work WHERE id=?", (work_id,)).fetchone()
        if item["ok"] == 1:
            repaired = db.execute("SELECT 1 FROM org_work WHERE root=? AND ok=0 AND id<? LIMIT 1",
                                  (item["root"],work_id)).fetchone()
            _record(db,now,key,"repair" if repaired else "experiment",item["root"],
                    "Repaired a calculation" if repaired else "Ran a calculation",
                    f"{item['title']} · v{item['version']} ran locally. The result still needs interpretation.",
                    work_id)
    if project_id:
        # Credit the exact submission signed off by a different manager.
        row = db.execute("""SELECT p.title,p.manager_id,w.root,w.id,w.member_id,w.version
                   FROM org_projects p JOIN org_work w ON p.work_id=w.id
                   WHERE p.id=? AND p.status='done' AND p.manager_id=?
                   AND w.member_id!=p.manager_id AND w.ok IS NOT 0""",(project_id,key)).fetchone()
        if row:
            _record(db,now,row["member_id"],"accepted",row["root"],"Work accepted",
                    f"{who['name']} signed off on version {row['version']} for {row['title']}.",row["id"])
            _record(db,now,key,"review",row["root"],"Reviewed a colleague’s work",
                    f"Signed off on version {row['version']} for {row['title']}.",row["id"])
    # Give credit for applying a colleague's work in a different deliverable.
    # An attachment is evidence of a handoff, never evidence of external usage.
    if work_id and item["ok"] != 0:
        cited = {int(ident) for ident in _USED_WORK.findall(item["body"])}
        for msg in context.get("messages",[]):
            if msg.get("kind")!="handoff" or msg.get("work_id") not in cited:
                continue
            entry = db.execute("""SELECT root,title FROM org_work WHERE id=? AND member_id=?
                       AND member_id!=? AND ok IS NOT 0""",(msg["work_id"],msg["sender"],key)).fetchone()
            if entry:
                _record(db,now,msg["sender"],"handoff",entry["root"],"A colleague cited this work",
                        f"{who['name']} cited {entry['title']} in Work #{work_id}.",msg["work_id"])
    # Simulated readers gain experience through inquiry. Agreement, approval,
    # selecting an outcome or coming back often never influences effort.
    if context.get("simulation"):
        previous = context.get("prior_reaction", {})
        if previous.get("question") and read and org_readers._resource(observation or {}):
            _record(db,now,key,"inquiry",read,"Followed a question into the sources",
                    "Received a source for an open question in the private exercise.")


def current(db):
    """Keep audit history but stop using a withdrawn result as experience."""
    from . import org_evidence, org_quality, org_sessions
    if not org_sessions.policy(db) or not org_quality.installed(db) or not org_evidence.installed(db):
        return "kind!='verified'"
    return f"""(kind!='verified' OR EXISTS (
        SELECT 1 FROM org_sessions JOIN org_quality q ON q.job=org_sessions.id
        JOIN org_task_tests t ON t.job=q.job
        JOIN org_task_outcomes o ON o.job=q.job
        JOIN org_task_provenance p ON p.job=q.job AND p.credit!=''
        WHERE org_sessions.id=org_milestones.reference AND actor=org_milestones.member_id
        AND org_sessions.note IS NOT NULL AND state='completed' AND cancel=0
        AND json_extract(o.receipt,'$.status')='pass'
        AND json_extract(o.receipt,'$.session_id')=org_sessions.session
        AND json_extract(o.receipt,'$.outcome_id')!='' AND org_sessions.session!=''
        AND json_extract(o.receipt,'$.evaluations[#-1].id')!=''
        AND json_extract(o.receipt,'$.turn_id')=json_extract(o.receipt,'$.evaluations[#-1].turn_id')
        AND json_extract(o.receipt,'$.evaluations[#-1].status')='completed'
        AND json_extract(o.receipt,'$.evaluations[#-1].verdict')='pass'
        AND trim(verify)!='' AND q.reviewed IS NOT NULL AND json_array_length(t.targets)>0
        AND json_array_length(t.targets)=json_array_length(t.evidence)
        AND json_array_length(t.targets)=(SELECT count(DISTINCT json_extract(value,'$.target'))
                                        FROM json_each(t.evidence))
        AND NOT EXISTS(SELECT 1 FROM json_each(t.evidence)
                       WHERE coalesce(json_extract(value,'$.disposition'),'') NOT IN ('yes','no'))
        AND q.status='met' AND q.reviewer!=actor AND {org_sessions.visible_sql(db)}))"""


def _at_work(db, key):
    return db.execute(f"""SELECT kind, count(*) AS n FROM org_milestones
                         WHERE member_id=? AND {current(db)} GROUP BY kind""",(key,)).fetchall()


def baseline(db, who):
    """Working style, verified experience and durable manager decisions."""
    key = who["id"]
    manager = who["rank"]!="staff"
    reader = org_readers.reading(who)
    styles = (who["outlook"], who["personality"])
    style = next((s for s in styles if s and (not reader or org_readers._neutral(s))), "")
    deliberate = _ANALYTICAL.search(style)
    if who["rank"] == "coordinator":
        level, why = 2, "Coordinates across the whole organization."
    elif manager:
        level = 1 + int(bool(deliberate))
        why = "Checks competing evidence for the team." if deliberate else "Plans and reviews the team’s work."
    elif deliberate:
        level, why = 1, "Prefers to test assumptions or compare evidence."
    else:
        level, why = 0, "Starts with a light pass for everyday work."

    experience = dict(_at_work(db,key))
    learned = ""
    if experience.get("accepted"):
        learned = "A manager accepted earlier work."
    elif experience.get("repair"):
        learned = "Successfully revised a failed calculation."
    elif experience.get("inquiry"):
        learned = "Followed up an open question with a reading."
    elif experience.get("review",0) >= 2:
        learned = "Reviewed distinct submissions."
    elif experience.get("experiment") and experience.get("handoff"):
        learned = "Tried a calculation and contributed to a colleague’s work."
    if learned and level < 2:
        level += 1
        why += " " + learned

    from . import org_reviews
    earned=org_reviews.level(db,key)
    if earned>level:
        level=earned
        why="A manager reviewed demonstrated work or commissioned specialist expertise."
    return level,why


def choose(db, who):
    """A harder assignment can temporarily deepen effort without a promotion."""
    key=who["id"]
    level,why=baseline(db,who)
    reader=org_readers.reading(who)
    # Internal directions and hidden project statuses never reach this role.
    if reader:
        return LEVELS[level], why

    mail = db.execute("""SELECT count(DISTINCT member_id),max(kind IN ('review','decision','coach'))
                        FROM org_events WHERE peer_id=? AND unread=1""",(key,)).fetchone()
    last = db.execute("SELECT ok FROM org_work WHERE member_id=? ORDER BY id DESC LIMIT 1",(key,)).fetchone()
    challenge = ""
    if last and last[0] == 0:
        challenge = "The last calculation needs diagnosis."
    elif mail[1]:
        challenge = "A check-in or decision needs a considered response."
    elif mail[0] >= 2:
        challenge = "There are multiple perspectives to reconcile."
    elif db.execute("""SELECT 1 FROM org_projects WHERE (manager_id=? OR lead_id=?) AND status='blocked'
                     LIMIT 1""", (key,key)).fetchone():
        challenge = "There is a blocker to investigate."
    if challenge:
        level = min(3, level + 1)
        why += " " + challenge
    return LEVELS[level], why


def history(db, who, *, model=MODEL):
    effort, reason = choose(db,who)
    milestones = db.execute(f"""SELECT title,detail,created_at AS at,work_id FROM org_milestones
                         WHERE member_id=? AND {current(db)} ORDER BY id DESC LIMIT 8""",(who["id"],))
    turns = db.execute("""SELECT t.id,t.sent_at AS at,t.model,r.effort,r.reason,t.status
                        FROM org_turns t JOIN org_reasoning r ON r.turn_id=t.id
                        WHERE t.member_id=? AND t.charged=1 ORDER BY t.id DESC LIMIT 8""",(who["id"],))
    return {"model":model,"next_effort":effort,"next_reason":reason,
            "milestones":[dict(m) for m in milestones],"turns":[dict(t) for t in turns]}
