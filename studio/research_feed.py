"""Read the latest stored upstream project activity."""
import re
from . import text_rules

PROJECTS = {
    "syscoin/syscoin": "Syscoin Core",
    "syscoin/zksync-os-server": "zkSYS server",
    "matter-labs/zksync-os-server": "ZKsync OS server",
    "syscoin/pali-wallet": "Pali",
    "syscoin/syscoin-bridge": "Syscoin Bridge app",
    "syscoin/go-ethereum": "NEVM",
    "syscoin/zksync-os": "zkSYS execution",
    "matter-labs/zksync-os": "ZKsync OS",
    "ethereum/go-ethereum": "Geth",
    "bitcoin/bitcoin": "Bitcoin Core",
    "syscoin/zksys-bridge": "zkSYS Bridge",
}

ROUTES = {
    "pulls": "pulls?state=all&sort=updated&direction=desc&per_page=6",
    "releases": "releases/latest",
}

INTERVAL = 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_activity (
    repo TEXT, route TEXT, last_checked INTEGER DEFAULT 0, last_success INTEGER DEFAULT 0,
    next_due INTEGER DEFAULT 0, lease_until INTEGER DEFAULT 0, failures INTEGER DEFAULT 0,
    problem TEXT DEFAULT '', items TEXT DEFAULT '[]', PRIMARY KEY (repo, route))
"""


def _title(value):
    if not isinstance(value, str) or len(value) > 512 or text_rules.SECRET.search(value) or text_rules.INLINE_SECRET.search(value):
        return ""
    if re.search(r"https?://|[<>\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", value, re.I):
        return ""
    value = " ".join(value.split())
    return value if len(value) <= 120 else value[:119] + "…"
