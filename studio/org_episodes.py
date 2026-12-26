"""Current conversation lenses and exact source rechecks for signed history."""
import re

from . import org_dialogue, org_voice_recall
from . import org_conversation as owner, org_meet_history as history


_STUDIO = re.compile(r"\b(?:studio|inbox|dms?|direct messages?|mensajes? directos?|private stand ?up)\b")
_TEAM_ROOM = re.compile(r"\b(?:team room|team stand ?up|huddle)\b")
_STANDUP = re.compile(
    r"\b(?:earlier|last|previous|prior|other|another|yesterday s|(?:on|during|in|at|from)(?: the| our)?) stand ?up\b")
_PREVIOUS = re.compile(
    r"\b(?:(?:on|during|in|at|from)(?: the| our)? (?:google )?meet"
    r"|(?:earlier|last|previous|prior|other|another|yesterday s) (?:google )?(?:meet|meeting|call)"
    r"|(?:on|during) the (?:google )?(?:meet|meeting|call)|en la (?:llamada|reunion)"
    r"|(?:ultima|otra|anterior) (?:llamada|reunion)|(?:llamada|reunion) (?:anterior|pasada))\b")
_ORIGIN = re.compile(
    r"\b(?:(?:where|who|when|why|how|de donde|donde|quien|cuando|por que)\b.*\b"
    r"(?:that|it|this|there|those|me|hear|learn|said|told|eso|lo|esa|te)|"
    r"(?:which|what|cual) (?:conversation|message|chat|source|call|mensaje|fuente)|"
    r"(?:that|it|this) (?:come|based|from|in|via)|your source|tu fuente)\b")
_FOLLOW = re.compile(
    r"^(?:why|how so|how do you know|go on|tell me more|could you elaborate|and then|what else|what do you mean|"
    r"por que|como asi|y luego|cuentame mas|que mas)$")


def scope(query):
    """Constrain only requests that identify a particular conversation."""
    words = owner._words(query)
    if _STUDIO.search(words):
        return "studio"
    if history._CURRENT.search(words):
        return "current"
    if _PREVIOUS.search(words):
        return "previous"
    if _TEAM_ROOM.search(words) or _STANDUP.search(words):
        return "studio"
    return ""


def lookup(query, *earlier):
    """Resolve a follow-up against prior questions. Never use an answer as evidence."""
    for prior in earlier:
        words = owner._words(query)
        if not prior or not history._safe(prior) or not history._safe(query):
            break
        if not (_FOLLOW.fullmatch(words) or (
                _ORIGIN.search(words) and not (_topics(query) - owner._REFERENCE_FILLER -
                {"based","them","this","that","esas","eso","lo","esa","source","learn","hear","they","or","answer","response"}))):
            break
        query = prior
    return query


def remote(index):
    return getattr(getattr(index, "encoder", None), "remote", False) is True


_READERS = {"chat":org_dialogue, "voice":org_voice_recall}
_CONNECTIVES = set("to from more tell please where who why decide decided idea think means mean can want that made it choice happen happening plans be saying about say for explain know does based changing change us those them go there then heard say said de a ser nos vamos".split())


def current(db, member, evidence, now):
    """Recheck the original records and any corrections arriving while thinking."""
    if not all(reader.current(db,member,evidence.get(key,()),now) for key,reader in _READERS.items()):
        return False
    for ref in evidence.get("notes",()):
        if not db.execute("""SELECT 1 FROM org_notes WHERE id=%s AND member_id=%s
                AND superseded_by IS NULL AND withdrawn_at IS NULL""",(ref,member)).fetchone():
            return False
    if "chat_cursor" in evidence:
        if org_dialogue.amended(db,member,now,evidence["chat_cursor"],
                {i for r in evidence["chat"] for i in (r["id"],r.get("reply_to")) if i}):
            return False
    if "inbox" in evidence:
        cursor, topics = evidence["inbox"]
        for (body,) in db.execute("""SELECT body FROM org_events WHERE id>%s AND peer_id=%s
                  AND member_id='owner' AND kind='message' AND work_id IS NULL AND created_at<=%s""",
                  (cursor,member,now)):
            if owner.shareable(body) and _topics(body) & topics:
                return False
    return True


def _topics(text):
    return owner.fact_topics(text) - _CONNECTIVES
