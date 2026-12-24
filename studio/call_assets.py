"""Shared selection of public call media for the API, portal and Meet renderer."""
import os
import re

PORTRAITS = tuple(f"p{i:02d}" for i in range(1, 17))


def _keys(name, default=()):
    value = os.getenv(name)
    if value is None:
        return default
    return tuple(value.split(",")) if value else ()


def clips(*, strict=False):
    names = _keys("STUDIO_PRESENTATION_CLIPS", ("team-portraits",))
    if len(set(names)) == len(names) <= 12 and all(re.fullmatch(r"[a-z][a-z0-9-]{0,39}", x) for x in names):
        return names
    if strict:
        raise ValueError("Invalid STUDIO_PRESENTATION_CLIPS. Use unique, comma-separated keys.")
    return ()
