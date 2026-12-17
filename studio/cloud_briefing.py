"""A short owner briefing. The shared dashboard remains metadata-only."""
import re
import time
from . import org_chat, org_lineage, org_store


def _writing_limits(db,now):
    """One unresolved length rejection per member, with no model-written text."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_work_lengths'").fetchone():
        return
    for row in db.execute("""SELECT t.id,t.member_id,t.finished_at,w.field,w.measured,w.maximum
          FROM org_work_lengths w JOIN org_turns t ON t.id=w.turn
          JOIN org_members m ON m.id=t.member_id AND m.active
          WHERE t.finished_at>? AND NOT EXISTS (SELECT 1 FROM org_turns r WHERE r.member_id=t.member_id
          AND r.id>t.id AND (r.status='completed' OR (r.status='failed' AND r.charged)))
          ORDER BY t.id DESC LIMIT 8""",(now-org_store.DAY,)):
        excess=row["measured"]-row["maximum"]
        unit="character" if excess==1 else "characters"
        title=(f"The {row['field']} exceeds {row['maximum']} characters. "
               f"Received {row['measured']} characters. Remove {excess} {unit}.")
        yield dict(id=row["id"],title=title,lead_id=row["member_id"],status="blocked",
                   category="Turn",updated_at=row["finished_at"])


def read(swarm, now=None, *, kind="", page=1):
    now=int(time.time()) if now is None else now
    with org_store.database(swarm.db_path) as db:
        cards=list(_writing_limits(db,now))
        # Keep withdrawn source text and its derivatives out of the briefing.
        rows=[dict(r) for r in db.execute("""SELECT p.id,p.title,p.lead_id,p.status,p.updated_at,p.last_update AS revision
              FROM org_projects p WHERE NOT EXISTS
              (SELECT 1 FROM org_briefs_workflow b WHERE b.project_id=p.id)
              ORDER BY p.status='blocked' DESC,p.status IN ('done','paused'),p.updated_at DESC,p.id DESC LIMIT 60""")]
        for row in org_lineage.Inputs().projects(db,now,rows):
            cards.append(dict(row,category="Project"))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_cloud_jobs'").fetchone():
            from . import cloud_engineering
            repos=cloud_engineering._repositories(db)
            for data in db.execute("""SELECT j.id FROM org_coding j JOIN org_cloud_jobs h ON h.job_id=j.id
                WHERE j.id=(SELECT max(n.id) FROM org_coding n WHERE n.case_id=j.case_id)
                ORDER BY j.status='ready' DESC,j.status IN ('accepted','cancelled'),j.id DESC LIMIT 40"""):
                rows=cloud_engineering._rows(db,job=data["id"])
                if not rows:
                    continue
                rec=cloud_engineering._job(db,rows[0],repos)
                cards.append(dict(id=rec["id"],case_id=rec["case_id"],title=rec["title"],lead_id=rows[0]["engineer_id"],
                    status=rec["status"] if rec["current"] else "historical",category="Patch",
                    updated_at=rec["updated_at"],review=bool(rec["reviewable"] and rec["current"])))
        cases=db.execute("""SELECT c.id,c.title,c.lead_id,c.status,c.updated_at,c.revision FROM org_cases c
            WHERE NOT EXISTS(SELECT 1 FROM org_coding j WHERE j.case_id=c.id)
            ORDER BY c.status='answered',c.updated_at DESC,c.id DESC LIMIT 40""")
        cards.extend(dict(r,category="Case") for r in cases)
        from . import org_sessions
        cards.extend(org_sessions.cards(db,now))
        inbox=org_chat.index(db,now,kind=kind,page=page)
        threads=[{k:row[k] for k in ("thread","preview","created_at","title","revision","unread",
                                     "stale","archived","concluded") if k in row}
                 for row in inbox["items"]]
        cards.sort(key=lambda r:(not r.get("browser"),not r.get("review"),r["status"]!="blocked",
                                r["status"] in ("done","paused","answered","accepted","historical","cancelled","completed"),
                                -r["updated_at"]))
        return dict(items=cards,threads=threads,retired=inbox["retired"],more_threads=inbox["more"],
                    stale_groups=inbox["stale_groups"],archived_groups=inbox["archived_groups"])


def details(swarm,item,now=None):
    """Resolve the current owner-visible brief on demand. Never return raw work inputs."""
    match = re.fullmatch(r"(project|case):([1-9][0-9]{0,17})",item)
    if not match:
        raise ValueError("Choose a project or case.")
    kind,key = match[1],int(match[2])
    now = int(time.time()) if now is None else now
    with org_store.database(swarm.db_path) as db:
        if kind=="case":
            row = db.execute("""SELECT id,title,lead_id,updated_at,revision,status,criteria,next_action,
                    due_at,decision,evidence FROM org_cases c WHERE c.id=?
                    AND NOT EXISTS (SELECT 1 FROM org_coding j WHERE j.case_id=c.id)""",(key,)).fetchone()
            if row:
                return dict(row)
        else:
            row = db.execute("""SELECT p.id,p.title,p.lead_id,p.manager_id,p.updated_at,p.status,
                    p.body,p.blocker,p.work_id,p.last_update AS revision,u.body AS latest,u.member_id AS updated_by
                    FROM org_projects p LEFT JOIN org_project_updates u
                      ON u.id=p.last_update AND u.project_id=p.id
                    WHERE p.id=? AND NOT EXISTS
                      (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)""",(key,)).fetchone()
            inputs = org_lineage.Inputs()
            if row and inputs.projects(db,now,[row]):
                detail = dict(row)
                work = detail.pop("work_id")
                if work and not inputs.filter(db,now,"work",[work]):
                    result = db.execute("""SELECT w.id,w.title,w.body,w.version,w.ok FROM org_work w
                         WHERE w.id=? AND NOT EXISTS (SELECT 1 FROM org_simulated_work s WHERE s.id=w.id)""",
                         (work,)).fetchone()
                    if result:
                        detail["work"] = dict(result)
                return detail
    raise org_store.Conflict("That item is no longer available. Refresh Work.")


def conversation(swarm,thread,before):
    from . import org_steering
    with org_store.database(swarm.db_path) as db:
        page=org_chat.history(db,int(time.time()),thread,before)
        steering=org_steering.receipts(db,[m["id"] for m in page["items"] if not m.get("held")])
        if pool := getattr(swarm.db_path,"pool",None):
            from . import cloud_media
            cloud_media.describe(pool,page["items"])
        keys=("id","member_id","body","created_at","held","kind","reply","answers","media","simulated","subject")
        return dict(thread=thread,before=page["before"],group=page["group"],**org_chat.suggestion(db,page,before),
                    items=[{**{k:item[k] for k in keys if k in item},
                            **({"direction":steering[item["id"]]} if item["id"] in steering else {})}
                           for item in page["items"]])
