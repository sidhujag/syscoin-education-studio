"""Rehearse the developer mission with 42 encrypted slots on disposable loopback PostgreSQL."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path

from scripts import team_pilot as pilot
from studio.agent import Agent
from studio.agent_cloud import Fleet
from studio import org_store


def _roster(root):
    with org_store.database(root / "team.sqlite") as db:
        return dict(db.execute("SELECT id,name FROM org_members WHERE active=1"))


def _prepare(root, profiles):
    # Normal setup migrates and associates just the handoff participants.
    # Give every other member a personal store, without extending their authority.
    pilot.setup(root, 96, profiles=profiles)
    participants = set(pilot._read(root / "objective.json")["roster"]) | {pilot.LEAD}
    for actor in sorted(_roster(root).keys() - participants):
        Agent.migrate(profiles(actor), root / "team.sqlite", actor)


def _snapshot(root, profiles):
    """Reopen each personal store. Keep the identity map on this host."""
    identities = {}
    for actor, name in _roster(root).items():
        agent = Agent(profiles(actor))
        if (agent.actor, agent.name) != (actor, name):
            raise ValueError("A personal slot does not match its original Studio member.")
        identities[actor] = agent.identity
    if len(identities) != 42 or len(set(identities.values())) != 42 or (root / "people").exists():
        raise ValueError("Expected all 42 separate profiles with no local fallback.")
    with org_store.database(root / "team.sqlite") as db:
        grants = dict(db.execute("SELECT actor,identity FROM org_portable_access"))
        relay = list(map(tuple, db.execute("SELECT operation,event FROM org_portable_relay ORDER BY event")))
    participants = set(pilot._read(root / "objective.json")["roster"]) | {pilot.LEAD}
    if grants != {a: identities[a] for a in participants}:
        raise ValueError("The relay associates only the original participating members.")
    return identities, relay


def _proof(root, phases):
    first, complete, again = phases
    if [j["state"] for j in first["jobs"]] != ["verified", "rejected"]:
        raise ValueError("Expected the initial observation and failed parser attempt.")
    jobs = complete["jobs"]
    if (complete["state"] != "verified" or len(jobs) != 7 or jobs[:2] != first["jobs"]
            or jobs[2]["method"] != "compare" or jobs[2]["state"] != "verified"):
        raise ValueError("The fresh coordinator did not finish from the original failed attempt.")
    rejected = jobs[1]
    original = pilot._input(root, rejected)
    if rejected["method"] != "decimal-only" or len(original["failures"]) != 3:
        raise ValueError("The original negative evidence is missing.")
    operations = {j["operation"] for j in jobs}
    if (complete != again or pilot._read(root / "report.json") != again or len(operations) != len(jobs)
            or {p.name for p in (root / "jobs").iterdir()} != operations):
        raise ValueError("Reopening the completed mission changed the jobs or report.")
    return dict(state=complete["state"], first_steps=len(first["jobs"]), jobs=len(jobs),
                rejected=rejected["method"], missed=len(original["failures"]), evidence=rejected["evidence"],
                total_calls=complete["total_calls"], peak_bound=complete["peak_bound"], budget=complete["budget"],
                new_jobs_on_resume=0, report=str(root / "report.json"))


def run(directory):
    """One disposable host. Each phase closes its pool before the next one starts."""
    from tests.pg_fixture import pg_pool
    from studio.pg_store import Pool

    root = Path(directory).resolve()
    key = os.urandom(32)
    phases, snapshots, revisions = [], [], []
    with pg_pool() as fixture:
        with fixture.connection() as pg:
            schema = pg.execute("SELECT current_schema()").fetchone()[0]
        for phase in ("start", "finish", "reopen"):
            with closing(Pool(os.environ["STUDIO_TEST_PG_URL"], schema=schema)) as pool:
                profiles = Fleet(pool, key).slot
                if phase == "start":
                    _prepare(root, profiles)
                phases.append(pilot.run(root, resume=True, steps=2 if phase == "start" else None,
                                        profiles=profiles))
                snapshots.append(_snapshot(root, profiles))
                with pool.connection() as pg:
                    revisions.append(dict(pg.execute("SELECT slot,revision FROM agent_snapshots")))
        initial, complete, replay = snapshots
        if (initial[0] != complete[0] or complete != replay or len(complete[1]) != 6 * len(phases[1]["jobs"])
                or any(len(rows) != 42 for rows in revisions) or revisions[1] != revisions[2]):
            raise ValueError("Recheck persistent identities, encrypted revisions and handoff receipts.")
        return dict(_proof(root, phases), profiles=len(complete[0]), relay_receipts=len(complete[1]),
                    pools=len(phases), same_identities=True, local_profiles=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not os.getenv("STUDIO_TEST_PG_URL"):
        parser.error("Set STUDIO_TEST_PG_URL to a disposable PostgreSQL server on loopback.")
    print(json.dumps(run(args.directory), indent=2))
