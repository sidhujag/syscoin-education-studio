"""The member doing the work and the Studio account funding it are separate.

Only trusted server paths use this identity. Their existing grants, leases and
spending checks remain authoritative. Nothing here belongs in a model packet.
"""
from dataclasses import dataclass
import re

from . import org_roster


def funding_sector(sector):
    """Translate only the vault lookup. Claims and receipts retain the department."""
    if type(sector) is not str:
        return None
    if sector in (*org_roster.SECTORS, "studio"):
        return sector
    # Newly named departments have no credential slot of their own.
    try:
        if org_roster.department(sector) == sector:
            return "studio"
    except ValueError:
        pass
    return None


@dataclass(frozen=True, slots=True)
class Member:
    actor: str
    sector: str

    def __post_init__(self):
        if (type(self.actor) is not str or not re.fullmatch(r"[a-z0-9_-]{1,100}", self.actor)
                or not funding_sector(self.sector)):
            raise ValueError("Invalid Studio member.")


def turn(db, key, actor, sector, model):
    """Resolve the actual claim, including a stopped team's authorized direct reply."""
    from . import org_arrival_mail
    if actor in org_arrival_mail.external(db):
        raise ValueError("This member uses an independent worker.")
    row = db.execute("""SELECT t.member_id,m.sector FROM org_turns t
        JOIN org_members m ON m.id=t.member_id JOIN org_control c ON c.epoch=t.epoch
        WHERE t.id=? AND t.status='preparing' AND NOT t.charged AND t.model=? AND m.active
        AND t.member_id=? AND m.sector=?""", (key, model, actor, sector)).fetchone()
    if not row:
        raise ValueError("Studio turn changed.")
    return Member(*row)


def credential(identity, for_sector):
    """Only the approved shared Studio route funds hosted work today."""
    if type(identity) is not Member:
        raise ValueError("Missing Studio member.")
    return for_sector(funding_sector(identity.sector))
