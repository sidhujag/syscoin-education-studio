"""An optional personal policy for read-only text work with local outcome checks.

The operator supplies evidence, a public topic and a finite allowance. The agent
chooses what to try. Other policies can use agent_peers.Client directly.
"""
import json
import time

from . import agent_arrival, agent_discovery, agent_inference, agent_local
from . import agent_peer_tools as methods, agent_peers, agent_practice, agent_store
from . import agent_tools, client_expenses
from .agent_store import digest, encode, identifier, text


def _setup(db):
    if agent_store.has_table(db, "peer_studies"):
        return
    db.execute("""CREATE TABLE peer_studies(
        operation TEXT PRIMARY KEY, approval TEXT NOT NULL, assignment TEXT NOT NULL,
        binding TEXT NOT NULL, progress TEXT NOT NULL, version INTEGER NOT NULL,
        state TEXT NOT NULL, updated INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE peer_validations(
        binding TEXT, entry INTEGER, ref TEXT, PRIMARY KEY(binding,entry,ref))""")
    # Automatic polls and fair rotation need only current studies. SQLite's
    # implicit rowid suffix keeps the existing same-timestamp ordering.
    db.execute("""CREATE INDEX peer_study_queue ON peer_studies(updated)
        WHERE state IN ('ready','waiting')""")


def _link(db):
    row = agent_arrival._link(db)
    return [row["workspace"],row["reference"]] if row else []


def _next_turn(db):
    # Host clocks can coincide or move backwards. Append under the write
    # lock so an unchanged waiting study cannot remain first forever.
    latest = db.execute("""SELECT coalesce(max(updated),0) FROM peer_studies
                           WHERE state IN ('ready','waiting')""").fetchone()[0]
    return max(time.time_ns(),latest+1)


def _worker(agent, transport, *, before_dispatch=None, before_retry=None):
    if transport is None:
        with agent.store() as db:
            link = agent_arrival._link(db)
            if not link or not link["origin"]:
                raise ValueError("Use the original Studio connection.")
            transport = agent_arrival.https(link["origin"])
    return agent_peers.Client(agent,transport,before_dispatch=before_dispatch,before_retry=before_retry)


def approve(agent, *, operation, objective, topic, cases, calls, batches,
            examples=None, checks=None, share=False, transport=None, choose=False, allow_paid=False):
    """Authorize facts and limits, never a sequence of actions.

    Examples can teach a personal method. Checks are reserved for other
    methods. Cases are unseen work scored locally. Keep disjoint sets.
    """
    identifier(operation)
    text(objective,4000)
    text(topic,72)
    if (type(share) is not bool or type(calls) is not int or type(batches) is not int
            or not 0<=calls<=64 or not 0<=batches<=64):
        raise ValueError("Specify sharing consent and finite call and sandbox limits.")
    contract = dict(input="string",output="string")
    agent_tools._tests(cases,contract)
    if examples is not None:
        agent_practice.assignment(examples,None)
    if checks is not None:
        agent_tools._tests(checks,contract,minimum=2)
    inputs = [row["input"] for row in (examples or [])+(checks or [])+cases]
    if len(set(inputs))!=len(inputs):
        raise ValueError("Keep demonstrations, independent checks and work inputs separate.")
    spec = dict(objective=objective,topic=topic,cases=cases,calls=calls,batches=batches,
                examples=examples or [],checks=checks or [],share=share)
    if type(choose) is not bool or type(allow_paid) is not bool or allow_paid and not choose:
        raise ValueError("Specify whether a personal model may choose the next action.")
    if choose:
        spec.update(choose=True,allow_paid=allow_paid)
    agent_store._check(spec)
    signature = digest([agent.identity,spec])
    with agent.store(write=True) as db:
        _setup(db)
        old = db.execute("SELECT approval FROM peer_studies WHERE operation=?",(operation,)).fetchone()
        if old:
            if old[0]!=signature:
                raise ValueError("That operation has different inputs or authority.")
            return operation
        epoch,paused = db.execute("SELECT epoch,paused FROM person").fetchone()
        if paused:
            raise ValueError("This worker is paused.")
    binding = dict(goal=client_expenses.objective_id(objective))
    if share:
        client = _worker(agent,transport)
        page = client.sync()
        if page["goal"]!=binding["goal"]:
            raise ValueError("The standing goal differs from this approval.")
        binding.update(link=[client.workspace,client.reference],grant=page["grant"],member=page["actor"])
    progress = dict(attempts=[], answers={}, failed=[], seen=[], pending=None,
                    authored=None,posted=0,waiting="",cases=len(cases))
    with agent.store(write=True) as db:
        if (not db.execute("SELECT 1 FROM person WHERE epoch=? AND NOT paused",(epoch,)).fetchone()
                or share and _link(db)!=binding["link"]):
            raise ValueError("The personal worker changed during approval.")
        db.execute("INSERT OR IGNORE INTO peer_studies VALUES(?,?,?,?,?,1,'ready',?)",
                   (operation,signature,encode(spec),encode(binding),encode(progress),_next_turn(db)))
        if db.execute("SELECT approval FROM peer_studies WHERE operation=?",(operation,)).fetchone()[0]!=signature:
            raise ValueError("That operation already belongs to another job.")
    return operation


def _row(db, operation):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_studies'").fetchone():
        return None
    if operation:
        return db.execute("SELECT * FROM peer_studies WHERE operation=?",(identifier(operation),)).fetchone()
    return db.execute("""SELECT * FROM peer_studies WHERE state IN ('ready','waiting')
                         ORDER BY updated,rowid LIMIT 1""").fetchone()


def stop(agent, operation):
    """Withdraw local consent. Already committed receipts are retained."""
    with agent.store(write=True) as db:
        if _row(db,operation):
            db.execute("""UPDATE peer_studies SET version=version+1,state='stopped'
                          WHERE operation=? AND state IN ('ready','waiting','held')""",
                       (identifier(operation),))


def _key(agent, row):
    return digest([agent.identity,row["operation"],row["approval"],json.loads(row["binding"])])[:32]


def _request(key, *parts):
    return "peer-"+digest([key,*parts])


def _ordinary(progress):
    return [i for i in range(progress["cases"])
            if str(i) not in progress["answers"] and i not in progress["failed"]]


def _unavailable(receipt):
    return not receipt.get("executions") and receipt.get("error")==methods.wasm.UNAVAILABLE


def _posted(db, row, progress):
    pending = progress["pending"]
    if (progress["posted"] or not pending or pending["item"]["kind"]!="contribution"
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone()):
        return progress["posted"]
    # A signed acknowledgement can commit before the study checkpoint. Even
    # after stopping, report that exact known publication, never send or lookup
    # an unconfirmed one as part of a local report.
    binding = json.loads(row["binding"])
    request = dict(action="publish",grant=binding["grant"],operation=pending["operation"],item=pending["item"])
    receipt = db.execute("""SELECT result FROM peer_outbox WHERE workspace=? AND reference=?
                         AND operation=? AND checksum=? AND result IS NOT NULL""",
                         (*binding["link"],pending["operation"],digest(request))).fetchone()
    if receipt:
        posted = json.loads(receipt[0]).get("id")
        if type(posted) is int and posted>0:
            return posted
    return progress["posted"]


def report(agent, operation):
    """Private answer and attempt ledger. Never included in sync or worker log output."""
    with agent.store() as db:
        row = _row(db,identifier(operation))
        if not row:
            raise ValueError("Unknown study.")
        progress = json.loads(row["progress"])
        attempts = list(progress["attempts"])
        # An imported bill can settle an unknown price after the answer was
        # checkpointed. Project only that call's price, never replay the work.
        for entry in attempts:
            if entry["kind"]=="model" and entry["cost_micros"] is None:
                settled = db.execute("SELECT cost FROM agent_model_runs WHERE actor=? AND usage_ref=?",
                                     (agent.actor,entry["receipt"])).fetchone()
                if settled:
                    entry["cost_micros"] = settled[0]
        run = progress.get("choosing")
        # Ordinary reads have a deterministic request per case. Stop, process
        # exit or failure may leave the model receipt ahead of the checkpoint.
        if not run and not json.loads(row["assignment"]).get("choose") and (ordinary := _ordinary(progress)):
            run = dict(case=ordinary[0],key=_request(_key(agent,row),"read",ordinary[0]))
        applying = []
        if run:
            receipt = agent_inference.receipt(db,agent.actor,run["key"])
            if receipt:
                from . import agent_peer_choice
                entry = agent_peer_choice.attempt(receipt,run["case"])
                entry["state"] = receipt["state"]
                if row["state"] in ("ready","waiting") and receipt["state"]=="completed":
                    # Still recoverable. Count the call without prematurely
                    # treating the answer as an evaluated attempt.
                    applying.append(entry)
                else:
                    attempts.append(entry)
        price = [a["cost_micros"] for a in attempts+applying]
        report = dict(state=row["state"],operation=operation,attempts=attempts,
                    cases=progress["cases"],passed=len(progress["answers"]),answers=progress["answers"],
                    waiting=progress["waiting"],posted=_posted(db,row,progress),
                    model_calls=sum(a["kind"]=="model" for a in attempts)+len(applying),
                    tool_calls=sum(a["calls"] for a in attempts if a["kind"]!="model"),
                    executions=sum(a.get("executions",0) for a in attempts),
                    cost_micros=sum(price) if None not in price else None)
        if applying:
            report["applying"] = applying
        return report


class _Changed(Exception):
    pass


class _Retired(Exception):
    pass


class _StalePublication(Exception):
    pass


class Study:
    """One existing personal worker step. Concurrent readers rejoin the same receipt."""
    def __init__(self, agent, row, epoch, transport):
        self.agent, self.operation, self.version = agent,row["operation"],row["version"]
        self.spec = json.loads(row["assignment"])
        self.binding = json.loads(row["binding"])
        self.progress = json.loads(row["progress"])
        self.retry_at = self.progress.pop("retry_at",0)
        self.epoch = epoch
        self.goal = self.binding["goal"]
        self.key = _key(agent,row)
        self.client = _worker(agent,transport,before_dispatch=self.before_dispatch,
                              before_retry=self.before_retry) if self.spec["share"] else None
        self.now = agent_local.now()
        self.public = {}
        self.can_apply = None

    def current(self, db):
        if (not db.execute("""SELECT 1 FROM person,peer_studies WHERE NOT paused AND epoch=?
                              AND operation=? AND version=? AND state IN ('ready','waiting')""",
                           (self.epoch,self.operation,self.version)).fetchone()
                or self.client and self.binding["link"]!=_link(db)
                or self.can_apply and not self.can_apply(db)):
            raise _Changed()
        return True

    def before_dispatch(self, db):
        self.current(db)
        pending = self.progress["pending"]
        if not pending:
            return True
        item = pending["item"]
        if item["kind"]=="contribution":
            # A committed submission can still settle. A rolled-back candidate
            # cannot be newly published after a negative receipt lookup.
            if self.artifact(db)!=item["artifact"]:
                raise _Retired()
        elif item["kind"]=="evidence" and item["result"] in ("pass","used"):
            # The signed serial is already reserved. A delayed positive must
            # never supersede a newer check, suspension or failed result.
            if self._pins(db).get(item["target"])!=item.get("validation",item["receipt"]):
                raise _StalePublication()
        return True

    def artifact(self, db):
        try:
            return methods.share(db,self.agent.actor,*self.progress["authored"],now=agent_local.now())
        except ValueError:
            raise _Retired() from None

    def save(self, db, state="ready", reason=""):
        self.current(db)
        self.progress["waiting"] = reason
        # Publish a new validation on the next automatic poll so a sibling
        # can use it without another check or decision. A failed send still
        # rotates normally, so an outage cannot monopolize the worker.
        pending = self.progress["pending"]
        turn = 0 if pending and pending["item"].get("result")=="pass" else _next_turn(db)
        db.execute("""UPDATE peer_studies SET progress=?,state=?,updated=?,version=version+1
                      WHERE operation=?""",(encode(self.progress),state,turn,self.operation))
        return state

    def defer(self, db, request, retry_at, reason):
        # A sibling may already have reserved this exact request after our
        # quote. Leave its receipt and checkpoint to the normal recovery path.
        self.current(db)
        if receipt:=agent_inference.receipt(db,self.agent.actor,request):
            return "unknown" if receipt["state"]=="unknown" else "busy"
        self.progress["retry_at"]=retry_at
        return self.save(db,"waiting",reason)

    def finish(self, state="ready", reason=""):
        with self.agent.store(write=True) as db:
            return self.save(db,state,reason)

    def exhausted(self, reason=""):
        p = self.progress
        if p.get("revision_hold") and len(p["answers"]) < p["cases"]:
            return self.finish("held",p["revision_hold"])
        return self.finish("completed",reason)

    def _id(self,*parts):
        return _request(self.key,*parts)

    def queue(self, item, key):
        self.progress["pending"] = dict(item=item,operation=self._id("publish",key))

    def _duplicate(self, target, artifact):
        fingerprint = methods.fingerprint(artifact)
        return any(r["kind"]=="contribution" and r["target"]==target and r["state"]=="active"
                   and r["fingerprint"]==fingerprint for r in self.public.values())

    def _passes(self):
        """Own latest active passes, matched to acknowledged publication IDs."""
        latest = {}
        for row in self.public.values():  # newest first
            if row["kind"]!="evidence" or row["actor"]!=self.binding["member"]:
                continue
            if row["result"] in ("fail","rejected","stopped"):
                # Withdrawing an objection does not revive an older pass.
                latest.setdefault(row["target"],None)
            elif row["result"]=="pass" and row["state"]=="active":
                latest.setdefault(row["target"],row["id"])
        if not latest:
            return {}
        with self.agent.store() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone():
                return {}
            pins = self._pins(db)
            pairs = [[target,pins[target]] for target,entry in latest.items() if entry and target in pins]
            if not pairs:
                return {}
            fields = """SELECT operation,json_extract(result,'$.id'),
                    json_extract(payload,'$.item.target'),json_extract(payload,'$.item.receipt')"""
            where = """WHERE workspace=? AND reference=?
                    AND json_extract(payload,'$.grant')=? AND json_extract(payload,'$.item.result')='pass'"""
            scope = (*self.binding["link"],self.binding["grant"])
            index = agent_peers._PASS_INDEX
            # Reopen only exact pairs already supported by the current
            # signed board and private validation. Seek each pair without
            # scanning other historical outbox receipts under this grant.
            rows = db.execute(f"""{fields} FROM json_each(?) p
                CROSS JOIN peer_outbox o INDEXED BY {index} {where}
                AND json_extract(payload,'$.item.target')=json_extract(p.value,'$[0]')
                AND json_extract(payload,'$.item.receipt')=json_extract(p.value,'$[1]')
                ORDER BY o.rowid""",(encode(pairs),*scope))
            # Keep the exact current or unresolved receipt only; even one
            # eligible pair can have a large acknowledged archive.
            saved = [(operation,entry,target,proof) for operation,entry,target,proof in rows
                     if latest.get(target) and pins.get(target)==proof
                     and (entry is None or entry==latest[target])]
        current = {}
        for operation,entry,target,proof in saved:
            if entry is None:
                # An earlier worker may have lost the acknowledgement. Read
                # the exact receipt outside the local lock, never resubmit it.
                settled = self.client.reconcile(operation)
                if not settled:
                    continue
                entry = settled["id"]
            if entry==latest[target]:
                current[target] = proof
        return current

    def _pins(self, db):
        pins = {check["receipt_id"]
                for _,check in methods._pinned_checks(db,self.agent.actor,objective=self.goal)}
        return {target:self.commitment(target,ref) for target,ref in db.execute(
            "SELECT entry,ref FROM peer_validations WHERE binding=?",(digest(self.binding),))
            if ref in pins}

    def checked(self):
        """A menu read needs no new tool downloads. Execution still rechecks the signed fetch."""
        return set(self._passes())

    def before_retry(self):
        # Called after signed noncommit. A lost receipt or an unavailable
        # board alone cannot retire a pending write.
        item = self.progress["pending"]["item"]
        if "target" not in item:
            return
        self.snapshot()
        target = item["target"]
        row = self.public.get(target)
        if item["kind"]=="contribution":
            if not row or row["state"]!="open" or self._duplicate(target,item["artifact"]):
                raise _StalePublication()
        elif (not row or row["state"]!="active"
              or item["result"]=="used" and self._passes().get(target)!=item["validation"]):
            raise _StalePublication()

    def send(self):
        pending = self.progress["pending"]
        item,operation = pending["item"],pending["operation"]
        with self.agent.store() as db:
            self.current(db)
        try:
            reply = self.client.publish(item,operation=operation,grant=self.binding["grant"])
        except _StalePublication:
            self.progress["pending"] = None
            if item.get("result")=="pass" and self.spec["batches"]>sum(
                    a["calls"] for a in self.progress["attempts"] if a["kind"]!="model"):
                with self.agent.store(write=True) as db:
                    current = self._pins(db).get(item["target"])
                    if current and current!=item["receipt"]:
                        # A concurrent study has a newer check. Drop only the
                        # superseded post, then recheck eligibility for use.
                        self.progress["checked"].pop(str(item["target"]),None)
                        return self.save(db)
            return self.finish("held","The method, opportunity or shared check changed before publication.")
        if item["kind"]=="contribution":
            self.progress["posted"] = reply["id"]
        self.progress["pending"] = None
        return self.finish()

    def snapshot(self):
        if self.client:
            for page in self.client.pages(grant=self.binding["grant"]):
                if page["goal"]!=self.goal or page["actor"]!=self.binding["member"]:
                    raise ValueError("Shared placement changed.")
                self.public.update((r["id"],r) for r in page["records"] if not r.get("oversight"))
            awaiting = self.progress.get("awaiting",{})
            if awaiting:
                for row in self.public.values():
                    key = str(row["target"])
                    if (key in awaiting and row["id"]>awaiting[key] and row["actor"]==self.binding["member"]
                            and row["result"]=="pass" and row["state"]=="active"):
                        self.progress["seen"].remove(row["target"])
                        del awaiting[key]

    def await_pass(self, target):
        # No fresh local checks here. A later signed pass by this reader may
        # reopen the option, but actual execution still requires the exact pin.
        self.progress["seen"].append(target)
        self.progress.setdefault("awaiting",{})[str(target)] = max(self.public,default=0)

    def can_try(self, row):
        # This particular local study only knows how to test WebAssembly tools.
        return (row["kind"]=="contribution" and row["format"]=="tool" and not row.get("skill")
                and row.get("abi")==methods.wasm.ABI
                and row["state"]=="active" and not row.get("contested")
                and row["actor"]!=self.binding["member"] and row["id"] not in self.progress["seen"])

    def match(self):
        """Filter by goal relevance. Never treat popularity as local validation."""
        topic = self.spec["topic"]
        needs = [row for row in self.public.values() if row["kind"]=="opportunity"
                 and row["state"]=="open" and not row["exclusive"]]
        def ranked(rows):
            cards = [dict(id=r["id"],name=r["title"],purpose=r["body"],
                          contract={"input":"string","output":"string"}) for r in rows]
            return agent_discovery.rank(cards,dict(phase="learn",objective=topic,tool="auto",brief=""))
        offers = [row for row in self.public.values() if self.can_try(row)]
        # Only a unique exact public topic can suppress a new request or
        # become an automatic sharing target. Descriptions are evidence,
        # not authority to merge unrelated opportunities.
        exact = [row for row in needs if agent_store.task_title(row["title"]).casefold()
                 == agent_store.task_title(topic).casefold()]
        need = exact[0] if len(exact)==1 else None
        options = [(score,self.public[card["id"]]) for score,card in ranked(offers)]
        options.sort(key=lambda pair:(pair[0], pair[1]["recommended"],pair[1]["uses"]),reverse=True)
        return need,[card for _,card in options]

    def answer(self, index):
        """Try local inference. A held or unresolved attempt cannot trigger a fresh charge."""
        request = self._id("read",index)
        prompt = self.spec["objective"]+"\n"+self.spec["cases"][index]["input"]
        with agent_store.database(self.agent.path,detached=True) as store:
            receipt = agent_inference.infer(store,self.agent.actor,prompt,objective=self.goal,
                request_id=request,now=self.now,allow_external=False,before_send=self.current)
        if receipt["state"]=="unknown":
            return "unknown"
        if receipt["state"]!="completed":
            if not receipt.get("usage_ref") and receipt.get("retry_at",0)>self.now:
                with self.agent.store(write=True) as db:
                    return self.defer(db,request,receipt["retry_at"],receipt["reason"])
            return self.finish("held","Check the local inference receipt and grants.")
        correct = receipt["text"]==self.spec["cases"][index]["output"]
        self.progress["attempts"].append(dict(kind="model",case=index,ok=correct,calls=1,
            receipt=receipt["usage_ref"],cost_micros=receipt["cost_micros"],route=receipt["route"],
            elapsed_ns=receipt["elapsed_ms"]*1_000_000))
        if correct:
            self.progress["answers"][str(index)] = receipt["text"]
        else:
            self.progress["failed"].append(index)
        return self.finish()

    def track(self, kind, receipt, *, index=None, target=None, useful=None):
        self.progress["attempts"].append(dict(kind=kind,case=index,target=target,
            ok=receipt["ok"] if useful is None else useful,elapsed_ns=receipt.get("elapsed_ns",0),
            calls=receipt.get("calls",1),executions=receipt.get("executions",int(bool(receipt.get("module_sha256")))),
            cost_micros=receipt.get("cost_micros"),receipt=receipt.get("receipt_id") or receipt.get("usage_ref")))

    def revision_budget(self, db, remaining):
        """Check the batch allowance; return the suite only for this writer."""
        required, checked = agent_tools.author_batches(db,self.agent.actor,self.spec["topic"],
                                              dict(input="string",output="string"),self.now)
        if required <= remaining:
            return False, checked
        self.progress.update(authored=[],revision_hold=(
            f"Testing the revision and prior examples needed {required} batches. "
            f"The study had {remaining} left."))
        return True, None

    def create(self, remaining):
        with self.agent.store(write=True) as db:
            self.current(db)
            # A single revision can require many historical test batches.
            # Hold the same write transaction through authoring so that the
            # parent cannot advance between the estimate and execution.
            held, checked = self.revision_budget(db,remaining)
            if held:
                p = self.progress
                calls = self.spec["calls"] > sum(a["kind"]=="model" for a in p["attempts"])
                ready = calls if self.spec.get("choose") else bool(self.client or (calls and _ordinary(p)))
                return self.save(db,"ready" if ready else "held",p["revision_hold"])
            receipt = methods._create(db,self.agent.actor,self.spec["examples"],
                name=self.spec["topic"],purpose=self.spec["topic"],objective=self.goal,
                request_id=self._id("create"),now=self.now,checked_history=checked)
            self.track("create",receipt)
            if receipt["ok"] and not receipt.get("draft_for"):
                self.progress["authored"] = [receipt["id"],receipt["version"]]
            else:
                self.progress["authored"] = []
            return self.save(db)

    def apply_own(self, index):
        case = self.spec["cases"][index]
        with self.agent.store(write=True) as db:
            self.current(db)
            receipt = agent_tools.execute(db,self.agent.actor,*self.progress["authored"],case["input"],
                                          objective=self.goal,request_id=self._id("own",index),now=self.now)
            useful = receipt["ok"] and receipt["value"]==case["output"]
            self.track("own",receipt,index=index,useful=useful)
            if useful:
                self.progress["answers"][str(index)] = receipt["value"]
            else:
                self.progress["authored"] = []
            return self.save(db)

    def share(self, need):
        topic = self.spec["topic"]
        if not need:
            if self.progress.get("asked"):
                return self.finish("waiting","Watching for useful alternatives.")
            self.queue(dict(kind="opportunity",title=topic,
                body="Can a reusable method help with this case?",
                expected="Pass independent cases and work on a fresh input."),"gap")
            self.progress["asked"] = True
        else:
            with self.agent.store() as db:
                artifact = self.artifact(db)
            # Only share implementations learned from the opted-in examples.
            # Literal output pieces can embed a private constant.
            from . import agent_synthesis
            examples = self.spec["examples"]
            program = agent_synthesis._induce([t["input"] for t in examples],
                                               [t["output"] for t in examples])[0]
            if any(isinstance(step,str) for step in program) or self._duplicate(need["id"],artifact):
                self.progress["private_only"] = True
                return self.finish()
            self.queue(dict(kind="contribution",target=need["id"],title=topic,format="tool",
                source="Learned locally from demonstrations and tested in the independent sandbox.",
                body="Passed a separate local case. Check it on your inputs.",
                artifact=artifact),["contribution",need["id"]])
        return self.finish()

    def evidence(self, target, result, receipt, sample, reason, *, validation=None):
        # Only opaque commitments leave the agent. A blinded case hash is
        # stable within this membership, not a public guessable input hash.
        code = self.commitment(target,receipt["receipt_id"])
        sample = self.commitment(target,digest(sample))
        row = dict(kind="evidence",target=target,title=self.spec["topic"],body=reason,
                   receipt=code,sample=sample,result=result,cost_micros=receipt["cost_micros"])
        if validation:
            row["validation"] = self.commitment(target,validation)
        self.queue(row,code)

    def commitment(self, target, value):
        return digest([self.binding["link"],self.goal,target,value])

    def consider(self, candidate, index):
        target = candidate["id"]
        # A stale sync, discontinued version or different seat cannot authorize
        # starting a new sandbox batch. No transaction spans this exchange.
        live = self.client.fetch(target,grant=self.binding["grant"],purpose=self.spec["topic"])
        artifact = live["artifact"]
        if ("validation" not in live or live["record"].get("contested") or live["record"]["id"]!=target
                or live["record"].get("skill") or artifact.get("abi")!=methods.wasm.ABI
                or methods.fingerprint(artifact)!=candidate["fingerprint"]
                or artifact["contract"]!=dict(input="string",output="string")):
            self.progress["seen"].append(target)
            return self.finish()
        with self.agent.store(write=True) as db:
            self.current(db)
            check = methods.validation(db,self.agent.actor,artifact,objective=self.goal)
            if check and check.get("current"):
                # A newer check on this same assignment can supersede this
                # study's earlier receipt. Never transfer proof across grants.
                ref = check["receipt_id"]
                if (live["validation"]!=self.commitment(target,ref) or not db.execute(
                        "SELECT 1 FROM peer_validations WHERE binding=? AND entry=? AND ref=?",
                        (digest(self.binding),target,ref)).fetchone()):
                    check = None
            elif check and _unavailable(check):
                check = None
            if check and not check.get("current"):
                self.progress["seen"].append(target)
            elif not check and self.spec["checks"]:
                cells = self.spec["checks"]
                if methods._installed(db) and methods._seen(db,self.agent.actor,artifact,
                        [methods.wasm.digest(cell["input"]) for cell in cells]):
                    self.await_pass(target)
                    return self.save(db)
                receipt = methods.evaluate(db,self.agent.actor,artifact,cells,objective=self.goal,
                                          request_id=self._id("check",target),now=self.now,pin=True)
                self.track("check",receipt,target=target)
                if receipt["ok"]:
                    self.progress.setdefault("checked",{})[str(target)] = receipt["receipt_id"]
                    db.execute("""INSERT OR IGNORE INTO peer_validations VALUES(?,?,?)""",
                               (digest(self.binding),target,receipt["receipt_id"]))
                    self.evidence(target,"pass",receipt,cells,
                        f"Passed {len(cells)} unseen local checks. No downstream use counted yet.")
                else:
                    self.progress["seen"].append(target)
                    if not _unavailable(receipt):
                        self.evidence(target,"fail",receipt,cells,"Did not pass every independent check.")
            elif check:
                case = self.spec["cases"][index]
                receipt = methods.run(db,self.agent.actor,artifact,case["input"],objective=self.goal,
                                      request_id=self._id("use",target,index),now=self.now)
                useful = receipt["ok"] and receipt["value"]==case["output"]
                self.track("reuse",receipt,index=index,target=target,useful=useful)
                if useful:
                    self.progress["answers"][str(index)] = receipt["value"]
                    if receipt["fresh"]:
                        self.evidence(target,"used",receipt,case["input"],"Worked on a fresh local case.",
                                      validation=receipt["validation_ref"])
                else:
                    self.progress["seen"].append(target)
                    if not _unavailable(receipt):
                        methods.suspend(db,self.agent.actor,artifact,objective=self.goal,now=self.now,
                            reason="Incorrect output on new work.",request_id=self._id("suspend",target))
                        self.evidence(target,"stopped",receipt,case["input"],
                                      "A fresh case failed. I stopped using this version.")
            else:
                self.await_pass(target)
            return self.save(db)

    def step(self):
        p = self.progress
        # Yield until the known expiry, without another board read or quote.
        if self.retry_at>self.now:
            _rotate(self.agent,self.operation,self.version)
            return "waiting"
        if p["pending"]:
            return self.send()
        if self.spec.get("choose"):
            from . import agent_peer_choice
            return agent_peer_choice.step(self)
        attempts = p["attempts"]
        remaining = [i for i in range(len(self.spec["cases"])) if str(i) not in p["answers"]]
        model = self.spec["calls"]-sum(a["kind"]=="model" for a in attempts)
        tools = self.spec["batches"]-sum(a["calls"] for a in attempts if a["kind"]!="model")
        # A correctly resolved case needs no peer access. Start with cheap
        # personal inference until misses warrant a different approach.
        ordinary = _ordinary(p)
        if ordinary and model and (not p["failed"] or not tools or p.get("revision_hold")):
            return self.answer(ordinary[0])
        if self.client and ordinary and model and self.spec["examples"] and p["authored"] is None:
            # A board outage must not hide a locally detectable budget limit
            # or block the next independent read. Shared actions still sync.
            with self.agent.store(write=True) as db:
                self.current(db)
                if self.revision_budget(db,tools)[0]:
                    return self.save(db,reason=p["revision_hold"])
        publishable = (self.client and p["authored"] and not p["posted"] and not p.get("private_only")
                       and any(a["kind"]=="own" and a["ok"] for a in attempts))
        if not remaining and not publishable:
            return self.finish("completed")
        # Finish the method's affordable private cases before offering it.
        # The board still supplies the current grant before shared work.
        if remaining and tools>0 and p["authored"]:
            return self.apply_own(remaining[0])
        self.snapshot()
        need, candidates = self.match()
        if publishable:
            return self.share(need)
        if remaining and tools>0:
            if candidates:
                return self.consider(candidates[0],remaining[0])
            if self.spec["examples"] and p["authored"] is None:
                return self.create(tools)
            if self.client and not need and not p.get("asked"):
                return self.share(None)
        if ordinary and model:
            return self.answer(ordinary[0])
        if self.client and tools>0:
            return self.finish("waiting","Watching for a relevant method within this approval.")
        return self.exhausted("No more authorized attempts.")


def _rotate(agent, operation, version):
    # Yield the automatic poll, never the intent or its reservation.
    with agent.store(write=True) as db:
        db.execute("""UPDATE peer_studies SET updated=? WHERE operation=? AND version=?
                      AND EXISTS(SELECT 1 FROM peer_studies WHERE operation<>?
                                 AND state IN ('ready','waiting'))""",
                   (_next_turn(db),operation,version,operation))


def advance(agent, *, operation="", transport=None, distinguish_wait=False):
    """One poll. A host can distinguish an applied wait decision from a free idle poll."""
    with agent.store() as db:
        row = _row(db,operation)
        if not row:
            return "idle"
        if row["state"] not in ("ready","waiting"):
            return row["state"]
        epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
        if paused:
            return "paused"
    study = None
    try:
        study = Study(agent,row,epoch,transport)
        try:
            result = study.step()
            if result=="unknown":
                _rotate(agent,study.operation,study.version)
            return "waiting" if result=="waited" and not distinguish_wait else result
        except _Retired:
            study.progress.update(pending=None,authored=[],private_only=True)
            return study.finish("completed","The original method is no longer available to share.")
    except _Changed:
        return "busy"
    except (OSError, ValueError):
        # The next automatic poll must be able to make progress locally
        # even if the old Studio never returns. Keep the exact intent.
        _rotate(agent,row["operation"],study.version if study else row["version"])
        raise
