"""Internal digital contributors to Syscoin. Regions describe audiences, never residences.

The caller installs SCHEMA and owns the SQLite transaction for every change.
"""
import re
from uuid import uuid4

from .client_roster import _label, _name_key

MAX_REPORTS = 16
MAX_DEPTH = 16                      # Coordinator at zero. Reserve the last level for staff.
SECTORS = ("engineering", "marketing", "community", "developers")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_members (
 id TEXT PRIMARY KEY NOT NULL,
 parent_id TEXT REFERENCES org_members(id),
 sector TEXT NOT NULL CHECK(length(sector) BETWEEN 1 AND 60),
 rank TEXT NOT NULL CHECK(rank IN ('coordinator','manager','staff')),
 name TEXT NOT NULL, role TEXT NOT NULL, region TEXT NOT NULL,
 personality TEXT NOT NULL, interests TEXT NOT NULL,
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 created_at INTEGER NOT NULL, retired_at INTEGER, reason TEXT NOT NULL DEFAULT '',
 CHECK((active=1 AND retired_at IS NULL) OR (active=0 AND retired_at IS NOT NULL)),
 CHECK((id='coordinator' AND rank='coordinator' AND sector='studio' AND parent_id IS NULL AND active=1)
    OR (id!='coordinator' AND rank!='coordinator' AND parent_id IS NOT NULL AND parent_id!=id
        AND (parent_id!='coordinator' OR sector='studio' OR rank='manager')))
);
CREATE UNIQUE INDEX IF NOT EXISTS org_sector_lead ON org_members(sector)
 WHERE active=1 AND parent_id='coordinator' AND sector!='studio';
CREATE UNIQUE INDEX IF NOT EXISTS org_member_name ON org_members(name COLLATE NOCASE);
-- The project tree uses WHERE active. SQLite cannot use an active=1 partial
-- index for that predicate. Use a new index name so older rosters gain it too.
CREATE INDEX IF NOT EXISTS org_member_children ON org_members(parent_id,active,id);
CREATE INDEX IF NOT EXISTS org_active_role ON org_members(sector,rank) WHERE active=1;
CREATE TABLE IF NOT EXISTS org_reserved_names (
 name_key TEXT PRIMARY KEY NOT NULL, alias_number INTEGER UNIQUE
) WITHOUT ROWID;
"""

# Keep the structural root while the owner chooses the first signed agent.
_PENDING = ("coordinator", None, "coordinator", "Awaiting coordinator", "Studio coordinator",
            "Global", "", "")


_INSERT = """INSERT INTO org_members
    (id,parent_id,sector,rank,name,role,region,personality,interests,created_at)
    VALUES(?,?,?,?,?,?,?,?,?,?)"""
_RESERVE = """INSERT INTO org_reserved_names(name_key,alias_number) VALUES(?,?)
              ON CONFLICT(name_key) DO NOTHING"""


def _timestamp(now):
    if type(now) not in (int, float) or not 0 <= now < 2**63:
        raise ValueError("Use a Unix timestamp for this change.")
    return int(now)


def bootstrap(db, now):
    """Create only the structural seat for a signed independent coordinator."""
    if not db.execute("SELECT 1 FROM org_members LIMIT 1").fetchone():
        key, parent, rank, name, role, focus, personality, interests = _PENDING
        db.execute(_INSERT, (key, parent, "studio", rank, name, role, focus,
                            personality, interests, _timestamp(now)))
    # SQLite NOCASE only handles ASCII. Older databases may have more than one
    # spelling of a key. Preserve all member IDs and reserve the key just once.
    rows = db.execute("SELECT name FROM org_members")
    db.executemany(_RESERVE, ((_name_key(row[0]), None) for row in rows))



def _lineage(db, member_id):
    """Return the active path up to the coordinator. Reject stale or cyclic paths."""
    if not isinstance(member_id, str):
        raise ValueError("Choose an active team member.")
    chain, seen = [], set()
    while len(chain) <= MAX_DEPTH and member_id not in seen:
        row = db.execute("SELECT * FROM org_members WHERE id=? AND active=1", (member_id,)).fetchone()
        if row is None:
            raise ValueError("Choose an active team member.")
        if chain and (row["rank"] == "staff" or
                      (row["rank"] == "manager" and row["sector"] != chain[-1]["sector"])):
            break
        seen.add(member_id)
        chain.append(row)
        if member_id == "coordinator":
            return chain
        member_id = row["parent_id"]
    raise ValueError("This reporting chain needs review.")


def _reports(db, parent_id):
    return db.execute("SELECT count(*) FROM org_members WHERE parent_id=? AND active=1", (parent_id,)).fetchone()[0]


def _parent(db, parent_id, rank):
    if rank not in ("manager", "staff"):
        raise ValueError("Choose manager or staff.")
    chain = _lineage(db, parent_id)
    parent = chain[0]
    if parent["rank"] not in ("manager", "coordinator"):
        raise ValueError("Choose an active manager or the studio coordinator.")
    if len(chain) > MAX_DEPTH or (rank == "manager" and len(chain) == MAX_DEPTH):
        raise ValueError("This team has reached its reporting depth limit.")
    if _reports(db, parent_id) >= MAX_REPORTS:
        raise ValueError("This manager has no room for more direct reports.")
    return parent


def capacity(db, parent_id, rank):
    """A preview only. add() repeats these checks in the caller's write transaction."""
    try:
        _parent(db, parent_id, rank)
    except ValueError:
        return False
    return True


def department(value):
    """A coordinator names a department. Existing workspace labels keep their spelling."""
    name = _label(value, "department", 60)
    key = _name_key(name)
    if key == "all" or not any(c.isalnum() for c in key):
        raise ValueError("Give the department a short descriptive name.")
    # Preserve the names used by pre-existing teams and their integrations.
    return key if key in ("studio", *SECTORS) else name


def known_department(db, value):
    """Use exact stored labels for queries. Unknown names never widen a read."""
    if not isinstance(value, str) or not value or len(value) > 60:
        return False
    if value in ("studio", *SECTORS):
        return True
    return bool(db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='org_members' AND type='table'").fetchone()
        and db.execute("SELECT 1 FROM org_members WHERE sector=? LIMIT 1", (value,)).fetchone())


# Generated members get their own alias and independent preferences. A role can
# survive turnover without copying the previous member's identity or history.
_GIVEN = """
Zeli Timo Ovi Petra Juno Lio Zora Elin
Nico Anik Inez Rami Kira Zed Noor Lin
Ari Beni Paz Jem Ada Asha Ayla Azra
Bina Brin Cato Celia Ciro Dalia Dani Darin
Devi Dima Eda Eli Eni Eren Esme Finn
Frida Gabi Gio Hana Hugo Ila Ina Ira
Ivan Javi Jo Jules Kai Ken Kian Lani
Lea Leon Lila Lou Luca Luz Mali Mara
Mika Milo Mina Mira Nia Nil Nola Omar
Pia Quinn Ravi Ren Ria Rio Ronan Rosa
Sana Sela Sid Sora Tali Tao Tari Teo
Uma Vera Vida Vik Wren Yara Yuki Zia
""".split()
_FAMILY = """
Kellan Orsi Taron Meza Nix Koda Ferrin Ito
Voss Amari Nash Rios Vega Modi Osei Park
Mora Wex Leal Yan Alba Ames Arin Aziz
Baez Bao Bello Berg Brix Cai Costa Cruz
Das Dean Diaz Eden Enzo Falk Frey Gale
Ghosh Goto Hart Ho Idris Ishik Jain Kao
Kerr Kim Ko Lain Lee Li Lima Lo
Lutz Malik Marin Melo Mirza Moss Neri Ngo
Nori Novak Okafor Orr Otis Pace Pan Pike
Quill Rana Reed Reyes Rhee Rohan Roth Roy
Sato Sen Shah Singh Song Soto Stern Sun
Tan Toma Tran Vale Vidal Wade Wu Yeo
""".split()
_STYLES = (
    "Curious and hands-on. Starts with a small experiment and records the result.",
    "Methodical. Lists the assumptions and looks for a counterexample.",
    "A quiet listener who finds the common thread between different accounts.",
    "Decisive about priorities. Keeps one clear objective in view.",
    "Playful with sketches. Uses a visual comparison to open a discussion.",
    "Patient and precise. Checks what would happen to a first-time user.",
    "Skeptical of averages. Compares individual cases before choosing a direction.",
    "Collaborative. Pairs a working proposal with the strongest objection to it.",
    "Inventive and frugal. Looks for a simpler way to test the idea with existing resources.",
    "Attentive to context. Makes a timeline before weighing competing accounts.",
    "Reflective. Revisits a prior decision when the available evidence changes.",
    "Optimistic about unconventional ideas. Wants a clear way to measure progress.",
    "Careful with words. Checks whether the team means the same thing by an important term.",
    "Pragmatic and direct. Chooses a concrete next step when a discussion stalls.",
    "Enjoys finding links between unrelated fields and testing where an analogy breaks down.",
    "Organized and generous with context. Records the steps a teammate would need to follow.",
)
_SUBJECTS = {
    "studio": ("Project priorities", "Team collaboration", "Research planning", "Resource allocation"),
    "engineering": ("Consensus behavior", "Release reliability", "Node performance", "Cross-client compatibility"),
    "marketing": ("Product storytelling", "Audience research", "Visual design", "Campaign measurement"),
    "community": ("Regional feedback", "Accessibility", "Community events", "Multilingual collaboration"),
    "developers": ("Wallet usability", "Application prototypes", "Developer tooling", "zkSYS experiments"),
}
_HOBBIES = ("chess puzzles", "jazz piano", "street photography", "bread recipes", "board games", "short stories",
            "ceramics", "football tactics", "animation", "film scores", "printmaking", "urban design",
            "puzzle games", "nature documentaries", "modern dance", "aviation history", "rock climbing")


def _alias(number):
    group, given = divmod(number, len(_GIVEN))
    generation, family = divmod(group, len(_FAMILY))
    # Rotate the surnames within a group so consecutive additions look distinct.
    family = (family + given * 7) % len(_FAMILY)
    middle = ""
    while generation:
        generation, initial = divmod(generation - 1, 26)
        middle = chr(ord("A") + (initial + given) % 26) + ". " + middle
    return f"{_GIVEN[given]} {middle}{_FAMILY[family]}"


def _reserve_name(db, name, number):
    if name:
        key = _name_key(name)
        if key in ("owner", "studio"):
            raise ValueError("Owner and Studio are reserved for the activity log.")
        if not key or not db.execute(_RESERVE, (key, None)).rowcount:
            raise ValueError("Choose a distinct digital member name.")
        return name
    # Start beyond the existing roster when upgrading. Keep the cursor if
    # manual reservations previously forced the sequence farther ahead.
    last = db.execute("SELECT coalesce(max(alias_number),0) FROM org_reserved_names").fetchone()[0]
    number = max(number, last + 1)
    while True:
        alias = _alias(number)
        if db.execute(_RESERVE, (_name_key(alias), number)).rowcount:
            return alias
        number += 1


def _identity(db, sector, name, previous=None):
    number = db.execute("SELECT coalesce(max(rowid),0)+1 FROM org_members").fetchone()[0]
    alias = _reserve_name(db, name, number)
    style = _STYLES[number % len(_STYLES)]
    if previous and previous["personality"] == style:
        style = _STYLES[(number + 1) % len(_STYLES)]
    topics = _SUBJECTS.get(sector, (sector,))
    topic = topics[number % len(topics)]
    interests = f"{topic} and {_HOBBIES[number % len(_HOBBIES)]}."
    if previous and previous["interests"] == interests:
        interests = f"{topic} and {_HOBBIES[(number + 1) % len(_HOBBIES)]}."
    return alias, style, interests


def add(db, parent_id, rank, name, role, region, now):
    """Create one internal digital member under an active manager or the coordinator."""
    now = _timestamp(now)
    parent = _parent(db, parent_id, rank)
    name = _label(name, "name", 60)
    team = re.sub(r" (lead|manager|coordinator|team leader)$", "", parent["role"], flags=re.I)
    suffix = " manager" if rank == "manager" else " specialist"
    role = _label(role, "role", 100) or team[:100 - len(suffix)].rstrip() + suffix
    region = _label(region, "audience focus", 80) or parent["region"]
    alias, personality, interests = _identity(db, parent["sector"], name)
    key = "member-" + uuid4().hex
    db.execute(_INSERT, (key, parent_id, parent["sector"], rank, alias, role, region, personality, interests, now))
    return key


def retire(db, member_id, reason, now, *, replace=False):
    """Retire one identity and keep active teams intact, even at full capacity."""
    now = _timestamp(now)
    if type(replace) is not bool:
        raise ValueError("Choose whether to replace this member.")
    chain = _lineage(db, member_id)
    if len(chain) == 1:
        raise ValueError("The coordinator must remain active.")
    member, parent = chain[:2]
    reason = _label(reason, "retirement reason", 500)
    reports = _reports(db, member_id)
    if reports and (member["rank"] != "manager" or reports > MAX_REPORTS or db.execute(
            "SELECT 1 FROM org_members WHERE parent_id=? AND active=1 AND sector!=? LIMIT 1",
            (member_id, member["sector"])).fetchone()):
        raise ValueError("This reporting chain needs review.")

    # One position opens at the parent. Avoid splitting a team across unrelated
    # regions or overloading the parent if its reports cannot move up together.
    replacement = None
    destination = parent["id"]
    sector_lead = destination == "coordinator" and member["sector"] != "studio"
    if replace or sector_lead or (reports and _reports(db, destination) - 1 + reports > MAX_REPORTS):
        replacement = "member-" + uuid4().hex
        alias, personality, interests = _identity(db, member["sector"], "", member)
        destination = replacement

    from . import org_portraits
    org_portraits.preserve(db)
    db.execute("UPDATE org_members SET active=0,retired_at=?,reason=? WHERE id=?", (now, reason, member_id))
    if replacement:
        db.execute(_INSERT, (replacement, parent["id"], member["sector"], member["rank"], alias,
                             member["role"], member["region"], personality, interests, now))
    if reports:
        db.execute("UPDATE org_members SET parent_id=? WHERE parent_id=? AND active=1", (destination, member_id))
    return replacement
