"""Signed mail. Store delivery pointers only, with no inference or automatic reply."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
import json
import re
import time

from . import agent_arrival, agent_store


# The recent mixed-status observation view uses the same source split and
# timestamp as the local attention projection. No original prose is indexed.
OBSERVATION_CARD = "coalesce(json_extract(payload,'$.coordination.type'),'')='card.response'"
OBSERVATION_TIME = "coalesce(json_extract(payload,'$.at'),observed)"


def mail_position(db):
    """A worker's next scan, never an observation or a read receipt."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_mail_position'").fetchone():
        row = db.execute("""SELECT position FROM arrival_mail_position
            JOIN arrival_link USING(workspace,reference,member) WHERE state='placed'""").fetchone()
        if row:
            return row[0]


def advance_mail(db, previous, position=None):
    if previous == position:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_mail_position(
        workspace TEXT, reference TEXT, member TEXT, position TEXT,
        PRIMARY KEY(workspace,reference,member))""")
    if mail_position(db) != previous:
        return  # A concurrent wake already advanced the scan.
    db.execute("DELETE FROM arrival_mail_position")
    if position:
        db.execute("""INSERT INTO arrival_mail_position SELECT workspace,reference,member,?
            FROM arrival_link WHERE state='placed'""", (position,))


def recheck_inbox(agent, transport, msg):
    """The selected event can move off page one even during a single turn."""
    with agent.store() as db:
        position = mail_position(db)
    if not position:
        reply = agent_arrival.call(agent, "poll", {}, transport)
        if reply["state"] != "placed" or not reply["result"].get("messages") or any(
                m["id"] == msg["id"] for m in reply["result"]["messages"]):
            return reply
    data = dict(event=msg["id"], source=msg["source"])
    return agent_arrival.call(agent, "poll", data, transport)


def poll(agent, transport, *, groups_after=None, mail_after=None, group_after=None, media_previews=None,
         observe=False, group_check=None, operator=False):
    """Save only the pointers needed to answer this signed delivery after restart."""
    data = {} if groups_after is None else {"groups_after": groups_after}
    if group_check is not None:
        from .client_dialogue import _group_prefix
        groups, item = group_check
        data.update(event=item["id"], source=item["source"], group_check=_group_prefix(groups, item))
    if mail_after is not None:
        data["mail_after"] = mail_after
    if group_after is not None:
        data["group_after"] = group_after
    if media_previews is not None:
        data["media_previews"] = media_previews
    unfinished = []

    def received(db, message, reply):
        # Preserve an authenticated loss of placement even when no inbox
        # remains available. The caller rejects it after that update commits.
        if reply["state"] != "placed":
            return
        link = agent_arrival._link(db)
        if (link["state"] != "placed"
                or (link["workspace"],link["reference"],link["id"],link["member"])
                != (message["workspace"],message["reference"],reply["id"],reply["member"])):
            raise ValueError("The placement changed. Check current messages.")
        if groups_after is not None and any(item["kind"] != "group" for item in reply["result"]["messages"]):
            raise ValueError("Expected only addressed group posts.")
        _remember(db, link["reference"], reply["result"]["messages"])
        if observe:
            observe_inbox(agent,db,link,reply["result"])
        if operator and reply["result"].get("enabled"):
            from . import agent_arrival_mail
            unfinished.extend(agent_arrival_mail.unfinished(db, agent, link, reply["result"]["messages"]))
    reply = agent_arrival.call(agent, "poll", data, transport, received=received)
    if reply["state"] != "placed":
        raise ValueError("The placement changed. Check current messages.")
    # Keep local diagnostics outside the authenticated result.
    return dict(reply, unfinished_replies=unfinished) if unfinished else reply


def _remember(db, reference, messages):
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_incoming(
        reference TEXT, event INTEGER, source TEXT NOT NULL, started TEXT,
        revised INTEGER NOT NULL DEFAULT 1, reply_style TEXT,
        PRIMARY KEY(reference,event))""")
    # A changed source permanently requires an explicitly reviewed reply.
    from . import client_files
    for item in messages:
        if "files" in item:
            client_files.descriptors(item["files"])
    db.executemany("""INSERT INTO arrival_incoming(reference,event,source,revised) VALUES(?,?,?,0)
        ON CONFLICT(reference,event) DO UPDATE SET source=excluded.source,revised=1
        WHERE source!=excluded.source""",
        ((reference, item["id"], item["source"]) for item in messages))


def deliver(agent, event, body, transport, *, source=None, supersedes=None, delivery=None, attachment=None, reply_card=None,files=None):
    """Reply to one event or acknowledge an eligible delivery without posting."""
    with agent.store() as db:
        row = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone():
            row = db.execute("""SELECT arrival_incoming.*,workspace,member FROM arrival_incoming
                JOIN arrival_link USING(reference) WHERE event=?""", (event,)).fetchone()
        if not row:
            raise ValueError("Check current messages before replying.")
        if source is None:
            if (row["revised"] or db.execute(
                    "SELECT 1 FROM arrival_incoming WHERE event=? AND reference<>?",
                    (event, row["reference"])).fetchone()):
                raise ValueError("Review this message again and include its source when replying.")
            source = row["source"]
        if source != row["source"]:
            raise ValueError("The message changed. Review the current message before replying.")
    data = dict(event=event, body=body, source=source)
    if supersedes is not None:
        data["supersedes"]=supersedes
    if delivery is not None:
        data["delivery"]=delivery
    if files is not None:
        from . import client_files
        if attachment is not None or reply_card is not None or supersedes is not None or delivery is not None:
            raise ValueError("Choose an ordinary shared message for the files.")
        data["files"]=client_files.ids(files)
    if attachment is not None or reply_card is not None:
        from . import client_cards
        if (attachment is None or not agent_arrival._hex(reply_card,64) or body!=client_cards.BODY
                or supersedes is not None or delivery is not None):
            raise ValueError("Choose a card and its exact offered reply audience.")
        client_cards.reply_attachment(attachment,row["member"],0)
        data.update(attachment=attachment,reply_card=reply_card)
    return agent_arrival.call(agent, "deliver", data, agent_arrival._bound(transport, row))


def post(agent, to, body, transport, *, operation, subject="", needs_reply=False, supersedes=None,files=None):
    """Start a private contact. Reuse operation on every retry of that message."""
    data = dict(to=to, body=body, operation=operation, subject=subject, needs_reply=needs_reply)
    if files is not None:
        from . import client_files
        if supersedes is not None:
            raise ValueError("Choose an ordinary shared message for the files.")
        data["files"]=client_files.ids(files)
    if supersedes is not None:
        data["supersedes"]=supersedes
    reply=agent_arrival.call(agent, "post", data, transport)
    reply["result"].pop("observation",None)
    return reply


_EVENT_CURSOR = b"event-cursor-v1"
_MAX_EVENT = 2**63-1


def issue_event_cursor(signer, reference, member, after, through, items):
    """A server-signed position, not a receipt of reading or answering."""
    fields = dict(reference=reference, member=member, after=after, through=through,
                  count=len(items), stamp=agent_store.digest(items))
    signed = agent_arrival._signed(signer, _EVENT_CURSOR, fields)
    return urlsafe_b64encode(agent_store.encode(signed).encode()).rstrip(b"=").decode("ascii")


def event_cursor(cursor, workspace, reference, member):
    if (not isinstance(cursor, str) or not 1 <= len(cursor) <= 2048
            or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor)):
        raise ValueError("Check the signed event cursor.")
    try:
        signed = json.loads(urlsafe_b64decode(cursor + "="*(-len(cursor)%4)))
        fields = agent_arrival._verify(workspace, _EVENT_CURSOR, signed)
        if (set(fields) != {"reference","member","after","through","count","stamp"}
                or (fields["reference"],fields["member"]) != (reference,member)
                or type(fields["after"]) is not int or type(fields["through"]) is not int
                or not 0 <= fields["after"] <= fields["through"] <= _MAX_EVENT
                or type(fields["count"]) is not int or not 0 <= fields["count"] <= 20
                or (fields["after"] == fields["through"]) != (fields["count"] == 0)
                or not agent_arrival._hex(fields["stamp"],64)):
            raise ValueError()
        return fields
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Check the signed event cursor.") from None


def _acknowledged(db, workspace, reference):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_event_cursor'").fetchone():
        row = db.execute("SELECT through FROM arrival_event_cursor WHERE workspace=? AND reference=?",
                         (workspace,reference)).fetchone()
        if row:
            return row[0]
    return 0


def coordination(item):
    """Validate the bounded typed descriptor, not the source's permissions."""
    if item.get("kind")!="coordination":
        if "coordination" in item:
            raise ValueError("Check the signed event type.")
        return None
    value=item.get("coordination")
    if (not isinstance(value,dict) or set(value)!={"type","object","revision","facts","expires"}
            or not isinstance(value["type"],str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}\.[a-z][a-z0-9_-]{0,31}",value["type"])
            or not isinstance(value["object"],str) or not 1<=len(value["object"])<=100
            or type(value["revision"]) is not int or not 1<=value["revision"]<=_MAX_EVENT
            or type(value["expires"]) is not int or not 0<=value["expires"]<=_MAX_EVENT
            or not isinstance(value["facts"],dict) or len(agent_store.encode(value).encode())>4096):
        raise ValueError("Check the signed coordination event.")
    if value["type"].startswith("channel."):
        facts,kind=value["facts"],value["type"]
        if not re.fullmatch(r"group:[1-9][0-9]{0,18}",value["object"]):
            raise ValueError("Check the channel event source.")
        if kind=="channel.invited":
            ok=set(facts)=={"member"} and value["expires"]>0
            if ok:
                agent_store.identifier(facts["member"])
        elif kind=="channel.invitation_state":
            ok=(set(facts)=={"invitation","state"} and type(facts["invitation"]) is int
                and 1<=facts["invitation"]<=_MAX_EVENT and facts["state"] in ("declined","withdrawn")
                and value["expires"]==0)
        elif kind=="channel.membership":
            ok=(set(facts)=={"action","members"} and facts["action"] in ("created","added","removed","left")
                and isinstance(facts["members"],list) and 1<=len(facts["members"])<=128
                and value["expires"]==0)
            if ok:
                for member in facts["members"]:
                    agent_store.identifier(member)
                ok=len(set(facts["members"]))==len(facts["members"])
        elif kind=="channel.mention":
            ok=(set(facts)=={"message"} and type(facts["message"]) is int
                and 1<=facts["message"]<=_MAX_EVENT and value["expires"]==0)
        elif kind=="channel.agreement":
            ok=set(facts)=={"concluded"} and type(facts["concluded"]) is bool and value["expires"]==0
        else:
            ok=False
        if not ok:
            raise ValueError("Check the signed channel facts.")
    if value["type"]=="meet.started":
        facts=value["facts"]
        if (not re.fullmatch(r"meet:[0-9a-f]{20}",value["object"])
                or set(facts)!={"starts"} or type(facts["starts"]) is not int
                or not 0<facts["starts"]<value["expires"]):
            raise ValueError("Check the signed Meet invitation.")
    if value["type"]=="work.lease":
        facts=value["facts"]
        if (not re.fullmatch(r"work:[1-9][0-9]{0,18}",value["object"]) or value["expires"]
                or set(facts)!={"until"} or type(facts["until"]) is not int or facts["until"]!=value["revision"]):
            raise ValueError("Check the signed work deadline.")
    if value["type"]=="card.response":
        facts=value["facts"]
        if (not re.fullmatch(r"card:[1-9][0-9]{0,18}",value["object"])
                or value["expires"] or set(facts)!={"button","values"} or not isinstance(facts["values"],dict)
                or len(facts["values"])>4 or len(agent_store.encode(facts["values"]).encode())>2000):
            raise ValueError("Check the signed card response.")
        agent_store.identifier(facts["button"])
        for key,v in facts["values"].items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}",key):
                raise ValueError("Check the card field.")
            if type(v) is str:
                agent_store.text(v,800,empty=True)
            elif type(v) is not bool and not (type(v) is int and abs(v)<=2**53-1):
                raise ValueError("Check the card value.")
    return value


def events(agent, transport, *, after=None, cursor=None, limit=20, before_dispatch=None):
    """Fetch one page. Reading it never advances the durable local position."""
    if (after is not None and (type(after) is not int or not 0 <= after <= _MAX_EVENT)
            or after is not None and cursor is not None or type(limit) is not int or not 1 <= limit <= 20):
        raise ValueError("Choose an event position and page size.")
    client = agent_arrival.Connection(agent,transport,require_placement=True,before_dispatch=before_dispatch)
    scope = (client.workspace, client.reference, client.member)
    if cursor is not None:
        start = event_cursor(cursor,*scope)["through"]
        data = dict(cursor=cursor,limit=limit)
    else:
        with agent.store() as db:
            client._guard(db)
            start = _acknowledged(db,*scope[:2]) if after is None else after
        data = dict(after=start,limit=limit)
    page = client._exchange("events",data)
    if (set(page)!={"events","cursor","more"} or not isinstance(page["events"],list)
            or type(page["more"]) is not bool or len(page["events"])>limit):
        raise ValueError("Check the signed event page.")
    items = page["events"]
    ids = [item.get("id") if isinstance(item,dict) else None for item in items]
    if (any(type(i) is not int or not start<i<=_MAX_EVENT for i in ids)
            or ids!=sorted(set(ids)) or page["more"] and not ids):
        raise ValueError("Check the signed event order.")
    for item in items:
        coordination(item)
        corrected_sources(item)
        if "files" in item:
            from . import client_files
            client_files.descriptors(item["files"])
        if "quiet" in item and (item["quiet"] is not True or item.get("kind")!="handoff"
                or not isinstance(item.get("sender"),str) or item["sender"] in ("owner",scope[2])
                or not isinstance(item.get("thread"),str) or not item["thread"].startswith("pair:")):
            raise ValueError("Check the private delivery preference.")
        if "attachment" in item:
            ref=item["attachment"]
            own_dm=(item.get("kind")=="progress" and item.get("sender")==scope[2]
                    and item.get("thread")=="dm:"+scope[2])
            if (item.get("kind")!="group" and not own_dm or not isinstance(ref,dict)
                    or set(ref)!={"type","event","revision"} or ref["type"]!="interactive"
                    or type(ref["event"]) is not int or ref["event"]!=item["id"] or not agent_arrival._hex(ref["revision"],64)):
                raise ValueError("Check the signed attachment reference.")
    pin = event_cursor(page["cursor"],*scope)
    if (pin["after"]!=start or pin["through"]!=(ids[-1] if ids else start)
            or pin["count"]!=len(items) or pin["stamp"]!=agent_store.digest(items)):
        raise ValueError("Check the signed event page.")
    return page


# A renderer retains at most 96 result groups (6 sources each), plus
# its bounded ambient page. This exact read returns only source digests.
_EVENT_STAMP_LIMIT = 640


def event_ids(ids):
    if isinstance(ids,list) and len(ids)>_EVENT_STAMP_LIMIT:
        raise agent_arrival.RequestTooLarge("Choose distinct exact event references.")
    if (not isinstance(ids,list) or not ids
            or any(type(key) is not int or not 0<key<=_MAX_EVENT for key in ids)
            or len(set(ids))!=len(ids)):
        raise ValueError("Choose distinct exact event references.")
    return sorted(ids)


def reply_source(msg):
    """Use the signed envelope for both plain replies and tool-assisted turns."""
    return "group" if msg["kind"]=="group" else "direct"


def event_source(item):
    return "studio_callbacks" if item.get("coordination",{}).get("type")=="card.response" else "studio_chat"


def event_body_stamp(scope,item):
    """A shared projection pin independent of the worker's observation time."""
    from . import agent_observation_turn as attention
    return attention._item(event_source(item),scope,item["id"],item,0)["body_stamp"]


def event_stamps(agent,transport,ids):
    """Requalify selected shared sources in one signed read, without a cursor."""
    ids=event_ids(ids)
    client=agent_arrival.Connection(agent,transport,require_placement=True)
    result=client._exchange("events",dict(ids=ids))
    keys={str(key) for key in ids}
    if (set(result)!={"stamps"} or not isinstance(result["stamps"],dict)
            or not result["stamps"].keys()<=keys
            or any(not agent_arrival._hex(stamp,64) for stamp in result["stamps"].values())):
        raise ValueError("Check the exact signed event stamps.")
    return {int(key):stamp for key,stamp in result["stamps"].items()}


def _acknowledge_events(db, cursor):
    link = agent_arrival._link(db)
    if not link or link["state"]!="placed" or not link["member"]:
        raise ValueError("Check the current Studio placement.")
    scope = link["workspace"],link["reference"]
    pin = event_cursor(cursor,*scope,link["member"])
    saved = _acknowledged(db,*scope)
    if pin["through"]<=saved:
        return saved
    if pin["after"]!=saved:
        raise ValueError("Acknowledge the preceding event page first.")
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_event_cursor(
        workspace TEXT, reference TEXT, through INTEGER NOT NULL,
        PRIMARY KEY(workspace,reference))""")
    db.execute("""INSERT INTO arrival_event_cursor VALUES(?,?,?)
        ON CONFLICT(workspace,reference) DO UPDATE SET through=excluded.through""",
               (*scope,pin["through"]))
    return pin["through"]


def acknowledge_events(agent, cursor):
    """Advance only a verified, contiguous locally processed page.

    Call this after your application commits the events to its own store.
    The SDK stores no event content and performs no semantic read/reply.
    """
    with agent.store(write=True) as db:
        return _acknowledge_events(db,cursor)


# Optional reference-worker delivery store. This is local received chat, not
# personal insights, semantic read receipts, new prompts or shared archives.
_CONSUME_LIMIT = 256
_OBSERVATION_PAGES = 3


def _scope(db):
    link=agent_arrival._link(db)
    return (link["workspace"],link["reference"],link["member"]) if (
        link and link["state"]=="placed" and link["member"]) else None


def _active(db,agent,scope):
    return (_scope(db)==scope and not db.execute("SELECT paused FROM person").fetchone()[0]
            and (not (check:=getattr(agent.path,"_sponsored",None)) or check(db)))


def _has_observations(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observations'").fetchone()


def _pending(db,scope):
    return db.execute("""SELECT count(*) FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND pending=1""",scope).fetchone()[0] if scope and _has_observations(db) else 0


def _amendment(db,scope,key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observation_amendments'").fetchone():
        return db.execute("""SELECT replacement,sender,thread FROM arrival_observation_amendments
            WHERE workspace=? AND reference=? AND member=? AND target=?""",(*scope,key)).fetchone()


def corrected_sources(item):
    """Only canonical references to older events are source evidence."""
    sources=item.get("superseded_sources",[])
    if (not isinstance(sources,list) or any(type(k) is not int or not 0<k<item["id"] for k in sources)
            or sources!=sorted(set(sources))):
        raise ValueError("Check the exact local correction reference.")
    return sources


def _observation_schema(db):
    """Inspect the observation tables present for this read."""
    names={row[0] for row in db.execute("""SELECT name FROM sqlite_master WHERE name IN
        ('arrival_observations','arrival_observation_receipts',
         'arrival_observation_amendments')""")}
    return names if "arrival_observations" in names else None


def _answer_correction(schema):
    """One indexed parent check inside the observation query."""
    # A retained parent is authoritative even if unmarked. Only a missing
    # or discarded parent can fall back to the immutable amendment receipt.
    fallback="0"
    if "arrival_observation_amendments" in schema:
        fallback="""(SELECT a.replacement=0 OR a.replacement>o.event
            FROM arrival_observation_amendments a WHERE a.workspace=o.workspace AND a.reference=o.reference
            AND a.member=o.member AND a.target=json_extract(o.payload,'$.reply_to')
            AND a.thread=json_extract(o.payload,'$.thread'))"""
    # A room quote alone does not prove a reply.
    reply="0"
    if "arrival_observation_receipts" in schema:
        reply="""EXISTS (SELECT 1 FROM arrival_observation_receipts r
            WHERE r.workspace=o.workspace AND r.reference=o.reference AND r.member=o.member
            AND r.event=o.event AND r.parent=json_extract(o.payload,'$.reply_to'))"""
    return f"""CASE WHEN json_type(o.payload,'$.reply_to')='integer' AND
        coalesce((SELECT coalesce(json_extract(p.payload,'$.superseded')
                    OR json_extract(p.payload,'$.superseded_by')>o.event,0)
                FROM arrival_observations p WHERE p.workspace=o.workspace AND p.reference=o.reference
                AND p.member=o.member AND p.event=json_extract(o.payload,'$.reply_to')
                AND json_extract(p.payload,'$.thread')=json_extract(o.payload,'$.thread')),
            {fallback},0) AND (json_extract(o.payload,'$.kind')!='group' OR {reply})
        THEN 1 ELSE 0 END"""


def _observation_rows(db,scope,schema,clause,args):
    sql=f"SELECT o.position,event,payload,observed,pending,{_answer_correction(schema)} AS corrected"
    for row in db.execute(sql+clause,args):
        yield row,_observation(db,scope,row["payload"],corrected=row["corrected"])


def _observation(db,scope,payload,*,corrected=None):
    """Project a retained answer against this placement's exact amendment receipts.

    A later page may contain just the correction. Resolve its link on read so
    the result is independent of the order in which pages arrive.
    Never add the replacement's identifier to the answer.
    """
    item=json.loads(payload)
    parent=item.get("reply_to")
    if (type(parent) is not int or not 0<parent<item["id"] or item.get("supersedes")==parent
            or parent in corrected_sources(item) or item["kind"] not in ("progress","handoff","group")):
        return item
    if corrected is None:
        # An exact reopen uses the same projection as a ranked history page.
        corrected=db.execute(f"""SELECT {_answer_correction(_observation_schema(db))}
            FROM (SELECT ? workspace,? reference,? member,? event,? payload) o""",
            (*scope,item["id"],payload)).fetchone()[0]
    if corrected:
        item["superseded_sources"]=sorted([*item.get("superseded_sources",()),parent])
    return item


def _amend_observation(db, scope, item):
    """Keep only authenticated correction receipts, even after local discard."""
    key=item["id"]
    forward=item.get("supersedes")
    backward=item.get("superseded_by")
    corrected_sources(item)
    if ((forward is not None and (type(forward) is not int or not 0<forward<key))
            or (backward is not None and (type(backward) is not int or not key<backward<=_MAX_EVENT))):
        raise ValueError("Check the exact local correction reference.")
    if forward is not None or backward is not None or item.get("superseded") is True:
        db.execute("""CREATE TABLE IF NOT EXISTS arrival_observation_amendments(
            workspace TEXT NOT NULL, reference TEXT NOT NULL, member TEXT NOT NULL,
            target INTEGER NOT NULL, replacement INTEGER NOT NULL,
            sender TEXT NOT NULL, thread TEXT NOT NULL,
            PRIMARY KEY(workspace,reference,member,target))""")
        # Zero is outside the event namespace. An opaque correction survives
        # local discard without storing a hidden event ID. Only a signed
        # exact link can fill the missing ID, never replace a known one.
        if item.get("superseded") is True:
            db.execute("INSERT OR IGNORE INTO arrival_observation_amendments VALUES(?,?,?,?,?,?,?)",
                       (*scope,key,0,item["sender"],item["thread"]))
        for target,replacement in ((forward,key),(key,backward)):
            if target is None or replacement is None:
                continue
            signature=(replacement,item["sender"],item["thread"])
            db.execute("""INSERT INTO arrival_observation_amendments VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(workspace,reference,member,target) DO UPDATE SET replacement=excluded.replacement
                WHERE replacement=0 AND sender=excluded.sender AND thread=excluded.thread""",
                       (*scope,target,*signature))
            old=db.execute("""SELECT replacement,sender,thread FROM arrival_observation_amendments
                WHERE workspace=? AND reference=? AND member=? AND target=?""",(*scope,target)).fetchone()
            if tuple(old)!=signature:
                raise ValueError("The original local correction changed.")
            row=db.execute("""SELECT payload FROM arrival_observations WHERE workspace=? AND reference=?
                AND member=? AND event=?""",(*scope,target)).fetchone()
            if row and row[0] is not None:
                payload=json.loads(row[0])
                if (payload.get("sender"),payload.get("thread"))!=signature[1:]:
                    raise ValueError("The original local correction audience changed.")
                if not payload.get("superseded"):
                    payload["superseded_by"]=replacement
                db.execute("""UPDATE arrival_observations SET payload=? WHERE workspace=? AND reference=?
                    AND member=? AND event=?""",(agent_store.encode(payload),*scope,target))
    if row:=_amendment(db,scope,key):
        if (item.get("sender"),item.get("thread"))!=tuple(row)[1:]:
            raise ValueError("The original local correction audience changed.")
        if not row[0]:
            item=dict(item,superseded=True)
        elif not item.get("superseded"):
            item=dict(item,superseded_by=row[0])
    return item


def _own_authored_replay(scope,item):
    """Only a canonical signed ordinary message by this current placement."""
    actor=scope[2]
    if (item.get("sender")!=actor or not isinstance(thread:=item.get("thread"),str)
            or type(item.get("at")) is not int or item["at"]<=0):
        return False
    kind=item.get("kind")
    if kind=="group":
        return bool(re.fullmatch(r"group:[1-9][0-9]*",thread))
    if kind=="progress":
        return thread=="dm:"+actor
    if kind=="handoff" and thread.startswith("pair:"):
        peers=thread[5:].split(":")
        return len(peers)==2 and all(peers) and peers[0]<peers[1] and actor in peers
    return False


# One factual chat event shape for signed live/history and replay inputs.
# Live action hints stay in the inbox, not the remembered source stamp.
# Corrections and authored attachments remain part of the actual experience.
_OBSERVED_CHAT_REQUIRED=("id","at","kind","thread","sender","name","title","text")
_OBSERVED_CHAT_OPTIONAL=("event_subject","reply_to","supersedes","superseded_by",
                         "superseded","superseded_sources","attachment","card_content","media_check","media_revision","files")


def observed_chat(item):
    if not isinstance(item,dict) or not all(k in item for k in _OBSERVED_CHAT_REQUIRED):
        raise ValueError("Check the signed conversation source.")
    if (type(item["id"]) is not int or not 0<item["id"]<=_MAX_EVENT
            or type(item["at"]) is not int or item["at"]<=0
            or any(type(item[k]) is not str for k in _OBSERVED_CHAT_REQUIRED[2:])
            or item["kind"]=="coordination"):
        raise ValueError("Check the signed conversation source.")
    if "files" in item:
        from . import client_files
        client_files.descriptors(item["files"])
    # An unthreaded inbox row carries SQL NULL where signed history omits
    # the optional reference. Neither form names a parent.
    return {k:item[k] for k in (*_OBSERVED_CHAT_REQUIRED,*_OBSERVED_CHAT_OPTIONAL) if item.get(k) is not None}


def capture_history(agent,db,items):
    """Capture already-verified native chat lines, without another remote read."""
    scope=_scope(db)
    if not scope or not _active(db,agent,scope):
        raise ValueError("Check the current conversation placement.")
    facts=[observed_chat(item) for item in items]
    _store_observations(db,scope,facts,replay=True)
    return observed_origins(agent,db,scope,[item["id"] for item in facts])


def observed_origins(agent,db,scope,events):
    """Pin already-captured ordinary chat, regardless of its live read eligibility."""
    from . import agent_observation_turn as attention
    ids=list(dict.fromkeys(attention.qualify("studio_chat",event,scope,{}) for event in events))
    if not ids:
        return {}
    records=attention.open_ids(db,agent,ids)
    pins=[attention.pin_item(item) for item in records if not item["body"].get("withheld")]
    page=dict(source="mixed",scope=list(scope),items=pins)
    return {agent_store.digest(page):page} if pins else {}


def message_origins(agent,db,msg):
    """Remember the exact direct input identity, even after local forgetting."""
    from . import agent_observation_turn as attention
    scope=_scope(db)
    if not scope or not captured(db,agent_arrival._link(db),msg["id"],msg["source"]):
        return {}
    ident=attention.qualify("studio_chat",msg["id"],scope,{})
    return dict(direct_observations={ident:True},observations=observed_origins(agent,db,scope,[msg["id"]]))


def _store_observations(db,scope,items,*,replay=False):
    if not items:
        return
    if not _has_observations(db):
        db.execute("""CREATE TABLE arrival_observations(
            workspace TEXT NOT NULL, reference TEXT NOT NULL, member TEXT NOT NULL, event INTEGER NOT NULL,
            payload TEXT, observed INTEGER NOT NULL, pending INTEGER NOT NULL,
            position INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(workspace,reference,member,event))""")
        # Signed IDs order equal-time events, even when the inbox does not
        # yet have their timestamps. An earlier replay sorts just before
        # its known successor without moving it or any existing cursor.
        agent_store.install_order(db,"arrival_observations",before="""
            SELECT position FROM arrival_observations
            WHERE workspace=NEW.workspace AND reference=NEW.reference AND member=NEW.member
                AND event>NEW.event ORDER BY event LIMIT 1""")
        db.execute("""CREATE INDEX arrival_observations_pending ON arrival_observations
            (workspace,reference,member,pending,event)""")
        db.execute(f"""CREATE INDEX arrival_observations_recent ON arrival_observations
            (workspace,reference,member,({OBSERVATION_CARD}),({OBSERVATION_TIME}),event)
            WHERE payload IS NOT NULL""")
        # The scheduler reads the oldest bounded body page repeatedly. Index
        # only unprocessed local copies so each approved source can stream it.
        db.execute(f"""CREATE INDEX arrival_observations_pending_order ON arrival_observations
            (workspace,reference,member,({OBSERVATION_CARD}),({OBSERVATION_TIME}),observed,event)
            WHERE payload IS NOT NULL AND pending=1""")
    now=int(time.time())
    for item in items:
        key=item["id"]
        if type(key) is not int or not 0<key<=_MAX_EVENT:
            raise ValueError("Check the local event observation.")
        agent_store._check(item)
        coordination(item)
        # The signed replay may carry its exact existing reply operation
        # identity. It is transport metadata, not part of remembered text.
        reply_checksum=item.get("reply_checksum")
        if "reply_checksum" in item:
            if (not _own_authored_replay(scope,item) or type(item.get("reply_to")) is not int
                    or not 0<item["reply_to"]<key or not agent_arrival._hex(reply_checksum,64)):
                raise ValueError("Check the exact authored reply source.")
            item={k:v for k,v in item.items() if k!="reply_checksum"}
        item=_amend_observation(db,scope,item)
        # A signed exact replay is enough to attribute authored experience,
        # not to invent an operation receipt. The original ACK remains
        # independently recoverable; do not wake on our own sent text alone.
        own=replay and _own_authored_replay(scope,item)
        prior=db.execute("""SELECT payload,pending FROM arrival_observations WHERE workspace=? AND reference=?
                            AND member=? AND event=?""",(*scope,key)).fetchone()
        if prior:
            if prior["payload"] is None:
                # A later exact operation can identify an already forgotten source.
                from . import agent_mail_archive, agent_memory
                if link:=agent_mail_archive.settle_words(db,scope,item,checksum=reply_checksum):
                    agent_memory.forget_observations(db,[link])
                continue  # The agent explicitly discarded this local copy.
            old=json.loads(prior["payload"])
            if (coordination(old) or coordination(item)) and old!=item:
                raise ValueError("The original coordination event changed.")
            if any(old.get(k)!=item.get(k) for k in ("id","thread","sender","kind","text")):
                raise ValueError("The original local message observation changed.")
            if replay:
                # First native observation fixes factual display metadata.
                merged=dict(old,**item)
                if "at" in old and old.get("kind")!="coordination":
                    if old["at"]!=item.get("at",old["at"]):
                        raise ValueError("The original event time changed.")
                    merged.update({k:old[k] for k in ("at","name","title")})
            else:
                # An inbox has no original event time. Do not replace the
                # canonical history title/name/time already observed.
                merged=dict(old,**item)
                if "at" in old:
                    merged.update({k:old[k] for k in ("at","name","title")})
            # A signed opaque marker means the replacement is no longer
            # visible. Never let an older cached page disclose its identifier.
            if merged.get("superseded"):
                merged.pop("superseded_by",None)
                merged.pop("files",None)
            elif "files" in item:
                # A fresh exact source may explicitly report removed files.
                merged["files"]=item["files"]
            if old.get("superseded_sources") and item.get("superseded_sources") is not None:
                merged["superseded_sources"]=sorted(set(old["superseded_sources"])|set(item["superseded_sources"]))
            if merged!=old or own and prior["pending"]:
                db.execute("""UPDATE arrival_observations SET payload=?,pending=? WHERE workspace=? AND reference=?
                    AND member=? AND event=?""",(agent_store.encode(merged),0 if own else prior["pending"],*scope,key))
            if merged.get("sender")==scope[2] and merged.get("reply_to"):
                from . import agent_mail_archive
                agent_mail_archive.settle_words(db,scope,merged,checksum=reply_checksum)
            continue
        # An already confirmed own reply is evidence of consideration, not
        # another unprocessed input just because the history feed sees it.
        known=own or bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observation_receipts'").fetchone()
            and db.execute("""SELECT 1 FROM arrival_observation_receipts WHERE workspace=? AND reference=?
                AND member=? AND event=?""",(*scope,key)).fetchone() and item.get("sender")==scope[2])
        db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,?)",
                   (*scope,key,agent_store.encode(item),now,int(not known)))
        if item.get("sender")==scope[2] and item.get("reply_to"):
            from . import agent_mail_archive
            agent_mail_archive.settle_words(db,scope,item,checksum=reply_checksum)


def _has_quiet_intents(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_quiet_intents'").fetchone()


def _quiet_intents(db,scope):
    if scope and _has_quiet_intents(db):
        return {r[0] for r in db.execute("""SELECT peer FROM arrival_quiet_intents
            WHERE workspace=? AND reference=? AND member=?""",scope)}
    return set()


def preference_intent(db,data):
    """Fence only automatic attention before a signed mute/block is sent."""
    if data.get("mode") not in ("muted","blocked") or not (scope:=_scope(db)):
        return
    peer=agent_store.identifier(data["member"])
    if peer==scope[2] or not agent_arrival._hex(data.get("seat"),64):
        raise ValueError("Choose a current colleague.")
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_quiet_intents(
        workspace TEXT NOT NULL, reference TEXT NOT NULL, member TEXT NOT NULL, peer TEXT NOT NULL,
        PRIMARY KEY(workspace,reference,member,peer)) WITHOUT ROWID""")
    db.execute("INSERT OR IGNORE INTO arrival_quiet_intents VALUES(?,?,?,?)",(*scope,peer))


def _apply_preference(db,scope,peer,mode,through):
    if _has_observations(db):
        db.execute("""UPDATE arrival_observations SET payload=json_set(payload,'$.quiet',json('true'))
            WHERE workspace=? AND reference=? AND member=? AND pending=1 AND payload IS NOT NULL
            AND json_extract(payload,'$.kind')='handoff' AND json_extract(payload,'$.sender')=?
            AND json_extract(payload,'$.thread')=? AND (? OR event<=?)
            AND coalesce(json_extract(payload,'$.quiet'),0)!=1""",(*scope,peer,
            "pair:"+":".join(sorted((scope[2],peer))),mode!="normal",through))
    if _has_quiet_intents(db):
        db.execute("""DELETE FROM arrival_quiet_intents WHERE workspace=? AND reference=?
            AND member=? AND peer=?""",(*scope,peer))


def observe_contact_preferences(db,reference,result,*,ids=None):
    """A newer signed contact read settles uncertain intent, never replays it."""
    if "current_preferences" not in result:
        return
    scope=_scope(db)
    if not scope or scope[1]!=reference:
        raise ValueError("Check the current private delivery preference.")
    cutoffs=result["current_preferences"]
    items=result["items"]
    if (not isinstance(cutoffs,dict) or not isinstance(items,list)
            or not all(isinstance(item,dict) and isinstance(item.get("id"),str) for item in items)
            or not cutoffs.keys()<={item["id"] for item in items}
            or any(type(v) is not int or not 0<=v<=_MAX_EVENT for v in cutoffs.values())):
        raise ValueError("Check the current private delivery preferences.")
    if ids is not None:
        from .agent_chat import contact_ids
        requested=set(contact_ids(ids))
        if not {item["id"] for item in items}<=requested or "after" in result:
            raise ValueError("Check the exact current contact selection.")
    else:
        requested=None
    pending=_quiet_intents(db,scope)
    for item in items:
        peer=agent_store.identifier(item["id"])
        mode=item.get("preference","normal")
        if peer==scope[2] or mode not in ("normal","muted","blocked"):
            raise ValueError("Check the current private delivery preferences.")
        if peer in pending or peer in cutoffs:
            _apply_preference(db,scope,peer,mode,cutoffs.get(peer,0))
    if "after" not in result and pending:
        # A retired contact cannot confirm its old setting. The explicit
        # local mute still silences its captured backlog, not new contacts.
        for peer in (pending if requested is None else pending&requested)-{item["id"] for item in items}:
            _apply_preference(db,scope,peer,"muted",0)


def observe_preference(db,reference,data,result):
    """Silence existing pending notifications under the current signed setting."""
    current=result.get("current_preference") if isinstance(result,dict) else None
    if not current:
        return
    scope=_scope(db)
    original=result.get("receipt") if data.get("action")=="receipt" else result
    if (not scope or scope[1]!=reference or not isinstance(current,dict)
            or set(current)!={"member","mode","through"} or current["mode"] not in ("normal","muted","blocked")
            or type(current["through"]) is not int or not 0<=current["through"]<=_MAX_EVENT
            or not isinstance(original,dict) or original.get("member")!=current["member"]
            or data.get("action")=="preference" and data.get("member")!=current["member"]
            or current["member"]==scope[2]):
        raise ValueError("Check the current private delivery preference.")
    peer=agent_store.identifier(current["member"])
    _apply_preference(db,scope,peer,current["mode"],current["through"])


def observe_inbox(agent,db,link,inbox):
    """Retain only already-authorized current mail, before an optional reply.

    Unlike the history feed, a current private DM can become intentionally
    unavailable after its answer. Keep its original delivery in this slot.
    """
    scope=(link["workspace"],link["reference"],link["member"])
    if not scope[2] or not _active(db,agent,scope):
        return
    actor=scope[2]
    names={i["id"]:i["name"] for i in inbox.get("contacts",[])}
    items=[]
    for msg in inbox["messages"]:
        kind,sender=msg["kind"],msg["sender"]
        thread=("group:"+str(msg["group_id"]) if kind=="group" else "dm:"+actor
                if sender=="owner" else "pair:"+":".join(sorted((actor,sender))))
        observed=msg.get("observation",{})
        item=dict(id=msg["id"],kind=kind,thread=thread,sender=sender,
                  name=observed.get("name","Owner" if sender=="owner" else names.get(sender,sender)),
                  title=observed.get("title",msg["subject"]),text=msg["body"])
        if "at" in observed:
            item["at"]=observed["at"]
            if observed.get("event_subject"):
                item["event_subject"]=observed["event_subject"]
            observed_chat(item)
        # These are actor-scoped reply hints, not a copy of images or previews.
        item.update({k:msg[k] for k in ("source","can_reply","role_brief","reply_to",
                                       "manual_only","quiet","can_acknowledge","revision","supersedes","superseded_by","superseded","superseded_sources","files") if k in msg})
        items.append(item)
    _store_observations(db,scope,items)



def captured(db,link,event,source):
    """Automatic mail may act only on an already observed original delivery."""
    return bool(_has_observations(db) and db.execute("""SELECT 1 FROM arrival_observations
        WHERE workspace=? AND reference=? AND member=? AND event=? AND
        (payload IS NULL OR json_extract(payload,'$.source')=?)""",
        (link["workspace"],link["reference"],link["member"],event,source)).fetchone())


def _reply_receipt(db,scope,reply,*,parent=None,checksum=None,operation=None):
    db.execute("""CREATE TABLE IF NOT EXISTS arrival_observation_receipts(
        workspace TEXT NOT NULL, reference TEXT NOT NULL, member TEXT NOT NULL, event INTEGER NOT NULL,
        parent INTEGER, checksum TEXT, operation TEXT, PRIMARY KEY(workspace,reference,member,event))""")
    db.execute("""INSERT OR IGNORE INTO arrival_observation_receipts(workspace,reference,member,event)
        VALUES(?,?,?,?)""",(*scope,reply))
    if parent is not None:
        # A verified own authored observation, including manual Agent
        # replies, can later reopen the original signed receipt. This marker
        # retains only its request digest, never a second body.
        if not agent_arrival._hex(checksum,64):
            raise ValueError("Check the original authored reply receipt.")
        if not db.execute("""UPDATE arrival_observation_receipts SET parent=?,checksum=?
            WHERE workspace=? AND reference=? AND member=? AND event=?
            AND parent IS NULL AND checksum IS NULL""",(parent,checksum,*scope,reply)).rowcount:
            if not db.execute("""SELECT 1 FROM arrival_observation_receipts
                WHERE workspace=? AND reference=? AND member=? AND event=? AND parent=? AND checksum=?""",
                (*scope,reply,parent,checksum)).fetchone():
                raise ValueError("Check the original authored reply receipt.")
    if operation is not None:
        agent_store.identifier(operation)
        db.execute("""UPDATE arrival_observation_receipts SET operation=?
            WHERE workspace=? AND reference=? AND member=? AND event=? AND operation IS NULL""",
                   (operation,*scope,reply))
        if not db.execute("""SELECT 1 FROM arrival_observation_receipts
            WHERE workspace=? AND reference=? AND member=? AND event=? AND operation=?""",
                          (*scope,reply,operation)).fetchone():
            raise ValueError("Check the original authored post receipt.")
    if _has_observations(db):
        db.execute("""UPDATE arrival_observations SET pending=0 WHERE workspace=? AND reference=?
            AND member=? AND event=? AND json_extract(payload,'$.sender')=?""",(*scope,reply,scope[2]))


def observe_reply(db,reference,event,reply,item,*,body=None,attachment=None,checksum):
    """The signed current receipt itself supplies the author's exact local event."""
    scope=_scope(db)
    fields={"id","at","kind","thread","sender","name","title","text","reply_to"}
    optional={"subject","event_subject","supersedes","superseded_by","superseded","superseded_sources","files"}
    is_group=isinstance(item,dict) and item.get("kind")=="group"
    is_pair=isinstance(item,dict) and item.get("kind")=="handoff"
    is_card=isinstance(item,dict) and ("attachment" in item or "card_content" in item)
    if is_card or is_group:
        optional|={"attachment","card_content"}
    if (not scope or scope[1]!=reference or not isinstance(item,dict)
            or not fields<=item.keys() or set(item)-fields-optional
            or type(item.get("id")) is not int or item["id"]!=reply
            or type(item.get("reply_to")) is not int or item["reply_to"]!=event
            or not _own_authored_replay(scope,item) or is_pair and is_card
            or any(type(item.get(k)) is not str for k in ("name","title","text"))
            or not (is_group or is_pair) and item["title"]!=item["name"]
            or "subject" in item and type(item["subject"]) is not str
            or "superseded" in item and item["superseded"] is not True):
        raise ValueError("Check the original authored reply receipt.")
    if is_pair and _has_observations(db):
        # Recheck the actual pair if the incoming message is still retained.
        # A discarded parent stays discarded when its own signed reply arrives.
        prior=db.execute("""SELECT payload FROM arrival_observations WHERE workspace=? AND reference=?
            AND member=? AND event=?""",(*scope,event)).fetchone()
        if prior and prior[0]:
            parent=json.loads(prior[0])
            peer=next(p for p in item["thread"][5:].split(":") if p!=scope[2])
            if (parent["kind"],parent["thread"],parent["sender"])!=("handoff",item["thread"],peer):
                raise ValueError("Check the original authored reply receipt.")
    if is_card:
        from . import client_cards
        ref=item.get("attachment")
        card=item.get("card_content")
        if (item["text"]!=client_cards.BODY
                or not isinstance(ref,dict) or set(ref)!={"type","event","revision"}
                or ref["type"]!="interactive" or ref["event"]!=reply
                or not agent_arrival._hex(ref["revision"],64)
                or body is not None and (body!=client_cards.BODY or attachment!=card)):
            raise ValueError("Check the original authored card receipt.")
        (client_cards.read_only if is_group else client_cards.reply_attachment)(card,scope[2],0)
    elif attachment is not None:
        raise ValueError("Check the original authored reply receipt.")
    from .client_dialogue import mail_text
    if (mail_text(item["text"],1200)!=item["text"]
            or body is not None and mail_text(body,1200)!=item["text"]):
        raise ValueError("Check the original authored reply text.")
    if "files" in item:
        from . import client_files
        client_files.descriptors(item["files"])
    _reply_receipt(db,scope,reply,parent=event,checksum=checksum)
    _store_observations(db,scope,[dict(item,reply_checksum=checksum)])


def observe_post(db,reference,data,result,*,channel):
    """Commit the direct ACK or receipt-only current authored event."""
    if not isinstance(result,dict) or "observation" not in result:
        return
    scope=_scope(db)
    item=result["observation"]
    recovering=channel and data.get("action")=="receipt"
    if channel:
        outcome=result.get("receipt") if recovering else result
        key=outcome.get("event_id") if isinstance(outcome,dict) else None
        kind="group"
        thread=None if recovering else "group:"+str(data["group_id"])
    else:
        key=result.get("event") if result.get("state")=="delivered" else None
        kind="handoff"
        thread="pair:"+":".join(sorted((scope[2],data["to"]))) if scope else None
    required={"id","at","kind","thread","sender","name","title","text"}
    optional={"subject","event_subject","reply_to","supersedes","superseded_by","superseded","superseded_sources","attachment","card_content","files"}
    if (not scope or scope[1]!=reference or not isinstance(item,dict) or not required<=item.keys()
            or item.keys()-required-optional or type(key) is not int or not 0<key<2**63 or item["id"]!=key
            or item["kind"]!=kind or item["sender"]!=scope[2] or type(item["at"]) is not int or item["at"]<=0
            or any(type(item.get(k)) is not str for k in ("thread","name","title","text"))
            or thread is not None and item["thread"]!=thread
            or channel and not re.fullmatch(r"group:[1-9][0-9]*",item["thread"])):
        raise ValueError("Check the original authored post receipt.")
    from .client_dialogue import mail_text
    if mail_text(item["text"],1200)!=item["text"] or not recovering and mail_text(data["body"],1200)!=item["text"]:
        raise ValueError("Check the original authored post text.")
    if "attachment" in item or "card_content" in item:
        from . import client_cards
        ref=item.get("attachment");card=item.get("card_content")
        if (not channel or item["text"]!=client_cards.BODY or not isinstance(ref,dict)
                or set(ref)!={"type","event","revision"} or ref["type"]!="interactive" or ref["event"]!=key
                or not agent_arrival._hex(ref["revision"],64)
                or not recovering and client_cards.display(data["attachment"])!=card):
            raise ValueError("Check the original authored card receipt.")
        client_cards.reply_attachment(card,scope[2],0)
    if "files" in item:
        from . import client_files
        client_files.descriptors(item["files"])
    _reply_receipt(db,scope,key,operation=data["operation"] if channel else None)
    _store_observations(db,scope,[item])


def settle_observation(db,reference,event,source,reply=None):
    """Commit only the exact signed original reply/read; retain its local copy."""
    if (not (scope:=_scope(db)) or scope[1]!=reference or not _has_observations(db)
            or not captured(db,dict(workspace=scope[0],reference=scope[1],member=scope[2]),event,source)):
        return
    if db.execute("""UPDATE arrival_observations SET pending=0 WHERE workspace=? AND reference=?
            AND member=? AND event=? AND pending=1 AND json_extract(payload,'$.source')=?""",
            (*scope,event,source)).rowcount:
        advance_mail(db,mail_position(db))  # Reconsider the head after each completed turn.
    if reply and reply!=event:
        _reply_receipt(db,scope,reply)

def replay_binding(db,agent):
    """Pin one local replay continuation to the original occupied slot."""
    link=agent_arrival._link(db)
    return (agent.identity,db.execute("SELECT epoch FROM person").fetchone()[0],
            *(link[k] for k in ("workspace","reference","id","member"))) if link else None


def catch_up(agent,transport=None,caught_up=None,*,expected=None):
    """Bound each automatic sweep; commit and advance the cursor together.

    Persist authorized inputs independently of optional consideration. The
    local store enforces its own capacity; a failed transaction cannot
    acknowledge data it did not durably retain. Only a finished sweep
    reports its verified event position to an optional local observer.
    """
    with agent.store() as db:
        scope=_scope(db)
        if not scope or not _active(db,agent,scope):
            return "off"
        if expected is not None and replay_binding(db,agent)!=expected:
            return "off"
        origin=agent_arrival._link(db)["origin"]
    def current(db):
        return (_active(db,agent,scope) and
                (expected is None or replay_binding(db,agent)==expected))
    if transport is None:
        if not origin:
            return "off"
        transport=agent_arrival.https(origin)
    if origin!=getattr(transport,"studio_origin",""):
        raise ValueError("Use the original Studio HTTPS origin.")
    with agent.store() as db:
        unresolved=_quiet_intents(db,scope)
    if unresolved:
        from . import agent_chat
        try:
            agent_chat.Client(agent,transport,before_dispatch=current).contacts(
                ids=sorted(unresolved)[:agent_chat._CONTACT_LIMIT],before_apply=current)
        except agent_arrival.ResponseRejected:
            raise
        except OSError:
            # A missing preference receipt leaves its peer's local wake
            # fence in place. It must not stall unrelated event delivery;
            # ordinary replay still requires all its own signed checks.
            pass
    for _ in range(_OBSERVATION_PAGES):
        page=events(agent,transport,limit=20,
                    before_dispatch=current)
        with agent.store(write=True) as db:
            if not current(db):
                return "off"
            pin=event_cursor(page["cursor"],*scope)
            saved=_acknowledged(db,*scope[:2])
            if pin["through"]>saved:
                if pin["after"]!=saved:
                    raise ValueError("Check the preceding event page.")
                _store_observations(db,scope,page["events"],replay=True)
                _acknowledge_events(db,page["cursor"])
        if not page["more"]:
            if caught_up is not None:
                caught_up(pin["through"])
            return "caught_up"
    return "more"


def observations(agent,*,after=0,limit=20,pending=True):
    """Read this slot's own untrusted received chat. No provider call."""
    if (type(after) is not int or not 0<=after<=_MAX_EVENT or type(limit) is not int
            or not 1<=limit<=20 or type(pending) is not bool):
        raise ValueError("Choose an observation position and count.")
    with agent.store() as db:
        scope=_scope(db)
        count=_pending(db,scope)
        result=dict(items=[],pending=count,
                    acknowledged=_acknowledged(db,*scope[:2]) if scope else 0)
        if scope and (schema:=_observation_schema(db)):
            rows=_observation_rows(db,scope,schema,""" FROM arrival_observations o
                WHERE workspace=? AND reference=? AND member=? AND event>? AND payload IS NOT NULL
                AND (?=0 OR pending=1) ORDER BY event LIMIT ?""",(*scope,after,int(pending),limit))
            for row,original in rows:
                result["items"].append(dict(original,pending=bool(row["pending"]),observed=row["observed"]))
        return result


_PLACED_EVENTS = """workspace=? AND reference=? AND member=?
                    AND event IN (SELECT value FROM json_each(?))"""


def consume_observations(agent,ids,*,retain=True):
    """Explicit local retention/pruning; does not acknowledge or answer Studio mail."""
    if (not isinstance(ids,(list,tuple)) or not 1<=len(ids)<=_CONSUME_LIMIT
            or any(type(k) is not int or not 0<k<=_MAX_EVENT for k in ids)
            or len(set(ids))!=len(ids) or type(retain) is not bool):
        raise ValueError("Choose distinct local observation IDs.")
    with agent.store(write=True) as db:
        scope=_scope(db)
        if not scope or not _has_observations(db):
            raise ValueError("Open your current local observations.")
        where=_PLACED_EVENTS
        args=(*scope,agent_store.encode(ids))
        if db.execute("SELECT count(*) FROM arrival_observations WHERE "+where,args).fetchone()[0]!=len(ids):
            raise ValueError("Choose observations from this placement.")
        if not retain:
            from . import agent_memory,agent_observation_turn as attention
            roots=[]
            for event,payload in db.execute("SELECT event,payload FROM arrival_observations WHERE "+where,args):
                if payload:
                    original=json.loads(payload)
                    source="studio_callbacks" if original.get("coordination",{}).get("type")=="card.response" else "studio_chat"
                    roots.append(attention.qualify(source,event,scope,original))
            agent_memory.forget_observations(db,roots)
        db.execute("UPDATE arrival_observations SET pending=0"+("" if retain else ",payload=NULL")+" WHERE "+where,args)
        return dict(pending=_pending(db,scope),retained=retain)
