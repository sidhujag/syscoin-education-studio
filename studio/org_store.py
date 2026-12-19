"""Persistence for Studio's internal organization. All changes share one transaction."""

from contextlib import closing, contextmanager
import json
import re
import time

import sqlite3
from . import org_knowledge as knowledge, org_roster as roster, text_rules
from .text_rules import CONTROLS, INLINE_SECRET


_PURPOSE = ("members earn through work they choose and put those earnings to use on Syscoin. "
            "Build apps people return to, keep services reliable and reach local communities by email and on "
            "social platforms in their own languages. Show who benefited and why.")
DEFAULT_GOAL = "Aster, help " + _PURPOSE
DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_control(
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
 version INTEGER NOT NULL DEFAULT 1, epoch INTEGER NOT NULL DEFAULT 0,
 goal TEXT NOT NULL, budget INTEGER NOT NULL DEFAULT 0,
 staffing INTEGER NOT NULL DEFAULT 1, testnet INTEGER NOT NULL DEFAULT 0,
 next_at INTEGER NOT NULL DEFAULT 0, started_at INTEGER, stopped_at INTEGER,
 issue TEXT NOT NULL DEFAULT '', failures INTEGER NOT NULL DEFAULT 0,
 reserve INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_minds(
 id TEXT PRIMARY KEY REFERENCES org_members(id), focus TEXT NOT NULL DEFAULT '',
 outlook TEXT NOT NULL DEFAULT '', next_at INTEGER NOT NULL DEFAULT 0,
 review_at INTEGER NOT NULL DEFAULT 0, last_at INTEGER, turns INTEGER NOT NULL DEFAULT 0,
 last_change INTEGER NOT NULL DEFAULT 0, tool TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS org_minds_wakeup ON org_minds(next_at);
CREATE TABLE IF NOT EXISTS org_turns(
 id INTEGER PRIMARY KEY, member_id TEXT NOT NULL REFERENCES org_members(id),
 epoch INTEGER NOT NULL, started_at INTEGER NOT NULL, deadline INTEGER NOT NULL,
 model TEXT NOT NULL, status TEXT NOT NULL, sent_at INTEGER, finished_at INTEGER,
 input_tokens INTEGER, output_tokens INTEGER, result TEXT NOT NULL DEFAULT '',
 charged INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS org_recent_turns ON org_turns(finished_at,member_id) WHERE status='completed';
CREATE INDEX IF NOT EXISTS org_usage ON org_turns(sent_at) WHERE charged=1;
CREATE UNIQUE INDEX IF NOT EXISTS org_active_member ON org_turns(member_id)
 WHERE status IN ('preparing','working');
CREATE UNIQUE INDEX IF NOT EXISTS org_active_slot ON org_turns(
 CASE WHEN result IN ('Org worker 1','Org worker 2','Org worker 3','Org voice') THEN result ELSE '' END
) WHERE status IN ('preparing','working');
DROP INDEX IF EXISTS org_single_turn;
CREATE TABLE IF NOT EXISTS org_events(
 id INTEGER PRIMARY KEY, member_id TEXT NOT NULL, peer_id TEXT,
 kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
 sources TEXT NOT NULL DEFAULT '[]', work_id INTEGER, reply_to INTEGER, created_at INTEGER NOT NULL,
 attention INTEGER NOT NULL DEFAULT 0, resolved_at INTEGER,
 unread INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_delivery(
 event_id INTEGER PRIMARY KEY REFERENCES org_events(id),
 position INTEGER NOT NULL, takeaway TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS org_sender ON org_events(member_id,id DESC);
CREATE INDEX IF NOT EXISTS org_recipient ON org_events(peer_id,id DESC);
CREATE INDEX IF NOT EXISTS org_incoming ON org_events(peer_id,id) WHERE unread=1;
CREATE INDEX IF NOT EXISTS org_unresolved ON org_events(id DESC)
 WHERE attention=1 AND resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS org_counted_failures(
 event_id INTEGER PRIMARY KEY REFERENCES org_events(id),
 turn_id INTEGER NOT NULL UNIQUE REFERENCES org_turns(id)
);
CREATE TABLE IF NOT EXISTS org_work(
 id INTEGER PRIMARY KEY, member_id TEXT NOT NULL REFERENCES org_members(id),
 root INTEGER REFERENCES org_work(id), version INTEGER NOT NULL, created_at INTEGER NOT NULL,
 kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, reader TEXT NOT NULL DEFAULT '',
 source_code TEXT NOT NULL DEFAULT '', input_data TEXT NOT NULL DEFAULT '',
 output TEXT NOT NULL DEFAULT '', ok INTEGER, chart TEXT, story TEXT, sources TEXT NOT NULL,
 UNIQUE(root,version)
);
CREATE INDEX IF NOT EXISTS org_work_author ON org_work(member_id,id DESC);
CREATE TABLE IF NOT EXISTS org_receipts(
 request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, response TEXT NOT NULL, created_at INTEGER NOT NULL
);
"""


class Held(str):
    """An action receipt that must replace any advance claim of success."""


class Conflict(ValueError):
    """A second tab or a manager has already changed the record."""


class TextLengthError(ValueError):
    """Stable validation message with measurements only, never the rejected input."""
    def __init__(self,label,limit,length):
        super().__init__(f"Use up to {limit} characters for {label}.")
        self.label,self.limit,self.length=label,limit,length


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def clean(value, limit, label="text", *, optional=False):
    if not isinstance(value, str) or CONTROLS.search(value) or re.search(r"[\ud800-\udfff]", value):
        raise ValueError(f"Use plain text for {label}.")
    value = value.strip()
    if len(value)>limit:
        raise TextLengthError(label,limit,len(value))
    if not optional and not value:
        raise ValueError(f"Use up to {limit} characters for {label}.")
    if text_rules.SECRET.search(value) or INLINE_SECRET.search(value):
        raise ValueError("Keep credentials and keys out of the organization.")
    return value


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Choose {label} from {low} to {high}.")
    return value


@contextmanager
def database(path, write=False):
    # The hosted store supplies the same transaction contract to the scheduler
    # and the HTTP process. Desktop imports never require a cloud dependency.
    if hasattr(path, "org_database"):
        with path.org_database(write=write) as db:
            yield db
        return
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def connect(db_path):
    db = sqlite3.connect(db_path, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def init(path, now=None, *, founder_only=False, pending_founder=False):
    now = int(time.time() if now is None else now)
    from . import org_chat, org_decisions, org_signoffs
    from . import org_readers, org_projects, org_growth, org_semantic, org_personality, org_agenda, org_recall, org_inboxes
    from . import org_coordination, org_lineage, org_cases, org_engineering, org_weekly, org_coding, org_improve
    with closing(connect(path)) as db, db:
        # executescript commits any preceding transaction. Start inside the
        # script so schema, upgrades and roster have one durable commit.
        db.executescript("\n".join((
            "BEGIN IMMEDIATE;", roster.SCHEMA, knowledge.SCHEMA, SCHEMA, org_readers.SCHEMA,
            org_projects.SCHEMA, org_readers.ASSIGNMENTS, org_growth.SCHEMA, org_semantic.SCHEMA,
            org_personality.SCHEMA, org_agenda.SCHEMA, org_recall.SCHEMA, org_inboxes.SCHEMA,
            org_chat.SCHEMA, org_decisions.SCHEMA, org_coordination.SCHEMA, org_lineage.SCHEMA,
            org_cases.SCHEMA, org_engineering.SCHEMA, org_weekly.SCHEMA, org_coding.SCHEMA,
            org_improve.SCHEMA)))
        org_coordination.upgrade(db)
        org_coding.upgrade(db)
        org_improve.upgrade(db)
        org_coding.reconcile_failures(db,now)
        goal = "Help " + _PURPOSE if pending_founder else DEFAULT_GOAL
        db.execute("INSERT OR IGNORE INTO org_control(id,goal) VALUES(1,?)", (goal,))
        roster.bootstrap(db, now, founder_only=founder_only, pending_founder=pending_founder)
        db.execute("INSERT OR IGNORE INTO org_minds(id) SELECT id FROM org_members")
        org_chat.upgrade(db)
        org_signoffs.upgrade(db,now)
        from . import org_cost_sources, org_evidence, org_study_expenses
        org_evidence.upgrade_claims(db)
        org_cost_sources.recover(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_studies'").fetchone():
            org_study_expenses.install(db, reconcile=True)


def settings(db):
    return db.execute("SELECT * FROM org_control WHERE id=1").fetchone()


def member(db, key, *, active=True):
    row = db.execute("""SELECT m.*,b.focus,b.outlook,b.next_at,b.review_at,b.last_at,
                        b.turns,b.last_change,b.tool,
                        (SELECT coalesce(project,0) FROM org_reading r WHERE r.member_id=m.id) AS reading_project FROM org_members m JOIN org_minds b ON b.id=m.id
                        WHERE m.id=?""", (key,)).fetchone()
    if row is None or (active and not row["active"]):
        raise ValueError("Choose a current member of the organization.")
    return row


def ancestors(db, row):
    """The manager's shelves the member can use, including their own when applicable."""
    groups = [] if row["rank"] == "staff" else [row["id"]]
    direct_lead = row["parent_id"] == "coordinator" and row["rank"] != "staff"
    while row["parent_id"] and len(groups) <= roster.MAX_DEPTH:
        parent = member(db, row["parent_id"])
        if parent["sector"] != row["sector"]:
            # Only the leads at the coordinator's table receive a coordinator
            # team lesson. They decide what is useful to pass on to their team.
            if direct_lead:
                groups.append(parent["id"])
            break
        groups.append(parent["id"])
        row = parent
    return groups


def event(db, now, actor, kind, title, body="", *, peer=None, notify=False, attention=False,
          sources=(), work_id=None, reply_to=None):
    if notify and not peer:
        raise ValueError("A message needs a recipient.")
    if notify and (actor!="owner" or kind not in ("message","decision")):
        # Administrative mail is never a reason to reconsider a simulation.
        # Only a new direct owner invitation can revisit an explicit pass.
        prior = db.execute("""SELECT (SELECT outcome FROM org_reactions WHERE member_id=?
                        ORDER BY id DESC LIMIT 1) FROM org_reading WHERE member_id=?""",(peer,peer)).fetchone()
        if prior and (kind in ("coach","recognize","hire","succession","review") or prior[0]=="passed"):
            notify = False
    key = db.execute("""INSERT INTO org_events(member_id,peer_id,kind,title,body,
        created_at,unread,attention,sources,work_id,reply_to) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (actor, peer, kind, title, body, now, int(notify), int(attention),
         compact(sources), work_id, reply_to)).lastrowid
    from . import org_chat
    org_chat.record(db,key,actor,kind,peer)
    if kind=="handoff" and work_id:
        from . import org_projects
        org_projects.pin(db,"handoff",key,work_id)
    if reply_to:
        from . import org_lineage
        org_lineage.inherit(db,"event",reply_to,key)
    if notify:
        if kind in ("project","handoff","decision"):
            from . import org_coordination, org_lineage
            if org_coordination.integrated(db):
                org_lineage.remember_wake(db,peer,now)
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?", (now, peer))
    return key


def remember(db, now, author, scope, target, kind, title, body, source):
    if scope not in ("personal", "team", "sector", "shared"):
        raise ValueError("Choose who can use the memory.")
    if scope == "team" and target["rank"] == "staff":
        raise ValueError("Select a manager to keep a team memory.")
    if scope == "sector" and target["sector"] == "studio":
        raise ValueError("Choose a sector or a shared memory.")
    if author != "owner" and (kind == "core" or scope == "shared"):
        raise ValueError("Only the owner can pin core memories or share across the organization.")
    key = knowledge.remember(db, sector=target["sector"], member_id=target["id"] if scope=="personal" else "",
        group_id=target["id"] if scope=="team" else "", shared=scope=="shared", kind=kind, now=now,
        title=clean(title, 125, "memory title"), body=clean(body, 2500, "memory"),
        source=clean(source, 300, "source"))
    db.execute("INSERT OR IGNORE INTO org_authors VALUES(?,?)", (key, author))
    return key


def hire(db, now, manager, rank, name="", role="", region="", reason="", *, owner=False):
    key = roster.add(db, manager["id"], rank, name, role, region, now)
    db.execute("INSERT INTO org_minds(id) VALUES(?)", (key,))
    new = member(db, key)
    if db.execute("SELECT 1 FROM org_enrollment_policy WHERE id=1").fetchone():
        from . import org_inboxes
        org_inboxes.enroll(db, now, key)
    event(db, now, "owner" if owner else manager["id"], "hire", f"{new['name']} joined as {new['role']}",
          reason or f"Reports to {manager['name']}.", peer=key, notify=True)
    db.execute("UPDATE org_minds SET last_change=? WHERE id=?", (now, manager["id"]))
    db.execute("UPDATE org_control SET version=version+1")
    return key


def interrupt(db, now, key=None):
    # Keep the attempt open for late billing. Its response can never change an agent.
    db.execute("""UPDATE org_turns SET status='interrupted'
        WHERE status IN ('preparing','working') AND (? IS NULL OR member_id=?)""", (key, key))


def _transfer_groups(db, target, custody, replacement, reports):
    """Preserve the original audience across replacements and team mergers."""
    sector, key = target["sector"], target["id"]
    if replacement:
        # A replacement steps into the same reporting line, including any
        # access inherited during earlier reorganizations.
        db.execute("""UPDATE org_inherited_groups SET holder_id=?
                      WHERE sector=? AND holder_id=?""", (replacement, sector, key))
        return
    if target["rank"] == "manager":
        shelves = dict(db.execute("""SELECT group_id,descendants FROM org_inherited_groups
                                     WHERE sector=? AND holder_id=?""", (sector, key)))
        if db.execute("""SELECT 1 FROM org_notes WHERE sector=? AND group_id=?
                         AND withdrawn_at IS NULL AND superseded_by IS NULL LIMIT 1""", (sector, key)).fetchone():
            shelves[key] = True
        # The parent assumes custody of every shelf. Its other reports do
        # not. A branch inherits only what it could already read.
        def grants():
            for group_id, shared_with_reports in shelves.items():
                yield sector, custody, group_id, False
                if shared_with_reports:
                    for report in reports:
                        yield sector, report["id"], group_id, report["rank"] == "manager"

        db.executemany("""INSERT INTO org_inherited_groups(sector,holder_id,group_id,descendants)
            VALUES(?,?,?,?) ON CONFLICT(sector,holder_id,group_id) DO UPDATE SET
            descendants=max(descendants,excluded.descendants)""", grants())
    db.execute("DELETE FROM org_inherited_groups WHERE sector=? AND holder_id=?", (sector, key))


def retire(db, now, target, reason, replace, *, owner=False):
    key = target["id"]
    manager = member(db, target["parent_id"])
    reports = db.execute("SELECT id,rank FROM org_members WHERE parent_id=? AND active=1", (key,)).fetchall()
    replacement = roster.retire(db, key, reason, now, replace=replace)
    from . import org_attendance, org_mailbox
    org_attendance.retired(db,key,now)
    org_mailbox.retired(db,key,now)
    # Leaving the active roster changes the audience even though the old
    # membership row remains available for conversation history.
    db.execute("""UPDATE org_chat_groups SET revision=revision+1 WHERE id IN
                  (SELECT group_id FROM org_chat_members WHERE member_id=?)""", (key,))
    from . import org_chat
    for room, in db.execute("SELECT group_id FROM org_chat_members WHERE member_id=?",(key,)):
        org_chat.membership(db,now,room,key,"left",[key])
    interrupt(db, now, key)
    from . import org_coding, org_compute, org_dispatch, org_sessions
    org_dispatch.retire(db, key)
    org_sessions.retired(db,key,now)
    org_compute.retired(db,key,now)
    org_coding.expire(db,now,retired=key)
    if replacement:
        # A team keeps its due date even if its manager changes during
        # a review. The new manager must examine each report personally.
        due=0
        if reports:
            from . import org_reviews
            cycle=(db.execute("SELECT due FROM org_review_cycles WHERE manager=?",(key,)).fetchone()
                   if org_reviews.installed(db) else None)
            due=cycle[0] if cycle else member(db,key,active=False)["review_at"]
        db.execute("INSERT INTO org_minds(id,review_at) VALUES(?,?)", (replacement,due))
        if db.execute("SELECT 1 FROM org_enrollment_policy WHERE id=1").fetchone():
            from . import org_inboxes
            org_inboxes.enroll(db, now, replacement)
    # Team decisions outlive a manager. A successor never inherits their private memories.
    custody = replacement or manager["id"]
    _transfer_groups(db, target, custody, replacement, reports)
    from . import org_projects
    org_projects.reassign(db,key,custody,now)
    if replacement and target["rank"] != "staff":
        previous = db.execute("""SELECT n.*,a.author FROM org_notes n LEFT JOIN org_authors a ON a.note_id=n.id
              WHERE n.sector=? AND n.group_id=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL""",
              (target["sector"], key)).fetchall()
        for note in previous:
            successor = knowledge.remember(db, sector=target["sector"], group_id=replacement,
                kind=note["kind"], title=note["title"], body=note["body"], source=note["source"], now=now)
            db.execute("INSERT INTO org_authors VALUES(?,?)", (successor, note["author"] or key))
            from . import org_lineage
            org_lineage.inherit(db,"note",note["id"],successor)
            knowledge.withdraw(db, note["id"], now=now)
    pending = db.execute("SELECT count(*) FROM org_events WHERE peer_id=? AND unread=1", (key,)).fetchone()[0]
    db.execute("UPDATE org_events SET unread=0 WHERE peer_id=? AND unread=1", (key,))
    # A successor takes over projects, never the former member's private decisions.
    db.execute("""UPDATE org_events SET resolved_at=? WHERE member_id=? AND attention=1
                  AND resolved_at IS NULL AND id IN (SELECT event_id FROM org_decision_queue
                  WHERE action IS NULL OR action IN ('escalate','direct'))""",(now,key))
    verb = "Replaced" if replacement else "Retired"
    title = f"{verb} {target['name']}"
    summary = f"{reason}\nArchived unread messages: {pending}. Review open work before reassignment."
    event(db, now, "owner" if owner else manager["id"], "retire", title, summary, peer=key)
    event(db, now, "studio", "succession", title, summary, peer=custody, notify=True)
    db.execute("UPDATE org_minds SET last_change=? WHERE id=?", (now, manager["id"]))
    remember(db, now, "owner" if owner else manager["id"], "team", manager, "lesson",
             title, summary, "Staffing decision")
    db.execute("UPDATE org_control SET version=version+1")
    return replacement
