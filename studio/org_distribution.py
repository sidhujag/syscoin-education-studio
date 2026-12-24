"""Opt-in project publication. Trusted callers authenticate the owner and acting member.

No automatic destination discovery. An agent may ask for a project identity.
Custodian approval and the existing, scoped standing permissions are separate.
Network and filesystem operations always run outside workspace transactions.
"""
from hashlib import sha256
import json
import re
import time
from uuid import uuid4

from . import org_grants as grants, org_public as public, org_public_media as media
from . import org_public_support as support, org_store as store, project_channels as providers


class Handoff(ValueError):
    """Stop here. The named custodian must resolve the missing authority or evidence."""


_SCHEMA=(
    """CREATE TABLE IF NOT EXISTS org_channels(
        binding TEXT PRIMARY KEY, account TEXT NOT NULL, provider TEXT NOT NULL, handle TEXT NOT NULL,
        destination TEXT NOT NULL, uid TEXT NOT NULL,
        operator TEXT NOT NULL REFERENCES org_members(id), responder TEXT REFERENCES org_members(id),
        revision INTEGER NOT NULL, custodian TEXT, fee INTEGER, modes TEXT, state TEXT NOT NULL,
        provision_claim INTEGER,
        UNIQUE(account,revision))""",
    """CREATE TABLE IF NOT EXISTS org_channel_consent(
        binding TEXT REFERENCES org_channels(binding), parent TEXT, proof TEXT NOT NULL, expires INTEGER NOT NULL,
        PRIMARY KEY(binding,parent)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS org_channel_jobs(
        id INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES org_channels(binding),
        account TEXT NOT NULL, mode TEXT NOT NULL, author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id), grant_id INTEGER NOT NULL REFERENCES org_grants(id),
        grant_revision INTEGER NOT NULL, epoch INTEGER NOT NULL, created INTEGER NOT NULL, reviewed INTEGER,
        data TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, operation TEXT NOT NULL,
        state TEXT NOT NULL, claim INTEGER UNIQUE REFERENCES org_grant_claims(id),
        remote TEXT, media TEXT, polls INTEGER DEFAULT 0, attempted INTEGER, sent INTEGER, verified INTEGER,
        counters TEXT, closure TEXT, transfer TEXT UNIQUE,
        UNIQUE(account,remote))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_channel_once ON org_channel_jobs(operation)
        WHERE state NOT IN ('declined','held')""",
)
_ACTIONS={"provision":"publish","observe":"social_read","text":"publish","media":"publish",
          "reply":"publish","correct":"correct"}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_channels'").fetchone())


def _target(row,mode):
    return row["provider"]+":"+row["binding"]+":"+mode


def targets(db,now):
    """Named, revision-specific grants. An ordinary publishing grant cannot send a reply."""
    if not installed(db):
        return
    for row in db.execute("SELECT * FROM org_channels WHERE state IN ('allowed','ready')"):
        for mode in json.loads(row["modes"]):
            operator=row["responder"] if mode=="reply" else row["operator"]
            if not public._actor(db,operator):
                continue
            label=(f"{row['destination']} · @{row['handle']} ({row['uid']}) · {mode} · "
                   f"{operator} · v{row['revision']}")
            yield dict(action=_ACTIONS[mode],target=_target(row,mode),operator=operator,
                       minimum_micros=row["fee"],label=label),row["binding"]


def view(db):
    if not installed(db):
        return []
    return [dict(r,counters=json.loads(r["counters"]) if r["counters"] else None)
            for r in db.execute("""SELECT a.provider,a.handle,a.uid AS account_id,a.destination,a.operator,
              a.revision,a.state AS account_state,j.id,
              j.mode,j.state,j.author,j.reviewer,j.reviewed,j.attempted,j.sent,j.verified,j.counters,j.remote,j.media
              FROM org_channels a LEFT JOIN org_channel_jobs j ON a.binding=j.binding
              ORDER BY j.state IN ('unknown','sending','uploading','processing','checking') DESC,j.id DESC LIMIT 16""")]


def _require(condition,notice):
    if not condition:
        raise Handoff(notice)


def _role(db,actor):
    who=public._actor(db,actor)
    _require(who and who["parent_id"] and public._actor(db,who["parent_id"]),
             "Choose an active operator with a separate reviewer.")
    return who


def _check_story(db,now,actor,story):
    pin,frames,_=media._render(db,now,actor,story["project_id"],story["work_id"],story["language"])
    _require(pin==story and all(f["source"]==pin["source"] for f in frames),
             "Use a reviewed lesson with a single matching public source.")
    return " ".join(f["caption"] for f in frames)


def _facts(card):
    reference=support.library().resolve(card)
    _require(reference,"Choose a bundled reference for this explanation.")
    return reference[2][0]
