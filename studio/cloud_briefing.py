"""A short owner briefing. The shared dashboard remains metadata-only."""
import re
import time
from itertools import islice
from . import org_chat, org_decisions, org_operations, org_store, org_storyboard


def _writing_limits(db,now):
    """One unresolved length rejection per member, with no model-written text."""
    if not db.table_exists("org_work_lengths"):
        return
    for row in db.execute("""SELECT t.id,t.member_id,t.finished_at,w.field,w.measured,w.maximum
          FROM org_work_lengths w JOIN org_turns t ON t.id=w.turn
          JOIN org_members m ON m.id=t.member_id AND m.active=1
          WHERE t.finished_at>%s AND NOT EXISTS (SELECT 1 FROM org_turns r WHERE r.member_id=t.member_id
          AND r.id>t.id AND (r.status='completed' OR (r.status='failed' AND r.charged=1)))
          ORDER BY t.id DESC LIMIT 8""",(now-org_store.DAY,)):
        excess=row["measured"]-row["maximum"]
        unit="character" if excess==1 else "characters"
        title=(f"The {row['field']} exceeds {row['maximum']} characters. "
               f"Received {row['measured']} characters. Remove {excess} {unit}.")
        yield dict(id=row["id"],title=title,lead_id=row["member_id"],status="blocked",
                   category="Turn",updated_at=row["finished_at"])


def _projects(db, now, page):
    """Read one exact ordered project page plus its lookahead."""
    size = 60
    # Page the exact priority order before resolving display-only attachments.
    rows = db.execute("""SELECT p.id,p.title,p.lead_id,p.status,p.updated_at,p.revision,p.work_id,
          (SELECT w.id FROM org_work w WHERE w.id=p.work_id AND w.kind='storyboard') AS storyboard
          FROM (SELECT id,title,lead_id,status,updated_at,last_update AS revision,work_id,
               status='blocked' AS blocked,status IN ('done','paused') AS closed
               FROM org_projects ORDER BY blocked DESC,closed,updated_at DESC,id DESC
               LIMIT %s OFFSET %s) p
          ORDER BY p.blocked DESC,p.closed,p.updated_at DESC,p.id DESC""",(size+1,(page-1)*size)).fetchall()
    return [dict(row) for row in rows[:size]],len(rows)>size


def read(swarm, now=None, *, kind="", page=1, project_page=None):
    now=int(time.time()) if now is None else now
    with org_store.database(swarm.db_path) as db:
        cards=list(_writing_limits(db,now))
        cards.extend(org_operations.owner_notices(db))
        decisions,owner_wait=org_decisions.owner_board(db,now)
        cards.extend(decisions)
        projects,more_projects = _projects(db,now,project_page or page)
        for row in projects:
            row.pop("work_id")
            if work:=row.pop("storyboard"):
                try:
                    info=org_storyboard.details(db,now,row["id"],work)["media"]
                    row["media_revision"]=[info["pin"],info["review_id"]]
                except (ValueError,TypeError):
                    row["media_revision"]=[]
            cards.append(dict(row,category="Project"))
        cases=db.execute("""SELECT c.id,c.title,c.lead_id,c.status,c.updated_at,c.revision FROM org_cases c
            ORDER BY c.status='answered',c.updated_at DESC,c.id DESC LIMIT 40""")
        cards.extend(dict(r,category="Case") for r in cases)
        inbox=org_chat.index(db,now,kind=kind,page=page)
        threads=[{k:row[k] for k in ("thread","preview","created_at","title","revision","unread",
                                     "stale","archived","concluded") if k in row}
                 for row in inbox["items"]]
        cards.sort(key=lambda r:(not r.get("browser"),r["category"]!="RPC rollout",r["category"]!="Decision",
                                not r.get("review"),r["status"]!="blocked",
                                r["status"] in ("done","paused","answered","accepted","historical","cancelled","completed"),
                                -r["updated_at"]))
        return dict(items=cards,threads=threads,owner_wait=owner_wait,
                    retired=inbox["retired"],more_threads=inbox["more"],
                    more_projects=more_projects,
                    stale_groups=inbox["stale_groups"],archived_groups=inbox["archived_groups"])


def _update_work(db,now,links,*,detail=False,limit=None):
    """Only the exact current revision explicitly attached to a private owner update."""
    if not links:
        return {}
    rows=db.execute("""SELECT e.id AS message,w.id,w.version,w.title,w.kind,
            CASE WHEN %s THEN w.body END AS body
        FROM org_events e JOIN org_chat_log l ON l.event_id=e.id AND l.thread='dm:'||e.member_id
        JOIN org_chat_update_work u ON u.message=e.id
        JOIN org_work w ON w.id=u.work_id AND w.member_id=e.member_id
        WHERE e.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
          AND NOT EXISTS (SELECT 1 FROM org_simulated_events s WHERE s.id=e.id)
          AND NOT EXISTS (SELECT 1 FROM org_simulated_work s WHERE s.id=w.id)
          AND NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version)""",
        (detail,org_store.compact(list(links)))).fetchall()
    fields=("id","version","title","body") if detail else ("id","version","title")
    if limit is not None:
        # A shelf needs only its first visible attachments and lookahead.
        order={message:i for i,message in enumerate(links)}
        rows.sort(key=lambda row:order[row["message"]])
    visible=((r["message"],{key:r[key] for key in fields}) for r in rows
             if r["kind"]!="storyboard" or org_storyboard.review_flags(db,r["id"]).get("media_review")!="held")
    return dict(islice(visible,limit))


def update_attachments(db,now,items,*,limit=None):
    """Chat history already masks held messages. Keep full briefs out of polling responses."""
    pending=org_chat.update_work(db,[m["id"] for m in items if not m.get("held") and not m.get("simulated")])
    if limit is not None:
        pending={m["id"]:pending[m["id"]] for m in items if m["id"] in pending}
    available=_update_work(db,now,pending,limit=limit)
    for item in items:
        if item["id"] not in pending:
            continue
        if item["id"] in available:
            item["work"]=available[item["id"]]
            if limit is not None:
                limit-=1
                if limit==0:
                    break
        else:
            item["work_unavailable"]=True


def details(swarm,item,now=None):
    """Resolve the current owner-visible brief on demand. Never return raw work inputs."""
    match = re.fullmatch(r"(project|case|decision|update):([1-9][0-9]{0,17})",item)
    if not match:
        raise ValueError("Choose a project or case.")
    kind,key = match[1],int(match[2])
    now = int(time.time()) if now is None else now
    with org_store.database(swarm.db_path) as db:
        if kind=="update":
            if not org_chat._held(db,now,[key]):
                work=_update_work(db,now,org_chat.update_work(db,[key]),detail=True).get(key)
                if work:
                    return dict(message_id=key,work=work)
            raise org_store.Conflict("This attachment is no longer available. Refresh the conversation.")
        if kind=="decision":
            decision=next(org_decisions.owner_requests(db,now,key),None)
            if decision:
                if decision["work_id"]:
                    decision["work"]=dict(db.execute("SELECT title,body FROM org_work WHERE id=%s",
                                                     (decision["work_id"],)).fetchone())
                return decision
        elif kind=="case":
            row = db.execute("""SELECT id,title,lead_id,updated_at,revision,status,criteria,next_action,
                    due_at,decision,evidence FROM org_cases c WHERE c.id=%s""",(key,)).fetchone()
            if row:
                return dict(row)
        else:
            row = db.execute("""SELECT p.id,p.title,p.lead_id,p.manager_id,p.updated_at,p.status,
                    p.body,p.blocker,p.work_id,p.last_update AS revision,u.body AS latest,u.member_id AS updated_by
                    FROM org_projects p LEFT JOIN org_project_updates u
                      ON u.id=p.last_update AND u.project_id=p.id
                    WHERE p.id=%s""",(key,)).fetchone()
            if row:
                detail = dict(row)
                work = detail.pop("work_id")
                if work:
                    result = db.execute("""SELECT w.id,w.title,w.body,w.version,w.ok,w.kind FROM org_work w
                         WHERE w.id=%s AND NOT EXISTS (SELECT 1 FROM org_simulated_work s WHERE s.id=w.id)""",
                         (work,)).fetchone()
                    if result:
                        if result["kind"]=="storyboard":
                            try:
                                media=org_storyboard.details(db,now,key,work)
                                detail["work"]=dict(result,**media)
                            except (ValueError,TypeError):
                                detail["work_notice"]=(
                                    "This storyboard is out of date. Ask the lead to attach the current revision."
                                    if org_storyboard.stale(db,work) else
                                    "The storyboard changed or is no longer available.")
                        else:
                            detail["work"]={k:result[k] for k in result.keys() if k!="kind"}
                        from . import org_projects, org_signoffs
                        if not org_projects.confirmed(db,key,work):
                            detail["unconfirmed_work"] = True
                        if follow:=org_signoffs.next_action(db,detail,detail.get("work")):
                            detail["reconfirmation"] = follow
                return detail
    raise org_store.Conflict("That item is no longer available. Refresh Work.")


def owner_history(db,now,thread,before,*,apps,root=None):
    """Enrich a single owner-authorized history page in its caller's read transaction."""
    from . import cloud_chat_edits, org_worklog
    page=org_chat.history(db,now,thread,before,owner=True,root=root,owner_display=cloud_chat_edits.annotate)
    items=[page["root"],*page["items"]] if "root" in page else page["items"]
    if thread.startswith("dm:"):
        from . import org_meet_chat
        org_meet_chat.annotate(db,now,thread[3:],page["items"])
    update_attachments(db,now,items)
    org_worklog.annotate(db,now,thread,items)
    if apps:
        from . import org_app_chat
        org_app_chat.decorate(db,now,apps,"owner",items)
    return page,items,[m["id"] for m in items if not m.get("held")]


def owner_post(item, *, direct=False):
    """Both owner history endpoints expose the same authorized amendment links."""
    keys=("id","member_id","body","created_at","held","kind","reply","answers","media","simulated","subject",
          "work","work_unavailable","meet_delivery","tasks","app_card","supersedes","superseded_by","superseded",
          "edit","editable","unread" if direct else "discussion")
    result={k:item[k] for k in keys if k in item}
    if item.get("inferred"):
        result["inferred"]=True
    return result


def conversation(swarm,thread,before,root=None):
    with org_store.database(swarm.db_path) as db:
        page,items,visible=owner_history(db,int(time.time()),thread,before,root=root,
            apps=getattr(swarm,"org_apps",None))
        if pool := getattr(swarm.db_path,"pool",None):
            from . import cloud_media
            cloud_media.describe(pool,items)
        def project(item):
            result=owner_post(item)
            return result
        result=dict(thread=thread,before=page["before"],group=page["group"],**page["owner"],
                    items=[project(item) for item in page["items"]])
        if "root" in page:
            result["root"]=project(page["root"])
        if page["group"]:
            from . import cloud_people
            cloud_people.audience(db,result,items)
        return result
