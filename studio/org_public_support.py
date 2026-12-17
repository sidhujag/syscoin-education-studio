"""Local support briefs for public questions. No user text, handles or send path."""
import re
import unicodedata

from . import org_cases as cases, org_store as store, org_support_references as references


# Small public facts from the bundled network-status, auxpow-core, zksys and
# data-availability readings. These are optional summaries alongside the local library.
_DOCS = references.DOCS
_CARDS = {
    "networks": (r"\b(?:networks?|chain\s*ids?|testnet|mainnet|tanenbaum|(?:qué|cuál|la|esta|una) red|redes|id de cadena)\b",
        "Which network or chain ID applies?", "intro/status",
        "NEVM mainnet uses chain ID 57. Tanenbaum NEVM testnet uses 5700. zkSYS Genesis testnet uses 57057. "
        "Check the network name before comparing IDs."),
    "mining": (r"\b(?:auxpow|merge[ -]?min(?:e|ed|ing)|merged mining|minería (?:fusionada|combinada))\b",
        "How does Syscoin merge mining work?", "architecture/core",
        "A miner commits to a Syscoin block in a Bitcoin mining job. Syscoin tests the parent header hash "
        "against its own target. A Bitcoin block reward requires separate Bitcoin acceptance."),
    "finality": (r"\b(?:chainlocks?|finality|finalidad)\b",
        "How is a Core block finalized?", "architecture/core",
        "Sentry Nodes sign ChainLocks that finalize Syscoin Core history. Confirm which Core block a ChainLock covers."),
    "layers": (r"\bnevm\b", "What is NEVM?", "architecture/core",
        "NEVM executes Ethereum-compatible contracts and follows the block order established by Syscoin Core. "
        "Each layer has its own transaction records and RPC interface."),
    "settlement": (r"\b(?:zksys|edgechains?)\b", "What does a zkSYS receipt establish?", "architecture/zksys",
        "An Edgechain receipt shows execution. Checking direct settlement requires the deployment's NEVM "
        "settlement contract and verifier configuration. Availability depends on the deployment."),
    "data": (r"\b(?:poda|data availability|blob[s]?|disponibilidad de datos)\b",
        "What does a data digest establish?", "architecture/data-availability",
        "Recompute the registered hash of the exact blob bytes with the specified algorithm, Keccak-256 or "
        "BLAKE2s-256. A match shows integrity. Retrieval still needs an available copy.")
}

_STOP = re.compile(
    r"\b(?:unsubscribe|opt[ -]?out|stop|baja|deja de|"
    r"(?:do not|don['’]?t|never|no need to) (?:contact|answer|reply|respond|message|"
    r"send (?:me )?(?:an? |any )?(?:reply|response|answer|message))|"
    r"no (?:more |further )?(?:repl(?:y|ies)|responses?|answers?|messages?)|"
    r"no (?:(?:quiero|queremos|deseo|deseamos) que )?(?:me |nos )?"
    r"(?:respond(?:a[ns]?|[aá]is)|(?:contest|contact)[eé](?:[ns]|is)?|escrib(?:a[ns]?|[aá]is))|"
    r"sin respuestas?|no (?:m[aá]s|(?:quiero|queremos|deseo|deseamos)"
    r"(?: recibir| seguir recibiendo)?(?: m[aá]s)?) "
    r"(?:(?:una|ninguna|sus|tus) )?(?:respuestas?|contestaci[oó]n(?:es)?|mensajes?))\b"
    # An infinitive can also describe a node failing to respond. Match a request.
    r"|(?:^|[.!?:;,¡¿(\[{«“\"‘'…—–]\s*|\b(?:por )?favor(?: de)? )no (?:volver a )?"
    r"(?:responder|contestar|contactar|escribir)(?:me|nos)?\b",re.I)
_PERSONAL = re.compile(r"@|://|\b(?:www\.|[ur]/|[\w.-]+\.[a-z]{2,}\b|0x[0-9a-f]{6,}|[a-z0-9]{24,}|"
                       r"seed|private|recovery|passphrase|password|address|refund|lost|missing|stolen|"
                       r"dm|contact|email|phone|funds|saldo|clave|dirección|dinero|semilla|contraseña|"
                       r"recuper\w*|mnem[oó]nic\w*)\b",re.I)
_PHONE = re.compile(r"(?:\d[\s().+-]*){7}")
# A name can include a hyphen (Keccak-256). Keep a quantity's sign,
# leading decimal separator and exponent together with its digits.
_VALUE = re.compile(r"(?:(?:[+±∓−]|(?<!\w)[‐‑‒–—―-])\s*)?[.,]?\d+(?:[.,]\d+)*(?:[eE][+−-]?\d+)?")
_GROUPED = re.compile(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?")


def _numbers(value,language="en"):
    """Compare exact digits. A single comma in a Spanish answer can be decimal."""
    result=set()
    for n in _VALUE.findall(unicodedata.normalize("NFKC",value)):
        if _GROUPED.fullmatch(n) and (language=="en" or n.count(",")>1 or "." in n):
            n=n.replace(",","")
        elif n.count(",")==1 and "." not in n:
            n=n.replace(",",".")
        result.add(n)
    return result


def _sensitive(text,allowed=()):
    if _PERSONAL.search(text) or references.sensitive(text):
        return True
    # Only a complete quantity already in the chosen reference can look like
    # a long phone number. Do not exempt split numbers or incoming text.
    screened=re.sub(r"(?<![\w+])\d{7,}(?!\w)",lambda m:"#" if m[0] in allowed else m[0],text)
    return bool(_PHONE.search(screened))


def _private_spans(context,other):
    from . import org_review_links
    if isinstance(other,str):
        yield other
    for _,item in org_review_links._visible(context):
        yield from org_review_links._spans(item)
    for note in context.get("memory",()):
        yield from org_review_links._spans(note)


def _copies_private(context,other,text,reference):
    """Reject literal private clauses, including those embedded in a longer answer."""
    def words(value):
        return re.findall(r"\w+",unicodedata.normalize("NFKC",value).casefold())
    def spans(tokens):
        for i in range(len(tokens)-width+1):
            yield tuple(tokens[i:i+width])
    draft=words(text)
    trusted=words(reference["facts"])
    width=min(4,len(draft))
    if width<2:
        return False
    suspect=set(spans(draft))-set(spans(trusted))
    for private in _private_spans(context,other):
        for clause in re.split(r"[.!?;:\n]+",private):
            tokens=words(clause)
            if len(tokens)>=width:
                if not suspect.isdisjoint(spans(tokens)):
                    return True
            elif len(tokens)>=2 and len(clause.strip())>=12:
                # A short, complete private fact can be shorter than the window.
                phrase=" "+" ".join(tokens)+" "
                if phrase in " "+" ".join(draft)+" " and phrase not in " "+" ".join(trusted)+" ":
                    return True
    return False


REOPEN = """CREATE TRIGGER IF NOT EXISTS org_public_reopen
        AFTER UPDATE OF status,reply_url ON org_case_threads WHEN OLD.status='answered' AND
        (NEW.status!='answered' OR OLD.reply_url!=NEW.reply_url) BEGIN
        UPDATE org_public_questions SET confirmed=NULL,evidence='' WHERE source=OLD.thread;
        END"""


def install(db):
    if installed(db):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_public_briefs(
        case_id INTEGER PRIMARY KEY REFERENCES org_public_questions(case_id), connection INTEGER NOT NULL,
        permission INTEGER NOT NULL, revision INTEGER NOT NULL, subject TEXT NOT NULL, language TEXT NOT NULL,
        held INTEGER NOT NULL DEFAULT 0, draft_revision INTEGER, reply_key TEXT)""")
    db.execute(REOPEN)
    # Preserve pre-upgrade acknowledgements before the first correction clears
    # their display. Older X URLs may contain a public handle.
    for row in db.execute("""SELECT case_id,source,evidence,confirmed FROM org_public_questions
            WHERE confirmed IS NOT NULL AND evidence!=''"""):
        key,_,url=cases._public(row["evidence"])
        if key.startswith("x:"):
            url="https://x.com/i/web/status/"+key[2:]
            db.execute("UPDATE org_public_questions SET evidence=? WHERE case_id=?",(url,row["case_id"]))
        db.execute("INSERT OR IGNORE INTO org_case_sources VALUES(?,?,?,'reply',?)",
                   (key,row["source"],url,row["confirmed"]))


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_public_briefs'").fetchone() is not None


def library():
    return references.Library(_CARDS)


def classify(body,handle,readings=None):
    """None means opted out. An empty language marks private or incomplete text."""
    body=unicodedata.normalize("NFKC",body).casefold().replace("’","'")
    body=re.sub("^@"+re.escape(handle.lower())+r"\b","",body).strip()
    if _STOP.search(" ".join(body.split())):
        return None
    if _sensitive(body) or body.endswith(("…","...")):
        return "", ""
    language="es" if re.search(r"¿|\b(?:qué|cómo|cuál|dónde|puedo|cadena|minería|redes?)\b",body) else "en"
    matches={name for name,card in _CARDS.items() if re.search(card[0],body)}
    if "networks" in matches:
        matches.discard("layers")
        matches.discard("settlement")
    if len(matches)>1 and re.search(r"\b(?:or|o)\b",body):
        return "",language
    subject=matches.pop() if len(matches)==1 else ""
    if readings is not None:
        subject=readings.select(body,subject)
    return subject,language


def bind_reply(db,now,thread,source,url):
    """Only an edit of the same public reply can be verified again after a correction."""
    if not installed(db):
        return False
    row=db.execute("""SELECT q.case_id,q.provider,a.handle,b.held,
        COALESCE(b.reply_key,(SELECT source FROM org_case_sources WHERE thread=q.source AND kind='reply'
         ORDER BY rowid LIMIT 1)) AS original
        FROM org_public_questions q LEFT JOIN org_public_briefs b USING(case_id)
        LEFT JOIN org_public_accounts a ON a.provider=q.provider AND a.account_id=q.account_id
        WHERE q.source=?""",(thread,)).fetchone()
    if not row:
        return False
    if row["held"] or not row["handle"]:
        raise store.Conflict("Check the original discussion and project account first.")
    if row["provider"]=="x" and "/i/web/status/" not in url and url.split("/")[3]!=row["handle"].lower():
        raise ValueError("Check the project's own reply in the original discussion.")
    if row["original"] and source!=row["original"]:
        raise store.Conflict("Correct the original reply in place. Do not send a second reply.")
    # An observed mismatch still consumes the one native ID. The thread remains
    # uncertain until its text matches. A different URL must never invite a repost.
    if not row["original"] and not db.execute(
            "INSERT OR IGNORE INTO org_case_sources VALUES(?,?,?,'reply',?)",
            (source,thread,url,now)).rowcount:
        raise store.Conflict("This reply already belongs to a public discussion.")
    db.execute("""INSERT INTO org_public_briefs(case_id,connection,permission,revision,subject,language,reply_key)
        VALUES(?,0,0,0,'','',?) ON CONFLICT(case_id) DO UPDATE SET reply_key=excluded.reply_key""",
        (row["case_id"],source))
    return True


def _brief(db,now,actor,key,readings):
    from . import org_public as public
    row=db.execute("""SELECT b.*,q.provider,c.revision AS version FROM org_public_briefs b
        JOIN org_public_questions q USING(case_id) JOIN org_cases c ON c.id=q.case_id
        JOIN org_public_accounts a ON a.provider=q.provider AND a.account_id=q.account_id
        JOIN org_case_threads t ON t.thread=q.source AND t.case_id=q.case_id
        WHERE b.case_id=? AND b.held=0 AND c.lead_id=? AND c.status='unanswered' AND c.draft=''
        AND c.decision='' AND t.status='unanswered' AND a.state='ready' AND b.connection=a.revision
        AND (SELECT count(*) FROM org_case_sources s WHERE s.thread=t.thread)=1
        AND (SELECT count(*) FROM org_case_threads WHERE case_id=q.case_id)=1""",(key,actor)).fetchone()
    if not row or not row["subject"] or row["language"] not in ("en","es") or not store.settings(db)["enabled"]:
        return
    grant=public._permission(db,now,public.account(db,row["provider"]),"social_read")
    if not grant or (grant["id"],grant["revision"])!=(row["permission"],row["revision"]):
        return
    if not (selection:=readings.resolve(row["subject"])):
        return
    intent,concepts,options=selection
    return dict(case_id=key,revision=row["version"],provider=row["provider"],language=row["language"],
                intent=intent,concepts=concepts,source=options[0]["source"],references=options)


def offer(db,who,context,schema,now):
    if who["sector"]!="community" or not context.get("daily_cases") or not installed(db):
        return ""
    briefs=[]
    readings=library()
    for case in context["daily_cases"]:
        if case["lead_id"]==who["id"] and (brief:=_brief(db,now,who["id"],case["id"],readings)):
            briefs.append(brief)
    if not briefs:
        return ""
    context["support_questions"]=briefs
    props={"case_id":{"type":"integer"},"revision":{"type":"integer"},"answer":{"type":"string"}}
    selected={"reference_id":{"type":"integer"},**props}
    schema["properties"]["support_answer"]={"anyOf":[{"type":"null"},
        {"type":"object","properties":selected,"required":list(selected),"additionalProperties":False},
        {"type":"object","properties":props,"required":list(props),"additionalProperties":False}]}
    schema["properties"].setdefault("other_answer",{"type":"string"})
    return """
Optional support_answer. Choose one support_questions case_id and revision. The intent and matching
passages are estimates, not the original question. Set reference_id to the passage you chose for that
case, or return null if the evidence or question is unclear. Write a short explanation or
next check in your own words in the indicated language using only that reference. Respect its status.
Do not quote private messages, personal notes or other_answer. Avoid personal details or testimonials,
mentions, links, promotions, transactions and release claims.
Studio adds the source. A human must review the original discussion
and post manually. Never use public_post for a reply. Never claim delivery or resolution.
Put any independent answer to a separate private question in other_answer."""


def apply(db,who,context,choice,now,*,other_answer=None):
    from . import org_public as public
    key=store.integer(choice["case_id"],1,cases.MAX_ID,"question")
    rev=store.integer(choice["revision"],1,cases.MAX_ID,"revision")
    live=public._actor(db,who["id"])
    if not live or live["sector"]!="community" or not installed(db):
        raise ValueError("Only the assigned Community lead can draft this answer.")
    brief=_brief(db,now,who["id"],key,library())
    if not brief or rev!=brief["revision"] or brief not in context.get("support_questions",()):
        raise ValueError("The question, assignment or account changed. Review the current case.")
    index=store.integer(choice.get("reference_id",1),1,len(brief["references"]),"offered reference")
    reference=brief["references"][index-1]
    text=public._copy("guide",choice["answer"])
    allowed=_numbers(reference["facts"])
    if (len(text)<20 or _sensitive(text,allowed) or _STOP.search(text)
            or re.search(r"\b(?:my|mis?|míos?|mías?|I (?:own|use|bought)|yo (?:uso|compré))\b",text,re.I)):
        raise ValueError("Give a useful public explanation without personal information.")
    used=_numbers(text,brief["language"])
    if used-allowed:
        raise ValueError("Use only the numbers in the supporting facts.")
    if _copies_private(context,other_answer,text,reference):
        raise ValueError("Keep private conversation and notes out of public drafts.")
    if ("reference_id" not in choice and len(brief["references"])>1 and not used
            and not references.can_default(text,reference)):
        raise ValueError("Choose a reference explicitly for this wording.")
    draft=text+" "+reference["source"]
    public._fit(brief["provider"],draft)
    change=cases.act(db,now,dict(action="case_update",operation="draft",case_id=key,revision=rev,
        draft=draft,evidence=reference["source"],request_id="public-support:"+str(key)+":"+str(rev)),assigned_by=who["id"])
    db.execute("UPDATE org_public_briefs SET draft_revision=? WHERE case_id=?",(change["revision"],key))
    return f"Case #{key} has a local support draft for the custodian to review. Nothing was sent."
