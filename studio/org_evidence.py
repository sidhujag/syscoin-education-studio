"""Evidence for managed assignments. Only public execution facts cross the task boundary."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
import operator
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
# A block quotation can be indented or have its marks on separate
# lines. Its speaker owns all the rows up to the matching close.
_SOURCE_SPANS=re.compile(_URL.pattern+_TITLE+r"""|(?<!\w)(["'])((?:(?!\1(?!\w)).)+)\1(?!\w)""",re.S)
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
_COUNT=r"(?:\d{1,3}|"+'|'.join(_NUMBERS)+r")"
_FIXTURE_NAMES="|".join(map(re.escape,org_compute.MEASUREMENTS))
_RUN_KIND=(r"(?:executions?|trials?|(?:benchmark\s+)?runs?|reruns?|invocations?|measurements?|"
           r"repetitions?|replications?|experiments?|ejecuci[oó]n(?:es)?|pruebas?)\b")
_RUN_DETAIL=(r"(?:(?:distinct|successful|separate|fresh|completed|different|independent|unique|linked|submitted|"
             r"measured|compute|cpu|gpu|local|studio|total|overall|combined)\s+){0,5}")
_REQUIRES=re.compile(rf"\b({_COUNT})\s+{_RUN_DETAIL}(?:(?:{_FIXTURE_NAMES})\s+)?{_RUN_KIND}")
_TIMES=re.compile(rf"\b(?:once|twice|thrice|({_COUNT}) times|second time|third time)\b")
_UNIT_NAME=r"(?:benchmark|fixture|program|metric)"
_SHARE=rf"(?:each|apiece|per(?: {_UNIT_NAME}|(?=\s*(?:$|[.,;:!?)—–]))))"
_DISTRIBUTED=re.compile(rf"\b(?:both|all {_UNIT_NAME}s|every {_UNIT_NAME}|{_SHARE})\b")
_SUBJECT_JOIN=re.compile(rf"\band (?=(?:the )?(?:{_FIXTURE_NAMES})\b)")
_LEADING=r"(?:\b(?:for|on|in) |(?:^|[.!?;,]|\b(?:then|but|and)\b) *)"
_COUNT_MODIFIER=re.compile(
    rf"({_LEADING}{_DISTRIBUTED.pattern}"
    rf"(?: {_UNIT_NAME}s?| of [^.!?;,\n]+)?) *,\s*",re.M)
_TOTAL=r"(?:in )?(?:total|overall|combined|altogether)"
_SHORT_COUNT=re.compile(rf"(?<![\w.+-])({_COUNT}) (?=(?:(?:of|for) (?:{_FIXTURE_NAMES}|each)|{_SHARE}|{_TOTAL}|{_FIXTURE_NAMES})\b)")
_ROW_NAME=rf"\b({_FIXTURE_NAMES})"
_NAMED_ROW=re.compile(rf"{_ROW_NAME}[ \t]*[:—–][ \t]*")
_PRODUCT=rf"{_ROW_NAME}\s*(?:×|x(?=\s*\d))\s*"
_FACTOR=rf"({_COUNT})\b(?!\.\d)"
_MULTIPLIER=re.compile(rf"{_PRODUCT}(?:{_FACTOR})?")
# Read a complete quantity before treating a break as a new instruction.
_AMOUNT=r"(?:at\s+least|exactly|a\s+(?:minimum|total)\s+of)"
_TABLE_ENTRY=re.compile(rf"{_PRODUCT}{_FACTOR}|{_ROW_NAME}\s*[:—–]\s*"
                        rf"(?:{_AMOUNT}\s+)?{_REQUIRES.pattern}",re.I)
_DIVISION=r"(?:split|divided?|distributed?|allocated?|shared?)\b"
_DIVIDE=re.compile(rf"\b{_DIVISION}(?: of)?(?: (?:all|the|these|those)\b)*"
                   rf"(?: {_AMOUNT})?(?: ({_COUNT})\b(?!\.\d))?")
_EVEN=re.compile(r"\b(?:equally|evenly|(?:equal|even) split)\b")
_RUN_OBJECT=re.compile(rf"(?:{_RUN_DETAIL}{_RUN_KIND}(?: {_TOTAL})?|{_TOTAL}|them|of them)")
_RECIPIENTS=r"(?:between|among(?:st)?|across|over)"
_UNCLEAR_SHARE=re.compile(rf"\b(?:{_COUNT}(?:[./–-]| (?:or|to) ){_COUNT}|several|a few|multiple|many)"
                          rf"(?: (?:runs?|trials?|executions?))? (?:{_SHARE})\b")
_TOTAL_BEFORE=re.compile(r"\b(?:total(?: of)?|totall?ing|overall|altogether) $")
_TOTAL_AFTER=re.compile(rf" {_TOTAL}\b")
_EXECUTIONS=re.compile(r"\b(?:executions?|runs?|ejecuci[oó]n(?:es)?)\b\s*(?:ids?\s*)?[:=]?\s*"
    r"((?:#\s*)?\d+(?:\s*(?:,\s*(?:and\s+)?|and\s+|y\s+|&\s*)(?:#\s*)?\d+)*)\b(?![.]\d)")
_LOCAL=re.compile(rf"\b(?:compute pool|{_FIXTURE_NAMES}|(?:execution|run) (?:ids?|receipts?|outputs?)|linked trials?"
                  r"|(?:linked|measured|observed|submitted|distinct|fresh|successful|compare|verify) (?:the )?(?:executions?|runs?))\b"
                  r"|\bruns?\s*#")
_NOUN=re.compile(r"\b(?:executions?|ejecuci[oó]n(?:es)?)\b")
_PUBLIC_SOURCE=r"(?:the |a |its |their )?(?:(?:published |public )?(?:paper|study|authors?)|(?:published |public )report|literature)\b"
_ATTRIBUTION=re.compile(rf"\b(?:{_PUBLIC_SOURCE}|the report|published results?)\b")
# A quoted table can belong to a work, its authors or a new
# assignment. Recognize a byline independently of the source title.
_BYLINE=r"(?:authors?|researchers?|(?:original|research) team)"
_QUOTED_SPEAKER=re.compile(
    rf"(?:{_ATTRIBUTION.pattern}|\b(?:(?:the )?(?:{_BYLINE}|article)|their report|the team)\b)"
    .replace(" ",r"\s+"),re.I)
# Look for the action governing a reference at the *start* of the
# instruction. Its object may include an arbitrary table, section,
# qualifier or author credit. Keep an explicit speaking subject apart.
_CONSULT=re.compile(r"^(?:(?:please|first|then|now|also|[\w-]+ly|do) )*"
    r"(?:use|read|consult|check|cite|review|reference|study|consider|compare|"
    r"skim|scan|examine|inspect|see|note|evaluate|visit|revisit|open|find|search|"
    r"look|refer|go|start|begin|work|draw|learn|rely|turn|take|have|get|make|come|"
    r"glance|browse|pull|spend|verify|run|double-check|summari[sz]e|analy[sz]e|listen)\b")
_REPORT_SUBJECT=re.compile(rf"\b(?:(?:the|these|its|their) )?(?:{_BYLINE}|they|(?:the |our )?team)\b(?!['’])")
_SOURCE_LINK=re.compile(r"(?:^| )(?:of|in|from|with|to|by|at|on|about|through|over|into|using)"
                         r"(?: (?:this|that|our|the|your|a|new|previous|published|original|cited|attached|provided))*$")


def _source_object(phrase):
    if not phrase or _REPORT_SUBJECT.match(phrase):
        return False
    # Another actor can start a new proposition after a request, as
    # in "Review the graph. The authors ...". Don't transfer their verbs.
    if _CONSULT.match(phrase):
        return not _REPORT_SUBJECT.search(phrase)
    return bool(_SOURCE_LINK.search(phrase) and not _ATTRIBUTION.search(phrase))


_REPORT_VERB=r"(?:(?:describ|not)(?:e|es|ed)|(?:report|document|list|record)(?:s|ed)?)"
_REPORTED_BEFORE=re.compile(rf"\b(?:paper|study|report|authors?|published account)(?:'s? | of | {_REPORT_VERB} (?:the )?)$")
_REPORTING=re.compile(rf" (?:{_REPORT_VERB}|\w+ed|ran|found|wrote)\b")
_REPORTED_NEXT=re.compile(rf"^\s*(?:it|they){_REPORTING.pattern}")
_REPORTED_AFTER=re.compile(
    rf" (?:as )?(?:(?:reported|documented|described|listed|recorded) )?(?:in|by|from) {_PUBLIC_SOURCE}")
# A decimal point belongs to the threshold, not the sentence boundary.
_CLAUSE=re.compile(r"(\.(?!\d)|[!?;,\n]|\b(?:and|but|then)\b)")
_REPEAT=r"(?:reproduce|replicate|re-?run|repeat)"
# The referenced quantities are a single noun phrase. Descriptors
# may be stacked ("their exact reported per-benchmark counts"). Keep
# the match inside this phrase, clear of later actions or new numbers.
_COUNT_ATTRIBUTE=(r"(?:the|those|these|that|this|their|its|same|very|exact|precise|identical|"
                  r"original|previous|given|respective|per-benchmark|benchmark|run|trial|execution|"
                  r"[\w-]+['’]s?|[\w-]+ly|[\w-]+ed)")
_COUNT_OBJECT=re.compile(rf"(?: {_COUNT_ATTRIBUTE}){{0,9}} (?:counts|split|allocation|distribution|sample sizes)\b")
# A request to *use* an allocation in a local run is a reference to
# published quantities. Using the numbers in a report is not.
_APPLY=r"(?:use|apply|adopt|follow|keep|match|maintain|carry over|stick to)"
_APPLY_COUNTS=re.compile(rf"\b{_APPLY}(?={_COUNT_OBJECT.pattern})")
_LOCAL_CONTEXT=(r"(?:here|locally|(?:at|in|on|for|to|during|with|throughout|when doing) "
                r"(?:(?:our|the|these|those|your|my|this|each|every|all|of) )*"
                r"(?:(?:next|local|new|own|fresh|studio|benchmark|independent|test|upcoming|planned) )*"
                r"(?:runs?|trials?|measurements?|executions?|reruns?|replications?|experiments?|testing|"
                r"compute pool|(?:local|studio) benchmarks?)|"
                r"(?:when|while) (?:replicating|repeating|reproducing|rerunning|running)"
                r"(?: (?:this|the|that|our|their) (?:study|experiments?|measurements?|trials?|runs?))? locally)\b")
# Keep the action at the end of the match in both orders. Its object
# still needs to bind the published split when a total is also stated.
_LOCAL_COUNTS=re.compile(rf"\b(?:{_APPLY}(?={_COUNT_OBJECT.pattern} {_LOCAL_CONTEXT})|"
    rf"{_LOCAL_CONTEXT},? (?:(?:please|also|now|then|just|[\w-]+ly) )*"
    rf"{_APPLY}(?={_COUNT_OBJECT.pattern}(?! (?:as|in|for) (?:the |a )?(?:reference|context|report|summary|comparison)\b)))")
_REPRODUCE=re.compile(rf"\b(?:{_REPEAT}|locally|compute pool|{_FIXTURE_NAMES}|(?:local|studio) (?:compute|runs?|trials?)"
                      r"|(?:execution|run) (?:ids?|receipts?))\b")
_NO_REPEAT=re.compile(rf"\b(?:do not|don['’]t|never) (?:{_REPEAT}|run|{_APPLY}(?={_COUNT_OBJECT.pattern})"
                      r"|use (?:the )?(?:studio )?compute pool)\b")
_COPY=re.compile(r"\b(?:wording|(?:provided|supplied|quoted) (?:copy|text|excerpt|draft)"
                 r"|(?:draft|caption|glossary|excerpt|copy) (?:explicitly )?(?:say|state|mention|include|count|describe)s?"
                 r"|redacción|(?:borrador|glosario|extracto) (?:dice|menciona|incluye))\b")
_COUNTED_ACTION=re.compile(r"\b[\w-]+ (runs \d+) [a-z][\w-]*s\b")
_FIXTURE=re.compile(rf"\b(?:{_FIXTURE_NAMES})\b")
_CODE=re.compile(r"\b(?:code|program)[ _-](?:sha-?256|hash)\s*(?:[:=]|is\b)?\s*([a-z0-9]+)\b")
_FIELD=re.compile(r"\b(benchmark|fixture|program|metric|unit)\s*[:=]\s*([^.,;!?\n]+)")
TRIAL_RULES=("","observe","equal_output","meet_target","miss_target","target")
_COMPARATORS={"lt":operator.lt,"lte":operator.le,"eq":operator.eq,"gte":operator.ge,"gt":operator.gt}
_OUTPUT=r"(?:outputs?(?: values?)?|results?|values?)"
_IDENTICAL=r"(?:equal|identical|matching|(?:the )?same)"
_SAME=rf"{_IDENTICAL} {_OUTPUT}"
_EQUAL=re.compile(rf"\b{_SAME}\b|\b{_OUTPUT} (?:must|shall|have to|need to) "
                  rf"(?:(?:all |exactly )?(?:match|agree)|(?:all )?be {_IDENTICAL})\b"
                  r"|\bcon (?:el mismo resultado|la misma salida)\b")
_OPTIONAL_EQUAL=re.compile(
    rf"\b(?:(?:(?:do(?:es)? not|don[’']t|doesn[’']t) require|without requiring|no requirement for) "
    rf"(?:{_SAME}|(?:the )?{_OUTPUT} to (?:match|agree|be {_IDENTICAL}))"
    rf"|{_SAME} (?:is|are) (?:not required|optional)"
    rf"|no {_SAME} (?:is |are )?required)\b")
_OBSERVATION=re.compile(r"\b(?:whether|(?:report|note|check|identify|determine|see|record|describe|find out|even) if|"
                        r"(?:do(?:es)? not|don[’']t|doesn[’']t) require|without requiring|may be)\b")
_QUESTION=re.compile(r"^\s*(?:are|is|was|were|did|does|do|has|have|had)\b(?!\s+(?:not|require)\b)")
_SENTENCE=re.compile(r"(\.(?!\d)|[!?;\n])")
_OBLIGATION=re.compile(r"\b(?:must|shall|should|require[ds]?|only if|need to|have to)\b")
_QUANTITY=rf"(?:{_OUTPUT}|each|both|all|every|scores?|metrics?|targets?|limits?|thresholds?|speedup|measurements?|runs?|executions?)"
_MEASURED_TERM=re.compile(rf"\b{_QUANTITY}\b")
_SUBJECT=re.compile(rf"^(?:(?:the|measured|recorded) )*{_QUANTITY}\b")
_INTRO=re.compile(r"(?:(?:the|a|an|each|every|both|all|same|two|their|current|measured|recorded)\b\s*)*")
_LABELLED=re.compile(r"^[\w -]{1,64}:")
_AGREEMENT=re.compile(r"\b(?:match(?:ed|es)?|agree[sd]?|differ(?:ed|s)?|equal|identical|same)(?: exactly)?$")
_CONDITION=re.compile(r"\b(?:pass(?: condition)?|acceptance|requirement|success criterion)(?:\s*:| (?:only )?if)\s*")
_BOUNDS={"gt":(">", "above", "greater than", "more than", "exceed", "exceeds", "exceeding", "exceeded",
               "higher than", "over", "top", "tops", "topping", "topped"),
         "gte":(">=", "≥", "at least", "no less than", "greater than or equal to"),
         "lt":("<", "below", "less than", "lower than", "under"),
         "lte":("<=", "≤", "at most", "no more than", "less than or equal to"),
         "eq":("=", "==", "exactly", "equal to")}
_BOUND_OP={word:op for op,words in _BOUNDS.items() for word in words}
_BOUND=re.compile(r"("+"|".join((r"\b" if word[0].isalpha() else "")+re.escape(word)
                  for word in _BOUND_OP)+r")\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?)")
_VALUE=re.compile(rf"\b(?:{_QUANTITY}|must|shall|should|only if|requires?|be|are|is|stay|remain|returns?|yields?|produce[sd]?)"
                  r"(?:\s+of)?\s*(?:strictly\s*)?$")
_BOUND_UNIT=re.compile(r"\s*(×|%|(?:x|cases?|ms|milliseconds?|s|seconds?)\b)")
_RANGE=re.compile(r"\b(?:between|(?:in )?(?:the )?range|within(?=\s*[\[(]))\b")
_UNPARSED_BOUND=re.compile(r"\b(?:threshold|(?:lower|upper) bound|(?:minimum|maximum) (?:value|result|output)|"
                           r"or (?:higher|lower|more|less|better))\b")
_TARGET=re.compile(r"\bmust (meet|reach|exceed|miss) (?:the |their )?(?:declared )?targets?\b")
_REQUEST=re.compile(r"\b(?:use|require|perform|collect|conduct|submit|obtain|carry out|run|link|launch|"
                    rf"execute|provide|include|needs?|measure|complete|compare|record|verify|confirm|{_REPEAT})\b")
# A fronted subject governs the coordinated actions up to the first
# measured quantity. Subsequent requests get their own subject.
_ACTIONS=re.compile(rf"({_LEADING}{_DISTRIBUTED.pattern})([^.;!?\n]*?)(?={_REQUIRES.pattern})",re.M)
_BINDING_COUNT=re.compile(r"\b(?:mandatory|needed|necessary|obligatory|compulsory|essential)\b")
_MEASUREMENTS=re.compile(r"\b(?:runs|executions?|trials?|reruns?|repetitions?|replications?|measurements?|invocations?)\b")
_PUBLISHED=re.compile(r"\b(?:paper|authors?|published|public report|literature|reported|clinical trials?)\b")
_UNCLEAR_TEST=re.compile(r"\b(?:must|shall|only if|unless|threshold|tolerance|within|consistent|converge|"
                         r"agree(?:ment)?|match(?:ing)?|identical|equal|equivalent|exceed|below|above|"
                         r"repeatab(?:le|ility)|reproducib(?:le|ility)|replicat(?:ion|e)|same|exact(?:ly)?|"
                         r"(?:at least|at most) \d+|\d+ or (?:more|less|better))\b|[<>]=?")
_LOCAL_ACTION=re.compile(r"\b(?:replicate|re-?run|(?:local|studio) compute|"
                         r"(?:replication|reproduction) (?:is )?(?:required|mandatory)|"
                         r"(?:run|execute|repeat|reproduce|compute|make) (?:[\w-]+ ){0,3}"
                         r"(?:benchmarks?|experiments?|simulation|program|script|code|results?|"
                         r"computation|calculation|test|twice|thrice|it|answer))\b")


class TrialRuleError(store.Conflict):
    """A fixable measurement choice, distinct from a stale assignment version."""


class RunMinimumError(TrialRuleError):
    """The explicit total is too small for the requested measurements."""


def trial_rule(rule):
    """Validate an entire owner choice. No defaults or worker-selected thresholds."""
    if not isinstance(rule,dict) or rule.get("trial_check") not in TRIAL_RULES[1:]:
        raise TrialRuleError("Choose how to check the compute evidence.")
    check=rule["trial_check"]
    minimum=rule.get("minimum_executions")
    fields={"minimum_executions","trial_check"}
    if type(minimum) is not int or not 1<=minimum<=8:
        raise TrialRuleError("Choose a minimum of one to eight distinct runs.")
    if check=="equal_output" and minimum<2:
        raise TrialRuleError("Matching outputs require at least two distinct runs.")
    if check=="target":
        fields.update(("target","comparator"))
        target=rule.get("target")
        if (not isinstance(rule.get("comparator"),str) or rule["comparator"] not in _COMPARATORS
                or type(target) not in (float,int) or abs(target)>2**53-1 or not math.isfinite(target)):
            raise TrialRuleError("Choose a comparator and a finite numeric target between −9007199254740991 and 9007199254740991.")
    if set(rule)!=fields:
        raise TrialRuleError("Supply a comparator and target only for a numeric target.")
    return dict(rule)


def rule_fields(item):
    return {field:item[field] for field in ("trial_check","minimum_executions","comparator","target")
            if field in item}


def describe(rule):
    count=rule["minimum_executions"]
    labels={"observe":"Report each result, including differences.",
            "equal_output":"The recorded outputs must match.",
            "meet_target":"Each benchmark must meet its own target.",
            "miss_target":"Each benchmark must miss its own target."}
    if rule["trial_check"]=="target":
        symbol={"lt":"<","lte":"<=","eq":"=","gte":">=","gt":">"}[rule["comparator"]]
        check=f'Each measured value must be {symbol} {rule["target"]}.'
    else:
        check=labels[rule["trial_check"]]
    return f"At least {count} distinct completed run{'s' if count>1 else ''}. {check}"


def _editorial(choice):
    # The actual tests must ask about written material. Neither the title
    # nor an instruction inside the supplied material can opt out of checks.
    tests=[choice.get("verify",choice.get("criterion","")),*(t["test"] for t in choice.get("targets",()))]
    checks=key(" ".join(tests))
    return choice.get("kind")=="review" and _COPY.search(checks) and not _NOUN.search(checks)


def _separate_comparison(previous,line):
    # A yes/no question can wrap even after its value. Only the eventual
    # question mark makes it optional. A bare comparison after an observation
    # still starts a separate requirement.
    tail=_SENTENCE.split(previous)[-1]
    if _LABELLED.match(line) or _CONDITION.match(line):
        return True
    if _QUESTION.match(tail):
        return False
    # "At least 4 trials" names a sample count, not a result threshold.
    # Include the following line in case it supplies the counted noun.
    if any(not _REQUIRES.match(tail+" "+line,m.start(2)) for m in _BOUND.finditer(tail)):
        return True
    # A fresh subject starts its own comparison regardless of how the
    # previous observation ended ("matched exactly", "seemed stable", ...).
    # Keep a subject that wraps just after "whether", "both", etc. together.
    observed=_OBSERVATION.search(tail)
    if not observed:
        return False
    if _OBLIGATION.search(_CLAUSE.split(line,1)[0]):
        return True
    content=tail[observed.end():].strip()
    if _INTRO.fullmatch(content) or content.endswith((" a"," an"," the")):
        return False
    # A limit on its own line can be a continuation of "both outputs are".
    # After a complete observation it is a new check.
    if limit:=_BOUND.match(line):
        if limit[1][0] in "<>=≥≤":
            return not (_VALUE.search(content) or content.endswith((" was"," were")))
        return limit[1]!="exactly" and bool(_AGREEMENT.search(content))
    if not _SUBJECT.match(line):
        return False
    # A subject can itself cross the line break. Use the same grammar as
    # the evidence check so “output values” still names one measurement.
    return not any(m.start()<len(content)<m.end() for m in _MEASURED_TERM.finditer(content+" "+line))


def _objective(*fields,research=True):
    """Resolve the author's instructions separately from cited material."""
    sources=[]
    text=_blocks(fields,research,sources)
    return _measurement_terms(text,sources) if research else text


def _blocks(fields,research,sources=None):
    """Unwrap prose without collapsing lists, labels or independent requirements."""
    def instruction(clause,standalone=False):
        # Modifiers can come before or after "please". They do not
        # change the speaker or turn a requested action into a citation.
        lead=re.match(r"(?:(?:please|[\w-]+ly|also|again|now|first|then|just|above|below) )*",clause)
        if "please" in lead[0].split():
            return True
        clause=clause[lead.end():]
        action=_REQUEST.match(clause)
        if not action and (modal:=_OBLIGATION.search(clause)):
            action=_REQUEST.search(clause,modal.end())
        if not action:
            return False
        rest=clause[action.end():].lstrip()
        # The action itself cannot be its own object. A word like
        # "repeat" can modify a noun in the speaker's caption.
        return (standalone or not rest or _REQUIRES.match(rest) or _TIMES.match(rest)
                or _FIXTURE.match(rest) or re.match(r"(?:this|that|these|those|the following)\b",rest)
                or (rest.startswith("the ") and _MEASUREMENTS.match(rest[4:])))

    def separate_quotes(field):
        """Keep a speaker's introduction and its quoted measurements together."""
        # Only offsets in the supplied text can delimit the quotation.
        # A prior owner instruction can share a line with the speaker.
        # A quotation containing only names is a single subject list.
        # Join it before sentence splitting, even when a semicolon or
        # line break separates names inside the list.
        def subjects(match):
            if match[1]:
                # A sentence can end inside the closing quotation mark.
                # Preserve its boundary, separate from the last subject.
                raw=match[2].strip()
                body=raw.rstrip(".!?")
                body_list=_ITEM.sub("",body)
                names=re.split(r"[,;&|/+]\s*(?:(?:and|then)\s+)?|\band\b|\n+",body_list,flags=re.I)
                # Punctuation and line wraps can coincide in a copied list.
                names=[key(name) for name in names if name.strip()]
                if names and all(_FIXTURE.fullmatch(name) for name in names):
                    return " and ".join(names)+raw[len(body):]
            return match[0]

        field=_SOURCE_SPANS.sub(subjects,field.translate(_QUOTES))
        pieces=[]
        start=0
        for match in _SOURCE_SPANS.finditer(field):
            if not match[1]:
                continue
            before=field[start:match.start()]
            def speaker_label(m):
                # In "Study the table in the paper", "study" is a
                # transitive verb. It cannot own a second attribution.
                return not (key(m[0]) in ("study","report") and
                            re.match(r"\s+(?:the|a|an|their|our|its|this|these|those)\b",before[m.end():],re.I)
                            and not key(_SENTENCE.split(before[:m.start()])[-1]))
            speakers=[m for m in _QUOTED_SPEAKER.finditer(before) if speaker_label(m)]
            if not speakers:
                continue
            speaker=speakers[-1]
            # Verbs can also be publication nouns ("the authors study,
            # execute and compare ..."). Keep the governing subject when
            # the later match is a bare verb in its own clause.
            if len(speakers)>1 and key(speaker[0]) in ("study","report"):
                previous=speakers[-2]
                between=key(before[previous.end():speaker.start()])
                if not _SENTENCE.search(between) and (not between or
                        re.search(r"\b(?:they|researchers|authors|we|both|also|and|first)$",between)):
                    speaker=previous
            # "The authors read the paper and run ..." still describes
            # what the authors did. Walk back over coordinated objects
            # without crossing a sentence, list or paragraph boundary.
            for previous in reversed(speakers):
                if previous.end()>speaker.start():
                    continue
                between=before[previous.end():speaker.start()]
                phrase=key(between)
                reported=_REPORT_SUBJECT.search(phrase) and re.match(_REPORT_VERB,phrase)
                if _SENTENCE.search(between) or not (reported or _source_object(phrase)):
                    break
                speaker=previous
            tail=before[speaker.end():]
            if re.search(r"\n\s*\n",tail.rstrip()) or _SENTENCE.search(key(tail)):
                continue
            # Keep the entire caption with its speaker, including coordinated
            # noun phrases. A local action needs an object or measurement
            # of its own, or can take the quotation itself as its object.
            lead=key(tail)
            # Verbs governed by the named speaker describe the source.
            # Only a separate direction can make the quote our task.
            clauses=_CLAUSE.split(lead)
            # An introductory adjunct ("to check the study, ...") ends
            # before the first action. There is no reporting verb whose
            # quoted counts could take precedence over that instruction.
            # "To verify the paper run ..." and "For this study we
            # need to ..." address the worker. The named work is the object
            # of a purpose phrase, not a speaker introducing local evidence.
            prefix=before[:speaker.start()]
            # The complete introductory phrase can contain a compound
            # verb, adverbs, adjectives and nested prepositions. A source
            # named as the object of such a phrase is not its speaker.
            clause=key(_SENTENCE.split(prefix)[-1])
            purpose=re.match(r"(?:please )?(?:(?:in order |so as )?to|for|when|after|before|"
                             r"in|given|using|with|during|following|as part of)\b[^,]*$",clause)
            # An introductory phrase may already have its own object.
            # In "In their study the authors describe ..." the authors
            # are a new subject, with or without a comma after study.
            # A reporting verb after the subject governs the caption,
            # even if the introduction contains no publication title.
            reporter=re.match(r"(?:(?:above|below|and|its|their|the|appendix)(?:,? ))*"
                              r"(?:team|researchers|authors|they)\b",lead.lstrip(" ,"))
            if _QUOTED_SPEAKER.search(clause) or re.match(rf"(?:(?:also|often|[\w-]+ly) )*{_REPORT_VERB}\b",lead):
                purpose=None
            # A speaker governs coordinated verbs as well as noun phrases.
            # "They schedule and perform ..." describes the authors. A
            # clause addressed to us starts its own instruction instead.
            named=(_REPORT_SUBJECT.search(key(speaker[0])) or _REPORT_SUBJECT.search(clause)
                   or _REPORT_SUBJECT.search(clauses[0]))
            # "… the paper first, then run …" puts the reference ahead
            # of an independent action. The adverb can also occur without
            # punctuation. A named speaker still owns their sequence.
            preface=clauses[0].strip() in ("","first","beforehand","first of all")
            local=not reporter and bool(purpose or _source_object(clause) or not named and preface)
            if any(instruction(part.strip(),standalone=local) and
                   (local or re.search(r"\bplease\b",part)
                    or i and (clauses[i-1]=="but" or not named and clauses[i-1]=="then" and i>=3 and clauses[i-3]==","
                              or re.search(r"\b(?:we|you)\b",part)))
                   for i,part in enumerate(clauses) if i%2==0):
                # The paper is the purpose of the new task. Prevent a
                # second pass over individual clauses from giving that
                # paper ownership of the requested quantities.
                pieces.append(before[:speaker.start()])
                pieces.append(" ")
                start+=speaker.end()
                continue
            # The caption can name the subjects even if the quote only
            # refers to "each". Its names stay with the cited work.
            sources.append(_blocks((match[2],),research))
            if _FIXTURE.search(lead):
                sources.append(" ".join(sorted(_benchmarks(lead))))
            pieces.append(before[:speaker.start()])
            pieces.append(". ")
            start=match.end()
        return "".join((*pieces,field[start:]))

    def introduces_list(text):
        return text.endswith(":") or (_ATTRIBUTION.search(text)
            and re.search(rf"\b{_REPORT_VERB}(?: the following)?$",text))

    blocks=[]
    for field in fields:
        begin=len(blocks)
        start=True
        listing=False
        if sources is not None and research:
            field=separate_quotes(field)
        field=_presentation(field)
        if research:
            field=_TABLE_ENTRY.sub(lambda m:" ".join(m[0].split()),field)
        for raw in field.splitlines():
            heading=_ITEM.match(raw)
            line=key(raw[heading.end():] if heading else raw.lstrip(" \t•"))
            if not line:
                # A paragraph break separates instructions, but a list may
                # have space after its introduction or between its items.
                start=True
                continue
            label=_FIELD.match(line) or _CODE.match(line)
            item=research and (_NAMED_ROW.match(line) or _MULTIPLIER.match(line))
            # Keep a breakdown with its introduction, including a citation.
            # A quantity can wrap. End its row once the counted noun arrives.
            if item and len(blocks)>begin and (listing or introduces_list(blocks[-1])):
                blocks[-1]=blocks[-1].rstrip(".,;")+", "+line
            elif (start or item or heading or raw.lstrip().startswith("•") or label
                    or (_REQUEST.match(line) and _FIXTURE.search(line) and _FIXTURE.search(blocks[-1]))
                    or _separate_comparison(blocks[-1],line)):
                blocks.append(line)
                listing=False
            else:
                blocks[-1]+=" "+line
            # Inline first rows and rows on their own lines introduce the
            # same table. A subsequent local instruction starts a new block.
            listing=bool(listing or research and (_NAMED_ROW.search(line) or _MULTIPLIER.search(line)))
            start=bool(label or line.endswith((".","!","?",";")))
            if listing:
                row=blocks[-1].rsplit(",",1)[-1].strip()
                times=_MULTIPLIER.match(row)
                if not row.endswith((" was"," were"," is"," are"," been")):
                    start=start or bool(_REQUIRES.search(row) or times and times[2])
    return "\n".join(blocks)


def _counts(text):
    return [_NUMBERS[c] if c in _NUMBERS else int(c) for c in _REQUIRES.findall(text)]


def _benchmarks(text):
    return set(_FIXTURE.findall(text)) | {name for name,(metric,_) in org_compute.MEASUREMENTS.items()
                                          if key(metric) in text}


def _aggregate(match):
    return (re.search(r"\b(?:total|overall|combined)\b",match[0])
            or _TOTAL_BEFORE.search(match.string,0,match.start())
            or _TOTAL_AFTER.match(match.string,match.end()))


def _run_split(sentence):
    """Interpret equal distribution of executions, not other work in the brief."""
    for phrase in re.split(r",|\b(?:then|but)\b",sentence):
        if not _EVEN.search(phrase):
            continue
        # Keep the object of the verb. A recipient after 'between' or
        # 'across' is not the quantity being divided.
        phrase=re.sub(r"\b(?:equally|evenly)\s*","",phrase).strip()
        for split in _DIVIDE.finditer(phrase):
            obj=re.split(rf"\b(?:{_RECIPIENTS}|and)\b",phrase[split.end():],maxsplit=1)[0].strip()
            if obj:
                if _RUN_OBJECT.fullmatch(obj):
                    return split
                continue
            # Ellipsis ("Split evenly") or a passive subject ("four runs
            # evenly split"). An unrelated subject supplies no run count.
            # In "the cost of the runs", only "cost" is being split.
            lead=_OBLIGATION.split(phrase[:split.start()],1)[0]
            subject=re.split(r"\b(?:of|from|for|with|on|by|is|are|was|were|will|can|be)\b",
                             lead,maxsplit=1)[0].strip()
            # In “trial costs” the run noun modifies a different subject.
            if (not subject or re.search(rf"\b(?:{_FIXTURE_NAMES}|{_RUN_KIND})(?: {_TOTAL})?$",subject)
                    or re.fullmatch(r"(?:use )?(?:an? )?(?:equal|even)",subject)):
                return split


def _benchmark_minimums(terms,minimum=0):
    """Keep overall, shared and individually named minima distinct across approved fields."""
    required=dict.fromkeys(sorted(_benchmarks(terms)),1)
    if not required:
        return {}
    # Keep a named row together before treating punctuation as a separator.
    terms=_NAMED_ROW.sub(r"\1 ",terms)
    terms=re.sub(r"[—–&+:]",",",terms)
    terms=_join_modifier(terms)
    # The split may precede or follow its group quantity, including in
    # another sentence. Named or per-benchmark quantities still bind.
    sentences=_SENTENCE.split(terms)[::2]
    splits=[len(required)>1 and _run_split(sentence) for sentence in sentences]
    even=any(splits)
    overall=False
    total=minimum
    for sentence,split in zip(sentences,splits):
        counts=_counts(sentence)
        if split:
            # “Split all four between them evenly” omits the counted noun.
            if not counts and split[1] and split[1]!="both":
                total=max(total,_NUMBERS.get(split[1]) or int(split[1]))
                overall=True
        if not counts:
            continue
        total=max(total,*counts)
        # The quantity being divided is a total in either voice. It can
        # precede or follow the verb, independently of the recipients.
        divided={m.start(1) for m in _DIVIDE.finditer(sentence) if m[1]} if split else ()
        def group_count(m):
            if _aggregate(m) or m.start() in divided:
                return True
            if split and (verb:=_DIVIDE.search(sentence,m.end())):
                # A passive verb may follow several auxiliaries. Stop at
                # another clause, named assignment or individual minimum.
                bridge=sentence[m.end():verb.start()]
                return not (_CLAUSE.search(bridge) or _benchmarks(bridge)
                            or _DISTRIBUTED.search(bridge) or _REQUIRES.search(bridge))
            return False
        sentence=_REQUIRES.sub(lambda m:" " if group_count(m) else m[0],sentence)
        names=_benchmarks(sentence)
        remaining=_counts(sentence)
        if len(remaining)!=len(counts):
            overall=True
        if len(remaining)==1:
            match=_REQUIRES.search(sentence)
            before=sentence[:match.start()]
            # A single group quantity is the total. Explicitly named rows
            # and “per benchmark” quantities still bind each subject.
            # "Four trials of A and B" names the group. "Three trials of A
            # and include B" assigns the quantity to A alone.
            group=re.match(rf"\s+(?:of|for|on) (?:the )?(?:{_FIXTURE_NAMES})\b"
                           rf"(?: and (?:the )?(?:{_FIXTURE_NAMES})\b)*",sentence[match.end():])
            bound=_benchmarks(match[0]) or (group and len(_benchmarks(group[0]))==1)
            # Scope “each” to the quantity it modifies. A new instruction
            # such as “record each result” cannot multiply a trial count.
            # Include the complete noun phrase in “two trials of A and B
            # each” before looking for a new clause.
            end=match.end()+(group.end() if group else 0)
            # A conjunction inside the subject joins benchmarks, not actions.
            lead=_SUBJECT_JOIN.sub(" ",before)
            subject=_CLAUSE.split(lead)[-1]
            tail=_CLAUSE.split(sentence[end:],1)[0]
            # A per-subject floor can precede or follow the number.
            # Recipients of a single total ("split across ...") do not
            # multiply it, even when the recipient list says "every".
            scope=re.split(rf"\b{_RECIPIENTS}\b",subject+" "+tail,maxsplit=1)[0]
            separate=_DISTRIBUTED.search(scope)
            if (even and not bound and len(names)!=1 and not separate and not _TIMES.search(subject)
                    and (not _benchmarks(before) or _benchmarks(before)==names)):
                overall=True
                continue
            # "Both runs" is a count. "Both need two runs" distributes it.
            if (len(required)==1 or separate
                    or (len(names)>1 and _benchmarks(before)==names)):
                for name in names or required:
                    required[name]=max(required[name],remaining[0])
                continue
        for clause in _CLAUSE.split(sentence)[::2]:
            # A common floor can coexist with a stronger named minimum.
            names=_benchmarks(clause)
            if not names and _DISTRIBUTED.search(_REQUIRES.sub(" ",clause)):
                names=required
            for name in names:
                required[name]=max([required[name],*_counts(clause)])
    if even:
        # Without an overall quantity, equal named counts already specify
        # the split. Their sum is the minimum for the assignment.
        if not minimum and not overall and set(required.values())=={total}:
            return required
        per,remainder=divmod(total,len(required))
        if remainder or per<max(required.values()):
            raise TrialRuleError("Specify an equal number of runs for each benchmark and a matching total.")
        return dict.fromkeys(required,per)
    return required


def benchmark_minimums(row,minimum=0):
    terms=_objective(row["title"],row["brief"],row["criterion"])
    return _benchmark_minimums(terms,minimum)


def _matching_fixtures(choice,runs,rule):
    """Bind every trial to the objective, independently of its score or outcome."""
    if choice.get("kind") not in ("research","review"):
        return True
    scope=choice.get("research_scope",{})
    # A worker may retitle a task. Its tests cannot broaden the approved
    # measurement to include another program. A literature review needs no run.
    if not runs and choice.get("kind")=="research":
        return True

    def objective_text(fields):
        research=choice.get("kind")=="research"
        return _objective(*fields,research=research)

    fields=[scope.get("title",""),*(choice.get(k,"") for k in ("brief","verify","criterion"))]
    fields.extend(scope.get("subjects",()))
    approved=objective_text(fields)
    actual={run.get("benchmark") for run in runs}
    # A shared scalar or output comparison cannot compare unrelated units.
    if rule.get("trial_check") in ("target","equal_output") and len({
            (run.get("metric"),run.get("unit")) for run in runs})>1:
        return False
    if (required:=_benchmarks(approved)) and required!=actual:
        return False
    fields=[choice.get("title","")]
    if choice.get("kind")=="review":
        fields.append(choice.get("result",""))
    for test in choice.get("targets",()):
        fields.extend([test.get("subject",""),test["test"]])
    objective=approved+"\n"+objective_text(fields)
    try:
        minimums=_benchmark_minimums(objective,rule.get("minimum_executions",0))
    except TrialRuleError:
        return False
    # A worker can add a stricter test, never discard the approved counts.
    for name,count in scope.get("benchmark_minimums",{}).items():
        minimums[name]=max(minimums.get(name,0),count)
    if minimums and minimums.keys()!=actual:
        return False
    for name,count in minimums.items():
        if len({r["execution_id"] for r in runs if r.get("benchmark")==name})<count:
            return False
    codes=set(_CODE.findall(objective))
    # "per benchmark: A, B" introduces a list, unlike a single "Benchmark: A" label.
    labels=[m.groups() for m in _FIELD.finditer(objective)
            if not (_FIXTURE.match(m[2]) and re.search(r"\b(?:each|per) $",objective[:m.start()]))]
    if rule.get("trial_check")=="target":
        checks=key(_comparisons(objective))
        for bound in _BOUND.finditer(checks):
            if unit:=_BOUND_UNIT.match(checks,bound.end()):
                labels.append(("unit",{"×":"x","case":"cases"}.get(unit[1],unit[1])))
    for run in runs:
        if codes and codes!={run["code_sha256"]}:
            return False
        if run.get("benchmark") in org_compute.MEASUREMENTS:
            if org_compute.MEASUREMENTS[run["benchmark"]]!=(run.get("metric"),run.get("unit")):
                return False
        for field,value in labels:
            if field=="program" and value.strip()==run.get("code_sha256"):
                continue
            if field in ("program","fixture"):
                field="benchmark"
            if key(run.get(field,""))!=value.strip():
                return False
    return True


def _published_counts(text,cited,request):
    """Resolve a reference using the same count rules as a direct instruction."""
    terms=request.string
    totals=_counts(terms)
    if totals:
        # A new local quantity takes precedence. Only an explicit reference
        # to the split can restate its total without replacing the split.
        if not _COUNT_OBJECT.match(terms,request.end()) or not all(map(_aggregate,_REQUIRES.finditer(terms))):
            return ""
    # A shared count and its subjects can occur in separate sentences.
    text=_expand_multipliers(text)
    selected=_benchmarks(terms)
    amounts=_benchmark_minimums(text+"\n"+"\n".join(sorted(cited or selected)))
    if selected:
        amounts={name:n for name,n in amounts.items() if name in selected}
    parts=[f"{n} runs of {name}" for name,n in amounts.items()]
    minimum=sum(amounts.values())
    # A total for the full study cannot be assigned to just one subject.
    if not selected or cited<=selected:
        total=max(_counts(text),default=0)
        if total>minimum:
            parts.append(f"{total} runs total")
            minimum=total
    return ", ".join(parts) if all(n==minimum for n in totals) else ""


def _join_modifier(terms):
    # A leading "for each benchmark," belongs to the action after the
    # comma, both for separating a citation and for assigning counts.
    terms=_COUNT_MODIFIER.sub(lambda m:_SUBJECT_JOIN.sub(" ",m[1])+" ",terms)
    def coordinated(m):
        if re.search(r"\bbut\b",m[2]) or _benchmarks(m[2]) and not m[2].startswith(" of "):
            return m[0]
        return m[1]+re.sub(r"\s*(?:,|\b(?:and|then)\b)\s*"," ",m[2])
    return _ACTIONS.sub(coordinated,terms)


def _measurement_terms(text,sources=()):
    """Separate published observations from the measurements we must make."""
    def supply_noun(m):
        # “Five total, two each” omits the noun. “Five total runs” already has one.
        return m[0] if m[1]=="both" or _REQUIRES.match(m.string,m.start()) else m[0]+"runs "

    def times(clause):
        counts={"once":"one","twice":"two","thrice":"three","second time":"two","third time":"three"}
        # Retain "a second time" so a specified final count remains
        # distinguishable from an instruction to add another round.
        return _TIMES.sub(lambda m:f"{m[0]} {m[1] or counts[m[0]]} runs",clause)

    def count(m):
        if _REPORTED_BEFORE.search(m.string,0,m.start()) or _REPORTED_AFTER.match(m.string,m.end()):
            return " "
        return m[0]

    def directive(part):
        # In a report, an imperative introduces its quantity. Everything
        # after that quantity can describe how the authors ran the test
        # (including “were run on a local compute node”). A binding
        # condition can also follow its subject in the passive voice.
        amount=_REQUIRES.search(part) or _MULTIPLIER.search(part)
        lead=part[:amount.start()] if amount else part
        # Past conditions describe that sample, not an obligation on
        # this assignment. The next clause gets its own decision.
        present=re.split(r"\b(?:was|were|had been)\b",part,maxsplit=1)[0]
        if amount:
            # An infinitive inherits its governing verb. In a description
            # of someone else's work, "needed to run" is one past action.
            # A present passive ("are required to run") still binds.
            # Look for the request in the governing clause. Methods and
            # intentions of the cited authors can themselves name actions.
            speaker=re.search(r"\b(?:you|we)\b",lead)
            if not (re.search(r"\b(?:is|are)\b",lead)
                    or speaker and not re.search(r"\b(?:was|were|had|\w+ed)\b",lead[speaker.end():])):
                lead=lead.partition(" to ")[0]
            # A coordinated past verb takes its own object ("needed one
            # and needed three"). In "two are needed" the quantity is
            # the subject of the obligation, not the object of the verb.
            boundary=amount.start()
            present=(re.sub(r"\b(?:needed|required)\b"," ",present[:boundary])
                     +present[boundary:])
        return (_REQUEST.search(lead) or _LOCAL_ACTION.match(lead.strip()) or _OBLIGATION.search(present)
                or (amount and _BINDING_COUNT.search(present)))

    # A citation can identify the subjects of a later instruction. Store
    # its names separately from any quantities the authors reported.
    cited=set()
    published=[]
    for quote in sources:
        cited.update(_benchmarks(quote))
        published.append(times(_SHORT_COUNT.sub(supply_noun,quote)))

    def reported(part,following=False):
        first=_CLAUSE.split(part,1)[0]
        source=_ATTRIBUTION.search(first)
        continuation=following and _REPORTED_NEXT.match(part)
        attribution=continuation or source or _PUBLISHED.search(part)
        if not attribution:
            return False
        names=_benchmarks(part)
        shared=(source or continuation) and _DISTRIBUTED.search(part)
        if not (names or shared or continuation):
            return False
        # “At least two ... to check the study” is a local lower bound.
        # “The study reports at least two ...” bounds the published count.
        # A reporting verb scopes the following measurements to that
        # source. A separate command later in the sentence was split off
        # below. A command before the attribution still belongs to us.
        prefix=part[:attribution.start()]
        # The following attribution cannot take ownership of a complete
        # benchmark count in the preceding coordinated instruction.
        if source and _FIXTURE.search(prefix) and (_REQUIRES.search(prefix)
                or _MULTIPLIER.search(prefix) or _TIMES.search(prefix)):
            return False
        narration=continuation or (source and _REPORTING.match(first,source.end()))
        if directive(prefix if narration else part) or re.search(r"\b(?:at least|minimum)\b",prefix):
            return False
        cited.update(names)
        part=times(_SHORT_COUNT.sub(supply_noun,part))
        if _REQUIRES.search(part) or _MULTIPLIER.search(part):
            published.append(part)
        return True

    # Process lists before separating names at "and". A direct continuation
    # ("It reports ...") inherits the attribution of the preceding sentence.
    sentences=_SENTENCE.split(text)
    source=False
    for i in range(0,len(sentences),2):
        if sentences[i].strip():
            # Keep a published list intact up to the next directive.
            clauses=_CLAUSE.split(_join_modifier(sentences[i]))
            end=next((j for j in range(2,len(clauses),2) if directive(clauses[j])),len(clauses))
            source=reported("".join(clauses[:end]),source)
            if source:
                sentences[i]=" "+"".join(clauses[end:])
                source=end==len(clauses)
    # Prohibitions can restate the excluded quantity, so remove them before
    # either the direct count or cross-field reproduction check.
    parts=[_NO_REPEAT.split(part,1)[0] for part in _CLAUSE.split("".join(sentences))]
    # "Two each" needs a measurement context. A general request for
    # citations or examples can use the very same shorthand.
    active="".join(parts)
    shorthand=((cited and _REPRODUCE.search(active)) or _benchmarks(active) or _LOCAL.search(active)
               or _LOCAL_ACTION.search(active) or _MEASUREMENTS.search(active) or re.search(r"\bbenchmarks?\b",active))
    for i in range(0,len(parts),2):
        clause=parts[i]
        # Naming a benchmark in a paper does not require a local run.
        if reported(clause):
            parts[i]=" "
            continue
        if shorthand:
            parts[i]=clause=_SHORT_COUNT.sub(supply_noun,clause)
        if _LOCAL_ACTION.search(clause) or _REPRODUCE.search(clause) or _DISTRIBUTED.search(clause):
            parts[i]=times(clause)
    affirmative="".join(parts)
    repeat=False
    for i in range(0,len(parts),2):
        clause=parts[i]
        if _REPRODUCE.search(clause):
            repeat=True
        else:
            parts[i]=_REQUIRES.sub(count,clause)
            # A description of a published result is not a local request.
            # Do not discard a surviving imperative count just because its
            # purpose mentions the paper or uses a public data set.
            if (_PUBLISHED.search(clause) and not _LOCAL_ACTION.search(clause)
                    and not _APPLY_COUNTS.search(clause)
                    and not re.search(r"\b(?:perform|conduct|execute|fresh|local|studio)\b",clause)
                    and not _REQUIRES.search(parts[i])):
                parts[i]=" "
    terms="".join(parts)
    # The count and the request can be in different approved fields.
    if repeat and not _REQUIRES.search(terms):
        terms=affirmative
    terms=_expand_multipliers(terms)
    if published and (request:=_LOCAL_COUNTS.search(terms) or re.search(rf"\b{_REPEAT}\b",terms)):
        # Bind the amounts to this request, not an additional round.
        if amounts:=_published_counts("\n".join(published),cited,request):
            stop=_SENTENCE.search(terms,request.end())
            end=stop.start() if stop else len(terms)
            terms=terms[:end]+", "+amounts+terms[end:]
    # Explicitly selected benchmarks take priority. With a local instruction
    # but no fresh names, use the subjects from the approved source material.
    if cited and not _benchmarks(terms) and (_local_research(terms) or _REPRODUCE.search(terms)):
        terms+="\n"+"\n".join(sorted(cited))
    return terms


def _expand_multipliers(terms):
    """Read a copied breakdown only when its quantities bind the assignment."""
    amounts={}
    def expand(match):
        name,factor=match.groups()
        if not factor or factor=="both":
            raise TrialRuleError("Give one whole run count for each benchmark.")
        count=_NUMBERS.get(factor) or int(factor)
        if not 1<=count<=8 or amounts.setdefault(name,count)!=count:
            raise TrialRuleError("Give one consistent count of one to eight runs for each benchmark.")
        # Each row binds one subject, even when wrapping folded its newline.
        # Keep the name attached to the count, even before a trailing
        # distribution instruction such as “split evenly”.
        return f"{count} runs of {name},"
    return _MULTIPLIER.sub(expand,terms)


def _local_research(terms):
    """Only local actions have to be backed by compute receipts."""
    return bool(_LOCAL.search(terms) or _LOCAL_ACTION.search(terms)
                or (_REQUIRES.search(terms) and (_NOUN.search(terms) or re.search(r"\bruns?\b",terms)
                                                  or _REQUEST.search(terms) or _REPRODUCE.search(terms)
                                                  or _OBLIGATION.search(terms) or _BINDING_COUNT.search(terms)))
                or any(_REQUEST.search(part) and _MEASUREMENTS.search(part) for part in _CLAUSE.split(terms)))


def _comparisons(terms):
    # Treat a direct yes/no question like "report whether". Ignore only its
    # comparison, keeping the run count and any separate requirements.
    terms=re.sub(r"[—–•]","\n",terms)
    terms=_CONDITION.sub("\n",terms)
    parts=_SENTENCE.split(_OPTIONAL_EQUAL.sub(" ",terms))
    for i in range(0,len(parts)-1,2):
        if parts[i+1]=="?" and _QUESTION.match(parts[i]) and not _OBLIGATION.search(parts[i]):
            parts[i]=" "
    def required(clause):
        observation=_OBSERVATION.search(clause)
        if observation and not _OBLIGATION.search(clause,observation.end()):
            return clause[:observation.start()]
        return clause
    return " ".join(required(clause) for clause in _CLAUSE.split("".join(parts)))


def _check_bounds(comparisons,mandatory,approved):
    # Remove repetition counts before checking numeric limits. One structured
    # rule cannot prove an independent threshold AND exact agreement.
    for clause in _CLAUSE.split(_REQUIRES.sub(" ",comparisons))[::2]:
        for match in _BOUND.finditer(clause):
            # A seed or a citation count does not constrain the measured value.
            prefix=clause[:match.start()].strip()
            if prefix and not _VALUE.search(prefix):
                continue
            if mandatory:
                raise TrialRuleError("Choose one compute check. Split independent comparisons into separate assignments.")
            try:
                target=Decimal(match[2])
            except InvalidOperation:
                raise TrialRuleError("Choose a finite numeric target.") from None
            if (not approved or approved["trial_check"]!="target" or approved["comparator"]!=_BOUND_OP[match[1]]
                    or Decimal(str(approved["target"]))!=target):
                raise TrialRuleError("Select Numeric target and match the comparator and target in the assignment.")
        span=_RANGE.search(clause)
        if span and re.search(r"\d",clause[span.end():]):
            prefix=clause[:span.start()].strip()
            if not prefix or _VALUE.search(prefix) or _OBLIGATION.search(prefix) or _MEASURED_TERM.search(prefix):
                raise TrialRuleError("Split a range into two assignments with one bound each.")
        if _UNPARSED_BOUND.search(clause) and re.search(r"(?<![\w-])\d",_BOUND.sub(" ",clause)):
            raise TrialRuleError("State one explicit comparison, such as ‘Each value must be above 0.5.’")


def _unclear(terms,comparisons,mandatory):
    # Agreement with a tolerance is not necessarily exact equality.
    if re.search(r"\b(?:tolerance|within \d+)\b",comparisons):
        return True
    comparisons=re.sub(r"\bsame (?:inputs?|settings?|dataset|data set|machine|hardware|seed|code)\b"," ",comparisons)
    return not mandatory and (not _REQUIRES.search(terms) or _UNCLEAR_TEST.search(_REQUIRES.sub(" ",comparisons)))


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
            raise TrialRuleError("Keep the approved measurement test.")
        rule=approved["trial_check"]
    if rule=="target":
        if not approved or any(k in choice and (type(choice[k]) is bool or choice[k]!=approved[k])
                               for k in ("target","comparator")):
            raise TrialRuleError("Use the comparator and numeric target approved by the owner.")
    elif "target" in choice or "comparator" in choice:
        raise TrialRuleError("Choose a numeric target before supplying a comparator.")
    research=choice.get("kind")=="research"
    fields=(choice.get("brief",""),choice.get("verify",choice.get("criterion","")))
    terms=_objective(*fields,research=research)
    comparisons=checks=_comparisons(terms)
    title=choice.get("title","")
    owner=(choice.get("research_scope") or {}).get("title",title)
    if research and (title or owner):
        # Resolve references in the approved text. A worker's own heading
        # can add checks, but cannot reinterpret the owner's instructions.
        def instruction(title,text):
            return (_REQUIRES.search(text) or _UNCLEAR_SHARE.search(text)
                    or re.search(r"\b(?:run|execute|reproduce|replicate|repeat)\b",title))
        combined=_objective(owner,*fields)
        checks=_comparisons(combined)
        if instruction(key(owner),combined):
            terms=combined
        if title and title!=owner:
            extra=_objective(title)
            checks+="\n"+_comparisons(extra)
            if instruction(key(title),extra):
                terms+="\n"+extra
    # Fold wrapped phrases only after separating questions from requirements.
    # Keep the per-line check too. A bare bound may start on its own line.
    folded=key(checks)
    mandatory={"miss_target" if action=="miss" else "meet_target" for action in _TARGET.findall(folded)}
    # Ignore only the disclaimed comparison. Counts, approved selections
    # and a positive requirement elsewhere in either field still apply.
    if _EQUAL.search(_BOUND.sub(" ",folded)):
        mandatory.add("equal_output")
    if research and _benchmarks(terms) and _UNCLEAR_SHARE.search(terms):
        raise TrialRuleError("Specify the minimum number of runs for each benchmark.")
    local_measurement=research and _local_research(terms)
    if local_measurement or linked or minimum or rule or (research and mandatory):
        _check_bounds(checks,mandatory,approved)
        if "\n" in checks:
            _check_bounds(folded,mandatory,approved)
    if local_measurement and not approved and _unclear(terms,comparisons,mandatory):
        raise TrialRuleError("Choose Compute evidence and the minimum distinct runs. "
                             "Select Observe results only if differing results are acceptable.")
    text=key(" ".join(["" if research else choice.get("title",""),terms,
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
            if not (local_measurement and _REQUIRES.search(terms)):
                return {}
        elif not (local_measurement or local or _NOUN.search(text)
                  or (mandatory and re.search(r"\b(?:required?|must|shall|need to|have to|two|both|2)\b",terms))):
            return {}
    if mandatory:
        if len(mandatory)>1 or (rule and rule not in mandatory):
            raise TrialRuleError("Keep the measurement required by the brief and success criterion.")
        rule=mandatory.pop()
    fixtures=_benchmark_minimums(terms,minimum)
    if len(fixtures)>1:
        # A repeat request can introduce the assignment. An extra round
        # without a final per-benchmark count is not a restated minimum.
        extra=re.search(r"\bruns? (?:more|again)\b|\b(?:further|extra|additional|another|more) "
                        r"(?:runs?|trials?|executions?|times?)\b",terms)
        for repeat in re.finditer(r"\b(?:repeat|re-?run|again)\b",terms):
            preceding=terms[:repeat.start()]
            request=_SENTENCE.split(terms[repeat.end():],1)[0]
            earlier=_benchmarks(preceding)
            named=_benchmarks(request)
            if earlier and _REQUIRES.search(preceding) and (not named or earlier & named):
                if not re.search(r"\b(?:second|third) time\b",request):
                    extra=True
            elif not _REQUIRES.search(request) and min(fixtures.values())<2:
                extra=True
        if extra:
            raise TrialRuleError("Specify the minimum number of runs for each benchmark.")
    if rule in ("target","equal_output") and len({org_compute.MEASUREMENTS[name] for name in fixtures})>1:
        raise TrialRuleError("Use separate assignments for measurements with different units.")
    # Different benchmarks require different executions. A higher overall
    # minimum still applies, even when both individual counts are met.
    minimum=max(minimum,sum(fixtures.values()),2 if rule=="equal_output" else 1,*_counts(text))
    if minimum>8:
        raise TrialRuleError(f"This assignment needs at least {minimum} distinct runs. Split it into assignments of up to 8 runs each.")
    if selected and selected<minimum and not prior:
        raise RunMinimumError(f"Choose at least {minimum} distinct runs to meet this assignment.")
    result=dict(minimum_executions=minimum,trial_check=rule or "observe")
    if rule=="target":
        result.update(comparator=approved["comparator"],target=approved["target"])
    return result


def prepare(db,context,choice):
    offered=recent(context)
    approved=None
    objective=choice
    # A retry may outlive the recent-runs carousel. Only its own manager's
    # still-current, exact mandate can restore those already-bound facts.
    if choice.get("followup"):
        for item in context.get("quality_followup",()):
            if item["task_id"]==choice["followup"]:
                offered.update({run["request_id"]:run for run in item.get("compute_trials",())})
                objective=item
                if item.get("trial_check"):
                    approved=item
    elif choice.get("kind")=="research":
        scope=context.get("research_assignment",{})
        if scope.get("trial_rule_error"):
            raise TrialRuleError("Ask the owner to clarify the compute evidence before launch.")
        approved=scope.get("trial_rule")
        objective=dict(choice,research_scope=scope)
    requests=choice.get("evidence_jobs",[])
    if (not isinstance(requests,list) or len(requests)>8 or any(type(i) is not int or i not in offered for i in requests)
            or (pins:=_resolve(db,requests,offered)) is None):
        raise store.Conflict("Choose distinct, completed compute trials that are still available.")
    selected=dict(choice,research_scope=objective.get("research_scope",{}))
    rule=_rule(selected,bool(pins),approved)
    if len(pins)<rule.get("minimum_executions",0):
        raise store.Conflict("Link enough distinct, completed executions to satisfy the test.")
    runs=[org_compute.evidence(db,execution) for _,execution,_,_ in pins]
    if rule.get("trial_check")=="target" and any(_number(run) is None for run in runs):
        raise TrialRuleError("A numeric target requires one numeric result or benchmark value for each run.")
    if rule.get("trial_check") in ("meet_target","miss_target") and any(
            run.get("outcome") not in ("positive","negative") for run in runs):
        raise TrialRuleError("Link benchmark results that have a declared target.")
    if (not _matching_fixtures(objective,runs,rule)
            or (choice.get("followup") and not _matching_fixtures(selected,runs,rule))):
        raise store.Conflict("Link enough distinct runs for each requested benchmark, program, metric and unit.")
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


def _number(run):
    # A benchmark measures a public metric. An ordinary run records even
    # a single scalar as a one-element vector. Never pick a vector component.
    value=run.get("value")
    if value is None and not run.get("benchmark"):
        try:
            values=json.loads(run["output"],parse_float=Decimal)
        except (ValueError,TypeError,KeyError):
            return
        if isinstance(values,list) and len(values)==1:
            value=values[0]
    if type(value) in (int,float,Decimal):
        number=Decimal(str(value))
        if number.is_finite():
            return number


def _measured(rule,runs):
    if len({r["execution_id"] for r in runs})<rule.get("minimum_executions",0):
        return False
    check=rule.get("trial_check")
    if check=="equal_output" and len({r["output"] for r in runs})!=1:
        return False
    if check=="target":
        compare=_COMPARATORS[rule["comparator"]]
        target=Decimal(str(rule["target"]))
        return all((value:=_number(run)) is not None and compare(value,target) for run in runs)
    if check in ("meet_target","miss_target"):
        required="positive" if check=="meet_target" else "negative"
        if any(r.get("outcome")!=required for r in runs):
            return False
    return True


def satisfied(item):
    if (item.get("unbound_evidence") or item.get("superseded")
            or item.get("research_scope",{}).get("trial_rule_error")):
        return False
    # Revalidate legacy jobs, and reject explicit IDs invented by a mistaken
    # reviewer or executor. A request alias is never a second execution.
    runs=item.get("compute_trials",())
    actual={r["execution_id"] for r in runs}
    try:
        rule=_rule(item,bool(runs),item.get("research_scope",{}).get("trial_rule"))
        if not _measured(rule,runs) or not _matching_fixtures(item,runs,rule):
            return False
    except ValueError:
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


def _trial_indexed(db):
    # Earlier workspaces checked only the total. Revalidate the objective
    # and its execution counts even before the first write.
    return db.execute("""SELECT count(*) FROM sqlite_master WHERE type='trigger'
        AND name IN ('org_freeze_trial_rule_v5','org_freeze_research_trial_v1',
                     'org_freeze_research_objective','org_freeze_trial_objective')""").fetchone()[0]==4


def legacy_trial_holds(db,job=None):
    """Apply the new proof gate on old read-only snapshots before the first upgrade."""
    if _trial_indexed(db) or not installed(db):
        return []
    from . import org_research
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
            if not isinstance(saved,dict) or saved.keys()-{"trial_check","minimum_executions","target","comparator"}:
                raise ValueError("Unknown trial rule.")
            scope=org_research.binding(db,ident) if row["kind"]=="research" else {}
            if scope is None or scope.get("trial_rule_error"):
                raise ValueError("Missing or ambiguous research approval.")
            # Before dispatch, reject an incompatible selection. For an existing
            # award, the actual evidence may still prove the stronger criterion.
            objective=dict(row,targets=json.loads(row["targets"]),research_scope=scope,**saved)
            rule=_rule(objective,row["measured"],scope.get("trial_rule"),prior=not queued)
            if not rule:
                continue
            runs=trials(db,ident)
            if (current(db,ident) and len(runs)>=rule["minimum_executions"]
                    and _matching_fixtures(objective,runs,rule) and (queued or _measured(rule,runs))):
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
        db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v5")
        _index_claims(db)
    if _trial_indexed(db):
        return
    from . import org_research
    org_research.install(db)
    # Replay the complete assignment once, including count-only requests
    # and the original terms of a manager-authorized retry.
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule")
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v2")
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v3")
    db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_rule_v4")
    if "trial_rule" not in {col[1] for col in db.execute("PRAGMA table_info(org_task_provenance)")}:
        db.execute("ALTER TABLE org_task_provenance ADD COLUMN trial_rule TEXT NOT NULL DEFAULT '{}'")
    # Retain the original plan, vote and charge. Held keys are excluded from
    # Work, promotion evidence and the verified cost denominator together.
    hold="""INSERT INTO org_review_keys(job,digest,held) VALUES({},'',1)
            ON CONFLICT(job) DO UPDATE SET held=1"""
    db.executemany(hold.format("?"),((job,) for job in legacy_trial_holds(db)))
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_freeze_trial_rule_v5 AFTER UPDATE OF trial_rule ON org_task_provenance
        WHEN NEW.trial_rule IS NOT OLD.trial_rule BEGIN {hold.format("NEW.job")}; END""")
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_freeze_trial_objective
        AFTER UPDATE OF title,brief,verify ON org_sessions
        WHEN OLD.kind='research' AND (NEW.title IS NOT OLD.title OR NEW.brief IS NOT OLD.brief OR NEW.verify IS NOT OLD.verify)
          AND EXISTS(SELECT 1 FROM org_task_provenance WHERE job=NEW.id)
        BEGIN {hold.format("NEW.id")}; END""")
    for name,columns in (("trial_v1","trial_rule,trial_approved"),("objective","title,brief,criterion,subjects")):
        changed=" OR ".join(f"NEW.{col} IS NOT OLD.{col}" for col in columns.split(","))
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_freeze_research_{name}
            AFTER UPDATE OF {columns} ON org_research_versions WHEN {changed} BEGIN
              INSERT INTO org_review_keys(job,digest,held)
                SELECT job,'',1 FROM org_research_tasks WHERE scope=OLD.scope AND revision=OLD.revision
                ON CONFLICT(job) DO UPDATE SET held=1;
            END""")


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
