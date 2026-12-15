"""Private reminders for future turns. The runtime owns the transaction and all wakeups."""
from . import org_store as store


LIMIT = 12
YEAR_MINUTES = 365 * 24 * 60
STOPPED = 253402300799
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_agenda (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 member_id TEXT NOT NULL REFERENCES org_members(id),
 title TEXT NOT NULL, due_at INTEGER NOT NULL, repeat_minutes INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_agenda_due ON org_agenda(member_id,due_at,id);
"""
INSTRUCTIONS = """Only you and the owner see your private agenda of up to 12 reminders. They bring
something to your attention on a future turn. You decide what to do then. Due times are Unix seconds.
For revisit_minutes use a number (10..10080) to request another turn while keeping all reminders,
or {action,id,title,minutes,repeat_minutes}. Use new with id 0 and a title up to 200 characters, or move
an existing id (blank title keeps it). Set minutes from now, 10..525600. Set repeat_minutes to 0 for
one time or an interval in that range. Use complete for one occurrence or clear to cancel the reminder.
Give its id and use empty text and zeros for unused fields."""


def schema():
    fields = {"action": {"type": "string", "enum": ["new", "move", "clear", "complete"]},
              "id": {"type": "integer"}, "title": {"type": "string"},
              "minutes": {"type": "integer"}, "repeat_minutes": {"type": "integer"}}
    return {"anyOf": [{"type": "integer"}, {"type": "object", "properties": fields,
                      "required": list(fields), "additionalProperties": False}]}


def describe(db, member_id, now):
    """Read only the member's outstanding commitments, oldest first."""
    rows = db.execute("""SELECT id,title,due_at,repeat_minutes FROM org_agenda
                         WHERE member_id=? ORDER BY due_at,id""", (member_id,))
    return [{"id": key, "title": title, "due_at": due, "repeat_minutes": interval, "due": due <= now}
            for key, title, due, interval in rows]


def _edit(db, actor, reader, now, value, observed):
    if not isinstance(value, dict) or set(value) != {"action", "id", "title", "minutes", "repeat_minutes"}:
        raise ValueError("Use one complete agenda change.")
    action = value["action"]
    key = store.integer(value["id"], 0, 2**63 - 1, "reminder ID")
    minutes = store.integer(value["minutes"], 0, YEAR_MINUTES, "reminder delay")
    repeat = store.integer(value["repeat_minutes"], 0, YEAR_MINUTES, "repeat interval")
    title = " ".join(store.clean(value["title"], 200, "reminder", optional=action != "new").split())
    if reader and title:
        from .org_readers import _neutral
        if not _neutral(title):
            raise ValueError("Use a neutral personal reminder.")
    if action in ("new", "move") and (minutes < 10 or 0 < repeat < 10):
        raise ValueError("Allow at least ten minutes between visits.")
    if action == "new":
        if key or db.execute("SELECT count(*) FROM org_agenda WHERE member_id=?", (actor,)).fetchone()[0] >= LIMIT:
            raise ValueError("Use ID zero and keep at most twelve pending reminders.")
        db.execute("INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes) VALUES(?,?,?,?)",
                   (actor, title, now + minutes * 60, repeat))
        return
    row = db.execute("SELECT title,due_at,repeat_minutes FROM org_agenda WHERE member_id=? AND id=?",
                     (actor, key)).fetchone()
    if not row:
        raise ValueError("Choose a current reminder on your own agenda.")
    if observed is not None and not any(item["id"] == key and item["due_at"] == row[1] for item in observed):
        raise ValueError("That occurrence has already changed. Check the current agenda.")
    if action == "move":
        db.execute("""UPDATE org_agenda SET title=?,due_at=?,repeat_minutes=? WHERE member_id=? AND id=?""",
                   (title or row[0], now + minutes * 60, repeat, actor, key))
    elif action == "complete" and row[2]:
        # Keep the original cadence, advancing past missed occurrences in one step.
        due, period = row[1], row[2] * 60
        steps = max(1, (now - due) // period + 1)
        due += steps * period
        if due - now < min(600, period // 2):
            # Avoid a second charge seconds later, even after a short pause.
            # Leave room for ordinary turn latency on ten-minute schedules.
            due += period
        db.execute("UPDATE org_agenda SET due_at=? WHERE member_id=? AND id=?", (due, actor, key))
    elif action in ("clear", "complete"):
        db.execute("DELETE FROM org_agenda WHERE member_id=? AND id=?", (actor, key))
    else:
        raise ValueError("Choose an agenda action.")


def apply(db, who, now, value, *, passed=False, observed=None):
    """Return the next candidate Unix wake time. observed is the agenda shown at turn start."""
    member = store.member(db, who["id"])
    actor, now = member["id"], int(now)
    reader = member["sector"] == "community" and member["rank"] == "staff"
    if passed:
        if not reader:
            raise ValueError("Only a simulated reader can pass.")
        db.execute("DELETE FROM org_agenda WHERE member_id=?", (actor,))
        return STOPPED
    delay = None
    if type(value) is int:
        delay = max(10, min(10080, value))
    else:
        _edit(db, actor, reader, now, value, observed)
    pending = describe(db, actor, now)
    if observed is not None:
        # A deadline can pass while answering unrelated mail or completing
        # another item. Offer it once, even if the member requested a long nap.
        seen = {(row["id"], row["due_at"]) for row in observed if row["due"]}
        if any(row["due"] and (row["id"], row["due_at"]) not in seen for row in pending):
            return now
    # An early interruption must not defer another commitment. Ignoring an
    # overdue one leaves its date visible but never schedules an immediate loop.
    future = [item["due_at"] for item in pending if not item["due"]]
    if delay is not None or not pending or len(future) < len(pending):
        future.append(now + (delay or 60) * 60)
    return min(future)
