"""Actual signed Studio load in a disposable local PostgreSQL schema only.

The arrival dispatcher and signed SDK path are production implementations.
No external provider, HTTP round trip, worker inference, or durable user data.
A scenario rate is an explicit assumption, not observed production behavior.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
from shutil import disk_usage
from math import ceil, isfinite
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock, Thread, local
import time
from unittest.mock import patch

from studio import agent_arrival, agent_wasm, cloud, cloud_assembly, cloud_updates, org_arrivals, org_founder, org_knowledge, org_agent_library
from studio import org_shared_work, org_store, pg_workspace, sdk
from studio.agent_store import digest
from studio.pg_store import Pool
from tests.independent_fixtures import ROOT, current, place
from tests.native_pg_fixture import native_workspace
from tests.test_peer_records import need, recipe
from tests.test_agent_tools import copy_tool
from tests import peer_reviews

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


class PolicyBackpressure(Exception):
    """Expected admission stop, separately counted and verified no write."""
    def __init__(self,message,*,task_conflicts=0,task_retries=0):
        super().__init__(message)
        self.task_conflicts=task_conflicts
        self.task_retries=task_retries


_POLICY_BUSY="Two messages are already waiting with this person."


def retry_or_backpressure(fleet,op,action):
    try:
        return action()
    except org_store.Conflict as exc:
        if str(exc)!=_POLICY_BUSY:
            raise
        with org_store.database(fleet.workspace) as db:
            assert not db.execute("SELECT 1 FROM org_arrival_mail WHERE operation=%s",
                                  ("post:"+op,)).fetchone()
        raise PolicyBackpressure(str(exc)) from None


def wait_category(typ,event,revision_tuple=False,revision_query=False):
    if typ=="Lock":
        return ("revision_row" if (revision_tuple or revision_query) and event!="advisory"
                else "advisory" if event=="advisory"
                else "transactionid_other" if event=="transactionid" else "other_lock")
    # No reported PostgreSQL wait is not proof that a backend is on CPU.
    return "no_pg_wait" if typ is None else typ.lower()+"_wait"


class Metrics:
    def __init__(self):
        self.local = local()
        self.mutex = Lock()
        self.results = []
        self.queued = []
        self.running=0
        self.active_max=0
        self.active_pids=Counter()
        self.wait_samples=Counter()
        self.wait_events=Counter()
        self.backend_states=Counter()
        self.sample_times=[]
        self.sample_durations=[]
        self.sample_error=""
        self.pool_waiters=[]

    @contextmanager
    def hooks(self):
        outer_lock = pg_workspace._lock
        outer_connection = Pool.connection
        outer_exchange=cloud_assembly.exchange

        def exchange(service,packet):
            if hasattr(self.local,"record"):
                self.local.record["signed_requests"].append(packet["action"])
            return outer_exchange(service,packet)

        def measured(pg, write):
            start = time.perf_counter()
            outer_lock(pg, write)
            if hasattr(self.local, "record"):
                self.local.record["write_lock" if write else "read_lock"].append(time.perf_counter()-start)

        @contextmanager
        def connection(pool):
            borrowed = getattr(pool.local,"connection",None) is not None
            start=time.perf_counter()
            pid=None
            try:
                with outer_connection(pool) as pg:
                    if not borrowed and hasattr(self.local,"record"):
                        self.local.record["pool_wait"].append(time.perf_counter()-start)
                        pid=pg.info.backend_pid
                        with self.mutex:
                            self.active_pids[pid]+=1
                    yield pg
            finally:
                # Sample through the enclosing transaction's commit/rollback.
                # A new borrower can acquire the same PID just before we
                # release our observation, so use counts rather than a set.
                if pid is not None:
                    with self.mutex:
                        self.active_pids[pid]-=1
                        if not self.active_pids[pid]:
                            del self.active_pids[pid]

        with patch.object(pg_workspace,"_lock",measured), patch.object(Pool,"connection",connection),                 patch.object(cloud_assembly,"exchange",exchange):
            yield

    @contextmanager
    def sample_server(self,pool,interval=.05):
        # One dedicated observer, identical cadence on baseline/candidate.
        # Sampling is approximate and reports its own query time. Classify
        # revision row waits by a blocked tuple relation or the explicit
        # deferred UPDATE statement; transaction-id waits without that
        # attribution remain separate, never silently labeled revision.
        stop=Event()
        def sample():
            try:
                with pool.listener() as pg:
                    while not stop.wait(interval):
                        with self.mutex:
                            pids=list(self.active_pids)
                        if not pids:
                            continue
                        start=time.perf_counter()
                        rows=pg.execute("""SELECT a.wait_event_type,a.wait_event,a.state,
                            EXISTS(SELECT 1 FROM pg_locks l WHERE l.pid=a.pid AND l.locktype='tuple'
                                   AND l.relation=to_regclass('studio_workspace')) AS revision_tuple,
                            lower(a.query) LIKE '%%update studio_workspace%%' AS revision_query
                            FROM pg_stat_activity a WHERE a.pid=ANY(%s::int[])""",(pids,)).fetchall()
                        self.pool_waiters.append(pool._connections.get_stats().get('requests_waiting',0))
                        self.sample_durations.append(time.perf_counter()-start)
                        self.sample_times.append(start)
                        for typ,event,state,revision_tuple,revision_query in rows:
                            self.wait_samples[wait_category(typ,event,revision_tuple,revision_query)]+=1
                            self.wait_events[f"{typ or 'None'}:{event or 'None'}"]+=1
                            self.backend_states[state or "unknown"]+=1
            except Exception as exc:
                self.sample_error=type(exc).__name__+": "+str(exc)[:160]
        thread=Thread(target=sample,name="native-benchmark-activity-sampler")
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=10)
            if thread.is_alive():
                raise TimeoutError("Activity sampler did not stop")
        if self.sample_error:
            raise RuntimeError(self.sample_error)

    def execute(self, scheduled, actor, name, action):
        start=time.perf_counter()
        r=defaultdict(list,actor=actor,kind=name,queue_wait=start-scheduled)
        self.local.record=r
        with self.mutex:
            self.running+=1
            self.active_max=max(self.active_max,self.running)
        try:
            result=action()
            if isinstance(result,dict):
                r.update(result)
            r["success"]=True
        except PolicyBackpressure as exc:
            r.update(success=False,policy_rejection=str(exc),
                     task_conflicts=exc.task_conflicts,task_retries=exc.task_retries)
        except Exception as exc:
            # Do not reinterpret a failed operation as throughput or silently retry.
            r.update(success=False,error=type(exc).__name__+": "+str(exc)[:200])
        finally:
            r.update(service=time.perf_counter()-start,total=time.perf_counter()-scheduled)
            del self.local.record
            with self.mutex:
                self.running-=1
                self.results.append(dict(r))

    def result(self, started, ended):
        success=[r for r in self.results if r["success"]]
        kinds=sorted({r["kind"] for r in self.results})
        result=dict(attempts=len(self.results), completed=len(success),
                    actors=len({r["actor"] for r in self.results}),
                    attempted_per_second=round(len(self.results)/(ended-started),3),
                    successful_per_second=round(len(success)/(ended-started),3),
                    errors=dict(Counter(r["error"] for r in self.results if "error" in r)),
                    policy_rejections=dict(Counter(r["policy_rejection"] for r in self.results if "policy_rejection" in r)),
                    task_optimistic_conflicts=sum(r.get("task_conflicts",0) for r in self.results),
                    task_refresh_retries=sum(r.get("task_retries",0) for r in self.results),
                    signed_requests=dict(Counter(action for r in self.results for action in r.get("signed_requests",[]))),
                    queue_max=max(self.queued,default=0),inflight_max=self.active_max,
                    end_to_end=quantiles([r["total"] for r in self.results]),
                    service=quantiles([r["service"] for r in self.results]),
                    queue_wait=quantiles([r["queue_wait"] for r in self.results]))
        for key in ("write_lock","read_lock","pool_wait"):
            result[key]=quantiles([v for r in self.results for v in r.get(key,[])])
        observed=sum(self.wait_samples.values())
        result["pg_wait_sampling"]=dict(interval_target_ms=50,samples=dict(self.wait_samples),
            sampled_backend_observations=observed,events=dict(self.wait_events),
            backend_states=dict(self.backend_states),
            fractions={k:round(v/observed,5) for k,v in self.wait_samples.items()} if observed else {},
            observer_query=quantiles(self.sample_durations),pool_waiters_max=max(self.pool_waiters,default=0),
            observer_interval=quantiles([b-a for a,b in zip(self.sample_times,self.sample_times[1:])]))
        result["by_kind"]={kind:dict(attempts=sum(r["kind"]==kind for r in self.results),
            completed=sum(r["success"] for r in self.results if r["kind"]==kind),
            errors=sum("error" in r for r in self.results if r["kind"]==kind),
            policy_rejections=sum("policy_rejection" in r for r in self.results if r["kind"]==kind),
            signed_requests=sum(len(r.get("signed_requests",[])) for r in self.results if r["kind"]==kind),
            latency=quantiles([r["total"] for r in self.results if r["kind"]==kind]),
            service=quantiles([r["service"] for r in self.results if r["kind"]==kind]),
            queue_wait=quantiles([r["queue_wait"] for r in self.results if r["kind"]==kind])) for kind in kinds}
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
        self.coordinator_in_workload=n>=100
        self.applicants=n-int(self.coordinator_in_workload)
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
        self.placement_pages_read=0
        onboarding_start=time.perf_counter()
        for low in range(0,self.applicants,12):
            disk_guard(self.root)
            high=min(low+12,self.applicants)
            for i in range(low,high):
                with org_store.database(self.workspace,write=True) as db:
                    invitation=org_arrivals.invite(db,int(time.time()),batch=batch)
                client=sdk.Client.create(self.root/f"actor-{i}",self.send)
                assert client.join(invitation,dict(PROFILE,name=f"Researcher {i:04d}"))["state"]=="submitted"
                clients.append(client)
            view=founder.work.placements()
            packet=view["packet"]
            self.placement_pages_read+=1
            # Every reference comes from an exact current signed chart. The
            # canonical unbounded roster is paged in bounded windows, so a
            # manager can be visible in a different window from an applicant.
            # Do not reuse old opaque references or invent memberships.
            available={}
            def collect(page):
                shown=page["packet"]
                available.update({person["name"]:person["application"] for person in shown["applications"]})
                available.update({lead["name"]:lead["manager"] for lead in shown["leads"]})
            collect(view)
            names={f"Researcher {i:04d}" for i in range(low,high)}
            names.update(f"Researcher {(i-1)//12:04d}" for i in range(low,high) if i)
            if not names<=available.keys():
                axes=view["chart"]
                for axis,other in (("pending","current"),("current","pending")):
                    position=axes[axis]["next"]
                    while position is not None and not names<=available.keys():
                        page=founder.work.placement_page(view,**{axis:position,other:axes[other]["count"]})
                        self.placement_pages_read+=1
                        assert page["stamp"]==view["stamp"]
                        collect(page)
                        position=page["chart"][axis]["next"]
            assert names<=available.keys(),("Missing signed chart references",sorted(names-available.keys()))
            def ref(i):
                return available[f"Researcher {i:04d}"]
            rows=[place(ref(i),"founder" if i==0 else ref((i-1)//12),"engineering",
                        rank="manager" if i*12+1<self.applicants else "staff",role="Build investigator") for i in range(low,high)]
            # Small charts require the real entire chart; later reviews allow
            # exact bounded deltas and retain the omitted existing placements.
            partial=("chart" in view or packet["rules"].get("partial_required") or
                     packet["rules"].get("remaining_applications") or len(packet["applications"])>40)
            plan=dict(placements=rows)
            if partial:
                plan["partial"]=True
            else:
                plan["placements"]=list(current(packet).values())+rows
            result=founder.work.place(view,plan,operation=f"batch-{low}")
            assert result.get("placed")==high-low and result.get("active")==high+1,(low,plan,result)
            if self.n>=1000 and (high%120==0 or high==self.applicants):
                print(json.dumps(dict(onboarding_members=high+1,requested=self.n,
                     signed_placement_preview_pages=self.placement_pages_read,
                     onboarding_elapsed_seconds=round(time.perf_counter()-onboarding_start,2))),flush=True)
        # Independently check actual signed identities and active placed
        # memberships. The current founder is included, never manufactured.
        with org_store.database(self.workspace) as db:
            members=db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0]
            identities=db.execute("""SELECT count(*),count(DISTINCT identity),count(DISTINCT public_key),
                         count(DISTINCT member) FROM org_arrivals WHERE state='placed'""").fetchone()
            assert members==self.applicants+1 and tuple(identities)==(members,)*4,(members,tuple(identities))
        self.actors=[Actor(c,c.status()["member"]) for c in clients]
        if self.coordinator_in_workload:
            self.actors.append(Actor(founder,founder.status()["member"]))
        assert len({a.member for a in self.actors})==self.n
        # Synthetic public and private note background. Both audiences must
        # contain harmless, searchable text; the private negative control
        # should be excluded by audience, not by the public text screen.
        self.public_notes={}
        self.private_note_ids=set()
        with org_store.database(self.workspace,write=True) as db:
            for i,a in enumerate(self.actors):
                if not i%20:
                    disk_guard(self.root)
                for j in range(20):
                    title=f"Release {i}-{j}"
                    body=f"release evidence from build {i}, observation {j}."
                    assert all(org_agent_library._safe(text) for text in (title,body,"Fixture"))
                    ident=org_knowledge.remember(db,sector="engineering",kind="note",title=title,
                        body=body,source="Fixture",now=int(time.time()),member_id=a.member if j%5 else "",
                        shared=not bool(j%5))
                    if j%5:
                        self.private_note_ids.add(ident)
                    else:
                        self.public_notes[ident]=(title,body)
        assert len(self.public_notes)==4*self.n and len(self.private_note_ids)==16*self.n
        assert self.public_notes.keys().isdisjoint(self.private_note_ids)
        # Establish real signed task and public method sources, before latency.
        for a in self.actors:
            grant=a.client.work.sync()["grant"]
            a.target=a.client.work.publish(need(),grant=grant,operation=a.next())["id"]
        # A real public program with exact source/review and a current tool
        # listing. Only the isolated synthetic copy example may execute here.
        actor=self.actors[-2 if self.coordinator_in_workload else -1]
        artifact=copy_tool()
        artifact.pop("tests")
        artifact.update(abi=agent_wasm.ABI,runtime="wasmtime=="+agent_wasm.ENGINE)
        tool=dict(recipe(actor.target),title="Release evidence copier",format="tool",artifact=artifact)
        self.tool_id=actor.client.work.publish(tool,grant=actor.client.work.sync()["grant"],
                                               operation=actor.next())["id"]
        with org_store.database(self.workspace,write=True) as db:
            peer_reviews.review(db,int(time.time()),self.tool_id)
        self.seeded=True

    def actor_action(self,i,kind):
        a=self.actors[i]
        c=a.client
        peer=self.actors[(i+1)%self.n]
        op=a.next()
        if kind in ("message","retry_restart"):
            # Different real pairs; no artificial duplicate body across
            # distinct intentions. Stable op and body on actual retry only.
            peer=self.actors[(i+1+(a.serial-1)%(self.n-1))%self.n]
        if kind=="message":
            retry_or_backpressure(self,op,lambda:c.post(peer.member,f"Synthetic release update {op}.",operation=op))
        elif kind=="retry_restart":
            body=f"Exact retry fixture {op}."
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
                retry_or_backpressure(self,op,lambda:first.post(peer.member,body,operation=op))
                raise AssertionError("Lost response was not injected")
            except TimeoutError:
                pass
            cold=sdk.Client(c.path,self.send)
            recovered=cold.post(peer.member,body,operation=op)
            assert recovered==cold.post(peer.member,body,operation=op)
            # The native receipt must not be duplicated after retry.
            with org_store.database(self.workspace) as db:
                assert db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation=%s",("post:"+op,)).fetchone()[0]==1
        elif kind=="task":
            return self.task_update(a,peer,op)
        elif kind=="method":
            board=c.work.sync()
            c.work.publish(dict(recipe(a.target),title=f"Release method {a.serial}"),grant=board["grant"],operation=op)
        elif kind=="knowledge":
            grant=c.work.catalog()["resources"]["knowledge"]
            result=c.work.knowledge(grant=grant,query="release evidence",purpose="Compare public release notes")
            rows=result["notes"]
            public=[row for row in rows if row["id"] in self.public_notes]
            assert public and all(self.public_notes[row["id"]]==(row["title"],row["body"]) for row in public)
            assert self.private_note_ids.isdisjoint(row["id"] for row in rows)
        elif kind=="tool_discovery":
            result=c.history("Release evidence copier")
            assert self.tool_id in {row["id"] for row in result["library"]["tools"]}
        elif kind=="events":
            page=c.events(limit=20)
            assert isinstance(page["events"],list)
            handle_events(c,page)
            # Explicit handling/read receipt is separate from replay ACK.
            process_inbox(c)
        else:
            raise AssertionError(kind)

    def task_update(self,actor,peer,operation):
        client=actor.client
        # One deliberate goal/action. A refresh never silently turns an
        # update into a different task decision or changes an old receipt.
        step=None; old_ops=[]; conflicts=retries=0
        for attempt in range(3):
            grant=client.work.sync()["grant"]
            current=client.work.task_history(peer.target,grant=grant)["task"]
            offers=current["offers"]
            if step is None:
                step=next((candidate for candidate in ("update","volunteer") if "" in offers.get(candidate,())),None)
            if step is None or "" not in offers.get(step,()):
                raise PolicyBackpressure("Task choice no longer offered",task_conflicts=conflicts,task_retries=retries)
            op=operation if attempt==0 else f"{operation}-refresh-{attempt}"
            stamp=current.get("assignment_stamp",current["stamp"]) if step=="update" else current["stamp"]
            try:
                client.work.task(peer.target,step,grant=grant,operation=op,stamp=stamp,
                                 body=f"Synthetic next step {operation}")
            except org_store.Conflict as exc:
                if str(exc)!="Refresh this opportunity, assignment and current output.":
                    raise
                conflicts+=1
                old_ops.append(op)
                # The old checksum and operation remain immutable in the
                # actual SDK outbox. Confirm it never committed, then prepare
                # a deliberate fresh operation with the new offered stamp.
                assert client.work.reconcile(op) is None
                if attempt<2:
                    retries+=1
                continue
            if old_ops:
                with org_store.database(self.workspace) as db:
                    assert db.execute("SELECT count(*) FROM org_peer_writes WHERE operation=ANY(%s)",
                                      ([*old_ops,op],)).fetchone()[0]==1
            return dict(task_conflicts=conflicts,task_retries=retries)
        raise PolicyBackpressure("Task refresh limit reached",task_conflicts=conflicts,task_retries=retries)

    def acl_race(self):
        # Exact concurrent authority transition on two actual signed agents;
        # either linearization is permissible, post-revocation may not deliver.
        a,b=self.actors[:2]
        process_inbox(b.client)
        contact=b.client.chat.contacts(ids=[a.member])["items"][0]
        barrier=Barrier(2)
        op=a.next()
        def block():
            barrier.wait(10)
            return b.client.chat.preference(contact,"blocked",operation=b.next())
        def send():
            barrier.wait(10)
            try:
                a.client.post(b.member,f"Concurrent authority race {op}.",operation=op)
                return "delivered"
            except (ValueError,PermissionError):
                return "rejected"
        with ThreadPoolExecutor(max_workers=2) as executor:
            f=executor.submit(block); g=executor.submit(send)
            assert f.result()["preference"]=="blocked"
            outcome=g.result()
        denied=a.next()
        try:
            a.client.post(b.member,f"Must not arrive after revoke {denied}.",operation=denied)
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

    def replay_order_race(self):
        a,b,receiver=self.actors[:3]
        drain_events(receiver.client)
        process_inbox(receiver.client)
        lower,release,higher_seen=Event(),Event(),Event()
        op_low,op_high=a.next(),b.next()
        ids={}
        original=pg_workspace.Workspace.org_database
        marker=local()

        @contextmanager
        def gated(workspace,write=False,**options):
            with original(workspace,write=write,**options) as db:
                yield db
                if write and getattr(marker,"low",False):
                    marker.low=False
                    row=db.execute("SELECT event FROM org_arrival_mail WHERE operation=%s",
                                   ("post:"+op_low,)).fetchone()
                    if row is not None:
                        ids["low"]=row[0]
                        lower.set()
                        if not release.wait(15):
                            raise TimeoutError("Delayed transaction test timed out")

        def low_transport(packet):
            marker.low=(packet["action"]=="post" and packet["data"]["operation"]==op_low)
            try:
                return self.send(packet)
            finally:
                marker.low=False

        def high():
            result=b.client.post(receiver.member,f"Replay order higher {op_high}.",operation=op_high)
            higher_seen.set()
            return result

        with self.workspace.pool.listener() as listener, patch.object(pg_workspace.Workspace,"org_database",gated):
            from psycopg import sql
            listener.execute(sql.SQL("LISTEN {}").format(sql.Identifier(cloud_updates._topic(self.workspace.record_namespace))))
            revision=self.workspace.revision()
            with ThreadPoolExecutor(max_workers=3) as executor:
                first=executor.submit(sdk.Client(a.client.path,low_transport).post,receiver.member,
                                      f"Replay order lower {op_low}.",operation=op_low)
                try:
                    assert lower.wait(10),"First actual native signed write not paused"
                    second=executor.submit(high)
                    # Single workspace lock should serialize the second
                    # write. Finer concurrency may permit it, but a cursor
                    # must not jump over the uncommitted lower event.
                    early=higher_seen.wait(.75)
                    before=executor.submit(drain_events,receiver.client)
                    try:
                        premature=before.result(timeout=.75)
                    except TimeoutError:
                        premature=[]
                    release.set()
                    first.result(timeout=10); second.result(timeout=10)
                    cold=sdk.Client(receiver.client.path,self.send)
                    seen=before.result(timeout=10)+drain_events(cold)
                finally:
                    release.set()
            with org_store.database(self.workspace) as db:
                ids["high"]=db.execute("SELECT event FROM org_arrival_mail WHERE operation=%s",
                                       ("post:"+op_high,)).fetchone()[0]
            assert ids["low"]<ids["high"]
            assert set(ids.values())<=set(seen),("Replay skipped committed event",ids,seen)
            assert self.workspace.revision()>=revision+2
            # LISTEN/NOTIFY is a refresh hint, not durable content. Normal
            # uncontended delivery must signal the intended reader for both
            # committed writes; the SDK may coalesce the hints afterwards.
            targets={cloud_updates._target(self.workspace.record_namespace,receiver.member,area)
                     for area in ("all","chat","work")}
            hints=sum(token in targets for n in listener.notifies(timeout=1)
                      for token in cloud_updates.hint_tokens(n.payload))
            assert hints>=2,("Missing recipient commit hints",hints)
        return dict(high_committed_while_low_pending=early,recipient_hints=hints,
                    lower=ids["low"],higher=ids["high"])

    def same_serial_race(self):
        a,b=self.actors[:2]
        process_inbox(b.client)
        op=a.next()
        body=f"Single signed serial control {op}."
        packet=agent_arrival._request(a.client,"post",dict(to=b.member,body=body,operation=op,
                                      subject="",needs_reply=False),"")
        barrier=Barrier(2)
        def dispatch():
            barrier.wait(10)
            try:
                self.send(packet)
                return True
            except agent_arrival.StaleSequence:
                return False
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes=list(executor.map(lambda _:dispatch(),range(2)))
        assert sum(outcomes)==1,outcomes
        # A new signed serial may reconcile the committed operation, but
        # the underlying application receipt is exactly one.
        cold=sdk.Client(a.client.path,self.send)
        cold.post(b.member,body,operation=op)
        with org_store.database(self.workspace) as db:
            assert db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation=%s",
                              ("post:"+op,)).fetchone()[0]==1
        return dict(accepted=sum(outcomes),stale=outcomes.count(False))


def handle_events(client,page):
    # Commit an independent synthetic application event receipt before ACK.
    with client.store(write=True) as local_db:
        local_db.execute("CREATE TABLE IF NOT EXISTS bench_delivered(id INTEGER PRIMARY KEY,digest TEXT)")
        for item in page["events"]:
            marker=digest(item)
            local_db.execute("INSERT INTO bench_delivered VALUES(?,?) ON CONFLICT(id) DO NOTHING",
                             (item["id"],marker))
    client.acknowledge_events(page["cursor"])
    return [item["id"] for item in page["events"]]


def process_inbox(client):
    """Deliberately handle one actual pending-DM page with signed receipts."""
    items=client.inbox()["result"]["messages"]
    prefixes=("Synthetic release update","Exact retry fixture","Concurrent authority race",
              "Replay order lower","Replay order higher","Single signed serial control")
    for item in items:
        if item.get("source") and item.get("body","").startswith(prefixes):
            # This synthetic test participant explicitly reads these messages.
            # No automatic reply or reclassification of a cursor ACK.
            client.acknowledge(item["id"],source=item["source"])



def drain_events(client):
    ids=[]
    for page in client.event_pages(limit=20):
        ids.extend(handle_events(client,page))
    assert len(ids)==len(set(ids))
    return ids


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
    offsets=[x[0] for x in schedule]
    with metrics.hooks(),metrics.sample_server(fleet.workspace.pool),ThreadPoolExecutor(max_workers=workers) as executor:
        for dispatched,(offset,actor,kind) in enumerate(schedule):
            if not dispatched%20:
                disk_guard(fleet.root)
            # Stress is closed-loop offered work at dispatch, not 3000
            # artificial requests said to arrive simultaneously at time zero.
            due=time.perf_counter() if stress else start+offset
            delay=due-time.perf_counter()
            if delay>0:
                time.sleep(delay)
            # Deliberate finite scheduler, no queue of unbounded futures.
            # Preserve measured nominal arrival time even when backpressured.
            # Keep scheduler accounting current even at low offered rate.
            for future in tuple(pending):
                if future.done():
                    busy.remove(pending.pop(future)); future.result()
            while len(pending)>=workers or actor in busy:
                for future in wait(tuple(pending),return_when=FIRST_COMPLETED).done:
                    busy.remove(pending.pop(future)); future.result()
            pending[executor.submit(metrics.execute,due,actor,kind,
                         lambda i=actor,k=kind:fleet.actor_action(i,k))]=actor
            busy.add(actor)
            # Count offered work not yet dispatched (including backpressure).
            metrics.queued.append(0 if stress else max(0,bisect_right(offsets,time.perf_counter()-start)-dispatched-1))
        for future in pending:
            future.result()
    end=time.perf_counter()
    result=metrics.result(start,end)
    result.update(mode="stress" if stress else "paced", rounds=rounds,workers=workers,
                  configured_actor_operations_per_minute=None if stress else rate,
                  offered_per_second=None if stress else round(fleet.n*rate/60,3),
                  elapsed_seconds=round(end-start,2))
    return result


def disk_guard(root):
    # Test runner's own temporary storage only. The run must fail clearly
    # before exhausting the machine's filesystem; never reduce the scenario.
    if disk_usage(root).free < 256*1024**2:
        raise RuntimeError("Disposable benchmark storage below 256 MiB reserve")


def footprint(fleet):
    with fleet.workspace.pool.connection() as pg:
        size,=pg.execute("""SELECT coalesce(sum(pg_total_relation_size(c.oid)),0)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relkind='r'""").fetchone()
    return dict(native_schema_bytes=int(size),actor_local_bytes=sum(p.stat().st_size
        for p in fleet.root.rglob("*") if p.is_file()),free_temp_bytes=disk_usage(fleet.root).free)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--sizes",type=int,nargs="+",choices=(10,100,1000),default=[10,100,1000])
    parser.add_argument("--rate",type=float,default=1,help="Assumed composite operations per agent per minute")
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--workers",type=int,nargs="+",default=[5,20])
    parser.add_argument("--stress-min",type=int,default=500)
    parser.add_argument("--pool-size",type=int,help="Benchmark-only connection pool ceiling")
    parser.add_argument("--mode",choices=("paced","stress","both"),default="both",
                        help="Use one width and one mode per invocation for a fresh comparable dataset")
    args=parser.parse_args()
    if (not isfinite(args.rate) or args.rate<=0 or args.rounds<1 or args.stress_min<1
            or any(x<1 or x>64 for x in args.workers)
            or args.pool_size is not None and not 3<=args.pool_size<=64):
        parser.error("Choose positive finite workload bounds.")
    for count in args.sizes:
        with native_workspace() as workspace,TemporaryDirectory() as root:
            if args.pool_size is not None:
                workspace.pool._connections.resize(min_size=workspace.pool._connections.min_size,
                                                   max_size=args.pool_size)
            fleet=Fleet(workspace,Path(root),count)
            start=time.perf_counter();fleet.seed()
            print(json.dumps(dict(actors=count,seed_seconds=round(time.perf_counter()-start,2),
                pool_max=workspace.pool._connections.max_size,active_memberships=fleet.applicants+1,
                coordinator_in_workload=fleet.coordinator_in_workload,
                signed_placement_preview_pages=fleet.placement_pages_read,
                footprint=footprint(fleet),acl_before=fleet.acl_race(),
                replay_order=fleet.replay_order_race(),serial_replay=fleet.same_serial_race())),flush=True)
            for index,kind in enumerate(sorted(set(MIX))):
                fleet.actor_action(index%fleet.n,kind)
            for actor in fleet.actors:
                process_inbox(actor.client)
            modes={"paced":(False,),"stress":(True,),"both":(False,True)}[args.mode]
            prior_phases=0
            for width in args.workers:
                for stress in modes:
                    result=phase(fleet,workers=width,
                                 rounds=max(args.rounds,ceil(args.stress_min/count)) if stress else args.rounds,
                                 rate=args.rate,stress=stress)
                    print(json.dumps(dict(configured_actors=count,pool_max=workspace.pool._connections.max_size,
                                          prior_measured_phases=prior_phases,footprint=footprint(fleet),
                                          **result)),flush=True)
                    prior_phases+=1
                    if result["errors"] or result["actors"]!=count:
                        raise RuntimeError("Signed workload did not complete cleanly; do not report measured capacity.")
            print(json.dumps(dict(actors=count,acl_after=fleet.acl_race(),
                replay_after=fleet.replay_order_race(),serial_after=fleet.same_serial_race())),flush=True)


if __name__=="__main__":
    main()
