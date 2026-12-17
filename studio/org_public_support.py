"""Local support briefs for public questions. No user text, handles or send path."""
import re
import unicodedata

from . import org_cases as cases, org_store as store


# Small public facts from the bundled network-status, auxpow-core, zksys and
# data-availability readings. A classifier can select a card, never supply its text.
_DOCS = "https://docs.syscoin.org/docs/"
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

_STOP = re.compile(r"\b(?:unsubscribe|opt[ -]?out|stop|(?:do not|don't|never) (?:contact|answer|reply|respond|message)"
                   r"|no (?:reply|responses?|respondas|contesten|me contactes)|baja|deja de)\b",re.I)
_PERSONAL = re.compile(r"@|://|\b(?:www\.|[ur]/|[\w.-]+\.[a-z]{2,}\b|0x[0-9a-f]{6,}|[a-z0-9]{24,}|"
                       r"seed|private|recovery|passphrase|password|address|refund|lost|missing|stolen|"
                       r"dm|contact|email|phone|funds|saldo|clave|dirección|dinero|semilla|contraseña)\b"
                       r"|(?:\d[\s().+-]*){7}",re.I)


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


def classify(body,handle):
    body=unicodedata.normalize("NFKC",body).casefold().replace("’","'")
    if _STOP.search(body):
        return None
    body=re.sub("^@"+re.escape(handle.lower())+r"\b","",body).strip()
    if _PERSONAL.search(body) or body.endswith(("…","...")):
        return "", ""
    matches={name for name,card in _CARDS.items() if re.search(card[0],body)}
    if "networks" in matches:
        matches.discard("layers")
        matches.discard("settlement")
    if len(matches)!=1:
        return "", ""
    return matches.pop(), "es" if re.search(r"¿|\b(?:qué|cómo|cuál|dónde|puedo|cadena|minería|redes?)\b",body) else "en"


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


def _brief(db,now,actor,key):
    from . import org_public as public
    row=db.execute("""SELECT b.*,q.provider,c.revision AS version FROM org_public_briefs b
        JOIN org_public_questions q USING(case_id) JOIN org_cases c ON c.id=q.case_id
        JOIN org_public_accounts a ON a.provider=q.provider AND a.account_id=q.account_id
        JOIN org_case_threads t ON t.thread=q.source AND t.case_id=q.case_id
        WHERE b.case_id=? AND b.held=0 AND c.lead_id=? AND c.status='unanswered' AND c.draft=''
        AND c.decision='' AND t.status='unanswered' AND a.state='ready' AND b.connection=a.revision
        AND (SELECT count(*) FROM org_case_sources s WHERE s.thread=t.thread)=1
        AND (SELECT count(*) FROM org_case_threads WHERE case_id=q.case_id)=1""",(key,actor)).fetchone()
    if not row or row["subject"] not in _CARDS or not store.settings(db)["enabled"]:
        return
    grant=public.grant(db,now,public.account(db,row["provider"]),"social_read")
    if not grant or (grant["id"],grant["revision"])!=(row["permission"],row["revision"]):
        return
    _,topic,path,facts=_CARDS[row["subject"]]
    return dict(case_id=key,revision=row["version"],provider=row["provider"],subject=row["subject"],topic=topic,
                language=row["language"],source=_DOCS+path,facts=facts)


def offer(db,who,context,schema,now):
    if who["sector"]!="community" or not context.get("daily_cases") or not installed(db):
        return ""
    briefs=[]
    for case in context["daily_cases"]:
        if case["lead_id"]==who["id"] and (brief:=_brief(db,now,who["id"],case["id"])):
            briefs.append(brief)
    if not briefs:
        return ""
    context["support_questions"]=briefs
    props={"case_id":{"type":"integer"},"revision":{"type":"integer"},"answer":{"type":"string"}}
    schema["properties"]["support_answer"]={"anyOf":[{"type":"null"},
        {"type":"object","properties":props,"required":list(props),"additionalProperties":False}]}
    schema["properties"].setdefault("other_answer",{"type":"string"})
    return """
Optional support_answer. Use null to skip. For one support_questions case_id and revision, draft a
short answer in the indicated language based only on the supplied facts. Give a specific explanation
or next check. The topic is approximate. Avoid personal details, mentions, links, promotions,
transactions and release claims. Studio adds the source. A human must review the original discussion
and post manually. Never use public_post for a reply. Never claim delivery or resolution.
Put any independent answer to a separate private question in other_answer."""


def apply(db,who,context,choice,now):
    from . import org_public as public
    key=store.integer(choice["case_id"],1,cases.MAX_ID,"question")
    rev=store.integer(choice["revision"],1,cases.MAX_ID,"revision")
    live=public._actor(db,who["id"])
    if not live or live["sector"]!="community" or not installed(db):
        raise ValueError("Only the assigned Community lead can draft this answer.")
    brief=_brief(db,now,who["id"],key)
    if not brief or rev!=brief["revision"] or brief not in context.get("support_questions",()):
        raise ValueError("The question, assignment or account changed. Review the current case.")
    text=public._copy("guide",choice["answer"])
    if len(text)<20 or _PERSONAL.search(text) or _STOP.search(text):
        raise ValueError("Give a useful public explanation without personal information.")
    subject=brief["subject"]
    if not re.search(_CARDS[subject][0],text,re.I) and not re.search({
        "networks":r"\b(?:57|5700|57057)\b","mining":r"\bBitcoin\b","finality":r"\bSentry\b",
        "layers":r"\bEthereum\b","settlement":r"\bNEVM\b","data":r"\b(?:BLAKE2s|Keccak)\b"
    }[subject],text,re.I):
        raise ValueError("Address the specific question in the public brief.")
    def numbers(value):
        return set(re.findall(r"\d+(?:[.,]\d+)?",value))
    if numbers(text)-numbers(brief["facts"]):
        raise ValueError("Use only the numbers in the supporting facts.")
    draft=text+" "+brief["source"]
    public._fit(brief["provider"],draft)
    change=cases.act(db,now,dict(action="case_update",operation="draft",case_id=key,revision=rev,
        draft=draft,evidence=brief["source"],request_id="public-support:"+str(key)+":"+str(rev)),assigned_by=who["id"])
    db.execute("UPDATE org_public_briefs SET draft_revision=? WHERE case_id=?",(change["revision"],key))
    return f"Case #{key} has a local support draft for the custodian to review. Nothing was sent."
