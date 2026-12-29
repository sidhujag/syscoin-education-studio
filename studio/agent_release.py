"""Exact release references shared by the catalog and the signed client."""
import re

_NUMBER = r"[1-9][0-9]{0,15}"
KEY_PATTERN = rf"^(?:(?:peer|skill):{_NUMBER}|wasm:[0-9a-f]{{32}}):{_NUMBER}$"


def release_parts(key):
    """Return family, native id and revision without accepting ambiguous IDs."""
    if not isinstance(key, str) or not re.fullmatch(KEY_PATTERN, key):
        raise ValueError("Choose a release ID and version from Tools & skills.")
    family, ident, revision = key.split(":")
    if int(revision) >= 2**53 or family != "wasm" and int(ident) >= 2**53:
        raise ValueError("Check the release ID and version.")
    return family, ident if family == "wasm" else int(ident), int(revision)


def typed_key(family, ident, version):
    key = f"{family}:{ident}:{version}"
    if release_parts(key) != (family, ident, version):
        raise ValueError("Check the release ID and version.")
    return key
