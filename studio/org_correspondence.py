"""Historical central mail receipts and explicit owner withdrawal only."""
from hashlib import sha256

from . import org_grants as grants, org_store as store
from . import org_reference_sources as origins

_RECEIPTS = "id,actor,action,created,finished,status,issue,receipt,max_micros"
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_mail_contacts(
       id INTEGER PRIMARY KEY AUTOINCREMENT,actor TEXT NOT NULL,account TEXT NOT NULL,
       source INTEGER NOT NULL,origin TEXT NOT NULL UNIQUE,binding TEXT NOT NULL,
       address TEXT NOT NULL,name TEXT NOT NULL,purpose TEXT NOT NULL,
       confirmed_at INTEGER NOT NULL,expires_at INTEGER NOT NULL,withdrawn INTEGER)""",
    """CREATE TABLE IF NOT EXISTS org_mail_outbox(
       id INTEGER PRIMARY KEY AUTOINCREMENT,actor TEXT NOT NULL,action TEXT NOT NULL,
       origin TEXT NOT NULL UNIQUE,pair TEXT NOT NULL,thread TEXT NOT NULL,contact INTEGER,
       invitation TEXT NOT NULL,choice TEXT NOT NULL,subject TEXT NOT NULL,body TEXT NOT NULL,
       proof TEXT NOT NULL,epoch INTEGER NOT NULL,deployment TEXT NOT NULL,claim INTEGER UNIQUE NOT NULL,
       max_micros INTEGER NOT NULL,created INTEGER NOT NULL,deadline INTEGER NOT NULL,
       status TEXT NOT NULL,finished INTEGER,issue TEXT NOT NULL DEFAULT '',receipt TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS org_outbox_due ON org_mail_outbox(status,deadline)",
    "CREATE INDEX IF NOT EXISTS org_outbox_pair ON org_mail_outbox(pair,created)",
    "CREATE INDEX IF NOT EXISTS org_outbox_thread ON org_mail_outbox(thread)",
    "CREATE UNIQUE INDEX IF NOT EXISTS org_outbox_receipt ON org_mail_outbox(receipt) WHERE receipt!=''",
)


def install(db):
    for sql in _SCHEMA:
        db.execute(sql)


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_mail_outbox'").fetchone())


def evidence_current(db,row):
    # Outbox IDs are never reused. Each has a single draft revision.
    return not origins.hidden(db,"mail",dict(id=row["id"],revision=1))


def _hash(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def targets(db,now):
    return []


def bound(db,now,actor,action,target):
    return False


def view(db,now):
    """Fresh owner-only contact management and disposition. Never expose provider IDs or message text."""
    items,contacts=[],[]
    if installed(db):
        for c in db.execute("""SELECT id,actor,name,address,purpose,source,confirmed_at,expires_at,withdrawn
                  FROM org_mail_contacts ORDER BY withdrawn IS NOT NULL,id DESC LIMIT 100"""):
            status=("withdrawn" if c["withdrawn"] is not None else "expired" if c["expires_at"]<=now else
                    "unavailable")
            contacts.append(dict(c,status=status))
        items=[dict(r) for r in db.execute(f"""SELECT {_RECEIPTS} FROM org_mail_outbox
                     ORDER BY finished IS NOT NULL,id DESC LIMIT 80""")]
    return dict(inquiries=[],contacts=contacts,items=items)


def edit(db,now,data):
    """Called inside the fresh owner's deduplicated transaction. Never accept a typed address."""
    action=data.get("action")
    if action=="mail_contact":
        raise ValueError("Agents manage their own private correspondence.")
    elif action in ("mail_withdraw","mail_cancel") and set(data)=={"action","id"} and installed(db):
        key=store.integer(data["id"],1,2**53-1,"record")
        if action=="mail_withdraw":
            if db.execute("UPDATE org_mail_contacts SET withdrawn=? WHERE id=? AND withdrawn IS NULL",
                          (now,key)).rowcount:
                row=db.execute("""SELECT * FROM org_mail_outbox WHERE origin=(
                    SELECT origin FROM org_mail_contacts WHERE id=?)""",(key,)).fetchone()
                if row and row["status"] in ("queued","checking"):
                    settle(db,now,row,"cancelled","Contact permission withdrawn.")
                return dict(id=key,status="withdrawn")
        else:
            row=db.execute("SELECT * FROM org_mail_outbox WHERE id=? AND status IN ('queued','checking')",
                           (key,)).fetchone()
            if row:
                settle(db,now,row,"cancelled","Cancelled before submission.")
                return dict(id=key,status="cancelled")
    else:
        raise ValueError("Choose a current correspondence action.")
    raise store.Conflict("Refresh correspondence. This item changed or was already handled.")


def settle(db,now,row,status,issue,*,receipt="",local=False):
    """Only native acceptance can resolve an expired in-flight submission."""
    if row["status"] in ("accepted","failed","cancelled") or row["status"]=="unknown" and status!="accepted":
        return
    if receipt and db.execute("SELECT 1 FROM org_mail_outbox WHERE receipt=?",(receipt,)).fetchone():
        status,receipt,issue="unknown","","Repeated provider receipt. Check the inbox. No automatic retry."
    outcome={"accepted":"succeeded","unknown":"unknown"}.get(status,"failed")
    # No price is inferred from an HTTP outcome. Keep the ceiling after provider access.
    spent=0 if local or not row["max_micros"] or row["status"]=="queued" else None
    grants.finish(db,now,row["claim"],outcome,spent_micros=spent,receipt=receipt or row["proof"])
    db.execute("""UPDATE org_mail_outbox SET status=?,finished=?,receipt=?,issue=?,body='',subject=''
                  WHERE id=?""",(status,now,receipt,issue,row["id"]))
