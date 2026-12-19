"""Local lookup of private source IDs outside the short summary window.

Each posting is an actor-specific fingerprint and a signed source number.
Positive numbers are chat events. Negative numbers are spoken notes. Neither a
hit nor the presence of an index authorizes a read. The caller always loads the
original through the same audience, revocation and time checks as recent facts.
"""
from collections import defaultdict
from hashlib import blake2b
import json

from . import org_spoken


def _tag(actor, key):
    # Keeps the lookup small. This is a search fingerprint, not encryption.
    return blake2b((actor+"\0"+key).encode(),digest_size=12).digest()


def _terms(terms, limit):
    return sorted(terms,key=lambda t:(-len(t),t))[:limit]


def _heading(body):
    from .org_continuity import _subject, _statement
    subject=_subject(_statement(body))
    if subject:
        return "s:"+" ".join(sorted(subject))


def _amendment_terms(statement):
    """Match the continuity resolver's two-topic rule for unquoted amendments."""
    from .org_continuity import _anchors, _tentative
    if not _tentative(statement):
        terms=_anchors(statement)
        if len(terms)>=2:
            return _terms(terms,16)
    return ()


def _postings(actor, source, body, parent):
    from .org_continuity import _topic, _safe, _statement, _slot, _tentative, _CHANGE, conversation
    prefix=""
    if not _safe(body):
        # Technical DM subjects can be eligible on a signed participant read
        # only. Keep their correction edges out of ordinary recall and voice.
        from .org_peer_dialogue import reference_safe
        if source<0 or not reference_safe(body):
            return
        prefix="participant:"
    statement=_statement(body)
    if "?" in statement or "¿" in statement:
        return
    # Reply links are not ranked search results. A single short correction
    # may be buried among many questions quoting the same parent.
    if parent:
        yield _tag(actor,prefix+"r:"+str(parent)),source
    if heading:=_heading(body):
        yield _tag(actor,prefix+heading),source
        if not _tentative(statement) and (_slot(statement) or _CHANGE.search(conversation._words(statement))):
            yield _tag(actor,prefix+"v:"+heading),source
    if source>0 and not parent and _CHANGE.search(conversation._words(statement)):
        # A standalone correction may have neither a parent nor an "X is Y"
        # heading. Seek candidate corrections even after both leave the window.
        for term in _amendment_terms(statement):
            yield _tag(actor,"participant:change:"+term),source
    for term in _terms(_topic(body),16):
        yield _tag(actor,prefix+"t:"+term),source


def _older(db, actor):
    """One actor only, including sources predating deployment of this index."""
    events=db.execute("""SELECT e.id,e.body,e.reply_to
        FROM org_chat_log l CROSS JOIN org_events e ON e.id=l.event_id
        WHERE l.thread=? AND l.inferred=0 AND e.member_id='owner' AND e.peer_id=?
        AND e.kind IN ('message','decision') AND e.work_id IS NULL""",("dm:"+actor,actor))
    for row in events:
        yield from _postings(actor,*row)
    if org_spoken.installed(db):
        speech=db.execute("""SELECT -n.id,n.body,NULL FROM org_calls c
            CROSS JOIN org_spoken s ON s.call=c.id JOIN org_notes n ON n.id=s.note
            WHERE c.actor=? AND c.channel='Studio call' AND c.room='' AND s.speaker='user'
            AND n.member_id=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL""",(actor,actor))
        for row in speech:
            yield from _postings(actor,*row)


def _indexed(db, actor, participant=False):
    return db.execute("SELECT 1 FROM org_dialogue_terms WHERE tag=? AND source=0",
                      (_tag(actor,"participant:ready" if participant else "ready"),)).fetchone()


def prepare(db, actor):
    """Backfill once, inside the first private write or call reservation."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_dialogue_terms(
        tag BLOB NOT NULL, source INTEGER NOT NULL, PRIMARY KEY(tag,source)) WITHOUT ROWID""")
    insert="INSERT OR IGNORE INTO org_dialogue_terms VALUES(?,?)"
    if _indexed(db,actor,participant=True):
        return False
    db.executemany(insert,_older(db,actor))
    db.execute(insert,(_tag(actor,"ready"),0))
    db.execute(insert,(_tag(actor,"participant:ready"),0))
    return True


def observe(db, actor, family, ident, body, parent):
    if not prepare(db,actor):
        source=ident if family=="dm" else -ident
        db.executemany("INSERT OR IGNORE INTO org_dialogue_terms VALUES(?,?)",
                       _postings(actor,source,body,parent))


class Index:
    def __init__(self, db, actor, *, participant=False):
        self.db=db
        self.actor=actor
        self.participant=participant
        self.legacy=None
        self.checked=set()
        if not (db.execute("SELECT 1 FROM sqlite_master WHERE name='org_dialogue_terms'").fetchone()
                and _indexed(db,actor,participant)):
            # Voice can be the first action after upgrade, on a read-only
            # transaction. Do not write, retain text, or use a global cache.
            self.legacy=defaultdict(list)
            for tag,source in _older(db,actor):
                self.legacy[tag].append(source)

    def _read(self, keys, count=None):
        tags=sorted({_tag(self.actor,k) for k in keys}-self.checked)
        self.checked.update(tags)
        refs=set()
        if count is None:
            for i in range(0,len(tags),64):
                batch=tags[i:i+64]
                if self.legacy is not None:
                    sources=(s for tag in batch for s in self.legacy.get(tag,()))
                else:
                    values=",".join("?" for _ in batch)
                    sources=(r[0] for r in self.db.execute(
                        f"SELECT source FROM org_dialogue_terms WHERE tag IN ({values})",batch))
                refs.update(("dm",s) if s>0 else ("voice",-s) for s in sources)
            return refs
        for family,sign in (("dm",1),("voice",-1)):
            if self.legacy is not None:
                for tag in tags:
                    ids=sorted(sign*i for i in self.legacy.get(tag,()) if sign*i>0)
                    refs.update((family,i) for i in ids[:1]+ids[-count:])
                continue
            # Seek the oldest and the latest hits per key in a batch. Do
            # not sort or enumerate the history for high-frequency terms.
            cmp,order,first=(">","DESC","min") if sign==1 else ("<","ASC","max")
            for i in range(0,len(tags),64):
                batch=tags[i:i+64]
                values=",".join("(?)" for _ in batch)
                sql=f"""WITH wanted(k) AS (VALUES {values}) SELECT
                    (SELECT {first}(source) FROM org_dialogue_terms WHERE tag=k AND source{cmp}0),
                    (SELECT json_group_array(source) FROM (SELECT source FROM org_dialogue_terms
                       WHERE tag=k AND source{cmp}0 ORDER BY source {order} LIMIT ?)) FROM wanted"""
                for oldest,recent in self.db.execute(sql,(*batch,count)):
                    if oldest is not None:
                        refs.add((family,sign*oldest))
                        refs.update((family,sign*ref) for ref in json.loads(recent))
        return refs

    def topics(self, terms):
        return self._read(("t:"+term for term in _terms(terms,8)),5)

    def related(self, rows):
        """Follow a short reply in either direction and look up restated values."""
        refs={("dm",r.parent) for r in rows.values() if r.parent}
        headings={h for r in rows.values() if r.owner and (h:=_heading(r.text))}
        related={"r:"+str(i) for family,i in rows if family=="dm"}
        related.update("v:"+h for h in headings)
        if self.participant:
            from .org_continuity import _statement, _CHANGE, conversation
            related |= {"participant:"+k for k in related}
            headings |= {"participant:"+k for k in headings}
            subjects=set()
            for (family,_),r in rows.items():
                if family!="dm" or not r.owner:
                    continue
                body=_statement(r.text)
                anchors=_amendment_terms(body)
                related.update("participant:change:"+term for term in anchors)
                # Include competing earlier subjects in the existing bounded
                # lookup. Only _relations decides whether a match is unique.
                if not r.parent and _CHANGE.search(conversation._words(body)):
                    subjects.update(prefix+"t:"+term for term in anchors for prefix in ("","participant:"))
            refs.update(k for k in self._read(subjects,4) if k[0]=="dm")
        refs.update(self._read(related))
        refs.update(self._read(headings,4))
        return refs
