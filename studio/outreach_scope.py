"""Evidence limits for public drafts, including copy saved before a policy change."""

from datetime import datetime, timezone
import re
import time
import unicodedata

from . import operations


class EvidenceError(ValueError):
    """A public explanation suitable for a withheld campaign."""


ROLLOUT_ERROR = "A mainnet rollout needs cited deployment evidence. A merge alone cannot establish deployment."
READING_ERROR = ("The current claim needs a fresh, matching public observation. "
                 "Recheck the source or describe a dated snapshot.")
NETWORK = re.compile(r"\b(?:main[ -]?net|production)\b")
DEPLOYED = re.compile(
    r"\b(?:active|live|activated|deployed|enabled|running|launched|rolled out|in effect|in use|"
    r"available|shipped|adopted|enforced|went live|turned on)\b")
ADOPTION = re.compile(
    r"\b(?:uses?|runs?|supports?|requires?|accepts?|enforces?|includes?|adopts?|ships?|"
    r"activates?|enables?|launches?|deploys?|applies|implements?|now has|rolls? out|"
    r"switched to|has gone live|(?:activation|rollout|deployment) (?:is )?(?:complete|confirmed))\b")
LIMIT = re.compile(
    r"\b(?:cannot|can['’]t|doesn['’]t|isn['’]t|aren['’]t|hasn['’]t|haven['’]t|won['’]t|not|never|no)\s+"
    r"(?:(?:necessarily|yet|currently|now|already|by itself|alone|in itself|been|be|being)\s+)*"
    r"(?:mean|imply|prove|show|confirm|establish|demonstrate|guarantee|indicate|make|evidence|proof|"
    r"active|live|deployed|enabled|running|launched|activated|available|rolled out|in effect|on main[ -]?net|"
    r"activate|deploy|enable|use|run|support|require|accept|enforce|include|ship|adopt|roll out)\b"
    r"|\b(?:whether|no evidence|no proof|yet to be|does not follow|unknown if)\b")
CLAUSES = re.compile(r"[.!?;\n]+|,\s+|\b(?:but|however|whereas|and (?=(?:syscoin |the )?"
                     r"(?:main[ -]?net|production|it |this |that |change |patch )))\b")
OBSERVATIONS = {"observation-" + key.replace("_", "-"): key
                for key in operations.CHECKS if key not in operations.OPERATOR}
STAMP = "Point-in-time public reading · %Y-%m-%d %H:%M UTC"
CURRENT = re.compile(r"\b(?:currently|now|right now|today|at present|still|remains?|continues?|as we speak)\b")
PRESENT_STATE = re.compile(
    r"\b(?:is|are|has|have|reports?|shows?|stands?|reads?)\b.{0,50}"
    r"\b(?:paused|unpaused|up|down|live|active|healthy|stalled|open|closed|behind|unavailable|offline|online|block)\b")
BLOCK = re.compile(r"\b(?:block|height|head)\s*#?([0-9][0-9,]*)\b", re.I)


def _normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _rollout(text, change, *, require_network=False):
    for part in CLAUSES.split(text):
        if LIMIT.search(part):
            continue
        if NETWORK.search(part) and (DEPLOYED.search(part) or change and ADOPTION.search(part)):
            return True
        if change and not require_network and re.search(
                r"\b(?:is|are|was|were|has been|have been|went) (?:now |already )?"
                r"(?:live|deployed|activated|rolled out|in production)\b", part):
            return True
    return False


def _historical(text, when, quote):
    """An explicit observation date or quoted block keeps that example historical."""
    anchors = {when.strftime("%Y-%m-%d")}
    for month in (when.strftime("%B").casefold(), when.strftime("%b").casefold()):
        anchors.update((f"{month} {when.day}, {when.year}", f"{when.day} {month} {when.year}"))
    blocks = {n.replace(",", "") for n in BLOCK.findall(quote)}

    def anchored(sentence):
        return any(date in sentence for date in anchors) or any(
            n.replace(",", "") in blocks for n in BLOCK.findall(sentence))

    if CURRENT.search(text) or not anchored(text):
        return False
    # A dateline or a cited height does not make a current assertion historical.
    return not PRESENT_STATE.search(text)


def _observation(db, source, quote, text):
    try:
        when = datetime.strptime(source["status"], STAMP).replace(tzinfo=timezone.utc)
        key = OBSERVATIONS[source["id"]]
    except (ValueError, KeyError):
        raise EvidenceError(READING_ERROR) from None
    if _historical(text, when, quote):
        return
    if db is None:
        # Inference happens outside the write lock. The commit rechecks the
        # proposed piece and all existing pieces in one database snapshot.
        return
    start, now = int(when.timestamp()), int(time.time())
    if (not operations._enabled() or not 0 <= now - start < operations.STALE_AFTER + 60
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='operations_samples'").fetchone()):
        raise EvidenceError(READING_ERROR)
    # The public citation stores a UTC minute. Match the exact sample by its
    # quoted text, then use the original second-resolution time for expiry.
    samples = db.execute("""SELECT at,observed_at,status,detail FROM operations_samples
                            WHERE check_id=? AND at>=? ORDER BY at""", (operations.sample_id(key), start)).fetchall()
    if not samples:
        raise EvidenceError(READING_ERROR)
    first = samples[0]
    if (first["observed_at"] != first["at"] or first["observed_at"] >= start + 60
            or not 0 <= now - first["observed_at"] <= operations.STALE_AFTER
            or first["status"] not in ("healthy", "warning")
            or first["detail"] not in quote):
        raise EvidenceError(READING_ERROR)
    # Changes during the validity window also invalidate present-tense copy.
    # Ignore response timing only, never a changed route, flag or outcome.
    def meaning(row):
        detail = row["detail"]
        if not re.search(r"\b(?:latency|ms|milliseconds?)\b", text):
            detail = re.sub(r" · \d+ ms from this host", "", detail)
        if key in operations.BRIDGE_CHECKS and not BLOCK.search(text):
            detail = re.sub(r" · latest block [\d,]+", "", detail)
            detail = re.sub(r" at block [\d,]+", "", detail)
        return row["status"], detail
    if any(item["observed_at"] != item["at"] or item["observed_at"] > now or meaning(item) != meaning(first)
           for item in samples[1:]):
        raise EvidenceError(READING_ERROR)


def check(packet, piece, db=None):
    """Each headline, body and slide must be supported by its own citations."""
    if operations.has_archived_bridge(packet["sources"]):
        raise EvidenceError(operations.ARCHIVED_BRIDGE)
    sources = {s["id"]: s for s in packet["sources"]}
    evidence = {e["id"]: e for e in packet["evidence"]}
    for unit in [piece, *piece["slides"]]:
        refs = [evidence[key] for key in unit["evidence_ids"]]
        links = [sources[ref["source_id"]] for ref in refs]
        text = _normalized(unit["title"]) + "\n" + _normalized(unit["body"])
        change = any(s["id"].startswith("pull-") or s["status"].startswith("Public PR") for s in links)
        deployment = any("deployment status" in s["status"].casefold() and not s["id"].startswith("pull-")
                         and (not change or _rollout(_normalized(ref["quote"]), True, require_network=True))
                         for s, ref in zip(links, refs))
        if not deployment and _rollout(text, change):
            raise EvidenceError(ROLLOUT_ERROR)
        for source, ref in zip(links, refs):
            if source["id"].startswith("observation-"):
                _observation(db, source, ref["quote"], text)
