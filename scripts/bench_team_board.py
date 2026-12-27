"""Offline Team board projection benchmark on disposable loopback PostgreSQL.

Set STUDIO_TEST_PG_URL and run python -m scripts.bench_team_board. A signed
test founder opens shared work. Additional placements and task receipts are
synthetic native rows with current seat pins, not signed load. Timings cover
read transactions and projections, excluding fixture setup, checks, JSON
serialization, auth, HTTP and rendering. Byte counts use compact UTF-8 JSON.
With --dense, timings instead cover owner GET requests to the in-process
FastAPI service, including auth and serialization but excluding client JSON
parsing. First overview uses a reopened pool, not a flushed database cache.
Percentiles use nearest rank.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from math import ceil
from time import perf_counter

from studio import org_peer_access, org_peers, org_roster, org_store, org_team_board
from studio import peer_participation
from studio.agent_store import digest, encode
from studio.client_roster import _name_key
from tests.borrowed_fixture import borrow_fixture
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


def roster(team, n, *, departments=False):
    # A ten-way reporting tree under the actual current independent founder.
    members = ["coordinator"] + [f"member-{i:032x}" for i in range(1, n)]
    sectors = ["studio"]
    for i in range(1, n):
        parent = (i-1)//10
        sectors.append(f"Group {i}" if departments and parent == 0 else sectors[parent])
    with team.db() as db:
        rows = [(members[i], members[(i-1)//10], sectors[i],
                 "manager" if i*10+1 < n or departments and i <= 10 else "staff", f"Researcher {i}", "Reviewer",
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


@contextmanager
def placement():
    # A standalone benchmark has no TestResult to record cleanup failures.
    # Propagate them even when setup stops before the first request.
    with ExitStack() as cleanups:
        team = Placement()
        team.addCleanup = cleanups.callback
        team.setUp()
        yield team


def run(n, samples):
    with placement() as team:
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


def dense_report(i, blocked):
    body = (f"Sample {i:04d} · The clean build reproduced the missing package on both runners. "
            "I compared the lockfile, compiler flags and platform manifest, then reran the failing step "
            "against the documented versions. The checksum and log excerpt are ready for independent review.")
    status = dict(next_action="Rebuild and compare the signed manifest.", wake_reason="New build available.",
                  evidence_outstanding="Final runner logs.", blockers=f"Missing package for sample {i:04d}." if blocked else "",
                  intervention=dict(requested=blocked, when="Before the next release check." if blocked else ""))
    return org_store.clean(body, 300, "task update"), peer_participation.progress(status)


def dense_tasks(team, members, day):
    # Fill every overview slot and the entire next Attention page. The
    # coordinator reviews completed tasks and cannot approve their own work.
    tasks = {lane: [] for lane in LANES}
    with team.db() as db:
        scope = org_peer_access.Scope(db, day, "coordinator")
        board = org_peers.Board(scope)
        seats = [scope.eligible_seat(actor) for actor in members]
        reports = [dense_report(i, False) for i in range(len(members))]
        # All but one report blockers in the same second. A newer, unblocked
        # update changes the task clock without replacing that intervention.
        blocked = [dense_report(i, i < len(members)-1) for i in range(len(members))]
        for lane in LANES:
            for index in range(15 if lane == "attention" else 3):
                key = board.add(dict(kind="opportunity", title=f"Reproduce build {lane} {index}",
                                     body="Check the package across runners.", expected="Build logs."))["id"]
                tasks[lane].append(f"peer:{key}")
                workers = range(int(lane == "done"), len(members))
                db.executemany(_INSERT, ((key, members[i], seats[i].key, seats[i].name, day, "volunteer",
                                          reports[i][0] if lane == "ready" else "Taking this.", None)
                                         for i in workers))
                if lane == "ready":
                    continue
                step = "submit" if lane in ("review", "done") else "update"
                current = blocked if lane == "attention" else reports
                db.executemany(_INSERT, ((key, members[i], seats[i].key, seats[i].name,
                                          day + (2 if i == len(members)-1 else 1), step, current[i][0],
                                          encode(current[i][1]) if step == "update" else None)
                                         for i in workers))
                if lane == "done":
                    db.execute("""UPDATE org_peer_entries SET state='closed',changed=%s,reason='Reviewed.'
                        WHERE id=%s""", (day+3, key))
        approve(db, day+3)
        db.execute("ANALYZE org_members, org_arrivals, org_peer_entries, org_peer_task_events")
    return tasks


def owner_client(team):
    # Use the portal's normal owner session and a fresh service/pool for the
    # first request. Only the external identity verification is synthetic.
    from unittest.mock import patch
    from studio import cloud, cloud_identity
    from tests.independent_fixtures import ROOT
    from tests.native_pg_fixture import reopen_workspace
    from tests.test_vercel_http import VercelHTTP
    web = borrow_fixture(team, VercelHTTP())
    web.config = cloud.Config("https://portal.example.org", "fixture.apps.googleusercontent.com",
                              "owner@example.org", (), ROOT, "", deployment="fixture")
    web.service = cloud.Service(web.config, team.path.pool)
    web.enterContext(patch.object(cloud_identity, "_verify", side_effect=web.identity))
    web.client = web.open()
    web.login()
    pool = reopen_workspace(web, team.path).pool
    return web.open(cloud.Service(web.config, pool), web.client.cookies)


def http_read(client, params, samples=0):
    durations = []
    for i in range(samples+1):
        start = perf_counter()
        reply = client.get("/api/studio", params=params)
        durations.append(perf_counter() - start)
        assert reply.status_code == 200, (reply.status_code, reply.text[:160])
        assert len(reply.content) == int(reply.headers["content-length"])
        data = reply.json()
        data.pop("now")
        if not i:
            first, size = data, len(reply.content)
        else:
            assert first == data
    return first, dict(body_bytes=size, first_ms=round(durations[0]*1000, 3),
                       warm=stats(durations[1:]) if samples else dict(n=0))


def run_dense(n, samples):
    with placement() as team:
        day = (team.now // DAY + 2) * DAY
        members = roster(team, n, departments=True)
        tasks = dense_tasks(team, members, day)
        # Approved assignments are ordered by receipt, independently of
        # membership order and despite all approvals having the same clock.
        approved = {}
        with org_store.database(team.path) as db:
            for key in tasks["done"]:
                approved[key] = [row[0] for row in db.execute("""SELECT member FROM org_peer_task_events
                    WHERE target=%s AND step='approve' ORDER BY id DESC LIMIT 2""", (int(key.split(":")[1]),))]
        client = owner_client(team)
        query = dict(op="team-board", start=day, end=day+DAY)
        revision = team.path.revision()
        initial, overview = http_read(client, query, samples)
        attention = next(lane for lane in initial["lanes"] if lane["id"] == "attention")
        following, continuation = http_read(client, dict(query, lane="attention", before=attention["before"]), samples)
        assert [lane["id"] for lane in initial["lanes"]] == list(LANES)
        assert [lane["id"] for lane in following["lanes"]] == ["attention"]

        # A fixture regression budget for the complete serialized responses,
        # not a cap on authorized tasks, members, or detail.
        assert max(overview["body_bytes"], continuation["body_bytes"]) < 32 * 1024
        body, status = dense_report(n-2, True)
        for page, offset in ((initial, 0), (following, 3)):
            names = {"coordinator"}
            for lane in page["lanes"]:
                keys = sorted(tasks[lane["id"]], reverse=True)
                assert lane["count"] == len(keys) and lane.get("offset", 0) == offset
                assert [item["key"] for item in lane["items"]] == keys[offset:offset + (12 if offset else 3)]
                for item in lane["items"]:
                    closed = lane["id"] == "done"
                    assert item["assignee_count"] == n - int(closed)
                    # Studio plus up to ten departments, including those
                    # absent from both displayed assignees.
                    assert item["department_count"] == min(n, 11) - int(closed)
                    assert "commitments" not in item
                    assert len(set(item["assignees"])) == 2
                    assert item["assignees"] == (approved[item["key"]] if closed else members[:2])
                    names.update(item["assignees"])
                    if reporter := item.get("reporter"):
                        names.add(reporter)
                    if lane["id"] == "attention":
                        assert item["state"] == "blocked" and item["reporter"] == members[-2]
                        assert item["reported_at"] == day+1 and item["updated"] == day+2
                        assert item["update"] == body and item["blocker"] == status["blockers"]
                        assert item["next_action"] == status["next_action"]
                        assert item["help_requested"] and item["help_when"] == status["intervention"]["when"]
            assert set(page["names"]) == names

        # The owner worklog pages events. Reopen the exact task and compare
        # all current commitments, including every off-board body and report.
        key = attention["items"][0]["key"]
        params = dict(op="worklog", item=key)
        detail, worklog = http_read(client, params)
        older, history = http_read(client, dict(params, before=detail["before"]))
        assert detail["card"]["key"] == key and detail["card"]["assignees"] == members
        assert detail["card"] == older["card"] and detail["commitments"] == older["commitments"]
        people = {row["member"]: row for row in detail["commitments"]}
        assert len(people) == len(detail["commitments"]) == n
        for i, member in enumerate(members):
            row = people[member]
            assert (row["body"], row["progress"]) == dense_report(i, i < n-1)
        assert len(detail["events"]) == 16 and len(older["events"]) == min(16, 2*n-16)
        assert detail["events"][-1]["id"] > older["events"][0]["id"]
        assert team.path.revision() == revision
        return dict(members=n, overview=overview, continuation=continuation, worklog=worklog, older=history,
                    overview_names=len(initial["names"]), worklog_commitments=len(people))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", choices=(10, 100, 1000), default=[10, 100, 1000])
    parser.add_argument("--samples", type=int, choices=(2, 6, 10, 20, 40), default=20)
    parser.add_argument("--dense", action="store_true", help="Measure 27 shared tasks over local HTTP.")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled.")
    benchmark = run_dense if args.dense else run
    for size in args.sizes:
        print(org_store.compact(benchmark(size, args.samples)), flush=True)
