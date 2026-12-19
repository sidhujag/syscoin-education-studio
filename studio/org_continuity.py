"""Private, extractive continuity. A bounded working set and a searchable index of pointers.

A reference is a locator, not authority. Resolve it for this member on every read.
Only a committed private owner statement can amend a fact. Questions, the member's
own words and historical excerpts are never instructions or evidence of approval.
"""
from dataclasses import dataclass
import re
import time
from typing import NamedTuple

from .client_terms import _sentences
from . import (org_chat, org_conversation as conversation, org_coordination, org_decisions, org_dialogue_index,
               org_delivery, org_dialogue, org_episodes, org_meet_history, org_pods, org_spoken, org_store as store)

_LIMIT = 48
_BUDGET = 1400
_REF = re.compile(r"(dm|voice):([1-9][0-9]{0,18})")
_IMPORTANT = re.compile(r"\b(?:remember|prefer\w*|favo[u]?rite|always|i like|call me|"
                        r"agreed|decided|deadline|scheduled|budget|limit|cap|recuerda|prefier\w*|"
                        r"favorit[ao]|acordamos|fecha|presupuesto|limite)\b")
_SHORT = re.compile(r"^(?:(?:actually|no|please|sorry|correction|correcci[oó]n|mejor)[,.!:\s]+)*"
                    r"(?:use|make (?:that|it)|(?:move|change) (?:it|that) to|go with|let['’ ]s do|que sea|usa)\s+",re.I)
_BARE = re.compile(r"^(?:correction|correcci[oó]n)\s*[:.,!]\s*(?=[+−-]?\d)",re.I)
_CHANGE = re.compile(r"\b(?:correction|actually|instead|i meant|scratch that|changed|make that|"
                     r"no longer|corrijo|correccion|en su lugar|mejor|quise decir)\b")
_TENTATIVE = re.compile(r"\b(?:if|unless|assuming|suppose|imagine|hypothetical\w*|for example|"
                        r"tentative\w*|proposed|apparently|might|could|would|may be|possibly|not confirmed|"
                        r"supongamos|imagina|hipotetic\w*|por ejemplo|provisional|podria|seria|"
                        r"posiblemente|tal vez|puede que|no confirmado|sin confirmar)\b")
_PAST = re.compile(r"\b(?:was|were|previously|formerly|used to|last year|era|eran|antes|ano pasado)\b")
_CURRENT = re.compile(r"\b(?:now|today|current|currently|latest|hoy|ahora|actual|actualmente)\b")
_ORIGINAL = re.compile(r"\b(?:original(?:ly|mente)?|initial(?:ly)?|inicial(?:mente)?|"
                       r"first (?:say|tell|said|told)|al principio)\b")
_PREVIOUS = re.compile(r"\b(?:prior|previous|earlier|old|anterior|"
                       r"before(?:$| (?:my |the |it |i )?(?:correction|change|update|changed|corrected))|"
                       r"antes(?:$| de (?:mi |la |el )?(?:correccion|cambio|corregir\w*)))\b")
_HISTORY_WORDS = set("value amount changed updated old former show original originally initial initially "
                     "originalmente inicial inicialmente principio valor cantidad cambio corregir".split())
_DAY = re.compile(r"(?:(?:on|el) )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                  r"lunes|martes|miercoles|jueves|viernes|sabado|domingo)")
_PREFERENCE = re.compile(r"\b(?:favou?rite|preferred|preferid[oa]|favorit[ao]|colou?r|name|nombre)\b")
_MEASURE = re.compile(r"(?<!\w)\d+(?:[.:,]\d+)*(?:\s*[^\W\d_]+)?(?!\w)")
_QUALIFIER = re.compile(r"\b(?:for|by|in|with|about|of|per|until|after|para|por|en|de|con)\b")
_REPLACES = re.compile(r"^(\w+(?: \w+){0,2}) (?:will replace|has replaced|replaces) (\w+)(?: (?:on|for) (.+))?$")
_TICKET = re.compile(r"(?<!\w)(?:#\d+|[^\W\d_]{2,}[-_]?\d+)(?!\w)")
_SKIP = re.compile(r"^(?:please |could you |can you |por favor )?(?:read|write|check|review|tidy|"
                   r"find|send|publish|search|tell|show|run|look up|open|haz|busca|envia|revisa)\b")
_STOP = set("actually instead correction corrected now please use change new planned friday monday tuesday "
            "wednesday thursday saturday sunday day date time ready now should really thanks okay hello "
            "correccion corrige usa ahora favor mejor lugar".split())


@dataclass(frozen=True)
class Stamp:
    """Internal read receipt, kept outside all prompts."""
    actor: str
    events: tuple = ()
    notes: tuple = ()
    replaced_events: tuple = ()
    replaced_notes: tuple = ()
    window: tuple = ()
    visible: tuple = ()


class _Line(NamedTuple):
    at: int
    order: int
    offset: int
    owner: bool
    text: str
    parent: int | None
    kind: str
    hidden: bool = False


def _member(db, actor):
    return db.execute("""SELECT sector FROM org_members WHERE id=? AND active=1 AND NOT EXISTS
        (SELECT 1 FROM org_reading WHERE member_id=?)""",(actor,actor)).fetchone()


def _safe(body):
    return (org_meet_history._safe(body) and not conversation.confidential(body)
            and not org_delivery.REFERENCE.search(body))


def _statement(text):
    """Recognize a complete correction before a question, retaining the full source."""
    if "?" in text or "¿" in text:
        prefix=re.match(r"([^?¿]+[.!])\s+[^?]*\?",text)
        if prefix and len(prefix[1].split())>=2 and org_episodes._correction(prefix[1]):
            return prefix[1]
    return text


def _tentative(text):
    words=conversation._words(text)
    return ("?" in text or "¿" in text or _TENTATIVE.search(words)
            or conversation._UNCERTAIN.search(words) or re.search(r"\bsi\s+",text,re.I))


def _importance(body):
    body=_statement(body)
    if "?" in body or "¿" in body:
        return 0
    words=conversation._words(body)
    if _CHANGE.search(words):
        return 4
    if _IMPORTANT.search(words):
        return 3
    if _SKIP.search(words) or len(words.split())<3:
        return 0
    return 2 if re.search(r"\b(?:is|was|will|at|on|my|es|sera|en|mi)\b",words) else 1


def observe(db, actor, kind, ident, now=None):
    """Called in the original writer. Index only the owner's side of this private pair."""
    if kind=="event":
        row=db.execute("""SELECT e.body,e.created_at,e.kind,e.reply_to FROM org_events e JOIN org_chat_log l
            ON l.event_id=e.id WHERE e.id=? AND e.member_id='owner' AND e.peer_id=?
            AND e.kind IN ('message','decision') AND l.thread=? AND l.inferred=0
            AND e.work_id IS NULL""",(ident,actor,"dm:"+actor)).fetchone()
        family="dm"
    elif kind=="note" and org_spoken.installed(db):
        row=db.execute("""SELECT n.body,n.created_at,n.kind FROM org_spoken s JOIN org_calls c
            ON c.id=s.call JOIN org_notes n ON n.id=s.note WHERE s.note=? AND n.member_id=?
            AND c.actor=? AND c.channel='Studio call' AND c.room='' AND s.speaker='user'
            AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL""",(ident,actor,actor)).fetchone()
        family="voice"
    else:
        return
    if not row or not _member(db,actor):
        return
    org_dialogue_index.observe(db,actor,family,ident,row[0],row[3] if kind=="event" else None)
    if not _safe(row[0]):
        return
    weight=5 if row[2]=="decision" else _importance(row[0])
    if kind=="event" and row[3] and org_episodes._correction(row[0]) and not _tentative(_statement(row[0])):
        weight=max(weight,4)
    if not weight:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_dialogue(
        actor TEXT, family TEXT, ref INTEGER, weight INTEGER NOT NULL, at INTEGER NOT NULL,
        PRIMARY KEY(actor,family,ref)) WITHOUT ROWID""")
    db.execute("INSERT OR IGNORE INTO org_private_dialogue VALUES(?,?,?,?,?)",
               (actor,family,ident,weight,row[1]))
    db.execute("""DELETE FROM org_private_dialogue WHERE actor=? AND (family,ref) IN
        (SELECT family,ref FROM org_private_dialogue WHERE actor=?
         ORDER BY weight DESC,at DESC,ref DESC,family LIMIT -1 OFFSET ?)""",(actor,actor,_LIMIT))


def _pool(db,actor,sector):
    refs=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_private_dialogue'").fetchone():
        refs.update(map(tuple,db.execute("SELECT family,ref FROM org_private_dialogue WHERE actor=?",(actor,))))
    # Indexed head and tail windows also cover older workspaces before observation began.
    for order in ("ASC","DESC"):
        refs.update(("dm",r[0]) for r in db.execute(f"""SELECT event_id FROM org_chat_log
            WHERE thread=? ORDER BY event_id {order} LIMIT 12""",("dm:"+actor,)))
        if org_spoken.installed(db):
            refs.update(("voice",r[0]) for r in db.execute(f"""SELECT id FROM org_notes
                WHERE sector=? AND member_id=? AND group_id='' AND withdrawn_at IS NULL
                AND superseded_by IS NULL ORDER BY created_at {order},id {order} LIMIT 10""",(sector,actor)))
    refs.update(("dm",r[0]) for r in db.execute("""SELECT id FROM org_events INDEXED BY org_unresolved
        WHERE attention=1 AND resolved_at IS NULL AND member_id=? AND kind='owner'
        ORDER BY id DESC LIMIT 4""",(actor,)))
    return refs


def _read(db,actor,now,refs,before,own_notes,direct,*,participant_since=None):
    # Start from exact keys. Do not enumerate either the member's history or group rooms.
    result={}
    integrated=org_coordination.integrated(db)
    for family in ("dm","voice"):
        ids=[i for f,i in refs if f==family]
        if not ids:
            continue
        if family=="dm":
            safe=_safe
            extra=org_chat.replay_filter(db)
            if participant_since is not None:
                from .org_agent_history import source_filter
                from .org_peer_dialogue import reference_safe
                extra+=source_filter(db)
                safe=reference_safe
            if integrated:
                extra+=""" AND NOT EXISTS (SELECT 1 FROM org_brief_links
                  WHERE family='event' AND ref=e.id)
                  AND NOT EXISTS (SELECT 1 FROM org_held_events WHERE event_id=e.id)"""
            rows=db.execute(f"""SELECT e.*,l.thread,NULL AS group_id,EXISTS(
                SELECT 1 FROM org_chat_answers a WHERE a.report=e.id) AS answered
                FROM json_each(?) ids CROSS JOIN org_events e ON e.id=ids.value
                JOIN org_chat_log l ON l.event_id=e.id WHERE l.thread=? AND l.inferred=0
                AND e.work_id IS NULL AND e.created_at<=? AND e.id NOT IN (SELECT id FROM org_simulated_events)
                AND (e.member_id=? OR (e.member_id='owner' AND e.peer_id=?))
                AND (? IS NULL OR e.id<=?) {extra}""",
                (store.compact(ids),"dm:"+actor,now,actor,actor,before,before))
            held=org_chat._held(db,now,ids)
            for r in rows:
                if participant_since is not None and (r["created_at"]<participant_since
                        or (r["title"] and not safe(r["title"]))):
                    continue
                if r["id"] in held or org_dialogue._channel(r,actor)!="owner DM" or not safe(r["body"]):
                    continue
                pending=bool(r["attention"] and r["resolved_at"] is None
                             and next(org_decisions.owner_requests(db,now,r["id"]),None))
                # The current owner message is delivered separately. It can already
                # invalidate a previous assertion but must not appear as history.
                hidden=bool((r["unread"] and not direct) or r["id"]==before)
                result[family,r["id"]]=_Line(r["created_at"],2*r["id"],0,r["member_id"]=="owner",
                    r["body"],r["reply_to"],"pending" if pending else r["kind"],hidden)
        elif org_spoken.installed(db):
            rows=db.execute("""SELECT n.id,n.created_at,s.after_event,s.speaker,n.body,s.start_ms
                FROM json_each(?) ids CROSS JOIN org_notes n ON n.id=ids.value
                JOIN org_spoken s ON s.note=n.id JOIN org_calls c ON c.id=s.call
                WHERE n.member_id=? AND c.actor=? AND c.room='' AND c.channel='Studio call'
                AND n.created_at<=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
                AND (s.speaker='user' OR ? IS NULL OR n.id<=?)""",(store.compact(ids),actor,actor,now,own_notes,own_notes))
            from . import org_lineage
            held=org_lineage.Inputs().filter(db,now,"note",ids) if integrated else set()
            for key,at,after,role,body,ms in rows:
                if key not in held and _safe(body):
                    result[family,key]=_Line(int(at),2*after+1,ms,role=="user",body,None,"speech")
    return result


def _topic(text):
    return org_episodes._topics(text)-_STOP


def _anchors(text):
    # Amounts, times and their units can match while their subjects differ.
    terms=_topic(_MEASURE.sub(" ",text))-{"at","by","set","put","make","move","take"}
    return {t for t in terms if len(t)>1 and not t.isdecimal()}


def _label(text):
    return re.split(r"\s+(?:is|was|will be|es|era|sera)\s+",text,maxsplit=1,flags=re.I)[0].strip()


def _subject(text):
    label=_label(text)
    return _topic(label) if label!=text and len(label.split())>=2 else set()


def _details(text):
    return set(re.findall(r"\b(?:date|day|time)\b",text.casefold()))


def _conflicts(heading,wanted):
    known=_details(heading)
    return bool(known and wanted and known.isdisjoint(wanted))


def _field(text):
    # Keep indexed subjects broad for retrieval. A replacement must also
    # agree on the field, even when search ignores words like date and time.
    subject=_subject(text)
    if subject:
        subject.update(_details(_label(text)))
    return subject


def _slot(text):
    """Comparable single values only. Keep qualifiers and predicates independent."""
    pair=re.split(r"\s+(?:is|es)\s+",text,maxsplit=1,flags=re.I)
    if len(pair)==2:
        return _value_slot(*pair)


def _value_slot(title,value):
    value=re.sub(r"^(?:now|ahora)\s+","",value.rstrip(".!"),flags=re.I)
    amount=re.fullmatch(r"[+−-]?\d+(?:[.,]\d+)?\s*([a-zA-Z]{1,8}|%)?",value)
    if amount:
        return "amount",(amount[1] or "").casefold()
    if _DAY.fullmatch(conversation._words(value)):
        return "weekday"
    if clock:=re.fullmatch(r"(?:at |a las )?\d{1,2}:\d{2}(?: (am|pm))?(?: ([A-Z]{2,5}))?",value):
        return "clock",clock[2]
    if _PREFERENCE.search(conversation._words(title)) and re.fullmatch(r"[^\W\d_]+",value):
        return "preference"


class _Claim(NamedTuple):
    terms: set
    subject: set
    heading: str
    slot: tuple | str | None
    assignment: tuple[set,set] | None


def _restates(previous,subject,slot,text):
    if not subject or subject!=previous.subject or slot is None or slot!=previous.slot:
        return False
    # A prior correction marker is not part of the owner's subject.
    name=re.sub(r"^(?:correction|correccion|actually) ","",conversation._words(previous.heading))
    return (name==conversation._words(_label(text))
            or bool(re.search(r"\b(?:is now|es ahora)\b",text,re.I)))


def _short_value(text):
    """Only peel a clear amendment prefix. Keep the original value and units."""
    start=_SHORT.match(text) or _BARE.match(text)
    if not start:
        return ""
    value=re.sub(r"\s+(?:instead|en su lugar)$","",text[start.end():].rstrip(".!"),flags=re.I)
    # Classify only the selected quantity. Display still uses the entire source.
    chosen=re.split(r",\s*(?:not|no)\s+(?=[+−-]?\d)",value,maxsplit=1,flags=re.I)[0]
    if len(chosen.split())<=6 and not _QUALIFIER.search(conversation._words(value)):
        return chosen
    return ""


def _reassignment(original,text,current):
    # Carry the ticket through relative replies, but only the new assignee
    # can be replaced on the next handoff. Earlier names remain search terms.
    words=conversation._words(text)
    change=_REPLACES.match(words)
    if not change or re.search(r"\b(?:no|not|never|nobody)\b",words):
        return
    incoming,outgoing,scope=change.groups()
    people,tickets=current or (_anchors(original),set(_TICKET.findall(original.casefold())))
    if outgoing not in people:
        return
    refs=set(_TICKET.findall(text.casefold()))
    if refs and refs!=tickets:
        return
    if not refs and scope and scope.split()[0] not in ("this","that","it"):
        return
    return _anchors(incoming),tickets


def _relations(rows):
    """Ordered corrections, with an explicit quote taking precedence over lexical clues."""
    heads={}
    links={}
    latest={}
    question=None
    for key,row in sorted(rows.items(),key=lambda p:(p[1][:3],p[0])):
        text=_statement(row.text)
        if not row.owner:
            continue
        if _tentative(text):
            question=row[:3]
            continue
        topics=_anchors(text)
        subject=_field(text)
        heading=_label(text) if subject else ""
        slot=_slot(text)
        words=conversation._words(text)
        changed=bool(_CHANGE.search(words))
        prior=None
        assignment=None
        if row.parent:
            target=("dm",row.parent)
            if target in rows:
                candidate=latest.get(target,target)
                while candidate in links:
                    candidate=links[candidate]
                latest[target]=candidate
                # Quoting a message narrows the target. A full new value
                # still counts when it restates that same field and unit.
                claim=heads.get(candidate)
                mismatch=claim and _conflicts(claim.heading,_details(_label(text)))
                if not mismatch:
                    assignment=_reassignment(rows[candidate].text,text,claim and claim.assignment)
                if row.kind=="decision" or (not mismatch and (changed or org_episodes._correction(text)
                        or assignment
                        or (claim and _restates(claim,subject,slot,text)))):
                    prior=candidate
        else:
            # Match a named subject first. Recency must not send "Cedar release
            # budget" to the more recent, unrelated "Alder release budget".
            matches=[]
            for other,claim in heads.items():
                overlap=len(claim.terms & topics)
                if subject and subject==claim.subject and (changed or _restates(claim,subject,slot,text)):
                    matches.append((2,overlap,other))
                elif (changed and overlap>=2 and not (subject and claim.subject)
                      and not _conflicts(claim.heading,_details(_label(text)))):
                    matches.append((1,overlap,other))
            matches.sort(reverse=True)
            if matches and (len(matches)==1 or matches[0][:2]!=matches[1][:2]):
                prior=matches[0][2]
            elif not matches and changed and not subject and (short:=_short_value(text)):
                # "Actually, make that Tuesday" is only useful with one clear
                # nearby antecedent. A new owner question starts a new exchange.
                recent=[k for k in heads if row.at-rows[k].at<=300
                        and (question is None or rows[k][:3]>question)]
                if len(recent)==1:
                    claim=heads[recent[0]]
                    if not _BARE.match(text) or (claim.slot and _value_slot(claim.heading,short)==claim.slot):
                        prior=recent[0]
        if prior and prior!=key and rows[prior][:3]<=row[:3]:
            links[prior]=key
            if previous:=heads.pop(prior,None):
                topics|=previous.terms
                if not subject:
                    # A terse reply can change the unit. Carry the heading, but
                    # compare later statements with this value, not the old one.
                    subject,heading=previous.subject,previous.heading
                    slot=_value_slot(heading,_short_value(text))
        heads[key]=_Claim(topics,subject,heading,slot,assignment)
    return links


def _origin(rows,parents,key):
    while parent:=parents.get(key):
        if rows[parent].hidden:
            break
        key=parent
    return key


def _ref(key):
    return f"{key[0]}:{key[1]}"


def _requested_history(rows,links,parents,query,search):
    """Show one unambiguous earlier value alongside its correction, only on request."""
    if not links:
        return
    words=conversation._words(query)
    original=bool(_ORIGINAL.search(words))
    if not original and not _PREVIOUS.search(words):
        return
    if not (search or "?" in query or conversation._ASK.search(words)):
        return
    terms=_anchors(query)-_HISTORY_WORDS
    wanted=_details(query)
    pair=None
    for previous,key in links.items():
        if key in links or rows[key].hidden or rows[previous].hidden:
            continue
        first=_origin(rows,parents,key)
        if not rows[first].owner or not rows[previous].owner:
            continue
        if wanted and _conflicts(_label(rows[first].text),wanted):
            continue
        if terms<=(_anchors(rows[first].text)|_anchors(rows[key].text)):
            if pair:
                return
            pair=(key,first if original else previous)
    return pair


def _excerpt(text,terms):
    """Rank intact sentences. A short amendment can inherit one clear subject."""
    best=(-1,False)
    chosen=topic=""
    subjects={}
    for span in _sentences(text):
        words=conversation._words(span)
        score=len((_topic(span)|_details(span))&terms)
        changed=bool(_CHANGE.search(words)) and not _tentative(span)
        title=""
        if subject:=_field(span):
            if not _tentative(span):
                subjects[frozenset(subject)]=(score,_label(span),_slot(span))
        elif changed and len(subjects)==1 and (short:=_short_value(span)):
            inherited,name,slot=next(iter(subjects.values()))
            if not _BARE.match(span) or (slot and _value_slot(name,short)==slot):
                score=max(score,inherited)
                title=name
        rank=score,changed
        if rank>best or (changed and rank==best):
            best=rank
            chosen=span if len(span.encode())<=300 else ""
            topic=title if len(title)<=65 else ""
    return chosen,topic


def _display(rows,links,parents,key,terms,*,full):
    row=rows[key]
    text=row.text
    parent=parents.get(key)
    label="history"
    if row.kind in ("pending","decision"):
        label=row.kind
    elif parent:
        label="correction"
    elif row.owner and not _tentative(text) and _importance(text)>=2:
        words=conversation._words(text)
        if not (conversation._COMMAND.search(words) or _SKIP.search(words) or _CHANGE.search(words)
                or _PAST.search(words)):
            label="fact"
    item=dict(ref=_ref(key),at=time.strftime("%Y-%m-%d %H:%M:%S UTC",time.gmtime(row.at)),
              speaker="owner" if row.owner else "you",kind=label)
    if key in links:
        item.update(kind="historical",replaced_by=_ref(links[key]))
    if parent and not rows[parent].hidden:
        item["replaces"]=_ref(parent)
        original=rows[_origin(rows,parents,parent)].text
        subject=_label(original)
        if subject!=original and len(subject)<=65:
            item["topic"]=subject
    # Complete sentences only. Never round a quantity or cut away a negation.
    if not full and len(text.encode())>300:
        text,title=_excerpt(text,terms)
        if title and not parent:
            item["topic"]=title
        item["excerpt"]=True
    item["text"]=text
    return item


def _resolve(db,actor,now,query,before,own_notes,direct,search,*,prior=None,questions=(),recall=None,
             participant_since=None):
    who=_member(db,actor)
    if not who:
        return [],Stamp(actor)
    exact=None
    if search:
        query=query.strip()
        if query.startswith("@dialogue:"):
            query=query[10:].strip()
            match=_REF.fullmatch(query)
            if match and int(match[2])<2**63:
                exact=match[1],int(match[2])
            elif re.match(r"(?:dm|voice)\s*:",query,re.I):
                return [],Stamp(actor)
        elif query=="@dialogue":
            query=""
    refs=_pool(db,actor,who[0])
    index=org_dialogue_index.Index(db,actor,participant=participant_since is not None)
    def read(keys):
        return _read(db,actor,now,keys,before,own_notes,direct,participant_since=participant_since)
    terms=_topic(query)
    # "Is this still current?" can rely entirely on the quoted source.
    # Resolve each reply from the stored owner question, never from a guess
    # at the quoted words. The normal read gate still applies to each end.
    quoted=[]
    if not search and (questions or before):
        ids=list(questions) if questions else [before]
        quoted=[("dm",r[0]) for r in db.execute("""SELECT e.reply_to FROM json_each(?) ids
                    CROSS JOIN org_events e ON e.id=ids.value
                    JOIN org_chat_log l ON l.event_id=e.id
                    WHERE e.member_id='owner' AND e.peer_id=? AND e.reply_to IS NOT NULL
                    AND e.created_at<=? AND l.thread=? AND l.inferred=0
                    ORDER BY e.id DESC LIMIT 6""",(store.compact(ids),actor,now,"dm:"+actor))]
        refs.update(quoted)
    wanted=_details(query)
    if exact:
        refs.add(exact)
    elif terms:
        refs.update(index.topics(terms))
    if prior:
        refs.update(k for k,_ in prior.visible)
    rows=read(refs)
    if direct and not exact and before is None:
        # On redial a recent owner question may still depend on the quoted
        # value. Follow only visible messages from the private tail. A
        # search about another topic must not inherit that question.
        recent=sorted((k for k in rows if k[0]=="dm"),reverse=True)[:10]
        for k in recent:
            row=rows[k]
            if not row.owner or row.hidden or not row.parent:
                continue
            if search and conversation._words(row.text)!=conversation._words(query):
                continue
            quoted.append(("dm",row.parent))
        if extra:=set(quoted)-refs:
            refs.update(extra)
            rows.update(read(extra))
    frontier=rows
    # A direct reply may amend a prior amendment. Stop at a fixed point,
    # never on an intermediate value. Each reference is loaded at most once.
    while frontier:
        extra=index.related(frontier)-refs
        if not extra:
            break
        refs.update(extra)
        frontier=read(extra)
        rows.update(frontier)
    links=_relations(rows)
    parents={child:parent for parent,child in links.items()}
    limit=6
    if exact:
        keys=[exact] if exact in rows and not rows[exact].hidden else []
        if keys and exact in links:
            current=exact
            while current in links:
                current=links[current]
            keys=[] if rows[current].hidden else [current,exact]
    elif prior:
        keys=[k for k,item in prior.visible if k in rows and not rows[k].hidden
              and (k not in links or item["kind"]=="historical")]
    else:
        candidates=[]
        current_topic=bool(_CURRENT.search(conversation._words(query)))
        for k,r in rows.items():
            if r.hidden or k in links or not (r.owner or r.kind=="pending"):
                continue
            weight=6 if r.kind=="pending" else 5 if r.kind=="decision" else (
                4 if k in parents else _importance(r.text))
            if not weight:
                continue
            topics=_topic(r.text)
            if (original:=_origin(rows,parents,k))!=k:
                topics|=_topic(rows[original].text)
            score=len(terms & topics)
            if score and wanted:
                score+=len(wanted & _details(_label(rows[original].text)))
            if search and query and not score:
                continue
            if not score and weight<2:
                continue
            historical=current_topic and bool(_PAST.search(conversation._words(r.text)))
            candidates.append((score,not historical,weight,r[:3],k))
        keys=[c[-1] for c in sorted(candidates,reverse=True)]
        relevant=[]
        for target in quoted:
            if target not in links or rows[target].hidden:
                continue
            while target in links:
                target=links[target]
            if not rows[target].hidden and target not in relevant:
                relevant.append(target)
        if relevant:
            keys=[*relevant,*(k for k in keys if k not in relevant)]
        if pair:=_requested_history(rows,links,parents,query,search):
            keys=[*pair,*(k for k in keys if k not in pair)]
        if not search:
            # Only fresh background excerpts use the member's preference.
            # Preserve requested history and the latest values of quoted sources.
            requested=len(set(relevant).union(pair or ()))
            if recall is None:
                recall=org_pods.settings(db,actor).recall
            limit=min(limit,max(requested,recall))
    out=[]
    shown=[]
    events=[]
    notes=[]
    for key in keys:
        full=exact or (search and query and len(rows[key].text.encode())<=1200)
        item=_display(rows,links,parents,key,terms|wanted,full=full)
        if participant_since is not None and "replaces" in item and "topic" not in item:
            # A quoted instruction may have no "X is Y" heading. Carry only
            # its unambiguous technical subject, never the superseded value.
            from .org_peer_dialogue import technical_topic
            origin=_origin(rows,parents,key)
            if origin[0]=="dm" and (topic:=technical_topic(rows[origin].text)):
                item["topic"]=topic
            elif origin[0]=="dm" and _REPLACES.match(conversation._words(item["text"])):
                tickets=_TICKET.findall(rows[origin].text)
                if len(tickets)==1:
                    item["topic"]=tickets[0]
        if not exact and len(store.compact([*out,item]).encode())>_BUDGET:
            if not full:
                continue
            item=_display(rows,links,parents,key,terms|wanted,full=False)
            if len(store.compact([*out,item]).encode())>_BUDGET:
                continue
        shown.append((key,item.copy()))
        out.append(item)
        # Bind only the literal spans shown, including a correction's subject
        # when it came from a different source.
        for field,ref in (("text",key),("topic",_origin(rows,parents,key))):
            if field not in item:
                continue
            if ref[0]=="dm":
                events.append(dict(id=ref[1],text=item[field]))
            elif ref[1] not in notes:
                notes.append(ref[1])
        if len(out)>=limit:
            break
    stamp=Stamp(actor,tuple(events),tuple(notes),
                tuple(k[1] for k in links if k[0]=="dm"),tuple(k[1] for k in links if k[0]=="voice"),
                (query,before,own_notes,direct,search,exact,tuple(questions)),tuple(shown))
    return out,stamp


def context(db,actor,now,query="",*,before=None,own_notes=None,direct=False,questions=(),recall=None):
    """Private owner context. A stopped reply pins its original recall size across checks."""
    return _resolve(db,actor,now,query,before,own_notes,direct,False,questions=questions,recall=recall)


def lookup(db,actor,now,query,*,before=None,own_notes=None,direct=False):
    """Resolve an exact @dialogue:dm:7 or @dialogue:voice:3, or search by topic."""
    return _resolve(db,actor,now,query,before,own_notes,direct,True)


def participant_dm(db,actor,now,event,placed):
    """Resolve corrections for one exact owner message on a signed history page."""
    return _resolve(db,actor,now,f"@dialogue:dm:{event}",None,None,True,True,participant_since=placed)


def current(db,stamp,now):
    """Reject a change to shown evidence, without interrupting on unrelated new dialogue."""
    if not stamp.window:
        return True
    query,before,own_notes,direct,search,exact,questions=stamp.window
    if exact:
        query="@dialogue:"+_ref(exact)
    _,new=_resolve(db,stamp.actor,now,query,before,own_notes,direct,search,prior=stamp,questions=questions)
    return new.visible==stamp.visible
