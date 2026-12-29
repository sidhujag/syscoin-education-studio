"""Verify archived Studio deployment source pins without packing a checkout."""
from hashlib import sha256
import os
import re

REPO = "sidhujag/syscoin-education-studio"
_SHA = re.compile(r"[0-9a-f]{40}")
INVALID = "Studio’s verified source snapshot is unavailable for this deployment."


def registration(deployment, base):
    if not deployment or not isinstance(base,str) or not _SHA.fullmatch(base):
        raise ValueError(INVALID)
    identity=sha256(f"studio-source-v1:{REPO}:{deployment}".encode()).hexdigest()
    key=sha256(f"{identity}:{base}".encode()).hexdigest()[:32]
    return dict(name=REPO,path="deployment",identity=identity,base=base,target=base,
                can_submit=0,registration=key,runner="")


def allowed(repo, deployment=None):
    try:
        expected=registration(deployment or os.getenv("VERCEL_DEPLOYMENT_ID"),repo["base"])
        return all(repo[key]==value for key,value in expected.items())
    except (KeyError,IndexError,TypeError,ValueError):
        return False
