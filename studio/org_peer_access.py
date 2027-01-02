"""Board membership and scope. A receipt never gives its holder a service permission."""
from dataclasses import dataclass
from functools import cached_property

from . import org_arrivals, org_expenses, org_grants, org_shared_work, org_store as store, org_roster
from .agent_store import digest


UNQUALIFIED_OPERATORS = frozenset(("hosted", "unattributed"))


def installed(db, table="org_peer_entries"):
    return db.table_exists(table)


def install(db):
    # A move back into an old seat must not reopen a previous claim. A change
    # to a manager also changes the effective ancestry of every report.
    if installed(db, "org_peer_positions"):
        return
    db.execute("""CREATE TABLE org_peer_positions(
        actor TEXT PRIMARY KEY, revision BIGINT NOT NULL)""")
    db.execute("""CREATE FUNCTION org_peer_position_changed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO org_peer_positions VALUES(NEW.id,1)
            ON CONFLICT(actor) DO UPDATE SET revision=org_peer_positions.revision+1;
          RETURN NEW;
        END
        $$""")
    db.execute("""CREATE TRIGGER org_peer_position
        AFTER UPDATE OF parent_id,sector,rank,role,active ON org_members FOR EACH ROW
        WHEN (OLD.parent_id IS DISTINCT FROM NEW.parent_id OR OLD.sector IS DISTINCT FROM NEW.sector
              OR OLD.rank IS DISTINCT FROM NEW.rank OR OLD.role IS DISTINCT FROM NEW.role OR OLD.active IS DISTINCT FROM NEW.active)
        EXECUTE FUNCTION org_peer_position_changed()""")
    db.execute("""CREATE TABLE org_peer_operators(
        identity TEXT PRIMARY KEY, operator TEXT NOT NULL)""")


def register(db, applicant, tag):
    """A stable workspace-specific host hint can disqualify, never authorize."""
    if applicant["sponsor"]:
        return
    if not isinstance(tag,str) or len(tag)!=64 or set(tag)-set("0123456789abcdef"):
        raise ValueError("Use the original operator binding.")
    prior=db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s", (applicant["identity"],)).fetchone()
    if prior is None:
        # First attribution can change public evidence independence. Freeze
        # it with publications while existing immutable bindings need no fence.
        db.lock_scope("board-publication")
        db.execute("INSERT INTO org_peer_operators VALUES(%s,%s) ON CONFLICT(identity) DO NOTHING", (applicant["identity"], tag))
        prior=db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s", (applicant["identity"],)).fetchone()
    if prior[0]!=tag:
        raise store.Conflict("Check the original operator binding.")


def _roster_projection(db, actors=None):
    """One current active-roster projection; no second active-member seek.

    A member without an arrival remains in the roster. For placed and
    non-placed arrivals alike, select the latest row before interpreting its
    state, sponsorship or operator. All facts belong to this native statement.
    """
    operator = """(SELECT operator FROM org_peer_operators
                    WHERE identity=a.identity LIMIT 1)"""
    revision = """(SELECT revision FROM org_peer_positions
                    WHERE actor=m.id LIMIT 1)"""
    fields = ("id","name","rank","role","parent_id","sector","created_at")
    members, placed, changes, readers = {}, [], {}, set()
    if actors is None:
        source=org_roster.active_source(db,"m")
        where,params="",()
    else:
        # An ordered point seek avoids repeated whole-roster scans on a
        # small cold table. The exact equality below rejects its successor.
        source="""unnest(%s::text[]) wanted(id) CROSS JOIN LATERAL (
            SELECT id,name,rank,role,parent_id,sector,created_at,ordinal,active
            FROM org_members WHERE id>=wanted.id ORDER BY id LIMIT 1) m"""
        where,params=" AND m.id=wanted.id",(sorted(set(actors)),)
    for row in db.execute(f"""SELECT m.id,m.name,m.rank,m.role,m.parent_id,m.sector,m.created_at,
        a.id AS arrival_id,a.identity,a.reference,a.state,a.sponsor,
        {operator} AS operator,{revision} AS position_revision,
        (SELECT TRUE FROM org_reading WHERE member_id=m.id LIMIT 1) AS reader
        FROM {source} LEFT JOIN LATERAL (
            SELECT candidate.id,candidate.identity,candidate.reference,candidate.state,candidate.sponsor
            FROM org_arrivals candidate WHERE candidate.member=m.id ORDER BY candidate.id DESC LIMIT 1
        ) a ON TRUE WHERE m.active=1{where} ORDER BY m.ordinal""",params):
        actor = row["id"]
        members[actor] = {key:row[key] for key in fields}
        if row["arrival_id"] is not None:
            placed.append(row)
        if row["position_revision"] is not None:
            changes[actor] = row["position_revision"]
        if row["reader"]:
            readers.add(actor)
    arrivals, operators = {}, {}
    # Preserve the arrival-ID order of the former exact placement projection.
    for row in sorted(placed,key=lambda r:r["arrival_id"]):
        actor, tag = row["id"], row["operator"]
        arrivals[actor] = row["identity"],row["reference"],row["state"]
        operators[actor] = "hosted" if row["sponsor"] else tag if tag and tag!="0"*64 else "unattributed"
    return members,arrivals,operators,changes,readers


def _full_roster(db):
    return _roster_projection(db)


def position_revisions(db, actors=None):
    """Seat pins need only their active lineage; a placement stamp binds all revisions."""
    if not installed(db, "org_peer_positions"):
        return {}
    where, params = ("", ()) if actors is None else (
        " WHERE actor=ANY(%s::text[])", (list(actors),))
    return dict(db.execute("SELECT actor,revision FROM org_peer_positions"+where,params))


def active(db):
    if not installed(db,"org_assembly"):
        return False
    from . import cloud_assembly
    row = cloud_assembly.current(db)
    return bool(row and row["state"]=="active")


def sharing(db):
    """Independent CPU and services need an explicit shared-work approval."""
    if not installed(db, "org_shared_work") or not active(db):
        return False
    state = org_shared_work.access(db)
    return state["explicit"] and state["enabled"]


@dataclass(frozen=True)
class Seat:
    key: str
    grant: str
    name: str
    operator: str
    parent: str
    rank: str
    reader: bool


class Scope:
    """One transaction's view. Do not persist this object between requests."""
    def __init__(self, db, now, actor, *, owner=False, read_only=False, _lineage=None):
        self.db, self.now, self.actor, self.owner = db, now, actor, owner
        ctl = org_shared_work.access(db)
        self.goal = org_expenses.objective_id(ctl["goal"])
        self.direction = ctl["goal"] if ctl["explicit"] else ""
        self.enabled = bool(ctl["enabled"])
        self.epoch = ctl["epoch"]
        self._seats = {}
        self._historical_keys = {}
        # The signed status projection is deliberately restricted to the
        # current reporting lineage and cannot issue a board grant.
        self.narrow = narrow = _lineage is not None
        # A writer can change the roster after constructing this scope. Freeze
        # historical attribution with it. Reads have a repeatable snapshot and
        # current work normally never needs the succession history.
        self._retired_roots = None
        if narrow:
            self._retired_roots = set()
        elif db.write:
            self._retired_roots = self._retired_history()
        # Every seat and executable grant uses only the current active
        # roster. Historical attribution is explicit above; placement stamps
        # bind their full revision ledger separately in the placement caller.
        if narrow:
            self._members,self._arrivals,self._ops,self._changes,self._readers = _roster_projection(db,[r["id"] for r in _lineage])
        else:
            self._members,self._arrivals,self._ops,self._changes,self._readers = _full_roster(db)
        if not owner:
            # A paused collaboration grant stops work and chat mutations, not
            # passive replay of authored conversations for a current member.
            # Read-only callers receive no executable grant; eligible_seat()
            # still reflects actual shared-work permission.
            who = self.seat(actor) if read_only else self.eligible_seat(actor)
            if not who or who.reader:
                raise store.Conflict("Recheck the current team, assignment and shared work access.")
            if not read_only and not narrow:
                self.grant = who.grant

    @classmethod
    def current_actors(cls, db, now, actor, actors=(), *, read_only=False, history=False):
        """Only the actual current actor, specified targets and their paths."""
        members=org_roster.active_lineages(db,{actor,*actors})
        try:
            org_roster._lineage(db,actor,members=members)
        except ValueError:
            raise store.Conflict("Recheck the current team, assignment and shared work access.") from None
        scope = cls(db,now,actor,read_only=read_only,_lineage=members.values())
        if history:
            scope._retired_roots = None  # Resolve former-root attribution only if selected evidence needs it.
        return scope

    def with_actors(self, actors):
        """Extend a selected projection with actual referenced reporting paths."""
        members=org_roster.active_lineages(self.db,{self.actor,*actors})
        scope=Scope(self.db,self.now,self.actor,owner=self.owner,read_only=True,_lineage=members.values())
        scope._retired_roots=self._retired_roots
        return scope

    @cached_property
    def _coordinator(self):
        # A full read snapshot already contains every active member. A
        # partial lineage cannot establish that the root is unique.
        active = None if self.narrow or self.db.write else self._members.values()
        return org_roster.coordinator(self.db, active_members=active)

    def seat(self, actor):
        if actor in self._seats:
            return self._seats[actor]
        member = self._members.get(actor)
        arrival = self._arrivals.get(actor)
        if not member or (arrival and arrival[2]!="placed"):
            return None
        chain = []
        p = member
        while p and len(chain) <= len(self._members):
            chain.append((p["id"],p["rank"],p["role"],p["sector"],p["created_at"],self._changes.get(p["id"],0)))
            if p["rank"]=="coordinator":
                break
            p = self._members.get(p["parent_id"])
        if not chain or chain[-1][0]!=self._coordinator:
            return None
        key = digest([self.goal,chain,arrival])
        grant = digest(["peer-v1",key,self.epoch])
        value = Seat(key,grant,member["name"],self._ops.get(actor,"hosted"),
                     member["parent_id"],member["rank"],actor in self._readers)
        self._seats[actor] = value
        return value

    def eligible_seat(self, actor):
        """An owner view can inspect a past receipt even if the seat can no longer work."""
        seat = self.seat(actor) if self.enabled else None
        if seat and not seat.reader:
            return seat

    @classmethod
    def applicant_context(cls, db, now, applicant):
        """The same current seat check as Board, bounded to its reporting path."""
        from . import org_coord_events
        if not sharing(db):
            return {}
        try:
            lineage = org_roster._lineage(db, applicant["member"])
            scope = cls(db, now, applicant["member"], _lineage=lineage)
            placed = org_coord_events.placement(db, scope.actor, scope)
            if placed and placed["id"] == applicant["id"]:
                return scope.organization_context()
        except (store.Conflict, ValueError):
            pass
        return {}

    def organization_context(self):
        """Current voluntarily disclosed direction and reporting context, not authority."""
        if self.owner or not self.direction or not (seat := self.eligible_seat(self.actor)):
            return {}
        chart = dict(purpose=self.direction,
                     coordinator=self._members[self._coordinator]["name"])
        if seat.parent and (lead := self.seat(seat.parent)):
            chart["supervisor"] = lead.name
        return dict(direction=self.direction, role=self._members[self.actor]["role"],
                    rank=seat.rank, organization=chart)

    def circle(self, audience):
        if audience=="studio":
            return {}
        if audience!="team":
            raise ValueError("Choose the team or the whole Studio.")
        who = self.seat(self.actor)
        lead = who.parent if who.rank=="staff" else self.actor
        # Reuse standing-permission branch selection, then bind exact occupied seats.
        return {actor: seat.key for actor in org_grants._scope(self.db,lead,True)
                if (seat:=self.seat(actor)) and not seat.reader}

    def current(self, actor, key):
        actor_seat = self.seat(actor)
        return bool(actor_seat and not actor_seat.reader and actor_seat.key==key)

    def historical(self, actor, key):
        """Read-only seat continuity for exact root replacements; never authority."""
        if actor not in self._historical_keys:
            seat = self.seat(actor)
            keys = self._historical_keys[actor] = set()
            if seat and not seat.reader and installed(self.db,"org_succession_history"):
                old_by_new = dict(self.db.execute(
                    "SELECT new_key,old_key FROM org_succession_history WHERE actor=%s",(actor,)))
                cursor = seat.key
                while cursor in old_by_new and old_by_new[cursor] not in keys:
                    cursor = old_by_new[cursor]
                    keys.add(cursor)
        return key in self._historical_keys[actor]

    def _retired_history(self):
        if not installed(self.db, "org_founder_successions"):
            return set()
        return set(map(tuple,self.db.execute("""SELECT a.member,s.previous_key
            FROM org_founder_successions s JOIN org_arrivals a ON a.id=s.previous
            WHERE s.state='placed'""")))

    def retired_root_history(self, actor, key):
        """Public/audience-bound historical attribution only, no root authority."""
        if self._retired_roots is None:
            self._retired_roots = self._retired_history()
        return (actor,key) in self._retired_roots

    def history_permits(self, circle):
        return self.owner or not circle or self.historical(self.actor,circle.get(self.actor))

    def permits(self, circle):
        return self.owner or not circle or self.seat(self.actor).key==circle.get(self.actor)

    def oversees(self, actor):
        """Strict current reporting line for task review, never a tool grant."""
        if self.owner or actor==self.actor:
            return False
        manager = self.seat(self.actor)
        if not manager or manager.reader or manager.rank=="staff":
            return False
        return self.actor in self.supervisors(actor)

    def supervisors(self, actor):
        """Current strict reporting line, including only eligible managers."""
        while actor and (seat:=self.seat(actor)) and not seat.reader:
            actor = seat.parent
            manager = self.seat(actor)
            if manager and not manager.reader and manager.rank!="staff":
                yield actor

    def independent(self, author, user):
        origin, other = self.seat(author), self.seat(user)
        return bool(user!=author and origin and other and origin.operator!=other.operator
                    and not UNQUALIFIED_OPERATORS.intersection((origin.operator, other.operator)))
