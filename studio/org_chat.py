"""Owner-visible conversations. The event log is the single copy of each message."""

import json
import re

from . import org_store as store
from .client_dialogue import MEMBER_ID as ID


SCHEMA = """
CREATE TABLE IF NOT EXISTS org_chat_groups(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, creator TEXT NOT NULL,
 created_at INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS org_chat_members(
 group_id INTEGER NOT NULL REFERENCES org_chat_groups(id),
 member_id TEXT NOT NULL REFERENCES org_members(id),
 joined_after INTEGER NOT NULL, seen INTEGER NOT NULL,
 PRIMARY KEY(group_id,member_id)
);
CREATE INDEX IF NOT EXISTS org_my_groups ON org_chat_members(member_id,group_id);
CREATE TABLE IF NOT EXISTS org_chat_log(
 event_id INTEGER PRIMARY KEY REFERENCES org_events(id), thread TEXT NOT NULL,
 inferred INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS org_chat_history ON org_chat_log(thread,event_id DESC);
CREATE TABLE IF NOT EXISTS org_chat_answers(
 report INTEGER NOT NULL REFERENCES org_events(id), message INTEGER NOT NULL REFERENCES org_events(id),
 PRIMARY KEY(report,message)
);
CREATE TABLE IF NOT EXISTS org_chat_seen(thread TEXT PRIMARY KEY, through INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS org_chat_origin(first_new INTEGER PRIMARY KEY);
"""
PAGE = 40


QUESTION = """
For follow_up suggest one short question the owner might ask next about your answer.
Use only what you wrote in this conversation and its language. No commands, approvals,
links or introductions. Up to 80 characters. Use an empty string if nothing useful fits.
This is an editable suggestion, never a message or instruction."""


def suggest(db,event,text):
    """Only keep a suggestion attached to the actual reply. Never index it as dialogue."""
    if not isinstance(text,str):
        return
    text=" ".join(text.split())
    if not text or len(text)>100 or "@" in text or "://" in text:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_suggestions(
       report INTEGER PRIMARY KEY REFERENCES org_events(id), question TEXT NOT NULL)""")
    db.execute("INSERT INTO org_chat_suggestions VALUES(?,?)",(event,text))


def suggestion(db,page,before):
    if before or not page["items"] or page["thread"].startswith("pair:"):
        return {}
    last=page["items"][-1]
    if (last.get("held") or last["member_id"]=="owner" or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_chat_suggestions'").fetchone()):
        return {}
    row=db.execute("SELECT question FROM org_chat_suggestions WHERE report=?",(last["id"],)).fetchone()
    return {"follow_up":row[0]} if row else {}


def pair(a, b):
    return "pair:" + ":".join(sorted((a, b)))


def record(db, key, sender, kind, peer, *, historical=False):
    if sender == "owner" and peer and kind in ("message", "decision"):
        thread = "dm:" + peer
    elif (kind == "owner" or (kind == "owner_update" and peer == "owner")) and sender not in ("owner", "studio"):
        thread = "dm:" + sender
    elif peer and sender not in ("owner", "studio") and kind in ("handoff", "recognize", "coach"):
        thread = pair(sender, peer)
    else:
        return
    db.execute("INSERT OR IGNORE INTO org_chat_log(event_id,thread) VALUES(?,?)", (key,thread))


def upgrade(db):
    """Keep legacy activity intact. Never present a time match as a confirmed reply."""
    from . import org_discussions
    org_discussions.upgrade(db)
    if db.execute("SELECT 1 FROM org_chat_origin").fetchone():
        return
    db.execute("INSERT INTO org_chat_origin SELECT coalesce(max(id),0)+1 FROM org_events")
    for row in db.execute("""SELECT id,member_id,kind,peer_id FROM org_events
                WHERE kind IN ('message','decision','handoff','owner','owner_update','recognize','coach')"""):
        record(db, *row, historical=True)
    # Only include a report if the pre-chat question had been read, and the
    # first completed, non-Standup turn began after it. Old data has no reply IDs.
    db.execute("""INSERT OR IGNORE INTO org_chat_log(event_id,thread,inferred)
        SELECT r.id,'dm:'||m.peer_id,1 FROM org_events m
        JOIN org_turns t ON t.id=(
            SELECT a.id FROM org_turns a WHERE a.member_id=m.peer_id
            AND a.status='completed' AND a.finished_at>=m.created_at
            ORDER BY a.finished_at,a.id LIMIT 1)
        JOIN org_events r ON r.member_id=m.peer_id AND r.created_at=t.finished_at
        WHERE m.kind='message' AND m.member_id='owner' AND m.unread=0
          AND t.started_at>=m.created_at AND r.id>m.id AND r.kind IN ('progress','waiting','blocked')""")


def answer(db, actor, report, messages):
    """Bind a committed answer to the exact owner inputs present on this turn."""
    bound=False
    for msg in messages:
        if msg.get("held_event") or not msg.get("body"):
            continue
        if db.execute("""SELECT 1 FROM org_events WHERE id=? AND peer_id=? AND member_id='owner'
                         AND kind IN ('message','decision')""", (msg["id"],actor)).fetchone():
            db.execute("INSERT OR IGNORE INTO org_chat_log(event_id,thread) VALUES(?,?)",
                       (report,"dm:"+actor))
            if db.execute("INSERT OR IGNORE INTO org_chat_answers VALUES(?,?)", (report,msg["id"])).rowcount:
                bound=True
    if bound:
        from . import org_meet_chat
        org_meet_chat.reply(db,actor,report)


def _asks_for_permission(text,*,subject=False):
    """Keep requests on the decision route. Reporting a failure or a past grant is news."""
    from . import org_inboxes
    permission=r"(?:access|permissions?|approval|authori[sz]ation|acceso|permisos?|aprobaci[oó]n|autorizaci[oó]n)"
    text=text.casefold().replace("’","'")
    # Don't start a new question inside a quoted title or reported speech.
    text=re.sub(r'«[^»\n]*»|“[^”\n]*”|"[^"\n]*"',
                lambda m:" … . " if m[0][-2] in ".!?" else " … ",text)
    # Keep a trailing "please" on the question, but split before "please approve".
    text=re.sub(r",\s*(please|por favor)(?=[.!?]|$)",r" \1",text)
    text=re.sub(r"\b(please|por favor),\s+",r"\1 ",text)
    for part in re.split(r"[.!¿¡,;:—–\n]|(?<=\?)|\s+(?:and|but|y|pero)\s+(?=(?:i|we|please|necesit\w+|solicit\w+|por favor)\b)",text):
        clause=" ".join(part.split())
        if not clause:
            continue
        # A question directed to the owner needs a reply. Keep the reported
        # words of another person or a question inside a quotation as news.
        if re.match(r"(?:(?:can|could|will|would|may) (?:you|i|we)\b|do you mind\b|"
                    r"(?:puedo|puedes|podr[ií]as?|me autorizas|nos autorizas)\b)",clause) and clause.endswith("?"):
            return True
        # A polite fragment can be the whole question. A statement that
        # permission to do something was granted is a different act.
        if clause.endswith(("?"," please"," por favor")) and re.match(rf"{permission} (?:to|for|para) ",clause):
            return True
        clause=clause.rstrip("?")
        if re.match(rf"may (?:i|we)\b|{permission} (?:needed|required|requested)$",clause):
            return True
        action=re.sub(r"^(?:(?:(?:can|could|will|would) (?:you|i|we)|(?:i|we) need you to|puedes?|podr[ií]as?|"
                      r"puedo|podemos|podr[ií]amos|me|nos|please|kindly|por favor) )+","",clause)
        if action==clause and action.startswith(("have ","tener ")):
            continue
        if action==clause and not clause.endswith((" please"," por favor")):
            # A two-word heading such as "Reconnect issue" can just
            # label the news. Keep direct commands and questions separate.
            if (subject and re.fullmatch(r"(?:reconnect|connect)\s+[\w-]+",text.strip())
                    and not clause.endswith((" now"," again"))):
                continue
            # A bare action can name the subject of an update. Ignore a
            # purpose or relative clause describing the requested object.
            main=re.split(r" (?:that|which|para|que) ",action,maxsplit=1)[0]
            statement=re.match(r"(?:reconnect|connect|link|set up|request|grant|(?:re)?conectar) (.+)",main)
            if statement:
                head=re.split(r" (?:to|for) ",statement[1],maxsplit=1)[0]
                status=re.search(r"^status\b|\b(?:successful|failed|fails|failing|succeeded|worked|completed|timed out|"
                                 r"is|was|has|unavailable|expired|\w+ó|fue|sigue|está)\b",head)
                # "Reconnect the failed service" asks for an action.
                if status and not re.search(r"\b(?:the|an?|my|our|your) $",head[:status.start()]):
                    continue
            # A past-time adjunct dates the action, unlike "informe de ayer".
            if (action.startswith(("set up ","solicitamos ")) and
                    re.search(r"(?<!de )\b(?:yesterday|last (?:night|week)|this morning|ago|ayer|anoche|"
                              r"esta mañana|la semana pasada|el mes pasado|hace \w+ \w+)$",main)):
                continue
        if re.match(r"(?:approve|authori[sz]e|allow|let|enable|activate|reconnect|connect|configure|set up|turn on|"
                    r"aprueba|aprobar|autorizas?|autorizar|habilitar?|activar?|(?:re)?conectar?|configurar?|vincular?)\b",action):
            return True
        if re.match(r"(?:link|add|agregar?)\b(?! (?:to|is|was|failed|expired)\b)",action) and org_inboxes._access_request(action):
            return True
        # Require a direct object. "We need to fix access" and "we need no
        # additional access" must not match "we need access".
        request=re.match(r"(?:(?:(?:i|we)(?:'m|'re| am| are)? )?(?:request(?:ing)?|asking for|need)|"
                         r"(?:i|we)(?:'d| would) like|(?!(?:no|nobody|nadie)\b)(?:(?:the|el|la) )?\w+ (?:needs|necesita)|"
                         r"give|grant|provide|restore|renew|get|have|obtain|da(?:s|me|nos)?|dar(?:me|nos)?|"
                         r"concede(?:r|me|nos)?|necesit(?:o|amos)|solicit(?:o|amos)|tener|obtener) ",action)
        if request and re.match(rf"(?:(?!(?:no|not|to|sin)\b)[\w-]+ ){{0,4}}{permission}"
                                r"(?=$| (?:to|for|on|from|as|so|now|today|please|a|al|para|de|en|ahora|hoy|por favor)\b)",
                                action[request.end():]):
            return True
    return False


def _link_update(db,message,work):
    # A report can own an unrelated deliverable. Display a chat attachment
    # only when the author explicitly chose that revision for the owner.
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_update_work(
        message INTEGER PRIMARY KEY REFERENCES org_events(id),
        work_id INTEGER NOT NULL REFERENCES org_work(id))""")
    db.execute("INSERT INTO org_chat_update_work VALUES(?,?)",(message,work))


def update_work(db,events):
    if not events or not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_update_work'").fetchone():
        return {}
    return dict(db.execute("""SELECT message,work_id FROM org_chat_update_work
        WHERE message IN (SELECT value FROM json_each(?))""",(store.compact(events),)))


def owner_update_available(db,now,actor,*,visible=None):
    """Do not spend an optional review when neither private update slot is free."""
    if visible is None:
        ids=[r[0] for r in db.execute("""SELECT e.id FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
            LEFT JOIN org_chat_seen s ON s.thread=l.thread
            WHERE l.thread=? AND e.member_id=? AND e.kind='owner_update'
            AND e.id>coalesce(s.through,0)""",("dm:"+actor,actor))]
        return len(ids)<2 or len(set(ids)-_held(db,now,ids))<2
    return sum(row["kind"]=="owner_update" and row["pending"] for row in visible)<2


def owner_update(db,now,who,context,mail,work_id,*,reports=()):
    """One optional private note. Reading it never resolves a decision or schedules a turn."""
    from . import org_review_links, org_work
    if (who["rank"]=="staff" or context.get("simulation") or mail.get("to")!="owner"
            or any(mail.get(k) for k in ("action","answering","attendance_for","needs_reply","for_owner","check_in"))):
        return
    actor=who["id"]
    subject=store.clean(mail["subject"],125,"subject",optional=True) or "Update"
    body=store.clean(mail["body"],1200,"message")
    if _asks_for_permission(subject,subject=True) or _asks_for_permission(body):
        return
    attachment=org_work.attachment(db,context,mail.get("attach_work",0),work_id)
    def key(text):
        return " ".join(text.casefold().split())
    # The owner read cursor is independent of worker mail. Keep the same two
    # pending slots as ordinary private messages. Replies never use these slots.
    target=key(body)
    # Normalize all recent replies, decisions and updates consistently. Check
    # source validity only for a matching message or a pending update.
    recent=[row for row in db.execute("""SELECT e.id,e.kind,e.body,e.id>coalesce(s.through,0) AS pending
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        LEFT JOIN org_chat_seen s ON s.thread=l.thread
        WHERE l.thread=? AND e.member_id=? AND (e.created_at>? OR
            (e.kind='owner_update' AND e.id>coalesce(s.through,0)))""",("dm:"+actor,actor,now-store.DAY))
        if (row["kind"]=="owner_update" and row["pending"])
        or key(row["body"])==target]
    hidden=_held(db,now,[row["id"] for row in recent]) if recent else set()
    visible=[row for row in recent if row["id"] not in hidden]
    identical=[row["id"] for row in visible if key(row["body"])==target]
    if identical:
        if not attachment:
            return
        shown=update_work(db,identical)
        # Put an explicitly requested attachment on this turn's actual DM.
        # An old FYI does not replace a fresh answer. Never edit an older message.
        for report in reports:
            if report in identical and report not in shown:
                _link_update(db,report,attachment)
                return
        if attachment in shown.values():
            return
    if not owner_update_available(db,now,actor,visible=visible):
        return
    jobs=org_review_links.dependencies(db,context,mail,prior=True,attachment=attachment)
    sent=store.event(db,now,actor,"owner_update",subject,body,peer="owner",work_id=attachment)
    org_review_links.bind(db,sent,jobs)
    if attachment:
        _link_update(db,sent,attachment)
    return sent


def owner_tag(body):
    return bool(re.search(r"(?:^|[\s(,¿¡«“])@owner(?![\w'-]|\.\w)",body,re.I))


# Seek the next distinct thread in org_chat_history instead of walking every
# older post to find the heads. A thread need not have a read cursor yet.
_THREADS = """WITH RECURSIVE threads(thread) AS (
    SELECT min(thread) FROM org_chat_log
    UNION ALL
    SELECT (SELECT min(l.thread) FROM org_chat_log l WHERE l.thread>t.thread)
    FROM threads t WHERE t.thread IS NOT NULL
) """

# SQLite respects CROSS JOIN order. Start each range at the owner's cursor
# before looking up message bodies, even when the planner expects few posts.
_UNREAD = """ FROM threads t LEFT JOIN org_chat_seen s ON s.thread=t.thread
    CROSS JOIN org_chat_log l ON l.thread=t.thread AND l.event_id>coalesce(s.through,0)
    CROSS JOIN org_events e ON e.id=l.event_id """


def _owner_unread(db, columns):
    if db.execute("SELECT 1 FROM org_chat_seen LIMIT 1").fetchone():
        return _THREADS+"SELECT "+columns+_UNREAD+" AND (t.thread LIKE 'dm:%' OR t.thread LIKE 'group:%') "
    # Before the owner has opened any thread, every message is a candidate.
    # Reading in message order avoids revisiting pages for each room.
    return "SELECT "+columns+""" FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        AND (l.thread LIKE 'dm:%' OR l.thread LIKE 'group:%') """


def inbox(db,now):
    """Attention for the signed-in owner only, independent of agent delivery."""
    # Only a potential group mention needs the body. A reply is direct
    # only if its parent is an owner post in this very same thread.
    rows=list(db.execute(_owner_unread(db,"""l.thread,e.id,e.member_id,
             CASE WHEN l.thread LIKE 'group:%' AND (q.member_id IS NOT 'owner'
                    OR NOT EXISTS (SELECT 1 FROM org_chat_log ql
                                   WHERE ql.event_id=q.id AND ql.thread=l.thread))
                  THEN e.body END AS mention""")+"""
          LEFT JOIN org_events q ON q.id=e.reply_to
          LEFT JOIN org_decision_queue d ON d.event_id=e.id AND d.action IN ('escalate','direct')
          WHERE e.member_id!='owner' AND l.inferred=0 AND d.event_id IS NULL
            AND CASE WHEN l.thread LIKE 'group:%'
                THEN CASE WHEN q.member_id='owner' THEN 1 ELSE e.body LIKE '%@owner%' END
                ELSE l.thread='dm:'||e.member_id END"""))
    hidden=_held(db,now,[row["id"] for row in rows]) if rows else set()
    threads={}
    for key,event,sender,mention in rows:
        if event in hidden or (mention is not None and not owner_tag(mention)):
            continue
        prior=threads.get(key)
        if not prior or event>prior["id"]:
            threads[key]=dict(thread=key,id=event,sender=sender,count=prior["count"] if prior else 0,
                              kind="dm" if key.startswith("dm:") else "reply" if mention is None else "mention")
        threads[key]["count"]+=1
    # Sort only the newest visible event per thread and load at most 64 titles.
    from . import org_decisions, org_group_sources
    heads=sorted(threads.values(),key=lambda row:row["id"],reverse=True)[:64]
    groups={int(r["thread"][6:]):r for r in heads if r["thread"].startswith("group:")}
    if groups:
        for group,title in db.execute("""SELECT id,title FROM org_chat_groups
               WHERE id IN (SELECT value FROM json_each(?))""",(store.compact(list(groups)),)):
            if title:
                groups[group]["title"]=title
        org_group_sources.mask(db,groups)
    # An escalation has its own identity and stays actionable even after the
    # owner reads the chat. Never merge two decisions into a DM read cursor.
    decisions=[dict(kind="decision",thread="decision:"+str(item["id"]),id=item["revision"],
                    sender=item["lead_id"],title=item["title"],count=1)
               for item in org_decisions.owner_requests(db,now)]
    latest=sorted(heads+decisions,key=lambda row:row["id"],reverse=True)
    return dict(unread=sum(t["count"] for t in threads.values())+len(decisions),latest=latest)


def unseen(db):
    return db.execute(_owner_unread(db,"count(*)")+"""
        WHERE e.member_id!='owner'
          AND NOT EXISTS (SELECT 1 FROM org_decision_queue d WHERE d.event_id=e.id AND d.action IN ('escalate','direct'))""").fetchone()[0]


def seen(db, data):
    thread = store.clean(data["thread"],220,"conversation")
    key = store.integer(data["through"],1,2**63-1,"message")
    if not db.execute("SELECT 1 FROM org_chat_log WHERE thread=? AND event_id=?", (thread,key)).fetchone():
        raise store.Conflict("Reopen this conversation.")
    db.execute("""INSERT INTO org_chat_seen VALUES(?,?) ON CONFLICT(thread) DO UPDATE
                  SET through=max(through,excluded.through)""", (thread,key))
    return {"through":key}


def _held(db, now, ids):
    from . import org_lineage, org_coordination, org_voice_followup
    ids = tuple(ids)
    held = org_lineage.Inputs().filter(db,now,"event",ids) if org_coordination.integrated(db) else set()
    return held | org_voice_followup.hidden(db, now, ids)


def index(db, now, *, kind="", page=1):
    """Include quiet and brand-new groups, regardless of other threads' activity."""
    if kind not in ("","dm","pair","group","stale","archived"):
        raise ValueError("Unknown conversation type.")
    per_page=128
    items = [dict(row) for row in db.execute(_THREADS+"""
        SELECT t.thread,e.id AS last,0 AS unread,e.created_at,e.member_id,substr(e.body,1,140) AS preview
        FROM threads t CROSS JOIN org_events e ON e.id=(
          SELECT max(l.event_id) FROM org_chat_log l WHERE l.thread=t.thread)
        WHERE t.thread NOT LIKE 'trash:%' ORDER BY e.id DESC""")]
    from . import org_groups
    groups = {}
    counts = dict(stale_groups=0,archived_groups=0)
    for key, g in org_groups.groups(db,now).items():
        s = g["status"]
        counts["stale_groups"] += s["stale"]
        counts["archived_groups"] += s["archived"]
        groups["group:"+str(key)] = dict(id=key, title=g["title"], revision=g["revision"],
            created_at=g["created_at"], stale=s["stale"], archived=s["archived"], concluded=s["concluded"])
    for item in items:
        if item["thread"] in groups:
            group=groups.pop(item["thread"])
            item.update(group)
    items.extend(dict(row,thread=key,last=0,unread=0,preview="") for key,row in groups.items())
    if kind in ("stale","archived"):
        items=[i for i in items if i.get(kind)]
    else:
        items=[i for i in items if not i.get("archived") and (not kind or i["thread"].startswith(kind+":"))]
    items.sort(key=lambda i:(i["created_at"], i["last"]==0, i["last"] or i["id"]), reverse=True)
    start=(page-1)*per_page
    more=len(items)>start+per_page
    items=items[start:start+per_page]
    # Count after paging. A correction can hide an older unread message even
    # when the latest preview in the same thread is still current.
    page_items={row["thread"]:row for row in items}
    pending=dict(db.execute("""WITH threads(thread) AS (SELECT value FROM json_each(?))
        SELECT l.event_id,l.thread"""+_UNREAD+"""
        WHERE e.member_id!='owner'
          AND NOT EXISTS (SELECT 1 FROM org_decision_queue d WHERE d.event_id=e.id
              AND d.action IN ('escalate','direct'))""",(store.compact(list(page_items)),)))
    hidden=_held(db,now,{i["last"] for i in items if i["last"]}.union(pending))
    for event_id,thread in pending.items():
        if event_id not in hidden:
            page_items[thread]["unread"]+=1
    for item in items:
        if item["last"] in hidden:
            item["preview"]="Source on hold"
    retired = [dict(r) for r in db.execute("SELECT id,name FROM org_members WHERE active=0")]
    return {"items":items,"retired":retired,"more":more,**counts}


def _group(db, group_id):
    from . import org_chat_cleanup
    store.integer(group_id,1,2**63-1,"group")
    row = db.execute("SELECT * FROM org_chat_groups WHERE id=?", (group_id,)).fetchone()
    if not row or group_id in org_chat_cleanup.rooms(db):
        raise store.Conflict("This group does not exist.")
    return dict(row)


def reply_target(db, now, thread, data):
    if "reply_to" not in data:
        return None
    target = store.integer(data["reply_to"],1,2**63-1,"message")
    if (not db.execute("SELECT 1 FROM org_chat_log WHERE thread=? AND event_id=?",
                       (thread,target)).fetchone() or _held(db,now,[target])):
        raise store.Conflict("Reopen the conversation to choose an available message.")
    return target


def replay_filter(db):
    """SQL for model-facing events e. Owner DM history keeps the original service answer.

    A result may only return to a model through the checked service receipt path.
    Match the recorded event, never a message's wording or title.
    """
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name IN "
                                     "('org_service_requests','org_private_exchanges','org_voice_followups')")}
    extra=""
    if "org_service_requests" in tables:
        extra+=" AND e.id NOT IN (SELECT report FROM org_service_requests WHERE report IS NOT NULL)"
    if "org_private_exchanges" in tables:
        extra+=" AND e.id NOT IN (SELECT event FROM org_private_exchanges)"
    if "org_voice_followups" in tables:
        # A voice request can span several fragments. Losing any one of
        # them retires both the copied question and its actual answers.
        extra+=""" AND NOT EXISTS (SELECT 1 FROM org_voice_followups f
            JOIN org_notes n ON n.id=f.note WHERE f.message IN (
                SELECT e.id UNION ALL SELECT message FROM org_chat_answers WHERE report=e.id)
            AND (n.withdrawn_at IS NOT NULL OR n.superseded_by IS NOT NULL))"""
    return extra


def _quotes(db, now, thread, targets):
    """Resolve quotes from their source so a hold also removes any quoted text."""
    if not targets:
        return {}
    hidden = _held(db,now,targets)
    return {r["id"]:dict(r) for r in db.execute("""SELECT e.id,e.member_id,substr(e.body,1,260) AS body
           FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
           WHERE l.thread=? AND e.id IN (SELECT value FROM json_each(?))""",
           (thread,store.compact(sorted(targets)))) if r["id"] not in hidden}


_HELD_BODY = "This message is awaiting source review."


def history(db, now, thread, before=None, *, owner=False, root=None):
    parts = thread.split(":")
    meta = {}
    paused = None
    if len(parts)==2 and parts[0]=="group" and re.fullmatch("[1-9][0-9]{0,17}",parts[1]):
        meta = _group(db,int(parts[1]))
        meta["members"] = [r[0] for r in db.execute("""SELECT c.member_id FROM org_chat_members c JOIN org_members m ON m.id=c.member_id
                                WHERE c.group_id=? AND m.active ORDER BY c.rowid""",(meta["id"],))]
    elif ((parts[0]=="dm" and len(parts)==2) or
          (parts[0]=="pair" and len(parts)==3 and parts[1]<parts[2])):
        for key in parts[1:]:
            if not ID.fullmatch(key):
                raise ValueError("Select a conversation.")
            store.member(db,key,active=False)
    else:
        raise ValueError("Select a conversation.")
    discussions = None
    if owner and meta:
        from .org_discussions import Discussions
        discussions = Discussions(db,thread)
    if root is not None:
        if discussions is None:
            raise ValueError("Choose a group discussion.")
        root, cursor = discussions.page(root,before,PAGE)
        selector = "l.event_id IN (SELECT value FROM json_each(?))"
    else:
        selector, cursor = "l.event_id<?", before or 2**63-1
    rows = db.execute(f"""SELECT e.id,e.member_id,e.kind,e.created_at,e.title,e.body,e.work_id,
          e.unread,e.reply_to,l.inferred, e.attention AND e.resolved_at IS NULL AS decision,
          e.id IN (SELECT id FROM org_simulated_events) AS simulated,
          (SELECT group_concat(message) FROM org_chat_answers WHERE report=e.id) AS answers
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        LEFT JOIN org_members m ON m.id=e.member_id WHERE l.thread=? AND {selector}
        ORDER BY l.event_id DESC LIMIT ?""", (thread,cursor,PAGE+1+(root is not None)))
    items = [dict(row) for row in rows]
    # A branch's root always predates every reply and stays outside pagination.
    head = items.pop() if root is not None else None
    more = items.pop() if len(items)>PAGE else None
    if meta:
        from . import org_groups
        first=items[-1]["id"] if more else 0
        group=org_groups.groups(db,now,[meta["id"]],owner_chat=owner)[meta["id"]]
        original=meta["title"]
        meta.update(title=group["title"],status=group["status"])
        paused=group.get("reply_holds")
        changes=[] if head else _changes(db,meta["id"],first,before)+org_groups.markers(db,meta["id"],first,before)
        meta["changes"]=sorted(changes,key=lambda c:(c["after_event"],c["revision"],c["created_at"]))
    displayed = items + [head] if head else items
    held = _held(db,now,[i["id"] for i in displayed])
    for item in displayed:
        item["answers"] = [int(i) for i in item["answers"].split(",")] if item["answers"] else []
        if item["id"] in held:
            item.update(title="Source on hold",body=_HELD_BODY,work_id=None,held=True)
        elif meta:
            if item["title"]==original:
                item["title"]=meta["title"]
            else:
                item["subject"]=item["title"]
    if parts[0]=="dm":
        from . import org_voice_followup
        org_voice_followup.annotate(db, items)
        # A decision may itself be the DM answer. Keep the actionable question
        # intact and display any linked delivery failure on that same bubble.
        decisions={i["id"]:i for i in items if i["kind"] in ("owner","delegate")
                   and i["answers"] and not i.get("held")}
        if decisions:
            failures={}
            for key,reason in db.execute("""SELECT reply_to,body FROM org_events
                    WHERE member_id=? AND id>? AND kind='returned'
                    AND reply_to IN (SELECT value FROM json_each(?)) ORDER BY id""",
                    (parts[1],min(decisions),store.compact(list(decisions)))):
                failures.setdefault(key,[]).append(reason)
            for key,reasons in failures.items():
                decisions[key]["body"]+="\n\nI couldn't deliver every message. "+" ".join(dict.fromkeys(reasons))
    targets = {i["id"]:i["reply_to"] or max(i["answers"],default=None) for i in displayed if not i.get("held")}
    previews = discussions.attach(displayed) if discussions else set()
    quotes = _quotes(db,now,thread,{v for v in targets.values() if v} | previews)
    for key in previews:
        discussions.info[key]["body"] = quotes[key]["body"][:150] if key in quotes else _HELD_BODY
    for item in displayed:
        if quote := quotes.get(targets.get(item["id"])):
            item["reply"] = quote
    if owner:
        from . import org_chat_sources
        org_chat_sources.annotate(db,now,"owner",displayed)
    page={"thread":thread,"group":meta,"items":items[::-1],"before":items[-1]["id"] if more else None}
    if head:
        page["root"]=head
    if owner:
        from . import org_dispatch
        if parts[0]=="dm" and store.settings(db)["enabled"]:
            paused=[r["member_id"] for r in org_dispatch.held(db,now) if r["member_id"]==parts[1]]
        page["owner"]=suggestion(db,page,before)
        if paused:
            page["owner"]["reply_holds"]=sorted(paused)
    return page


def _recipients(db, group):
    if db.execute("""SELECT 1 FROM org_chat_members c JOIN org_members m ON m.id=c.member_id
            WHERE c.group_id=? AND m.active LIMIT 1""", (group,)).fetchone():
        return True
    from . import org_people
    return org_people._installed(db) and db.execute(
        "SELECT 1 FROM org_people_channels WHERE group_id=? LIMIT 1", (group,)).fetchone()


def membership(db,now,group,actor,action,people):
    """Timeline markers share the message order without buying a turn or moving a read cursor."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_changes(
        room INTEGER NOT NULL REFERENCES org_chat_groups(id), revision INTEGER NOT NULL,
        after_event INTEGER NOT NULL, created_at INTEGER NOT NULL, actor TEXT NOT NULL,
        action TEXT NOT NULL, members TEXT NOT NULL, PRIMARY KEY(room,revision)) WITHOUT ROWID""")
    db.execute("""INSERT INTO org_chat_changes SELECT id,revision,
        (SELECT coalesce(max(event_id),0) FROM org_chat_log WHERE thread='group:'||g.id),
        ?,?,?,? FROM org_chat_groups g WHERE g.id=?""",
        (now,actor,action,store.compact(sorted(people)),group))
    if action in ("left","removed") and not _recipients(db,group):
        from . import org_groups
        org_groups._record(db,now,org_groups.groups(db,now,[group])[group],"","concluded")
    from . import org_agent_chat
    org_agent_chat.membership(db,now,group,actor,action,people)


def _changes(db,group,first,before):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_changes'").fetchone():
        return []
    rows=db.execute("""SELECT revision,after_event,created_at,actor,action,members FROM org_chat_changes
        WHERE room=? AND after_event>=? AND after_event<? ORDER BY revision DESC LIMIT 100""",
        (group,first,before or 2**63-1))
    return [dict(row,members=json.loads(row["members"])) for row in rows][::-1]


def _expand(db, data, actor, allowed):
    members, teams = data.get("members",[]), data.get("teams",[])
    if not isinstance(members,list) or not isinstance(teams,list):
        raise ValueError("Choose members and teams.")
    people = set()
    for key in members+teams:
        if not isinstance(key,str) or not ID.fullmatch(key) or (allowed is not None and key not in allowed):
            raise ValueError("Choose current contacts for this chat.")
        person = store.member(db,key)
        people.add(key)
        if key in teams and person["rank"]=="staff":
            raise ValueError("Only managers have teams.")
    if teams:
        people.update(r[0] for r in db.execute("""WITH RECURSIVE team(id) AS (
             SELECT value FROM json_each(?) UNION SELECT m.id FROM org_members m
             JOIN team t ON m.parent_id=t.id WHERE m.active)
             SELECT id FROM team""", (store.compact(teams),)))
    if actor!="owner" and data.get("action")!="remove_group":
        people.add(actor)
    return people


def change(db, now, data, *, actor="owner", allowed=None):
    if actor!="owner" and store.member(db,actor)["rank"]=="staff":
        raise ValueError("Only managers may create groups or change membership.")
    ids = _expand(db,data,actor,allowed)
    if data.get("action")=="create_group":
        if actor!="owner" and len(ids)<2:
            raise ValueError("Choose at least two team members.")
        title = store.clean(data["title"],72,"group name")
        if db.execute("SELECT 1 FROM org_chat_groups WHERE creator=? AND title=? COLLATE NOCASE",
                      (actor,title)).fetchone():
            raise store.Conflict("You already have a group by that name.")
        key = db.execute("INSERT INTO org_chat_groups(title,creator,created_at) VALUES(?,?,?)",
                         (title,actor,now)).lastrowid
    else:
        group = _access(db,actor,data)
        key = group["id"]
        from . import org_agent_chat
        if org_agent_chat.native(db,key) and (actor!="owner" or data["action"]=="add_group"):
            raise store.Conflict("Use an invitation from the channel creator to add an agent.")
        present = {r[0] for r in db.execute("SELECT member_id FROM org_chat_members WHERE group_id=?",(key,))}
        if data["action"]=="remove_group":
            ids.intersection_update(present)
            if not ids:
                raise ValueError("Select current members to remove.")
            if actor!="owner" and group["creator"] in ids and actor!=group["creator"]:
                raise ValueError("Ask the group creator or the owner to make this change.")
            db.executemany("DELETE FROM org_chat_members WHERE group_id=? AND member_id=?",
                           ((key,who) for who in ids))
            db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(key,))
            membership(db,now,key,actor,"removed",ids)
            return {"group_id":key,"removed":len(ids)}
        ids.difference_update(present)
        if not ids:
            raise ValueError("Choose someone new to add.")
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(key,))
    boundary = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
    db.executemany("INSERT INTO org_chat_members VALUES(?,?,?,?)",
                   ((key,who,boundary,boundary) for who in sorted(ids)))
    membership(db,now,key,actor,"created" if data["action"]=="create_group" else "added",ids)
    return {"group_id":key,"added":len(ids)}


def _access(db, actor, data):
    group = _group(db,data["group_id"])
    if actor!="owner":
        store.member(db,actor)
        if not db.execute("SELECT 1 FROM org_chat_members WHERE group_id=? AND member_id=?",
                          (group["id"],actor)).fetchone():
            raise ValueError("Only current members can write to this group.")
    if group["revision"]!=store.integer(data["revision"],1,2**63-1,"group version"):
        raise store.Conflict("Membership changed. Check the recipients and try again.")
    return group


def post(db, now, data, *, actor="owner", question=None, opening=False, answer=False, subject=None,
         directory_text=None, passive=False):
    group = _access(db,actor,data)
    from . import org_agent_chat, org_groups
    if org_agent_chat.native(db,group["id"]) and org_groups.groups(db,now,[group["id"]])[group["id"]]["archived"]:
        raise store.Conflict("Restore the channel before posting.")
    if not _recipients(db, group["id"]):
        raise store.Conflict("Invite someone or add an agent before posting.")
    thread = "group:"+str(group["id"])
    body = store.clean(data["body"],1200,"message")
    if actor!="owner" and not (answer or passive) and db.execute("""SELECT 1 FROM org_chat_log l JOIN org_events e ON l.event_id=e.id
              WHERE l.thread=? AND e.member_id=? AND e.body=? AND e.created_at>? LIMIT 1""",
              (thread,actor,body,now-3600)).fetchone():
        raise ValueError("This update was already posted to the group.")
    if opening and actor!="owner":
        previous=db.execute("""SELECT g.id,e.body FROM org_chat_groups g
              JOIN org_chat_log l ON l.thread='group:'||g.id JOIN org_events e ON e.id=l.event_id
              WHERE g.creator=? AND e.member_id=? AND e.created_at>?""",
              (actor,actor,now-3600))
        def audience(key):
            return {r[0] for r in db.execute("SELECT member_id FROM org_chat_members WHERE group_id=?",(key,))}
        def same(text):
            return " ".join(text.casefold().split()).rstrip(".!?")
        people=audience(group["id"])
        if any(same(row["body"])==same(body) and audience(row["id"])==people for row in previous):
            raise ValueError("This group already received that request. Use the existing conversation.")
    reply=reply_target(db,now,thread,data)
    key = store.event(db,now,actor,"group",subject or group["title"],body,reply_to=reply)
    db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",(key,thread))
    if "supersedes" in data:
        from . import org_chat_sources
        org_chat_sources.add(db,now,actor,key,data["supersedes"])
    if not (answer or passive):
        from . import org_replies
        recipients=org_replies.group_post(db,now,group,actor,key,body,reply,question=question,opening=opening,
                                         directory_text=directory_text,
                                         explicit_only=actor=="owner" and data.get("share_previews") is True)
        if recipients:
            return {"event_id":key,"responders":recipients}
    return {"event_id":key}



def _posts(db, thread, after, through, limit, actor, reader, joined_after, media=None, *, title=None):
    """Hide identities in private exercises, but distinguish one's own words from new questions."""
    from . import org_readers
    if not limit:
        return []
    order = "DESC" if through is not None else "ASC"
    rows = list(db.execute(f"""SELECT e.id,e.member_id AS sender,e.title,e.body,e.reply_to,
                 e.id IN (SELECT id FROM org_simulated_events) AS simulated
          FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
          LEFT JOIN org_members m ON m.id=e.member_id
          WHERE l.thread=? AND l.event_id>? AND l.event_id<=?
          ORDER BY l.event_id {order} LIMIT ?""",
          (thread,after,through if through is not None else 2**63-1,limit)))
    if media and through is None:
        rows = media(rows)
    result = []
    for row in rows:
        post = {"id":row["id"]}
        if reader:
            if org_readers._neutral(row["body"]):
                post.update(body=row["body"],own=row["sender"]==actor,sender=row["sender"])
        else:
            post.update(sender=row["sender"],body=row["body"])
            if title and row["title"] != title:
                post["subject"] = row["title"]
            if row["simulated"]:
                post["simulated"] = True
        # A new member can see the new post without gaining the earlier conversation.
        if (post.get("body") and row["reply_to"] and row["reply_to"]>joined_after):
            ref = db.execute("""SELECT e.member_id,e.title,e.body,e.id IN (SELECT id FROM org_simulated_events) AS simulated
                   FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
                   LEFT JOIN org_members m ON m.id=e.member_id WHERE e.id=? AND l.thread=?""",
                   (row["reply_to"],thread)).fetchone()
            if ref and (not reader or org_readers._neutral(ref["body"])):
                post["reply"]={"id":row["reply_to"],"body":ref["body"][:260]}
                if not reader:
                    post["reply"]["sender"]=ref["member_id"]
                    if title and ref["title"] != title:
                        post["reply"]["subject"]=ref["title"]
                    if ref["simulated"]:
                        post["reply"]["simulated"]=True
        result.append(post)
    return result


def prepare(db, who, context, *, now, reader=False, media=None, include_history=True):
    """Only one's own threads follow a turn. Snapshot exactly which group posts were supplied."""
    actor = who["id"]
    peers = {m["id"] for m in context["contacts"]}
    incoming = {m["id"] for m in context["messages"]}
    relevant = [m["sender"] for m in context["messages"] if m.get("sender") in peers]
    if who["parent_id"] in peers:
        relevant.append(who["parent_id"])
    if not reader and include_history:
        history = []
        if any(m.get("sender")=="owner" and m.get("kind") in ("message","decision")
               for m in context["messages"]):
            rows = db.execute(f"""SELECT e.id,e.member_id AS sender,'owner' AS recipient,e.created_at,e.body
                   FROM org_chat_log l JOIN org_events e ON e.id=l.event_id WHERE l.thread=?
                   AND e.member_id=? {replay_filter(db)} ORDER BY l.event_id DESC LIMIT 3""",("dm:"+actor,actor))
            history.extend(dict(r) for r in rows)
        for peer in dict.fromkeys(relevant):
            rows = db.execute("""SELECT e.id,e.member_id AS sender,e.peer_id AS recipient,e.created_at,
                       e.body FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                       WHERE l.thread=? AND e.unread=0 ORDER BY l.event_id DESC LIMIT 4""",(pair(actor,peer),))
            history.extend(dict(r) for r in rows if r["id"] not in incoming)
        if history:
            context["direct_history"] = sorted(history,key=lambda m:m["id"])[-10:]
    from . import org_replies
    first,source=org_replies.group_target(db,now,actor)
    groups = db.execute("""SELECT g.id,g.title,g.revision,c.joined_after,c.seen,
               (SELECT min(l.event_id) FROM org_chat_log l WHERE l.thread='group:'||g.id
                       AND l.event_id>c.seen) AS pending
          FROM org_chat_members c JOIN org_chat_groups g ON c.group_id=g.id WHERE c.member_id=?
          ORDER BY g.id!=?,pending IS NULL,pending,g.id DESC LIMIT 6""",(actor,first))
    chats = []
    remaining = 8
    for g in groups:
        if not remaining:
            break
        thread = "group:"+str(g["id"])
        # Read the requested post even if it lies beyond the oldest unread page.
        # Keep that older page unread. It will return on an ordinary work turn.
        after=g["seen"]
        if g["id"]==first and g["pending"]!=source:
            after=source-1
        posts = _posts(db,thread,after,None,min(6,remaining),actor,reader,g["joined_after"],media,title=g["title"])
        remaining -= len(posts)
        # Keep new posts and their explicit quotes. Earlier discussion would
        # also grant reply and agreement targets the member has not seen.
        earlier = _posts(db,thread,g["joined_after"],after,min(3 if g["id"]==first else 1,remaining),
                         actor,reader,g["joined_after"],title=g["title"]) if include_history else []
        remaining -= len(earlier)
        group = {"id":g["id"],"revision":g["revision"],"earlier":earlier,"posts":posts}
        if after>g["seen"] and g["pending"] and g["pending"]<=after:
            group["out_of_order"]=True
        if not reader:
            group["title"] = g["title"]
        present=list(db.execute("""SELECT c.member_id,m.name FROM org_chat_members c
            JOIN org_members m ON m.id=c.member_id WHERE c.group_id=? AND m.active
            ORDER BY m.rank='staff',m.rowid LIMIT 101""",(g["id"],)))
        group["audience"]={row[0]:row[1] for row in present[:100]}
        if not reader and who["rank"]!="staff":
            group["members"]=list(group["audience"])
        if len(present)>100:
            group["additional_members"]=db.execute("""SELECT count(*)-100 FROM org_chat_members c
                JOIN org_members m ON m.id=c.member_id WHERE c.group_id=? AND m.active""",(g["id"],)).fetchone()[0]
        chats.append(group)
    if chats:
        context["group_chats"] = chats
    from . import org_groups
    org_groups.attach(db,now,who,context)


def current(db, context):
    # Never start a turn for a removed recipient or let a reply prepared for
    # an older group appear under a different membership.
    return all(db.execute("""SELECT 1 FROM org_chat_members c JOIN org_chat_groups g
                    ON g.id=c.group_id WHERE g.id=? AND c.member_id=? AND g.revision=?""",
                    (group["id"],context["you"]["id"],group["revision"])).fetchone()
               for group in context.get("group_chats",()))


def mark_received(db, actor, context):
    for group in context.get("group_chats",()):
        posts = group["posts"]
        if posts and not group.get("out_of_order"):
            through=posts[-1]["id"]
            db.execute("""UPDATE org_chat_members SET seen=max(seen,?) WHERE member_id=?
                          AND group_id=?""",(through,actor,group["id"]))


def dispatch(db, now, who, mail, context):
    """Posting follows membership. Creating a group or changing its roster requires a manager."""
    from . import org_replies
    actor = who["id"]
    data = dict(mail)
    data.pop("for_owner",None)
    action = data["action"]
    from . import org_groups
    if action in org_groups.AGENT_ACTIONS:
        return org_groups.dispatch(db,now,who,data,context)
    if action not in ("group_message","leave_group") and who["rank"]=="staff":
        raise ValueError("Only managers may create groups or change membership.")
    allowed = {m["id"] for m in context["contacts"] if m.get("relation")!="reply only"} | {actor}
    if action!="create_group":
        group = next((c for c in context.get("group_chats",()) if c["id"]==data["group_id"]),None)
        if not group:
            raise ValueError("Choose a group from this turn.")
        data["revision"] = group["revision"]
        if action=="remove_group":
            allowed.update(group.get("members",()))
    if action=="leave_group":
        current=_access(db,actor,data)
        if not db.execute("DELETE FROM org_chat_members WHERE group_id=? AND member_id=?",
                          (current["id"],actor)).rowcount:
            raise ValueError("You are no longer in the group.")
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(current["id"],))
        membership(db,now,current["id"],actor,"left",[actor])
    elif action=="group_message":
        if "reply_to" in data and not any(p.get("body") and p["id"]==data["reply_to"]
                                         for p in group["posts"]+group.get("earlier",[])):
            raise ValueError("Reply to a visible message in this group.")
        return post(db,now,data,actor=actor,question=org_replies.origin(db,context,mail))
    else:
        if action=="create_group" and (key:=org_groups.updates_room(db,now,actor,data,allowed)):
            return post(db,now,dict(group_id=key,revision=1,body=data["body"]),actor=actor,
                        opening=True,subject=store.clean(data["title"],72,"group name"))
        receipt = change(db,now,data,actor=actor,allowed=allowed)
        if action=="create_group":
            opening=post(db,now,dict(group_id=receipt["group_id"],revision=1,body=data["body"]),
                 actor=actor,question=org_replies.origin(db,context,mail),opening=True)
            return dict(opening,created_room=receipt["group_id"])
