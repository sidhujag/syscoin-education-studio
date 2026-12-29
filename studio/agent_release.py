"""Exact release references shared by the catalog and the signed client."""
import re

_NUMBER = r"[1-9][0-9]{0,15}"
KEY_PATTERN = rf"^peer:{_NUMBER}:{_NUMBER}$"


def release_parts(key):
    """Read the contribution ID and version selected in Tools & skills."""
    if not isinstance(key, str) or not re.fullmatch(KEY_PATTERN, key):
        raise ValueError("Choose a release ID and version from Tools & skills.")
    _, ident, version = key.split(":")
    if int(ident) >= 2**53 or int(version) >= 2**53:
        raise ValueError("Check the release ID and version.")
    return int(ident), int(version)


def release_key(ident, version):
    key = f"peer:{ident}:{version}"
    if release_parts(key) != (ident, version):
        raise ValueError("Check the release ID and version.")
    return key
