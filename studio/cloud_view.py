"""Read-only team overview. Never serialize or redact an owner dashboard."""

import time

from . import org_founder, org_portraits, org_roster, org_store


# Reports can double as private chat replies. Use the same visibility rule
# for last_at so a newer private reply or voice turn cannot bump it.
_SHARED_EVENT = """
    e.kind IN ('progress','waiting','blocked','work','interruption')
    AND e.peer_id IS NULL AND e.reply_to IS NULL AND e.attention=0
    AND NOT EXISTS (SELECT 1 FROM org_chat_log WHERE event_id=e.id)
    AND (e.work_id IS NULL OR NOT EXISTS (
        SELECT 1 FROM org_events r JOIN org_chat_log c ON c.event_id=r.id
        WHERE r.member_id=e.member_id AND r.id>e.id AND r.work_id=e.work_id))
    AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='event' AND ref=e.id)
    AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='work' AND ref=e.work_id)
"""


def _members(db, now):
    # The explicit IN predicate matches the active-turn partial index;
    # SQLite does not infer membership from the narrower equality alone.
    rows = db.execute(f"""
        SELECT m.id,m.name,m.role,m.sector,m.rank,m.parent_id AS manager_id,
            EXISTS (SELECT 1 FROM org_turns t
                WHERE t.member_id=m.id AND t.status IN ('preparing','working')
                  AND t.status='working' AND t.deadline>?
                  AND t.epoch=(SELECT epoch FROM org_control WHERE id=1 AND enabled)
                  AND (t.result='' OR t.result GLOB 'Org worker [1-8]')
                  AND NOT EXISTS (SELECT 1 FROM org_reasoning WHERE turn_id=t.id
                      AND reason IN ('Live spoken reply','Spoken public lookup','Engineering issue','Private reply'))
            ) AS working,
            (SELECT e.created_at FROM org_events e
                WHERE e.member_id=m.id AND {_SHARED_EVENT}
                ORDER BY e.id DESC LIMIT 1) AS last_at
        FROM {org_roster.active_source(db,"m")} WHERE m.active=1 ORDER BY m.rowid""", (now,))
    from . import org_sessions, org_compute
    working = set()
    if org_sessions.policy(db):
        working.update(r[0] for r in db.execute(
            """SELECT actor FROM org_sessions WHERE epoch=(SELECT epoch FROM org_control WHERE enabled) AND state='running' AND cancel=0
               AND started>?-CASE WHEN effort='persistent' THEN ? ELSE ? END""",
            (now,org_sessions.PERSISTENT_WINDOW,org_sessions.QUICK_WINDOW)))
    if org_compute.installed(db):
        working.update(r[0] for r in db.execute(
            "SELECT actor FROM org_compute WHERE epoch=(SELECT epoch FROM org_control WHERE enabled) AND state='running' AND deadline>?",(now,)))
    return [dict(row, working=bool(row["working"]) or row["id"] in working) for row in rows]


def snapshot(swarm, now=None, *, owner=False):
    """Return only roster and operational metadata from one integrated Studio snapshot."""
    now = int(time.time() if now is None else now)
    app_revision = None
    if not hasattr(swarm.db_path, "org_database") and not swarm.db_path.is_file():
        raise FileNotFoundError("Studio has not been initialized.")
    with org_store.database(swarm.db_path) as db:
        db.execute("PRAGMA query_only=ON")
        control = db.execute("SELECT enabled,version,budget,reserve FROM org_control WHERE id=1").fetchone()
        # Match the rolling allowance, without loading token counts or turn details.
        calls = db.execute("SELECT count(*) FROM org_turns WHERE charged=1 AND sent_at>?",
                           (now - org_store.DAY,)).fetchone()[0]
        pending = org_founder.pending(db)
        members = _members(db, now) if owner or not pending else []
        org_portraits.members(db, members)
        from . import org_team_plan
        departments = org_team_plan.planned(db) if owner else []
        if owner:
            owner_portrait = org_portraits.current(db, "owner")
            from . import cloud_presence, org_chat, org_arrival_mail, org_worklog, org_shared_work
            outside=org_arrival_mail.external(db,[m["id"] for m in members])
            has_outside=bool(outside) or org_arrival_mail.any_external(db)
            if has_outside:
                shared = org_shared_work.summary(db, org_store.settings(db))
                sharing = {key:shared[key] for key in ("enabled","goal","revision")}
            tasks=org_worklog.headlines(db,now)
            inbox=org_chat.inbox(db,now)
            if apps := getattr(swarm, "org_apps", None):
                # A built-in-only workspace still has personal settings. Its
                # refresh hint needs no chat scan, tool or provider lookup.
                from . import org_interactive
                if getattr(apps, "path", True) or org_interactive.available(db):
                    from . import org_app_chat
                    app_revision = org_app_chat.stamp(db, now, apps.read(), "owner", None)
                elif apps.native:
                    from . import org_apps
                    app_revision = org_apps.owner_preferences_stamp(db)
            signals = cloud_presence.read(db,now)
            reports = cloud_presence.reported(db,now)
            recent = dict(db.execute(f"""SELECT m.id,
                    (SELECT t.finished_at FROM org_turns t
                        WHERE t.member_id=m.id AND t.status IN ('completed','answered')
                        AND t.finished_at IS NOT NULL ORDER BY t.finished_at DESC LIMIT 1)
                    FROM {org_roster.active_source(db,"m")} WHERE m.active=1"""))
            for person in members:
                if person["id"] in tasks:
                    person["assignment"]=tasks[person["id"]]
                if person["id"] in outside:
                    person["independent"]=True
                    person["activity_status"] = {"state":"unknown"}
                if report := reports.get(person["id"]):
                    person["activity_status"] = report
                if last := recent.get(person["id"]):
                    person["last_turn"] = last
                if entries := signals.get(person["id"]):
                    person.update(working=True,live=entries)
        # Neither a project title nor a support case title is public by default.
        # Omit owner briefs, their derived projects and cases without public threads.
        projects = [dict(r) for r in db.execute("""
            SELECT p.id,'Project #'||p.id AS title,p.status,p.lead_id,p.updated_at
            FROM org_projects p
            WHERE NOT EXISTS (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='work' AND ref=p.work_id)
              AND NOT EXISTS (SELECT 1 FROM org_project_updates u JOIN org_brief_links l
                  ON l.family='update' AND l.ref=u.id WHERE u.project_id=p.id)
            ORDER BY p.updated_at DESC,p.id DESC LIMIT 30""")]
        cases = [dict(r) for r in db.execute("""
            SELECT c.id,'Case #'||c.id AS title,c.status,c.lead_id,c.updated_at
            FROM org_cases c WHERE EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=c.id)
            ORDER BY c.updated_at DESC,c.id DESC LIMIT 30""")]
        # Every active member's last_at uses the same exact visibility rule.
        # With no current shared event there is no feed to scan. A pending
        # founder's public roster is withheld, not evidence of an empty feed.
        activity = []
        if (pending and not owner) or any(p["last_at"] is not None for p in members):
            activity = [dict(r) for r in db.execute(f"""
                SELECT e.id,e.member_id,e.kind,e.created_at AS at
                FROM org_events e JOIN org_members m ON m.id=e.member_id
                WHERE m.active=1 AND {_SHARED_EVENT}
                ORDER BY e.id DESC LIMIT 24""")]
    return dict(now=now, enabled=bool(control["enabled"]), version=control["version"],
                **({"inbox":inbox, "owner_portrait":owner_portrait} if owner else {}),
                **({"app_revision":app_revision} if app_revision is not None else {}),
                **({"shared_work":sharing} if owner and has_outside else {}),
                **({"departments":departments} if departments else {}),
                **({"founder_pending":True} if owner and pending else {}),
                usage=dict(calls=calls, budget=control["budget"], reserve=control["reserve"]),
                members=members, projects=projects, cases=cases, activity=activity)
