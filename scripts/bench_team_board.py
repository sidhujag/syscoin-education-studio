"""Offline Team board projection benchmark on disposable loopback PostgreSQL.

Set STUDIO_TEST_PG_URL and run python -m scripts.bench_team_board. A signed
test founder opens shared work. Additional placements and task receipts are
synthetic native rows with current seat pins, not signed load. Timings cover
read transactions and projections, excluding fixture setup, checks, JSON
serialization, auth, HTTP and rendering. Byte counts use compact UTF-8 JSON.
Percentiles use nearest rank. The initial read has no cache-flush guarantee.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from time import perf_counter

from studio import org_peer_access, org_peers, org_roster, org_store, org_team_board
from studio import peer_participation
from studio.agent_store import digest, encode
from studio.client_roster import _name_key
from tests.test_peer_placement import Placement


LANES = ("ready", "working", "attention", "review", "done")
DAY = org_store.DAY
_INSERT = """INSERT INTO org_peer_task_events
    (target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation,progress)
    VALUES(%s,%s,%s,%s,%s,%s,'','',%s,0,0,0,'',%s)"""


def stats(times):
    ordered = sorted(times)
    def percentile(p):
        return round(ordered[ceil(p * len(times)) - 1] * 1000, 3)
    return dict(n=len(times), p50_ms=percentile(.5), p95_ms=percentile(.95),
                samples_ms=[round(t * 1000, 3) for t in times])


def roster(team, n):
    # A ten-way reporting tree under the actual current independent founder.
    members = ["coordinator"] + [f"member-{i:032x}" for i in range(1, n)]
    with team.db() as db:
        rows = [(members[i], members[(i-1)//10], "studio",
                 "manager" if i*10+1 < n else "staff", f"Researcher {i}", "Reviewer",
                 "Global", "", "", team.now) for i in range(1, n)]
        db.executemany(org_roster._INSERT, rows)
        db.executemany(org_roster._RESERVE, ((_name_key(row[4]), None) for row in rows))
        db.executemany("""INSERT INTO org_arrivals
            (batch,identity,public_key,name,role,region,state,member,submitted,placed,reference,invite_hash,expires)
            VALUES(%s,%s,%s,%s,%s,%s,'placed',%s,%s,%s,%s,%s,%s)""",
            ((team.batch, digest(["id", m])[:32], digest(["key", m]), name, role, region, m,
              team.now, team.now, digest(["ref", m])[:32], digest(["invite", m]), team.now + DAY)
             for m, _, _, _, name, role, region, *_ in rows))
        placed = db.execute("""SELECT m.id FROM org_members m JOIN org_arrivals a ON m.id=a.member
            WHERE m.active=1 AND a.state='placed' AND a.batch=%s ORDER BY m.ordinal""", (team.batch,))
        assert [r[0] for r in placed] == members
    return members


def progress(blocked):
    report = dict(peer_participation.unknown_progress(), next_action="Check the build.",
                  blockers="Waiting on the package." if blocked else "")
    return encode(peer_participation.progress(report))


def seed(team, members, at):
    # One task per person. All timestamps tie to exercise the complete string
    # key at every page boundary, including differently sized numeric suffixes.
    tasks = {name: [] for name in LANES}
    with team.db() as db:
        scope = org_peer_access.Scope(db, at, "coordinator")
        board = org_peers.Board(scope)
        events = []
        for i, actor in enumerate(members):
            seat = scope.eligible_seat(actor)
            assert seat
            key = board.add(dict(kind="opportunity", title=f"Check build {i}",
                                 body="Find the missing package.", expected="Reproduction."))["id"]
            lane = LANES[i % len(LANES)]
            assignment = key, actor, seat.key, seat.name
            tasks[lane].append(assignment)
            events.append((*assignment, at, "volunteer", "Taking this.", None))
            if lane in ("working", "attention"):
                events.append((*assignment, at, "update", "Checking.", progress(lane == "attention")))
            elif lane in ("review", "done"):
                events.append((*assignment, at, "submit", "Reproduced.", None))
        db.executemany(_INSERT, events)
        db.execute("""UPDATE org_peer_entries SET state='closed',changed=%s,reason='Reviewed.'
            WHERE id=ANY(%s::bigint[])""", (at, [row[0] for row in tasks["done"]]))
        approve(db, at)
        db.execute("ANALYZE org_members, org_arrivals, org_peer_entries, org_peer_task_events")
    return tasks


def approve(db, at):
    # Link the coordinator's judgment to the actual generated submission ID.
    db.execute("""INSERT INTO org_peer_task_events
        (target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation)
        SELECT t.target,e.actor,e.seat,e.name,t.at,'approve',t.actor,t.seat,'Reviewed.',0,0,t.id,''
        FROM org_peer_task_events t JOIN org_peer_entries e ON e.id=t.target
        WHERE e.state='closed' AND e.changed=%s AND t.step='submit'""", (at,))


def archive(team, sample, size, at):
    # Retain complete approved tasks from yesterday for the same goal. The
    # original IDs of today's tasks stay fixed for a whole-response comparison.
    with team.db() as db:
        db.execute("""WITH copies AS (
            INSERT INTO org_peer_entries
                (goal,actor,seat,name,created,kind,target,audience,circle,details,state,title_key,reason,changed)
            SELECT goal,actor,seat,name,%s,kind,target,audience,circle,details,state,title_key,reason,%s
            FROM org_peer_entries CROSS JOIN generate_series(1,%s) WHERE id=%s RETURNING id)
            INSERT INTO org_peer_task_events
                (target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation)
            SELECT c.id,t.actor,t.seat,t.name,%s,t.step,'','',t.body,0,0,0,''
            FROM copies c CROSS JOIN org_peer_task_events t
            WHERE t.target=%s AND t.step IN ('volunteer','submit') ORDER BY c.id,t.id""",
            (at, at, size, sample, at, sample))
        approve(db, at)
        db.execute("ANALYZE org_peer_entries, org_peer_task_events")
        count, events = db.execute("""SELECT count(DISTINCT e.id),count(t.id)
            FROM org_peer_entries e JOIN org_peer_task_events t ON t.target=e.id
            WHERE e.changed=%s""", (at,)).fetchone()
        assert (count, events) == (size, 3 * size)


def read(db, day, **page):
    return org_team_board.read(db, day + DAY//2, day_start=day, day_end=day + DAY, **page)


def snapshot(team, day, **page):
    with org_store.database(team.path) as db:
        return read(db, day, **page)


def measure(team, day, samples, expected):
    times = []
    for _ in range(samples):
        start = perf_counter()
        result = snapshot(team, day)
        times.append(perf_counter() - start)
        assert result == expected
    return stats(times)


def pages(team, day, tasks, first):
    assert [lane["id"] for lane in first["lanes"]] == list(LANES)
    elapsed, sizes = [], []
    for lane in first["lanes"]:
        name = lane["id"]
        expected = sorted(((f"peer:{key}", [actor]) for key, actor, *_ in tasks[name]), reverse=True)
        offset = 0
        while True:
            assert lane["id"] == name and lane["count"] == len(expected)
            actual = [(card["key"], card["assignees"]) for card in lane["items"]]
            assert actual == expected[offset:offset + (12 if offset else 3)]
            offset += len(actual)
            assert bool(lane["before"]) == (offset < len(expected))
            if not lane["before"]:
                break
            start = perf_counter()
            result = snapshot(team, day, lane=name, before=lane["before"])
            elapsed.append(perf_counter() - start)
            sizes.append(len(org_store.compact(result).encode()))
            lane, = result["lanes"]
    return dict(latency=stats(elapsed) if elapsed else dict(n=0), max_bytes=max(sizes, default=0))


def update(db, selected, at, i):
    details = progress(i % 2 == 1)
    db.executemany(_INSERT, ((*row, at, "update", f"Round {i}", details) for row in selected))


def compete(team, day, tasks, previous, samples):
    # Each burst is one committed transaction. A reader already pinned by
    # revision must see the previous complete board even after that commit.
    selected = tasks["working"][:64]

    def burst(i):
        start = perf_counter()
        with team.db() as db:
            update(db, selected, day+i, i)
        return start, perf_counter()

    projections, writes = [], []
    overlap = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        for i in range(1, samples + 1):
            with org_store.database(team.path) as db:
                revision, = db.execute("SELECT revision FROM studio_workspace").fetchone()
                job = pool.submit(burst, i)
                start = perf_counter()
                result = read(db, day)
                end = perf_counter()
                began, done = job.result(timeout=30)
                projections.append(end - start)
                writes.append(done - began)
                overlap += int(start < done and began < end)
                assert result == previous and read(db, day) == previous
            assert team.path.revision() == revision + 1
            previous = snapshot(team, day)
            lanes = {lane["id"]: lane for lane in previous["lanes"]}
            counts = {name: len(rows) for name, rows in tasks.items()}
            if i % 2:
                counts["working"] -= len(selected)
                counts["attention"] += len(selected)
            assert {k: v["count"] for k, v in lanes.items()} == counts
            latest = lanes["attention" if i % 2 else "working"]["items"]
            assert [item["update"] for item in latest[:len(selected)]] == [f"Round {i}"] * min(3, len(selected))
    assert overlap
    return dict(changes_per_commit=len(selected), overlapping_intervals=overlap,
                pinned_projection=stats(projections), writer_transaction=stats(writes))


def run(n, samples):
    team = Placement()
    try:
        team.setUp()
        members = roster(team, n)
        day = (team.now // DAY + 2) * DAY
        tasks = seed(team, members, day)
        revision = team.path.revision()
        start = perf_counter()
        first = snapshot(team, day)
        initial = round((perf_counter() - start) * 1000, 3)
        base = measure(team, day, samples, first)
        assert team.path.revision() == revision
        archive(team, tasks["done"][0][0], 5*n, day-1)
        revision = team.path.revision()
        grown = measure(team, day, samples, first)
        continuation = pages(team, day, tasks, first)
        assert team.path.revision() == revision
        return dict(members=n, lane_counts={lane["id"]: lane["count"] for lane in first["lanes"]},
                    first_ms=initial, compact_bytes=len(org_store.compact(first).encode()),
                    warm=base, added_closed_tasks=5*n, with_history=grown, continuation=continuation,
                    concurrent=compete(team, day, tasks, first, samples))
    finally:
        team.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", choices=(10, 100, 1000), default=[10, 100, 1000])
    parser.add_argument("--samples", type=int, choices=(2, 10, 20, 40), default=20)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled.")
    for size in args.sizes:
        print(org_store.compact(run(size, args.samples)), flush=True)
