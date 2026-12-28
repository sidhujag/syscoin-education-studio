"""Private dependencies of visible guide text and skill labels, independent of tool execution."""
from . import org_review_links, org_store as store


def installed(db):
    return db.table_exists("org_reference_sources")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_reference_sources(
        kind TEXT,entry TEXT,revision BIGINT,part TEXT,job BIGINT REFERENCES org_sessions(id),
        source BIGINT NOT NULL REFERENCES org_notes(id),
        PRIMARY KEY(kind,entry,revision,part,job))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_public_excerpts(
        post BIGINT REFERENCES org_public_posts(id),part TEXT,job BIGINT REFERENCES org_sessions(id),
        "start" BIGINT,"end" BIGINT,PRIMARY KEY(post,part,job,"start","end"))""")


def _entry(key):
    # Numeric guide/post IDs and opaque Wasm IDs have distinct kind namespaces.
    # Preserve exact opaque text; numeric callers use their canonical decimal.
    if type(key) is int and key > 0:
        return str(key)
    if type(key) is str and key:
        return key
    raise ValueError("Choose an exact reference entry.")


def _valid(db):
    from . import org_sessions
    return f"""EXISTS(SELECT 1 FROM org_sessions WHERE id=r.job AND note=r.source
        AND state='completed' AND cancel=0 AND {org_sessions.visible_sql(db)})"""


def _links(db,kind,row):
    if row and installed(db):
        yield from db.execute(f"""SELECT part,job,source,{_valid(db)} FROM org_reference_sources r
            WHERE kind=%s AND entry=%s AND revision=%s""",(kind,_entry(row["id"]),row["revision"]))


def hidden(db,kind,row):
    return {part for part,_,_,current in _links(db,kind,row) if not current}


def copied(db,context,kind,prior,**fields):
    """Only the exact visible spans count. Editing a card cannot shed an unchanged citation."""
    if not db.table_exists("org_sessions"):
        return []
    previous=list(_links(db,kind,prior))
    if previous:
        inherited=[(job,prior[part]) for part,job,_,_ in previous]
        context=dict(context,_reference_sources=(*context.get("_reference_sources",()),*inherited))
    matches=[(field,job) for field,text in fields.items() if text
             for job in set(org_review_links.copied(db,context,text))]
    return _checked(db,matches,previous)


def _checked(db,matches,previous):
    if not matches:
        return []
    ids=sorted({job for _,job in matches})
    from . import org_sessions
    notes=dict(db.execute(f"""SELECT id,note FROM org_sessions WHERE id = ANY(%s::bigint[])
        AND note IS NOT NULL AND state='completed' AND cancel=0 AND {org_sessions.visible_sql(db)}""",
        (ids,)))
    if len(notes)!=len(ids) or any(not valid and job in notes for _,job,_,valid in previous):
        raise ValueError("Reviewed text changed. Check the current evidence.")
    return [(field,job,notes[job]) for field,job in matches]


def _public_excerpts(db,post):
    from . import org_evidence
    if db.table_exists("org_public_excerpts"):
        for part,job,start,end in db.execute("""SELECT part,job,"start","end" FROM org_public_excerpts
                                              WHERE post=%s""",(post["id"],)):
            yield part,job,org_evidence.key(post[part])[start:end]


def quotations(db,context,prior,**fields):
    """Carry only the cited words from an earlier public post into a correction."""
    from . import org_evidence
    if not db.table_exists("org_sessions"):
        return [],set()
    previous=list(_links(db,"public",prior))
    inherited={(job,phrase) for _,job,phrase in _public_excerpts(db,prior)} if previous else set()
    spans=set()
    for field,text in fields.items():
        normalized=org_evidence.key(text)
        for job,phrase in inherited.union(org_review_links.excerpts(db,context,text)):
            if phrase and (match:=org_review_links.match_excerpt(normalized,phrase)):
                spans.add((field,job,*match.span()))
    matches={(field,job) for field,job,_,_ in spans}
    return _checked(db,matches,previous),spans


def bind_public(db,post,revision,citations):
    links,spans=citations
    if not links:
        return
    bind(db,"public",post,revision,links)
    # Posts are immutable. Offsets into the normalized fields keep private
    # evidence out of copy, exports and correction receipts.
    db.executemany("INSERT INTO org_public_excerpts VALUES(%s,%s,%s,%s,%s)",((post,*span) for span in spans))


def bind(db,kind,key,revision,links):
    if not links:
        return
    db.executemany("INSERT INTO org_reference_sources VALUES(%s,%s,%s,%s,%s,%s)",
                   ((kind,_entry(key),revision,*link) for link in links))


def observe(db,inputs,kind,cards):
    """Retain only published fields, privately, for in-flight checks and a subsequent exact copy."""
    linked=False
    for card in cards:
        if not card.get("id") or card.get("scope")=="studio":
            continue # Generated operations never carry the author's labels.
        for part,job,source,current in _links(db,kind,card):
            if current and card.get(part):
                inputs.reference_sources.add((job,source,card[part]))
                linked=True
    return linked


def current(db,refs):
    if not refs:
        return True
    ids=sorted({(job,source) for job,source,_ in refs})
    return not db.execute(f"""WITH r(job,source) AS (
        SELECT * FROM unnest(%s::bigint[],%s::bigint[]))
        SELECT 1 FROM r WHERE NOT {_valid(db)} LIMIT 1""",
        ([job for job,_ in ids],[source for _,source in ids])).fetchone()


def relay(inputs):
    return [(job,text) for job,_,text in inputs.reference_sources]


def dependencies(db,inputs,answer):
    """Link a completed task only to published findings actually copied into its answer."""
    if inputs.reference_sources:
        jobs=set(org_review_links.copied(db,dict(_reference_sources=relay(inputs)),answer))
        return {source for job,source,_ in inputs.reference_sources if job in jobs}
    return set()
