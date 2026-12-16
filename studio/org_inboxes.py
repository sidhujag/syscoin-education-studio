"""Verified member inboxes. The model sees counts and notification types only.

A member can choose an onboarding plan. Only a verified provider identity can
change the address book. There is no path from an inbound message to a send.
"""

from hashlib import sha256
import re
import secrets
import time

from . import org_botsinbox, org_mail, org_social
from .org_store import Conflict, DAY, database, event, member, settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_enrollment(
 member_id TEXT PRIMARY KEY REFERENCES org_members(id), issued_at INTEGER NOT NULL,
 plan TEXT NOT NULL DEFAULT '', decided_at INTEGER
);
CREATE TABLE IF NOT EXISTS org_enrollment_policy(
 id INTEGER PRIMARY KEY CHECK(id=1)
);
INSERT OR IGNORE INTO org_enrollment_policy SELECT 1 WHERE EXISTS(SELECT 1 FROM org_enrollment);
CREATE TABLE IF NOT EXISTS org_mail_pool(
 provider TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL, retry_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_mail_requests(
 member_id TEXT PRIMARY KEY REFERENCES org_members(id), provider TEXT NOT NULL, client_id TEXT UNIQUE NOT NULL,
 name TEXT NOT NULL, attempt TEXT NOT NULL, next_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS org_connections(
 member_id TEXT NOT NULL REFERENCES org_members(id), channel TEXT NOT NULL, attempt TEXT NOT NULL,
 PRIMARY KEY(member_id,channel)
);
CREATE TABLE IF NOT EXISTS org_accounts(
 member_id TEXT NOT NULL REFERENCES org_members(id), channel TEXT NOT NULL,
 provider TEXT NOT NULL, account_id TEXT NOT NULL, handle TEXT NOT NULL COLLATE NOCASE,
 key_ref TEXT NOT NULL, checked_at INTEGER, cursor INTEGER NOT NULL DEFAULT 0,
 next_at INTEGER NOT NULL DEFAULT 0, issue TEXT NOT NULL DEFAULT '',
 lease TEXT, deadline INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(member_id,channel), UNIQUE(provider,account_id), UNIQUE(channel,handle)
);
CREATE INDEX IF NOT EXISTS org_accounts_due ON org_accounts(next_at);
CREATE TABLE IF NOT EXISTS org_notifications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT NOT NULL, channel TEXT NOT NULL,
 source TEXT NOT NULL, at INTEGER NOT NULL, received_at INTEGER NOT NULL,
 sender TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL,
 redacted INTEGER NOT NULL, calendar INTEGER NOT NULL, seen_at INTEGER,
 FOREIGN KEY(member_id,channel) REFERENCES org_accounts(member_id,channel) ON DELETE CASCADE,
 UNIQUE(member_id,channel,source)
);
CREATE INDEX IF NOT EXISTS org_mailbox ON org_notifications(member_id,id DESC);
"""
_PROVIDERS = {"botsinbox":org_botsinbox, "agentmail":org_mail}
_CHANNELS = ("email","x","reddit")
_MEET = re.compile(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}")
EMAIL_POLICY = ("Choose an individual inbox from the connected providers when offered. "
                "You can wait or ask your manager for help. Keep addresses and sign-in details private.")
_MANAGER_HELP = "Manager help requested."


def _read(credentials, row):
    provider = row["provider"]
    token = credentials(provider)
    if row["channel"] == "email":
        data = _PROVIDERS[provider].read(token,row["account_id"],since=row["cursor"])
    else:
        data = org_social.read(provider,token,since=max(0,row["cursor"]-1))
    if data["account_id"] != row["account_id"] or data["handle"].casefold()!=row["handle"].casefold():
        raise Conflict("The account identity has changed. Recheck the connected account.")
    return data["items"]


def reconnecting(db, actor, channel, now):
    row = db.execute("SELECT attempt FROM org_connections WHERE member_id=? AND channel=?",
                     (actor,channel)).fetchone()
    if not row:
        return False
    # Preserve the existing single-column receipt. An unversioned token from
    # an older process has no lease and a fresh verified check supersedes it.
    deadline, sep, _ = row["attempt"].partition(":")
    return bool(sep and deadline.isdecimal() and int(deadline)>now)


def connect(path, actor, provider, account, handle, key_ref, *, credentials=None, clock=time.time):
    """Confirm both ID and address remotely, including on a retry."""
    channel = "email" if provider in _PROVIDERS else provider
    if channel not in _CHANNELS or (channel=="email" and provider not in _PROVIDERS):
        raise ValueError("Choose an inbox provider.")
    # Reserve this attempt before the network round trip. A slower, earlier
    # verification must not supersede the owner's most recent choice.
    deadline = int(clock()) + 180
    attempt = f"{deadline}:{secrets.token_hex(16)}"
    with database(path,write=True) as db:
        member(db,actor)
        old = db.execute("SELECT * FROM org_accounts WHERE member_id=? AND channel=?",
                         (actor,channel)).fetchone()
        if old and (old["provider"]!=provider or old["account_id"]!=account or
                    old["handle"].casefold()!=handle.casefold()):
            raise Conflict("This member has a different verified account.")
        db.execute("""INSERT INTO org_connections VALUES(?,?,?)
                      ON CONFLICT(member_id,channel) DO UPDATE SET attempt=excluded.attempt""",
                   (actor,channel,attempt))
    row = dict(member_id=actor,channel=channel,provider=provider,account_id=account,
               handle=handle,key_ref=key_ref,cursor=old["cursor"] if old else 0)
    try:
        items = _read(credentials,row)
        now = int(clock())
        if now >= deadline:
            raise Conflict("Account verification expired. Try again.")
        _finish_connection(path,row,attempt,items,now,old)
    except BaseException:
        # Failed reads and rolled-back commits must release only their own
        # reservation, even when a newer attempt is already in flight.
        with database(path,write=True) as db:
            db.execute("DELETE FROM org_connections WHERE member_id=? AND channel=? AND attempt=?",
                       (actor,channel,attempt))
        raise


def _finish_connection(path,row,attempt,items,now,old):
    actor,channel = row["member_id"],row["channel"]
    with database(path,write=True) as db:
        member(db,actor)
        if not db.execute("DELETE FROM org_connections WHERE member_id=? AND channel=? AND attempt=?",
                          (actor, channel, attempt)).rowcount:
            raise Conflict("A newer account verification superseded this one.")
        if db.execute("""SELECT 1 FROM org_accounts WHERE member_id!=? AND
                       ((provider=? AND account_id=?) OR (channel=? AND handle=?))""",
                      (actor,row["provider"],row["account_id"],channel,row["handle"])).fetchone():
            raise Conflict("This account is already assigned to another member.")
        db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                      VALUES(:member_id,:channel,:provider,:account_id,:handle,:key_ref)
                      ON CONFLICT(member_id,channel) DO UPDATE SET key_ref=excluded.key_ref""",row)
        _save(db,row,items,now)
        if not old:
            event(db,now,"owner","account","Connected a verified "+channel+" inbox",peer=actor)


def enroll(db, now, actor):
    person = member(db,actor)
    if _email_state(db,actor)["state"] != "unassigned":
        return False
    created = db.execute("INSERT OR IGNORE INTO org_enrollment(member_id,issued_at) VALUES(?,?)",
                         (actor,now)).rowcount
    if created:
        # Standing assignment, not a separate paid turn. A reader can leave without being woken.
        event(db,now,person["parent_id"] or "owner","onboarding","Choose a personal inbox · "+person["name"],EMAIL_POLICY,peer=actor)
    return bool(created)


def onboard(path, now=None):
    now = int(time.time() if now is None else now)
    with database(path,write=True) as db:
        db.execute("INSERT OR IGNORE INTO org_enrollment_policy VALUES(1)")
        pending = [r["id"] for r in _email_states(db) if r["state"]=="unassigned"]
        return sum(enroll(db,now,actor) for actor in pending)


def pending_invite(db, actor, now):
    """Check again after acknowledging the exact items shown on this turn."""
    return db.execute("""SELECT 1 FROM org_notifications WHERE member_id=? AND channel='email'
                         AND calendar=1 AND seen_at IS NULL AND at>=? LIMIT 1""",
                      (actor,now-30*DAY)).fetchone() is not None


def _mail_source(db, key, item, sources):
    """Retain one receipt through a change of screening, including old inboxes."""
    source = item.get("source")
    if not isinstance(source, str) or not re.fullmatch("[a-f0-9]{64}",source):
        return sha256(item["id"].encode()).hexdigest()
    # The old adapter hashed the display ID a second time for withheld mail.
    alias = sha256(("mail-"+source).encode()).hexdigest()
    # A provider can use a literal ID that looks like another item's
    # display alias. Its own receipt takes precedence in that batch.
    if (alias,item["at"]) in sources:
        alias = source
    canonical = "v2:" + source
    older = db.execute("""SELECT id,source,redacted,seen_at FROM org_notifications
                       WHERE member_id=? AND channel='email'
                         AND (source=? OR (source IN (?,?) AND at=?))
                       ORDER BY redacted DESC,id""", (key,canonical,source,alias,item["at"])).fetchall()
    if older:
        keep = older[0]
        for duplicate in older[1:]:
            db.execute("DELETE FROM org_notifications WHERE id=?", (duplicate["id"],))
            db.execute("UPDATE org_notifications SET seen_at=coalesce(seen_at,?) WHERE id=?",
                       (duplicate["seen_at"],keep["id"]))
        if keep["source"] != canonical:
            db.execute("UPDATE org_notifications SET source=? WHERE id=?", (canonical,keep["id"]))
    return canonical


def _save(db, row, items, now):
    key, channel = row["member_id"], row["channel"]
    email = channel=="email"
    cutoff = now-(30*DAY if email else DAY)
    db.execute("DELETE FROM org_notifications WHERE member_id=? AND channel=? AND at<?",
               (key,channel,cutoff))
    latest = row["cursor"]
    new_invite = False
    sources = {(it.get("source"),it["at"]) for it in items} if email else set()
    for it in items:
        at = it["at"]
        if type(at) is not int or at<=0 or at>now+300:
            raise ValueError("Unconfirmed notification time.")
        # A small sender clock skew must not skip messages on the next poll.
        latest = max(latest,min(at,now))
        if at < cutoff:
            continue
        url = it.get("url","")
        redacted = email and it.get("redacted") is not False
        calendar = bool(email and _MEET.fullmatch(url) and (not redacted or it.get("calendar") is True))
        # Public networks are a short-lived heads-up. Keep neither posts nor usernames here.
        if not email or redacted:
            sender, title, body = "", "Google Meet invitation" if calendar else (
                "Private notification" if email else "New public notification"), ""
        else:
            sender,title,body = it["sender"], it["title"], it["text"]
        source = _mail_source(db,key,it,sources) if email else sha256(it["id"].encode()).hexdigest()
        added = db.execute("""INSERT OR IGNORE INTO org_notifications
              (member_id,channel,source,at,received_at,sender,title,body,url,redacted,calendar)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (key,channel,source,at,now,sender,title,body,url if calendar else "",int(redacted),int(calendar))).rowcount
        if added and calendar:
            new_invite = True
        elif not added and redacted:
            # Later screening can withdraw a preview, never restore old private content.
            db.execute("""UPDATE org_notifications SET sender='',title=?,body='',url=?,redacted=1,calendar=?
                         WHERE member_id=? AND channel=? AND source=?""",
                       (title,url if calendar else "",int(calendar),key,channel,source))
    db.execute("""UPDATE org_accounts SET checked_at=?,cursor=max(min(cursor,?),?),next_at=?,issue='',
                  lease=NULL,deadline=0 WHERE member_id=? AND channel=?""",
               (now,now,min(latest,now),now+(120 if email else 3600),key,channel))
    if new_invite:
        # Only a newly delivered invitation may advance an active member's normal turn.
        db.execute("""UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?
               AND NOT EXISTS (SELECT 1 FROM org_members WHERE id=? AND sector='community' AND rank='staff')""",
               (now,key,key))


def refresh(path, *, actor=None, clock=time.time, credentials=None, providers=None):
    """One provider read, outside the transaction. A stale receipt cannot change the member."""
    now = int(clock())
    from .org_store import compact
    manual = actor is not None
    available = compact(list(providers)) if providers is not None else None
    if not manual:
        with database(path) as db:
            if not settings(db)["enabled"] or not db.execute(
                    "SELECT 1 FROM org_accounts WHERE deadline<=? AND next_at<=? LIMIT 1",(now,now)).fetchone():
                return False
    lease = secrets.token_hex(12)
    with database(path,write=True) as db:
        ctl = settings(db)
        if manual:
            member(db,actor)
            row = db.execute("SELECT * FROM org_accounts WHERE member_id=? AND channel='email'",
                             (actor,)).fetchone()
            if not row:
                raise ValueError("Connect an email address first.")
            if row["deadline"]>now:
                raise Conflict("Inbox check already running.")
        elif ctl["enabled"]:
            row = db.execute("""SELECT a.* FROM org_accounts a JOIN org_members m ON m.id=a.member_id
                         WHERE m.active AND a.deadline<=? AND a.next_at<=?
                         AND (? IS NULL OR a.provider IN (SELECT value FROM json_each(?)))
                         ORDER BY a.next_at,a.rowid LIMIT 1""",
                         (now,now,available,available)).fetchone()
            if not row:
                return False
        else:
            return False
        if providers is not None:
            revision=db.execute("SELECT revision FROM org_mail_pool WHERE enabled AND provider=?",
                                (row["provider"],)).fetchone()
            if not revision or revision[0]!=providers.get(row["provider"]):
                return False
        actor, channel = row["member_id"], row["channel"]
        db.execute("UPDATE org_accounts SET lease=?,deadline=? WHERE member_id=? AND channel=?",
                   (lease,now+180,actor,channel))
    wait = 600
    try:
        items = _read(credentials,row)
    except (ValueError, OSError, org_social.SocialError, KeyError, TypeError) as exc:
        items = None
        wait = max(wait, min(86400, getattr(exc,"retry_after",0) or 0))
    end = int(clock())
    with database(path,write=True) as db:
        current = settings(db)
        changed = db.execute("""UPDATE org_accounts SET lease=NULL,deadline=0
                      WHERE member_id=? AND channel=? AND lease=?""",(actor,channel,lease)).rowcount
        stale = (not changed or end>=now+180 or current["epoch"]!=ctl["epoch"]
                 or not member(db,actor,active=False)["active"] or (not manual and not current["enabled"]))
        if not stale:
            if items is not None:
                db.execute("SAVEPOINT notifications")
                try:
                    _save(db,row,items,end)
                    if manual and not reconnecting(db,actor,channel,end):
                        db.execute("DELETE FROM org_connections WHERE member_id=? AND channel=?", (actor,channel))
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    db.execute("ROLLBACK TO notifications")
                    items = None
                finally:
                    db.execute("RELEASE notifications")
            if items is None:
                db.execute("""UPDATE org_accounts SET next_at=?,issue=? WHERE member_id=? AND channel=?""",
                           (end+wait,"Could not verify this inbox. The last reading is unchanged.",actor,channel))
    # Raise after commit so an interrupted manual check releases its own lease.
    if stale and manual:
        raise Conflict("The inbox changed during this check. Refresh and try again.")
    return not stale


def _email_states(db, *, manager=None, actor=None):
    # A prior project address can continue to receive invitations while its
    # owner chooses a personal provider. Only expose the classification.
    where, params = "", [_MANAGER_HELP]
    if manager is not None:
        where += " AND m.parent_id=?"
        params.append(manager)
    if actor is not None:
        where += " AND m.id=?"
        params.append(actor)
    return db.execute("""SELECT m.id,m.sector,a.member_id IS NOT NULL AS linked,
        coalesce(a.issue!='',0) AS attention,
        CASE WHEN a.member_id IS NOT NULL AND lower(a.handle) NOT LIKE 'syscoin-%'
             AND lower(a.handle) NOT LIKE 'studio-%' THEN 'personal'
             WHEN EXISTS(SELECT 1 FROM org_mail_requests r JOIN org_mail_pool p USING(provider)
                   WHERE r.member_id=m.id AND (NOT p.enabled OR p.retry_at>0 AND r.attempt='')) THEN 'needs_manager'
             WHEN e.member_id IS NULL THEN 'unassigned'
             WHEN e.decided_at IS NULL THEN 'choosing'
             WHEN e.plan=? THEN 'needs_manager'
             WHEN trim(e.plan)='' OR lower(e.plan) LIKE 'defer%' THEN 'deferred'
             ELSE 'proposed' END AS state
        FROM org_members m LEFT JOIN org_accounts a ON a.member_id=m.id AND a.channel='email'
        LEFT JOIN org_enrollment e ON e.member_id=m.id WHERE m.active""" + where, params)


def _email_state(db, actor):
    return _email_states(db,actor=actor).fetchone()


def followup(db, manager):
    """On the manager's next ordinary turn, surface only their own unresolved reports."""
    return {r["id"]:"attention" if r["attention"] else r["state"]
            for r in _email_states(db,manager=manager) if r["attention"] or r["state"]!="personal"}


def coverage(db):
    """Account links are separate from platform membership, readership and posting rights."""
    mail = dict(total=0, linked=0, personal=0, attention=0, choosing=0, proposed=0, deferred=0, needs_manager=0, unassigned=0)
    marketing = dict(total=0, email=0, x=0, reddit=0, attention=0)
    for row in _email_states(db):
        mail["total"] += 1
        mail[row["state"]] += 1
        mail["linked"] += row["linked"]
        mail["attention"] += row["attention"]
        if row["sector"]=="marketing":
            marketing["total"] += 1
            marketing["email"] += row["linked"]
            marketing["attention"] += row["attention"]
    # The host serves every sector. Keep the Marketing breakdown separate.
    services = dict(email=mail["linked"], x=0, reddit=0, attention=mail["attention"])
    for row in db.execute("""SELECT m.sector,a.channel,count(*) AS linked,count(*) FILTER(WHERE a.issue!='') AS issues
            FROM org_accounts a JOIN org_members m ON a.member_id=m.id
            WHERE m.active AND a.channel IN ('x','reddit') GROUP BY m.sector,a.channel"""):
        services[row["channel"]] += row["linked"]
        services["attention"] += row["issues"]
        if row["sector"]=="marketing":
            marketing[row["channel"]] = row["linked"]
            marketing["attention"] += row["issues"]
    return {"email":mail, "marketing":marketing, "services":services}


def view(db, actor, now):
    linked = {r["channel"]:r for r in db.execute("SELECT * FROM org_accounts WHERE member_id=?", (actor,))}
    task = db.execute("SELECT * FROM org_enrollment WHERE member_id=?", (actor,)).fetchone()
    active = member(db,actor,active=False)["active"]
    accounts = []
    for channel in _CHANNELS:
        row = linked.get(channel)
        detail, state = "", "setup"
        if not active:
            state, detail = "offline", "Archived member."
        elif row:
            state = "attention" if row["issue"] else "connected"
            detail = row["issue"] or ("Incoming mail only." if channel=="email" else "Public notifications only.")
        if active and channel=="email" and task:
            progress = _email_state(db,actor)["state"]
            if progress != "personal":
                if not row:
                    state = "waiting"
                if progress == "proposed":
                    choice = "Requested personal provider · " + task["plan"]
                elif progress == "choosing":
                    choice = "Choosing a personal provider on their next turn."
                else:
                    choice = task["plan"] or "Choice deferred."
                detail = (detail+" " if detail else "") + choice
        accounts.append(dict(channel=channel,state=state,detail=detail,handle=row["handle"] if row else "",
                             checked_at=row["checked_at"] if row else None))
    rows = db.execute("""SELECT id,channel,at,sender,title,body AS text,url,redacted,calendar,seen_at FROM
            org_notifications WHERE member_id=? AND at>=CASE WHEN channel='email' THEN ? ELSE ? END
            ORDER BY at DESC,id DESC LIMIT 30""", (actor,now-30*DAY,now-DAY))
    items = [{**dict(r),"seen":r["seen_at"] is not None,"redacted":bool(r["redacted"]),
              "calendar":bool(r["calendar"])} for r in rows]
    unread = db.execute("""SELECT count(*) FROM org_notifications WHERE member_id=? AND seen_at IS NULL
                    AND at>=CASE WHEN channel='email' THEN ? ELSE ? END""",(actor,now-30*DAY,now-DAY)).fetchone()[0]
    return {"accounts":accounts,"items":items,"unread":unread}


def _choices(db,actor,now):
    """Revisit a deferred or unsupported choice on a later ordinary turn.
    Preserve a pending creation until its original provider can reconcile it.
    """
    row = db.execute("""SELECT plan,decided_at FROM org_enrollment e
        WHERE member_id=? AND NOT EXISTS(SELECT 1 FROM org_accounts a WHERE a.member_id=e.member_id
        AND a.channel='email') AND NOT EXISTS(SELECT 1 FROM org_mail_requests r
        WHERE r.member_id=e.member_id)""",(actor,)).fetchone()
    if not row:
        return []
    available=[r[0] for r in db.execute("SELECT provider FROM org_mail_pool WHERE enabled ORDER BY provider")]
    if row["decided_at"] is not None and (row["plan"].casefold() in available or row["decided_at"]>now-DAY):
        return []
    return available


def prepare(db, actor, context, schema, now, *, allow_setup=True):
    """Separate untrusted messages and private account details from all inference."""
    accounts = [dict(r) for r in db.execute("""SELECT channel,checked_at,issue!='' AS unavailable
                                            FROM org_accounts WHERE member_id=?""",(actor,))]
    available = _choices(db,actor,now) if allow_setup else []
    instruction = ""
    if available:
        schema["properties"]["email_plan"] = {"type":"string","enum":[*available,"manager","defer"]}
        schema["required"].append("email_plan")
        context["email_setup"] = EMAIL_POLICY + " Available now: " + ", ".join(available) + "."
        instruction = ("\nFor email_plan choose a connected provider to request setup, manager for help or defer "
                       "to reconsider later. Check your inbox status before using it.")
    if accounts:
        items = db.execute("""SELECT id,channel,at,calendar FROM org_notifications
                              WHERE member_id=? AND seen_at IS NULL
                              AND at>=CASE WHEN channel='email' THEN ? ELSE ? END ORDER BY calendar DESC,id LIMIT 20""",
                           (actor,now-30*DAY,now-DAY))
        context["inbox"] = {"accounts":accounts,"notifications":[
            {"id":r["id"],"channel":r["channel"],"at":r["at"],
             "kind":"calendar invitation" if r["calendar"] else "notification"} for r in items]}
        instruction += "\nYour private inbox shows notifications only. You cannot send, accept or join from a turn."
    return instruction


def acknowledge(db, actor, now, context, result):
    for item in context.get("inbox",{}).get("notifications",()):
        # Older workspaces predate monotonic notification IDs. Check the
        # delivery as well as the row number when applying an old receipt.
        db.execute("""UPDATE org_notifications SET seen_at=? WHERE member_id=? AND id=?
                      AND channel=? AND at=? AND calendar=? AND seen_at IS NULL""",
                   (now,actor,item["id"],item["channel"],item["at"],item["kind"]=="calendar invitation"))
    if "email_setup" in context:
        available = _choices(db,actor,now)
        if not available:
            return
        choice = result.get("email_plan")
        choice = choice.strip().casefold() if isinstance(choice,str) else ""
        if choice not in (*available,"defer"):
            choice = _MANAGER_HELP
        db.execute("UPDATE org_enrollment SET plan=?,decided_at=? WHERE member_id=?", (choice,now,actor))
