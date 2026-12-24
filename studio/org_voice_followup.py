"""A private call may refer the owner's own words to the same signed worker."""
import json

from . import org_arrival_mail, org_delivery, org_lineage, org_peer_access
from . import org_shared_work, org_store as store, org_voice_access
from .agent_store import digest


SUBJECT = "Voice follow-up"
_HELD = dict(saved=False, queued=False, status="No matching current owner transcript. Ask the owner to repeat the request.")
_UNAVAILABLE = dict(saved=False, queued=False, status="Private worker follow-up is unavailable.")
_WAIT = 8


def _grant(db, call, who, now):
    """None for an invalid call. An authorized call with sharing paused has no work grant."""
    if (not who or who["id"] != call["actor"] or call["room"] or call["channel"] != "Studio call"
            or not org_voice_access.pinned(db, call)
            or org_voice_access.private_transcript(db,call)
            or not org_voice_access.current(db, call, call["deployment"])
            or not db.execute("""SELECT 1 FROM org_calls WHERE id=? AND ticket=? AND actor=?
               AND status='live' AND channel='Studio call' AND room='' AND start<=? AND expires>?""",
               (call["id"], call["ticket"], who["id"], now, now)).fetchone()):
        return
    sharing = org_shared_work.access(db)
    if sharing["enabled"] and sharing["explicit"]:
        return org_peer_access.Scope(db, now, who["id"]).grant
    return ""


def _words(text):
    # A comparison only. The message always comes from the saved transcript.
    return digest(" ".join(text.split()).casefold().rstrip(".?!。！？"))


def _owner_cursor(db, actor):
    return db.execute("""SELECT coalesce(max(l.event_id),0) FROM org_chat_log l
                      JOIN org_events e ON e.id=l.event_id WHERE l.thread=? AND e.member_id='owner'""",
                      ("dm:"+actor,)).fetchone()[0]


def _latest(db, call, at):
    # A flush can split one utterance. Join only adjacent owner fragments with
    # the same gap limit as the browser. Never skip over a withdrawn correction.
    parts = []
    for line in db.execute("""SELECT s.speaker,s.start_ms,s.end_ms,s.note,s.after_event,n.body,n.member_id,n.withdrawn_at,
                  n.superseded_by FROM org_spoken s JOIN org_notes n ON n.id=s.note
                  WHERE s.call=? ORDER BY s.end_ms DESC,s.start_ms DESC,s.note DESC""", (call["id"],)):
        if line["speaker"] != "user":
            if parts:
                break
            continue
        if parts and parts[-1]["start_ms"] - line["end_ms"] > 900:
            break
        if (line["member_id"] != call["actor"] or line["withdrawn_at"] is not None
                or line["superseded_by"] is not None):
            return
        if not parts and not -1000 <= (at-call["start"])*1000-line["end_ms"] <= 45000:
            return
        parts.append(line)
        if len(parts) > 24:
            return
    if parts:
        return [r["note"] for r in parts], " ".join(r["body"] for r in reversed(parts)), parts[0]


def _queue(db, call, who, now, at, expected, grant, *, arriving=()):
    speech = _latest(db, call, at)
    if not speech:
        return
    notes, text, last = speech
    if (not set(arriving).issubset(notes) or _words(text) != expected or len(text) > 650
            or org_delivery._references(dict(sender="owner", body=text))
            or org_lineage.Inputs().filter(db, now, "note", notes)):
        return
    try:
        org_arrival_mail._text(text, 1200)
    except ValueError:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_followups(
               note INTEGER PRIMARY KEY REFERENCES org_notes(id), message INTEGER NOT NULL REFERENCES org_events(id),
               grant TEXT NOT NULL, answer INTEGER REFERENCES org_events(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_voice_followup_dm ON org_voice_followups(message)")
    prior = list(db.execute("""SELECT message FROM org_voice_followups
                    WHERE note IN (SELECT value FROM json_each(?))""", (store.compact(notes),)))
    if prior:
        if len(prior) != len(notes) or len({r[0] for r in prior}) != 1:
            return
        event = prior[0][0]
    else:
        # A typed change can arrive after the spoken request but before the
        # tool. A later, already acknowledged message is safe to speak after.
        if db.execute("""SELECT 1 FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                WHERE l.thread=? AND e.member_id='owner' AND l.event_id>? AND e.created_at>=?""",
                ("dm:"+who["id"], last["after_event"], call["start"]+last["end_ms"]//1000)).fetchone():
            return
        event = store.event(db, now, "owner", "message", SUBJECT, text, peer=who["id"], notify=True)
        db.executemany("INSERT INTO org_voice_followups(note,message,grant) VALUES(?,?,?)",
                       ((note, event, grant) for note in notes))
    # Mark the utterance as already seen by this call. Only the real worker
    # reply should be appended to Live. This is not a hosted work request.
    return dict(saved=True, queued=True, sent=True, message_id=event,
                status="Queued for your independent worker. Its reply will appear in this private chat.")


def _public(receipt):
    return {k:v for k,v in receipt.items() if not k.startswith("_")}


def request(db, call, who, now, call_id, request):
    """Called inside the authenticated, current voice update transaction."""
    grant = _grant(db, call, who, now)
    if grant is None:
        return _UNAVAILABLE
    try:
        text = store.clean(request, 650, "request")
    except ValueError:
        return _HELD
    checksum = digest(["private-voice", text])
    prior = db.execute("SELECT digest,result FROM org_voice_tools WHERE call=? AND request=?",
                       (call["id"], call_id)).fetchone()
    if prior:
        if prior["digest"] != checksum:
            return dict(saved=False, queued=False, status="This tool request ID was already used.")
        receipt = json.loads(prior["result"])
        if "_await" in receipt and (now-receipt["_await"] > _WAIT or receipt["_grant"] != grant):
            return _HELD
        return _public(receipt)
    if not grant:
        # A lost refusal cannot turn into a new instruction after the owner
        # opens sharing. The caller can issue another explicit request.
        db.execute("INSERT INTO org_voice_tools(call,request,digest,result) VALUES(?,?,?,?)",
                   (call["id"], call_id, checksum, store.compact(_UNAVAILABLE)))
        return _UNAVAILABLE
    # A newer request supersedes an unmatched one. Never retain the model's
    # proposed wording or turn it into a later owner message.
    db.execute("""UPDATE org_voice_tools SET result=? WHERE call=?
               AND json_extract(result,'$._await') IS NOT NULL""", (store.compact(_HELD), call["id"]))
    expected = _words(text)
    receipt = _queue(db, call, who, now, now, expected, grant)
    if not receipt:
        seen = db.execute("SELECT coalesce(max(note),0) FROM org_spoken WHERE call=?", (call["id"],)).fetchone()[0]
        receipt = dict(saved=False, queued=False, pending=True,
                       status="No matching transcript yet. Waiting briefly for the owner's exact words.",
                       _await=now, _seen=seen, _expected=expected, _grant=grant,
                       _cursor=_owner_cursor(db, who["id"]))
    db.execute("INSERT INTO org_voice_tools(call,request,digest,result) VALUES(?,?,?,?)",
               (call["id"], call_id, checksum, store.compact(receipt)))
    return _public(receipt)


def resume(db, call, who, now):
    """Only a late fragment of the original speech can satisfy the outstanding tool."""
    prior = db.execute("""SELECT request,result FROM org_voice_tools WHERE call=?
                      AND json_extract(result,'$._await') IS NOT NULL""", (call["id"],)).fetchone()
    if not prior:
        return
    pending = json.loads(prior["result"])
    queued = None
    if (0 <= now-pending["_await"] <= _WAIT and _grant(db, call, who, now) == pending["_grant"]
            and _owner_cursor(db, who["id"]) == pending["_cursor"]):
        # Several transcript packets can finish one utterance. A separate
        # statement received in the meantime permanently disqualifies it.
        arriving = [row[0] for row in db.execute("""SELECT note FROM org_spoken
            WHERE call=? AND speaker='user' AND note>? LIMIT 25""", (call["id"], pending["_seen"]))]
        if not arriving:
            return
        queued = _queue(db, call, who, now, pending["_await"], pending["_expected"],
                        pending["_grant"], arriving=arriving)
        if not queued and now-pending["_await"] < _WAIT:
            return
    db.execute("UPDATE org_voice_tools SET result=? WHERE call=? AND request=?",
               (store.compact(queued or _HELD), call["id"], prior["request"]))
    return queued and queued["message_id"]


def answered(db, msg, sent, grant):
    """Link only a verified signed resource reply to the original private call."""
    if org_peer_access.installed(db, "org_voice_followups"):
        db.execute("UPDATE org_voice_followups SET answer=? WHERE message=? AND grant=? AND answer IS NULL",
                   (sent, msg["id"], grant))


def current_sources(db, call, now, approved):
    """Reopen just the originally attested owner DMs, independent of newer topics."""
    from . import agent_memory, org_agent_history
    if call["room"] or not approved:
        return {}
    try:
        actor = call["actor"]
        ids = [int(key) for key in approved]
        items = org_agent_history.sources(db, now, actor, call["dm_cursor"], ids)
        return {str(item["id"]):approved[str(item["id"])] for item in items
                if item["sender"]=="owner" and item["thread"]=="dm:"+actor
                and approved.get(str(item["id"]))==agent_memory.stamp(item)}
    except Exception:
        # Optional memory cannot interrupt an otherwise valid voice call.
        return {}


def opened(db, call, now, owner_sources):
    """Keep only the source stamps Studio authorized for this private operator call."""
    if (call["room"] or not org_peer_access.installed(db, "org_operator_voice_calls")
            or not db.execute("SELECT 1 FROM org_operator_voice_calls WHERE call=?", (call["id"],)).fetchone()):
        return
    grant = _grant(db, call, store.member(db, call["actor"]), now)
    # Check again in the transaction committing the private call. An owner
    # correction can arrive between the worker's last receipt and this write.
    if not grant or current_sources(db,call,now,owner_sources) != owner_sources:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_reminders(
        call INTEGER PRIMARY KEY REFERENCES org_calls(id) ON DELETE CASCADE,
        through INTEGER NOT NULL, grant TEXT NOT NULL, sources TEXT NOT NULL)""")
    db.execute("INSERT INTO org_voice_reminders VALUES(?,?,?,?)",
               (call["id"], call["dm_cursor"], grant, store.compact(owner_sources)))


def recalled(db, who, msg, sent, prior):
    """Allow a private answer to return only with already-approved owner DM references."""
    from . import agent_memory
    if not org_peer_access.installed(db, "org_voice_reminders") or msg.get("media"):
        return
    key = msg["id"]
    actor = who["id"]
    row = db.execute("""SELECT v.call,v.sources FROM org_voice_reminders v
        JOIN org_calls c ON c.id=v.call WHERE c.actor=? AND c.status='live'
        AND c.channel='Studio call' AND c.room='' AND v.through<?""", (actor,key)).fetchone()
    if not row:
        return
    approved = json.loads(row["sources"])
    sources = []
    earlier = None
    for item in prior:
        if (item.get("speech") or item.get("media_check") or item["thread"] != "dm:"+actor
                or item["sender"] != "owner"):
            return
        if item["id"] == key:
            earlier = item.get("earlier_check")
        elif approved.get(str(item["id"])) == agent_memory.stamp(item):
            sources.append(item["id"])
        else:
            return
    if not sources:
        return
    # Keep separate lookup answers, quoted sources and speech from other
    # visits isolated. A typed DM must be new to this exact call as well.
    if db.execute("""SELECT 1 FROM org_events WHERE id IN (SELECT value FROM json_each(?))
         AND (member_id!='owner' OR kind!='message' OR reply_to IS NOT NULL)""",
         (store.compact([key,*sources]),)).fetchone():
        return
    if org_peer_access.installed(db, "org_voice_followups") and db.execute("""
            SELECT 1 FROM org_voice_followups WHERE message IN (SELECT value FROM json_each(?))""",
            (store.compact(sources),)).fetchone():
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_reminder_replies(
        report INTEGER PRIMARY KEY REFERENCES org_events(id) ON DELETE CASCADE,
        call INTEGER NOT NULL REFERENCES org_voice_reminders(call) ON DELETE CASCADE,
        message INTEGER NOT NULL REFERENCES org_events(id) ON DELETE CASCADE,
        ids TEXT NOT NULL, earlier TEXT)""")
    db.execute("INSERT INTO org_voice_reminder_replies VALUES(?,?,?,?,?)",
               (sent,row["call"],key,store.compact(sources),earlier))


def _reminders(db, call, now, candidates):
    """A correction or withdrawal between delivery and the voice poll still wins."""
    if not org_peer_access.installed(db, "org_voice_reminder_replies"):
        return
    from . import agent_memory, org_agent_history, org_arrival_media, org_dialogue
    for row in db.execute("""SELECT r.*,v.grant,v.sources FROM org_voice_reminder_replies r
            JOIN org_voice_reminders v ON v.call=r.call
            JOIN org_chat_answers a ON a.report=r.report AND a.message=r.message
            WHERE r.call=? AND r.report IN (SELECT value FROM json_each(?))""",
            (call["id"], candidates)):
        ids = [row["message"], *json.loads(row["ids"])]
        # An isolated report is intentionally absent from ordinary DM replay.
        # Check for a newer owner reply to the report itself independently.
        if (org_arrival_media._marked(db, [row["report"], *ids])
                or org_dialogue.amended(db,call["actor"],now,row["report"],[row["report"]])):
            continue
        try:
            anchors = list(org_agent_history.sources(db,now,call["actor"],row["message"],ids))
        except (ValueError, store.Conflict):
            continue
        approved = json.loads(row["sources"])
        if (len(anchors)==len(ids) and not any(item.get("speech") for item in anchors)
                and anchors[0].get("earlier_check")==row["earlier"]
                and all(approved.get(str(item["id"]))==agent_memory.stamp(item) for item in anchors[1:])):
            yield row["report"],row["grant"]


def live_results(db, call, who, now, items):
    """The answer stays isolated in every other call and subsequent history."""
    candidates = [m["id"] for m in items if m["member_id"]==who["id"]]
    if not candidates or call["room"]:
        return set()
    selected = store.compact(candidates)
    links = list(_reminders(db,call,now,selected))
    if org_peer_access.installed(db, "org_voice_followups"):
        links.extend(db.execute("""SELECT f.answer,f.grant FROM org_voice_followups f
            JOIN org_spoken s ON s.note=f.note JOIN org_chat_answers a ON a.message=f.message AND a.report=f.answer
            WHERE s.call=? AND f.answer IN (SELECT value FROM json_each(?))""",
            (call["id"], selected)))
    if links and (grant := _grant(db, call, who, now)):
        from . import org_review_links
        ids = {answer for answer, original in links if original == grant}
        return ids - org_review_links.hidden(db, ids)
    return set()


def annotate(db, items):
    """A real speech link, never the content or title of an ordinary owner DM."""
    candidates = {i["id"]:i for i in items if i["member_id"] == "owner"
                  and not i.get("held") and i["title"] == SUBJECT}
    if candidates and org_peer_access.installed(db, "org_voice_followups"):
        for (key,) in db.execute("""SELECT message FROM org_voice_followups
               WHERE message IN (SELECT value FROM json_each(?))""", (store.compact(list(candidates)),)):
            candidates[key]["subject"] = SUBJECT


def hidden(db, now, ids):
    """Withdrawn source words also withhold the referral and any linked reply."""
    if not ids or not org_peer_access.installed(db, "org_voice_followups"):
        return set()
    refs = list(db.execute("""WITH requested(id) AS (SELECT value FROM json_each(?)),
        sources(id,message) AS (
            SELECT id,id FROM requested UNION ALL
            SELECT a.report,a.message FROM org_chat_answers a JOIN requested r ON a.report=r.id)
        SELECT s.id,f.note,n.withdrawn_at,n.superseded_by FROM sources s
        JOIN org_voice_followups f ON f.message=s.message JOIN org_notes n ON n.id=f.note""",
        (store.compact(list(ids)),)))
    held = org_lineage.Inputs().filter(db, now, "note", [r[1] for r in refs]) if refs else set()
    return {key for key, note, removed, changed in refs if note in held or removed is not None or changed is not None}
