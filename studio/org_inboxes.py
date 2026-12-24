"""Historical central inbox metadata; ordinary provider access is actor-local."""

import re

from .org_store import DAY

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
_PROVIDERS = ("botsinbox", "agentmail")
_MANAGER_HELP = "Manager help requested."


def provider_name(slot):
    """A bare service is shared. A qualified slot belongs to exactly one stable member ID."""
    if isinstance(slot,str):
        name,sep,actor=slot.partition(":")
        if name in _PROVIDERS and (not sep or re.fullmatch(r"[a-z0-9_.-]{1,128}",actor)):
            return name


def pending_invite(db, actor, now):
    """Check again after acknowledging the exact items shown on this turn."""
    return db.execute("""SELECT 1 FROM org_notifications WHERE member_id=? AND channel='email'
                         AND calendar=1 AND seen_at IS NULL AND at>=? LIMIT 1""",
                      (actor,now-30*DAY)).fetchone() is not None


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
