"""Assign stable media identities once, outside the real-time path.

The operator chooses which saved Anam personas can supply media. Ignore
their tools, instructions, voices' samples and other private configuration.
Session creation always uses the worker's own instructions and authority.
"""
import argparse
from collections import deque
import json

from . import client_live

DEFAULT_VOICE_MODEL = "eleven_v4_turbo"
DEFAULT_VOICE_PROVIDER = "elevenlabs"


def _read(path, *, key, before_send=None, **params):
    from openai import DefaultHttpxClient
    with DefaultHttpxClient(trust_env=False, follow_redirects=False, timeout=5) as client:
        if before_send is not None and not before_send():
            raise ValueError("The original renderer account is no longer approved.")
        reply = client.get("https://api.anam.ai/v1/" + path, params=params,
                           headers={"Authorization":"Bearer " + key})
        reply.raise_for_status()
        return reply.json()


def duration(session, *, key, before_send):
    """Cumulative whole seconds for Studio's usage record, never a dollar amount."""
    if not client_live.KEY.fullmatch(session):
        return
    report = _read("sessions/" + session,key=key,before_send=before_send)
    ms = report.get("sessionLengthMs")
    if (report.get("id") == session and report.get("endTime")
            and type(ms) is int and 0 <= ms <= 86400000):
        return (ms + 500) // 1000


def available(*, key):
    """Yield saved face/voice pairs. Never follow an external pagination URL."""
    for page in range(1, 101):
        result = _read("personas", key=key,page=page)
        meta = result["meta"]
        if meta["currentPage"] != page:
            break
        yield from result["data"]
        if page >= meta["lastPage"]:
            return
    raise ValueError("Could not load the entire persona inventory.")


def _match(choices, count):
    """Find distinct pairs with the fewest fallbacks, including reassignments."""
    pairs, owners = {}, {}
    for _ in range(count):
        # An augmenting path adds one pair. Charge for each fallback it
        # uses and refund the cost of each existing match it replaces.
        cost = {face: 0 for face in choices if face not in pairs}
        queue, via = deque(cost), {}
        while queue:
            face = queue.popleft()
            for voice, (price, _) in choices[face].items():
                total = cost[face] + price
                if voice in via and via[voice][0] <= total:
                    continue
                via[voice] = (total, face)
                if voice in owners:
                    other = owners[voice]
                    cost[other] = total - choices[other][voice][0]
                    queue.append(other)
        voice = min((v for v in via if v not in owners), key=lambda v:via[v][0], default=None)
        if voice is None:
            raise ValueError("Not enough distinct approved faces and voices. No assignments changed.")
        while voice is not None:
            face = via[voice][1]
            owners[voice] = face
            pairs[face], voice = voice, pairs.get(face)
    return [choices[face][voice][1] for face, voice in pairs.items()]


def assign(members, inventory, *, saved=None, allowed=None, preferred_model=DEFAULT_VOICE_MODEL):
    """Keep existing selections. Pair new members deterministically from approved identities."""
    slots = dict(saved or {})
    pending = sorted(set(members) - slots.keys())
    rows = sorted(inventory, key=lambda item:item["id"])
    faces, voices = {}, {}
    for row in rows:
        avatar, voice = row.get("avatar"), row.get("voice")
        if avatar and voice:
            faces[avatar["id"]] = (avatar.get("displayName") or avatar["id"]).strip().casefold()
            voices[voice["id"]] = ((voice.get("provider") or "").casefold(), voice.get("providerVoiceId") or voice["id"])
    try:
        used_faces = {faces[item["avatar_id"]] for item in slots.values()}
        used_voices = {voices[item["voice_id"]] for item in slots.values()}
    except KeyError:
        raise ValueError("An existing face or voice is missing. Review the roster first.") from None
    if len(used_faces) != len(slots) or len(used_voices) != len(slots):
        raise ValueError("Some saved members share a face or voice. Review their choices.")
    # Different outfits and voice models can refer to the same individual.
    choices = {}
    for row in rows:
        if allowed is not None and row["id"] not in allowed:
            continue
        if not row.get("avatar") or not row.get("voice"):
            continue
        avatar, voice = row["avatar"]["id"], row["voice"]["id"]
        if faces[avatar] not in used_faces and voices[voice] not in used_voices:
            options = dict(avatar_id=avatar, voice_id=voice)
            if model := row["avatar"].get("activeVersion"):
                options["avatar_model"] = model
            identity = voices[voice]
            preferred = (row["voice"].get("providerModelId") == preferred_model and
                         (preferred_model != DEFAULT_VOICE_MODEL or identity[0] == DEFAULT_VOICE_PROVIDER))
            candidates = choices.setdefault(faces[avatar], {})
            if identity not in candidates or preferred:
                candidates[identity] = (int(not preferred), options)
    slots.update(zip(pending, _match(choices, len(pending))))
    return client_live.profiles(json.dumps(slots))


def main():
    parser = argparse.ArgumentParser(description="Prepare call identities without starting a session.")
    parser.add_argument("--cloud", required=True, help="Encrypted personal slot owning the renderer")
    parser.add_argument("--prefer-voice-model", default=DEFAULT_VOICE_MODEL, metavar="MODEL",
                        help="Prefer this Anam voice model for new pairs (default: %(default)s).")
    parser.add_argument("members", nargs="*", help="This slot’s Studio member ID")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--check-voice", metavar="ID", help="Show the provider and model of one Anam voice.")
    scope.add_argument("--allow", action="append", help="An approved persona ID. Repeat for each pair.")
    scope.add_argument("--all-saved", action="store_true", help="Allow all saved personas on this account.")
    args = parser.parse_args()
    from . import agent_cloud, agent_anam_account
    from .agent import Agent
    try:
        with agent_cloud.deployment() as fleet:
            agent=Agent(fleet.slot(args.cloud))
            with agent.store() as db:
                account=agent_anam_account.current(db)
                approved=agent_anam_account.inventory(db,account,canonical_only=False)
        if not account:
            raise ValueError
    except Exception:
        parser.error("Check this slot's approved renderer connection.")
    if args.check_voice is not None:
        if args.members or not client_live.KEY.fullmatch(args.check_voice):
            parser.error("Supply only --check-voice and an Anam voice ID.")
        try:
            voice = _read("voices/" + args.check_voice,key=account.key)
            if voice["id"] != args.check_voice:
                parser.error("The returned voice does not match.")
            print(json.dumps({key: voice.get(key) for key in ("provider", "providerModelId")}))
        except Exception:
            parser.error("Check the Anam API key, voice access and network.")
        return
    if len(args.members)!=1:
        parser.error("Select the one member belonging to this approved personal slot.")
    try:
        if len(approved)>1:
            parser.error("Review this slot's already approved public identities before proposing a new pair.")
        previous={args.members[0]:approved[0]} if approved else {}
        result = assign(args.members, available(key=account.key), saved=previous, allowed=args.allow,
                        preferred_model=args.prefer_voice_model)
    except ValueError as error:
        parser.error(str(error))
    except Exception:
        parser.error("Check the Anam API key, inventory access and network.")
    print(json.dumps(result, sort_keys=True, separators=(",",":")))


if __name__ == "__main__":
    main()
