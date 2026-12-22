"""Construct the first assembled team's image inside the workspace writer.

Only the stock empty schema touches a temporary file. Copy identities, settings
and settlement information into a separate in-memory database. Never edit the
source, even to upgrade it. The caller places the applicants before publishing.
"""
from contextlib import closing
from hashlib import sha256
import re

from . import org_cost_sources, org_store as store, pg_workspace


# Every hold names a class of work, never a person, a key or a private payload.
# Unpriced but final attempts can be carried. A worker still reconciling a
# remote write must retain its original request, evidence and destination.
_HOLDS = (
    ("turns", "status IN ('preparing','working') OR "
     "(charged AND finished_at IS NULL AND deadline>:now)", "a pending model call"),
    ("calls", "status IN ('opening','live') AND expires>:now AND "
     "(channel!='Studio call' OR coalesce(last_ping,start)>=:now-120)", "a live call"),
    ("attendance", "(expires>:now AND state NOT IN ('held','out')) OR "
     "(bot!='' AND cleanup_until>:now)", "an active Meet visit"),
    ("sessions", "state NOT IN ('completed','cancelled','failed','limit','rejected','unresolved')",
     "a pending managed task"),
    ("grant_claims", "outcome='pending'", "an outstanding permission claim"),
    ("service_requests", "state IN ('queued','dispatch','unknown')", "a pending service request"),
    ("operations", "state IN ('queued','dispatch','attention','unknown')", "a pending server change"),
    ("mail_requests", "1", "an inbox request"),
    # A provider choice is already queued before cloud_mail reserves a request.
    ("enrollment", """EXISTS (SELECT 1 FROM org_members m JOIN org_mail_pool p
         ON lower(org_enrollment.plan)=p.provider AND p.enabled=1
         WHERE m.active AND m.id=org_enrollment.member_id
         AND (instr(p.provider,':')=0 OR substr(p.provider,instr(p.provider,':')+1)=m.id)
         AND NOT EXISTS (SELECT 1 FROM org_accounts a WHERE a.member_id=m.id AND a.channel='email'))""",
     "a queued inbox setup"),
    ("agent_signup", "status IN ('queued','registering','attaching','verifying','unknown')", "an inbox registration"),
    ("mail_outbox", "status NOT IN ('accepted','failed','cancelled')", "an unconfirmed email"),
    ("public_attempts", "ended IS NULL OR status='unknown'", "a public account request"),
    ("public_posts", "state NOT IN ('review','declined','held','rejected')", "a publication with retained evidence"),
    ("case_threads", "status='uncertain' OR reply_url!=''", "a support reply with retained evidence"),
    ("channel_jobs", "state IN ('approved','checking','uploading','processing','sending','unknown','accepted')",
     "an outstanding publication"),
    ("portable_operations", "state='unknown'", "an unconfirmed transfer"),
    ("coding", "status IN ('queued','working','testing','submitting','uncertain','opened')", "an engineering job"),
    ("improve_jobs", "created_at>:now-86400", "the daily engineering allowance"),
    ("drafts", "state IN ('queued','dispatch','unknown','unresolved','draft','open')", "an outstanding draft"),
    ("response_steps", "status IN ('creating','poll')", "a background response"),
    ("compute", "state IN ('queued','running')", "a pending calculation"),
    ("rentals", "until>:now AND state NOT IN ('declined','released')", "an active rental"),
    ("study_expenses", "1", "a study with linked billing evidence"),
    # A pre-migration image may not yet have indexed these invoices.
    ("study_samples", "study IN (SELECT id FROM org_studies WHERE source!='simulation')",
     "a study with linked billing evidence"),
    ("study_costs", "study IN (SELECT id FROM org_studies WHERE source!='simulation')",
     "a study with linked billing evidence"),
    ("arrival_mail", "1", "an existing member exchange"),
)


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def check(db, now):
    """Read-only preflight. Repeat under the activation lock after enrollment."""
    if store.settings(db)["enabled"]:
        raise store.Conflict("Stop the team before forming a new one.")
    tables = _tables(db)
    for name, condition, reason in _HOLDS:
        table = "org_" + name
        if table in tables and db.execute(
                f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1", {"now": now}).fetchone():
            raise store.Conflict(f"Keep this workspace intact. Review {reason} before forming the team.")


# The remaining rolling limits read these tables directly. Preserve their
# original IDs and the paths frozen by the owner. Never recalculate a grant
# against the new reporting line or transfer an inbox to a successor.
_KEEP = """
reserved_names decision_policy api_capacity pod_settings repositories
enrollment_policy mail_pool mail_optouts agent_signup calendar_poll attendance
cache_usage pending_sends route_uses primary_uses primary_attempts provider_receipts
cost_usage cost_receipts session_policy voice_usage grants grant_members grant_claims
managed_grants grant_pauses compute_policy rentals server_observations
public_accounts channels portable_space
private_records private_index personal_accounts app_preferences app_installations
""".split()

# Recreate the empty companions of lazily installed features as well. Their
# presence is tested as a group by the corresponding read paths.
_EMPTY = """
spoken voice_tools member_stores session_lookups provider_wait mail_contacts compute_hosts
candidates
public_posts public_samples public_questions public_briefs public_excerpts
channel_consent skills skill_versions skill_decisions skill_sessions skill_outputs
studies study_samples study_costs study_history study_expenses
""".split()

# SQL expressions, not old row images. In particular, a removed note is an
# invisible source, whereas NULL would expose a previous task as a fresh result.
_PROJECT = {
    # Keep idempotency across a clean start, without old result bodies or
    # a change of actor. A past success remains a success with no answer.
    "app_results": dict(summary="''", data="'null'", state="CASE state WHEN 'succeeded' THEN 'withheld' ELSE state END"),
    "turns": dict(result="''"),
    "receipts": dict(digest="''", response="'{}'"),
    "cost_outcomes": dict(withdrawn="coalesce(withdrawn,:now)"),
    # Inbound adapters replay their boundary second. Once we erase previews,
    # the old source-ID deduplication rows will no longer screen that replay.
    "accounts": dict(lease="NULL", deadline="0", cursor="""max(cursor,coalesce((
         SELECT min(:now+1,max(n.at)+1) FROM org_notifications n
         WHERE n.member_id=org_accounts.member_id AND n.channel=org_accounts.channel),0))"""),
    "calls": dict(dm_cursor="0"),
    "sessions": dict(title="''", brief="''", answer="''", token="''", event_id="0", note="-1",
                     verify="CASE WHEN trim(verify)!='' THEN 'retired' ELSE '' END"),
    "compute": dict(purpose="''", program="''", fingerprint="''", output="''", feedback="''",
                    inputs="'[]'", note="-1"),
    "servers": dict(notice="0", missing_notice="0"),
    "operations": dict(plan="'{}'", reason="''", receipt="'{}'", resolution="'{}'"),
    "service_requests": dict(question="NULL", role="''", plan="''", response="NULL",
                             work="NULL", report="NULL", notice="NULL"),
    "mail_outbox": dict(subject="''", body="''", issue="''", choice="''", invitation="''", contact="NULL"),
    "public_attempts": dict(job="NULL"),
    "channel_jobs": dict(data="'{}'", media="NULL", counters="NULL",
                         state="CASE WHEN state='draft' THEN 'held' ELSE state END"),
    # Publication idempotency includes the workspace ID, never the grant
    # revision. Retain it while revoking bindings and erasing shared material.
    "portable_access": dict(kinds="'[]'", expires="0", revision="revision+1"),
    "portable_operations": dict(material="''", receipt="CASE WHEN kind='publication' THEN receipt ELSE '{}' END",
                                state="CASE WHEN state='shared' THEN 'withdrawn' ELSE state END"),
    "skill_trials": dict(skill="0", inputs="'[]'", expected="NULL", observed="NULL",
                         timings="'[]'", artifact="''", baseline="NULL"),
    "improve_grant": dict(reconsider="0"),
}


def _schema(old, db, tables):
    # DDL originates in Studio modules. Restrict both object type and owner
    # table, execute one statement at a time, and never import old triggers.
    arrivals = {t for t in tables if re.fullmatch("org_assembly|org_arrivals?(?:_[a-z0-9_]+)?", t)}
    carry = ({"org_"+name for name in (*_KEEP, *_PROJECT)} & tables) | arrivals
    extra = (carry | {"org_"+name for name in _EMPTY}) - _tables(db)
    for name, table, sql in old.execute("""SELECT name,tbl_name,sql FROM sqlite_master
            WHERE type IN ('table','index') AND sql IS NOT NULL ORDER BY type DESC"""):
        if table in extra and re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", name):
            db.execute(sql)
    return carry


def _copy(old, db, table, now):
    changes = _PROJECT.get(table[4:], {})
    columns = [r[1] for r in old.execute(f"PRAGMA table_info({table})")]
    names = ['"' + c.replace('"','""') + '"' for c in columns]
    projection = ",".join(changes.get(c, name) for c,name in zip(columns,names))
    condition = ""
    if table == "org_reserved_names" and "org_people" in _tables(old):
        # No human room grants or their display-name reservations migrate.
        condition = " WHERE name_key NOT IN (SELECT name_key FROM org_people)"
    if table == "org_app_preferences":
        # Only the owner's account persists. Event numbers restart from an empty feed.
        condition = " WHERE actor='owner'"
        settings = {"floor": "0"}
        if "org_app_follows" in _tables(old):
            # The new workspace has none of the former private feed. Keep
            # pins and opt-outs, but require a fresh choice of baseline.
            settings["subscribed"] = """CASE WHEN app IN (
                SELECT app FROM org_app_follows WHERE actor='owner') THEN 0 ELSE subscribed END"""
        projection = ",".join(settings.get(c, name) for c, name in zip(columns, names))
    if table in ("org_accounts","org_pod_settings"):
        actor = "member_id" if table == "org_accounts" else "actor"
        condition = f""" WHERE {actor} IN (SELECT id FROM org_members WHERE active
                          AND id NOT IN (SELECT member_id FROM org_reading))"""
        if table == "org_accounts":
            condition += " AND checked_at IS NOT NULL"
    rows = old.execute(f"SELECT {projection} FROM {table}{condition}", {"now": now})
    db.executemany(f"INSERT INTO {table}({','.join(names)}) VALUES({','.join('?' for _ in names)})", rows)


def _roster(old, db, now):
    db.execute("DELETE FROM org_minds")
    db.execute("DELETE FROM org_members")
    db.execute("DELETE FROM org_reserved_names")
    # Preserve retired IDs only as non-participating accounting principals.
    # A simulated reader must never become an employee as a result of reset.
    db.executemany("INSERT INTO org_members VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", old.execute("""
        WITH people AS (SELECT *,active AND id NOT IN (SELECT member_id FROM org_reading) AS eligible
                        FROM org_members)
        SELECT id,parent_id,sector,rank,name,CASE WHEN eligible THEN role ELSE '' END,
               CASE WHEN eligible THEN region ELSE '' END,CASE WHEN eligible THEN personality ELSE '' END,
               CASE WHEN eligible THEN interests ELSE '' END,eligible,created_at,
               CASE WHEN NOT eligible THEN coalesce(retired_at,?) END,''
        FROM people""", (now,)))
    db.execute("INSERT INTO org_minds(id) SELECT id FROM org_members")
    from . import org_portraits
    org_portraits.preserve(db, original=old)
    # Formation revalidates the version and roster in this private image,
    # then advances the version before it can become visible to readers.
    ctl = dict(store.settings(old),now=now)
    db.execute("""UPDATE org_control SET goal=:goal,budget=:budget,reserve=:reserve,staffing=:staffing,
               testnet=:testnet,version=:version,epoch=:epoch,stopped_at=:now WHERE id=1""",ctl)


_NUMBERED = ("org_events", "org_work", "org_notes", "org_cases", "org_coding",
             "org_projects", "org_chat_groups", "org_studies", "org_notifications",
             "org_mail_contacts", "org_mail_outbox", "org_public_posts", "org_personal_accounts",
             "org_candidates", "org_skills", "org_task_link_ops")


def activity(db):
    """Identify newly saved material without including it in a preview or model input."""
    tables = _tables(db)
    latest = [db.execute(f"SELECT coalesce(max(id),0) FROM {table}").fetchone()[0]
              if table in tables else 0 for table in _NUMBERED]
    # Phone and Meet conversations do not need a chat event. Spoken lines
    # and explicit work receipts can arrive in either order, or on their own.
    for table in ("org_spoken", "org_voice_tools"):
        latest.append(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if table in tables else 0)
    if "org_calculation_checks" in tables:
        # The owner can correct a check without a new work revision or event.
        # New author runs already change org_work. Importing historical
        # receipts must leave an earlier preview usable on the first writer.
        check = db.execute("SELECT max(id) FROM org_calculation_checks WHERE method='owner'").fetchone()[0]
        if check:
            latest.append(["calculation", check])
    if "org_people_channels" in tables:
        # Membership edits create no chat event. Protect changes made after
        # a clean-start approval without including any address in the stamp.
        latest.append([tuple(r) for r in db.execute("""SELECT c.group_id,c.person,g.revision
            FROM org_people_channels c JOIN org_chat_groups g ON g.id=c.group_id
            ORDER BY c.group_id,c.person""")])
    if "org_app_cards" in tables:
        latest.append(["card", db.execute("SELECT max(seq) FROM org_app_cards").fetchone()[0]])
    if "org_app_results" in tables:
        latest.append(["apps", *db.execute("""SELECT max(id),sum(state='unconfirmed')
            FROM org_app_results""").fetchone()])
    return sha256(store.compact(latest).encode()).hexdigest()


def _identifiers(old, db, tables):
    # Empty tables normally issue rowid 1 again. Never let a stale link or a
    # prior contact permission, invoice or worker receipt name a different item.
    prior = dict(old.execute("SELECT name,seq FROM sqlite_sequence"))
    for table in _NUMBERED:
        if table not in tables:
            continue
        high = max(prior.get(table,0), old.execute(f"SELECT coalesce(max(id),0) FROM {table}").fetchone()[0])
        if not high:
            continue
        schema, *objects = [s for s, in db.execute("""SELECT sql FROM sqlite_master
            WHERE tbl_name=? AND sql IS NOT NULL ORDER BY type!='table'""", (table,))]
        if "AUTOINCREMENT" not in schema:
            # Empty canonical tables only. Recreate all managed indexes and
            # simulated-reader triggers, never triggers from the old image.
            definition = schema.replace("id INTEGER PRIMARY KEY", "id INTEGER PRIMARY KEY AUTOINCREMENT",1)
            if schema == definition:
                raise store.Conflict("Check the workspace record format before forming the team.")
            db.execute(f"DROP TABLE {table}")
            db.execute(definition)
            for sql in objects:
                db.execute(sql)
        db.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
        db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", (table,high))


def build(old, now):
    """Return a new stopped SQLite image. The caller owns the atomic swap."""
    check(old, now)
    with closing(store.connect(":memory:")) as db:
        db.deserialize(pg_workspace._bootstrap(None))
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        db.execute("PRAGMA defer_foreign_keys=ON")
        tables = _tables(old)
        carry = _schema(old, db, tables)
        _identifiers(old, db, tables)
        _roster(old, db, now)
        from . import org_team_plan
        org_team_plan.replace(db, org_team_plan.planned(old), initial=True)
        for table in sorted(carry):
            _copy(old, db, table, now)
        if "org_session_policy" in carry:
            from . import org_sessions
            org_sessions.install(db)  # New, empty steering, review and research queues.
        if "org_public_accounts" in carry:
            from . import org_public_support
            db.execute(org_public_support.REOPEN)
        if "org_calendar_poll" in carry:
            db.execute("UPDATE org_calendar_poll SET generation=generation+1")
        if "org_server_observations" in carry:
            db.execute("UPDATE org_server_observations SET generation=generation+1")
        if "org_calls" in carry:
            db.execute("""UPDATE org_calls SET status='interrupted',finished=?
                          WHERE status IN ('opening','live')""", (now,))
        org_cost_sources.recover(db)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise store.Conflict("The workspace has unresolved links. Review them before forming the team.")
        db.commit()
        return db.serialize()
