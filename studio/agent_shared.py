"""Discover and use Studio resources with a personal identity.

Only the worker sees grants and signed receipts. The model selects an opaque
menu entry and supplies arguments. A subsequent poll can observe the original
job without creating a new one. No transport holds a personal database lock.
"""
import json

from . import agent_arrival as wire, agent_peer_compute, agent_peer_work, agent_resources, agent_store
from . import client_dialogue
from .agent_store import digest, encode, identifier


LAUNCH_WORKERS = ("host", "launch_workers")
PLAN = ("plan", "plan_departments")
INVITE = ("email", "invite")
GUIDES = ("guides", "reference_guides")
CPU = ("cpu", "calculate")
SANDBOX = ("local", "managed_sandbox")
STEER = ("local", "sandbox_steer")


def _offer(method, description, binding, **details):
    return dict(key=digest([method, binding])[:16], kind=binding["kind"], method=method,
                description=description, **details), binding


def capability(entry):
    """Use the producer's explicit kind and method together."""
    return entry.get("kind"), entry.get("method")


def _catalog(agent, transport, public):
    client = agent_resources.Client(agent, transport)
    catalog = client.catalog()
    if "services" in catalog["resources"]:
        try:
            hosts = [h for page in client.host_pages(grant=catalog["resources"]["services"])
                     for h in page["hosts"]]
        except (ValueError, OSError):
            hosts = []
        for h in hosts:
            for m in h["methods"]:
                yield _offer(m["name"], m["description"], dict(kind="host", grant=h["grant"],
                            host=h["host"]), server=h["label"])
        try:
            for page in client.service_pages(grant=catalog["resources"]["services"]):
                for service in page["services"]:
                    if not service["remaining"]:
                        continue
                    selection = {k:service[k] for k in ("grant_id","revision","target")}
                    for op in service["operations"]:
                        if op["max_micros"] <= service["available_micros"]:
                            yield _offer(op["operation"], service["action"], dict(kind="service",
                                grant=page["grant"], **selection), server=service["connection"],
                                arguments=op["arguments"], max_micros=op["max_micros"])
        except (ValueError, OSError):
            pass
    try:
        cpu = agent_peer_compute.Client(agent, transport).status()
        for grant in cpu["grants"]:
            if grant["state"] == "active" and grant["available"]:
                yield _offer("calculate", "Public numeric Python program ending with print(number or list). "
                             "No file or network access. Use the program field.",
                             dict(kind="cpu", grant=grant["grant"]), server="Studio CPU",
                             remaining=grant["limit"]-grant["used"])
    except (ValueError, OSError):
        pass

    if public and (rights:=catalog.get("resources",{}).get("knowledge")):
        yield _offer("reference_guides", "Explore a public topic (query) in Studio's knowledge base. "
                     "Find current provider guides, implementation ideas and member results. "
                     "Use only public search words.", dict(kind="guides",grant=rights),
                     server="Studio knowledge", public_guides=True)

    # The signed server determines authority. A title in a profile grants nothing.
    if catalog.get("rank") == "coordinator" and not public:
        try:
            seat = catalog["grant"]
            options = client._send(dict(action="options", grant=seat), channel="recruit")
        except (ValueError, OSError):
            return
        if options.get("plan"):
            yield _offer("plan_departments", "Replace the optional list of department names and purposes. "
                         "It can stay empty. Placement and hiring are separate.",
                         dict(kind="plan",grant=seat,plan=options["plan"]),
                         departments=options["departments"])
        if options.get("email"):
            yield _offer("invite", "Queue a Studio invitation for the exact address the owner supplied. "
                         "Use email and a short optional note for the recipient.", dict(kind="email",grant=seat))


def _transport(agent, transport):
    return agent_peer_work._worker(agent, transport).transport


def menu(agent, transport=None, *, public=True, owner=False):
    """Display public signatures only. Never supply signing material to inference."""
    choices = []
    try:
        for entry, _ in _catalog(agent, _transport(agent, transport), public):
            agent_store._check(entry)
            choices.append(entry)
    except (ValueError, OSError):
        pass
    with agent.store() as db:
        enabled = db.execute("""SELECT 1 FROM agent_model_grants g,json_each(g.tools) AS t
            WHERE g.actor=? AND t.value='managed_sandbox'""",(agent.actor,)).fetchone()
    if enabled:
        from . import agent_managed
        choices.extend(dict(item,paid=True) for item in agent_managed.menu(agent,public=public))
    if owner and not public:
        from . import agent_session_controls as controls
        choices.extend(controls.menu(agent,public=False))
    return choices


def fit_menu(entries, budget, *, query="", overflow_reserve=0):
    """Fit whole authorized entries; reserve metadata and rank only on overflow."""
    entries=list(entries)
    costs=[len(encode(entry).encode()) for entry in entries]
    if sum(costs)+max(0,len(entries)-1)<=budget:
        return entries
    budget-=overflow_reserve
    indexed=list(zip(entries,costs))
    if query:
        from . import client_terms
        terms=set(client_terms._terms(query))
        def relevance(item):
            entry=item[0]
            labels=set(client_terms._terms(" ".join(str(entry.get(k,"")) for k in ("method","server"))))
            words=set(client_terms._terms(str(entry.get("description",""))))
            return len(terms & (labels | words)),len(terms & labels)
        indexed.sort(key=relevance,reverse=True)
    result=[]
    for entry,size in indexed:
        cost=size+int(bool(result))
        if cost<=budget:
            result.append(entry)
            budget-=cost
    return result


def menu_page(entries, budget, *, query):
    """Fit eligible entries into an existing array and disclose any truncation."""
    count = len(entries)
    notice = dict(resource_inventory=dict(shown=count, available=count))
    # A comma replaces the two outer braces in a nonempty prompt object.
    reserve = len(encode(notice).encode()) - 1
    selected = fit_menu(entries, budget, query=query, overflow_reserve=reserve)
    if len(selected) == count:
        return selected, {}
    notice["resource_inventory"]["shown"] = len(selected)
    return selected, notice if len(encode(notice).encode()) - 1 <= budget else {}


def _pin(agent, transport, entry, purpose, arguments, operation, current):
    """Hold on a changed proposal. A lost submit acknowledgment repeats the same signed operation."""
    identifier(operation)
    agent_store._check(arguments)
    if (not isinstance(arguments,dict) or len(encode(arguments).encode())>22000
            or not isinstance(purpose,str) or not 0<len(purpose.strip())<=240):
        raise ValueError("Choose a public purpose and arguments within the service limits.")
    checksum = digest([entry,purpose,arguments])
    def prior(db):
        if not current(db):
            raise ValueError("Check the current approval.")
        link = wire._link(db)
        row = db.execute("SELECT * FROM agent_shared_calls WHERE operation=?", (operation,)).fetchone()
        if row and (row["checksum"]!=checksum or row["reference"]!=link["reference"] or
                    row["workspace"]!=link["workspace"]):
            raise ValueError("Check the original operation.")
        return row

    with agent.store(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS agent_shared_calls(
           operation TEXT PRIMARY KEY, workspace TEXT, reference TEXT, checksum TEXT,
           binding TEXT, job INTEGER, misses INTEGER NOT NULL DEFAULT 0, receipt TEXT)""")
        row = prior(db)
    if row:
        return row
    public_read = capability(entry) == GUIDES
    binding = next((binding for item,binding in _catalog(agent,transport,public_read)
                    if item["key"]==entry["key"] and capability(item)==capability(entry)),None)
    if binding is None:
        raise ValueError("Check the original service.")
    if binding["kind"]=="service":
        preview = agent_resources.Client(agent,transport,before_dispatch=current).preview(
            method=entry["method"], arguments=arguments, purpose=purpose,
            **{k:v for k,v in binding.items() if k!="kind"})
        binding["digest"] = preview["digest"]
    with agent.store(write=True) as db:
        if not prior(db):
            link = wire._link(db)
            db.execute("INSERT INTO agent_shared_calls(operation,workspace,reference,checksum,binding) VALUES(?,?,?,?,?)",
                       (operation,link["workspace"],link["reference"],checksum,encode(binding)))
        return prior(db)


def _invoke(agent, transport, current, row, name, arguments, purpose, *, receipt_only=False):
    params = json.loads(row["binding"])
    kind = params.pop("kind")
    operation, job = row["operation"], row["job"]
    grant = params["grant"]
    client = agent_resources.Client(agent, transport, before_dispatch=current)
    if (kind, name) == GUIDES and set(arguments)=={"query"}:
        return client.resource(dict(action="guides",grant=grant,operation=operation,purpose=purpose,
                                    query=arguments["query"]))
    if kind=="host":
        data = dict(action="host_result",operation=operation,**params)
        if not job and not receipt_only:
            data.update(action="host_request",method=name,arguments=arguments,purpose=purpose)
        return client.resource(data)
    if kind=="service":
        if job or receipt_only:
            return client.result(grant=grant,operation=operation)
        return client.resource(dict(params,action="request",operation=operation,method=name,
                                    arguments=arguments,purpose=purpose))
    if (kind, name) == CPU:
        cpu = agent_peer_compute.Client(agent, transport)
        cpu.link.before_dispatch = current
        if not job:
            if set(arguments)!={"program"}:
                raise ValueError("Choose a program.")
            return cpu.submit(grant=grant,operation=operation,purpose=purpose,**arguments)
        return cpu.pull(job,grant=grant)
    if (kind, name) == INVITE and set(arguments) in ({"email"}, {"email","note"}) or (
            (kind, name) == PLAN and set(arguments)=={"departments"}):
        return client._send(dict(params,action=kind,operation=operation,**arguments),channel="recruit")
    raise ValueError("Unexpected arguments.")


def disposition(kind,state):
    """Only a terminal status may outlive a private draft. Never store a response body."""
    if kind in ("host","service"):
        if state=="withheld":
            return "succeeded"
        if state=="held" and kind=="service":
            return "failed"  # Held before dispatch, as in org_requests.report.
        if state in ("succeeded","failed"):
            return state


def pin_job(db,operation,job,*,receipt=None):
    return type(job) is int and job>0 and db.execute(
        """UPDATE agent_shared_calls SET job=?,receipt=coalesce(receipt,?)
           WHERE operation=? AND (job IS NULL OR job=?) AND (receipt IS NULL OR receipt=?)""",
        (job,receipt,operation,job,receipt)).rowcount


def receipt_pending(agent,operation):
    """An unresolved signed dispatch can be checked without creating a new effect."""
    with agent.store() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_shared_calls'").fetchone():
            row=db.execute("SELECT job,misses FROM agent_shared_calls WHERE operation=?",(operation,)).fetchone()
            return bool(row and (row["job"] or row["misses"]))
    return False


def _disconnected(agent, row):
    # These are signed Studio requests with durable operation IDs on both
    # sides. This recovery path never resubmits an external provider call.
    if row["job"]:
        return dict(state="waiting",job=row["job"],receipt_only=True)
    with agent.store(write=True) as db:
        db.execute("""UPDATE agent_shared_calls SET misses=misses+1
            WHERE operation=? AND checksum=? AND misses=? AND misses<3 AND job IS NULL""",
                   (row["operation"], row["checksum"], row["misses"]))
        current = db.execute("SELECT misses,job FROM agent_shared_calls WHERE operation=?",
                             (row["operation"],)).fetchone()
    if current and current["job"]:
        return dict(state="waiting",job=current["job"])
    if current and current["misses"] < 3:
        return dict(state="waiting",unconfirmed=True)
    return dict(state="unknown")


def _launch_report(job, arguments, data):
    """Use requested names and only the matching host receipt. Placement happens separately."""
    unavailable = f"I couldn't confirm the individual outcomes for request {job}. Check before retrying."
    people = data.get("people")
    requested = arguments.get("people")
    if people == [] and data.get("state") == "unavailable":
        return f"The host couldn't start request {job}. Check its worker settings."
    if (not isinstance(people, list) or not isinstance(requested, list)
            or not 1 <= len(people) == len(requested) <= 99):
        return unavailable
    statuses = {"queued": "invitation queued", "invited": "invited",
                "expired": "invitation expired", "unavailable": "unavailable"}
    lines, positions, seen = [], {}, set()
    for index, (person, source) in enumerate(zip(people, requested), 1):
        name = wire.profile(source)["name"]
        if not isinstance(person, dict) or person.get("name") != name:
            return unavailable
        if set(person) == {"name", "application"}:
            application = person["application"]
            if type(application) is not int or not 0 < application < 2**63 or application in seen:
                return unavailable
            seen.add(application)
            label = "application recorded"
            detail = f"application #{application} recorded"
        elif (set(person) == {"name", "state"} and isinstance(person["state"], str)
              and person["state"] in statuses):
            label = detail = statuses[person["state"]]
        else:
            return unavailable
        lines.append(f"{name} — {detail}")
        positions.setdefault(label, []).append(str(index))
    report = "\n".join([f"Request {job}", *lines])
    if (len(report) <= 1200 and client_dialogue._safe(report)
            and not client_dialogue.confidential(report) and not client_dialogue.REFERENCE.search(report)):
        return report
    # Large batches and names resembling private data still get a complete
    # position-by-position receipt. The ordinary reply screen applies again.
    return "\n".join([f"Request {job} in the original order",
                      *(f"{label.capitalize()} — {', '.join(ids)}" for label, ids in positions.items())])


def use(agent, transport, entry, purpose, arguments, operation, *, current, owner=False, before_submit=None,
        on_receipt=None, receipt_current=None):
    """One authorized action or its receipt. Keep recovery signals out of the evidence."""
    try:
        source, method = capability(entry)
        if not source or not method:
            return dict(state="held")
        if (source, method) == SANDBOX:
            from . import agent_managed
            item = {k:v for k,v in entry.items() if k!="paid"}
            return agent_managed.use(agent,item,purpose,arguments,operation,current=current,owner=owner,
                                     before_submit=before_submit,on_receipt=on_receipt)
        if owner and source == "local":
            from . import agent_session_controls as controls
            if method in controls.METHODS:
                return controls.use(agent,entry,purpose,arguments,operation,current=current,
                                    before_submit=before_submit,on_receipt=on_receipt)
        transport = _transport(agent, transport)
        row = _pin(agent, transport, entry, purpose, arguments, operation, current)
        kind = json.loads(row["binding"])["kind"]
        # A receipt is interpreted under its original signed binding.
        action = kind, method
        def fresh(db):
            return current(db) and (before_submit is None or before_submit(db))
        with agent.store() as db:
            live=fresh(db)
        item=None
        if not row["job"] and row["misses"] and kind in ("host","service"):
            # An interrupted submit may already have committed. Ask only for
            # its original operation receipt, even if the draft is now stale.
            try:
                item=_invoke(agent,transport,current,row,entry["method"],arguments,purpose,receipt_only=True)
            except (OSError,wire.Superseded):
                return dict(_disconnected(agent,row),receipt_only=True)
            except ValueError:
                pass  # Missing/not available; never treat this as permission to start.
        collecting = row["job"] or item is not None
        if item is None:
            if not row["job"] and (row["misses"]>=3 or not live):
                return dict(state="unknown" if row["misses"] else "held")
            try:
                dispatch=current if row["job"] else fresh
                item=_invoke(agent,transport,dispatch,row,entry["method"],arguments,purpose)
            except (OSError,wire.Superseded) as error:
                # Host and service requests can read the original operation
                # after a verified reply is superseded by a newer local serial.
                if isinstance(error,wire.Superseded) and kind not in ("host","service"):
                    raise
                return _disconnected(agent,row)
        # A job ID pins the request, but a timed-out read cannot confirm its state.
        if on_receipt and collecting:
            on_receipt()
        job = item.get("id")
        with agent.store(write=True) as db:
            receipt=disposition(kind,item.get("state")) if receipt_current else None
            if not current(db):
                if (kind in ("host","service") and receipt_current and receipt_current(db)
                        and pin_job(db,operation,job,receipt=receipt)):
                    if receipt:
                        return dict(state="stale",receipt=None)
                    return dict(state="waiting",receipt_only=bool(collecting))
                return dict(state="held")
            if kind in ("host","service","cpu") and not pin_job(db,operation,job,receipt=receipt):
                return dict(state="held")
            if action in (INVITE, PLAN):
                # These terminal acknowledgements have no job ID. Only an exact
                # replay of a previously acknowledged operation is receipt work.
                if (action == PLAN and item != {"state": "planned"} or
                        action == INVITE and (item.get("state") != "queued" or not wire._hex(item.get("ref"), 32))):
                    return dict(state="unknown")
                proof = digest(item)
                if not db.execute("""UPDATE agent_shared_calls SET receipt=? WHERE operation=? AND checksum=?
                        AND (receipt IS NULL OR receipt=?)""", (proof, operation, row["checksum"], proof)).rowcount:
                    return dict(state="unknown")
                if on_receipt and row["receipt"]==proof:
                    on_receipt()
            live=fresh(db)
        if not live:
            if kind in ("host","service","cpu"):
                state=item.get("state")
                if state in ("queued","running","claimed","dispatch","pending"):
                    return dict(state="waiting",job=job)
                # Settlement may be known, but the obsolete source cannot
                # authorize a new follow-up, raw result or another effect.
                return dict(state="unknown" if state=="unknown" else "held",job=job)
            return dict(state="held")
        if action == GUIDES:
            return dict(state="succeeded",reference=item["reference"],summary=_guide_text(item))
        state = item.get("state") or "unknown"
        if action in (INVITE, PLAN):
            # Confirm the queue, never mailbox delivery or a future placement.
            return dict(state="succeeded",summary="Invitation queued." if action==INVITE else "Plan saved.")
        if state in ("queued","running","claimed","dispatch","pending"):
            return dict(state="waiting",job=job)
        launch = action == LAUNCH_WORKERS
        data = item.get("response",item.get("output"))
        charge = {"spent_micros":item["spent_micros"]} if kind=="service" and "spent_micros" in item else {}
        if ((kind in ("host","service") and state=="withheld")
                or kind=="service" and state=="succeeded" and data is None):
            note = (f"Request {job} succeeded but the answer is unavailable. "
                    "Check the result with the operator before considering another request.")
            if charge.get("spent_micros") is not None:
                note += f" Reported cost {charge['spent_micros']} USD micros."
            result = dict(state="withheld", job=job, summary=note, **charge)
            if launch and owner:
                result["owner_report"] = note
            return result
        if kind=="service" and state=="held":
            result = dict(state=state,job=job,**charge)
            if owner:
                result["owner_report"] = f"Request {job} was held before dispatch."
            return result
        if state in ("succeeded","completed"):
            if data is None:
                return dict(state="held")
            agent_store._check(data)
            note = f"Request {job} completed."
            if launch:
                if not isinstance(data, dict):
                    return dict(state="held")
                if data.get("state")=="partial":
                    note = f"Partial result for request {job}. Check each person before taking further action."
                elif data.get("state")=="expired":
                    note = f"The invitations for request {job} expired without applications."
                if owner:
                    return dict(state="succeeded",job=job,summary=note,response=data,
                                owner_report=_launch_report(job,arguments,data))
            if action == CPU:
                note += " Public result " + data
            return dict(state="succeeded",job=job,summary=note,response=data,**charge)
        status = "unknown" if state == "unknown" else "failed"
        if launch and owner:
            note = (f"The outcome of request {job} is unknown." if status == "unknown"
                    else f"The host reported that request {job} failed.")
            return dict(state=status, job=job, owner_report=note + " Check the roster before retrying.")
        return dict(state=status, job=job, **charge)
    except wire.Superseded:
        return dict(state="waiting",unconfirmed=True)
    except OSError:
        return dict(state="unknown")
    except (KeyError,ValueError,TypeError,RecursionError):
        return dict(state="held")


def _guide_text(receipt):
    cards = receipt["cards"]
    if not isinstance(cards, list) or len(encode(cards).encode()) > 6000:
        raise ValueError("Check the shared references.")
    agent_store._check(cards)
    return encode(cards) if cards else "No matching shared guide was found."


def refresh(agent, transport, handle, *, current):
    """Re-read a signed selection. A changed grant, result or source invalidates it."""
    try:
        client = agent_resources.Client(agent,_transport(agent,transport),before_dispatch=current)
        return _guide_text(client.resource(dict(action="guide_check",reference=handle)))
    except (ValueError,KeyError,TypeError,RecursionError,wire.Superseded):
        return None
