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
