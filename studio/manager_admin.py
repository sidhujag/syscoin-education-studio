"""Typed owner-authorized Studio operations with replay-safe local receipts."""

from contextlib import closing
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from urllib.parse import quote

from . import attention, capabilities as learning_notes, editorial, learning, personas, source_registry, triage
from .community import INLINE_SECRET, REPOS


DDL = """CREATE TABLE IF NOT EXISTS manager_admin_receipts (
 request_id TEXT PRIMARY KEY, action TEXT NOT NULL, fingerprint TEXT NOT NULL,
 created_at INTEGER NOT NULL, receipt TEXT);"""
REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
DESK_ID = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _text(limit, minimum=1):
    return {"type": "string", "minLength": minimum, "maxLength": limit}


def _integer(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _enum(choices):
    return {"type": "string", "enum": list(choices)}


def _operation(action, display_title, description, required=(), *, mutates=True, **properties):
    return {"action": action, "title": display_title, "description": description, "mutates": mutates,
            "arguments": {"type": "object", "properties": properties,
                          "required": list(required), "additionalProperties": False}}


_DESK = _text(100)
_MODE = _enum(("openai", "demo"))
_HOURS = _integer(1, 168)
_ENABLED = {"type": "boolean"}
_SOURCES = {"type": "array", "items": _text(100), "maxItems": 8, "uniqueItems": True}

_OPERATIONS = {
    spec["action"]: spec for spec in (
        _operation("configure_desk", "Change desk settings", "Pause, enable, reschedule, or update an existing desk's remit.",
                   ("desk_id",), desk_id=_DESK, enabled=_ENABLED, hours=_HOURS, mode=_MODE, voice=_text(1000),
                   beat=_text(1000), next_check_in_hours=_integer(0, 168)),
        _operation("add_desk_note", "Add a notebook entry", "Save a note in one desk's selected mode.",
                   ("desk_id", "body"), desk_id=_DESK, body=_text(1500), mode=_MODE),
        _operation("set_desk_interest", "Set a desk interest", "Choose what a desk should follow in its selected mode.",
                   ("desk_id", "interest"), desk_id=_DESK, interest=_text(240, 0), mode=_MODE),
        _operation("form_desk", "Form a persistent AI desk", "Commission a distinct ongoing Syscoin mandate with cited sources.",
                   ("name", "beat", "voice", "hours", "source_ids", "syscoin_value"),
                   name=_text(48), beat=_text(300), voice=_text(240), hours=_HOURS,
                   source_ids={**_SOURCES, "minItems": 1}, syscoin_value=_text(360),
                   repo=_enum(("", *REPOS)), mode=_MODE, sponsor_desk_id=_DESK),
        _operation("add_learning_note", "Save learning feedback", "Save editorial feedback or a reader question for later campaigns.",
                   ("body",), body=_text(1800, 5), topic=_text(350), run_id=_text(32, 32)),
        _operation("configure_learning", "Change the learning schedule", "Pause, enable or adjust follow-up campaign scheduling.",
                   enabled=_ENABLED, hours=_HOURS, mode=_MODE),
        _operation("add_owner_item", "Add an owner inbox item", "Add a new unread item for the owner's judgment.",
                   ("title", "body"), title=_text(360), body=_text(4500), source_ids=_SOURCES,
                   category=_enum(c for c in attention.CATEGORIES if c != "routine"), run_id=_text(32, 32)),
        _operation("owner_status", "Read Studio status", "Read aggregate desk, learning and owner inbox status.", mutates=False),
        _operation("save_research_source", "Save a research source", "Add or update a cited reference for future research.",
                   ("source_id", "title", "url", "status", "summary", "excerpt"), source_id=_text(100), title=_text(240),
                   url=_text(650), status=_text(120), summary=_text(1200), excerpt=_text(16000)),
    )
}


def init(path):
    with closing(learning_notes.connect(path)) as db, db:
        db.execute(DDL)


def capabilities():
    return deepcopy(list(_OPERATIONS.values()))


def _validate_value(name, value, field):
    kind = field["type"]
    if kind == "string" and isinstance(value, str):
        value = value.strip()
        if (field.get("minLength", 0) <= len(value) <= field.get("maxLength", 16_000)
                and ("enum" not in field or value in field["enum"])
                and not (CONTROL.search(value) or triage.SECRET.search(value) or INLINE_SECRET.search(value))):
            return value
    elif kind == "boolean" and type(value) is bool:
        return value
    elif kind == "integer" and type(value) is int and field["minimum"] <= value <= field["maximum"]:
        return value
    elif kind == "array" and isinstance(value, list) and field.get("minItems", 0) <= len(value) <= field["maxItems"]:
        values = [_validate_value(name, item, field["items"]) for item in value]
        if len(set(values)) == len(values):
            return values
    raise ValueError(f"Invalid or sensitive value for {name}.")


def _validate(action, arguments, request_id):
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id) or triage.SECRET.search(request_id):
        raise ValueError("Invalid administrative request ID.")
    if not isinstance(action, str) or action not in _OPERATIONS:
        raise ValueError("Unknown administrative action.")
    schema = _OPERATIONS[action]["arguments"]
    properties = schema["properties"]
    if not isinstance(arguments, dict) or not set(schema["required"]) <= arguments.keys() or not arguments.keys() <= properties.keys():
        raise ValueError("The arguments do not match the administrative action.")
    result = {name: _validate_value(name, value, properties[name]) for name, value in arguments.items()}
    if any(not DESK_ID.fullmatch(result[name]) for name in ("desk_id", "sponsor_desk_id") if name in result):
        raise ValueError("Invalid desk identifier.")
    if "run_id" in result and not triage.RUN_ID.fullmatch(result["run_id"]):
        raise ValueError("Invalid research run identifier.")
    if action in ("configure_desk", "form_desk"):
        from .manager_dispatch import desk_identity
        for field in ("name", "voice", "beat"):
            if field in result:
                desk_identity(field, result[field])
    return result


def _links(label, href):
    return [{"label": label, "href": href}]


def _desk_link(ident):
    return _links("Open desk", "/personas/?desk=" + quote(ident, safe=""))


def _configure_desk(swarm, db, args, now):
    if len(args) == 1:
        raise ValueError("Choose a desk setting to change.")
    ident = args["desk_id"]
    current = personas._profile(db, ident)
    fields = {key: args.get(key, current[key]) for key in ("enabled", "hours", "mode", "voice", "beat")}
    if "voice" in args and personas.IDENTITY_CLAIM.search(args["voice"]):
        raise ValueError("Describe the desk's own editorial voice without impersonation.")
    next_due = current["next_due"]
    if "next_check_in_hours" in args:
        next_due = now + 3600 * args["next_check_in_hours"]
    elif fields["mode"] != current["mode"] or fields["hours"] != current["hours"] or (fields["enabled"] and not current["enabled"]):
        next_due = now + 3600 * fields["hours"]
    personas._configure_desk(db, ident, fields, next_due)
    return {"summary": "Saved desk settings.", "links": _desk_link(ident), "desk_id": ident, "next_due": next_due,
            **{key: fields[key] for key in ("enabled", "hours", "mode")}}


def _add_desk_note(swarm, db, args, now):
    ident = args["desk_id"]
    note_id, mode = personas._store_note(db, ident, args["body"], args.get("mode"), now)
    return {"summary": "Saved a desk notebook entry.", "links": _desk_link(ident), "desk_id": ident, "note_id": note_id, "mode": mode}


def _set_desk_interest(swarm, db, args, now):
    ident = args["desk_id"]
    mode = personas._set_interest(db, ident, args["interest"], args.get("mode"))
    return {"summary": "Saved the desk's interest.", "links": _desk_link(ident), "desk_id": ident, "mode": mode}


def _sources(swarm, db, ids):
    if not ids:
        return []
    library = source_registry.library(db, swarm.catalog)
    if any(ident not in library for ident in ids):
        raise ValueError("Choose references from the Studio source catalog.")
    return [{k: library[ident][k] for k in ("id", "title", "url", "status")} for ident in ids]


def _form_desk(swarm, db, args, now):
    proposal = {key: args[key] for key in ("name", "voice", "beat", "hours")}
    proposal["repo"] = args.get("repo", "")
    references = _sources(swarm, db, args["source_ids"])
    ident, decision_id = personas._form_owner_desk(db, proposal, args.get("mode", "openai"), args.get("sponsor_desk_id"),
                                                   args["syscoin_value"], references, now)
    return {"summary": "Formed a persistent AI desk.", "links": _desk_link(ident), "desk_id": ident, "decision_id": decision_id}


def _add_learning_note(swarm, db, args, now):
    run_id = args.get("run_id")
    if run_id and run_id in editorial._held_ids(swarm.db_path, db):
        raise ValueError("A privately held campaign cannot feed the learning library.")
    ident = learning_notes._store_note(db, "operator", args.get("topic"), args["body"], run_id)
    return {"summary": "Saved a learning note.", "links": _links("Open Learning", "/learning/"), "note_id": ident}


def _configure_learning(swarm, db, args, now):
    if not args:
        raise ValueError("Choose a learning setting to change.")
    row = db.execute("SELECT enabled,hours,mode FROM learning_schedule WHERE id=1").fetchone()
    fields = {"enabled": args.get("enabled", bool(row["enabled"])), "hours": args.get("hours", row["hours"]),
              "mode": args.get("mode", row["mode"])}
    learning._configure(db, **fields)
    return {"summary": "Saved the learning schedule.", "links": _links("Open Learning", "/learning/"), **fields}


def _inbox_counts(path):
    private = triage._file(Path(path))
    try:
        info = private.lstat()
    except FileNotFoundError:
        return {"open": 0, "unread": 0}
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The owner inbox database must be a local owner-only file.")
    with closing(sqlite3.connect(private.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_attention'").fetchone():
            return {"open": 0, "unread": 0}
        opened, unread = db.execute("""SELECT COUNT(CASE WHEN status IN ('open','acknowledged') THEN 1 END),
                                       COALESCE(SUM(unread),0) FROM owner_attention""").fetchone()
        return {"open": opened, "unread": unread}


def _owner_status(swarm, db, args, now):
    desks, enabled = db.execute("SELECT COUNT(*),COALESCE(SUM(enabled),0) FROM personas").fetchone()
    schedule = db.execute("SELECT enabled,hours,mode,last_launch FROM learning_schedule WHERE id=1").fetchone()
    overview = {"inbox": _inbox_counts(swarm.db_path), "desks": {"total": desks, "enabled": enabled},
                "learning": {**dict(schedule), "enabled": bool(schedule["enabled"])}}
    return {"summary": "Read the current Studio status.", "links": _links("Open Owner Inbox", "/attention/"), "overview": overview}


def _save_research_source(swarm, db, args, now):
    ident = source_registry.save(db, **args)
    return {"summary": "Saved a research reference for future work.", "links": _links("Open Sources", "/#sources"), "source_id": ident}


_MAIN_ACTIONS = {
    "configure_desk": _configure_desk, "add_desk_note": _add_desk_note, "set_desk_interest": _set_desk_interest,
    "form_desk": _form_desk, "add_learning_note": _add_learning_note, "configure_learning": _configure_learning,
    "owner_status": _owner_status, "save_research_source": _save_research_source,
}


def _packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _prior(db, action, request_id, fingerprint):
    row = db.execute("SELECT * FROM manager_admin_receipts WHERE request_id=?", (request_id,)).fetchone()
    if row and (row["action"] != action or row["fingerprint"] != fingerprint):
        raise ValueError("This administrative request ID belongs to a different command.")
    return row


def _receipt(action, request_id, now, outcome):
    return {"action": action, "request_id": request_id, "status": "done", "created_at": now, **outcome}


def _add_inbox_item(swarm, action, args, request_id, fingerprint, now):
    path = swarm.db_path
    with closing(learning_notes.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = _prior(db, action, request_id, fingerprint)
        if row and row["receipt"]:
            return json.loads(row["receipt"])
        sources = _sources(swarm, db, args.get("source_ids", []))
        run_id = args.get("run_id")
        mode = "openai"
        if run_id:
            run = db.execute("SELECT mode FROM runs WHERE id=?", (run_id,)).fetchone()
            if not run:
                raise ValueError("Unknown research run.")
            mode = run["mode"]
        if row:
            now = row["created_at"]
        else:
            db.execute("INSERT INTO manager_admin_receipts VALUES(?,?,?,?,NULL)", (request_id, action, fingerprint, now))
    event_key = "manager-admin:" + hashlib.sha256(request_id.encode()).hexdigest()
    item_id = attention.enqueue(path, event_key=event_key, title=args["title"], body=args["body"], origin="operator",
                                speaker="Owner manager · AI", speaker_role="agent", category=args.get("category"),
                                source_ids=[source["id"] for source in sources],
                                refs=[source["url"] for source in sources if attention._url(source["url"])],
                                run_id=run_id, mode=mode, require_owner=True)
    result = _receipt(action, request_id, now, {"summary": "Added an unread Owner Inbox item.",
                      "links": _links("Open Owner Inbox", "/attention/"), "item_id": item_id})
    with closing(learning_notes.connect(path)) as db, db:
        db.execute("UPDATE manager_admin_receipts SET receipt=? WHERE request_id=? AND receipt IS NULL", (_packed(result), request_id))
    return result


def execute(swarm, action, arguments, request_id):
    """Apply a typed command authorized by the owner-facing manager."""
    args = _validate(action, arguments, request_id)
    fingerprint = hashlib.sha256(_packed(args).encode()).hexdigest()
    now = int(time.time())
    if action == "add_owner_item":
        return _add_inbox_item(swarm, action, args, request_id, fingerprint, now)
    with closing(learning_notes.connect(swarm.db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = _prior(db, action, request_id, fingerprint)
        if row:
            return json.loads(row["receipt"])
        result = _receipt(action, request_id, now, _MAIN_ACTIONS[action](swarm, db, args, now))
        db.execute("INSERT INTO manager_admin_receipts VALUES(?,?,?,?,?)",
                   (request_id, action, fingerprint, now, _packed(result)))
        return result


def history(path):
    with closing(learning_notes.connect(path)) as db:
        rows = db.execute("SELECT * FROM manager_admin_receipts ORDER BY created_at DESC,rowid DESC LIMIT 48")
        return [json.loads(row["receipt"]) if row["receipt"] else {
            "action": row["action"], "request_id": row["request_id"], "status": "pending", "created_at": row["created_at"],
            "summary": "Waiting for the inbox command to finish recording.", "links": [],
        } for row in rows]
