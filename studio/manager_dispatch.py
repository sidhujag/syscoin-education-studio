"""Dispatch an already authorized manager commission through the regular swarm."""

from contextlib import closing
import json
import re

from .capabilities import connect
from .community import INLINE_SECRET
from .swarm import MAX_ACTIVE_RUNS, PERSONA_FIELDS, StepError
from .triage import SECRET


MAX_COMMISSION_ASSIGNMENTS = 12
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
PRIVATE_MATERIAL = re.compile(
    r"[\x00-\x1f\x7f]|\b(?:https?://|file:)|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"
    r"|(?:/Users/|/home/|/Volumes/|\.studio/|~/)", re.I,
)
COMMISSION_REASON = (
    "The owner commissioned this research for the local studio. Investigate the approved question through "
    "public sources and keep its relationship to verifiable Syscoin education explicit. Preserve source and release scope."
)


def _safe_text(value, limit, error):
    if not isinstance(value, str):
        raise ValueError(error)
    text = value.strip()
    if not 1 <= len(text) <= limit or SECRET.search(text) or INLINE_SECRET.search(text) or PRIVATE_MATERIAL.search(text):
        raise ValueError(error)
    return text


def _deferral(message):
    return StepError(message, retryable=True, unspent=True, wait=30)


def _previous(db, reference, persona_id, topic, count, mode):
    run = db.execute(
        "SELECT id,topic,mode,research_count,persona FROM runs WHERE owner_commission=?", (reference,),
    ).fetchone()
    if not run:
        return None
    persona = json.loads(run["persona"]) if run["persona"] else {}
    if (run["topic"], run["mode"], run["research_count"], persona.get("id")) != (topic, mode, count, persona_id):
        raise ValueError("The assignment ID already belongs to a different commission.")
    return run["id"]


def dispatch_owner_commission(swarm, persona_id, topic, count, mode, commission_id):
    """Queue one scoped assignment, or return its existing run after a replay.

    The manager is responsible for authenticating and recording owner intent. A
    temporarily unavailable provider or desk leaves the durable manager assignment
    pending. The existing coordinator applies the education mission before fan-out.
    """
    if mode != "openai":
        raise ValueError("Owner commissions require a live desk and live execution mode.")
    if not isinstance(commission_id, str) or not IDENTIFIER.fullmatch(commission_id) or SECRET.search(commission_id):
        raise ValueError("Invalid manager assignment ID.")
    if not isinstance(persona_id, str) or len(persona_id) > PERSONA_FIELDS["id"] or not IDENTIFIER.fullmatch(persona_id):
        raise ValueError("Choose a valid persona ID for this assignment.")
    if type(count) is not int or not 1 <= count <= MAX_COMMISSION_ASSIGNMENTS:
        raise ValueError(f"Choose 1–{MAX_COMMISSION_ASSIGNMENTS} research assignments for this desk.")
    topic = _safe_text(topic, 240, "Use a short research question without credentials, links or private paths.")

    # Read identity fields only. The receiving desk's notes, owner inbox, and
    # standing route configuration are not materials for a commission.
    with closing(connect(swarm.db_path)) as db:
        existing = _previous(db, commission_id, persona_id, topic, count, mode)
        if existing:
            return existing
        desk = db.execute("""SELECT p.id,p.name,p.voice,p.beat,p.enabled,p.mode,f.mode AS formation_mode
                             FROM personas p LEFT JOIN persona_formations f ON f.persona_id=p.id
                             WHERE p.id=?""", (persona_id,)).fetchone()
    if not desk or desk["formation_mode"] == "demo":
        raise ValueError("The selected persona is not a live desk.")
    if not desk["enabled"] or desk["mode"] != mode:
        raise _deferral("Waiting for the commissioned desk to be enabled in live mode.")

    identity = {"id": persona_id}
    for field in ("name", "voice", "beat"):
        value = _safe_text(" ".join(desk[field].split()), 1000, "The selected desk needs a public-safe identity and remit.")
        identity[field] = value[:PERSONA_FIELDS[field]]
    identity.update(decision="owner_commission", reason=COMMISSION_REASON)
    if not swarm.model_available():
        raise _deferral("Waiting for the configured live model provider to be available.")
    try:
        return swarm.create_run(topic, count, mode, persona=identity, owner_commission=commission_id)
    except ValueError as error:
        if str(error) == "The commissioned desk is unavailable in the selected mode.":
            raise _deferral("Waiting for the commissioned desk to be enabled in live mode.") from None
        if str(error) in {f"At most {MAX_ACTIVE_RUNS} active runs are allowed.", swarm.model_requirement()}:
            raise _deferral("Waiting for an available live research slot.") from None
        raise
