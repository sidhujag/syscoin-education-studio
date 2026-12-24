"""One ordinary, metered coordinator turn to review the active team's placements."""

from . import org_roster
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json

from . import org_store as store


def _active(db):
    # Older local workspaces don't require the hosted enrollment dependencies.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_assembly'").fetchone():
        return
    from . import cloud_assembly
    row = cloud_assembly.current(db)
    if not row or row["state"] != "active":
        return
    if db.execute("""SELECT 1 FROM org_control c JOIN org_members m ON m.id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator')
            WHERE c.enabled AND c.staffing AND m.active AND m.rank='coordinator'
            AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""").fetchone():
        return row


def available(db):
    return _active(db) is not None


def request(db, now):
    """Coalesce explicit requests within a run. Stop cancels an unsent request."""
    row = _active(db)
    if not row:
        return False
    db.execute("UPDATE org_assembly SET reorganize=? WHERE batch=?",
               (store.settings(db)["epoch"]+1, row["batch"]))
    return True


def _last(db, batch):
    # An invitation may be accepted after a later invitation was reviewed.
    # Only the exact set sent on the last attempt has consumed its wake.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_assembly_reviews'").fetchone():
        row = db.execute("SELECT turn,offered FROM org_assembly_reviews WHERE batch=?", (batch,)).fetchone()
        if row:
            return row["turn"], json.loads(row["offered"])
    return None, []


def candidate(db, swarm, now, ctl, unavailable):
    if org_roster.coordinator(db) not in unavailable and ctl["enabled"] and ctl["staffing"]:
        return review(db, org_roster.coordinator(db), now)


def _packet(db, batch, now):
    from . import org_formation, org_peer_access as access, org_shared_work
    try:
        offer = org_formation._snapshot(db, batch, now, True)
        if access.installed(db) and org_shared_work.access(db)["enabled"]:
            from . import org_peer_placement
            # A later chart turn starts with no chat history. Resolve the same
            # current role requests and review evidence used by a signed founder.
            # Keep team-only text out and recheck the result at dispatch and commit.
            org_peer_placement._signals(access.Scope(db, now, org_roster.coordinator(db)), offer, True)
        return offer.packet
    except ValueError:
        return None


def review(db, actor, now):
    if actor != org_roster.coordinator(db) or not (row := _active(db)):
        return
    if db.execute("""SELECT 1 FROM org_events WHERE peer_id=? AND unread
            UNION ALL SELECT 1 FROM org_turns WHERE member_id=? AND status IN ('preparing','working')
            LIMIT 1""", (actor, actor)).fetchone():
        return
    batch = row["batch"]
    pending = [r[0] for r in db.execute("""SELECT id FROM org_arrivals
        WHERE batch=? AND sponsor='' AND state='submitted' ORDER BY id""", (batch,))]
    epoch = store.settings(db)["epoch"]
    prior, offered = _last(db, batch)
    if row["reorganize"] != epoch+1 and not set(pending).difference(offered):
        return
    if data := _packet(db, batch, now):
        return Review(batch, epoch, row["reorganize"], prior, pending, data)


@dataclass
class Review:
    actor = org_roster.coordinator(db)
    title = "Team review"
    output_tokens = 12000
    batch: str
    epoch: int
    requested: int
    prior: int | None
    pending: list
    data: dict
    key: int | None = None

    def current(self, db, swarm, who, now):
        row = _active(db)
        if (not row or who["id"] != self.actor or row["batch"] != self.batch
                or store.settings(db)["epoch"] != self.epoch
                or row["reorganize"] != (self.requested if self.key is None else 0)
                or _last(db, self.batch)[0] != (self.prior if self.key is None else self.key)):
            return False
        return _packet(db, self.batch, now) == self.data

    def claim(self, db, swarm, actor, now, key):
        # The scheduler makes this write in the same transaction as the charge.
        if (self.key is not None or actor != self.actor
                or not db.execute("""SELECT 1 FROM org_turns WHERE id=? AND member_id=? AND epoch=?
                    AND status='preparing' AND NOT charged AND deadline>?
                    AND NOT EXISTS(SELECT 1 FROM org_events WHERE peer_id=? AND unread)""",
                    (key, actor, self.epoch, now, actor)).fetchone()
                or not self.current(db, swarm, store.member(db, actor), now)):
            return False
        db.execute("""CREATE TABLE IF NOT EXISTS org_assembly_reviews(
            batch TEXT PRIMARY KEY, turn INTEGER NOT NULL, offered TEXT NOT NULL)""")
        db.execute("""INSERT INTO org_assembly_reviews VALUES(?,?,?)
            ON CONFLICT(batch) DO UPDATE SET turn=excluded.turn,offered=excluded.offered""",
            (self.batch, key, store.compact(self.pending)))
        db.execute("UPDATE org_assembly SET reorganize=0,considered=max(considered,?) WHERE batch=?",
                   (max(self.pending, default=0), self.batch))
        self.key = key
        return True

    def request(self, who, now):
        from . import org_formation, org_peer_placement
        # Keep the full snapshot for revalidation, even if a large roster
        # needs shorter excerpts for inference.
        packet = dict(at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
                      you={k:who[k] for k in ("id", "name", "role", "rank", "region")},
                      messages=[], **deepcopy(org_peer_placement._brief(self.data)))
        instructions = org_formation.INSTRUCTIONS + (
            "\nYou may keep or change each current member's role, sector and reporting line. "
            "Consider current role requests and manager feedback in task_work. Volunteering "
            "alone does not request a move. A manager's approval is distinct from independent use. "
            "Excerpts are incomplete. Never infer omitted details.")
        return packet, org_formation._schema(self.data), instructions

    def finish(self, db, who, context, now, result):
        from . import org_formation
        if (self.key is None or not self.current(db, None, who, now)
                or not db.execute("""SELECT 1 FROM org_turns WHERE id=? AND member_id=? AND epoch=?
                    AND status='working' AND charged AND deadline>?""",
                    (self.key, self.actor, self.epoch, now)).fetchone()):
            raise store.Conflict("The team changed during this review.")
        self.key = None
        try:
            outcome = org_formation.apply(db, self.batch, now, result, reorganize=True)
        except ValueError:
            store.event(db, now, self.actor, "blocked", self.title,
                        "The placements could not be applied. The team is unchanged.")
            return
        store.event(db, now, self.actor, "progress", self.title,
                    f"Placed {outcome['placed']}. Deferred {outcome['declined']}. "
                    f"Changed assignments or reporting lines for {len(outcome['changed'])}.")
