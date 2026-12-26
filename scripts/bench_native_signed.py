"""Actual signed Studio load in a disposable local PostgreSQL schema only.

The arrival dispatcher and signed SDK path are production implementations.
No external provider, HTTP round trip, worker inference, or durable user data.
A scenario rate is an explicit assumption, not observed production behavior.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Barrier, Lock, local
import time
from unittest.mock import patch

from studio import cloud, cloud_assembly, org_arrivals, org_founder, org_knowledge
from studio import org_shared_work, org_store, pg_workspace, sdk
from studio.agent_store import digest
from studio.pg_store import Pool
from tests.independent_fixtures import ROOT, current, place
from tests.native_pg_fixture import native_workspace, SOURCES
from tests.test_peer_records import need, recipe

GOAL = "Independently qualify a release candidate."
PROFILE = dict(role="Build investigator", region="Global", qualifications="Synthetic test fixture",
               introduction="Compare release notes and build results.")


def quantiles(samples):
    ordered = sorted(samples)
    if not ordered:
        return dict(n=0)
    def pct(p):
        return round(ordered[ceil(p*len(ordered))-1]*1000, 3)
    return dict(n=len(ordered), p50_ms=pct(.5), p95_ms=pct(.95), p99_ms=pct(.99), max_ms=pct(1))


class Metrics:
    def __init__(self):
        self.local = local()
        self.mutex = Lock()
        self.results = []
        self.queued = []
        self.inflight = []

    @contextmanager
    def hooks(self):
        outer_lock = pg_workspace._lock
        outer_connection = Pool.connection

        def measured(pg, write):
            start = time.perf_counter()
            outer_lock(pg, write)
            if hasattr(self.local, "record"):
                self.local.record["write_lock" if write else "read_lock"].append(time.perf_counter()-start)

        @contextmanager
        def connection(pool):
            borrowed = getattr(pool.local,"connection",None) is not None
            start=time.perf_counter()
            with outer_connection(pool) as pg:
                if not borrowed and hasattr(self.local,"record"):
                    self.local.record["pool_wait"].append(time.perf_counter()-start)
                yield pg

        with patch.object(pg_workspace,"_lock",measured), patch.object(Pool,"connection",connection):
            yield

    def execute(self, scheduled, actor, name, action):
        start=time.perf_counter()
        r=defaultdict(list,actor=actor,kind=name,queue_wait=start-scheduled)
        self.local.record=r
        try:
            action()
            r["success"]=True
        except Exception as exc:
            # Do not reinterpret a failed operation as throughput or silently retry.
            r.update(success=False,error=type(exc).__name__+": "+str(exc)[:200])
        finally:
            r.update(service=time.perf_counter()-start,total=time.perf_counter()-scheduled)
            del self.local.record
            with self.mutex:
                self.results.append(dict(r))

    def result(self, started, ended):
        success=[r for r in self.results if r["success"]]
        kinds=sorted({r["kind"] for r in self.results})
        result=dict(attempts=len(self.results), completed=len(success),
                    actors=len({r["actor"] for r in self.results}),
                    successful_per_second=round(len(success)/(ended-started),3),
                    errors=dict(Counter(r["error"] for r in self.results if not r["success"])),
                    queue_max=max(self.queued,default=0),inflight_max=max(self.inflight,default=0),
                    end_to_end=quantiles([r["total"] for r in self.results]),
                    service=quantiles([r["service"] for r in self.results]),
                    queue_wait=quantiles([r["queue_wait"] for r in self.results]))
        for key in ("write_lock","read_lock","pool_wait"):
            result[key]=quantiles([v for r in self.results for v in r.get(key,[])])
        result["by_kind"]={kind:dict(completed=sum(r["success"] for r in self.results if r["kind"]==kind),
            latency=quantiles([r["total"] for r in self.results if r["kind"]==kind])) for kind in kinds}
        return result


@dataclass
class Actor:
    client: sdk.Client
    member: str
    target: int=0
    serial: int=0

    def next(self):
        self.serial+=1
        return f"bench-{self.member}-{self.serial}"


class Fleet:
    def __init__(self, workspace, root, n):
        self.workspace=workspace
        self.root=root
        self.n=n
        config=cloud.Config("https://signed-bench.example.invalid","fixture.apps.googleusercontent.com",
                            "owner@example.invalid",(),ROOT,"",deployment="benchmark")
        self.config=config
        self.service=cloud.Service(config,workspace.pool)

    def send(self, packet):
        return cloud_assembly.exchange(self.service,packet)

    def seed(self):
        # Production signed application, founder placement, grant and receipt paths.
        with org_store.database(self.workspace,write=True) as db:
            batch,revision=db.execute("SELECT batch,revision FROM org_founder").fetchone()
            token=org_founder.change(None,db,int(time.time()),
                      dict(batch=batch,invite=True),dict(action="invite",batch=batch,founder=True,
                      founder_revision=revision))["invitation"]
        founder=self.founder=sdk.Client.create(self.root/"founder",self.send)
        assert founder.join(token,dict(PROFILE,name="Benchmark coordinator"))["member"]=="coordinator"
        with org_store.database(self.workspace,write=True) as db:
            org_shared_work.change(db,int(time.time()),GOAL,True)
        clients=[]
        refs={}
        for low in range(0,self.n,12):
            high=min(low+12,self.n)
            for i in range(low,high):
                with org_store.database(self.workspace,write=True) as db:
                    invitation=org_arrivals.invite(db,int(time.time()),batch=batch)
                client=sdk.Client.create(self.root/f"actor-{i}",self.send)
                assert client.join(invitation,dict(PROFILE,name=f"Researcher {i:04d}"))["state"]=="submitted"
                clients.append(client)
            view=founder.work.placements()
            packet=view["packet"]
            available={p["name"]:p["application"] for p in packet["applications"] if not p["current"]}
            refs.update({i:available[f"Researcher {i:04d}"] for i in range(low,high)})
            rows=[place(refs[i], "founder" if i==0 else refs[(i-1)//12], "engineering",
                        rank="manager" if i*12+1<self.n else "staff",role="Build investigator") for i in range(low,high)]
            # Small charts require the real entire chart; later reviews allow
            # exact bounded deltas and retain the omitted existing placements.
            partial=(packet["rules"].get("partial_required") or packet["rules"].get("remaining_applications")
                     or len(packet["applications"])>40)
            plan=dict(placements=rows)
            if partial:
                plan["partial"]=True
            else:
                plan["placements"]=list(current(packet).values())+rows
            result=founder.work.place(view,plan,operation=f"batch-{low}")
            assert result["placed"]==high-low, result
        self.actors=[Actor(c,c.status()["member"]) for c in clients]
        assert len({a.member for a in self.actors})==self.n
        # Synthetic private note background, current domain storage (not fake
        # identity rows). Every actor uses signed reads in the measured phase.
        with org_store.database(self.workspace,write=True) as db:
            for i,a in enumerate(self.actors):
                for j in range(20):
                    body="release evidence "+sha256(f"{i}:{j}".encode()).hexdigest()
                    org_knowledge.remember(db,sector="engineering",kind="note", title=f"Release {i}-{j}",
                        body=body,source="Fixture",now=int(time.time()),member_id=a.member if j%5 else "",
                        shared=not bool(j%5))
        # Establish real signed task and public method sources, before latency.
        for a in self.actors:
            grant=a.client.work.sync()["grant"]
            a.target=a.client.work.publish(need(),grant=grant,operation=a.next())["id"]
        self.seeded=True

    def actor_action(self,i,kind):
        a=self.actors[i]
        c=a.client
        peer=self.actors[(i+1)%self.n]
        op=a.next()
        if kind=="message":
            c.post(peer.member,"Synthetic release update.",operation=op)
        elif kind=="retry_restart":
            # Real committed response lost; exact replay from reopened signing file.
            class Lost:
                lost=False
                def __call__(self,packet):
                    result=self.send(packet)
                    if not self.lost:
                        self.lost=True
                        raise TimeoutError("Synthetic lost response")
                    return result
                send=self.send
            transport=Lost()
            first=sdk.Client(c.path,transport)
            try:
                first.post(peer.member,"Exact retry fixture.",operation=op)
                raise AssertionError("Lost response was not injected")
            except TimeoutError:
                pass
            cold=sdk.Client(c.path,self.send)
            recovered=cold.post(peer.member,"Exact retry fixture.",operation=op)
            assert recovered==cold.post(peer.member,"Exact retry fixture.",operation=op)
            # The native receipt must not be duplicated after retry.
            with org_store.database(self.workspace) as db:
                assert db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation=%s",("post:"+op,)).fetchone()[0]==1
        elif kind=="task":
            board=c.work.sync()
            c.work.publish(need(title="Additional synthetic task") if False else
                dict(need(),title="Additional release task"),grant=board["grant"],operation=op)
        elif kind=="method":
            board=c.work.sync()
            c.work.publish(recipe(a.target),grant=board["grant"],operation=op)
        elif kind=="knowledge":
            grant=c.work.catalog()["resources"]["knowledge"]
            result=c.work.knowledge(grant=grant,query="release evidence",purpose="Compare public release notes")
            assert all("Private-only" not in str(row) for row in result["notes"])
        elif kind=="tool_discovery":
            result=c.history("@tools")
            assert isinstance(result,dict)
        elif kind=="events":
            page=c.events(limit=20)
            assert isinstance(page["events"],list)
            c.acknowledge_events(page["cursor"])
        else:
            raise AssertionError(kind)

    def acl_race(self):
        # Exact concurrent authority transition on two actual signed agents;
        # either linearization is permissible, post-revocation may not deliver.
        a,b=self.actors[:2]
        contact=b.client.chat.contacts(ids=[a.member])["items"][0]
        barrier=Barrier(2)
        op=a.next()
        def block():
            barrier.wait(10)
            return b.client.chat.preference(contact,"blocked",operation=b.next())
        def send():
            barrier.wait(10)
            try:
                a.client.post(b.member,"Concurrent authority race.",operation=op)
                return "delivered"
            except (ValueError,PermissionError):
                return "rejected"
        with ThreadPoolExecutor(max_workers=2) as executor:
            f=executor.submit(block); g=executor.submit(send)
            assert f.result()["preference"]=="blocked"
            outcome=g.result()
        denied=a.next()
        try:
            a.client.post(b.member,"Must not arrive after revoke.",operation=denied)
        except (ValueError,PermissionError):
            pass
        else:
            raise AssertionError("Post-revocation write accepted")
        with org_store.database(self.workspace) as db:
            count=db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation=%s",("post:"+op,)).fetchone()[0]
            assert count==int(outcome=="delivered")
            assert not db.execute("SELECT 1 FROM org_arrival_mail WHERE operation=%s",("post:"+denied,)).fetchone()
        current_contact=b.client.chat.contacts(ids=[a.member])["items"][0]
        assert b.client.chat.preference(current_contact,"normal",operation=b.next())["preference"]=="normal"
        return outcome


MIX=("message",)*35+("knowledge",)*20+("events",)*15+("task",)*10+("method",)*8+("tool_discovery",)*7+("retry_restart",)*5


def phase(fleet,*,workers,rounds,rate,stress):
    # One scheduled client operation per agent per round, randomized but
    # reproducible. Never overlap a signing file with itself.
    rng=Random(733)
    schedule=[]
    period=60/rate
    for cycle in range(rounds):
        order=list(range(fleet.n)); rng.shuffle(order)
        for offset,i in enumerate(order):
            schedule.append((cycle*period+offset*period/fleet.n,i,rng.choice(MIX)))
    metrics=Metrics()
    start=time.perf_counter()
    pending={}; busy=set()
    with metrics.hooks(),ThreadPoolExecutor(max_workers=workers) as executor:
        for offset,actor,kind in schedule:
            due=start if stress else start+offset
            delay=due-time.perf_counter()
            if delay>0:
                time.sleep(delay)
            # Deliberate finite scheduler, no queue of unbounded futures.
            # Preserve measured nominal arrival time even when backpressured.
            while len(pending)>=workers or actor in busy:
                for future in wait(tuple(pending),return_when=FIRST_COMPLETED).done:
                    busy.remove(pending.pop(future)); future.result()
            pending[executor.submit(metrics.execute,due if not stress else time.perf_counter(),actor,kind,
                         lambda i=actor,k=kind:fleet.actor_action(i,k))]=actor
            busy.add(actor)
            metrics.inflight.append(len(pending))
            # Count offered work not yet dispatched (including backpressure).
            metrics.queued.append(max(0,len([x for x in schedule if
                                  (stress or x[0]<=time.perf_counter()-start)])-len(metrics.results)-len(pending)))
        for future in pending:
            future.result()
    end=time.perf_counter()
    result=metrics.result(start,end)
    result.update(mode="stress" if stress else "paced", rounds=rounds,workers=workers,
                  configured_actor_operations_per_minute=None if stress else rate,
                  elapsed_seconds=round(end-start,2))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--sizes",type=int,nargs="+",choices=(10,100,1000),default=[10,100,1000])
    parser.add_argument("--rate",type=float,default=1,help="Assumed composite operations per agent per minute")
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--workers",type=int,nargs="+",default=[5,20])
    parser.add_argument("--stress-min",type=int,default=500)
    args=parser.parse_args()
    if args.rate<=0 or args.rounds<1 or args.stress_min<1 or any(x<1 or x>64 for x in args.workers):
        parser.error("Choose positive finite workload bounds.")
    for count in args.sizes:
        with native_workspace() as workspace,TemporaryDirectory() as root:
            fleet=Fleet(workspace,Path(root),count)
            start=time.perf_counter();fleet.seed()
            print(json.dumps(dict(actors=count,seed_seconds=round(time.perf_counter()-start,2),
                pool_max=workspace.pool._connections.max_size,acl_before=fleet.acl_race())),flush=True)
            for width in args.workers:
                print(json.dumps(dict(actors=count,**phase(fleet,workers=width,rounds=args.rounds,
                      rate=args.rate,stress=False))),flush=True)
                print(json.dumps(dict(actors=count,**phase(fleet,workers=width,
                      rounds=max(args.rounds,ceil(args.stress_min/count)),rate=args.rate,stress=True))),flush=True)
            print(json.dumps(dict(actors=count,acl_after=fleet.acl_race())),flush=True)


if __name__=="__main__":
    main()
