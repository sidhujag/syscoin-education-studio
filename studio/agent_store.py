"""Private SQLite state and an explicit, versioned personal transfer format."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from . import text_rules

# No raw database backups or SQL dumps. Keep the transfer list independent of
# the tables installed by deployments and optional adapters.
_FORMAT = "studio.agent/2"
_LOCAL_MODELS = ("local:extractive", "bm25:passages")


OBSERVATION_CLOCK = """CREATE TABLE IF NOT EXISTS agent_observation_clock(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), position INTEGER NOT NULL,
    generation TEXT NOT NULL DEFAULT '')"""
_TICK = """INSERT INTO agent_observation_clock(singleton,position) VALUES(1,1)
    ON CONFLICT(singleton) DO UPDATE SET position=position+1"""


def order_trigger(table, *, change="INSERT", condition="", name="ordered", before=None):
    """Retain a private local position in the writer transaction for each new record."""
    position="(SELECT position FROM agent_observation_clock)"
    if before:
        position=f"coalesce(({before}),{position})"
    return f"""CREATE TRIGGER IF NOT EXISTS {table}_{name} AFTER {change} ON {table} {condition} BEGIN
        {_TICK};
        UPDATE {table} SET position={position} WHERE rowid=NEW.rowid;
        END"""


def install_order(db, table, **options):
    """Install a source and its shared clock together, even in a minimal client store."""
    db.execute(OBSERVATION_CLOCK)
    db.execute(order_trigger(table, **options))


def observation_position(db):
    return db.execute(_TICK+" RETURNING position").fetchone()[0]


_SCHEMA = (
    OBSERVATION_CLOCK,
    "INSERT INTO agent_observation_clock VALUES(1,0,hex(randomblob(16)))",
    """CREATE TABLE person (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1), identity TEXT UNIQUE NOT NULL,
       actor TEXT NOT NULL, name TEXT NOT NULL, preferences TEXT NOT NULL,
       epoch INTEGER NOT NULL, paused INTEGER NOT NULL CHECK(paused IN (0,1)))""",
    """CREATE TABLE memories (
       id TEXT PRIMARY KEY, text TEXT NOT NULL, provenance TEXT NOT NULL, created INTEGER NOT NULL,
       position INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE goals (
       id TEXT PRIMARY KEY, objective TEXT NOT NULL, brief TEXT NOT NULL, memories TEXT NOT NULL,
       context TEXT NOT NULL CHECK(context IN ('minimal','private') AND (context='private' OR memories='[]')),
       tool TEXT NOT NULL, arguments TEXT NOT NULL, step INTEGER NOT NULL, phase TEXT NOT NULL,
       state TEXT NOT NULL, reason TEXT NOT NULL, result TEXT NOT NULL, created INTEGER NOT NULL,
       lease TEXT NOT NULL DEFAULT '', deadline INTEGER NOT NULL DEFAULT 0)""",
    """CREATE INDEX agent_assignment_leases ON goals(deadline,id)
       WHERE state IN ('loop_ready','unknown') AND lease!=''""",
    """CREATE TABLE checkpoints (
       goal TEXT REFERENCES goals(id), step INTEGER, phase TEXT NOT NULL, value TEXT NOT NULL,
       receipt TEXT NOT NULL, recorded INTEGER NOT NULL, position INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(goal,step))""",
    """CREATE TABLE selected (
       operation TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL,
       digest TEXT NOT NULL, workspace TEXT NOT NULL, revision INTEGER NOT NULL,
       state TEXT NOT NULL, reason TEXT NOT NULL, created INTEGER NOT NULL)""",
    # A point lookup must not scan the sharing history for every private source.
    """CREATE INDEX selected_withdrawals ON selected(kind,ref)
       WHERE state IN ('withdrawing','withdrawn')""",
    """CREATE TABLE originated (goal TEXT PRIMARY KEY REFERENCES goals(id))""",
    order_trigger("checkpoints"), order_trigger("memories"),
    order_trigger("memories",change="UPDATE OF text",condition="WHEN OLD.text!=NEW.text",name="revised"),
)
_COLUMNS = {
    "person": "identity,actor,name,preferences,epoch,paused",
    "memories": "id,text,provenance,created",
    "goals": "id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created",
    "checkpoints": "goal,step,phase,value,receipt,recorded",
    "selected": "operation,kind,ref,digest,workspace,revision,state,reason,created",
}
_MAX_TRANSFER = 64 * 1024 * 1024


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return sha256(encode(data).encode()).hexdigest()


def preference_profile(raw, **changes):
    profile = json.loads(raw)
    if changes:
        profile.update(changes)
    # Previous SDK setters accepted the numerically equal 3.0 and 6.0.
    # Normalize those exact values on read as well as the next explicit edit.
    if isinstance(profile, dict) and type(profile.get("recall")) is float and profile["recall"] in (3, 6):
        profile["recall"] = int(profile["recall"])
    return profile


def text(value, maximum, *, empty=False):
    if (not isinstance(value, str) or len(value.encode()) > maximum
            or not empty and not value.strip() or text_rules.CONTROLS.search(value)
            or text_rules.SECRET.search(value) or text_rules.INLINE_SECRET.search(value)):
        raise ValueError("Use plain text within the size limit. Keep credentials out of agent data.")
    return value


def task_title(objective):
    """Display the task as one line. Keep the recorded objective and evidence intact."""
    return " ".join(objective.split())


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,99}", value):
        raise ValueError("Use a short, stable agent or operation ID.")
    return text(value, 100)


def has_table(db, name):
    """Check an optional feature's own table without scanning the schema."""
    return db.execute("SELECT 1 FROM pragma_table_info(?, 'main') LIMIT 1", (name,)).fetchone() is not None


def placement(db):
    """Read the local seat identity without loading a signer or a transport."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_link'").fetchone():
        return db.execute("SELECT origin,workspace,reference,member,state FROM arrival_link WHERE singleton=1").fetchone()


def reserve_goal(db, goal):
    """Keep coordinator-owned work out of ordinary polling at every checkpoint."""
    db.execute("""CREATE TABLE IF NOT EXISTS reserved_goals(
        goal TEXT PRIMARY KEY REFERENCES goals(id))""")
    db.execute("INSERT INTO reserved_goals VALUES(?)", (identifier(goal),))


def _reservations(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reserved_goals'").fetchone()


def restrict_inference(db, goal):
    """Keep every future model step of this goal on the built-in CPU routes."""
    db.execute("""CREATE TABLE IF NOT EXISTS local_goals(
        goal TEXT PRIMARY KEY REFERENCES goals(id))""")
    db.execute("INSERT OR IGNORE INTO local_goals VALUES(?)", (identifier(goal),))


def local_only(db, goal):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_goals'").fetchone()
                and db.execute("SELECT 1 FROM local_goals WHERE goal=?", (goal,)).fetchone())


def local_goals(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_goals'").fetchone():
        return [r[0] for r in db.execute("SELECT goal FROM local_goals ORDER BY rowid")]
    return []


def fresh(db, row):
    """An initial source reference is input, not a worker turn."""
    return not row["step"] or bool(row["step"] == 1 and db.execute(
        "SELECT 1 FROM checkpoints WHERE goal=? AND step=0 AND phase='input'", (row["id"],)).fetchone())


def _queue_states():
    from . import agent_iterative
    return ("ready", "routing", agent_iterative.READY, "decision_retry", "deciding")


def _queue_predicate(states=None):
    # SQLite can also use an OR term of this partial index for the parallel
    # worker's state='ready' scan. Terminal history takes no index space.
    return " OR ".join(f"state={state!r}" for state in (_queue_states() if states is None else states))


def install_attention_indexes(db):
    # Only a pinned, still-unclosed attention offer can carry an unresolved
    # exposure. Retired ordinary and completed attention history is not polled.
    db.execute("""CREATE INDEX IF NOT EXISTS agent_attention_offer ON agent_goal_loops(goal)
        WHERE json_extract(config,'$.local_attention')=1 AND offer!=''""")
    # A later pending page must not revisit settled unrelated loop history.
    db.execute("""CREATE INDEX IF NOT EXISTS agent_attention_page ON agent_goal_loops(
        json_extract(config,'$.attention_page'),json_extract(config,'$.standing'),
        json_extract(config,'$.attention_scope')) WHERE json_extract(config,'$.local_attention')=1
          AND json_extract(config,'$.attention_page') IS NOT NULL""")


def _create_queue(db):
    # Exact private history and work receipts check withdrawals by source,
    # independent of the operation or workspace that selected that source.
    db.execute("CREATE INDEX agent_selected_ref ON selected(ref,kind,state)")
    # SQLite appends the rowid, breaking ties between same-second completions.
    db.execute("CREATE INDEX agent_checkpoint_time ON checkpoints(recorded)")
    states = _queue_states()
    db.execute(f"""CREATE INDEX agent_goal_queue ON goals(state)
        WHERE {_queue_predicate(states)}""")
    # Track skipped work locally, including after a restart.
    db.execute("CREATE TABLE agent_goal_turn(decision_only INTEGER PRIMARY KEY CHECK(decision_only IN (0,1)))")
    # Each index holds FIFO work under zero and deferred work under its
    # not-before time. SQLite breaks equal keys by arrival (rowid).
    for index, eligible in (("agent_goal_fifo", states), ("agent_goal_fifo_normal", states[:3])):
        db.execute(f"""CREATE INDEX {index} ON goals(({_WAKE}))
            WHERE {_queue_predicate(eligible)}""")


_WAKE = "CASE WHEN lease='' THEN deadline ELSE 0 END"


def _unreserved(db):
    return "AND NOT EXISTS (SELECT 1 FROM reserved_goals WHERE goal=goals.id)" if _reservations(db) else ""


def next_goal(db, now, *, decide=False, advance=False):
    """Choose unrelated runnable work even if a reserved goal was queued earlier."""
    states = _queue_states()
    index = "agent_goal_fifo" if decide else "agent_goal_fifo_normal"
    if not decide:
        states = states[:3]
    free = _unreserved(db)
    predicate = _queue_predicate(states)
    # Only unleased deadlines are not-before times. An expiring work lease
    # stays on the ordinary recovery path. Read-only parallel discovery must
    # defer to the single worker whenever the two queues need arbitration.
    due = db.execute(f"""SELECT * FROM goals INDEXED BY {index}
        WHERE ({predicate}) AND ({_WAKE})>0 AND ({_WAKE})<=? {free}
        ORDER BY ({_WAKE}),rowid LIMIT 1""", (now,)).fetchone()
    if due and not advance:
        return due
    ordinary = db.execute(f"""SELECT * FROM goals INDEXED BY {index}
        WHERE ({predicate}) AND ({_WAKE})=0 AND deadline<=? {free}
        ORDER BY rowid LIMIT 1""", (now,)).fetchone()
    if advance and ordinary:
        # A normal poll cannot repay a turn owed to decision-only work.
        # Count a shared FIFO head the same way on both poll paths.
        key = (ordinary["state"] not in states[:3],)
        if db.execute("DELETE FROM agent_goal_turn WHERE decision_only=?", key).rowcount:
            return ordinary
        if due:
            db.execute("INSERT INTO agent_goal_turn VALUES(?)", key)
    return due or ordinary


def _check(data):
    try:
        if isinstance(data, dict):
            for key, value in data.items():
                if key.casefold() in ("api_key", "key_env", "access_token", "password", "authorization"):
                    raise ValueError("Credentials do not belong in an agent archive.")
                _check(value)
        elif isinstance(data, list):
            for value in data:
                _check(value)
        elif isinstance(data, str):
            text(data, _MAX_TRANSFER, empty=True)
    except RecursionError:
        raise ValueError("JSON value is nested too deeply.") from None


def capacity(db):
    """Read the private store's logical SQLite capacity, not host free disk."""
    page=db.execute("PRAGMA page_size").fetchone()[0]
    allocated=db.execute("PRAGMA page_count").fetchone()[0]*page
    reusable=db.execute("PRAGMA freelist_count").fetchone()[0]*page
    limit=db.execute("PRAGMA max_page_count").fetchone()[0]*page
    return dict(allocated_bytes=allocated,reusable_bytes=reusable,
                used_bytes=allocated-reusable,limit_bytes=limit,
                available_bytes=max(0,limit-allocated+reusable))


class StoreError(RuntimeError):
    """A local slot or credential could not be verified."""


class Slot:
    """One worker file in the operator's private directory.

    SQLite reads memory directly. Only managed credentials need the operator
    secret. Its separate workspace tag lets peers recognize one operator
    without exposing a host name or linking the operator across workspaces.
    """

    def __init__(self, directory, name, key):
        import hmac
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.hashes import SHA256
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        self.name = identifier(name)
        if type(key) is not bytes or len(key) != 32:
            raise ValueError("Choose a 32-byte operator key.")
        domain = b"syscoin-studio/personal-state/v1"
        slot = sha256(domain + b"/slot/" + name.encode("ascii")).digest()
        # Avoid case folding and punctuation collisions on the host filesystem.
        self.file = Path(directory).resolve() / (slot.hex() + ".sqlite3")
        self._binding = hmac.digest(key, domain + b"/binding/" + slot, "sha256")
        self._cipher = AESGCM(HKDF(algorithm=SHA256(), length=32, salt=slot,
                                  info=domain + b"/credentials").derive(key))
        self._peer_secret = HKDF(algorithm=SHA256(), length=32, salt=None,
                                 info=domain + b"/peer-group").derive(key)

    def peer_operator(self, workspace):
        import hmac
        return hmac.digest(self._peer_secret, workspace.encode("ascii"), "sha256").hex()

    def transaction(self, write=False, create=False, *, nowait=False):
        if create:
            if not write:
                raise ValueError("Creating an agent requires a write transaction.")
            return _create_store(self)
        return database(self, write=write, nowait=nowait)


class _Connection(sqlite3.Connection):
    slot = None


def seal(db, purpose, value):
    """Protect a managed credential. A standalone file has no operator key."""
    slot = getattr(db, "slot", None)
    if slot is None:
        return value
    nonce = os.urandom(12)
    return nonce + slot._cipher.encrypt(nonce, value, purpose.encode())


def unseal(db, purpose, value):
    slot = getattr(db, "slot", None)
    if slot is None:
        return value
    from cryptography.exceptions import InvalidTag
    try:
        return slot._cipher.decrypt(value[:12], value[12:], purpose.encode())
    except (InvalidTag, ValueError, TypeError):
        raise StoreError("Check the operator key and the selected credential.") from None


def location(path):
    if isinstance(path, Slot):
        return path
    if not isinstance(path, (str, os.PathLike)):
        raise ValueError("Choose an agent file or a personal slot.")
    return Path(path).resolve()


@contextmanager
def _open(file, slot, *, write, create=False, detached=False, nowait=False):
    import hmac
    # mode=rw prevents a typo from silently creating an empty identity.
    uri = file.as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0 if nowait else 15,
                                 factory=_Connection)) as db, db:
        db.row_factory = sqlite3.Row
        db.slot = slot
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        if slot:
            db.execute("PRAGMA temp_store=MEMORY")
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            if not write:
                db.execute("PRAGMA query_only=ON")
        if not detached:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if slot and create:
            db.execute("CREATE TABLE slot_binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1), tag BLOB NOT NULL)")
            db.execute("INSERT INTO slot_binding VALUES(1,?)", (slot._binding,))
        elif slot:
            row = db.execute("SELECT tag FROM slot_binding WHERE singleton=1").fetchone()
            if not row or not isinstance(row[0], bytes) or not hmac.compare_digest(row[0], slot._binding):
                raise StoreError("Check the selected agent and operator key.")
        elif not create and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slot_binding'").fetchone():
            raise StoreError("Open this managed agent with its operator slot.")
        yield db


@contextmanager
def database(path, *, write=False, detached=False, nowait=False):
    path = location(path)
    slot = path if isinstance(path, Slot) else None
    if slot and detached:
        # Inference opens short transactions either side of the network call.
        yield slot
        return
    file = slot.file if slot else path
    if slot:
        if file.is_symlink():
            raise StoreError("Choose the original agent file.")
        if not file.exists():
            raise FileNotFoundError("The personal agent has not been created.")
    try:
        with _open(file, slot, write=write, detached=detached, nowait=nowait) as db:
            yield db
    except sqlite3.DatabaseError as error:
        # A damaged file belongs to one agent. Other workers can still run.
        code = getattr(error, "sqlite_errorcode", 0) & 0xff
        if slot and code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise StoreError("Check the agent file and restore a verified backup if needed.") from error
        raise


@contextmanager
def _create_store(path):
    """Publish a complete first transaction once, including on concurrent enrollment."""
    import tempfile
    path = location(path)
    slot = path if isinstance(path, Slot) else None
    file = slot.file if slot else path
    if file.exists():
        raise FileExistsError("This agent already exists.")
    fd, name = tempfile.mkstemp(dir=file.parent, prefix=".agent-", suffix=".new")
    os.close(fd)
    temporary = Path(name)
    try:
        with _open(temporary, slot, write=True, create=True) as db:
            yield db
        os.link(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)
    # SQLite committed the contents. Persist the final name before reporting success.
    if hasattr(os, "O_DIRECTORY"):
        try:
            directory = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as exc:
            raise StoreError("Agent file created but directory sync failed. "
                             "Check the disk. Reopen the existing agent.") from exc


@contextmanager
def _new(path):
    from . import agent_activity, agent_inference, agent_tools, client_expenses
    with _create_store(path) as db:
        for sql in _SCHEMA:
            db.execute(sql)
        _create_queue(db)
        client_expenses.install(db)
        agent_inference.install(db)
        agent_activity.install(db)
        agent_tools.install(db)
        yield db
        actor = db.execute("SELECT actor FROM person").fetchone()[0]
        for route in _LOCAL_MODELS:
            agent_inference.grant(db, actor, route=route, payer="self")


def create(path, name, actor):
    identity = uuid4().hex
    with _new(path) as db:
        db.execute("INSERT INTO person VALUES(1,?,?,?,?,0,0)",
                   (identity, identifier(actor or identity), text(name, 200), encode({})))


def _expenses(db, actor):
    # Personal activities only. Invoice metadata, owner reports and team
    # outcome evidence never follow the person.
    return [dict(r) for r in db.execute("""SELECT u.usage_ref,u.objective,u.kind,u.actor,u.charge_ref,
        u.started,u.state,u.inputs,u.outputs,r.cost_micros FROM org_cost_usage u
        LEFT JOIN org_cost_receipts r ON r.charge_ref=u.charge_ref WHERE u.actor=?""", (actor,))]


def export(db, path, *, include_outgoing=False):
    """Read all modules under one snapshot. Never overwrite an older checkpoint."""
    from . import agent_inference, agent_tools
    data = {}
    for table, fields in _COLUMNS.items():
        # In-place edits keep their rowid. Restore assigns positions in archive order.
        order = "position" if table == "memories" else "rowid"
        data[table] = [list(r) for r in db.execute(f"SELECT {fields} FROM {table} ORDER BY {order}")]
    actor = data["person"][0][1]
    data.update(format=_FORMAT,
                inference=agent_inference.export_state(db, actor),
                tools=agent_tools.export_state(db, actor), expenses=_expenses(db, actor))
    from . import agent_discovery, agent_relay
    if exact := agent_discovery.snapshot(db):
        data["exact_goals"] = exact
    if local := local_goals(db):
        data["local_goals"] = local
    if _reservations(db):
        # This flag can prevent automatic execution. It carries no access or
        # scheduling authority, check material or coordinator operation IDs.
        data["reserved_goals"] = [r[0] for r in db.execute("SELECT goal FROM reserved_goals ORDER BY rowid")]
    if records := agent_relay.snapshot(db, include_outgoing):
        data["relay"] = records
    _check(data)
    checksum = digest(data)
    raw = encode(dict(data=data, sha256=checksum)).encode()
    if len(raw) > _MAX_TRANSFER:
        raise ValueError("Agent archive exceeds 64 MiB.")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        Path(path).unlink(missing_ok=True)
        raise
    return {"archive": str(path), "sha256": checksum}


def restore(path, archive):
    from . import agent_inference, agent_tools, client_expenses, agent_iterative
    with open(archive, "rb") as handle:
        raw = handle.read(_MAX_TRANSFER + 1)
    if len(raw) > _MAX_TRANSFER:
        raise ValueError("Agent archive exceeds 64 MiB.")
    record = json.loads(raw)
    data = record["data"]
    if (record["sha256"] != digest(data) or data["format"] != _FORMAT
            or set(data) - {"relay", "exact_goals", "reserved_goals", "local_goals"}
                != set(_COLUMNS) | {"format", "tools", "inference", "expenses"}
            or len(data["person"]) != 1):
        raise ValueError("Unsupported or damaged agent archive.")
    _check(data)
    with _new(path) as db:
        for table, fields in _COLUMNS.items():
            marks = ",".join("?" for _ in fields.split(","))
            db.executemany(f"INSERT INTO {table}({fields}) VALUES({marks})", data[table])
        if agent_iterative.has_history(db):
            # A transfer carries history but no allowance to resume the loop.
            agent_iterative.install(db)
            db.execute("""UPDATE goals SET state='held',reason=?
                WHERE phase IN (?,?) AND state=?""",
                ("The original device's loop authorization is unavailable.",
                 *agent_iterative.PHASES, agent_iterative.READY))
        from . import agent_discovery, agent_relay
        agent_discovery.restore(db, data.get("exact_goals", []))
        for name, apply in (("reserved_goals", reserve_goal), ("local_goals", restrict_inference)):
            goals = data.get(name, [])
            if not isinstance(goals, list) or len(set(map(identifier, goals))) != len(goals):
                raise ValueError("Expected distinct personal goals.")
            for goal in goals:
                if not db.execute("SELECT 1 FROM goals WHERE id=?", (goal,)).fetchone():
                    raise ValueError("A restriction must name an existing personal goal.")
                apply(db, goal)
        agent_relay.restore(db, data.get("relay", []))
        actor = identifier(data["person"][0][1])
        # Leases are process-local. Request IDs and pending operations are not.
        db.execute("UPDATE person SET epoch=epoch+1")
        agent_inference.restore_state(db, actor, data["inference"])
        agent_tools.restore_state(db, actor, data["tools"])
        for expense in data["expenses"]:
            if expense["actor"] != actor:
                raise ValueError("The receipt belongs to another agent.")
            client_expenses.record(db, expense.pop("started"), **expense)
