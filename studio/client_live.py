"""Live connection formats and SDK factories shared by an operator and Studio."""
from contextlib import asynccontextmanager, contextmanager
import json
import re

MODEL = "gpt-live-1.2"
# An authored caption has no receipt for the last sample. Keep it distinct
# on the wire so an older consumer can only ignore an unsupported event.
OUTPUT_DRAFT = "session.output_draft.delta"


def voice_draft(text):
    """Keep the provenance visible even in text-only excerpts."""
    return "[Voice draft, playback unconfirmed] " + text


# The signed transport needs a finite outer bound even when a client
# disappears. Studio authentication and verified attendance expire sooner.
LENGTH = 24*60*60
RECEIPT_GRACE = 8
KEY = re.compile(r"[A-Za-z0-9_-]{1,180}")
VOICES = ("marin","ash","stone","shimmer","ballad","quartz","cinder","verse",
          "coral","delta","willow","echo","alloy","shida","ripple","beacon","sage","cedar")

# An older worker must not interpret a preparation as permission to spend.
LABEL = b"operator-live-prepare"
DISPATCH = b"operator-live-dispatch"
BACKGROUND = b"operator-live-background"
MAX_BACKGROUND = 16000
HINT_BYTES = 400
# Check before attach, per UTF-8 fragment, and after all acknowledgements.
# A split code point can leave up to three trailing bytes for the next frame.
BACKGROUND_CHECKS = 3 + MAX_BACKGROUND // (HINT_BYTES - 3)
RECALL = b"operator-live-recall"
MAX_FRAME = 2 * 1024 * 1024
_UNAVAILABLE = "The operator's Live connection is unavailable."


def profiles(raw):
    """Only immutable rendering options belong in the public identity map."""
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("Duplicate call setting.")
        return result

    try:
        values = json.loads(raw, object_pairs_hook=unique)
        if isinstance(values, dict) and all(
                name and isinstance(media, dict)
                and {"avatar_id", "voice_id"} <= media.keys()
                <= {"avatar_id", "voice_id", "avatar_model", "language_code", "appearance_digest", "appearance_revision"}
                and (("appearance_digest" in media)==("appearance_revision" in media))
                and ("appearance_digest" not in media or (
                    isinstance(media["appearance_digest"],str) and re.fullmatch("[a-f0-9]{64}",media["appearance_digest"])
                    and isinstance(media["appearance_revision"],str) and re.fullmatch("[1-9][0-9]{0,15}",media["appearance_revision"])))
                and all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", v)
                        for v in media.values())
                for name, media in values.items()):
            if all(len({row[key] for row in values.values()}) == len(values)
                   for key in ("avatar_id", "voice_id")):
                return values
    except (RecursionError, ValueError, TypeError):
        pass
    raise ValueError("Check the configured call identities. Use one distinct face and voice per member.")


def persona(actor, *, worker=False):
    """Resolve the saved media identity. Never accept provider options from a caller."""
    import os
    raw = os.getenv("AGENT_ANAM" if worker else "STUDIO_ANAM")
    return profiles(raw).get(actor) if raw else None


def appearance_inventory(actor, revision):
    """An operator-approved exact rendering inventory, never a credential or a provider request."""
    import os
    raw = os.getenv("STUDIO_APPEARANCE_MEDIA")
    if not raw:
        return ()
    try:
        value = json.loads(raw,object_pairs_hook=_unique_profiles)
        if not isinstance(value,dict):
            return ()
        selected = value.get(actor+":"+str(revision))
        rows = selected if isinstance(selected,list) else [selected] if selected else []
        if len(rows)>16:
            return ()
        choices=tuple(profiles(json.dumps({actor:row}))[actor] for row in rows)
        if any(row.get("appearance_revision")!=str(revision) for row in choices):
            return ()
        return choices
    except (TypeError,ValueError,RecursionError):
        return ()


def appearance_media(actor,revision,expected):
    return expected if expected in appearance_inventory(actor,revision) else None


def _unique_profiles(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError("Duplicate appearance approval.")
    return result


def renderer(media):
    """Only provider rendering fields cross into the Anam SDK."""
    return {key:value for key,value in media.items() if key not in ("appearance_digest","appearance_revision")}


def media_id(media):
    """The signed invitation binds a provider and face/voice pair, never either credential."""
    from hashlib import sha256
    return "anam-" + sha256(json.dumps(media, sort_keys=True).encode()).hexdigest()


def _decode(raw):
    if not raw or len(raw)>MAX_FRAME or raw[-1:] != b"\n":
        raise RuntimeError(_UNAVAILABLE)
    value = json.loads(raw)
    if not isinstance(value,dict) or not isinstance(value.get("type"),str):
        raise RuntimeError(_UNAVAILABLE)
    return value


def _encode(data):
    from .agent_store import encode
    packet = encode(data).encode() + b"\n"
    if len(packet)>MAX_FRAME:
        raise ValueError(_UNAVAILABLE)
    return packet


@asynccontextmanager
async def meeting_sdk(key):
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
    async with AsyncOpenAI(api_key=key,base_url="https://api.openai.com/v1",timeout=10,max_retries=0,
                          http_client=DefaultAsyncHttpxClient(follow_redirects=False,trust_env=False)) as client:
        # The SDK can reconnect the same session. Never create a second participant
        # or replay a delegated task to recover missing audio.
        async with client.live.connect(max_retries=2,initial_delay=.25,max_delay=1,
                websocket_connection_options={"proxy":None,"open_timeout":7,"close_timeout":2}) as live:
            yield live


@contextmanager
def sdk(key, *, observe_headers=None):
    from openai import OpenAI, DefaultHttpxClient
    options={"event_hooks":{"response":[observe_headers]}} if observe_headers else {}
    # Do not let the SDK turn a malformed numeric session ID into plausible text.
    with OpenAI(api_key=key,base_url="https://api.openai.com/v1",timeout=10,max_retries=0,
                _strict_response_validation=True,
                http_client=DefaultHttpxClient(follow_redirects=False,trust_env=False,**options)) as client:
        yield client.live


def _offer(sdp,screen,*,camera=False):
    """The caller can send video only on an explicit screen offer. An agent may have a return track."""
    if not isinstance(sdp,str) or not sdp.startswith("v=0"):
        return False
    # A direction or codec elsewhere in the SDP says nothing about this track.
    sections=[]
    for line in sdp.splitlines():
        if line.startswith("m="):
            sections.append([line[2:]])
        elif sections:
            sections[-1].append(line.strip())
    if not any(section[0].startswith("audio ") for section in sections):
        return False
    video=[section for section in sections if re.match(r"video(?:\s|$)",section[0],re.I)]
    if not screen and not camera:
        return not video
    if len(video)!=1:
        return False
    header,*attributes=video[0]
    fields=header.split()
    if (len(fields)<4 or not re.fullmatch(r"[1-9][0-9]{0,4}",fields[1]) or int(fields[1])>65535
            or "RTP" not in fields[2].split("/")[:-1]):
        return False
    directions=[a for a in attributes if a in ("a=sendonly","a=recvonly","a=sendrecv","a=inactive")]
    direction = ("sendrecv" if screen else "recvonly") if camera else "sendonly"
    if directions!=["a="+direction]:
        return False
    codecs={}
    for line in attributes:
        match=re.fullmatch(r"a=rtpmap:([0-9]{1,3})[ \t]+(\S+)",line,re.I)
        if match and match[1] in fields[3:] and int(match[1])<=127:
            if match[1] in codecs:
                return False
            codecs[match[1]]=match[2].lower()
    return "h264/90000" in codecs.values()
