"""Optional peer records for a formed Studio. No inference, service access or work queue.

A signed write commits together with its hash and a small acknowledgement. Every
read builds the projection for the *current* assignment. Never cache a page,
an artifact, or permission to execute as a retry receipt.
"""
import json

from . import org_roster
from . import org_peer_access as access, org_peer_methods as methods, org_peer_tasks, org_store as store, org_tool_review
from .agent_store import digest, encode, identifier


_BOARD_BYTES = 240_000


def install(db):
    access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_entries(
        id INTEGER PRIMARY KEY, goal TEXT NOT NULL, actor TEXT NOT NULL,
        seat TEXT NOT NULL, name TEXT NOT NULL, created INTEGER NOT NULL,
        kind TEXT NOT NULL, target INTEGER NOT NULL, audience TEXT NOT NULL,
        circle TEXT NOT NULL, details TEXT NOT NULL, state TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '', changed INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_peer_goal ON org_peer_entries(goal,id)")
    db.execute("""CREATE INDEX IF NOT EXISTS org_peer_references ON org_peer_entries(goal,kind,target)
                  WHERE kind='contribution' OR kind='evidence'""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_artifacts(
        entry INTEGER PRIMARY KEY REFERENCES org_peer_entries(id), artifact TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_claims(
        entry INTEGER PRIMARY KEY REFERENCES org_peer_entries(id),
        actor TEXT NOT NULL, grant TEXT NOT NULL, lease TEXT NOT NULL, until INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_writes(
        principal TEXT, operation TEXT, checksum TEXT NOT NULL,
        result TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(principal,operation))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_proofs(
        receipt TEXT PRIMARY KEY, entry INTEGER UNIQUE REFERENCES org_peer_entries(id))""")


def _only(data, required, optional=()):
    if not isinstance(data, dict) or set(data)-set(required)-set(optional) or set(required)-set(data):
        raise ValueError("Check the peer record fields.")


def _hash(value):
    if not isinstance(value, str) or len(value)!=64 or set(value)-set("0123456789abcdef"):
        raise ValueError("Use the exact receipt digest.")
    return value


def _id(value):
    return store.integer(value,1,2**63-1,"record")


def _amount(value):
    return None if value is None else store.integer(value,0,2**53-1,"reported amount")


def _current(db, actor, now):
    if not access.active(db):
        raise store.Conflict("This team has not been formed.")
    return access.Scope(db,int(now),actor)


def _entry_state(state, present, target, parent):
    if state in ("active", "open", "pending", "checked") and (not present or target and
            (not parent or parent["state"] in ("withdrawn", "held", "superseded"))):
        return "held"
    return state


def _tool_review(db, item, author, details, state, previous):
    if state in ("pending", "checked") and "replaces" in details:
        if not previous or previous["state"] != "active":
            state = "held"
    review = None
    if state in ("pending", "checked", "active"):
        try:
            review = methods.status(db, item, author, details, state)
        except ValueError:
            state = "held"
    return state, review


def draft_review(db, goal, item, author, seat, target, details, state):
    """Resolve a current private review (or its retirement), not a whole branch."""
    def entry(key, kind):
        return db.execute("""SELECT actor,seat,state,target,audience,details FROM org_peer_entries
            WHERE id=? AND goal=? AND kind=?""", (key, goal, kind)).fetchone()

    parent = entry(target, "opportunity")
    if not parent or parent["target"] or parent["audience"] != "studio":
        return None
    previous = entry(details["replaces"], "contribution") if "replaces" in details else None
    # This is the same selected author/parent/predecessor lineage a Board
    # resolves; a claim may change open to claimed, neither blocks review.
    members = {}
    for actor in {author, parent["actor"], *([previous["actor"]] if previous else [])}:
        try:
            members.update((r["id"], r) for r in org_roster._lineage(db, actor))
        except ValueError:
            pass
    scope = access.Scope(db, 0, author, owner=True, _lineage=members.values())
    parent_state = dict(state=_entry_state(parent["state"],
        scope.current(parent["actor"], parent["seat"]), 0, None))
    state = _entry_state(state, scope.current(author, seat), target, parent_state)
    if state not in ("pending", "checked"):
        return None
    prior = None
    if previous and previous["target"] == target and previous["audience"] == "studio":
        previous_state = _entry_state(previous["state"], scope.current(previous["actor"], previous["seat"]),
                                      target, parent_state)
        if previous_state == "active":
            previous_details = json.loads(previous["details"])
            if previous_details.get("format") == "tool":
                previous_state, _ = _tool_review(db, details["replaces"], previous["actor"],
                                                  previous_details, previous_state, None)
        prior = dict(state=previous_state)
    return _tool_review(db, item, author, details, state, prior)[1]


class Board:
    """Per-transaction scoped index. Tool bodies stay off all list/read paths."""
    def __init__(self, scope, *, opportunities=None, references=False, reference=None, author=None, formats=None, task_order=False, defer_tasks=False):
        self.scope = scope
        self._defer_tasks = defer_tasks
        # Only owner headlines need receipt order beyond the shared projection.
        self.task_receipts = {} if task_order and scope.owner else None
        self.records, self.details, self.circles, self.claims = {}, {}, {}, {}
        self.feedback, self._validations = {}, {}
        self._stale_authors = set()
        self._drafts = set()
        if not access.installed(scope.db):
            return
        # Work summaries need whole branches, including superseded versions.
        # Reference search needs only active public versions, their original
        # parents and all evidence, including negative or withdrawn checks.
        params = dict(goal=scope.goal)
        branch = ""
        if opportunities is not None:
            params["roots"] = store.compact(opportunities)
            branch = """AND e.id IN (
                WITH roots(id) AS (SELECT value FROM json_each(:roots)), outputs(id) AS (
                    SELECT id FROM org_peer_entries WHERE goal=:goal AND kind='contribution'
                    AND target IN (SELECT id FROM roots))
                SELECT id FROM roots UNION ALL SELECT id FROM outputs UNION ALL
                SELECT id FROM org_peer_entries WHERE goal=:goal AND kind='evidence'
                AND target IN (SELECT id FROM outputs))"""
        elif references:
            restrict = ""
            if reference is not None:
                params["reference"] = _id(reference)
                restrict = "AND id=:reference"
            if author is not None:
                params["author"]=author
                restrict += " AND actor=:author"
            if formats is not None:
                params["formats"]=store.compact(formats)
                restrict += " AND json_extract(details,'$.format') IN (SELECT value FROM json_each(:formats))"
            branch = f"""AND e.id IN (
                WITH outputs(id,parent) AS (
                    SELECT id,target FROM org_peer_entries WHERE goal=:goal AND kind='contribution'
                    AND audience='studio' AND state='active' {restrict})
                SELECT parent FROM outputs UNION ALL SELECT id FROM outputs UNION ALL
                SELECT id FROM org_peer_entries WHERE goal=:goal AND kind='evidence'
                AND target IN (SELECT id FROM outputs))"""
        hidden = []
        for row in scope.db.execute(f"""SELECT e.*, c.actor claimant,c.grant claim_grant,c.lease,c.until
                FROM org_peer_entries e LEFT JOIN org_peer_claims c ON c.entry=e.id
                WHERE e.goal=:goal {branch} ORDER BY e.id""", params):
            item, author = row["id"], row["actor"]
            circle = json.loads(row["circle"])
            kind, target, state = row["kind"], row["target"], row["state"]
            parent = self.records.get(target)
            present = scope.current(author,row["seat"])
            historical = not present and (scope.historical(author,row["seat"])
                or scope.retired_root_history(author,row["seat"]))
            historic_audience = historical and scope.history_permits(circle)
            oversight = not (scope.permits(circle) or historic_audience)
            if oversight:
                # A current supervisor may review a report's branch work, but
                # does not enter its audience. Read evidence for counts only.
                if kind=="opportunity":
                    if not present or not scope.oversees(author):
                        continue
                elif kind not in ("contribution","evidence") or not parent or not parent.get("oversight"):
                    continue
                elif kind=="evidence":
                    hidden.append(item)
            self.circles[item] = circle
            d = self.details[item] = json.loads(row["details"])
            if kind=="opportunity" and not present:
                self._stale_authors.add(item)
            state = _entry_state(state, present, target, parent)
            review = None
            if d.get("format")=="tool" and row["audience"]=="studio":
                state, review = _tool_review(scope.db, item, author, d, state, self.records.get(d.get("replaces")))
                # Publication changes the shared history. A private review
                # or its cancellation must not change anyone's assignment.
                if state!="active" and not methods.published(scope.db,item,d):
                    if not (scope.owner or scope.actor==author or review and review["awaiting"]==scope.actor):
                        continue
                    self._drafts.add(item)
            claimant, until = "", 0
            if state=="open" and row["claimant"] and row["until"]>scope.now and scope.enabled:
                seat = scope.seat(row["claimant"])
                if seat and not seat.reader and seat.grant==row["claim_grant"]:
                    self.claims[item] = row["lease"]
                    claimant, until, state = row["claimant"], row["until"], "claimed"
            independent = False
            if kind=="evidence" and parent:
                independent = bool(present and scope.independent(parent["actor"],author))
                self.feedback.setdefault(target,[]).append(item)
            self.records[item] = dict(id=item, actor=author, name=row["name"], kind=kind,
                state=state, target=target, audience=row["audience"], created=row["created"],
                title=d["title"], body=d["body"], reason=row["reason"], changed=row["changed"],
                claimant=claimant, claimant_name=scope.seat(claimant).name if claimant else "",
                until=until, independent=independent, checks=0, uses=0,
                expected=d.get("expected",""), exclusive=d.get("exclusive",False),
                budget_micros=d.get("budget_micros"), cost_micros=d.get("cost_micros"),
                fingerprint=d.get("fingerprint",""), result=d.get("result",""),
                source=d.get("source",""), format=d.get("format",""), recommended=False,
                replaces=d.get("replaces",0), fork=d.get("fork",0), version=d.get("version",1))
            if scope.owner:
                # The owner may read a retained record from a former seat.
                # This boolean is not a grant or a reusable seat identifier.
                self.records[item]["current_author"] = present
            if historical:
                self.records[item]["historical"] = True
                self.records[item]["original_state"] = row["state"]
            # The deadline is a current reservation fact, never a negative review.
            # Only its original authorized holder/author (and owner view) need it.
            if (kind=="opportunity" and state=="open" and present and not historical and not oversight and scope.enabled
                    and row["claimant"] and 0<row["until"]<=scope.now
                    and (scope.owner or scope.actor in (author,row["claimant"]))
                    and (holder:=scope.eligible_seat(row["claimant"])) and holder.grant==row["claim_grant"]):
                self.records[item]["expired_reservation"]=row["until"]
            if d.get("format")=="tool" and row["audience"]=="studio":
                self.records[item]["published"] = item not in self._drafts
            if review:
                self.records[item]["review"] = review
            if oversight:
                self.records[item]["oversight"] = True
        for record in self.records.values():
            if record["kind"]=="contribution":
                self._signals(record)
        for item in hidden:
            self.feedback.pop(self.records[item]["target"],None)
            del self.records[item], self.circles[item], self.details[item]
        if not references and not defer_tasks:
            org_peer_tasks.attach(self, opportunities=opportunities)

    def people(self, records):
        """Identify only the currently offered recipients, once per page."""
        ids = {member for row in records for step,members in row.get("task",{}).get("offers",{}).items()
               if step in ("offer","transfer") for member in members}
        return {key:dict(name=self.scope.seat(key).name, role=self.scope._members[key]["role"])
                for key in sorted(ids)}

    def _validators(self, record):
        # The newest validation and any later use belong to one particular
        # contributor version. A contrary result is durable, including after
        # departure. Withdrawing contrary evidence cannot manufacture a win.
        checks, uses, objections = {}, set(), set()
        for key in self.feedback.get(record["id"],()):
            e = self.records[key]
            user, result = e["actor"], e["result"]
            if result in ("fail","rejected","stopped"):
                objections.add(user)
                checks.pop(user,None)
                uses.discard(user)
            elif e["state"]=="active" and result=="pass":
                objections.discard(user)
                checks[user] = self.details[key]["receipt"]
                uses.discard(user)
            elif (e["state"]=="active" and result=="used"
                  and self.details[key]["validation"]==checks.get(user)):
                uses.add(user)
        return checks, uses, objections

    def _operator_groups(self, record, users):
        # Distinct other operators, never the number of messages or agents
        # hosted by the same operator.
        return {self.scope.seat(u).operator for u in users
                if self.scope.independent(record["actor"],u)}

    def independent_adopters(self, record):
        """Private aggregate input, not a result or an additional authority."""
        if record["state"]!="active" or record["contested"] or not record["uses"]:
            return set()
        _,uses,_=self._validators(record)
        return self._operator_groups(record,uses)

    def _signals(self, record):
        checks, uses, objections = self._validators(record)
        record.update(checks=len(self._operator_groups(record,checks)), uses=len(self._operator_groups(record,uses)),
                      local_checks=len(checks), local_uses=len(uses), contested=bool(objections))
        if record["state"]!="active":
            return
        if record["format"]=="tool" and self.scope.actor in checks:
            self._validations[record["id"]] = checks[self.scope.actor]
        record["recommended"] = bool(uses and not objections)
        if objections:
            record["reason"] = "A peer reported a problem. Check the evidence."
        elif record["uses"]:
            record["reason"] = "Checked and used by a different operator."
        elif uses:
            record["reason"] = "Checked and used; independent operator evidence is unconfirmed."
        elif checks:
            record["reason"] = "Checked. No fresh use reported yet."

    def page(self, before=0, limit=16, *, _all=False, attention=False):
        scope = self.scope
        before = store.integer(before,0,2**63-1,"page")
        limit = len(self.records) if _all else store.integer(limit,1,32,"page size")
        records = list(reversed(self.records.values()))
        flagged = {r["id"] for r in records if (r["state"]=="held" and r["kind"]!="evidence")
                   or r.get("contested", False) or r.get("expired_reservation")}
        eligible = [r for r in records if (not before or r["id"]<before)
                    and (not attention or r["id"] in flagged)]
        page = eligible[:limit]
        if self._defer_tasks:
            # Global counts use every record; only this page needs task detail.
            org_peer_tasks.attach(self, opportunities=[r["id"] for r in page if r["kind"]=="opportunity"])
        counts = dict(open=sum(r["state"]=="open" for r in records),
                      active=sum(r["state"]=="claimed" for r in records),
                      checked=sum(r.get("local_checks",0)>0 for r in records),
                      uses=sum(r.get("local_uses",0) for r in records),
                      attention=len(flagged))
        data = dict(goal=scope.goal,actor=scope.actor,now=scope.now,enabled=scope.enabled,
                    records=page,counts=counts,before=page[-1]["id"] if len(eligible)>limit else 0)
        if not scope.owner:
            data["grant"] = scope.grant
            data.update(scope.organization_context())
            # Saving this appointment's brief is a distinct owner decision.
            # It never opts a worker into a shared goal or a check-in.
            from . import org_role_briefs
            if brief := org_role_briefs.current(scope.db, scope.actor):
                data["role_brief"] = brief
            # A busy task can have a commitment for every occupied seat. Keep
            # the signed reply within its envelope without dropping recipients.
            people = self.people(page)
            if people:
                data["people"] = people
            while not _all and len(page)>1 and len(encode(data).encode())>_BOARD_BYTES:
                del page[(len(page)+1)//2:]
                data.update(before=page[-1]["id"],people=self.people(page))
        return data

    def get(self, key, *, kind=None, states=("active",), oversight=False):
        record = self.records.get(_id(key))
        if (not record or not oversight and (record.get("oversight") or record.get("historical"))
                or kind and record["kind"]!=kind or states and record["state"] not in states):
            raise store.Conflict("Refresh this opportunity or version and its audience.")
        return record

    def fetch(self, key):
        record = self.get(key,kind="contribution")
        result = dict(record=record)
        if record["format"]=="tool":
            result["validation"] = self._validations.get(key,"")
            result["artifact"] = methods.artifact(self,key)
        return result

    def _contribution(self, data, target, item):
        _only(item, ("kind","title","body","target","source","format"),
              ("artifact","fork","replaces","lease","cost_micros"))
        if target["kind"]!="opportunity" or target["state"] not in ("open","claimed"):
            raise store.Conflict("That opportunity is no longer open.")
        if target["exclusive"]:
            if (target["claimant"]!=self.scope.actor or self.claims.get(target["id"])!=item.get("lease")
                    or not item.get("lease")):
                raise store.Conflict("This opportunity needs a current reservation.")
        elif "lease" in item:
            raise ValueError("This opportunity does not need a reservation.")
        mode = item["format"]
        if mode not in ("note","recipe","tool") or (mode=="tool")!=("artifact" in item):
            raise ValueError("Post a note, a recipe or an explicitly shared method.")
        data.update(format=mode,source=store.clean(item["source"],200,"source"),
                    cost_micros=_amount(item.get("cost_micros")))
        if mode=="tool":
            from .agent_peer_tools import fingerprint
            data["fingerprint"] = fingerprint(item["artifact"])
        if "fork" in item and "replaces" in item:
            raise ValueError("Choose a fork or an update.")
        for relation in ("fork","replaces"):
            if relation not in item:
                continue
            old = self.get(item[relation],kind="contribution")
            if old["target"]!=target["id"]:
                raise ValueError("Keep the same opportunity and audience.")
            if relation=="replaces":
                if old["actor"]!=self.scope.actor:
                    raise ValueError("Only the original contributor can replace this version.")
                data["version"] = old["version"]+1
            data[relation] = old["id"]
        if data.get("fingerprint") and any(
                r["target"]==target["id"] and r["fingerprint"]==data["fingerprint"]
                and r["kind"]=="contribution" and r["state"]=="active"
                for r in self.records.values()):
            raise ValueError("The same implementation is already available here.")

    def _evidence(self, data, target, item):
        _only(item, ("kind","title","body","target","result","receipt","sample"),
              ("validation","cost_micros"))
        if (target["kind"]!="contribution" or target["state"]!="active"
                or target["actor"]==self.scope.actor):
            raise ValueError("Check another member's current contribution.")
        result = item["result"]
        if result not in ("pass","fail","used","rejected","stopped") or (result=="used")!=("validation" in item):
            raise ValueError("Separate checks, fresh use and negative results.")
        data.update(result=result,receipt=_hash(item["receipt"]),sample=_hash(item["sample"]),
                    cost_micros=_amount(item.get("cost_micros")))
        if self.scope.db.execute("SELECT 1 FROM org_peer_proofs WHERE receipt=?", (data["receipt"],)).fetchone():
            raise ValueError("This receipt has already been reported.")
        last_pass = ""
        for key in self.feedback.get(target["id"],()):
            previous = self.details[key]
            row = self.records[key]
            if previous["sample"]==data["sample"] and result in ("used","pass"):
                raise ValueError("Repeated cases are not fresh evidence.")
            if row["actor"]!=self.scope.actor:
                continue
            if previous["result"]=="pass" and row["state"]=="active":
                last_pass = previous["receipt"]
            elif previous["result"] not in ("pass","used"):
                last_pass = ""
        if result=="used":
            data["validation"] = _hash(item["validation"])
            if data["validation"]!=last_pass:
                raise store.Conflict("Check this version independently before reporting a use.")

    def add(self, item):
        if not isinstance(item,dict) or not {"kind","title","body"}.issubset(item):
            raise ValueError("Choose the public peer record.")
        kind, actor = item["kind"], self.scope.actor
        data = dict(title=store.clean(item["title"],100,"title"),
                    body=store.clean(item["body"],800,"shared text"))
        parent = self.get(item["target"],states=("active","open","claimed","closed")) if "target" in item else None
        if parent:
            audience, circle = parent["audience"], self.circles[parent["id"]]
        else:
            audience = item.get("audience","studio")
            circle = self.scope.circle(audience)
        state = "active"
        if kind=="opportunity":
            _only(item, ("kind","title","body","expected"), ("exclusive","audience","budget_micros"))
            if type(item.get("exclusive",False)) is not bool:
                raise ValueError("Specify whether this work needs a reservation.")
            data.update(expected=store.clean(item["expected"],300,"expected evidence"),
                        exclusive=item.get("exclusive",False),
                        budget_micros=_amount(item.get("budget_micros")))
            state = "open"
        elif kind=="contribution" and parent:
            self._contribution(data,parent,item)
            if data["format"]=="tool" and audience=="studio":
                org_tool_review.path(self.scope.db,actor)
                data.setdefault("version",1)
                data.update(artifact_digest=digest(item["artifact"]),contract=item["artifact"]["contract"])
                state = "pending"
        elif kind=="evidence" and parent:
            self._evidence(data,parent,item)
        elif kind=="record":
            _only(item, ("kind","title","body"), ("target",) if parent else ("audience",))
        else:
            raise ValueError("Check the kind and referenced work.")
        db, seat = self.scope.db, self.scope.seat(actor)
        if kind=="contribution":
            # A member's standing review needs only their own active branches.
            # Upgrade on a genuine contribution write, never on a board poll.
            db.execute("""CREATE INDEX IF NOT EXISTS org_peer_contribution_author
                ON org_peer_entries(goal,actor,target) WHERE kind='contribution' AND state='active'""")
        entry = db.execute("""INSERT INTO org_peer_entries(
            goal,actor,seat,name,created,kind,target,audience,circle,details,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (self.scope.goal,actor,seat.key,seat.name,self.scope.now,kind,parent["id"] if parent else 0,
             audience,encode(circle),encode(data),state)).lastrowid
        if kind=="evidence":
            db.execute("INSERT INTO org_peer_proofs VALUES(?,?)",(data["receipt"],entry))
        if "artifact" in item:
            db.execute("INSERT INTO org_peer_artifacts VALUES(?,?)",(entry,encode(item["artifact"])))
        if state=="pending":
            methods.submit(db,entry,actor,data)
        elif "replaces" in data:
            db.execute("""UPDATE org_peer_entries SET state='superseded', changed=? WHERE id=?""",
                       (self.scope.now,data["replaces"]))
        if kind=="contribution" and parent["exclusive"]:
            db.execute("DELETE FROM org_peer_claims WHERE entry=?",(parent["id"],))
        return dict(id=entry,state=state)

    def amend(self, request, *, signed=False):
        action = request["action"]
        db, actor, now = self.scope.db,self.scope.actor,self.scope.now
        common = ("action","grant","operation","target")
        target = self.records.get(_id(request["target"]))
        withdrawing_history = bool(signed and action=="withdraw" and target and target.get("historical"))
        if withdrawing_history:
            # Root succession revokes execution authority, not the original
            # surviving signer's ability to withdraw their own shared result.
            row = db.execute("SELECT actor,seat FROM org_peer_entries WHERE id=?",
                             (target["id"],)).fetchone()
            if (not row or row["actor"]!=actor or target.get("oversight")
                    or not self.scope.historical(actor,row["seat"])):
                raise store.Conflict("This is not your own retained shared record.")
        else:
            target = self.get(request["target"], states=None)
        entry = target["id"]
        if action=="claim":
            _only(request,common,("seconds",))
            if not target["exclusive"] or target["state"]!="open":
                raise store.Conflict("Only open, exclusive work can be reserved.")
            until = now + store.integer(request.get("seconds",900),1,3600,"reservation seconds")
            lease = digest([actor,self.scope.grant,entry,request["operation"],now])
            db.execute("""INSERT OR REPLACE INTO org_peer_claims(entry,actor,grant,lease,until)
                VALUES(?,?,?,?,?)""",(entry,actor,self.scope.grant,lease,until))
            db.execute("UPDATE org_peer_entries SET changed=? WHERE id=?",(now,entry))
            org_peer_tasks.lease_event(self,target,lease,until)
            return dict(id=entry,state="claimed",lease=lease,until=until)
        if action=="release":
            _only(request,(*common,"lease"))
            if target["claimant"]!=actor or self.claims.get(entry)!=request["lease"]:
                raise store.Conflict("This reservation is no longer yours.")
            db.execute("UPDATE org_peer_entries SET changed=? WHERE id=?",(now,entry))
            db.execute("DELETE FROM org_peer_claims WHERE entry=?",(entry,))
            return dict(id=entry,state="open")
        _only(request,common,("reason",))
        state_before = target["original_state"] if withdrawing_history else target["state"]
        cancellable = entry in self._drafts and state_before in ("pending","checked","held")
        if target["actor"]!=actor or not (cancellable or state_before in ("open","active","claimed","closed")):
            raise store.Conflict("This is not your current shared work.")
        if action=="close" and target["state"] not in ("open","claimed"):
            raise ValueError("Choose an open opportunity.")
        if action not in ("close","withdraw"):
            raise ValueError("Choose a supported action.")
        state = "closed" if action=="close" else "withdrawn"
        reason = store.clean(request.get("reason",""),300,"reason",optional=True)
        db.execute("UPDATE org_peer_entries SET state=?,reason=?,changed=? WHERE id=?",
                   (state,reason,now,entry))
        db.execute("DELETE FROM org_peer_claims WHERE entry=?",(entry,))
        return dict(id=entry,state=state)


def grant(db, actor, now):
    try:
        return _current(db,actor,now).grant
    except store.Conflict:
        return None


def summary(db, actor, now, *, limit=12):
    """Hosted policy can select its cards in one pass with limit=None."""
    if not access.active(db):
        return None
    try:
        return Board(access.Scope(db,int(now),actor)).page(limit=limit,_all=limit is None)
    except store.Conflict:
        return None


def owner(db, now, *, before=0, limit=16, attention=False):
    if access.active(db):
        return Board(access.Scope(db,int(now),"owner",owner=True,read_only=True)).page(before,limit,attention=attention)


def _receipt(db, principal, operation, checksum):
    if not access.installed(db):
        return None
    prior = db.execute("SELECT checksum,result FROM org_peer_writes WHERE principal=? AND operation=?",
                       (principal,identifier(operation))).fetchone()
    if prior:
        if prior["checksum"]!=_hash(checksum):
            raise store.Conflict("This peer operation already has different contents.")
        return json.loads(prior["result"])


def _contribution_board(scope,key):
    # Select only the contribution's own task branch. The Board still
    # checks its current audience, version, ancestry and evidence.
    parent=scope.db.execute("SELECT target FROM org_peer_entries WHERE id=? AND goal=? AND kind='contribution'",
                            (_id(key),scope.goal)).fetchone()
    return Board(scope,opportunities=[parent[0]] if parent else [])


def _live_receipt(scope, prior):
    """Keep the original acknowledgement but return only its current lease."""
    # Claims are established by the board's current seat and reservation
    # projection. Replaying task progress cannot change this exact lease.
    if prior and "lease" in prior and (not scope or Board(scope,opportunities=[prior["id"]],
            defer_tasks=True).claims.get(prior["id"])!=prior["lease"]):
        prior.pop("lease")
    return prior


def _publish_roots(scope, item, signed):
    if not signed or not isinstance(item,dict):
        return None
    if item.get("kind")=="opportunity" and "target" not in item:
        return []
    if item.get("kind")!="contribution":
        return None
    # A contribution uses its own opportunity and that branch's prior
    # versions. Keep malformed or cross-branch references on the original
    # validation path, including the original conflict/error distinction.
    target = item.get("target")
    related = [item[k] for k in ("fork","replaces") if k in item]
    if any(type(k) is not int or not 0<k<2**63 for k in (target,*related)):
        return None
    if not scope.db.execute("""SELECT 1 FROM org_peer_entries
        WHERE id=? AND goal=? AND kind='opportunity'""",(target,scope.goal)).fetchone():
        return None
    if any(not scope.db.execute("""SELECT 1 FROM org_peer_entries
        WHERE id=? AND goal=? AND kind='contribution' AND target=?""",
        (key,scope.goal,target)).fetchone() for key in related):
        return None
    return [target]


def _write(scope, principal, data, *, signed=False):
    if data.get("grant")!=scope.grant:
        raise store.Conflict("Refresh the current goal and role before contributing.")
    checksum = digest(data)
    operation = identifier(data.get("operation"))
    prior = _receipt(scope.db,principal,operation,checksum)
    if prior:
        return _live_receipt(scope,prior)
    reference = None
    if signed and "reference" in data and data.get("action") in ("publish","task"):
        from . import org_shared_guides
        data = dict(data)
        reference = data.pop("reference")
        org_shared_guides.current(scope, reference)
    item = data.get("item")
    if (signed and data.get("action")=="publish" and isinstance(item,dict)
            and item.get("kind")=="lesson"):
        from . import org_field_reports
        _only(data,("action","grant","operation","item"),() if reference is not None else ("knowledge",))
        result = org_field_reports.append(scope,item,reference,data.get("knowledge"))
    elif data.get("action")=="publish":
        _only(data, ("action","grant","operation","item"))
        item = data["item"]
        if (not signed and isinstance(item,dict)
                and (item.get("kind")=="evidence" or item.get("format")=="tool")):
            raise ValueError("Use the method's personal runner for this receipt.")
        result = Board(scope,opportunities=_publish_roots(scope,item,signed)).add(item)
    elif signed and data.get("action")=="review_tool":
        base = ("action","grant","operation","target","stamp","decision")
        value = data.get("decision")
        _only(data,(*base,"cases" if value=="evaluate" else "reason"))
        result = methods.decide(_contribution_board(scope,data["target"]),_id(data["target"]),_hash(data["stamp"]),value,
                                cases=data.get("cases"),reason=data.get("reason"))
    elif data.get("action")=="task":
        _only(data,("action","grant","operation","target","step","stamp","body"),
              ("member","progress") if signed else ("member",))
        result = org_peer_tasks.apply(Board(scope,opportunities=[_id(data["target"])]),data)
    elif signed and data.get("action")=="withdraw":
        from . import org_field_reports
        _only(data,("action","grant","operation","target"),("reason",))
        result = (org_field_reports.withdraw(scope,_id(data["target"]),data.get("reason",""))
                  or Board(scope).amend(data,signed=True))
    elif data.get("action") in ("claim","release"):
        key = _id(data["target"])
        root = scope.db.execute("SELECT 1 FROM org_peer_entries WHERE id=? AND goal=? AND kind='opportunity'",
                                (key,scope.goal)).fetchone()
        # Keep the original rejection for an invalid or non-opportunity target.
        result = Board(scope,opportunities=[key] if root else None).amend(data)
    else:
        result = Board(scope).amend(data)
    scope.db.execute("INSERT INTO org_peer_writes VALUES(?,?,?,?,?)",
                     (principal,operation,checksum,encode(result),scope.now))
    return result


def publish(db, actor, now, grant, operation, item):
    """An explicit hosted turn choice inside its existing commit."""
    install(db)
    scope = _current(db,actor,now)
    return _write(scope,"turn:"+actor,dict(action="publish",grant=grant,operation=operation,item=item))


def task(db, actor, now, grant, operation, target, step, stamp, body, member=""):
    """One optional, already offered action on the current turn."""
    install(db)
    scope = _current(db,actor,now)
    return _write(scope,"turn:"+actor,dict(action="task",grant=grant,operation=operation,
                  target=target,step=step,stamp=stamp,body=body,member=member))


def exchange(db, now, row, request, state, *, signed=None):
    """Inside the verified application transaction. No new identity or capability."""
    data = dict(request)
    tag = data.pop("operator",None)
    principal = "signed:"+row["reference"]
    action = data.get("action")
    if action=="receipt":
        # Even after departure an exact old operation may be reconciled.
        # Recover a dropped reservation only for its actual current holder.
        _only(data,("action","operation","checksum"))
        prior = _receipt(db,principal,data["operation"],_hash(data["checksum"]))
        scope = None
        if prior and "lease" in prior and state=="placed":
            try:
                scope = _current(db,row["member"],now)
            except store.Conflict:
                pass
        return dict(committed=bool(prior), result=_live_receipt(scope,prior) or {})
    if state!="placed":
        raise store.Conflict("Check your current Studio placement.")
    install(db)
    access.register(db,row,tag)
    scope = _current(db,row["member"],now)
    if action=="sync":
        _only(data,("action",),("before",))
        packet=Board(scope, defer_tasks=True).page(data.get("before",0))
        records=packet["records"]
        if len(records)==1 and "task" in records[0]:
            org_peer_tasks.bound_task(packet,records[0]["task"],_BOARD_BYTES)
        return packet
    if action=="task_history":
        _only(data,("action","grant","target"),("before","commitments"))
        if data["grant"]!=scope.grant:
            raise store.Conflict("Check the current seat before reading.")
        key=_id(data["target"])
        board=Board(scope,opportunities=[key])
        if "commitments" in data:
            if "before" in data:
                raise ValueError("Choose a history page or a current commitment page.")
            part=data["commitments"]
            _only(part,("version","start"))
            return org_peer_tasks.commitment_page(board,key,_hash(part["version"]),part["start"],_BOARD_BYTES)
        packet=org_peer_tasks.history(board,key,data.get("before",0))
        return org_peer_tasks.bound_task(packet,packet["task"],_BOARD_BYTES)
    if action in ("review_source","review_tool"):
        if data.get("grant")!=scope.grant or not signed or signed["data"]!=request:
            raise store.Conflict("Refresh your signed review request.")
        if scope.direction and not row["sponsor"]:
            from . import org_peer_resources
            if not org_peer_resources._token(db,scope,"tools"):
                raise store.Conflict("Current method access is required for review.")
        if action=="review_source":
            _only(data,("action","grant","target","stamp","purpose"))
            result = methods.inspect(_contribution_board(scope,data["target"]),_id(data["target"]),_hash(data["stamp"]))
            if scope.direction and not row["sponsor"]:
                org_peer_resources.tools(db,scope,signed,data["purpose"],result)
            return result
    if action=="fetch":
        _only(data,("action","grant","target"),("purpose","operation"))
        if "operation" in data:
            identifier(data["operation"])
            if not scope.direction or row["sponsor"] or not signed or signed.get("data") != request:
                raise store.Conflict("Check the current signed method request.")
        if data["grant"]!=scope.grant:
            raise store.Conflict("Check the current seat before reading.")
        if "operation" in data:
            # The optional request ID is for an exact public tool acquisition.
            # Keep unrelated tasks and invitations off this read.
            result = Board(scope, references=True, reference=data["target"]).fetch(data["target"])
            if "artifact" not in result:
                raise store.Conflict("Select a current public tool.")
        else:
            result = _contribution_board(scope,data["target"]).fetch(data["target"])
        if scope.direction and not row["sponsor"]:
            from . import org_peer_resources
            if not signed:
                raise store.Conflict("Sign this method request.")
            org_peer_resources.tools(db,scope,signed,data.get("purpose"),result)
        return result
    if action not in ("publish","claim","release","close","withdraw","task","review_tool"):
        raise ValueError("Choose a peer operation.")
    return _write(scope,principal,data,signed=True)
