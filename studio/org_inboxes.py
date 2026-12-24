"""Verified member inboxes. The model sees counts and notification types only.

A member can choose an onboarding plan. Only a verified provider identity can
change the address book. Incoming mail cannot grant permission to send.
"""

from hashlib import sha256
import re
import secrets
import time

from . import org_botsinbox, client_agentmail as org_mail, org_social
from .org_store import Conflict, DAY, database, event, member, settings

# org_mail_pool.enabled: 0 disconnected, 1 may provision, 2 check existing inboxes only.

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_enrollment(
 member_id TEXT PRIMARY KEY REFERENCES org_members(id), issued_at INTEGER NOT NULL,
 plan TEXT NOT NULL DEFAULT '', decided_at INTEGER
);
CREATE TABLE IF NOT EXISTS org_enrollment_policy(
 id INTEGER PRIMARY KEY CHECK(id=1)
);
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


def provider_name(slot):
    """A bare service is shared. A qualified slot belongs to exactly one stable member ID."""
    if isinstance(slot,str):
        name,sep,actor=slot.partition(":")
        if name in _PROVIDERS and (not sep or re.fullmatch(r"[a-z0-9_.-]{1,128}",actor)):
            return name


def options(db,actor):
    """Return a provider choice, never a key, preferring the member's own connection."""
    return {}  # Central mailbox creation is retired.


def request(db, ident, slot, now):
    """Queue an authorized choice on the same member-specific connection."""
    if slot not in options(db, ident).values():
        raise Conflict("Choose a currently available inbox connection.")
    db.execute("""INSERT INTO org_enrollment(member_id,issued_at,plan,decided_at) VALUES(?,?,?,?)
                 ON CONFLICT(member_id) DO UPDATE SET plan=excluded.plan,decided_at=excluded.decided_at""",
               (ident,now,slot,now))


def _read(credentials, row, *, check=None, notification_only=False):
    provider = row["provider"]
    if row["channel"] == "email":
        raise Conflict("Mailboxes are managed by independent agents.")
    token = credentials(provider)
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
    if channel == "email" or channel not in _CHANNELS:
        raise ValueError("Mailboxes are managed by independent agents.")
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
    # A historical choice is not an active offer. In particular, checking
    # reconnected inboxes does not grant permission to provision others.
    if not options(db,actor):
        return False
    if _email_state(db,actor)["state"] != "unassigned":
        return False
    created = db.execute("INSERT OR IGNORE INTO org_enrollment(member_id,issued_at) VALUES(?,?)",
                         (actor,now)).rowcount
    if created:
        # Standing assignment, not a separate paid turn. A reader can leave without being woken.
        event(db,now,person["parent_id"] or "owner","onboarding","Choose a personal inbox · "+person["name"],EMAIL_POLICY,peer=actor)
    return bool(created)


def onboard(path, now=None):
    return 0  # A central enrollment policy must not be recreated.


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


_POLL_SECONDS=120


def health(db,now):
    """Owner-only counts. Reconnecting an address has not yet read its inbox."""
    return dict(db.execute("""SELECT count(*) AS linked,
          count(*) FILTER (WHERE issue!='' OR key_ref='' OR coalesce(p.enabled,0)=0) AS attention,
          count(*) FILTER (WHERE issue='' AND key_ref!='' AND p.enabled
              AND checked_at>? AND next_at=checked_at+?) AS recent
          FROM org_accounts a JOIN org_members m ON m.id=a.member_id
          LEFT JOIN org_mail_pool p ON p.provider=a.provider
          WHERE m.active AND a.channel='email'""",(now-300,_POLL_SECONDS)).fetchone())


def _save(db, row, items, now):
    from . import org_outbound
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
        if email and it.get("_optout"):
            org_outbound.suppress(db, row, it["_optout"])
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
        if email and provider_name(row["provider"]) == "agentmail":
            org_outbound.record(db, row, source, it, bool(added))
    db.execute("""UPDATE org_accounts SET checked_at=?,cursor=max(cursor,?),next_at=?,issue='',
                  lease=NULL,deadline=0 WHERE member_id=? AND channel=?""",
               (now,min(latest,now),now+(_POLL_SECONDS if email else 3600),key,channel))
    if new_invite:
        # Only a newly delivered invitation may advance an active member's normal turn.
        db.execute("""UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?
               AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=?)""",
               (now,key,key))


def _automatic_read(db, now, providers, only=None):
    """Check before opening a write transaction and again when taking the read lease."""
    from . import org_correspondence
    # A live outbound preflight already owns this inbox until its short
    # deadline. Leave other channels, inboxes and manual checks available.
    idle = """AND NOT EXISTS (SELECT 1 FROM org_mail_outbox o
        WHERE a.channel='email' AND o.actor=a.member_id AND o.status='checking'
        AND o.deadline>:now)""" if org_correspondence.installed(db) else ""
    return db.execute(f"""SELECT a.* FROM org_accounts a JOIN org_members m ON m.id=a.member_id
        WHERE m.active AND a.channel!='email' AND a.key_ref!='' AND a.deadline<=:now AND a.next_at<=:now
        AND (:only IS NULL OR (a.member_id=:only AND a.channel='email'))
        AND (:providers IS NULL OR a.provider IN (SELECT value FROM json_each(:providers)))
        {idle} ORDER BY a.next_at,a.rowid LIMIT 1""",dict(now=now,providers=providers,only=only)).fetchone()


def refresh(path, *, actor=None, clock=time.time, credentials=None, providers=None, stopping=None, authorized=None, only=None, notification_only=False):
    """One provider read, outside the transaction. A stale receipt cannot change the member."""
    now = int(clock())
    from .org_store import compact
    manual = actor is not None
    if manual or only is not None:
        raise ValueError("Mailboxes are managed by independent agents.")
    available = compact(list(providers)) if providers is not None else None
    def allowed(db,ctl):
        # Manual checks have their own authorization. Hosted automatic checks
        # must still belong to the pinned worker at each provider boundary.
        return manual or ((ctl["enabled"] or only is not None) and (authorized is None or authorized(db)))

    if not manual:
        with database(path) as db:
            if not allowed(db,settings(db)) or not _automatic_read(db,now,available,only):
                return False
    lease = secrets.token_hex(12)
    with database(path,write=True) as db:
        ctl = settings(db)
        if manual:
            member(db,actor)
            row = db.execute("SELECT * FROM org_accounts WHERE member_id=? AND channel='email' AND key_ref!=''",
                             (actor,)).fetchone()
            if not row:
                raise ValueError("Connect an email address first.")
            if row["deadline"]>now:
                raise Conflict("Inbox check already running.")
        elif allowed(db,ctl):
            row = _automatic_read(db,now,available,only)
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
    def check():
        # A lease covers several HTTP requests. Never carry permission from a
        # completed list call across Stop, retirement or a reconnect.
        with database(path) as db:
            current=settings(db)
            if ((stopping and stopping()) or current["epoch"]!=ctl["epoch"]
                    or not allowed(db,current)
                    or not db.execute("""SELECT 1 FROM org_accounts a JOIN org_members m ON m.id=a.member_id
                        WHERE m.active AND a.member_id=? AND channel=? AND lease=? AND deadline>?
                        AND key_ref!=''""",(actor,channel,lease,int(clock()))).fetchone()):
                raise ValueError("Inbox check expired.")
    wait = 600
    try:
        options = {"notification_only": True} if notification_only else {}
        items = _read(credentials,row,check=check,**options)
        if notification_only:
            # Independent receive-only providers expose metadata, not private
            # bodies, sender identities, excerpts or invitation URLs.
            items = [dict(id=it["id"],at=it["at"],source=it.get("source"),redacted=True) for it in items]
    except (ValueError, OSError, org_social.SocialError, KeyError, TypeError) as exc:
        items = None
        wait = max(wait, min(86400, getattr(exc,"retry_after",0) or 0))
    end = int(clock())
    with database(path,write=True) as db:
        current = settings(db)
        changed = db.execute("""UPDATE org_accounts SET lease=NULL,deadline=0
                      WHERE member_id=? AND channel=? AND lease=?""",(actor,channel,lease)).rowcount
        stale = (not changed or end>=now+180 or current["epoch"]!=ctl["epoch"] or (stopping and stopping())
                 or not member(db,actor,active=False)["active"] or not allowed(db,current))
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
    where, params = "", [_MANAGER_HELP,_MANAGER_HELP]
    if manager is not None:
        where += " AND m.parent_id=?"
        params.append(manager)
    if actor is not None:
        where += " AND m.id=?"
        params.append(actor)
    return db.execute("""SELECT m.id,m.sector,a.member_id IS NOT NULL AS linked,
        coalesce(a.issue!='',0) AS attention,
        coalesce(e.decided_at IS NOT NULL AND e.plan=?,0) AS asked,
        CASE WHEN a.member_id IS NOT NULL AND lower(a.handle) NOT LIKE 'syscoin-%'
             AND lower(a.handle) NOT LIKE 'studio-%' THEN 'personal'
             WHEN EXISTS(SELECT 1 FROM org_mail_requests r JOIN org_mail_pool p USING(provider)
                   WHERE r.member_id=m.id AND (p.enabled!=1 OR p.retry_at>0 AND r.attempt='')) THEN 'needs_manager'
             WHEN e.member_id IS NULL THEN 'unassigned'
             WHEN e.decided_at IS NULL THEN CASE WHEN a.member_id IS NULL AND EXISTS(
               SELECT 1 FROM org_mail_pool p WHERE p.enabled=1 AND
               (instr(p.provider,':')=0 OR substr(p.provider,instr(p.provider,':')+1)=m.id))
               THEN 'choosing' ELSE 'unassigned' END
             WHEN e.plan=? THEN 'needs_manager'
             WHEN trim(e.plan)='' OR lower(e.plan) LIKE 'defer%' THEN 'deferred'
             WHEN a.member_id IS NULL AND EXISTS(SELECT 1 FROM org_mail_pool p
                       WHERE p.provider=lower(e.plan) AND p.enabled!=1) THEN 'needs_manager'
             ELSE 'proposed' END AS state
        FROM org_members m LEFT JOIN org_accounts a ON a.member_id=m.id AND a.channel='email'
        LEFT JOIN org_enrollment e ON e.member_id=m.id WHERE m.active""" + where, params)


def _email_state(db, actor):
    return _email_states(db,actor=actor).fetchone()


def provisioning(db, actor=None):
    """At least one unlinked, active person can actually use a grant in scope."""
    return False


def followup(db, manager):
    """Hand off actual exceptions only. An absent address is never an assignment."""
    return {}  # Historical central mailbox faults are not new agent assignments.


# Current availability is local state, not a question for every member.
# Retain this guard for old conversations, agenda items and reflections which
# may still ask for a survey after a provider has been disconnected.
_ACCOUNT = re.compile(r"\b(?:inbox(?:es)?|mailbox(?:es)?|(?:e[- ]?)?mail(?: account| provider| service)?s?|buz[oó]n(?:es)?|correo(?:s)?)\b",re.I)
_INVENTORY = re.compile(
    r"\b(?:(?:inbox(?:es)?|mailbox(?:es)?|e-?mail(?: accounts?)?) (?:availability|readiness|choices?|"
    r"survey|coverage|preferences?|roll call|assignments?|options?|unassigned|status|check|setup|enrollment)|"
    r"(?:working|unassigned|individual|personal) (?:inbox(?:es)?|mailbox(?:es)?|e-?mail (?:address(?:es)?|accounts?))|"
    r"(?:choose|confirm|verify) (?:a |your |their )?(?:personal |individual )?e-?mail(?=$|[.?!,])|"
    r"(?:have|has|offered|needs?|want) (?:an? |their )?(?:inbox(?:es)?|mailbox(?:es)?|e-?mail accounts?)|"
    r"(?:tienes?|ofrecido|quieres?|disponibilidad de|elecci[oó]n de) (?:un[oa]? )?(?:direcci[oó]n de |cuenta de )?"
    r"(?:correo|buz[oó]n))\b",re.I)
_HELP = re.compile(r"\b(?:request(?:ed)? (?:for )?help|setup error|error (?:message|you see)|troubleshoot\w*)\b",re.I)
_TEAM = re.compile(r"\b(?:each|everyone|every (?:member|report|team)|(?:all|which|your) (?:members|reports)|your team|ask (?:the|your) team|cada|todos|equipo)\b",re.I)
# Bind the state or choice to the account itself. "Working on a workshop
# email" and "you have a working mailbox" describe different things.
_MAILBOX = r"(?:inbox(?:es)?|mailbox(?:es)?|e-?mail (?:addresses|address|accounts?))"
_STATE = r"(?:set up|connected|configured|assigned|enabled|activated?|active|ready|working|linked|unlinked|pending|deferred)"
_MEMBER_ACCOUNT = re.compile(
    rf"\b(?:{_MAILBOX}|e-?mail)(?: (?:is|are|been|has been|have been|already|still|currently)){{0,2}} {_STATE}\b|"
    rf"\b(?:have|has|wants?|would like|needs?|assigned|offered|access to) "
    rf"(?:(?:an?|their|your|own|studio|work|individual|personal|{_STATE}) ){{0,4}}{_MAILBOX}\b|"
    r"\b(?:can (?:you|they|everyone|all members) receive (?:e-?)?mails?|recibir correos?|"
    r"(?:funciona[n]?|configurad[oa]s?|tiene[n]?) (?:(?:tu|su|el|un) )?(?:correo|buz[oó]n)|"
    r"(?:correo|buz[oó]n)(?: est[aá])? (?:configurad[oa]|activ[oa]|asignad[oa]))\b",re.I)
_ASK_PEOPLE = re.compile(r"\b(?:ask|poll|survey|collect|which members|how many|who (?:has|needs?|wants?|would)|"
                         r"one (?:reply|answer) per|pregunt\w*|qui[eé]nes|cu[aá]ntos|recopil\w*)\b",re.I)
_PRODUCT = re.compile(r"\b(?:prototype|interface|screen|flow|layout|mockup|wireframe|UI|UX|"
                      r"interfaz|pantalla|customer support|support (?:inbox|mailbox|shift)|"
                      r"app settings|notification preferences|badge|endpoint|API|"
                      r"regression tests?|unit tests?|integration tests?|HTTP|implementation|código)\b",re.I)
_PROVIDER = re.compile(r"\b(?:(?:inbox|mailbox|e-?mail|mail) (?:provider|service|integration|access)s?|"
                       r"(?:proveedor|servicio) de correo|agentmail|botsinbox)\b",re.I)
_ACCESS = re.compile(r"\b(?:connect|enable|set up|link|activar|conectar|configurar|vincular)\b",re.I)
_GRANT = re.compile(r"\b(?:approve|grant|authorize|autorizar|aprobar)\b",re.I)
_PERMISSION = re.compile(r"\b(?:access|permission|connection|provisioning|acceso|permiso|conexión)\b",re.I)


_ADDRESSEE = re.compile(r"(?<!\w)@\w")
_COVERAGE = re.compile(rf"\b(?:how many (?:{_STATE} )?{_MAILBOX}|{_MAILBOX} counts?|"
                       r"(?:inbox|mailbox|email) (?:help|access)|"
                       r"cu[aá]nt[ao]s (?:buzones|cuentas de correo))\b",re.I)


def _team(text):
    return bool(_TEAM.search(text) or len(_ADDRESSEE.findall(text))>1)




def survey(text):
    if not _ACCOUNT.search(text):
        return False
    team=_team(text)
    personal=_MEMBER_ACCOUNT.search(text)
    # Product work stays valid for one or many assignees. Only an explicit
    # request to collect people's account states overrides a product reference.
    if _PRODUCT.search(text):
        return bool(team and _ASK_PEOPLE.search(text) and personal)
    if not team and _HELP.search(text):
        return False
    return bool(_INVENTORY.search(text) or personal or team and _COVERAGE.search(text))


def record_support(db, context, recipient, sent):
    """Retain the provenance of a direct response even after the account is fixed."""
    if recipient in context.get("email_followup",{}):
        db.execute("""CREATE TABLE IF NOT EXISTS org_mail_support(
                      event_id INTEGER PRIMARY KEY REFERENCES org_events(id))""")
        db.execute("INSERT INTO org_mail_support VALUES(?)",(sent,))


def _access_request(text):
    # A request to review a provider's code, email or draft is not a new grant.
    provider=_PROVIDER.search(text)
    if not provider:
        return False
    return bool(_ACCESS.search(text) or _GRANT.search(text) and _PERMISSION.search(text)
        or re.search(r"\b(?:add|agregar) (?:an? |the |un |una )?$",text[:provider.start()],re.I)
        and not _PRODUCT.search(text))
