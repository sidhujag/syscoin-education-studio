"""Explicit owner approvals for one provider mailbox on an independent roster.

The inbox poller and the correspondence worker retain their existing identities,
leases, submissions and settlement. No inference permission or credential lives here.
"""
from . import org_apps, org_correspondence as mail, org_founder, org_grants, org_inboxes
from . import org_peer_access as seats, org_peer_resources, org_shared_work, org_store as store
from .agent_store import digest


CHANGED = "Check the current worker, inbox, app and approval before continuing."
_APP = "studio.mail"
DEFAULT_HOURS = store.DAY // 3600
MAX_HOURS = org_grants.MAX_DURATION // 3600
# Explicit standing checks use a non-date sentinel; existing dated rows stay unchanged.
STANDING = 0


def deadline(row, limit):
    """Never widen the separate finite authorization for reading/sending."""
    return min(row["expires"],limit) if row["expires"] else limit


def unexpired(row, now):
    return row["expires"] == STANDING or now < row["expires"]


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_worker_inboxes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL UNIQUE,
        slot TEXT NOT NULL, revision INTEGER NOT NULL, deployment TEXT NOT NULL,
        binding TEXT NOT NULL, account TEXT NOT NULL, floor INTEGER NOT NULL,
        opened INTEGER NOT NULL, expires INTEGER NOT NULL, closed INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_worker_mail_grants(
        grant_id INTEGER PRIMARY KEY, inbox INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_worker_mail_drafts(
        actor TEXT NOT NULL, request TEXT NOT NULL, inbox INTEGER NOT NULL,
        stamp TEXT NOT NULL, expires INTEGER NOT NULL, submission TEXT, mail INTEGER UNIQUE,
        PRIMARY KEY(actor,request), UNIQUE(actor,submission))""")


def supported(db):
    return org_founder.independent(db) and not store.settings(db)["enabled"]


def _seat(db, now, actor, deployment, hub):
    app = getattr(hub, "native", {}).get(_APP)
    if not deployment or not app or not supported(db) or not org_shared_work.access(db)["explicit"]:
        return
    identity = org_apps._identity(db, now, actor, hub.owner, local=True)
    services = org_peer_resources.token(db, now, actor, "services")
    worker = org_apps.availability(db, actor, _APP)
    owner = org_apps.availability(db, "owner", _APP)
    if not identity or not services or worker is None or owner is None:
        return
    return digest([deployment, app.profile()["revision"], hub.owner, owner, identity, worker, services])


def _account(db, actor):
    row = db.execute("""SELECT provider,account_id,lower(handle) FROM org_accounts
                      WHERE channel='email' AND member_id=?""", (actor,)).fetchone()
    return digest(tuple(row)) if row else ""


def _slots(db, actor):
    # A reconnect-only connection may check its selected mailbox, never create one.
    linked = db.execute("""SELECT provider,key_ref FROM org_accounts
        WHERE member_id=? AND channel='email'""", (actor,)).fetchone()
    if linked:
        slot, ref = linked
        if (slot == ref and org_inboxes.provider_name(slot)
                and (":" not in slot or slot.partition(":")[2] == actor)
                and db.execute("SELECT 1 FROM org_mail_pool WHERE provider=? AND enabled IN (1,2)",
                               (slot,)).fetchone()):
            yield slot
        return
    request = db.execute("SELECT provider FROM org_mail_requests WHERE member_id=?", (actor,)).fetchone()
    for slot in org_inboxes.options(db, actor).values():
        if not request or request[0] == slot:
            yield slot


def receive_only(db, slot):
    return (org_inboxes.provider_name(slot) == "botsinbox" or bool(db.execute(
        "SELECT 1 FROM org_mail_pool WHERE provider=? AND enabled=2", (slot,)).fetchone()))


def verified(db, actor, now):
    row = db.execute("""SELECT a.handle,a.provider FROM org_accounts a JOIN org_mail_pool p ON a.provider=p.provider
        WHERE a.member_id=? AND a.channel='email' AND a.key_ref=a.provider AND p.enabled IN (1,2)
          AND a.issue='' AND a.lease IS NULL AND a.checked_at>? AND a.checked_at<=?""",
        (actor,now-300,now)).fetchone()
    if (row and not org_inboxes.reconnecting(db,actor,"email",now)
            and (receive_only(db,row["provider"]) or mail._account(db,actor,now))):
        return row["handle"]


def saved(db, actor):
    if seats.installed(db, "org_worker_inboxes"):
        return db.execute("SELECT * FROM org_worker_inboxes WHERE actor=?", (actor,)).fetchone()


def current(db, now, actor, deployment, hub):
    row = saved(db, actor)
    if (row and row["closed"] is None and row["opened"] <= now and unexpired(row,now)
            and row["deployment"] == deployment and row["slot"] in _slots(db, actor)
            and row["account"] == _account(db, actor)
            and db.execute("SELECT 1 FROM org_mail_pool WHERE provider=? AND revision=? AND enabled IN (1,2)",
                           (row["slot"], row["revision"])).fetchone()
            and row["binding"] == _seat(db, now, actor, deployment, hub)):
        return row


def _read(db, ident):
    if seats.installed(db, "org_worker_mail_reads"):
        return db.execute("SELECT * FROM org_worker_mail_reads WHERE inbox=?", (ident,)).fetchone()


def reading(c, grant):
    """A current signed worker's inbox approval is necessary but never sufficient."""
    read = grant and _read(c.db, grant["id"])
    if read and read["closed"] is None and read["opened"] <= c.now < read["expires"]:
        account = mail._account(c.db, grant["actor"], c.now)
        if account and account["pin"] == read["account"]:
            return read, account


def selections(c):
    """An opaque choice from existing provider slots. No key or invitation address."""
    if not c.owner or not supported(c.db):
        return
    db = c.db
    for actor, name in db.execute("""SELECT m.id,m.name FROM org_members m JOIN org_arrivals a
            ON a.member=m.id WHERE m.active AND a.state='placed' AND a.sponsor='' ORDER BY m.id"""):
        old = saved(db, actor)
        slots = list(_slots(db, actor))
        grant = current(db, c.now, actor, c.deployment, c.service.apps)
        if old and old["closed"] is None:
            account = grant and mail._account(db, actor, c.now)
            address = grant and verified(db, actor, c.now)
            state = ("verified" if address else "checking") if grant else "on hold"
            if not unexpired(old,c.now):
                state = "expired"
            item = dict(member=name, status=state, stop=old["id"])
            if old["expires"] == STANDING:
                item["standing"]=True
            else:
                item.update(expires=old["expires"],hours=(old["expires"]-old["opened"])//3600)
            if address:
                item["mailbox"] = address
            item["provider"] = org_inboxes.provider_name(old["slot"])
            if receive_only(db, old["slot"]):
                item["receive_only"] = True
            read = _read(db, old["id"])
            if read and read["closed"] is None and read["expires"] > c.now:
                mode = "Read and preview" if read["preview"] else "Read only"
                item.update(read_id=read["id"], read_expires=read["expires"],
                            reading=mode if account and account["pin"] == read["account"] else "On hold")
            elif account:
                item["read_selection"] = digest(
                    ["read", old["id"], old["binding"], account["pin"], read["id"] if read else 0])
            yield actor, item
        if grant:
            continue
        seat = _seat(db, c.now, actor, c.deployment, c.service.apps)
        for slot in slots if seat else ():
            revision = db.execute("SELECT revision FROM org_mail_pool WHERE provider=?", (slot,)).fetchone()[0]
            account = _account(db, actor)
            token = digest([seat, slot, revision, account, tuple(old) if old else None])
            label = "dedicated" if ":" in slot else "team"
            offer = dict(member=name, connection=label, provider=org_inboxes.provider_name(slot),
                         revision=revision, receive_only=receive_only(db,slot), hours=DEFAULT_HOURS,
                         max_hours=MAX_HOURS, action="recheck" if account else "provision", selection=token)
            if account:
                offer["standing_available"]=True
            yield actor, offer
        if not (slots and seat) and (not old or old["closed"] is not None):
            yield actor, dict(member=name, status="Check inbox providers in Resources" if not slots else
                              "Check shared work, Mail and service access")


def _floor(db, actor):
    return db.execute("SELECT coalesce(max(id),0) FROM org_notifications WHERE member_id=? AND channel='email'",
                      (actor,)).fetchone()[0]


def allow_read(c, selection, hours, preview):
    hours = store.integer(hours, 1, MAX_HOURS, "reading hours")
    if type(preview) is not bool:
        raise ValueError("Choose whether to allow reply previews.")
    for actor, option in selections(c):
        if not selection or option.get("read_selection") != selection:
            continue
        db = c.db
        db.execute("""CREATE TABLE IF NOT EXISTS org_worker_mail_reads(
            id INTEGER PRIMARY KEY AUTOINCREMENT, inbox INTEGER NOT NULL UNIQUE, account TEXT NOT NULL,
            preview INTEGER NOT NULL, floor INTEGER NOT NULL, opened INTEGER NOT NULL,
            expires INTEGER NOT NULL, closed INTEGER)""")
        end = deadline(saved(db,actor), c.now + hours*3600)
        account = mail._account(db, actor, c.now)
        ident = db.execute("""INSERT OR REPLACE INTO org_worker_mail_reads
            (inbox,account,preview,floor,opened,expires) VALUES(?,?,?,?,?,?)""",
            (option["stop"], account["pin"], int(preview), _floor(db, actor), c.now, end)).lastrowid
        return dict(id=ident, preview=preview, expires=end)
    raise store.Conflict(CHANGED)


def stop_read(c, ident):
    if (c.owner and seats.installed(c.db, "org_worker_mail_reads")
            and c.db.execute("UPDATE org_worker_mail_reads SET closed=? WHERE id=? AND closed IS NULL",
                             (c.now, ident)).rowcount):
        return dict(id=ident, status="stopped")
    raise store.Conflict(CHANGED)


def approve(c, selection, *, hours=DEFAULT_HOURS, standing=False):
    hours = store.integer(hours, 1, MAX_HOURS, "inbox hours")
    if type(standing) is not bool:
        raise ValueError("Choose a dated or standing inbox check.")
    db = c.db
    for actor, option in selections(c):
        if option.get("selection") != selection:
            continue
        _install(db)
        account = _account(db, actor)
        seat = _seat(db, c.now, actor, c.deployment, c.service.apps)
        old = saved(db, actor)
        slot = next((slot for slot in _slots(db, actor) if digest([seat, slot, option["revision"], account,
                     tuple(old) if old else None]) == selection), None)
        if not slot:
            raise store.Conflict(CHANGED)
        if standing and (not account or option["action"]!="recheck"):
            raise ValueError("Standing checks require an already linked mailbox.")
        if not account:
            # Same opt-in pool, existing request ID, retry limit and capacity checks.
            org_inboxes.request(db, actor, slot, c.now)
        else:
            db.execute("""UPDATE org_accounts SET cursor=max(cursor,?), next_at=?, issue='Verify this inbox.'
                          WHERE member_id=? AND channel='email'""", (c.now+1, c.now+1, actor))
        floor = _floor(db, actor)
        end = STANDING if standing else c.now + 3600*hours
        ident = db.execute("""INSERT OR REPLACE INTO org_worker_inboxes
            (actor,slot,revision,deployment,binding,account,floor,opened,expires)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (actor, slot, option["revision"], c.deployment, _seat(db, c.now, actor, c.deployment, c.service.apps),
             account, floor, c.now, end)).lastrowid
        return (dict(id=ident,standing=True,status="approved") if standing else
                dict(id=ident,hours=hours,expires=end,status="approved"))
    raise store.Conflict(CHANGED)


def stop(c, ident):
    if (c.owner and seats.installed(c.db, "org_worker_inboxes")
            and c.db.execute("UPDATE org_worker_inboxes SET closed=? WHERE id=? AND closed IS NULL",
                             (c.now, ident)).rowcount):
        return dict(id=ident, status="stopped")
    raise store.Conflict(CHANGED)


def valid(db, swarm, now, row):
    if not row or swarm.org_shutdown.is_set():
        return False
    active = current(db, now, row["actor"], getattr(swarm, "org_deployment", ""),
                     getattr(swarm, "org_apps", None))
    return bool(active and active["id"] == row["id"])


def due(db, swarm, now, provisioning):
    """Choose one authorized mailbox using the regular provider and inbox gates."""
    if not seats.installed(db, "org_worker_inboxes") or not supported(db):
        return
    for row in db.execute("""SELECT w.* FROM org_worker_inboxes w
        LEFT JOIN org_accounts a ON a.member_id=w.actor AND a.channel='email'
        WHERE w.closed IS NULL AND (w.expires=0 OR w.expires>?) AND coalesce(a.next_at,0)<=?
        ORDER BY coalesce(a.next_at,w.opened),w.id""", (now,now)):
        if row["account"]:
            ready = org_inboxes._automatic_read(db, now, None, row["actor"])
        else:
            ready = db.execute(provisioning, (now,now,now,row["actor"],row["slot"])).fetchone()
        if ready and valid(db, swarm, now, row):
            return row


def activated(db, approval):
    db.execute("UPDATE org_worker_inboxes SET account=? WHERE id=?",
               (_account(db, approval["actor"]), approval["id"]))


def delivery(db, swarm, now, job):
    if job["epoch"] >= 0:
        return
    row = saved(db, job["actor"])
    if (row and -job["epoch"] == row["id"] and job["deployment"] == row["deployment"]
            and valid(db, swarm, now, row)
            and db.execute("SELECT 1 FROM org_worker_mail_drafts WHERE inbox=? AND mail=?",
                           (row["id"], job["id"])).fetchone()):
        return row
