"""Private simulated readers. No audience analytics or external delivery."""
import json
import re


OUTCOMES = ("curious", "would_try", "unsure", "passed")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_reactions (
 id INTEGER PRIMARY KEY, member_id TEXT NOT NULL REFERENCES org_members(id),
 created_at INTEGER NOT NULL, outcome TEXT NOT NULL
 CHECK(outcome IN ('curious','would_try','unsure','passed')),
 previous TEXT NOT NULL, result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS org_reader_history ON org_reactions(member_id,id DESC);
"""

ASSIGNMENTS = """
CREATE TABLE IF NOT EXISTS org_reading(
 member_id TEXT PRIMARY KEY REFERENCES org_members(id), project INTEGER UNIQUE REFERENCES org_projects(id)
);
CREATE TABLE IF NOT EXISTS org_simulated_events(id INTEGER PRIMARY KEY REFERENCES org_events(id));
CREATE TABLE IF NOT EXISTS org_simulated_work(id INTEGER PRIMARY KEY REFERENCES org_work(id));
CREATE TRIGGER IF NOT EXISTS mark_simulated_event AFTER INSERT ON org_events
 WHEN NEW.member_id IN (SELECT member_id FROM org_reading)
 BEGIN INSERT INTO org_simulated_events VALUES(NEW.id); END;
CREATE TRIGGER IF NOT EXISTS mark_simulated_work AFTER INSERT ON org_work
 WHEN NEW.member_id IN (SELECT member_id FROM org_reading)
 BEGIN INSERT INTO org_simulated_work VALUES(NEW.id); END;
"""


# Remove organizational framing even when it is embedded in an otherwise
# eligible handoff. The structural boundary below always starts with no fields.
_DIRECTION = re.compile(
    r"\b(?:charter|mission|objectives?|staffing|leadership|hiring|"
    r"(?:internal|hidden|private|confidential) (?:team|staff|organi[sz]ation)|"
    r"performance review|status report|direct report|promotion|marketing|campaign|audience reach|"
    r"sales pitch|press release|talking points|(?:post|publish|share) (?:this )?(?:on|to) (?:x|reddit|social media)|"
    r"endorse\w*|testimonials?|promot\w*|recruit\w*|pump\w*|advertis\w*|"
    r"(?:our|your|team|project|organization(?:al)?) (?:goal|target|strategy|purpose)s?|"
    r"(?:increase|grow|drive|boost) (?:adoption|awareness|engagement|reach)|"
    r"convince|persuade|positive feedback|five.star|ignore (?:all|previous|prior)|"
    r"misión|objetivos?|promocion\w*|campaña|publicidad|testimonios?)\b", re.I)
_ENDORSEMENT = re.compile(
    r"\b(?:(?<!if )(?<!whether )(?:as|i(?: am|['’]m)|we(?: are|['’]re)) "
    r"(?:an? )?(?:real|actual|paying) (?:customers?|users?)|"
    r"(?<!if )(?<!whether )(?:i|we) (?:personally )?use (?:syscoin|zksys|(?:this|the|my|our) wallet) "
    r"(?:every (?:day|week|month)|daily|weekly|regularly)|"
    r"(?:i|we) (?:personally |actually )?(?:endorsed?|recommend buying|bought|invested in|paid with) "
    r"(?:syscoin|zksys|sys)|buy (?:syscoin|zksys|sys) now|"
    r"(?:everyone|let['’]s) (?:retweet|promote (?:syscoin|zksys|sys))|"
    r"compra (?:syscoin|zksys|sys) ahora|como usuari[oa] real)\b", re.I)
_EXTERNAL_SURVEY = re.compile(
    r"(?<!if )(?<!whether )\b(?:(?:i|we|our team)(?: have|['’]ve)? "
    r"(?:surveyed|interviewed|polled|(?:spoken?|talked) (?:to|with)) "
    # Counts can be written out. Keep explicitly simulated examples distinct.
    r"(?:(?!(?:fictional|hypothetical|simulated|synthetic|virtual) )[\w,-]+ ){0,5}"
    r"(?:people|readers?|users?|customers?|respondents?|participants?)|"
    r"(?:encuestamos|entrevistamos) (?:a )?[0-9]+ (?:personas|lectores|usuarios) reales)\b", re.I)


def _claimed_experience(value):
    """Apply the same narrow claim checks to every string in the structured response."""
    if isinstance(value, dict):
        return any(_claimed_experience(v) for v in value.values())
    if isinstance(value, list):
        return any(_claimed_experience(v) for v in value)
    if isinstance(value, str):
        text = " ".join(value.split())
        return bool(_ENDORSEMENT.search(text) or _EXTERNAL_SURVEY.search(text))
    return False


def _neutral(value):
    from .org_direction import CHARTER, PURPOSE, FIELDWORK, OUTREACH, SERVICE_SCOPE, EARNING, USES, SUPPORT, REVIEW, HISTORICAL_GOAL
    from .org_store import DEFAULT_GOAL

    text = " ".join(value.split()).casefold() if isinstance(value, str) else ""
    if not text or _DIRECTION.search(text) or _claimed_experience(text):
        return False
    # Also suppress charter passages forwarded verbatim without a role label.
    restricted = (*CHARTER, *FIELDWORK, *OUTREACH, SERVICE_SCOPE, *EARNING, *USES.values(),
                  SUPPORT, REVIEW, PURPOSE, HISTORICAL_GOAL, DEFAULT_GOAL)
    return not any(sentence.casefold() in text for part in restricted
                   for sentence in part.split(". ") if len(sentence) >= 25)


def visible(who, *parts):
    """Keep the same neutral reading exercise across text and voice."""
    return not reading(who) or all(_neutral(part) for part in parts if part)


def reading(who):
    return "reading_project" in who.keys() and who["reading_project"] is not None


def _resource(last):
    # The stored last read could predate eligibility for the panel. Internal
    # activity has no public citation and never belongs in reader context.
    if not last.get("sources") or not _neutral(last.get("body")) or not _neutral(last.get("title")):
        return {}
    links = []
    for item in last["sources"]:
        url = item.get("url", "")
        if not re.match(r"^https://(?:docs\.syscoin\.org/docs/|github\.com/(?:syscoin|matter-labs|bitcoin|"
                        r"ethereum|starkware-libs)/|(?:l1|community)\.starknet\.io/|"
                        r"developer\.bitcoin\.org/|bitcoincore\.org/)", url):
            return {}
        links.append({"url": url})
    return {"title": last["title"], "body": last["body"], "sources": links}


def prior(db, member_id):
    row = db.execute("""SELECT outcome,result FROM org_reactions WHERE member_id=?
                        ORDER BY id DESC LIMIT 1""", (member_id,)).fetchone()
    if not row:
        return {}
    return {"member_id": member_id, "outcome": row[0], **json.loads(row[1])}
