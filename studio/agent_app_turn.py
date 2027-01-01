"""Optional model-directed SDK use in one signed, private owner conversation.

Resume decisions from the ordinary model ledger. A new poll can fund at most one
more decision. Keep service data out of the ledger and never redispatch a lost call.
"""
from contextlib import ExitStack, contextmanager

from . import agent_app_tools as tools, agent_apps, agent_arrival, agent_inference as ai
from . import agent_local, agent_mail_context, agent_memory as memory, agent_memory_mail as recall, agent_messages, agent_store
from .agent_store import digest, encode
from .client_dialogue import reply_current


_PAGES = ("", "2", "3", "4")
EFFECTS = ("read", "next", "follow", "acknowledge")
_STEPS = tuple(name + page for name in ("find", "list") for page in _PAGES) + ("form", "read", "next")
_OUTCOMES = {
    "on": "I followed the selected app for updates.",
    "off": "I stopped following the selected app.",
    "unverified": "I couldn't confirm the current subscription.",
    "changed": "The updates changed. I left the current notices unread.",
    "ack": "I marked the reviewed updates read.",
    "partial": "I couldn't confirm that every update was marked read.",
    "failed": "The app request failed. I haven't repeated the operation.",
    "unknown": "I couldn't confirm a usable result. I haven't repeated the operation.",
    "private": "The app confirmed the request, but I can no longer read the result. I haven't run it again.",
}


def _request(key, step):
    return f"mail-app-{step}:{key}"


def requests(key):
    return tuple(_request(key, step) for step in _STEPS)


def _answer(text):
    return dict(state="completed", text=text, proposal=dict(action="answer"))


class Turn:
    def __init__(self, agent, transport, msg, choice, options, key, current, *, context_request=None):
        self.agent, self.transport, self.msg = agent, transport, msg
        self.current, self.key, self.initial = current, key, "mail-choose:" + key
        # The decision opening Apps may follow exact local reads on this same owner turn.
        self.context_request = context_request or self.initial
        self.choice, self.options = choice, options
        self.client = agent_apps.Client(agent, transport, before_dispatch=current, owner_dm=msg,
                                        before_submit=self._fresh_current)
        self.evidence = []
        self.dispatched = False
        self.disposition = None
        self.decisions = {}
        with agent.store() as db:
            self.pointers = (memory.pending(db, self.context_request) or {}).get("pointers", {})

    def _fresh_current(self, db, destination=None):
        return self.current(db,destination) and memory.pending_contexts_current(db,requests(self.key),operational=True)

    def _question(self):
        # A request can be superseded while metadata or model arguments were in flight.
        from .agent_messages import recheck_inbox
        inbox = recheck_inbox(self.agent,self.transport,self.msg)
        if inbox["state"] != "placed" or not reply_current(self.msg,inbox["result"]["messages"]):
            raise ValueError("Review the current owner request.")
        recall.recheck(self.agent, self.transport, self.msg, self.initial)

    @contextmanager
    def _claim(self, step, plan):
        """Commit a request ID before any operation. Recovery is read-only."""
        request = "app-" + digest([self.key, step])
        with self.agent.store(write=True) as db:
            if not self.current(db):
                raise ValueError("Check the current placement and model.")
            db.execute("""CREATE TABLE IF NOT EXISTS arrival_app_runs(
                        request TEXT PRIMARY KEY, checksum TEXT NOT NULL, until INTEGER NOT NULL,
                        outcome TEXT NOT NULL DEFAULT '')""")
            row = db.execute("SELECT checksum,until,outcome FROM arrival_app_runs WHERE request=?",
                             (request,)).fetchone()
            if row and row[0] != digest(plan):
                raise ValueError("Review the original operation.")
            if row and row[1] > agent_local.now():
                raise agent_arrival.Superseded("A matching operation is in flight.")
            if not row and not self._fresh_current(db):
                raise ValueError("A private memory source changed before this decision.")
            if not row:
                db.execute("INSERT INTO arrival_app_runs(request,checksum,until) VALUES(?,?,?)",
                           (request, digest(plan), agent_local.now()+60))
        try:
            yield request, not row, row[2] if row else ""
        finally:
            if not row:
                # A hard stop expires the wait, never the no-redispatch rule.
                with self.agent.store(write=True) as db:
                    released = db.execute("UPDATE arrival_app_runs SET until=0 WHERE request=?", (request,)).rowcount
        if not row and not released:
            # A later worker delivered and compacted while this one waited.
            raise agent_arrival.Superseded("Another worker settled this request.")

    def _finish(self, request, outcome):
        # A cold retry of a delivery must agree with its outbox checksum even
        # after this operation changed the subscription or read position.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_app_runs SET outcome=? WHERE request=? AND outcome=''", (outcome, request))
            saved = db.execute("SELECT outcome FROM arrival_app_runs WHERE request=?", (request,)).fetchone()
            if not saved:
                # A newer worker can settle and compact this turn while an
                # old transport is still unwinding. Never recreate the claim.
                raise agent_arrival.Superseded("Another worker settled this request.")
        return _answer(_OUTCOMES[saved[0]])

    def _decide(self, step, prepare):
        with self.agent.store() as db:
            current=agent_mail_context.step(db,self.agent.actor,self.key,_request(self.key,step))
            self.decisions[step]=current.request
            if current.saved:
                return current.saved
        task, offer = prepare()
        if not offer:
            return task
        task.update(subject=self.msg["subject"],message=self.msg["body"])
        if len(encode(task).encode()) > 63000:
            return _answer("That app response is too large to review. Can you narrow the request?")
        agent_store._check(task)
        # Resume from the last actual decision, including any local-only result.
        prior = _STEPS[:_STEPS.index(step)]
        earlier = (self.context_request, *(self.decisions[k] for k in prior if k in self.decisions))
        arguments=current.arguments(offer,earlier)
        source=None
        if step in ("read","next"):
            receipt=task["receipt"]
            app=self.evidence[-1]
            source=(tools.identity(dict(id=app["app"],revision=app["revision"]),receipt["tool"]),digest(receipt))
        frame=recall.resume(self.agent,self.msg,arguments["previous_requests"][-1],app=source)
        if source and frame is None:
            task=recall.answering(self.agent,self.transport,self.msg,self.initial,task)
        with self.agent.store() as db:
            inputs=agent_messages.message_origins(self.agent,db,self.msg)
        evidence = self.evidence or offer.evidence
        def verify_source():
            self.client.check_answer(evidence)
            return True
        if evidence:
            verify_source()
        # The menu and schema reads were themselves bound to this pending
        # signed question. Avoid fetching the entire inbox again for them.
        with agent_store.database(self.agent.path, detached=True) as db:
            outcome = ai.infer(db, self.agent.actor, encode(task), objective=self.options["objective"],
                now=agent_local.now(), route=self.choice["route"], effort=self.choice["effort"],
                context="private", before_send=self._fresh_current, owner_control=True,
                bind_context=True,memory=frame,input_origins=inputs,**arguments,
                local_effect_source=agent_messages.reply_source(self.msg),
                verify_source=verify_source if evidence else None,output_limit=2048 if step == "form" else 1024)
        if (outcome["state"] == "completed" and
                (outcome["proposal"] or {}).get("action") not in ("answer", "defer")):
            return dict(state="ready")
        if self.dispatched and outcome["state"] == "held":
            # A fresh operation used this wake even if its report cannot fit.
            return dict(outcome, unspent=False)
        return outcome

    def _find(self, intent, pending, last):
        if intent["action"] == "app_updates":
            after = self.client.update_position()
            private, shared = self.client.changes(), self.client.updates(after=after)
            return tools.notices(private, shared, self.client.member, after)
        cursor = pending.get("cursor", 0)
        if intent["query"] and not pending.get("directory"):
            page = self.client.discover(intent["query"], kinds=["operation", "app"], cursor=cursor)
            task, offer = tools.menu(page, self.pointers, last=last)
            if cursor or task["choices"] or task["more"]:
                return task, offer
        page = self.client.catalog(filter="enabled", cursor=cursor)
        return tools.menu(page, self.pointers, directory=True, last=last)

    def _select(self, name, choice):
        """A page turn is an explicit model choice, never speculative enumeration."""
        pending = {}
        for suffix in _PAGES:
            last = suffix == _PAGES[-1]
            def prepare():
                if name == "find":
                    return self._find(choice, pending, last)
                app = choice["app"]
                phrase = tools.intent("apps", choice.get("query", ""), self.msg["body"])["query"]
                page = self.client.tools(app, phrase, cursor=pending.get("cursor", 0))
                return tools.menu(page, self.pointers, app=app, last=last)
            result = self._decide(name + suffix, prepare)
            pending = result.get("proposal") or {}
            if pending.get("action") != "more":
                return result
        raise ValueError("Narrow the app selection.")

    def _form(self, selected):
        if selected["action"] == "resolve":
            app, tool = self.client.resolve(selected["hit"])
        elif selected["action"] == "shared_form":
            app, tool = self.client.form(selected["card"])
        else:
            app = selected["app"]
            tool = self.client.describe(app, selected["tool"])
        if not tools.readable(tool):
            return _answer("This operation needs a separate change or approval. I didn't run it."), None
        if not app.get("native") and not tool.get("present"):
            return _answer("I don't have permission to share this app's result with you."), None
        return tools.form(app, tool)

    def _follow(self, plan):
        app, desired = plan["app"], plan["subscribed"]
        with self._claim("follow", plan) as (request, fresh, saved):
            if saved:
                return _answer(_OUTCOMES[saved])
            if fresh:
                try:
                    item = self.client.preferences(app, subscribed=desired)
                except OSError:
                    fresh = False
            if not fresh:
                catalog = self.client.catalog(app["id"], filter="enabled")
                item = next((x for x in catalog["items"] if x["id"] == app["id"]), {})
            if (item.get("revision") != app["revision"] or not item.get("enabled")
                    or item.get("subscribed") is not desired):
                return self._finish(request, "unverified")
            return self._finish(request, "on" if desired else "off")

    def _acknowledge(self, plan):
        # The decision and exact page digest are durable before either cursor moves.
        with self._claim("acknowledge", plan) as (request, fresh, saved):
            if saved:
                return _answer(_OUTCOMES[saved])
            if not fresh:
                return self._finish(request, "partial")
            private, shared = self.client.changes(), self.client.updates()
            if plan["check"] != digest([private, shared]):
                return self._finish(request, "changed")
            for change in private:
                self.client.acknowledge(change)
            if private and shared["items"]:
                self._question()
            self.client.ack(shared)
            return self._finish(request, "ack")

    def _read(self, step, plan, running):
        app, tool, args = plan["app"], plan["tool"], plan["arguments"]
        if step == "next":
            self.client.check_answer(self.evidence[:-1])
            item = self.client.describe(app, tool)
            if (item.get("approval") != tool.get("approval") or not tools.readable(item)
                    or set(item["inputSchema"].get("required", ())) - args.keys()):
                return _answer("That selection needs additional input or approval."), None
        # A built-in read has no stored body. Keep its claim through the
        # reporting decision so a concurrent wake cannot win with status only.
        request, fresh, saved = running.enter_context(self._claim(step, plan))
        if saved:
            return _answer(_OUTCOMES[saved]), None
        if fresh:
            self.dispatched = True
            try:
                result = self.client.call(app, tool, args, request_id=request)
            except OSError:
                # The fallback read would be refused locally if the draft expired
                # during dispatch. Leave the claim for the next authorized poll.
                with self.agent.store() as db:
                    if not self.current(db):
                        return dict(state="waiting"), None
                fresh = False
        if not fresh:
            try:
                result = self.client.receipt(app, request)
            except agent_arrival.Superseded:
                raise
            except OSError:
                if self.dispatched:
                    raise
                return dict(state="waiting",receipt_only=True), None
            except ValueError:
                # A stale draft can prevent even the receipt read. No signed
                # disposition arrived to hand off or to settle the call.
                with self.agent.store() as db:
                    if not self.current(db):
                        return dict(state="waiting", receipt_only=not self.dispatched), None
                return self._finish(request, "unknown"), None
        if not isinstance(result, dict):
            raise ValueError("Review the selected operation receipt.")
        # Keep the signed identity and status until the draft is checked, even
        # when preparing the report loses its private context.
        keys = ("request_id", "app", "revision", "tool", "version", "state")
        self.disposition = {k: result.get(k) for k in keys}
        with self.agent.store() as db:
            if not self.current(db):
                return dict(state="stale", receipt=self.disposition), None
        if result.get("state") != "succeeded":
            return self._finish(request, "failed" if result.get("state") == "failed" else "unknown"), None
        if (result["request_id"], result["app"], result["revision"], result["tool"], result["version"]) != (
                request, app["id"], app["revision"], tool["name"], tool["version"]):
            raise ValueError("Review the selected operation receipt.")
        if app["native"] and "data" not in result:
            return self._finish(request, "private"), None
        if not app["native"] and not result.get("present"):
            raise ValueError("Review the current sharing permission.")
        return tools.report(result, follow=step == "read" and app["native"])

    def advance(self, intent):
        result = self._select("find", intent)
        selected = result.get("proposal") or {}
        if selected.get("action") == "open":
            result = self._select("list", selected)
            selected = result.get("proposal") or {}
        if selected.get("action") == "follow":
            return self._follow(selected)
        if selected.get("action") == "acknowledge":
            return self._acknowledge(selected)
        if selected.get("evidence"):
            self.evidence = selected["evidence"]
            return dict(result,proposal=dict(action="answer"))  # Keep the actual final model request identity.
        if selected.get("action") not in ("resolve", "describe", "shared_form"):
            return result
        result = self._decide("form", lambda: self._form(selected))
        plan = result.get("proposal") or {}
        if plan.get("action") != "call":
            return result
        if selected["action"] == "shared_form":
            # Keep the exact invitation on resumed plans as well. Studio
            # checks it under the same lock as the operation reservation.
            if not plan["tool"].get("form_ref"):
                raise ValueError("Reopen the current shared form.")
        app = plan["app"]
        for step in ("read", "next"):
            self.evidence.append(dict(app=app["id"], revision=app["revision"],
                                      request_id="app-" + digest([self.key, step]), approval=plan["tool"]["approval"]))
            if app["native"] and plan["tool"].get("protocol", {}).get("channel") == "reference-search":
                # Return the original selector for local rechecks. Studio stores only its digest.
                self.evidence[-1]["query"] = plan["arguments"]["query"]
            with ExitStack() as running:
                result = self._decide(step, lambda: self._read(step, plan, running))
            if result.get("state") != "completed":
                return result
            if not result.get("usage_ref"):
                self.evidence.clear()
                return result
            decision = result["proposal"] or {}
            if decision.get("action") != "next":
                return result
            plan = dict(decision, app=app, tool=dict(decision["tool"], approval=plan["tool"]["approval"]))
        raise ValueError("Review this operation in the app.")
