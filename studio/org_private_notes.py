"""Historical encrypted note readers and exact source pins.

New independent workers keep their private notes in their own stores. These
readers preserve historical source and private scope verification, never a
new hosted note mutation or a shared notebook.
"""
import re
from typing import NamedTuple

from . import org_personal, org_private_records, org_requests, org_spoken, org_store as store


_QUERY=re.compile(r"@private:([A-Za-z0-9][A-Za-z0-9._-]{0,79}):([1-9][0-9]{0,15})")
_ERRORS=(org_private_records.Unavailable,ValueError)


class _View(NamedTuple):
    actor: str
    scope: tuple
    target: tuple | None
    label_digest: str
    digest: str


def _text(value):
    # Keep formatting, but check across line breaks as well as within a line.
    value=store.clean(value,4096,"private note")
    org_personal._text(" ".join(value.split()),4096)
    return value


def _labels(records,db,actor):
    rows=[]
    for item in records.list(db,actor):
        if item["kind"]!="note":
            continue
        try:
            label=org_personal._text(item["label"],64)
            slot=org_personal._text(item["slot"],80)
        except ValueError:
            continue
        rows.append(dict(label=label,slot=slot,revision=item["revision"]))
    return rows


def _read(records,db,actor,target,label_digest):
    rows=_labels(records,db,actor)
    if label_digest:
        # Resolve again at send and commit. A second note could now share
        # the label even if the selected note and the count never changed.
        # A legacy slot named 'label' shares this syntax for numeric names.
        # Resolve both interpretations together and never choose between notes.
        rows=[r for r in rows if org_requests._key(actor,r["label"].casefold())==label_digest
              or (r["slot"]=="label" and org_requests._key(actor,str(r["revision"]))==label_digest)]
        if len(rows)!=1:
            return []
    elif target is None:
        return rows
    for item in rows:
        ref=item["slot"],item["revision"]
        if target is None or ref==target:
            return [dict(item,text=_text(records.read_note(db,actor,*ref)))]
    return []


def _scope(context):
    if voice:=context.get("voice_request"):
        return ("work",voice["note"])
    return ("dm",tuple(m["id"] for m in context["messages"] if m.get("kind")!="control"))


def _call_scope(row):
    fields=("id","ticket","actor","sector","channel","room","status","revision","deployment",
            "start","expires","finished")
    return ("live",row["id"],org_requests._key(*(row[k] for k in fields)))


def _live(db,actor,key,now):
    if (type(key) is not int or not 0<key<2**63 or not org_spoken.installed(db)
            or not org_personal._active(db,actor)):
        return
    row=db.execute("""SELECT c.*
        FROM org_calls c JOIN org_members m ON m.id=c.actor AND m.sector=c.sector
        WHERE c.id=? AND c.actor=? AND c.channel='Studio call' AND c.room='' AND c.status='live'
        AND c.finished IS NULL AND c.start<=? AND c.expires>?""",(key,actor,now,now)).fetchone()
    if row:
        return _call_scope(row)


def live(db,actor,call,now):
    """Accept only the authenticated, still live private call for this member."""
    try:
        scope=_call_scope(call)
        return scope==_live(db,actor,scope[1],now)
    except (IndexError,KeyError,TypeError,ValueError):
        return False


def summary_current(db,who,context,now,*,records=None):
    if "private_note_count" not in context:
        return True
    try:
        return (records is not None and org_personal.worker_private(db,who,context,now)
                and context["private_note_count"]==len(_labels(records,db,who["id"])))
    except _ERRORS:
        return False


def lookup(db,who,query,inputs,now,context,*,records=None,private_call=None):
    """The live route passes its verified SQLite call row, never a model-supplied ID."""
    empty={"private_notes":[]}
    if records is None or type(query) is not str:
        return empty
    actor=who["id"]
    if private_call is not None:
        if context is not None:
            return empty
        if not live(db,actor,private_call,now):
            return empty
        scope=_call_scope(private_call)
    else:
        if inputs is None or not org_personal.worker_private(db,who,context,now):
            return empty
        scope=_scope(context)
        # A miss still concerns the selected private question. Never turn it
        # into a view that can authorize editing or forgetting another slot.
        inputs.private_lookup=True
    target=None
    label_digest=""
    try:
        if query.startswith("@private:label:"):
            label=query.removeprefix("@private:label:")
            if label!=label.strip():
                return empty
            label_digest=org_requests._key(actor,org_personal._text(label,64).casefold())
        elif match:=_QUERY.fullmatch(query):
            target=match[1],int(match[2])
        elif query!="@private":
            return empty
        rows=_read(records,db,actor,target,label_digest)
    except _ERRORS:
        return empty
    if query!="@private":
        if not rows:
            # A rename can resolve a miss while a reply is being prepared.
            # Check the result again without granting access to any record.
            if inputs is not None and hasattr(inputs,"private_misses"):
                inputs.private_misses.append(_View(actor,scope,target,label_digest,org_requests._key(actor,rows)))
            return empty
        target=rows[0]["slot"],rows[0]["revision"]
    if inputs is not None:
        inputs.private_views.append(_View(actor,scope,target,label_digest,org_requests._key(actor,rows)))
    return {"private_notes":rows}


def current(db,now,views,*,records=None):
    try:
        for actor,scope,target,label_digest,digest in views:
            if records is None or not org_personal._active(db,actor):
                return False
            if scope[0]=="live" and _live(db,actor,scope[1],now)!=scope:
                return False
            if org_requests._key(actor,_read(records,db,actor,target,label_digest))!=digest:
                return False
    except _ERRORS:
        return False
    return True
