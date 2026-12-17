"""A short owner briefing. The shared dashboard remains metadata-only."""
import time
from . import org_chat, org_lineage, org_store


def read(swarm, now=None, *, kind="", page=1):
    now=int(time.time()) if now is None else now
    with org_store.database(swarm.db_path) as db:
        cards=[]
        # Keep withdrawn source text and its derivatives out of the briefing.
        rows=[dict(r) for r in db.execute("""SELECT p.id,p.title,p.lead_id,p.status,p.updated_at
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
        cases=db.execute("""SELECT c.id,c.title,c.lead_id,c.status,c.updated_at FROM org_cases c
            WHERE NOT EXISTS(SELECT 1 FROM org_coding j WHERE j.case_id=c.id)
            ORDER BY c.status='answered',c.updated_at DESC,c.id DESC LIMIT 40""")
        cards.extend(dict(r,category="Case") for r in cases)
        from . import org_sessions
        cards.extend(org_sessions.cards(db,now))
        inbox=org_chat.index(db,now,kind=kind,page=page)
        threads=[{k:row[k] for k in ("thread","preview","created_at","title","revision","unread") if k in row}
                 for row in inbox["items"]]
        cards.sort(key=lambda r:(not r.get("browser"),not r.get("review"),r["status"]!="blocked",
                                r["status"] in ("done","paused","answered","accepted","historical","cancelled","completed"),
                                -r["updated_at"]))
        return dict(items=cards,threads=threads,retired=inbox["retired"],more_threads=inbox["more"])


def conversation(swarm,thread,before):
    from . import org_steering
    with org_store.database(swarm.db_path) as db:
        page=org_chat.history(db,int(time.time()),thread,before)
        steering=org_steering.receipts(db,[m["id"] for m in page["items"] if not m.get("held")])
        if pool := getattr(swarm.db_path,"pool",None):
            from . import cloud_media
            cloud_media.describe(pool,page["items"])
        keys=("id","member_id","body","created_at","held","kind","reply","media")
        return dict(thread=thread,before=page["before"],group=page["group"],
                    items=[{**{k:item[k] for k in keys if k in item},
                            **({"direction":steering[item["id"]]} if item["id"] in steering else {})}
                           for item in page["items"]])
