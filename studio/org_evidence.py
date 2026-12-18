"""Evidence for managed assignments. Only public execution facts cross the task boundary."""

from hashlib import sha256
import json
import re
from unicodedata import normalize
from urllib.parse import parse_qsl, urlsplit

from . import org_compute, org_knowledge, org_store as store


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_provenance(
        job INTEGER PRIMARY KEY REFERENCES org_task_tests(job), declared INTEGER NOT NULL,
        observed TEXT NOT NULL DEFAULT '{}', credit TEXT NOT NULL DEFAULT '',
        trial_rule TEXT NOT NULL DEFAULT '{}')""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_runs(
        job INTEGER NOT NULL REFERENCES org_task_tests(job), request INTEGER NOT NULL,
        execution INTEGER NOT NULL, source_note INTEGER NOT NULL, digest TEXT NOT NULL,
        PRIMARY KEY(job,request), UNIQUE(job,execution)) WITHOUT ROWID""")
    upgrade_claims(db)
    # An execution correction bypasses ordinary notebook withdrawal. Retire
    # just the affected answer and its live derivatives in that same write.
    # Corrections to evidence after approval cannot inherit that approval.
    # Recording the first vote also populates the previously empty coverage.
    approved="EXISTS(SELECT 1 FROM org_quality WHERE job=NEW.job AND status='met')"
    triggers=(
            ("checks","UPDATE OF checks ON org_quality WHEN OLD.status='met' AND OLD.checks IS NOT NEW.checks"),
            ("trial","UPDATE OF digest ON org_task_runs WHEN NEW.digest=''"),
            ("review","""UPDATE OF reviewed,reviewer ON org_quality WHEN OLD.status='met'
                         AND (NEW.reviewed IS NOT OLD.reviewed OR NEW.reviewer IS NOT OLD.reviewer)"""),
            ("coverage",f"""UPDATE OF targets,evidence ON org_task_tests WHEN OLD.evidence!='[]'
                         AND (NEW.evidence IS NOT OLD.evidence OR NEW.targets IS NOT OLD.targets) AND {approved}"""),
            ("answer","""UPDATE OF answer,helper_count ON org_sessions
                         WHEN (NEW.answer IS NOT OLD.answer OR NEW.helper_count IS NOT OLD.helper_count)
                         AND EXISTS(SELECT 1 FROM org_quality WHERE job=NEW.id AND status='met')"""),
            ("observation",f"""UPDATE OF observed ON org_task_provenance
                         WHEN NEW.observed IS NOT OLD.observed AND {approved}"""))
    existing={r[0] for r in db.execute("""SELECT name FROM sqlite_master
                         WHERE type='trigger' AND name GLOB 'org_retire_*_result'""")}
    if all(f"org_retire_{name}_result" in existing for name,_ in triggers):
        return
    org_knowledge.install_inputs(db)
    for name,event in triggers:
        ident="NEW.id" if name=="answer" else "NEW.job"
        linked=org_knowledge.DEPENDENTS.format(source=f"SELECT note FROM org_sessions WHERE id={ident}")
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_retire_{name}_result AFTER {event}
            BEGIN
                DELETE FROM org_note_terms WHERE note_id IN ({linked});
                UPDATE org_notes SET withdrawn_at=max(created_at,unixepoch())
                WHERE id IN ({linked}) AND withdrawn_at IS NULL AND superseded_by IS NULL;
            END""")
    # Apply the same retirement once to older, already invalidated bindings.
    if "org_retire_trial_result" not in existing:
        db.execute("UPDATE org_task_runs SET digest='' WHERE digest=''")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_task_provenance'").fetchone())


def _digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def key(text):
    return " ".join(normalize("NFKC",text).casefold().split())


def subject_key(text):
    # Only balanced outer wrappers are presentation. Preserve qualifiers
    # inside names and language markers such as C++ and C#.
    punctuation=" .,:;!?¡¿。！？、，’‘“”«»'\"*~`"
    name=key(text).strip(punctuation)
    while len(name)>1:
        if span:=re.fullmatch(r"(_{1,2})(?![_\s])(.+?)(?<![_\s])\1",name):
            name=span[2].strip(punctuation)
        elif ((name[0],name[-1]) in (("(",")"),("[","]"),("{","}")) and
              name[0] not in name[1:-1] and name[-1] not in name[1:-1]):
            name=name[1:-1].strip(punctuation)
        else:
            break
    return name


_QUOTES=str.maketrans("“”«»‘’",'"'*4+"''")
_URL=re.compile(r'https://[^\s<>"\]]+')
_TITLE=r"""(?:[ \t]+(?:"[^"]*"|'[^']*'))?"""
_SPANS=re.compile(_URL.pattern+_TITLE+r"""|(?<![\w*`])(\*{1,3}|_{1,3}|`{1,3}|["'])(?!\s)"""
                  r"""((?:(?!\1).)+)(?<!\s)\1(?![\w*`])""")
# Tokenize references before folding prose. Parentheses inside a page name
# belong to the URL, while grouping punctuation around citations does not.
_PART=r'(?:[^\s<>"()\[\]]|\([^\s<>"()]*\))'
_ADDRESS=rf'https://{_PART}+'
# A comma inside a path or query is meaningful. In unmarked lists only,
# split immediately before a separator followed by another complete scheme.
_BARE=rf'https://(?:(?![,;，；、]https://){_PART})+'
_REFERENCE=re.compile(rf"""\[([^\[\]\n]+)\]\(({_ADDRESS}){_TITLE}\)"""
                      rf"""|<({_ADDRESS})>|({_BARE})""")
_SEPARATORS=" \t\r\n\"'_*`.,;:!?。！？，；、·•|/&–—-()[]{}（）【】"
_OPEN=" \t\r\n\"'_*`([{（【"
_PAIRS={"(":")","[":"]","{":"}","（":"）","【":"】"}


def _detached(text,refs):
    """Return the start of a trailing reference block, leaving inline findings intact."""
    end=cut=len(text)
    suffix=text[refs[-1].end():]
    numbered=False
    for ref in reversed(refs):
        separator=text[ref.end():end].strip(_SEPARATORS)
        if separator and (end==len(text) or separator.casefold() not in ("and","y")):
            break
        numbered |= any(c.isdigit() for c in ref[1] or "")
        end=ref.start()
        prefix=text[:end].rstrip(_OPEN)
        # A bracketed bibliography may precede the final period. Without
        # a sentence boundary, treat linked numbers as potential findings.
        grouped=(ref is not refs[-1] and not numbered and
                 any(_PAIRS[c] in suffix for c in text[len(prefix):end] if c in _PAIRS))
        if grouped or prefix.endswith((".","!","?","。","！","？")):
            cut=len(prefix)
    return cut


def _parts(text):
    """Separate the natural claim from its unordered sources. Retain inline link text."""
    refs=list(_REFERENCE.finditer(text))
    if not refs:
        return text,set()
    links=set()
    for ref in refs:
        page=ref[2] or ref[3] or ref[4].rstrip(".,;!?:’”»。；，！？、）】}")
        if _url(page):
            links.add(page)
    prose=_REFERENCE.sub(lambda m:m[1] or " ",text[:_detached(text,refs)])
    return prose,links


def _presentation(text):
    """Fold ordinary formatting only for comparison. Keep original quotations and offsets."""
    text=text.translate(_QUOTES)
    # Skip URL paths. Strip balanced spans, retaining operators and signs.
    for _ in range(2):
        text=_SPANS.sub(lambda m:m[2] or m[0],text)
    return text


# A list label can introduce a number ("1) 4 clients"). Only a leading
# arithmetic or comparison sign can itself belong to the next operand.
# Dotted section numbers require a final delimiter and whitespace.
_ORDINAL=r"(?:\d{1,9}\.)*\d{1,9}[.)]|\(\d{1,9}\)"
_ITEM=re.compile(rf"(?m)^[ \t]*(?:(?:#{{1,6}}|\*|{_ORDINAL})[ \t]+"
                 rf"|[>+-][ \t]+(?=[^\s\d.]|(?:{_ORDINAL})[ \t]))+(?=\S)")


def text_key(text):
    """Fold prose punctuation without changing quantities or version numbers."""
    # A finding may itself start with a bullet. Keep signs on numbers.
    text=re.sub(r"(?m)^[ \t]*(?:#{1,6}|[>*+-])[ \t]+(?=[^\s\d.])","",_presentation(text))
    return re.sub(r"[.,!?;:。！？、，]+(?=\s|$)","",key(text)).strip()


def assignment_key(text):
    """Compare assignment wording, preserving material differences in source pages."""
    prose,links=_parts(_presentation(text))
    words=text_key(_ITEM.sub("",normalize("NFKC",prose)))
    return words,sorted({_digest(_page(link)) for link in links})


def recent(context):
    return {r["id"]:r for r in context.get("compute_pool",{}).get("recent",())
            if r["state"]=="completed"}


def _facts(row):
    # A cache alias can cite its original, but cannot add a sample. Feedback
    # and priority are mutable annotations, not part of the observation.
    return {k:row.get(k) for k in ("execution_id","code_sha256","code_commit","input_sha256",
            "artifact_sha256","seed","environment","finished","output","replication_of")}


def _resolve(db,requests,offered=None):
    if not requests:
        return []
    if not org_compute.installed(db):
        return
    executions=org_compute.distinct_evidence(db,requests)
    if len(executions)!=len(requests):
        return
    pins=[]
    for request,run in zip(requests,executions,strict=True):
        if not run or run["state"]!="completed" or run["samples"]!=1 or not run["artifact_sha256"]:
            return
        facts=_facts(run)
        if offered is not None and (request not in offered or _facts(offered[request])!=facts):
            return
        if request!=run["id"]:
            alias=org_compute.evidence(db,request)
            if not alias or _facts(alias)!=facts:
                return
        origin=db.execute("SELECT note FROM org_compute WHERE id=? AND worker!=''",(run["id"],)).fetchone()
        if not origin or not origin[0]:
            return
        pins.append((request,run["id"],origin[0],_digest(facts)))
    return pins


_NUMBERS={word:i for sequence in ("one two three four five six seven eight nine ten",
                                  "una dos tres cuatro cinco seis siete ocho nueve diez")
          for i,word in enumerate(sequence.split(),1)}
_NUMBERS.update(both=2,ambos=2,ambas=2)
_REQUIRES=re.compile(r"\b(\d{1,3}|"+'|'.join(_NUMBERS)+r")\s+"
    r"(?:(?:distinct|successful|separate|fresh|completed|different|independent|unique|linked|submitted|compute|cpu|gpu|local|studio)\s+){0,5}"
    r"(?:executions?|trials?|(?:benchmark )?runs?|ejecuci[oó]n(?:es)?|pruebas?)\b")
_EXECUTIONS=re.compile(r"\b(?:executions?|runs?|ejecuci[oó]n(?:es)?)\b\s*(?:ids?\s*)?[:=]?\s*"
    r"((?:#\s*)?\d+(?:\s*(?:,\s*(?:and\s+)?|and\s+|y\s+|&\s*)(?:#\s*)?\d+)*)\b(?![.]\d)")
_LOCAL=re.compile(r"\b(?:compute pool|lookup-v1|zksys-rpc-v1|(?:execution|run) (?:ids?|receipts?|outputs?)|linked trials?"
                  r"|(?:linked|measured|observed|submitted|distinct|fresh|successful|compare|verify) (?:the )?(?:executions?|runs?))\b"
                  r"|\bruns?\s*#")
_NOUN=re.compile(r"\b(?:executions?|ejecuci[oó]n(?:es)?)\b")
_PUBLIC_SOURCE=r"(?:the |a |its |their )?(?:(?:published |public )?(?:paper|study|authors?)|(?:published |public )report)\b"
_REPORTED_BEFORE=re.compile(r"\b(?:paper|study|report|authors?)(?:'s? | (?:describ(?:e|es|ed)|"
                            r"(?:report|document|list|record)(?:s|ed)?) (?:the )?)$")
_REPORTED_AFTER=re.compile(
    rf" (?:as )?(?:(?:reported|documented|described|listed|recorded) )?(?:in|by|from) {_PUBLIC_SOURCE}")
_CLAUSE=re.compile(r"([.!?;,\n]|\b(?:and|but|then)\b)")
_REPEAT=r"(?:reproduce|replicate|re-?run|repeat)"
_REPRODUCE=re.compile(rf"\b(?:{_REPEAT}|locally|compute pool|lookup-v1|zksys-rpc-v1|(?:local|studio) (?:runs?|trials?)"
                      r"|(?:execution|run) (?:ids?|receipts?))\b")
_NO_REPEAT=re.compile(rf"\b(?:do not|don['’]t|never) (?:{_REPEAT}|run|use (?:the )?(?:studio )?compute pool)\b")
_COPY=re.compile(r"\b(?:wording|(?:provided|supplied|quoted) (?:copy|text|excerpt|draft)"
                 r"|(?:draft|caption|glossary|excerpt|copy) (?:explicitly )?(?:say|state|mention|include|count|describe)s?"
                 r"|redacción|(?:borrador|glosario|extracto) (?:dice|menciona|incluye))\b")
_COUNTED_ACTION=re.compile(r"\b[\w-]+ (runs \d+) [a-z][\w-]*s\b")
_FIXTURE=re.compile(r"\b(?:lookup-v1|zksys-rpc-v1)\b")
TRIAL_RULES=("","observe","equal_output","meet_target","miss_target")
_EQUAL=re.compile(r"\b(?:equal|identical) outputs?\b|\boutputs?(?: values?)? must (?:match|be (?:equal|identical))\b"
                  r"|\b(?:require|return|produce|with) (?:the )?(?:same|identical) outputs?\b"
                  r"|\bcon (?:el mismo resultado|la misma salida)\b")
_SAME=r"(?:equal|identical|(?:the )?same) outputs?(?: values?)?"
_OPTIONAL_EQUAL=re.compile(
    rf"\b(?:(?:(?:do(?:es)? not|don[’']t|doesn[’']t) require|without requiring) {_SAME}"
    rf"|{_SAME} (?:is|are) (?:not required|optional))\b")
_TARGET=re.compile(r"\bmust (meet|reach|exceed|miss) (?:the |their )?(?:declared )?targets?\b")


def _editorial(choice):
    # The actual tests must ask about written material. Neither the title
    # nor an instruction inside the supplied material can opt out of checks.
    tests=[choice.get("verify",choice.get("criterion","")),*(t["test"] for t in choice.get("targets",()))]
    checks=key(" ".join(tests))
    return choice.get("kind")=="review" and _COPY.search(checks) and not _NOUN.search(checks)




def _matching_fixtures(choice,runs):
    # A successful measurement in another unit cannot satisfy a named review.
    if choice.get("kind")!="review":
        return True
    fields=[choice.get(k,"") for k in ("title","brief","verify","criterion","result")]
    fields.extend(t.get("subject","")+" "+t["test"] for t in choice.get("targets",()))
    names=set(_FIXTURE.findall(key(" ".join(fields))))
    return not names or names=={run.get("benchmark") for run in runs}


def _measurement_terms(text):
    """Separate published observations from the measurements we must make."""
    def count(m):
        if _REPORTED_BEFORE.search(m.string,0,m.start()) or _REPORTED_AFTER.match(m.string,m.end()):
            return " "
        return m[0]

    # Attribute each count independently. A local reproduction request
    # can refer to a paper while a separate clause describes other work.
    # A prohibition may repeat the quantity it excludes. Remove that
    # instruction before either pass, including the cross-field fallback.
    # Keep earlier requirements and the other side of a conjunction.
    parts=[_NO_REPEAT.split(part,1)[0] for part in _CLAUSE.split(text)]
    affirmative="".join(parts)
    repeat=False
    for i in range(0,len(parts),2):
        clause=parts[i]
        if _REPRODUCE.search(clause):
            repeat=True
        else:
            parts[i]=_REQUIRES.sub(count,clause)
    terms="".join(parts)
    # The count and the request can be in different approved fields.
    if repeat and not _REQUIRES.search(terms):
        return affirmative
    return terms


def _rule(choice,linked,approved=None,*,prior=False):
    """Freeze the measured requirement before dispatch, independently of the vote."""
    selected=store.integer(choice.get("minimum_executions",0),0,8,"trial count")
    minimum=selected
    rule=choice.get("trial_check","")
    if rule not in TRIAL_RULES:
        raise store.Conflict("Choose a supported measurement test.")
    # Older observations may still prove the mandatory test. Recover the
    # stronger requirement without changing what was originally submitted.
    if prior and rule=="observe":
        rule=""
    if approved:
        minimum=max(minimum,approved["minimum_executions"])
        if rule and rule!=approved["trial_check"]:
            raise store.Conflict("Keep the approved measurement test.")
        rule=approved["trial_check"]
    # An approved brief and its success criterion are one scoring contract.
    # Either can supply the count, the comparison, or both.
    terms="\n".join(key(_presentation(s)) for s in (choice.get("brief",""),
                       choice.get("verify",choice.get("criterion",""))))
    if choice.get("kind")=="research":
        terms=_measurement_terms(terms)
    mandatory={"miss_target" if action=="miss" else "meet_target" for action in _TARGET.findall(terms)}
    # Ignore only the disclaimed comparison. Counts, approved selections
    # and a positive requirement elsewhere in either field still apply.
    if _EQUAL.search(_OPTIONAL_EQUAL.sub(" ",terms)):
        mandatory.add("equal_output")
    text=key(" ".join([choice.get("title",""),terms,
                       *(t["test"] for t in choice.get("targets",()))]))
    # A count in a paper or a test suite is not a local compute request.
    # Preserve older local mandates, including a higher minimum in the brief.
    if not (minimum or rule or linked):
        # A caption may describe contract executions. Explicit run references,
        # counts and local measurement requests retain their original force.
        local=_LOCAL.search(text)
        if not local and _editorial(choice) and not _REQUIRES.search(text) and not _EXECUTIONS.search(text):
            return {}
        if not mandatory and choice.get("kind")!="review":
            # Asking for independent measurements does not imply matching
            # results. Keep that count even when no receipts were offered.
            reproduction=choice.get("kind")=="research" and _REPRODUCE.search(terms)
            if not (_REQUIRES.search(terms) and (_LOCAL.search(terms) or _NOUN.search(terms) or reproduction)):
                return {}
        elif not (local or _NOUN.search(text) or (mandatory and re.search(r"\b(?:require|must|two|both|2)\b",terms))):
            return {}
    if mandatory:
        if len(mandatory)>1 or (rule and rule not in mandatory):
            raise store.Conflict("Keep the measurement required by the brief and success criterion.")
        rule=mandatory.pop()
    for count in _REQUIRES.findall(text):
        minimum=max(minimum,_NUMBERS[count] if count in _NUMBERS else int(count))
    minimum=max(minimum,2 if rule=="equal_output" else 1)
    if selected and selected<minimum and not prior:
        raise store.Conflict("Keep the required number of independent executions.")
    return dict(minimum_executions=minimum,trial_check=rule or "observe")


def prepare(db,context,choice):
    offered=recent(context)
    approved=None
    # A retry may outlive the recent-runs carousel. Only its own manager's
    # still-current, exact mandate can restore those already-bound facts.
    if choice.get("followup"):
        for item in context.get("quality_followup",()):
            if item["task_id"]==choice["followup"]:
                offered.update({run["request_id"]:run for run in item.get("compute_trials",())})
                if item.get("trial_check"):
                    approved=item
    elif choice.get("kind")=="research":
        approved=context.get("research_assignment",{}).get("trial_rule")
    requests=choice.get("evidence_jobs",[])
    if (not isinstance(requests,list) or len(requests)>8 or any(type(i) is not int or i not in offered for i in requests)
            or (pins:=_resolve(db,requests,offered)) is None):
        raise store.Conflict("Choose distinct, completed compute trials that are still available.")
    rule=_rule(choice,bool(pins),approved)
    if len(pins)<rule.get("minimum_executions",0):
        raise store.Conflict("Link enough distinct, completed executions to satisfy the test.")
    if not _matching_fixtures(choice,(offered[i] for i in requests)):
        raise store.Conflict("Link the named benchmark results for this review.")
    # Older callers cannot distinguish unbound compute claims from unrelated
    # work. Return their result for inspection without granting experience.
    binding=(not offered or "evidence_jobs" in choice,pins)
    return (*binding,rule) if rule else binding


def plan(db,job,binding):
    install(db)
    declared,pins,*rule=binding
    db.execute("INSERT INTO org_task_provenance(job,declared,trial_rule) VALUES(?,?,?)",
               (job,declared,store.compact(rule[0] if rule else {})))
    db.executemany("INSERT INTO org_task_runs VALUES(?,?,?,?,?)",((job,*pin) for pin in pins))
    if pins:
        # Level and assignment queries read many members at once. Invalidate
        # their indexed proof on mutation instead of decoding every trial on
        # each roster read. Feedback and priorities do not change the result.
        immutable="state,worker,execution_id,note,program,device,output,seed,inputs,benchmark,image,code_commit,finished,replication_of"
        altered=" OR ".join(f"OLD.{name} IS NOT NEW.{name}" for name in immutable.split(","))
        for name,clause in (("removed","DELETE"),("changed","UPDATE OF "+immutable)):
            condition=" WHEN "+altered if name=="changed" else ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_trial_{name} AFTER {clause}
                ON org_compute{condition} BEGIN
                UPDATE org_task_runs SET digest='' WHERE execution=OLD.id OR request=OLD.id;
                END""")


def _pins(db,job):
    if not installed(db):
        return []
    return [tuple(r) for r in db.execute("""SELECT request,execution,source_note,digest FROM org_task_runs
        WHERE job=? ORDER BY request""",(job,))]


def current(db,job):
    pins=_pins(db,job)
    return not pins or (all(r[3] for r in pins) and pins==_resolve(db,[r[0] for r in pins]))


def link(db,job,note):
    # Source IDs are only revocation edges. Never expose another member's personal notebook.
    org_knowledge.depends_on(db,note,[r[2] for r in _pins(db,job)])


def trials(db,job):
    data=[]
    pins=_pins(db,job)
    if any(not r[3] for r in pins):
        return []
    for request,execution,_,_ in pins:
        run=org_compute.evidence(db,execution)
        if run:
            # These observations are derived from the pinned inputs and output.
            # Keep the digest stable for runs already assigned or reviewed.
            data.append(dict(request_id=request,reused=request!=execution,same_worker=run.get("same_worker"),
                             **{k:run[k] for k in ("benchmark","metric","unit","value","target","outcome",
                                                   "fixture","failed_cases") if k in run},
                             **_facts(run)))
    return data


_LINE=re.compile(r"^[ \t]*\[([1-9][0-9]*) (yes|no|unknown)\][ \t]+([^\r\n]+)",re.M)


def findings(text):
    lines={}
    for line in _LINE.finditer(text):
        index=line[1]
        lines[index]=None if index in lines else line
    return lines


def bound(line,targets,index):
    """The numbered finding must actually name that exact subject first."""
    body=key(line[3])
    names=[key(t["subject"]) for t in targets]
    # Full names win over a shorter name with the same initial words.
    choices=[s for s in names if body.startswith(s) and re.match(r"^(?:[.:;,—–]? |[。、])",body[len(s):])]
    if not choices or max(choices,key=len)!=names[index-1]:
        return False
    rest=body[len(names[index-1]):]
    return substantive(rest)


def substantive(text):
    return any(c.isalnum() for c in _URL.sub("",text))


def _url(value):
    if not isinstance(value,str) or not value.startswith("https://") or len(value)>2048:
        return
    try:
        parsed=urlsplit(value)
        if (parsed.hostname and parsed.username is None and parsed.port!=0
                and not any(c.isspace() for c in value)):
            return value
    except ValueError:
        return


def _citations(line,opened):
    """All receipts on this exact target line, without retaining the URLs twice."""
    for found in _URL.finditer(line[3]):
        raw=found[0]
        for candidate in (raw,raw.rstrip(".,);!?:’”»。；，！？")):
            if candidate in opened:
                yield dict(start=line.start(3)+found.start(),length=len(candidate))
                break


def _citation(line,opened):
    return opened and next(_citations(line,opened),None)


def observed(session,turns,items,final,targets,*,web):
    """Measure observations within completed turns of this exact session.

    A successful search query has no URL in the SDK. Only completed opens
    or finds can attest a URL. Keep offsets and helper test numbers, never
    raw helper messages, query strings or provider identifiers.
    """
    completed={t.id:t.subagent_id for t in turns if t.session_id==session and t.status=="completed" and t.id}
    opened={}
    helpers={}
    for item in items:
        tid=getattr(item,"turn_id",None)
        if tid not in completed or getattr(item,"status",None)!="completed":
            continue
        actor=completed[tid]
        if item.type=="web_search_call":
            action=getattr(item,"action",None)
            if (getattr(action,"type",None) in ("open_page","find_in_page")
                    and (url:=_url(getattr(action,"url",None)))):
                opened.setdefault(actor,set()).add(url)
        elif (actor and item.type=="message" and item.role=="assistant"
              and item.phase in ("final_answer",None) and item.output_text.strip()):
            helpers.setdefault(actor,item.output_text)
    if not targets:
        return {}
    answer=final.output_text.strip() # same normalization as store.clean at commit
    lines=findings(answer)
    pages=set().union(*opened.values())
    sources=[]
    for i in range(1,len(targets)+1):
        line=lines.get(str(i))
        if line and bound(line,targets,i) and (matches:=list(_citations(line,pages))):
            source=dict(target=i,**matches[0])
            if len(matches)>1:
                source["also"]=matches[1:]
            sources.append(source)
    independent=[]
    seen={key(answer)}
    for actor,text in helpers.items():
        if key(text) in seen:
            continue
        seen.add(key(text))
        claims=findings(text)
        supported=[]
        for i in range(1,len(targets)+1):
            entry=claims.get(str(i))
            root=lines.get(str(i))
            if (entry and root and entry[2]==root[2] and entry[2]!="unknown" and bound(entry,targets,i)
                    and (not web or _citation(entry,opened.get(actor)))):
                supported.append(i)
        if supported:
            independent.append(supported)
    # The same text can be returned by a different attempt. Only the assessed
    # final can claim these observations, including any earlier work it used.
    return dict(opened=sources,helper_tests=independent[:8],
                binding=_digest([session,final.turn_id,answer,targets]))


def save(db,job,receipt):
    if receipt and installed(db):
        db.execute("UPDATE org_task_provenance SET observed=? WHERE job=?",(store.compact(receipt),job))


def review_packet(db,row):
    job=row["id"]
    record=(db.execute("SELECT * FROM org_task_provenance WHERE job=?",(job,)).fetchone()
            if installed(db) else None)
    facts=json.loads(record["observed"]) if record else {}
    assessed=json.loads(row["receipt"]).get("turn_id")
    if not assessed or facts.get("binding")!=_digest([row["session"],assessed,row["answer"],json.loads(row["targets"])]):
        facts={}
    packet={}
    if not record or not record["declared"]:
        packet["unbound_evidence"]=True
    if runs:=trials(db,job):
        packet["compute_trials"]=runs
    if record and "trial_rule" in record.keys():
        packet.update(json.loads(record["trial_rule"]))
    if row["kind"]=="research":
        packet["opened_sources"]=facts.get("opened",[])
    if row["hosted"] and row["helpers"]:
        packet["helper_tests"]=facts.get("helper_tests",[])
    # Corrections can change both the number of subjects and what would
    # satisfy them. Never infer an amended scoring contract from prose.
    events=list(db.execute("""SELECT s.event,s.state,e.created_at,e.member_id,e.body
        FROM org_steers s JOIN org_events e ON e.id=s.event WHERE s.job=? AND s.state!='cancelled'
        ORDER BY s.event DESC LIMIT 5""",(job,)))
    if events:
        packet["superseded"]=True
        packet["directions"]=[dict(event=r["event"],at=r["created_at"],state=r["state"],
            sender=r["member_id"],**({"text":r["body"]} if r["state"]=="accepted" else {}))
            for r in reversed(events[:4])]
        if len(events)>4:
            packet["earlier_directions"]=True
    return packet


def _measured(rule,runs):
    if len({r["execution_id"] for r in runs})<rule.get("minimum_executions",0):
        return False
    check=rule.get("trial_check")
    if check=="equal_output" and len({r["output"] for r in runs})!=1:
        return False
    if check in ("meet_target","miss_target"):
        required="positive" if check=="meet_target" else "negative"
        if any(r.get("outcome")!=required for r in runs):
            return False
    return True


def satisfied(item):
    if item.get("unbound_evidence") or item.get("superseded"):
        return False
    # Revalidate legacy jobs, and reject explicit IDs invented by a mistaken
    # reviewer or executor. A request alias is never a second execution.
    runs=item.get("compute_trials",())
    actual={r["execution_id"] for r in runs}
    try:
        rule=_rule(item,bool(runs),item.get("research_scope",{}).get("trial_rule"))
    except ValueError:
        return False
    if not _measured(rule,runs) or not _matching_fixtures(item,runs):
        return False
    result=key(item["result"])
    quoted=set()
    if not rule and _editorial(item):
        if _LOCAL.search(result) or (_NOUN.search(result) and _REQUIRES.search(result)):
            return False
        # A verb in "script runs 3 checks" counts checks. The same subject,
        # count and object must appear in the source, never just "runs 3".
        source={m[0] for m in _COUNTED_ACTION.finditer(key(item.get("brief","")))}
        quoted={m.span(1) for m in _COUNTED_ACTION.finditer(result) if m[0] in source}
    for reference in _EXECUTIONS.finditer(result):
        if reference.span() in quoted:
            continue
        if any(len(number)>19 or int(number) not in actual for number in re.findall(r"\d+",reference[1])):
            return False
    if "helper_tests" in item and len(item["helper_tests"])<item["requested_helpers"]:
        return False
    if item.get("kind")=="research":
        return bool(_claims(item))
    return True


def _unreserved(match):
    # RFC 3986. Encoded separators such as %2F can distinguish resources.
    char=chr(int(match[1],16))
    if char.isascii() and (char.isalnum() or char in "-._~"):
        return char
    return match[0].upper()


def _path(raw):
    # Normalize unreserved bytes before removing literal or encoded dot
    # segments. Do not collapse interior empty segments or case-fold paths.
    path=[]
    for segment in re.sub(r"%([a-fA-F0-9]{2})",_unreserved,raw).split("/"):
        if segment=="..":
            if len(path)>1:
                path.pop()
        elif segment!=".":
            path.append(segment)
    return "/".join(path).rstrip("/") or "/"


def _page(url):
    """Canonical identity of a page observed by the SDK, independent of citation syntax."""
    parsed=urlsplit(url)
    # A fragment selects a section of the same page. Preserve meaningful
    # query arguments, collapsing only known tracking and ordering changes.
    query=sorted((k,v) for k,v in parse_qsl(parsed.query,keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in ("gclid","fbclid"))
    return (parsed.hostname.lower().rstrip("."),parsed.port or 443,_path(parsed.path),query)


def _claims(item):
    """Use confirmed dispositions and opened pages, never investigator/reviewer phrasing.

    The source ledger contains offsets into the exact, assessment-bound result.
    All targets need evidence. Optional extra tests cannot inflate a repeated
    assignment, and a different combination of old pages is not a new observation.
    """
    scope=item.get("research_scope")
    if not scope or not scope.get("subjects"):
        return
    required={subject_key(s) for s in scope["subjects"]}
    rows=item.get("opened_sources",())
    targets=item["targets"]
    if (not isinstance(rows,list) or len(rows)!=len(targets) or len(required)!=len(scope["subjects"])
            or len({subject_key(t["subject"]) for t in targets})!=len(targets)):
        return
    answer=item["result"]
    lines=findings(answer)
    observations=set()
    for i,(test,record) in enumerate(zip(targets,rows,strict=True),1):
        line=lines.get(str(i))
        if (not line or line[2]=="unknown" or not bound(line,targets,i)
                or not isinstance(record,dict) or record.get("target")!=i):
            return
        subject=subject_key(test["subject"])
        others=record.get("also",[])
        if not isinstance(others,list):
            return
        for offset in [record,*others]:
            if not isinstance(offset,dict):
                return
            start,length=offset.get("start"),offset.get("length")
            if (type(start) is not int or type(length) is not int or start<line.start(3)
                    or start+length>line.end(3) or not _url(url:=answer[start:start+length])):
                return
            if subject in required:
                # Keep the disposition in the claim, but do not count opening the
                # same page for an inverted question as another observation.
                observations.add((_digest([subject,_page(url)]),line[2]))
        required.discard(subject)
    if not required:
        return sorted(observations)


def _review_claims(targets,answer):
    """Bind a local review to actual findings, independent of numbering or test wording."""
    lines=findings(answer)
    claims=[]
    for i,test in enumerate(targets,1):
        line=lines.get(str(i))
        if not line or not bound(line,targets,i):
            return
        subject=subject_key(test["subject"])
        # Keep citations distinct from text so their order cannot change a claim.
        prose,links=_parts(_presentation(line[3]))
        body=key(prose)[len(key(_presentation(test["subject"]))):]
        pages={_digest([subject,_page(link)]) for link in links}
        claims.append((subject,line[2],text_key(body),sorted(pages)))
    return sorted(claims)


def _review_key(claims):
    return _digest(["review",claims]) if claims else None


def _already_credited(db,author,observations):
    from . import org_growth, org_research
    if not observations or not org_research.installed(db):
        return False
    known=db.execute(f"""SELECT count(DISTINCT c.observation) FROM org_research_claims c
        WHERE c.observation IN (SELECT value FROM json_each(?)) AND c.job IN (
            SELECT reference FROM org_milestones WHERE member_id=? AND kind='verified'
            AND {org_growth.current(db)})""",(store.compact(sorted(observations)),author)).fetchone()[0]
    return known==len(observations)


def indexed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_review_keys'").fetchone())


def route_held(db,job):
    return (indexed(db) and bool(db.execute("SELECT 1 FROM org_review_keys WHERE job=? AND held",
                                           (job,)).fetchone())) or bool(legacy_trial_holds(db,job))


def legacy_trial_holds(db,job=None):
    """Apply the new proof gate on old read-only snapshots before the first upgrade."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_freeze_trial_rule_v4'").fetchone() or not installed(db):
        return []
    held=[]
    for row in db.execute("""SELECT s.id,s.state,s.title,s.kind,s.verify,coalesce(prior.brief,s.brief) AS brief,
            t.targets,p.*,EXISTS(SELECT 1 FROM org_task_runs WHERE job=s.id) AS measured
            FROM org_task_provenance p JOIN org_sessions s ON s.id=p.job
            JOIN org_task_tests t ON t.job=p.job LEFT JOIN org_quality q ON q.job=p.job
            LEFT JOIN org_quality parent ON parent.followup=s.id LEFT JOIN org_sessions prior ON prior.id=parent.job
            WHERE (s.state='queued' OR q.status='met') AND (? IS NULL OR s.id=?)""",(job,job)):
        ident=row["id"]
        queued=row["state"]=="queued"
        try:
            saved=json.loads(row["trial_rule"]) if "trial_rule" in row.keys() else {}
            if not isinstance(saved,dict) or saved.keys()-{"trial_check","minimum_executions"}:
                raise ValueError("Unknown trial rule.")
            # Before dispatch, reject an incompatible selection. For an existing
            # award, the actual evidence may still prove the stronger criterion.
            rule=_rule(dict(row,targets=json.loads(row["targets"]),**saved),row["measured"],prior=not queued)
            if not rule:
                continue
            runs=trials(db,ident)
            if (current(db,ident) and len(runs)>=rule["minimum_executions"]
                    and (queued or _measured(rule,runs))):
                continue
        except ValueError:
            pass
        held.append(ident)
    return held


def upgrade_claims(db):
    """Index old receipts once. Do not infer approval or overwrite the original audit hashes."""
    if not installed(db):
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_review_digest_v5'").fetchone():
        # Rebuilding the credit index also rebuilds any trial holds in it.
        db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v4")
        _index_claims(db)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_freeze_trial_rule_v4'").fetchone():
        return
    # Replay the complete assignment once, including count-only requests
    # and the original terms of a manager-authorized retry.
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule")
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v2")
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v3")
    if "trial_rule" not in {col[1] for col in db.execute("PRAGMA table_info(org_task_provenance)")}:
        db.execute("ALTER TABLE org_task_provenance ADD COLUMN trial_rule TEXT NOT NULL DEFAULT '{}'")
    # Retain the original plan, vote and charge. Held keys are excluded from
    # Work, promotion evidence and the verified cost denominator together.
    hold="""INSERT INTO org_review_keys(job,digest,held) VALUES({},'',1)
            ON CONFLICT(job) DO UPDATE SET held=1"""
    db.executemany(hold.format("?"),((job,) for job in legacy_trial_holds(db)))
    db.execute(f"""CREATE TRIGGER org_freeze_trial_rule_v4 AFTER UPDATE OF trial_rule ON org_task_provenance
        WHEN NEW.trial_rule IS NOT OLD.trial_rule BEGIN {hold.format("NEW.job")}; END""")


def _index_claims(db):
    from . import org_growth, org_research
    db.execute("""CREATE TABLE IF NOT EXISTS org_review_keys(
        job INTEGER PRIMARY KEY REFERENCES org_task_provenance(job),
        digest TEXT NOT NULL, held INTEGER NOT NULL)""")
    db.execute("DROP INDEX IF EXISTS org_review_digest")
    db.execute("DROP INDEX IF EXISTS org_review_digest_v2")
    db.execute("DROP INDEX IF EXISTS org_review_digest_v3")
    db.execute("DROP INDEX IF EXISTS org_review_digest_v4")
    # Replay live awards in order. A withdrawn result cannot disqualify a
    # later finding. Separate local executions have their own credit rule.
    reviews=set()
    pages=set()
    for row in db.execute(f"""SELECT s.id,s.actor,s.title,s.brief,s.verify,s.created,s.kind,
            s.answer,t.targets,p.observed,p.credit,a.id AS award,
            EXISTS(SELECT 1 FROM org_task_runs WHERE job=s.id) AS measured
            FROM org_task_provenance p
            JOIN org_sessions s ON s.id=p.job JOIN org_task_tests t ON t.job=p.job
            LEFT JOIN (SELECT id,member_id,reference FROM org_milestones
                       WHERE kind='verified' AND {org_growth.current(db)}) a
              ON a.member_id=s.actor AND a.reference=CAST(s.id AS TEXT)
            WHERE p.credit!='' OR s.kind!='research' ORDER BY a.id"""):
        job=row["id"]
        targets=json.loads(row["targets"])
        held=row["kind"]!="research" and org_research.reserved(db,row["actor"],row["title"],
            row["brief"],row["verify"],targets,through=row["created"])
        if not held and not row["credit"]:
            continue
        digest=_review_key(_review_claims(targets,row["answer"])) if not held else None
        observations=set()
        if row["kind"]=="research" and (scope:=org_research.binding(db,job)):
            # Keep the original page hashes, adding normalized aliases only
            # for already credited source observations on a bound scope.
            claims=_claims(dict(targets=targets,result=row["answer"],research_scope=scope,
                                opened_sources=json.loads(row["observed"]).get("opened",[])))
            if claims:
                observations={(row["actor"],obs) for obs,_ in claims}
                db.executemany("INSERT OR IGNORE INTO org_research_claims VALUES(?,?)",
                               ((job,obs) for obs,_ in claims))
        if row["award"] and not held:
            identity=(row["actor"],digest)
            if not row["measured"]:
                held=observations<=pages if row["kind"]=="research" else identity in reviews
            if not held:
                if digest:
                    reviews.add(identity)
                pages.update(observations)
        db.execute("""INSERT INTO org_review_keys VALUES(?,?,?) ON CONFLICT(job) DO UPDATE SET
            digest=excluded.digest,held=excluded.held WHERE org_review_keys.held=0""",
            (job,digest or "",int(held)))
    db.execute("CREATE INDEX org_review_digest_v5 ON org_review_keys(digest) WHERE digest!=''")


def credit(db,item):
    """A repeated answer to identical tests cannot become a second experience."""
    from . import org_growth
    upgrade_claims(db)
    review=_review_claims(item["targets"],item["result"])
    identity=_review_key(review)
    executions=sorted(r["execution_id"] for r in item.get("compute_trials",[]))
    if executions:
        # The underlying work earns credit once per author, including older
        # credits computed from prose. A renamed task or cache alias adds no sample.
        if db.execute("""SELECT 1 FROM org_task_runs r
                JOIN org_task_provenance p ON p.job=r.job AND p.credit!=''
                JOIN org_sessions s ON s.id=p.job JOIN org_notes n ON n.id=s.note
                WHERE s.actor=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
                GROUP BY r.job HAVING count(*)=? AND
                sum(r.execution IN (SELECT value FROM json_each(?)))=? LIMIT 1""",
                (item["author"],len(executions),store.compact(executions),len(executions))).fetchone():
            return False
        fingerprint=_digest(["executions",executions])
        if db.execute("""SELECT 1 FROM org_task_provenance p JOIN org_sessions s ON s.id=p.job
            JOIN org_notes n ON s.note=n.id WHERE p.credit=? AND s.actor=? AND n.withdrawn_at IS NULL
            AND n.superseded_by IS NULL""",(fingerprint,item["author"])).fetchone():
            return False
    elif item["kind"]!="research":
        fingerprint=identity
        if not fingerprint or db.execute(f"""SELECT 1 FROM org_review_keys r
                WHERE r.digest!='' AND r.digest=? AND r.job IN (
                    SELECT reference FROM org_milestones WHERE member_id=? AND kind='verified'
                    AND {org_growth.current(db)}) LIMIT 1""",(identity,item["author"])).fetchone():
            return False
        # A quoted URL is not an attested page open. It can identify
        # a replay of an earlier public observation but cannot create one.
        if all(pages for *_,pages in review) and _already_credited(
                db,item["author"],{page for *_,pages in review for page in pages}):
            return False
    if item["kind"]=="research":
        claims=_claims(item)
        if not claims:
            return False
        observations=[obs for obs,_ in claims]
        if not executions:
            if _already_credited(db,item["author"],set(observations)):
                return False
            fingerprint=_digest(["research",claims])
        db.executemany("INSERT INTO org_research_claims(job,observation) VALUES(?,?)",
                       ((item["task_id"],obs) for obs in observations))
    if identity:
        db.execute("INSERT INTO org_review_keys VALUES(?,?,0)",(item["task_id"],identity))
    db.execute("UPDATE org_task_provenance SET credit=? WHERE job=?",(fingerprint,item["task_id"]))
    return True
