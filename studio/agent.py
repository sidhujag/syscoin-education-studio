"""A single agent on this machine. Run python -m studio.agent --help."""
from contextlib import contextmanager
from heapq import nlargest
import json
import sqlite3
from uuid import uuid4

from . import agent_inference, agent_local, agent_store, agent_tools, client_expenses
from .agent_store import digest, encode, identifier, text as plain


def _input(db, goal, selection):
    db.execute("""INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) SELECT id,step,'input','null',?,? FROM goals WHERE id=?""",
               (encode(dict(selection=selection)), agent_local.now(), goal))
    db.execute("UPDATE goals SET step=step+1 WHERE id=?", (goal,))


class Agent:
    """Open an existing personal store. Construction never creates or sends work."""

    def __init__(self, path):
        from . import agent_relay
        self.path = agent_store.location(path)
        self._studio = None
        with agent_store.database(self.path) as db:
            person = db.execute("SELECT identity,actor,name FROM person").fetchone()
            if person is None:
                raise agent_store.StoreError("The agent identity is missing. Restore a verified backup.")
            self.identity, self.actor, self.name = person
            self._audience = agent_relay.audience(db)

    @classmethod
    def create(cls, path, name, *, actor=None):
        agent_store.create(path, name, actor)
        return cls(path)

    @classmethod
    def restore(cls, path, archive):
        agent_store.restore(path, archive)
        return cls(path)

    def _requested(self,db,message):
        if message["action"]=="chat" and message["data"].get("action")=="preference":
            from . import agent_messages
            agent_messages.preference_intent(db,message["data"])

    def _acknowledged(self, db, message, reply):
        """Commit the reference worker's optional local effects with its signed receipt."""
        action, data = message["action"], message["data"]
        if action in ("deliver", "poll") and reply["state"] == "placed" and (
                action == "deliver" or "checksum" in data):
            from . import agent_mail_outbox
            agent_mail_outbox.confirm(db,message["reference"],action,message["data"],reply["result"],agent=self)
        if reply["state"]=="placed" and (action=="post" or action=="chat" and data.get("action") in ("post","receipt","preference","contacts")):
            from . import agent_messages
            if action=="post" or data.get("action") in ("post","receipt"):
                agent_messages.observe_post(db,message["reference"],data,reply["result"],channel=action=="chat")
            if action=="chat" and data.get("action") in ("preference","receipt"):
                agent_messages.observe_preference(db,message["reference"],data,reply["result"])
            if action=="chat" and data.get("action")=="contacts":
                agent_messages.observe_contact_preferences(db,message["reference"],reply["result"],ids=data.get("ids"))
        if (action=="voice" and data.get("enabled") is False and reply["state"]=="placed"
                and reply["result"].get("enabled") is False):
            from . import agent_live
            agent_live.revoke_captures(db,self)
        if action == "status" or reply["state"] in ("left","declined"):
            from . import agent_memory
            agent_memory.orientation(db, reply)

    @contextmanager
    def store(self, write=False):
        with agent_store.database(self.path, write=write) as db:
            if not db.execute("SELECT 1 FROM person WHERE identity=? AND actor=?",
                              (self.identity, self.actor)).fetchone():
                raise ValueError("The file belongs to a different agent.")
            yield db

    async def screen_request(self):
        """The current request and its audience, if this agent asked to share."""
        from . import agent_stream
        return await agent_stream.screen_request(self)

    @property
    def mailbox(self):
        """Trusted access to this agent's assigned private email adapter."""
        from . import agent_mailbox
        return agent_mailbox.Tools(self)

    @property
    def images(self):
        """Discover and invoke the optional image tool using this agent's own payer."""
        from . import agent_image
        return agent_image.Tools(self)

    @property
    def semantic_files(self):
        """Explicit private semantic retrieval under the actor's configured embedding grant."""
        from . import agent_semantic
        return agent_semantic.Tools(self)

    def screen(self, scope, *, audience):
        """Publish frames to this worker's chosen private call or meeting."""
        from . import agent_stream
        return agent_stream.screen(self, scope, audience)

    def export(self, archive, *, include_outgoing=False):
        with self.store() as db:
            return agent_store.export(db, archive, include_outgoing=include_outgoing)

    def _pause(self, paused, *, recover=False):
        with self.store(write=True) as db:
            if db.execute("UPDATE person SET paused=?,epoch=epoch+1 WHERE paused!=?", (paused, paused)).rowcount or recover:
                from . import agent_assignment
                released=db.execute("""UPDATE goals SET lease='',deadline=0
                    WHERE lease!='' RETURNING id,state""")
                agent_assignment.recover_released(db,self.actor,released)
        return {"paused": paused}

    def pause(self):
        return self._pause(True)

    def resume(self, *, recover=False):
        """An explicit recovery fences abandoned leases without clearing provider receipts."""
        return self._pause(False, recover=recover)

    def remember(self, text):
        key = uuid4().hex
        with self.store(write=True) as db:
            db.execute("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,?,?)",
                       (key, plain(text, 12000), "personal", agent_local.now()))
        return key

    def memory(self, *, enabled=None, profile=None, core=None):
        """View or update this agent's memory settings. A supplied core replaces all selected IDs."""
        from . import agent_memory
        change = enabled is not None or profile is not None or core is not None
        with self.store(write=change) as db:
            return agent_memory.configure(db, enabled=enabled, profile=profile, core=core)

    def reflections(self, query="", *, limit=10):
        """Read private reflections from this worker's own store."""
        from . import agent_memory
        with self.store() as db:
            return agent_memory.review(db, query, limit=limit)

    def forget_reflection(self, key):
        """Retire a reflection and any others derived from it."""
        from . import agent_memory
        with self.store(write=True) as db:
            return agent_memory.forget(db, key)

    def storage(self):
        """Inspect the agent's local logical storage capacity without modifying it."""
        with self.store() as db:
            return agent_store.capacity(db)

    def observations(self, *, limit=20):
        """One local inbox of pending source-labelled observations, offline."""
        from . import agent_observation_turn
        return agent_observation_turn.inbox(self,limit=limit)

    def open_observations(self, ids):
        """Open exact source-qualified local observations."""
        from . import agent_observation_turn
        return agent_observation_turn.open_local(self,ids)

    def consume_observations(self, ids, *, retain=True):
        """Mark exact pending local observations considered or discarded."""
        from . import agent_observation_turn
        return agent_observation_turn.consume(self,ids,retain=retain)

    def history(self, query="", *, transport=None, **filters):
        """Look up private history here, optionally adding signed Studio results."""
        from . import agent_history
        return agent_history.search(self, query, transport=transport, **filters)

    def file(self, action, *, id="", name="", sha256="", offset=0, text=""):
        """Explicit private file action; no implicit upload or inference."""
        from . import agent_files
        from uuid import uuid4
        with self.store(write=action in ("create","append")) as db:
            return agent_files.run(db,self.actor,dict(action=action,id=id,name=name,
                sha256=sha256,offset=offset,text=text),operation=uuid4().hex)

    def recall(self, query):
        """Search one's own notes locally. Selecting them for a turn is a separate action."""
        from .client_terms import _literal_query, _match_score
        query=plain(query, 2000)
        terms,identifiers,soft=_literal_query(query)
        with self.store() as db:
            profile = agent_store.preference_profile(db.execute("SELECT preferences FROM person").fetchone()[0])
            limit = profile.get("recall", 6)
            if limit not in (3, 6):
                raise ValueError("Set recall (3 or 6).")
            def candidates():
                for row in db.execute("SELECT id,text,provenance,created,position FROM memories"):
                    score=_match_score(row["text"],terms,identifiers,soft)
                    if score:
                        yield (score,row["created"],row["position"]),row
            # Stable bounded ranking projects only the notes being returned.
            return [{k: row[k] for k in row.keys() if k != "position"}
                    for _, row in nlargest(limit, candidates(), key=lambda pair: pair[0])]

    def preferences(self, **changes):
        """Edit personal display preferences independently of provider grants."""
        if set(changes) - {"recall", "voice"} or changes.get("recall", 6) not in (3, 6):
            raise ValueError("Set voice or recall (3 or 6).")
        if "voice" in changes:
            plain(changes["voice"], 32, empty=True)
        with self.store(write=bool(changes)) as db:
            current = agent_store.preference_profile(db.execute("SELECT preferences FROM person").fetchone()[0], **changes)
            if changes:
                db.execute("UPDATE person SET preferences=?", (encode(current),))
            return current

    def prefer(self, route, *, effort="", policy="fixed", objective=""):
        with self.store(write=True) as db:
            return agent_inference.prefer(db, self.actor, route=route, effort=effort, policy=policy,
                    objective=client_expenses.objective_id(objective) if objective else "", now=agent_local.now())

    def undo_preference(self, *, objective=""):
        with self.store(write=True) as db:
            return agent_inference.undo(db, self.actor, now=agent_local.now(),
                    objective=client_expenses.objective_id(objective) if objective else "")

    def contacts(self):
        """Return currently eligible peer IDs and roles without fetching their messages."""
        from . import agent_discovery
        return agent_discovery.contacts(self)

    def evaluate(self, goal, *, reviewer, check_id, expected):
        """Register an independent check before work begins. Never include the answer in the prompt."""
        with self.store(write=True) as db:
            return agent_inference.evaluate(db, self.actor, goal=goal, reviewer=reviewer,
                                            check_id=check_id, expected=expected)

    def withdraw_evaluation(self, check_id):
        """Remove the check's influence on future choices while retaining the attempt ledger."""
        with self.store(write=True) as db:
            return agent_inference.withdraw(db, self.actor, check_id)

    def continuation(self, spec=None):
        """Review, approve once or disable this worker's bounded personal decisions."""
        from . import agent_iterative
        with self.store(write=spec is not None) as db:
            return agent_iterative.standing_settings(db,self.actor,spec)

    def goal(self, objective, *, text="", tool="", args=None, memories=(), context="private",
             examples=None, contacts=None, exact=False, operation="", evaluation=None, selection=None,
             require_route=False, recover_reply=False, local_only=False, loop=None):
        """Pin selected personal inputs. Unselected memories are never inferred or synchronized."""
        key = uuid4().hex
        objective = plain(objective,4000)
        phase = "plan" if tool else "answer"
        if type(local_only) is not bool:
            raise ValueError("Choose whether to keep inference on built-in models.")
        if type(recover_reply) is not bool:
            raise ValueError("Choose whether a peer reply may reopen this plan once.")
        if type(require_route) is not bool or (require_route and not operation):
            raise ValueError("A reserved route requires a durable assignment ID.")
        if selection is not None:
            from . import source_ref
            if not tool and examples is None and args is None:
                raise ValueError("Choose a tool, auto or examples to select an input passage.")
            source_ref.resolve(text, args, selection)
        if examples is not None:
            from .agent_practice import assignment
            if tool:
                raise ValueError("Choose a specific tool or let the agent learn from examples.")
            args = assignment(examples, args)
            phase = "learn"
        agent_store._check(args)
        selected = list(dict.fromkeys(memories))
        compatible = (context == "private" and not selected and examples is None
                      and contacts is None and exact is False and not operation and evaluation is None
                      and selection is None and not local_only and not require_route and not recover_reply and not tool)
        if loop is not None and not compatible:
            raise ValueError("An iterative goal uses a private brief or typed local input and its own scoped allowance.")
        if context not in ("private", "minimal") or selected and context != "private":
            raise ValueError("Personal memories require a private context.")
        with self.store(write=True) as db:
            from . import agent_iterative
            config = agent_iterative.resolve(db,self.actor,client_expenses.objective_id(objective),loop) if compatible else None
            if config is not None:
                phase = "iterate"
            if operation:
                # Device-only. A host can lose the assignment acknowledgment before
                # it has a goal ID. Never make that a reason to buy a second answer.
                identifier(operation)
                binding = getattr(self, "_binding", None) if contacts else None
                signature = digest([objective, text, tool, args, selected, context, phase, exact,
                                    contacts, evaluation, require_route, binding and
                                    [binding.workspace, binding.actor, binding.revision]])
                if selection is not None:
                    signature = digest([signature, selection])
                if recover_reply:
                    signature = digest([signature, "recover_reply"])
                if local_only:
                    signature = digest([signature, "local_only"])
                db.execute("""CREATE TABLE IF NOT EXISTS goal_operations(
                    operation TEXT PRIMARY KEY, signature TEXT NOT NULL,
                    goal TEXT UNIQUE NOT NULL REFERENCES goals(id))""")
                prior = db.execute("SELECT signature,goal FROM goal_operations WHERE operation=?",
                                   (operation,)).fetchone()
                if prior:
                    if prior["signature"] != signature:
                        raise ValueError("This operation belongs to a different assignment.")
                    return prior["goal"]
            selected_text = agent_local.memory_texts(db, selected, creating=True)
            db.execute("""INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created)
                VALUES(?,?,?,?,?,?,?,?,?,'ready','','',?)""",
                (key, plain(objective, 4000), plain(text, 59000, empty=True), encode(selected), context,
                 plain(tool, 300, empty=True), plain(encode(args), 65536), 0,
                 phase, agent_local.now()))
            if selection is not None:
                _input(db, key, selection)
            # Restores can continue a prior step locally. Only newly created
            # goals can acquire a new billable request on another device.
            db.execute("INSERT INTO originated VALUES(?)", (key,))
            if config is not None:
                agent_iterative.configure(db,key,config)
            if local_only:
                agent_store.restrict_inference(db, key)
            if operation:
                db.execute("INSERT INTO goal_operations VALUES(?,?,?)", (operation, signature, key))
            if contacts is not None or exact is not False:
                from . import agent_discovery
                agent_discovery.configure(db, self, key, contacts=contacts, exact=exact)
            if evaluation is not None:
                if not isinstance(evaluation, dict) or set(evaluation) != {"check_id", "expected", "reviewer"}:
                    raise ValueError("Supply one independent check for this assignment.")
                agent_inference.evaluate(db, self.actor, goal=key, **evaluation)
            if require_route:
                # A generic worker must not buy an answer on a default provider
                # between accepting a reserved job and starting its named route.
                agent_store.reserve_goal(db, key)
                db.execute("UPDATE goals SET state='route_check',reason=? WHERE id=?",
                           ("Waiting for the selected worker route.", key))
            elif contacts is None and not selected and evaluation is None:
                from . import agent_memory
                agent_memory.bind_progress(db, key)
            if recover_reply:
                from . import agent_relay
                agent_relay.reply_policy(db, self, key, recover=True)
            agent_local._prompt(db, db.execute("SELECT * FROM goals WHERE id=?", (key,)).fetchone(), selected=selected_text)
        return key

    def reply_policy(self, goal, *, recover):
        """Let a reply wake this tool plan once, or keep peer review manual."""
        from . import agent_relay
        goal=identifier(goal)
        with self.store(write=True) as db:
            if recover is False:
                # A manual stop can supersede an unclaimed selection, not
                # a timed lease. An invalid policy change rolls this back.
                db.execute("UPDATE goals SET lease='' WHERE id=? AND lease!='' AND deadline=0",(goal,))
            return agent_relay.reply_policy(db, self, goal, recover=recover)

    def _failed_typed_choice(self, db, row):
        """An args-only authoring decision can fail without ever entering tool phase."""
        from . import agent_wasm
        goal = row["id"]
        saved = agent_local.settled_decision(row, agent_local.latest_decision(db, goal))
        if (row["arguments"] == "null" or not saved or saved.get("action") not in ("author", "revise")
                or "failed_version" not in saved or agent_store._reservations(db) and db.execute(
                    "SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone()):
            return False
        key = agent_local.decision_key(self.identity, goal, row["step"]-1)
        receipt = agent_inference.receipt(db, self.actor, key)
        ref = "wasm:" + agent_wasm.digest([self.actor, key])
        if (not receipt or receipt["state"] != "completed"
                or (receipt.get("proposal") or {}).get("action", "").partition(":")[0] != saved["action"]
                or receipt["usage_ref"] != saved["receipt"].get("usage_ref") or saved.get("usage_ref") != ref):
            return False
        failed = db.execute("""SELECT result,proof FROM agent_tool_runs
            WHERE ref=? AND actor=? AND phase='author'""", (ref, self.actor)).fetchone()
        if failed:
            result = json.loads(failed["result"])
            return (result.get("ok") is False and result.get("version") == saved["failed_version"]
                    and result.get("usage_ref") == ref and agent_wasm.digest(result) == failed["proof"])
        return False

    def replan(self, goal, *, tool, args=None, selection=None, contacts=None, observed=None):
        """Revise held work or reconsider one specific observation before answering."""
        with self.store(write=True) as db:
            row = db.execute("""SELECT * FROM goals WHERE id=? AND (lease='' OR (? AND deadline=0))
                AND phase IN ('learn','tool','plan','summarize','answer')""", (goal, observed is not None)).fetchone()
            typed = bool(row and row["phase"] == "answer")
            if typed:
                # This is deliberately not a general text-question replan.
                # Only the proven failed local method may choose a fresh current
                # local tool on its original typed argument.
                if (row["state"] != "help" or observed is not None or args is not None
                        or selection is not None or contacts is not None
                        or tool in ("", "auto") or not self._failed_typed_choice(db, row)):
                    raise ValueError("Choose a held local tool assignment.")
            if observed is None:
                if not row or row["state"] not in ("help", "failed", "unknown"):
                    raise ValueError("Choose a held local tool assignment.")
            else:
                last = row and db.execute("""SELECT receipt FROM checkpoints
                    WHERE goal=? AND step=? AND phase='tool'""", (goal, row["step"] - 1)).fetchone()
                if (not last or not observed or row["state"] != "ready" or row["phase"] != "summarize"
                        or json.loads(last[0]).get("usage_ref") != observed
                        or agent_store._reservations(db) and db.execute(
                            "SELECT 1 FROM reserved_goals WHERE goal=?", (goal,)).fetchone()):
                    raise ValueError("Choose the pending observation on an unreserved local goal.")
            # Older stores could report help after a tool rollback while a
            # model request at the same step was still awaiting a receipt.
            keys = [agent_local._step(self.identity, row).key]
            if typed or agent_local.initial_plan(db, row) or agent_local.decision_retry(db, row):
                keys.append(agent_local.decision_key(self.identity, goal, row["step"]))
            for key in keys:
                receipt = agent_inference.receipt(db, self.actor, key)
                if receipt and (typed or observed is not None or receipt["state"] == "unknown"):
                    raise ValueError("Reconcile the outstanding request before replanning.")
            if row["state"] == "unknown":
                raise ValueError("Run this goal to recover the receipt before replanning.")
            arguments = (encode(json.loads(row["arguments"])["input"])
                         if row["phase"] == "learn" else row["arguments"])
            tool = plain(tool, 300)
            from . import agent_discovery
            if typed:
                choices = agent_discovery.ranked(db, self.actor, dict(row, phase="plan", tool=tool),
                                                  agent_discovery.argument(db, row))
                if len(choices) != 1 or choices[0][1]["shared"]:
                    raise ValueError("Choose a current tested local tool compatible with the original input.")
            evidence = {} if observed is None else {"observed": observed}
            if args is not None:
                agent_store._check(args)
                arguments = plain(encode(args), 64000)
            elif selection is None:
                # Reconsider a worker's choice within the caller's original scope.
                selection = agent_discovery.selection(db, row, include_decision=observed is None)
            if selection is not None:
                from . import source_ref
                source_ref.resolve(row["brief"], json.loads(arguments), selection)
                evidence["selection"] = selection
            step=row["step"]
            if db.execute("""SELECT 1 FROM checkpoints WHERE goal=? AND step=?
                    AND phase='failed'""",(goal,step)).fetchone():
                step+=1  # Preserve the actual failed observation before the explicit replan.
            db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,?,?,?,?,?)",
                (goal, step, "replan", encode(row["reason"]), encode(evidence), agent_local.now()))
            # Accepted reconsideration supersedes any unclaimed automatic
            # summary selection. Its exact observation/receipt checks above
            # still apply, and a timed lease remains ineligible.
            db.execute("""UPDATE goals SET tool=?,arguments=?,step=?,state='ready',phase='plan',
                          reason='',lease='' WHERE id=?""", (tool, arguments, step+1, goal))
            agent_discovery.reselect(db, self, goal, contacts=contacts)
            from . import agent_relay
            agent_relay.clear_policy(db, goal)

    def _tool_receipt(self, db, result):
        """Keep the original validation record, but only report an active version as usable."""
        try:
            if result["ok"]:
                agent_tools.publish(db, self.actor, result["id"], result["version"])
        except ValueError:
            result = dict(result, historical=True)
        if result.get("historical"):
            return dict(result, state="held", ok=False, historical=True,
                        error="This receipt is historical. Use a new request ID to test a new version.")
        return result

    def synthesize(self, name, examples, *, objective, request_id="", purpose=None):
        with self.store(write=True) as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                raise ValueError("Resume the agent before testing a tool.")
            key = identifier(request_id) if request_id else digest([self.identity, name, examples, purpose, objective])
            result = agent_tools.synthesize(db, self.actor, name, examples, purpose=purpose,
                objective=client_expenses.objective_id(objective), now=agent_local.now(),
                request_id=key, retry_unavailable=not request_id)
            return self._tool_receipt(db, result)

    def author(self, proposal, *, objective, request_id=""):
        """Test a typed implementation with no ambient capabilities."""
        with self.store(write=True) as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                raise ValueError("Resume the agent before testing a tool.")
            key = identifier(request_id) if request_id else digest([self.identity, proposal, objective])
            result = agent_tools.author(db, self.actor, proposal, objective=client_expenses.objective_id(objective),
                                        request_id=key, now=agent_local.now(), retry_unavailable=not request_id)
            return self._tool_receipt(db, result)

    def rollback_tool(self, tool_id, version, *, reason):
        with self.store(write=True) as db:
            return agent_tools.rollback(db, self.actor, tool_id, version,
                                        now=agent_local.now(), reason=reason)

    def provide(self, goal, text, *, question_id, selection=None):
        """Supply missing evidence for an unanswered local question."""
        with self.store(write=True) as db:
            from . import agent_iterative
            candidate=db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()
            if candidate and agent_iterative.iterative_goal(db,candidate):
                return agent_iterative.provide(db,self,candidate,text,question_id,selection)
            row=db.execute("""SELECT id,phase,step,brief,state,reason FROM goals
                    WHERE id=? AND state='help' AND lease='' AND (phase='answer'
                        OR (memories='[]' AND
                            ((phase='plan' AND arguments='null')
                              OR (phase='learn' AND json_extract(arguments,'$.input') IS NULL))))""",(goal,)).fetchone()
            # SQLite trim only removes spaces; use the same whitespace rule
            # as the ordinary text input validation for an empty brief.
            if not row or (row["phase"] != "answer" and row["brief"].strip()):
                raise ValueError("Choose a question that needs evidence.")
            # The receipt can commit before the goal moves out of help.
            # Replacing its input would make cold recovery answer a new brief
            # using the old inference, or leave an uncertain request hidden.
            key=agent_local._step(self.identity,row).key
            if db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=? AND request_id=?
                    AND state IN ('completed','unknown')""",(self.actor,key)).fetchone():
                raise ValueError("Recover the original model receipt before replacing its evidence.")
            if not question_id or question_id!=agent_local.question_id(db,self,row):
                raise ValueError("Choose the exact unanswered question that needs evidence.")
            db.execute("UPDATE goals SET brief=?,state='ready',reason='' WHERE id=?",(plain(text,59000),goal))
            if selection is not None:
                from . import source_ref
                if row["phase"]=="answer":
                    raise ValueError("Choose a tool or examples to select an input passage.")
                source_ref.resolve(text, None, selection)
                _input(db, goal, selection)
            from . import agent_relay
            agent_relay.clear_policy(db, goal)
            return dict(goal=goal,state="ready")

    def retry(self, goal, *, local_only=False):
        """Only a confirmed failed model call can yield a new attempt."""
        if type(local_only) is not bool:
            raise ValueError("Choose whether to keep inference on built-in models.")
        with self.store(write=True) as db:
            row = db.execute("""SELECT * FROM goals WHERE id=? AND state='failed'
                AND phase IN ('learn','answer','plan','summarize') AND lease=''""", (goal,)).fetchone()
            receipt = row and agent_inference.receipt(db, self.actor, agent_local._step(self.identity, row).key)
            # A regular run can follow a failed decision at the same step.
            # Its receipt then owns the retry, even if it is uncertain.
            decision = None
            if row and not receipt and (agent_local.initial_plan(db, row) or agent_local.decision_retry(db, row)):
                key = agent_local.decision_key(self.identity, goal, row["step"])
                decision = receipt = agent_inference.receipt(db, self.actor, key)
            if not receipt or receipt["state"] != "failed":
                raise ValueError("Reconcile the original provider receipt before retrying.")
            if local_only:
                if decision:
                    raise ValueError("A decision retry needs its original model. Use a new local goal instead.")
                agent_store.restrict_inference(db, goal)
            history = dict(usage_ref=receipt["usage_ref"], plan_digest=receipt["plan_digest"])
            if decision:
                history["decision"] = dict(route=decision["route"], effort=decision["effort"])
            db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,?,?,?,?,?)", (goal, row["step"], "failed",
                       encode(receipt["reason"]), encode(history), agent_local.now()))
            db.execute("UPDATE goals SET step=step+1,state=?,reason='' WHERE id=?",
                       ("decision_retry" if decision else "ready", goal))
            return dict(goal=goal, state="ready", **agent_local.route_notice(db, self.actor, goal))

    def run(self, *, goal="", route="", effort="", steps=None, decide=False):
        """Advance one goal. Opt in to a model decision on a new or explicitly replanned goal."""
        if type(decide) is not bool:
            raise ValueError("Choose whether to use a personal decision.")
        if decide:
            from . import agent_decisions
            return agent_decisions.run(self, goal=goal, route=route, effort=effort, steps=steps)
        return agent_local.run(self, goal=goal, route=route, effort=effort, steps=steps)

    def inspect(self, *, person_only=False):
        """Read the local snapshot, or just the person record after init/restore."""
        with self.store() as db:
            person = dict(db.execute("SELECT actor,identity,name,paused,preferences FROM person").fetchone())
            person.update(paused=bool(person["paused"]), preferences=agent_store.preference_profile(person["preferences"]))
            if person_only:
                return dict(person=person)
            goals = [dict(r, memories=json.loads(r["memories"])) for r in db.execute(
                """SELECT id,objective,step,phase,state,reason,result,tool,context,memories,
                   created,deadline,lease FROM goals ORDER BY rowid""")]
            from . import agent_outcomes, agent_iterative
            evaluations = agent_outcomes.evaluations(db, self.actor)
            local = set(agent_store.local_goals(db))
            # One read-only policy projection for the whole personal snapshot.
            policies = {}
            if goals and db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone():
                policies = {r["goal"]:r for r in db.execute("SELECT goal,config,route,effort FROM agent_goal_loops")}
            loop_spend = agent_iterative._spent_by_goal(db,self.actor,policies)
            checkpoints = [dict(r, value=json.loads(r["value"]), receipt=json.loads(r["receipt"]))
                           for r in db.execute("SELECT goal,step,phase,value,receipt,recorded FROM checkpoints ORDER BY rowid")]
            failed_receipts = {(c["goal"], c["step"]): c["receipt"] for c in checkpoints if c["phase"] == "failed"}
            for goal in goals:
                if spec := policies.get(goal["id"]):
                    config = json.loads(spec["config"])
                    goal["loop"] = dict(step_limit=config["steps"], remaining_steps=max(0,config["steps"]-goal["step"]),
                        budget_micros=config["budget_micros"], reserved_micros=loop_spend.get(goal["id"],0),
                        next_route=spec["route"], next_effort=spec["effort"])
                    if goal["state"] == agent_iterative.READY:
                        goal["state"] = "ready"
                elif agent_iterative.active(goal):
                    if goal["state"] not in ("help", "failed"):
                        goal.update(state="held", reason="The original device's loop authorization is unavailable.")
                elif goal["id"] in local:
                    goal["local_only"] = True
                elif goal["state"] == "ready" and goal["step"]:
                    goal.update(agent_local.route_notice(db, self.actor, goal["id"]))
                if goal["id"] in evaluations:
                    goal["evaluation"] = evaluations[goal["id"]]
                if goal["state"] in ("routing", "route_check"):
                    goal["state"] = "held"
                if goal["state"] != "completed":
                    goal["request_id"] = agent_local._step(self.identity, goal).key
                    # A named ordinary run can follow a failed decision at
                    # the same step. Its receipt then owns recovery.
                    retry = failed_receipts.get((goal["id"], goal["step"] - 1), {}).get("decision") if goal["step"] else None
                    decision = retry or goal["state"] != "ready" and agent_local.initial_plan(db, goal)
                    unknown = goal["state"] == "unknown"
                    answer = goal["phase"] == "answer" and goal["state"] in ("failed", "help")
                    current = agent_inference.receipt(db, self.actor, goal["request_id"]) if decision or answer or unknown else None
                    use_decision = decision and not current
                    if use_decision:
                        key = agent_local.decision_key(self.identity, goal["id"], goal["step"])
                        current = agent_inference.receipt(db, self.actor, key)
                        if retry or goal["state"] == "deciding" or current:
                            goal["request_id"] = key
                        if (goal["state"] in ("deciding", "held") and current and current["proposal"]
                                and (notice := agent_local.decision_origin_notice(db, goal, current))):
                            goal.update(state="held", reason=notice)
                    # Settlement resolves this request, but only the worker can
                    # accept its result. Recovered prose alone is not an action.
                    if (unknown or answer and not use_decision) and current and current["state"] != "unknown":
                        if current["state"] == goal["state"] == "failed":
                            goal["reason"] = current["reason"]
                        elif ((use_decision or goal["phase"] == "iterate") and current["state"] == "completed"
                              and not current["proposal"]):
                            goal.update(state="held", reason="The recovered receipt has no confirmed action. Review it first.")
                        elif use_decision:
                            notice = agent_local.decision_origin_notice(db, goal, current)
                            goal.update(state="held", reason=notice or
                                        "Run this goal by ID with --decide to apply the saved decision receipt.")
                        else:
                            goal.update(state="held", reason="Run this goal by ID to apply the saved model receipt.")
                    if goal["state"] == "decision_retry":
                        goal["state"] = "ready"
                if key:=agent_local.question_id(db,self,goal):
                    goal["question_id"]=key
                claimed=bool(goal.pop("lease"))
                if goal["deadline"] > agent_local.now() and goal["state"] != "completed":
                    if claimed:
                        goal.update(state="running", reason="A step is active. Use resume --recover only after a crash.")
                    else:
                        goal.update(state="ready",retry_at=goal["deadline"])
            from . import agent_relay
            agent_relay.describe_replies(db, self, goals, checkpoints)
            # A delivered Studio message keeps its charge ID, not its original prompt.
            mail = {c["goal"]: c["receipt"]["mail"]["objective"] for c in checkpoints
                    if c["phase"] == "answer" and "mail" in c["receipt"]}
            ledger = client_expenses.Ledger(db)
            labels = dict.fromkeys(g["objective"] for g in goals if g["id"] not in mail)
            costs = {label: ledger.result(client_expenses.objective_id(label)) for label in labels}
            # Repeated questions can have distinct message IDs but one expense
            # objective. Report that aggregate once, including on a held retry.
            seen = {row["objective"] for row in costs.values()}
            for g in goals:
                key = mail.get(g["id"])
                if key and key not in seen:
                    label = g["objective"]
                    costs[label if label not in costs else f"{label} ({key})"] = ledger.result(key)
                    seen.add(key)
            # Open outcomes and missing prices can outlive their goal. Only
            # return identifying metadata, never model inputs or responses.
            unreconciled = [dict(r) for r in db.execute("""SELECT request_id,usage_ref,state,started,
                cost AS cost_micros FROM agent_model_runs WHERE actor=? AND reconciled IS NULL
                AND (state='unknown' OR cost IS NULL) ORDER BY started,rowid""", (self.actor,))]
            # An interrupted step can retain its previous phase even after
            # its model request was reserved. Report that exact unresolved
            # receipt without changing active, delayed or completed work.
            uncertain = {r["request_id"] for r in unreconciled if r["state"] == "unknown"}
            for goal in goals:
                if (goal["state"] not in ("completed", "running", "unknown")
                        and "retry_at" not in goal and goal["request_id"] in uncertain):
                    goal.update(state="unknown", reason="Reconcile the outstanding request before replanning.")
            continuation = (dict(continuation=agent_iterative.standing_settings(db,self.actor))
                            if agent_iterative._standing(db) else {})
            return dict(person=person, goals=goals, checkpoints=checkpoints, **continuation,
                storage=agent_store.capacity(db),
                memories=[dict(r) for r in db.execute("SELECT id,text,provenance,created FROM memories ORDER BY position")],
                selected=[dict(r) for r in db.execute("SELECT * FROM selected ORDER BY rowid")],
                tools=agent_tools.versions(db, self.actor), models=agent_inference.inspect_grants(db, self.actor, agent_local.now()),
                connected=self._studio is not None, costs=costs, unreconciled=unreconciled)

    def connect(self, studio, *, reconcile=True):
        """Bind a trusted adapter. Fresh authorization always comes from Studio."""
        self.disconnect()
        # A failed switch must not leave the old destination selected.
        self._binding = None
        from . import agent_relay
        from .client_connector import WorkspaceOffline
        try:
            self._binding = studio.session(self.identity)
        except (WorkspaceOffline, OSError, sqlite3.OperationalError):
            agent_relay.offline(self)
            raise
        except ValueError:
            agent_relay.port(self, None)
            raise
        agent_relay.port(self, self._binding)
        self._studio = studio
        return self.sync() if reconcile else []

    def disconnect(self):
        self._studio = None

    def _selected(self, db, kind, ref):
        if kind == "memory":
            from .agent_notepad import ID as working_notepad
            if ref == working_notepad:
                raise ValueError("The private working note is not a shareable snapshot.")
            row = db.execute("SELECT text FROM memories WHERE id=?", (ref,)).fetchone()
            if row:
                return {"text": row[0]}
        elif kind in ("result", "publication"):
            row = db.execute("SELECT result,objective FROM goals WHERE id=? AND state='completed'", (ref,)).fetchone()
            if row and row[0]:
                return {"text": row[0], "objective": client_expenses.objective_id(row[1])}
        raise ValueError("Choose an existing personal memory or completed answer.")

    def share(self, kind, ref):
        """Queue exactly one snapshot. No provider or Studio request occurs here."""
        from .client_connector import operation_key
        binding = getattr(self, "_binding", None)
        if not binding:
            raise ValueError("Connect to the intended Studio at least once before selecting material.")
        identifier(ref)
        operation = operation_key(binding, kind, ref)
        with self.store(write=True) as db:
            checksum = digest(self._selected(db, kind, ref))
            if not db.execute("""INSERT INTO selected VALUES(?,?,?,?,?,?,'queued','',?)
                ON CONFLICT(operation) DO UPDATE SET revision=excluded.revision,reason='',
                    state=CASE WHEN selected.state IN ('withdrawing','withdrawn')
                               THEN 'withdrawing' ELSE 'queued' END
                WHERE selected.digest=excluded.digest""",
                    (operation, kind, ref, checksum, binding.workspace,
                     binding.revision, agent_local.now())).rowcount:
                raise ValueError("That operation refers to another revision of the material.")
        return operation

    def sync(self, *, only=None):
        """Reconcile queued selections and messages."""
        return self._sync(only)

    def _sync(self, only, *, assigned=None):
        from .client_connector import Unavailable, WorkspaceOffline, operation_key
        if only is not None:
            identifier(only)
        with self.store() as db:
            named = " AND operation=?" if only is not None else ""
            pending = list(db.execute("""SELECT * FROM selected
                WHERE state IN ('queued','held','unknown','withdrawing')"""+named+" ORDER BY rowid",
                (only,) if only is not None else ()))
            paused = db.execute("SELECT paused FROM person").fetchone()[0]
        results = []
        for item in pending:
            key = item["operation"]
            withdrawing = item["state"] == "withdrawing"
            studio = self._studio
            if studio is None or paused:
                results.append(dict(operation=key, state=item["state"],
                                    reason="Resume and reconnect before transferring."))
                continue
            binding = self._binding
            try:
                if key != operation_key(binding, item["kind"], item["ref"]):
                    raise Unavailable("Reconnect to the original workspace for this selection.")
                withdrawn = not withdrawing and item["kind"] != "publication" and studio.withdrawn(binding, key)
                with self.store() as db:
                    # Check after the remote lookup. Another process can cancel
                    # locally while the Studio receipt is on its way back.
                    if not db.execute("SELECT 1 FROM selected WHERE operation=? AND revision=? AND state=?",
                                      (key, item["revision"], item["state"])).fetchone():
                        continue
                    paused = db.execute("SELECT paused FROM person").fetchone()[0]
                    if paused or studio is not self._studio or binding != self._binding:
                        results.append(dict(operation=key, state=item["state"],
                                            reason="Resume and reconnect before transferring."))
                        continue
                    if not withdrawing and not withdrawn:
                        payload = self._selected(db, item["kind"], item["ref"])
                if withdrawing:
                    if not self._withdraw_selected(item):
                        raise Unavailable("Reconnect to confirm the withdrawal.")
                    results.append(dict(operation=key, state="withdrawn"))
                    continue
                if withdrawn:
                    result = dict(operation=key, state="withdrawn")
                else:
                    result = studio.send(binding.during(assigned) if assigned else binding, item, payload)
            except WorkspaceOffline as exc:
                state = "unknown" if item["state"] == "unknown" else "held"
                result = dict(operation=key, state=state, reason=str(exc))
            except Unavailable as exc:
                result = dict(operation=key, state="held", reason=str(exc))
            except ValueError:
                result = dict(operation=key, state="held",
                              reason="Check the selected material, member and provider receipt.")
            except (OSError, sqlite3.OperationalError):
                result = dict(operation=key, state="unknown", reason="Reconnect to check the receipt.")
            with self.store(write=True) as db:
                if withdrawing:
                    result["state"] = "withdrawing"
                if not db.execute("""UPDATE selected SET state=?,reason=?
                    WHERE operation=? AND revision=? AND state=?""",
                    (result["state"], result.get("reason", ""), key, item["revision"], item["state"])).rowcount:
                    # A late send receipt cannot override a newer withdrawal.
                    result = dict(db.execute("SELECT operation,state,reason FROM selected WHERE operation=?",
                                             (key,)).fetchone())
                elif (result["state"]=="withdrawn" and item["kind"] in ("memory","result")
                      and item["state"] not in ("withdrawing","withdrawn")):
                    from . import agent_memory
                    agent_memory.withdraw_selection(db,item["kind"],item["ref"])
            results.append(result)
        from . import agent_relay
        if only is None:
            return results + agent_relay.exchange(self)
        return results if pending else agent_relay.exchange(self, only=only, assigned=assigned)

    def message(self, peer, text, *, kind="message", subject="", operation=""):
        """Select one directed message, question or task. Sync separately."""
        from . import agent_relay
        return agent_relay.queue(self, peer, text, kind=kind, subject=subject, operation=operation)

    def inbox(self):
        from . import agent_relay
        return agent_relay.listing(self, incoming=True)

    def outbox(self):
        from . import agent_relay
        return agent_relay.listing(self, incoming=False)

    def accept(self, operation):
        from . import agent_relay
        return agent_relay.queue(self, "", "Assignment accepted.", kind="accept", parent=operation)

    def decline(self, operation, reason):
        from . import agent_relay
        return agent_relay.queue(self, "", reason, kind="decline", parent=operation)

    def reply(self, operation, text="", *, goal=""):
        from . import agent_relay
        return agent_relay.queue(self, "", text, kind="reply", parent=operation, goal=goal)

    def review_message(self, operation):
        """Explicitly reselect a held message under the currently approved pair."""
        from . import agent_relay
        return agent_relay.review(self, operation)

    def _connected(self):
        if self._studio is None:
            raise ValueError("Reconnect to Studio first.")
        return self._studio

    def search(self, query):
        return self._connected().search(self._binding, query)

    def retrieve(self, entry):
        return self._connected().retrieve(self._binding, entry)

    def _withdraw_selected(self, item):
        from .client_connector import Unavailable, operation_key
        key = item["operation"]
        if self._studio is None:
            return False
        if (item["workspace"] != self._binding.workspace or
                key != operation_key(self._binding, item["kind"], item["ref"])):
            raise Unavailable("Reconnect to the original workspace to withdraw this selection.")
        selection = {k: item[k] for k in ("kind", "ref", "workspace", "digest")}
        if not self._studio.withdraw(self._binding, key, selection):
            return False
        with self.store(write=True) as db:
            db.execute("""UPDATE selected SET state='withdrawn',reason=''
                          WHERE operation=? AND state='withdrawing'""", (key,))
        return True

    def withdraw(self, operation):
        """Cancel delivery locally before requesting a durable Studio withdrawal."""
        from .client_connector import WorkspaceOffline
        with self.store(write=True) as db:
            item = db.execute("""SELECT * FROM selected WHERE operation=?
                AND kind IN ('memory','result')""", (operation,)).fetchone()
            if item:
                if item["state"] == "withdrawn":
                    return True
                db.execute("""UPDATE selected SET state='withdrawing',
                    reason='Reconnect to confirm the withdrawal.' WHERE operation=?""", (operation,))
                if item["state"]!="withdrawing":
                    from . import agent_memory
                    agent_memory.withdraw_selection(db,item["kind"],item["ref"])
        if item:
            try:
                return self._withdraw_selected(item)
            except WorkspaceOffline:
                return False  # The local withdrawal is durable, but Studio is unavailable.
        return self._connected().withdraw(self._binding, operation)


def main(argv=None):
    from .agent_cli import main as cli
    return cli(Agent, argv)


if __name__ == "__main__":
    raise SystemExit(main())
