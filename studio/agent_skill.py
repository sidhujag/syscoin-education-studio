"""A shareable procedure and the exact releases its author recommends."""
from . import agent_tools as tools
from .agent_release import release_parts
from .agent_store import digest

ABI = "studio.skill.v1"
MAX_INSTRUCTIONS = 4000
_FIELDS = {"abi", "name", "purpose", "instructions", "references"}


def is_skill(artifact):
    return type(artifact) is dict and artifact.get("abi") == ABI


def validate(artifact):
    if not is_skill(artifact) or set(artifact) != _FIELDS:
        raise ValueError("Share only a skill's public fields.")
    for key, size in (("name", 72), ("purpose", 240), ("instructions", MAX_INSTRUCTIONS)):
        tools._plain(artifact[key], size)
    refs = artifact["references"]
    if type(refs) is not list:
        raise ValueError("Supply a list of release references.")
    if len({release_parts(ref)[:2] for ref in refs}) != len(refs):
        raise ValueError("List each release once. Describe repeated uses in the instructions.")
    return dict(artifact, references=refs.copy())


def compose(*, name, purpose, instructions, references=()):
    """Publishable data only. The reader chooses what to fetch and how to use it."""
    if type(references) not in (list, tuple):
        raise ValueError("Supply a list of release references.")
    return validate(dict(abi=ABI, name=name, purpose=purpose, instructions=instructions,
                         references=list(references)))


def fingerprint(artifact):
    """Renaming or reordering references does not earn fresh adoption."""
    skill = validate(artifact)
    return digest([ABI, sorted(skill["references"]) or skill["instructions"]])
