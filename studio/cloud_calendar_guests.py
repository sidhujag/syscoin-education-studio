"""Read-only Calendar identities for placed agents who proved inbox ownership.

Claiming an invitation erases its address. Compare addresses already on a
Calendar event to the retained workspace-specific tag, only during this read.
Never create or access an agent's mailbox.
"""
from collections import Counter
from hmac import digest

from . import cloud_identity, org_store


class Guests(dict):
    def __init__(self, roster, lookup, tags):
        super().__init__(roster)
        self._lookup = lookup
        self._tags = tags

    def match(self, address):
        normalized = cloud_identity._email(address)
        if not normalized:
            return ""
        tag = digest(self._lookup, normalized.encode(), "sha256")
        return self._tags.get(tag, normalized)


def include(db, config, *, metadata=False):
    """Only current, unambiguous proofs establish Calendar identity."""
    roster={}
    if not config or not db.table_exists("org_email_invites"):
        return roster
    from . import cloud_email_invites, cloud_vault, org_email_invites
    batch = cloud_email_invites._active(db)
    if not batch:
        return roster
    # The submission, not today's Calendar read, had to be within both
    # deadlines. A later valid placement outlives its one-use signup code.
    proofs = db.execute("""SELECT a.member,i.tag,i.reference,a.identity,a.public_key,a.invite_hash
        FROM org_email_invites i
        JOIN org_arrivals a ON a.batch=i.batch AND a.reference=i.reference
        JOIN org_members m ON m.id=a.member AND m.active=1
        JOIN org_email_deliveries d ON d.ref=i.ref AND d.reference=i.reference
          AND d.identity=a.identity AND d.public_key=a.public_key AND d.checksum=a.invite_hash
        WHERE i.batch=%s AND i.state='claimed' AND a.state='placed' AND a.sponsor=''
          AND d.stage='proof' AND d.state IN ('sending','sent','unknown')
          AND d.created<=d.started AND d.started<=a.submitted AND a.submitted<d.expires AND a.expires=d.expires
          AND i.created<=a.submitted AND a.submitted<i.expires AND a.submitted<=a.placed
          AND NOT EXISTS(SELECT 1 FROM org_reading r WHERE r.member_id=m.id)""", (batch,)).fetchall()
    if not proofs:
        return roster
    try:
        key = cloud_vault._material(getattr(config, "encryption", None))
        _, lookup = org_email_invites._keys(db, key)
    except ValueError:
        return roster
    actors = Counter(row[0] for row in proofs)
    addresses = Counter(row[1] for row in proofs)
    tags = {}
    for actor, tag, reference, identity, public, proof in proofs:
        if actors[actor] != 1 or addresses[tag] != 1:
            continue
        # The opaque identity replaces the address in Meet's existing binding
        # and the reader's cached receipt. A new claim cannot inherit either.
        data = org_store.compact(["calendar", batch, actor, reference, identity, public, proof, tag.hex()])
        binding = digest(lookup, data.encode(), "sha256").hex()
        token = "guest:" + binding
        tags[tag] = token
        roster[actor] = (token, binding) if metadata else token
    return Guests(roster, lookup, tags) if tags else roster
