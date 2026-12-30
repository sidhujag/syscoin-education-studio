"""One trusted personal offer. The model can select a slot, never supply a call."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from secrets import token_hex

from . import agent_inference as ai, agent_social as social, client_expenses
from .agent_local import now
from .agent_store import database, digest, encode, identifier, text


@dataclass(frozen=True)
class Option:
    kind: str
    label: str
    draft: str = ""

    def __post_init__(self):
        exact = isinstance(self.draft, str) and re.fullmatch("[0-9a-f]{64}", self.draft)
        if not ((self.kind == "signup" and self.draft == "")
                or self.kind in ("review", "publish", "measure") and exact):
            raise ValueError("Choose a signup handoff or one exact personal draft.")
        object.__setattr__(self, "label", social._public(text(self.label, 160)))


def _authority(db, agent, route, objective):
    # The profile contains a fresh grant ID even on an identical reauthorization.
    profile = db.execute("SELECT data FROM personal_profile").fetchone()
    revision = db.execute("SELECT generation FROM agent_model_grants WHERE actor=? AND route=?",
                          (agent.actor, route)).fetchone()
    preferences = [list(row) for row in db.execute("""SELECT id,undone FROM agent_model_preferences
        WHERE actor=? AND objective IN ('',?) ORDER BY id""", (agent.actor, objective))]
    return digest([social._person(db), profile and profile[0], revision and revision[0], preferences])


@dataclass(frozen=True, repr=False)
class _Mastodon:
    pin: str
    video: bytes | None
    candidate: str | None


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def approve_mastodon(agent, request_id, objective, options, *, host, uid, expires,
                     confirmed=False, video=None, rights=False, candidate=None):
    """Trusted, local sign-off for one exact offer on an already connected account.

    No grant or remote call. Keep the return value in memory until act().
    """
    key, objective, options, signature = _offer(agent, request_id, objective, options, expires)
    if (confirmed is not True or not host or not uid or any(o.kind not in ("publish", "measure") for o in options)
            or video is not None and (len(options) != 1 or options[0].kind != "publish"
                                      or type(video) is not bytes or rights is not True)
            or candidate is not None and (len(options) != 1 or options[0].kind != "measure")):
        raise ValueError("Confirm the account and exact drafts. Review a clip or a missing receipt separately.")
    if candidate is not None:
        social.feeds._id(candidate)
    with agent.store() as db:
        if not _table(db, "personal_profile"):
            raise ValueError("Connect and verify your personal account first.")
        p = social._profile(db)
        if (host, uid) != (p.get("host"), p["uid"]) or not now() < expires <= p["expires"]:
            raise ValueError("Check the intended instance, account ID and permission expiry.")
        goal = client_expenses.objective_id(objective)
        model = ai.choose(db, agent.actor, objective=goal, tools=("select_action",))
        authority = _authority(db, agent, model["route"], goal)
        drafts = _drafts(db, agent, options, _Mastodon("", video, candidate))
        return _Mastodon(digest([key, signature, authority, drafts, candidate]), video, candidate)


def _drafts(db, agent, options, mastodon):
    if options[0].kind == "signup":
        if db.execute("SELECT 1 FROM personal_profile").fetchone():
            raise ValueError("Check the existing personal signup first.")
        return []
    p = social._profile(db)
    remote = bool(p.get("host"))
    if (remote != bool(mastodon) or not remote and not p.get("directory") or p["state"] != "ready"):
        raise ValueError("Choose the verified file feed or explicitly approve this personal account.")
    jobs = []
    for opt in options:
        row = social._job(db, opt.draft)
        data = social._copy(row, social._target(agent, p))
        clip = bool(data["sha256"])
        if clip and not remote:
            raise ValueError("Choose a text draft for the file feed.")
        if opt.kind == "measure":
            if row["state"] not in ("accepted", "verified", "unknown"):
                raise ValueError("Check the submission receipt first.")
            if remote and (row["state"] == "unknown") != (mastodon.candidate is not None):
                raise ValueError("Supply a native status ID only for an unknown submission.")
            mode = "read"
        else:
            if row["state"] != "draft" and not (clip and row["state"] == "processing"):
                raise ValueError("Check the current draft status.")
            if remote and (clip != (mastodon.video is not None)
                           or clip and sha256(mastodon.video).hexdigest() != data["sha256"]):
                raise ValueError("Select the exact clip reviewed for this draft.")
            mode = "correct" if data["parent"] else "media" if clip else "post"
        if opt.kind != "review" and (p["epoch"] != social._person(db)
                or now() >= p["expires"] or mode not in p["permissions"]):
            raise ValueError("Review personal permission before offering that action.")
        jobs.append(row)
    return jobs


class _Feed(social.Personal):
    """Also bind the original offer throughout the adapter's own dispatch checks."""

    def _guard_snapshot(self, db, p, permission=None):
        super()._guard_snapshot(db, p, permission)
        # The typed offer, model route and profile must share the caller's
        # credential snapshot. Reopening the store after a bearer check
        # would introduce another consent/rotation window before HTTPS.
        if bool(p.get("host")) != self.remote or not self.current(db):
            raise ValueError("The original offer changed.")


def _offer(agent, request_id, objective, options, expires):
    key = digest([agent.identity, "personal-action", identifier(request_id)])
    objective = social._public(text(objective, 240))
    if (type(expires) is not int or not isinstance(options, (tuple, list)) or not 1 <= len(options) <= 8
            or any(type(o) is not Option for o in options)):
        raise ValueError("Offer one to eight personal options and a Unix expiry.")
    options = tuple(options)
    if (len({o.label.casefold() for o in options}) != len(options)
            or len({(o.kind, o.draft) for o in options}) != len(options)
            or len(options) > 1 and any(o.kind == "signup" for o in options)):
        raise ValueError("Use distinct labels and actions. Offer signup separately.")
    signature = digest([objective, [(o.kind, o.label, o.draft) for o in options], expires])
    return key, objective, options, signature


def receipt(agent, request_id):
    """Inspect a local decision after restart without reoffering a draft or clip."""
    key = digest([agent.identity, "personal-action", identifier(request_id)])
    with agent.store() as db:
        if _table(db, "personal_actions"):
            row = db.execute("SELECT result FROM personal_actions WHERE request=?", (key,)).fetchone()
            if row:
                return json.loads(row[0])


def act(agent, request_id, objective, options, *, expires, mastodon=None):
    """Choose once or decline. Offering publish confirms review of that exact draft.

    The trusted caller supplies the public objective and labels. Reuse the same
    request ID and parameters to inspect a receipt without retrying any action.
    Mastodon requires a separate approve_mastodon() for the exact same request.
    """
    key, objective, options, offer = _offer(agent, request_id, objective, options, expires)
    goal = client_expenses.objective_id(objective)
    if mastodon is not None and type(mastodon) is not _Mastodon:
        raise ValueError("Use approve_mastodon for an explicit personal offer.")
    signature = digest([offer, mastodon.pin]) if mastodon else offer
    feed = _Feed(agent, clock=now)
    pending = dict(state="unknown", inference=key, reason="Check the original device and receipts before continuing.")
    with agent.store(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS personal_actions(
            request TEXT PRIMARY KEY, signature TEXT NOT NULL, result TEXT NOT NULL)""")
        prior = db.execute("SELECT signature,result FROM personal_actions WHERE request=?", (key,)).fetchone()
        if prior:
            if prior[0] != signature:
                raise ValueError("This request belongs to a different offer.")
            return json.loads(prior[1])
        if ai.receipt(db, agent.actor, key):
            return pending  # Restored inference history cannot authorize an action.
        # Reserve *before* inference. A crash or overlapping call can only read this receipt.
        db.execute("INSERT INTO personal_actions VALUES(?,?,?)", (key, signature, encode(pending)))
        primary = ai.choose(db, agent.actor, objective=goal, tools=("select_action",))
        route = primary["route"]
        try:
            if now() >= expires:
                raise ValueError("The offer expired.")
            authority = _authority(db, agent, route, goal)
            drafts = _drafts(db, agent, options, mastodon)
            if mastodon and mastodon.pin != digest([key, offer, authority, drafts, mastodon.candidate]):
                raise ValueError("The approved personal account or offer changed.")
            if not primary["available"] or not primary["structured"]:
                raise ValueError("Select a primary model authorized for select_action.")
        except ValueError as exc:
            result = dict(state="held", inference=key, reason=str(exc))
            db.execute("UPDATE personal_actions SET result=? WHERE request=?", (encode(result), key))
            return result

    def current(db, *, check_drafts=False):
        try:
            return (now() < expires and _authority(db, agent, route, goal) == authority
                    and (not check_drafts or _drafts(db, agent, options, mastodon) == drafts))
        except ValueError:
            return False

    def save(state, reason="", **details):
        result = dict(details, state=state, reason=reason, inference=key)
        with agent.store(write=True) as db:
            db.execute("UPDATE personal_actions SET result=? WHERE request=?", (encode(result), key))
        return result

    slots = {token_hex(8): o for o in options}
    prompt = encode(dict(objective=objective, options=[
        dict(id=k, action=o.kind, label=o.label) for k, o in slots.items()],
        instruction="Use the offered tool to propose select_action with exactly one listed id as argument. "
                    "Ordinary text without a tool selection does not authorize an action. Signup and review ask a human. No action has occurred."))
    with database(agent.path, detached=True) as db:
        receipt = ai.infer(db, agent.actor, prompt, objective=goal, request_id=key, now=now(),
                           route=route, effort=primary["effort"], tools=("select_action",),
                           before_send=lambda tx: current(tx, check_drafts=True), output_limit=128)
    if receipt["state"] != "completed":
        return save(receipt["state"], receipt["reason"])
    proposal = receipt["proposal"]
    if not proposal:
        return save("declined", "The model selected no action.")
    option = slots.get(proposal["argument"])
    if not option or proposal["action"] != "tool" or proposal["name"] != "select_action":
        return save("held", "No exact offered ID was selected.")
    with agent.store() as db:
        allowed = current(db, check_drafts=True)
    if not allowed:
        return save("held", "The offer changed before the action.")
    chosen = dict(action=option.kind, draft=option.draft)
    if option.kind == "signup":
        return save("needs_human", "Review account rules and costs before personal signup.", **chosen)
    if option.kind == "review":
        return save("needs_human", "Review the exact local draft before offering publication.", **chosen)
    feed.current = current
    feed.remote = bool(mastodon)
    try:
        if option.kind == "publish":
            result = feed.submit(option.draft, video=mastodon.video) if mastodon else feed.submit(option.draft)
        else:
            result = feed.measure(option.draft, candidate=mastodon.candidate if mastodon else None)
    except ValueError:
        state = feed.status(option.draft)["state"]
        if state == "upload_unknown":
            return save(state, "Inspect the original media upload. Do not upload it again.", **chosen)
        if state == "unknown":
            return save("unknown", "Check the exact submission by readback.", **chosen)
        return save("held", "Review the current feed permission and receipt.", **chosen)
    return save(result["state"], observed=result["observed"], counters=result["counters"], **chosen)
