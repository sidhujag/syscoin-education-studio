"""A short-lived email reply target from the workspace's verified Calendar poll.

No Calendar writes, guest addresses, Meet links or message dispatch. A stable
origin is for deduplication only. Recheck the current ID at send authorization.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import re
import secrets
from unicodedata import normalize

from . import cloud_calendar, cloud_identity, org_attendance, org_store as store


def _digest(*values):
    return sha256(store.compact(values).encode()).hexdigest()


def display_title(label, fallback="Google Meet"):
    title=" ".join(normalize("NFKC",label).split()) if isinstance(label,str) else ""
    if (not re.fullmatch(r"[\w '’:,?!()+–—-]{1,96}",title)
            or re.search(r"\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b",title,re.I)):
        return fallback
    return title


def target(invite, event, owner):
    """Called only for Calendar-validated occurrences. Discard raw event details here."""
    sender=cloud_identity._email(event["organizer"]["email"])
    if not sender or sender!=cloud_identity._email(owner) or sender==invite.address:
        return
    origin=invite.room
    if event.get("recurringEventId") and "originalStartTime" in event:
        try:
            occurrence=cloud_calendar._time(event["originalStartTime"]["dateTime"])
        except (KeyError,TypeError,ValueError):
            return
        origin=_digest(sender,event["recurringEventId"],occurrence)
    label=event.get("summary")
    # Different summaries can have the same display title. Bind the exact
    # source to the reply without retaining it or changing Meet admission.
    summary=sha256(label.encode("utf-8","surrogatepass")).hexdigest() if isinstance(label,str) else None
    title=display_title(label)
    return dict(actor=invite.actor,address=invite.address,origin=origin,sender=sender,
                title=title,at=invite.start,ends=invite.end,
                binding=_digest(invite.room,invite.binding,event["end"]["dateTime"],title,summary))


def _installed(db):
    return db.table_exists("org_invited")


def mailboxes(db):
    addresses=cloud_calendar.contacts(db)
    return {actor:(addresses[actor],_digest(addresses[actor],provider,account))
            for actor,provider,account,handle in db.execute("""SELECT member_id,provider,account_id,handle
                FROM org_accounts WHERE channel='email' AND member_id NOT IN (SELECT member_id FROM org_reading)""")
            if actor in addresses and addresses[actor]==cloud_identity._email(handle)}


def install(db):
    # Calendar needs the verified contact and its binding, never a mailbox key or mail history.
    db.execute("""CREATE TABLE IF NOT EXISTS org_accounts(
        member_id TEXT NOT NULL REFERENCES org_members(id), channel TEXT NOT NULL,
        provider TEXT NOT NULL, account_id TEXT NOT NULL, handle TEXT NOT NULL,
        checked_at BIGINT, issue TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(member_id,channel), UNIQUE(provider,account_id))""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS org_accounts_handle
        ON org_accounts(channel,lower(handle COLLATE "C"))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_invited(
        id TEXT PRIMARY KEY, actor TEXT NOT NULL, channel TEXT NOT NULL DEFAULT 'email',
        origin TEXT NOT NULL, binding TEXT NOT NULL, mailbox TEXT NOT NULL,
        sender TEXT NOT NULL, title TEXT NOT NULL, at BIGINT NOT NULL, ends BIGINT NOT NULL,
        generation BIGINT NOT NULL, checked BIGINT NOT NULL, UNIQUE(actor,origin),
        FOREIGN KEY(actor,channel) REFERENCES org_accounts(member_id,channel) ON DELETE CASCADE)""")


def sync(db, owner, generation, checked, now, targets):
    """Replace the snapshot under the watcher's poll fence, including empty or failed reads."""
    if not targets and not _installed(db):
        return
    prior={(r["actor"],r["origin"],r["binding"],r["mailbox"]):r["id"] for r in db.execute(
        "SELECT * FROM org_invited WHERE checked<=%s AND checked>%s AND ends>%s",
        (checked,now-org_attendance.FRESH,now))}
    db.execute("DELETE FROM org_invited")
    if not targets or not checked<=now<checked+org_attendance.FRESH:
        return
    verified=mailboxes(db)
    groups=defaultdict(list)
    for t in targets:
        if t["ends"]>now and t["sender"]==cloud_identity._email(owner):
            groups[t["actor"]].append(t)
    for actor,rows in groups.items():
        address,mailbox=verified.get(actor,(None,None))
        occurrences=Counter(t["origin"] for t in rows)
        for t in rows:
            if address!=t["address"] or occurrences[t["origin"]]!=1:
                continue
            key=(actor,t["origin"],t["binding"],mailbox)
            ident=prior.get(key) or secrets.token_hex(16)
            db.execute("""INSERT INTO org_invited(id,actor,origin,binding,mailbox,sender,title,at,ends,generation,checked)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(ident,*key,t["sender"],t["title"],t["at"],t["ends"],generation,checked))


def offers(db, actor, now):
    if not _installed(db):
        return []
    # A newer poll in progress, even before it returns a cancellation, suspends delivery.
    rows=db.execute("""SELECT i.id,origin,sender,title,at,ends,mailbox FROM org_invited i
        JOIN org_calendar_poll p ON p.generation=i.generation
        WHERE actor=%s AND checked<=%s AND checked>%s AND ends>%s ORDER BY at,i.id""",
        (actor,now,now-org_attendance.FRESH,now)).fetchall()
    if not rows:
        return []
    _,mailbox=mailboxes(db).get(actor,(None,None))
    # Time can cross an overlap between polls. A future collision cannot
    # authorize a speculative reply or silence an unambiguous current invite.
    active=sum(r["at"]<=now for r in rows)
    def unambiguous(t):
        if t["at"]<=now:
            return active==1
        return not any(r is not t and r["at"]<t["ends"] and t["at"]<r["ends"] for r in rows)
    return [{k:r[k] for k in ("id","origin","sender","title","at","ends")} for r in rows
            if mailbox==r["mailbox"] and unambiguous(r)]


def current(db, actor, now, id):
    return next((item for item in offers(db,actor,now) if item["id"]==id),None)
