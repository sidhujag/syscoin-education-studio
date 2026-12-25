"""Private operation receipts. Do not hold a workspace transaction across provider I/O."""
from dataclasses import dataclass
import json
from unicodedata import normalize

from . import app_discovery, app_mcp, org_app_chat, org_app_forms, org_app_views, org_peer_access as seats, org_store as store
from .agent_store import digest, encode
from .org_apps import CHANGED, fields, request_id, require


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_results(
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, request TEXT NOT NULL, checksum TEXT NOT NULL,
        app TEXT NOT NULL, revision TEXT NOT NULL, binding TEXT NOT NULL,
        tool TEXT NOT NULL, version TEXT NOT NULL, state TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT 'null', updated INTEGER NOT NULL,
        UNIQUE(actor,request))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_recent ON org_app_results(actor,app,binding,id)")


def saved(db, actor, request):
    if seats.installed(db, "org_app_results"):
        return db.execute("SELECT * FROM org_app_results WHERE actor=? AND request=?", (actor, request)).fetchone()


def _bind_sources(db, row, event, answer, *, selector=None, authority=None):
    """Keep only an opaque return address for this exact receipt."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_sources(
        event INTEGER NOT NULL, receipt INTEGER NOT NULL, refs TEXT NOT NULL,
        PRIMARY KEY(event,receipt)) WITHOUT ROWID""")
    refs = digest(answer.data) if answer.sources is None else answer.sources
    if event==0:
        # Not a guided DM. Bind actual source, original selector and exact
        # app authority without storing the raw response or query.
        refs=dict(proof=refs,query=digest(selector),authority=digest(authority))
    db.execute("INSERT INTO org_app_sources(receipt,event,refs) VALUES(?,?,?)",
               (row["id"], event, encode(refs)))
    return digest([row["checksum"],refs])


def check_sources(db, access, row, event, *, query=None):
    """Authority to open an app can survive the withdrawal of a particular item."""
    adapter = access.native
    verify = adapter.tools[row["tool"]].recheck
    if verify:
        require(seats.installed(db, "org_app_sources"))
        proof = db.execute("SELECT refs FROM org_app_sources WHERE receipt=? AND event=?",
                           (row["id"], event)).fetchone()
        selector = {} if query is None else dict(query=query)
        require(proof and verify(adapter.context, json.loads(proof[0]), **selector))


def _checked_tool(access, data):
    require(access.native)
    tool=access.native.tools.get(data["tool"])
    require(tool and not tool.write and not tool.fresh and not tool.operation and tool.recheck)
    return tool


def _check_source(db, access, data, session):
    fields(data, "app revision request_id source_stamp", "query")
    require(session and session.fields and not session.question and access.native and access.enabled)
    row=saved(db,access.actor,request_id(data))
    receipt=_receipt(access,row)
    require(receipt["state"]=="succeeded" and receipt.get("effect")=="read"
            and access.permits("invoke",row["tool"]))
    tool=_checked_tool(access,row)
    require(seats.installed(db,"org_app_sources"))
    saved_proof=db.execute("SELECT refs FROM org_app_sources WHERE receipt=? AND event=0",(row["id"],)).fetchone()
    require(saved_proof)
    proof=json.loads(saved_proof[0])
    query=data.get("query")
    require(isinstance(proof,dict) and set(proof)=={"proof","query","authority"}
            and proof["authority"]==digest(access.authority) and proof["query"]==digest(query)
            and data["source_stamp"]==digest([row["checksum"],proof]))
    require("query" not in data or tool.channel=="reference-search" and isinstance(query,str))
    selector={} if query is None else dict(query=query)
    require(tool.recheck(access.native.context,proof["proof"],**selector))
    return dict(current=True)


def _receipt(access, row):
    require(row and row["app"] == access.install.profile["id"] and row["binding"] == access.binding)
    result = dict(app=row["app"], revision=row["revision"], tool=row["tool"], version=row["version"],
                  request_id=row["request"], state=row["state"], updated=row["updated"])
    if access.native:
        if result["state"] == "cancelled":
            return dict(result, native=True, present=False, summary="Cancelled before processing")
        # Source permissions can change independently of membership. Persist
        # only the disposition, never private mail, a calendar or a program.
        tool = access.native.tools.get(row["tool"])
        if not tool or tool.describe()["version"] != row["version"]:
            # An old name can be missing or mean a different action now.
            return dict(result, state="withheld", native=True, present=False, summary=row["summary"])
        if not access.enabled:
            result["state"] = "withheld"
        return dict(result, native=True, present=False, summary=row["summary"],
                    effect="change" if tool.write else "read")
    if row["state"] == "succeeded":
        if not access.enabled or not access.permits("invoke", row["tool"]):
            return dict(result, state="withheld")
        result.update(summary=row["summary"], data=json.loads(row["data"]),
                      present=access.permits("present", row["tool"]))
        if result["data"] is not None:
            org_app_views.offer(access, result, row["tool"], row["version"],
                                ["receipt", row["request"], row["summary"], row["data"]])
    return result


def _result_key(text):
    return normalize("NFC", normalize("NFD", text).casefold())


def _history(db, access, data):
    query, cursor = data.get("query", ""), data.get("cursor", 0)
    if not isinstance(query, str) or len(query) > 160 or type(cursor) is not int or not 0 <= cursor < 2**63:
        raise ValueError("Use a short query and a previous result cursor.")
    if not seats.installed(db, "org_app_results"):
        return dict(items=[], next=None)
    # SQLite lower() only folds ASCII. Filter the complete authorized range
    # in SQL before cutting the page, including canonically equivalent text.
    if not db.execute("SELECT 1 FROM pragma_function_list WHERE name='studio_result_key'").fetchone():
        db.create_function("studio_result_key", 1, _result_key, deterministic=True)
    query = _result_key(query)
    # Seek by receipt ID. Concurrent arrivals cannot move the next page.
    rows = db.execute("""SELECT * FROM org_app_results
        WHERE actor=? AND app=? AND binding=? AND id<?
        AND (?='' OR instr(studio_result_key(summary),?) OR instr(studio_result_key(tool),?))
        ORDER BY id DESC LIMIT 7""", (access.actor, data["app"], access.binding, cursor or 2**63-1,
                                      query, query, query)).fetchall()
    return dict(items=[_receipt(access, r) for r in rows[:6]], next=rows[5]["id"] if len(rows) > 6 else None)


def _checksum(data):
    # The detached signature changes with the signed serial on each retry.
    return digest({k: v for k, v in data.items() if k != "proof"})


def _duplicate(db, access, data):
    row = saved(db, access.actor, request_id(data))
    if row:
        require(row["checksum"] == _checksum(data), "That request ID already names another operation.")
        return dict(item=_receipt(access, row))


def _cancel_pending(db, access, data):
    """Close an unused private ID under the call's write lock. Never undo a committed action."""
    fields(data, "app revision request_id")
    key = request_id(data)
    require(access.native and key[0].isalnum())
    _install(db)
    db.execute("""INSERT INTO org_app_results(
        actor,request,checksum,app,revision,binding,tool,version,state,updated)
        VALUES(?,?,'',?,?,?,'','','cancelled',?)
        ON CONFLICT(actor,request) DO NOTHING""",
        (access.actor, key, data["app"], data["revision"], access.binding, access.native.context.now))
    return dict(item=_receipt(access, saved(db, access.actor, key)))


def prepare(db, access, data, *, session=None):
    action = data["action"]
    if action == "receipt":
        fields(data, "app revision request_id")
        key = request_id(data)
        row = saved(db, access.actor, key)
        if row is None and access.native and access.enabled and access.permits("invoke"):
            # Local effects and their receipt commit together. A missing receipt
            # is a snapshot, not a reason to issue a second operation.
            return dict(item=dict(app=data["app"], revision=data["revision"], request_id=key,
                                  state="not_recorded", native=True, present=False))
        return dict(item=_receipt(access, row))
    require(access.enabled and access.permits("invoke"), "Enable an authorized app first.")
    if action == "check_source":
        return _check_source(db,access,data,session)
    if action == "cancel_pending":
        return _cancel_pending(db, access, data)
    if action == "results":
        fields(data, "app revision", "query cursor")
        return _history(db, access, data)
    if action == "tools":
        fields(data, "app revision", "query cursor inputs")
        app_discovery.search([], data.get("query", ""), data.get("cursor", 0))
        names = data.get("inputs", [])
        if (not isinstance(names, list) or len(names) > 32 or
                any(not isinstance(v, str) or not v.strip() or len(v) > 96 or not v.isprintable()
                    for v in names) or len(set(names)) != len(names)):
            raise ValueError("Name up to 32 distinct input fields.")
    elif action in ("resolve", "describe", "call"):
        if action == "resolve":
            # A directory reference identifies an operation, never an authorization.
            # Remote names are listed without contacting their providers for versions.
            fields(data, "app revision tool reference", "version")
        elif action == "call":
            fields(data, "app revision tool version arguments request_id",
                   "protocol proof operator source_check" if access.native else "provider_stamp form_ref")
        else:
            fields(data, "app revision tool version", "source_check" if access.native else "form_ref")
        require(isinstance(data["tool"], str) and access.permits("invoke", data["tool"]))
        if action == "resolve":
            from .app_search import _operation_id
            require(data["reference"] == _operation_id(data["app"], data["tool"]))
        if "version" in data or access.native:
            require(isinstance(data.get("version"), str) and 0 < len(data["version"]) <= 128)
        if "source_check" in data:
            require(data["source_check"] is True and session and session.fields and not session.question and access.native)
            if action=="call":
                _checked_tool(access,data)
        if action == "call":
            if "provider_stamp" in data:
                org_app_views.check_form(access, data, session)
            if not isinstance(data["arguments"], dict) or len(encode(data["arguments"]).encode()) > 24000:
                raise ValueError("Use a small JSON object for the app inputs.")
            if existing := _duplicate(db, access, data):
                return existing
            if access.native:
                return _local(db, access, data, session)
        elif access.native:
            item=access.native.selected(data)
            if data.get("source_check"):
                tool=access.native.tools[data["tool"]]
                item=dict(item,source_check=bool(tool.recheck and not tool.write and not tool.fresh and not tool.operation))
            return _schema(access, data,item)
    else:
        raise ValueError("Choose a supported app action.")
    return Remote(access, data)


def _schema(access, data, item):
    if item.pop("interactive", False) is True:
        org_app_views.offer(access, item, item["name"], item["version"])
    if "form_ref" in data:
        return dict(app=access.profile(), item=dict(item, form_ref=data["form_ref"]))
    if data["action"] == "resolve":
        return dict(app=access.profile(), item=item)
    return dict(item=item)


def _local(db, access, data, session):
    """Check, dispatch once and commit a status in the same workspace write."""
    if not data["request_id"][0].isalnum():
        raise ValueError("Begin a Studio request ID with a letter or digit.")
    adapter = access.native
    _install(db)
    answer = adapter.execute(data, session)
    tool = adapter.tools[data["tool"]]
    saved_at = adapter.context.now
    db.execute("""INSERT INTO org_app_results(
        actor,request,checksum,app,revision,binding,tool,version,state,summary,updated)
        VALUES(?,?,?,?,?,?,?,?,'succeeded',?,?)""",
        (access.actor, data["request_id"], _checksum(data), data["app"], data["revision"], access.binding,
         tool.name, data["version"], tool.title, saved_at))
    row = saved(db, access.actor, data["request_id"])
    stamp=None
    if tool.recheck and getattr(session, "question", None):
        _bind_sources(db, row, session.question["event"], answer)
    elif data.get("source_check"):
        selector=data["arguments"].get("query") if tool.channel=="reference-search" else None
        stamp=_bind_sources(db,row,0,answer,selector=selector,authority=access.authority)
    receipt = _receipt(access, row)
    if stamp:
        receipt["source_stamp"]=stamp
    result = dict(item=dict(receipt, **adapter.private_view(answer)))
    if access.actor == "owner":
        result["view_stamp"] = access.view_stamp
    return result


@dataclass(frozen=True)
class Remote:
    access: object
    data: dict

    def _current(self, hub, db, now, *, original=None):
        item = hub.access(db, now, self.access.actor, self.data["app"])
        if not item or item.authority != self.access.authority or not item.enabled:
            return False
        return not self.access.native or (
            item.native and item.native.listings() == original)

    def resolve(self, session):
        if self.data["action"] == "call":
            return self._invoke(session)
        signer = None
        if self.access.native:
            allowed = self.access.native.listings()
        else:
            try:
                items = app_mcp.discovery(self.access.install.server)
            except Exception:
                raise store.Conflict("The app directory is unavailable. Retry when it reconnects.") from None
            with session.transaction() as (db, now, hub):
                require(self._current(hub, db, now))
                org_app_chat.check_form(db, now, hub, self.access.actor, self.data)
                signer = org_app_forms.signer(db, self.access)
            allowed = [item for item in items if self.access.permits("invoke", item["name"])]
        if self.data["action"] in ("resolve", "describe"):
            for item in allowed:
                if item["name"] == self.data["tool"] and item["version"] == self.data.get("version", item["version"]):
                    require(len(encode(item).encode()) <= 180000)
                    item = dict(item, present=self.access.permits("present", item["name"]))
                    org_app_forms.offer(self.access, signer, item)
                    return _schema(self.access, self.data, item)
            raise store.Conflict(CHANGED)
        rows = allowed if self.access.native else [dict(name=item["name"], title=item["title"][:200], description=item["description"][:600],
                     version=item["version"], present=self.access.permits("present", item["name"]),
                     inputSchema=item["inputSchema"])
                for item in allowed]
        query = self.data.get("query", "")
        cursor = self.data.get("cursor", 0)
        progress = {} if not cursor and not self.access.native else None
        scores = session.scores(rows, query, progress=progress)
        if query.strip() and rows:
            with session.transaction() as (db, now, hub):
                require(self._current(hub, db, now, original=allowed))
        page = app_discovery.search(rows, query, cursor, semantic=scores, inputs=self.data.get("inputs"))
        for item in page["items"]:
            org_app_forms.offer(self.access, signer, item)
        if progress:
            page.update(progress)
        return page

    def _invoke(self, session):
        data, access = self.data, self.access
        key = (access.actor, data["request_id"])
        duplicate = None
        reserved = False

        def reserve():
            nonlocal duplicate, reserved
            with session.transaction(write=True) as (db, now, hub):
                require(self._current(hub, db, now))
                if "provider_stamp" in data:
                    org_app_views.check_form(hub.target(db, now, access.actor, data), data, session)
                _install(db)
                duplicate = _duplicate(db, access, data)
                if duplicate:
                    return False
                org_app_chat.check_form(db, now, hub, access.actor, data)
                db.execute("""INSERT INTO org_app_results(
                    actor,request,checksum,app,revision,binding,tool,version,state,updated)
                    VALUES(?,?,?,?,?,?,?,?,'unconfirmed',?)""",
                    (*key, digest(data), data["app"], data["revision"], access.binding,
                     data["tool"], data["version"], now))
            reserved = True
            return True

        payload = {}
        try:
            options = {"from_view": True} if "provider_stamp" in data else {}
            payload = app_mcp.invoke(access.install.server, data["tool"], data["version"],
                                     data["arguments"], before_call=reserve, **options)
            state = "succeeded"
        except app_mcp.Rejected:
            state = "failed"
        except (PermissionError, store.Conflict):
            raise
        except Exception:
            # Loss after the durable boundary is ambiguous, even on restart.
            state = "unconfirmed" if reserved else "failed"
        if duplicate:
            with session.transaction() as (db, now, hub):
                require(self._current(hub, db, now))
                return _duplicate(db, access, data)
        if not reserved:
            # A schema rejection or connection failure issued no operation.
            require(state == "failed")
            if not reserve():
                return duplicate
        with session.transaction(write=True, settlement=True) as (db, now, hub):
            current = hub and self._current(hub, db, now)
            if not current:
                payload = {}
                if state == "succeeded":
                    state = "withheld"
            changed = db.execute("""UPDATE org_app_results SET state=?,summary=?,data=?,updated=?
                WHERE actor=? AND request=? AND binding=? AND checksum=? AND state='unconfirmed'""",
                (state, payload.get("summary", ""), encode(payload.get("data")), now,
                 *key, access.binding, digest(data)))
            require(changed.rowcount == 1)
            if current:
                return dict(item=_receipt(access, saved(db, *key)))
        raise store.Conflict(CHANGED)
