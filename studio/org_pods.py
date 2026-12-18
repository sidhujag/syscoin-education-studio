"""Per-member preferences shared by text, private calls and Meet.

A roster ID owns its existing profile, memory, contacts and reviewed model
selection. Only deviations from its first-use defaults require new storage.
Reads, including old workspaces, never start a worker or write a row.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Callable

from . import cloud_sponsor, org_store as store


VOICES = ("marin","ash","stone","shimmer","ballad","quartz","cinder","verse",
          "coral","delta","willow","echo","alloy","shida","ripple","beacon","sage","cedar")
_SCHEMA = """CREATE TABLE IF NOT EXISTS org_pod_settings(
    actor TEXT PRIMARY KEY REFERENCES org_members(id), revision INTEGER NOT NULL,
    voice TEXT NOT NULL, recall INTEGER NOT NULL CHECK(recall IN (3,6))) WITHOUT ROWID"""


def default_voice(actor):
    # Keep the initial voice of every existing member.
    return VOICES[int(sha256(actor.encode()).hexdigest()[:8],16)%len(VOICES)]


@dataclass(frozen=True, slots=True)
class Settings:
    actor: str
    revision: int = 0
    voice: str = ""
    recall: int = 6

    @property
    def speaker(self):
        return self.voice or default_voice(self.actor)

    def view(self):
        return dict(member=self.actor,revision=self.revision,voice=self.voice,
                    recall=self.recall,default_voice=default_voice(self.actor),voices=list(VOICES))


def settings(db,actor):
    """Read under the caller's current member or previous receipt check."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_pod_settings'").fetchone():
        row=db.execute("SELECT revision,voice,recall FROM org_pod_settings WHERE actor=?",(actor,)).fetchone()
        if row:
            return Settings(actor,*row)
    return Settings(actor)


def preferences(db,actor):
    """Only for the authenticated owner's one-person profile."""
    if db.execute("""SELECT 1 FROM org_members m WHERE m.id=? AND m.active
        AND NOT EXISTS (SELECT 1 FROM org_reading r WHERE r.member_id=m.id)""",(actor,)).fetchone():
        return settings(db,actor)


def configure(db,actor,*,revision,voice,recall):
    """Compare-and-set within the caller's workspace transaction. No scheduling effects."""
    if (type(actor) is not str or type(revision) is not int or revision<0 or
            type(voice) is not str or (voice and voice not in VOICES) or
            type(recall) is not int or recall not in (3,6)):
        raise ValueError("Choose a member, voice and memory preference.")
    old=preferences(db,actor)
    if old is None or old.revision!=revision:
        raise store.Conflict("Open the current member profile before changing preferences.")
    db.execute(_SCHEMA)
    db.execute("""INSERT INTO org_pod_settings(actor,revision,voice,recall) VALUES(?,?,?,?)
        ON CONFLICT(actor) DO UPDATE SET revision=excluded.revision,voice=excluded.voice,recall=excluded.recall""",
        (actor,revision+1,voice,recall))
    return Settings(actor,revision+1,voice,recall)


@dataclass(frozen=True, slots=True)
class Pod:
    """One member on a shared executor. Discard after a turn, including its tools.

    The durable roster and settings supply identity on the next wake. Neither
    the mutable worker pool nor a connection key is handed to the model.
    """
    identity: cloud_sponsor.Member
    turn: int
    model: str
    request: Callable = field(repr=False)
    notes: Callable = field(repr=False)

    def current_member(self,db):
        member=store.member(db,self.identity.actor)
        if member["sector"]!=self.identity.sector:
            raise store.Conflict("Member assignment changed.")
        return member


def open_turn(db,swarm,key,actor,sector,model,clock,*,profile=None):
    """Open from a reserved turn only. All further requests retain the original member."""
    identity=cloud_sponsor.turn(db,key,actor,sector,model)
    def request(step):
        from . import org_runtime
        provider=org_runtime.api_request(swarm,identity,key=step,clock=clock)
        if profile is not None:
            from . import org_primary
            if isinstance(profile,org_primary.Selection):
                return org_primary.Request(provider,profile,identity.sector)
        return provider
    def notes():
        records=getattr(swarm,"org_private_records",None)
        if records is None:
            return None
        from . import org_private_records
        return org_private_records.notes_for(records,identity.actor)
    return Pod(identity,key,model,request,notes)
