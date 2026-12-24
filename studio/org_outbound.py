"""Historical Studio correspondence projection. Provider transport is client-local."""
from hashlib import sha256
import json

from . import client_agentmail as mail
from .client_mail_send import (_hash,_mailbox,_one,_stop,_loop,_route,screen,send,Refused,_verify)


def _installed(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def suppress(db, row, digest):
    """A recipient preference follows the native account, even after relinking."""
    if row["provider"].partition(":")[0] == "agentmail":
        db.execute("CREATE TABLE IF NOT EXISTS org_mail_optouts(digest TEXT PRIMARY KEY) WITHOUT ROWID")
        db.execute("INSERT OR IGNORE INTO org_mail_optouts VALUES(?)", (digest,))


def _identity(row):
    return _hash(row["member_id"], row["provider"], row["account_id"], row["handle"].lower())


def record(db, row, source, item, added):
    """Only a newly inserted notification gets authority. A later disagreement withdraws it."""
    origin = item.get("_origin")
    if origin and added:
        db.execute("""CREATE TABLE IF NOT EXISTS org_mail_origins(
            notice INTEGER PRIMARY KEY REFERENCES org_notifications(id) ON DELETE CASCADE,
            identity TEXT NOT NULL, message_id TEXT NOT NULL, thread TEXT NOT NULL, binding TEXT NOT NULL)""")
        db.execute("""INSERT INTO org_mail_origins SELECT id,?,?,?,? FROM org_notifications
            WHERE member_id=? AND channel='email' AND source=? AND NOT redacted AND calendar=0""",
            (_identity(row), *origin, row["member_id"], source))
    elif not added and _installed(db, "org_mail_origins"):
        db.execute("""DELETE FROM org_mail_origins WHERE notice IN (SELECT id FROM org_notifications
            WHERE channel='email' AND member_id=? AND source=?) AND binding!=?""",
            (row["member_id"], source, origin[2] if origin else ""))


def account(db, actor, *, verified_at=None):
    """One active AgentMail slot. Outgoing correspondence also requires a recent, settled poll."""
    return db.execute("""SELECT a.*,p.revision FROM org_accounts a JOIN org_members m ON m.id=a.member_id
        JOIN org_mail_pool p ON p.provider=a.provider AND p.enabled=1 AND p.revision>0
        WHERE a.channel='email' AND a.member_id=? AND m.active AND a.provider IN ('agentmail','agentmail:'||m.id)
        AND a.key_ref=a.provider AND a.issue='' AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)
        AND (?2 IS NULL OR (a.lease IS NULL AND a.checked_at>?2-300 AND a.checked_at<=?2))""",
        (actor, verified_at)).fetchone()


def _senders(db, account, addresses):
    """Check only the requested opt-out keys for this account in the same transaction."""
    allowed = {}
    if not account:
        return allowed
    for address in addresses:
        try:
            name = mail._address(address).lower()
        except ValueError:
            continue
        if not _loop(name, account["handle"]):
            allowed[address] = name
    if allowed and _installed(db, "org_mail_optouts"):
        keys = {name: _hash(account["account_id"], name) for name in set(allowed.values())}
        denied = {row[0] for row in db.execute("""SELECT digest FROM org_mail_optouts
            WHERE digest IN (SELECT value FROM json_each(?))""", (json.dumps(list(keys.values())),))}
        if denied:
            return {s: name for s, name in allowed.items() if keys[name] not in denied}
    return allowed


def blocked(db, actor, address):
    return not _senders(db, account(db, actor), [address])


def replies(db, actor, now):
    """For internal queue selection only. Keep native IDs and account details server-side."""
    row = account(db, actor)
    if not row or not _installed(db, "org_mail_origins"):
        return []
    rows = db.execute("""SELECT n.id,n.at,o.message_id,n.sender,n.title,n.body,n.source,o.thread,o.binding,n.calendar
        FROM org_notifications n JOIN org_mail_origins o ON o.notice=n.id
        WHERE n.member_id=? AND n.channel='email' AND NOT n.redacted AND n.calendar=0 AND o.identity=?
        AND n.at BETWEEN ? AND ? ORDER BY n.at DESC,n.id DESC""",
        (actor, _identity(row), now-7*86400, now)).fetchall()
    allowed = _senders(db, row, {r["sender"] for r in rows})
    return [dict(r, sender=allowed[r["sender"]], calendar=False) for r in rows
            if r["sender"] in allowed and r["sender"].lower() == allowed[r["sender"]]
            and r["source"] == "v2:"+sha256(r["message_id"].encode()).hexdigest()]
