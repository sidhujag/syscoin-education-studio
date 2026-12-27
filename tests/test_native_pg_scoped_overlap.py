"""Actual signed different-root/pair overlap, with no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from scripts.bench_native_signed import Fleet
from studio import agent_arrival, org_agent_history, org_agent_library, org_arrival_mail, org_peers, org_peer_tasks, org_store, pg_org, sdk
from studio.agent_store import digest
from tests.test_peer_records import recipe
from tests.native_pg_fixture import native_workspace


class ScopedOverlap(TestCase):
    def setUp(self):
        workspace=self.enterContext(native_workspace())
        root=Path(self.enterContext(TemporaryDirectory()))
        self.fleet=Fleet(workspace,root,4)
        self.fleet.seed()

    def test_fresh_dm_reuses_only_exact_pair_admission_for_observation(self):
        from tests.native_signed_checks import measured
        a,b,c,d=self.fleet.actors
        original=org_agent_history.own_post
        projections=[]
        def observe(db,now,applicant,event,kind,*,admission=None):
            def read(proof):
                queries=[]
                with measured(db,sql=queries), patch.object(org_agent_history,"_placement",wraps=org_agent_history._placement) as placement:
                    result=original(db,now,applicant,event,kind,admission=proof)
                return result,len(queries),placement.call_count
            actual,calls,revalidated=read(admission)
            expected,old_calls,old_revalidated=read(None)
            self.assertEqual(actual,expected)
            if admission is not None:
                self.assertTrue(db.scoped and db.in_transaction)
                self.assertEqual(revalidated,0)
                self.assertEqual(old_revalidated,1)
                self.assertLess(calls,old_calls)
                scope,sender,target=admission
                for invalid in ((scope,dict(sender,id=sender["id"]+1),target),
                                (scope,sender,dict(target,member=c.member))):
                    wrong,_,checks=read(invalid)
                    self.assertEqual(wrong,expected)
                    self.assertEqual(checks,1)
            else:
                self.assertEqual(revalidated,1)
            projections.append((admission is not None,calls,old_calls))
            return actual
        def post(actor,target,body,operation,**extra):
            fields=dict(to=target.member,subject="Exact current report",body=body,needs_reply=False,operation=operation)
            fields.update(extra)
            return agent_arrival.call(actor.client,"post",fields,actor.client.transport)["result"]
        operation=a.next()
        with patch.object(org_agent_history,"own_post",side_effect=observe):
            sent=post(a,b,"A current report.",operation)
            retry=post(a,b,"A current report.",operation)
        self.assertEqual(sent,retry)
        self.assertEqual(sent["observation"]["sender"],a.member)
        self.assertEqual(sent["observation"]["text"],"A current report.")
        self.assertEqual([row[0] for row in projections],[True,False])
        with patch.object(org_agent_history,"own_post",side_effect=observe):
            amended=post(a,b,"A corrected current report.",a.next(),needs_reply=True,supersedes=sent["event"])
        self.assertEqual(amended["observation"]["supersedes"],sent["event"])
        self.assertTrue(projections[-1][0])
        contact=next(r for r in d.client.chat.contacts()["items"] if r["id"]==c.member)
        d.client.chat.preference(contact,"muted",operation=d.next())
        with patch.object(org_agent_history,"own_post",side_effect=observe):
            report=post(c,d,"An explicit peer result.",c.next())
        self.assertEqual(report["observation"]["sender"],c.member)
        self.assertTrue(projections[-1][0])
        item=next(row for row in d.client.events(after=0)["events"] if row["id"]==report["event"])
        self.assertTrue(item["quiet"])
        with org_store.database(self.fleet.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",(sent["event"],)).fetchone()[0],1)

    def test_fresh_post_uses_one_exact_contact_proof_and_retry_keeps_existing_checks(self):
        from tests.native_signed_checks import measured
        a,b,c,d=self.fleet.actors
        original_pair=org_arrival_mail._pair_scope
        original_contacts=org_arrival_mail._contacts
        seen=[]
        def pair(db,now,actor,recipient):
            result=original_pair(db,now,actor,recipient)
            # Independent canonical membership oracle in this exact same
            # authority transaction. No approximation from display role.
            queries=[]
            with measured(db,sql=queries):
                directory=original_contacts(db,org_store.member(db,actor),ids=[recipient])
            self.assertIn(recipient,directory)
            seen.append((actor,recipient,len(queries)))
            return result
        operation=a.next()
        with patch.object(org_arrival_mail,"_pair_scope",side_effect=pair) as proof,patch.object(
                org_arrival_mail,"_contacts",wraps=original_contacts) as contacts:
            sent=a.client.post(b.member,"Fresh exact contact proof.",operation=operation)["result"]
            self.assertEqual(proof.call_count,1)
            contacts.assert_not_called()
            retry=a.client.post(b.member,"Fresh exact contact proof.",operation=operation)["result"]
            self.assertEqual(sent,retry)
            self.assertEqual(proof.call_count,1)
            self.assertEqual(contacts.call_count,1)
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0][:2],(a.member,b.member))
        self.assertGreater(seen[0][2],0)
        # A different actor can reject new mail without invalidating the
        # receipt of a previously accepted identical operation.
        contact=next(row for row in b.client.chat.contacts()["items"] if row["id"]==a.member)
        b.client.chat.preference(contact,"blocked",operation=b.next())
        with self.assertRaises(ValueError):
            a.client.post(b.member,"Blocked after admission.",operation=a.next())
        self.assertEqual(a.client.post(b.member,"Fresh exact contact proof.",operation=operation)["result"],sent)
        # Self-contact never becomes an eligible fresh target.
        with self.assertRaises(ValueError):
            a.client.post(a.member,"Not a colleague.",operation=a.next())
        with self.fleet.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",(sent["event"],)).fetchone()[0],1)

    def test_late_signed_post_response_failure_rolls_back_pair_receipt_and_serial(self):
        from studio import org_arrivals
        a,b,_,_=self.fleet.actors
        def state():
            with self.fleet.workspace.org_database() as db:
                return (db.execute("SELECT serial FROM org_arrivals WHERE member=%s AND state='placed'",(a.member,)).fetchone()[0],
                        db.execute("SELECT count(*) FROM org_events WHERE member_id=%s AND peer_id=%s AND kind='handoff'",(a.member,b.member)).fetchone()[0],
                        db.execute("SELECT count(*) FROM org_arrival_mail m JOIN org_arrivals a ON a.id=m.applicant WHERE a.member=%s",(a.member,)).fetchone()[0])
        before=state()
        operation=a.next()
        send=lambda:a.client.post(b.member,"A signed response after receipt.",operation=operation)
        original=org_arrivals.reply
        reached=[]
        def fail(row,state,request_id,signer,result):
            if row["member"]==a.member and isinstance(result,dict) and result.get("observation",{}).get("text")=="A signed response after receipt.":
                reached.append(result["observation"]["id"])
                raise ValueError("Synthetic late response failure")
            return original(row,state,request_id,signer,result)
        with patch.object(org_arrivals,"reply",side_effect=fail):
            with self.assertRaises(ValueError):send()
        self.assertEqual(len(reached),1)
        self.assertEqual(state(),before)
        result=send()
        self.assertEqual(send()["result"],result["result"])
        serial,events,receipts=state()
        self.assertGreater(serial,before[0])
        self.assertEqual((events,receipts),(before[1]+1,before[2]+1))

    def test_pair_admission_precedes_current_membership_writer_and_exact_observation(self):
        from threading import get_ident
        from studio import pg_workspace
        a,b,_,_=self.fleet.actors
        entered,release,attempted=Event(),Event(),Event()
        writer_thread,pid=[],[]
        pair,lock=org_arrival_mail._pair_scope,pg_workspace._lock
        def held(db,now,actor,peer):
            proof=pair(db,now,actor,peer)
            if actor==a.member and peer==b.member:
                entered.set()
                self.assertTrue(release.wait(10))
            return proof
        def observed(pg,write):
            if write and writer_thread and get_ident()==writer_thread[0]:
                pid.append(pg.info.backend_pid);attempted.set()
            return lock(pg,write)
        def retire():
            writer_thread.append(get_ident())
            with self.fleet.workspace.org_database(write=True) as db:
                return org_store.retire(db,1800000000,org_store.member(db,b.member),"Synthetic departure.",False,owner=True)
        with patch.object(org_arrival_mail,"_pair_scope",held),patch.object(pg_workspace,"_lock",observed),ThreadPoolExecutor(2) as pool:
            pending=pool.submit(a.client.post,b.member,"Held current pair admission.",operation=a.next())
            try:
                self.assertTrue(entered.wait(5))
                change=pool.submit(retire)
                self.assertTrue(attempted.wait(5))
                until=monotonic()+5
                while monotonic()<until:
                    with self.fleet.workspace.pool.connection() as pg:
                        waiting=pg.execute("""SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory'
                            AND NOT granted AND classid=(hashtext(current_schema())::bigint & 4294967295)::oid
                            AND objid=(hashtext('studio_workspace')::bigint & 4294967295)::oid AND objsubid=2""",(pid[0],)).fetchone()
                    if waiting:break
                    self.assertFalse(change.done())
                    sleep(.01)
                else:self.fail("No actual blocked current-authority writer")
                self.assertFalse(change.done())
            finally:release.set()
            sent=pending.result(timeout=10)
            self.assertTrue(sent["result"]["event"])
            change.result(timeout=10)
        with self.assertRaises(ValueError):
            a.client.post(b.member,"New post after current seat left.",operation=a.next())

    def test_distinct_pairs_complete_before_first_event_identity_allocated(self):
        a,b,c,d=self.fleet.actors
        started, release=Event(),Event()
        original=org_arrival_mail._handoff
        def held(db,now,actor,recipient,subject,body,reply=None,**options):
            if body=="Held independent pair":
                self.assertEqual(actor,a.member)
                started.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,recipient,subject,body,reply,**options)
        with patch.object(org_arrival_mail,"_handoff",held):
            with ThreadPoolExecutor(max_workers=2) as pool:
                low=pool.submit(a.client.post,b.member,"Held independent pair",operation=a.next())
                try:
                    self.assertTrue(started.wait(10))
                    high=pool.submit(c.client.post,d.member,"Other independent pair",operation=c.next())
                    other=high.result(timeout=5)
                    self.assertFalse(low.done())
                finally:
                    release.set()
                first=low.result(timeout=10)
        self.assertLess(other["result"]["event"],first["result"]["event"])

    def test_distinct_task_roots_complete_while_first_transition_held(self):
        a,b,c,d=self.fleet.actors
        def action(actor,target,body):
            grant=actor.client.work.sync()["grant"]
            current=actor.client.work.task_history(target.target,grant=grant)["task"]
            step=next(step for step in ("update","volunteer") if "" in current["offers"].get(step,()))
            return lambda: actor.client.work.task(target.target,step,grant=grant,
                operation=actor.next(),stamp=current["stamp"],body=body)
        first=action(a,b,"Held distinct task")
        other=action(c,d,"Other distinct task")
        started,release=Event(),Event()
        original=org_peer_tasks.apply
        def held(board,data):
            if data["body"]=="Held distinct task":
                started.set()
                self.assertTrue(release.wait(10))
            return original(board,data)
        with patch.object(org_peer_tasks,"apply",held):
            with ThreadPoolExecutor(max_workers=2) as pool:
                pending=pool.submit(first)
                try:
                    self.assertTrue(started.wait(10))
                    result=pool.submit(other).result(timeout=5)
                    self.assertFalse(pending.done())
                    self.assertEqual(result["target"],d.target)
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=10)["target"],b.target)

    def await_publication_wait(self, pid, future):
        until=monotonic()+5
        while monotonic()<until:
            with self.fleet.workspace.pool.connection() as pg:
                waiting=pg.execute("""SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted
                    AND classid=(hashtext(current_schema())::bigint & 4294967295)::oid
                    AND objid=(hashtext(%s)::bigint & 4294967295)::oid AND objsubid=2""",
                    (pid,'studio_scope:["board-publication"]')).fetchone()
            if waiting:
                self.assertFalse(future.done())
                return
            self.assertFalse(future.done())
            sleep(.01)
        self.fail("No actual PostgreSQL publication wait")

    def test_public_history_overlaps_reads_tasks_and_publication_at_exact_read_point(self):
        a,b,c,d=self.fleet.actors
        query="Release evidence copier"
        from types import SimpleNamespace
        from studio import cloud_assembly
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        future=b.client.post(a.member,query+" future report.",operation=b.next())["result"]["event"]
        clock[0]=base
        grant=c.client.work.sync()["grant"]
        current=c.client.work.task_history(d.target,grant=grant)["task"]
        step=next(step for step in ("update","volunteer") if "" in current["offers"].get(step,()))
        stamp=current.get("assignment_stamp",current["stamp"]) if step=="update" else current["stamp"]
        publish_grant=d.client.work.sync()["grant"]
        started,release,attempted=Event(),Event(),Event()
        pids=[]
        page=org_agent_library._page
        fence=pg_org.Database.lock_scope
        def hold(db,now,actor,*args,**kwargs):
            result=page(db,now,actor,*args,**kwargs)
            if actor==a.member:
                if not release.is_set():
                    self.assertEqual(now,base)
                started.set()
                self.assertTrue(release.wait(30))
            return result
        def observed(db,family,*keys,**kwargs):
            if family=="board-publication" and not kwargs.get("shared"):
                pids.append(db._pg.info.backend_pid)
                attempted.set()
            return fence(db,family,*keys,**kwargs)
        def assert_library(result):
            library=result["library"]
            self.assertIn(self.fleet.tool_id,{row["id"] for row in library["tools"]})
            self.assertTrue(library["notes"])
            self.assertTrue(self.fleet.private_note_ids.isdisjoint(row["id"] for row in library["notes"]))
            return library
        with patch.object(org_agent_library,"_page",side_effect=hold), patch.object(pg_org.Database,"lock_scope",observed), ThreadPoolExecutor(4) as pool:
            pending=pool.submit(a.client.history,query)
            try:
                self.assertTrue(started.wait(5))
                other=pool.submit(b.client.history,query).result(timeout=5)
                assert_library(other)
                clock[0]=base+1
                post=pool.submit(b.client.post,a.member,query+" is ready.",operation=b.next()).result(timeout=5)
                event=post["result"]["event"]
                with self.fleet.workspace.org_database() as db:
                    created=dict(db.execute("SELECT id,created_at FROM org_events WHERE id=ANY(%s)",([event,future],)))
                self.assertEqual(created,{event:base+1,future:base+2})
                task=pool.submit(c.client.work.task,d.target,step,grant=grant,operation=c.next(),stamp=stamp,body="Current unrelated task update.")
                self.assertEqual(task.result(timeout=5)["target"],d.target)
                self.assertFalse(pending.done())
                publish=pool.submit(d.client.work.publish,dict(recipe(d.target),title=query),grant=publish_grant,operation=d.next())
                self.assertTrue(attempted.wait(5))
                published=publish.result(timeout=5)["id"]
                self.assertFalse(pending.done())
            finally:
                release.set()
            history=pending.result(timeout=10)
            self.assertIn(event,{row["id"] for row in history["items"]})
            self.assertNotIn(future,{row["id"] for row in history["items"]})
            old=assert_library(history)
        self.assertNotIn(published,{row["id"] for row in old["contributions"]})
        with self.fleet.workspace.org_database() as db:
            receipts=dict(db.execute("SELECT resource,result_digest FROM org_peer_use WHERE actor=%s",(a.member,)))
        self.assertEqual(receipts["tools"],digest(old["tools"]))
        self.assertEqual(receipts["knowledge"],digest({key:old[key] for key in ("notes","contributions","guides","lessons") if key in ("notes","contributions") or old.get(key)}))
        current_history=a.client.history(query)
        self.assertNotIn(future,{row["id"] for row in current_history["items"]})
        fresh=assert_library(current_history)
        self.assertIn(published,{row["id"] for row in fresh["contributions"]})
        clock[0]=base+2
        later=a.client.history(query)
        self.assertIn(future,{row["id"] for row in later["items"]})
        self.assertEqual(later["library"],fresh)
        with self.fleet.workspace.org_database() as db:
            self.assertEqual(dict(db.execute("SELECT resource,count(*) FROM org_peer_use WHERE actor=%s GROUP BY resource",(a.member,))),{"knowledge":2,"tools":1})

    def test_replay_cutoff_after_audience_frontier(self):
        self._replay_cutoff_after_audience_frontier(durable=False)

    def test_replay_cutoff_persists_and_acknowledges_each_page_after_restart(self):
        self._replay_cutoff_after_audience_frontier(durable=True)

    def _replay_cutoff_after_audience_frontier(self,*,durable):
        from types import SimpleNamespace
        from studio import cloud_assembly,agent_messages
        a,b,c,_=self.fleet.actors
        if durable:
            while agent_messages.catch_up(a.client,a.client.transport)=="more":
                pass
        def one_page(client):
            original=agent_messages.events
            def selected(*args,**kw):
                return original(*args,**dict(kw,limit=1))
            with patch.object(agent_messages,"events",selected),patch.object(agent_messages,"_OBSERVATION_PAGES",1):
                return agent_messages.catch_up(client,client.transport)
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        base=int(cloud_assembly.time.time())
        clock=[base]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        c_ready,c_release,a_ready,a_release=Event(),Event(),Event(),Event()
        original_handoff=org_arrival_mail._handoff
        original_lock=pg_org.Database.lock_event_audience

        def held_handoff(db,now,actor,recipient,subject,body,*args,**kwargs):
            if actor==c.member and recipient==a.member:
                self.assertEqual(now,base)
                c_ready.set()
                self.assertTrue(c_release.wait(15))
            return original_handoff(db,now,actor,recipient,subject,body,*args,**kwargs)

        def held_audience(db,*actors,shared=False):
            if shared and actors==(a.member,) and not a_release.is_set():
                a_ready.set()
                self.assertTrue(a_release.wait(15))
            return original_lock(db,*actors,shared=shared)

        with patch.object(org_arrival_mail,"_handoff",held_handoff), patch.object(pg_org.Database,"lock_event_audience",held_audience), ThreadPoolExecutor(max_workers=3) as pool:
            old=pool.submit(c.client.post,a.member,"Delayed older admitted synthetic event.",operation=c.next())
            try:
                self.assertTrue(c_ready.wait(5))
                reading=(pool.submit(one_page,a.client) if durable else pool.submit(a.client.events,after=after))
                self.assertTrue(a_ready.wait(5))
                clock[0]=base+1
                fresh=pool.submit(b.client.post,a.member,"Fresh synthetic event after read admission.",operation=b.next()).result(timeout=5)["result"]["event"]
                c_release.set()
                delayed=old.result(timeout=10)["result"]["event"]
                self.assertLess(fresh,delayed)
                with self.fleet.workspace.org_database() as db:
                    times=dict(db.execute("SELECT id,created_at FROM org_events WHERE id=ANY(%s)",([fresh,delayed],)))
                    self.assertEqual(times,{fresh:base+1,delayed:base})
                a_release.set()
                page=reading.result(timeout=10)
            finally:
                c_release.set()
                a_release.set()

        # Both events are currently visible under the actual audience fence.
        # A cursor must never advance past an eligible earlier event.
        self.assertEqual(set(a.client.event_stamps([fresh,delayed])),{fresh,delayed})
        if durable:
            self.assertEqual(page,"more")
            first=agent_messages.observations(a.client,after=after,pending=False)
            self.assertEqual([(i["id"],i["at"]) for i in first["items"]],[(fresh,base+1)])
            self.assertEqual(first["acknowledged"],fresh)
            reopened=sdk.Client(a.client.path,a.client.transport)
            self.assertEqual(one_page(reopened),"caught_up")
            both=agent_messages.observations(reopened,after=after,pending=False)
            self.assertEqual([(i["id"],i["at"]) for i in both["items"]],[(fresh,base+1),(delayed,base)])
            self.assertEqual(both["acknowledged"],delayed)
            self.assertEqual(one_page(reopened),"caught_up")
            self.assertEqual(agent_messages.observations(reopened,after=after,pending=False)["items"],both["items"])
        else:
            following=a.client.events(cursor=page["cursor"])
            seen={item["id"] for item in page["events"]+following["events"]}
            self.assertTrue({fresh,delayed}<=seen,(fresh,delayed,[item["id"] for item in page["events"]],[item["id"] for item in following["events"]]))

    def test_replay_committed_event_order_survives_server_clock_skew(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        future=b.client.post(a.member,"Synthetic clock skew signal.",operation=b.next())["result"]["event"]
        clock[0]=base+1
        current=c.client.post(a.member,"Synthetic clock skew later signal.",operation=c.next())["result"]["event"]
        self.assertLess(future,current)
        # Committed event IDs, not timestamps, order the raw signed replay.
        # Chronological history keeps its original current-time cutoff.
        with self.fleet.workspace.org_database() as db:
            times=dict(db.execute("SELECT id,created_at FROM org_events WHERE id=ANY(%s)",([future,current],)))
        self.assertEqual(times,{future:base+2,current:base+1})
        self.assertEqual(set(a.client.event_stamps([future,current])),{future,current})
        page=a.client.events(after=after,limit=1)
        self.assertEqual([e["id"] for e in page["events"]],[future])
        second=a.client.events(cursor=page["cursor"],limit=1)
        self.assertEqual([e["id"] for e in second["events"]],[current])
        self.assertFalse(a.client.events(cursor=second["cursor"])["events"])
        history=a.client.history("Synthetic clock skew")
        self.assertIn(current,{e["id"] for e in history["items"]})
        self.assertNotIn(future,{e["id"] for e in history["items"]})
        clock[0]=base+2
        self.assertIn(future,{e["id"] for e in a.client.history("Synthetic clock skew")["items"]})

    def test_committed_group_replay_keeps_ancestry_and_amendment_across_clock_skew(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,d=self.fleet.actors
        room=b.client.chat.create("Synthetic replay room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        a.client.chat.accept(next(i for i in a.client.chat.invitations()["items"] if i["id"]==invite),operation=a.next())
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        first=b.client.chat.post(b.client.chat.get(room),"Synthetic skew root.",operation=b.next())["event_id"]
        amended=b.client.chat.post(b.client.chat.get(room),"Synthetic skew amendment.",operation=b.next(),supersedes=first)["event_id"]
        child=b.client.chat.post(b.client.chat.get(room),"Synthetic skew reply.",operation=b.next(),reply_to=amended)["event_id"]
        clock[0]=base+1
        last=b.client.chat.post(b.client.chat.get(room),"Synthetic skew later root.",operation=b.next())["event_id"]
        ids=[first,amended,child,last]
        self.assertEqual(ids,sorted(ids))
        self.assertFalse(c.client.event_stamps(ids))
        self.assertFalse(d.client.event_stamps(ids))
        page=a.client.events(after=after)
        by_id={i["id"]:i for i in page["events"]}
        self.assertTrue(set(ids)<=by_id.keys(),list(by_id))
        self.assertEqual(by_id[first]["superseded_by"],amended)
        self.assertEqual(by_id[amended]["supersedes"],first)
        self.assertEqual(by_id[child]["reply_to"],amended)
        pins=a.client.event_stamps(ids)
        self.assertEqual(set(pins),set(ids))
        self.assertFalse(a.client.events(cursor=page["cursor"])["events"])
        chronological=a.client.history(group=str(room))
        self.assertEqual([i["id"] for i in chronological["items"]],[last])
        clock[0]=base+2
        self.assertEqual(a.client.event_stamps(ids),pins)
        self.assertTrue(set(ids)<={i["id"] for i in a.client.history(group=str(room))["items"]})
        # Current membership cannot reopen the pre-join committed branch.
        contact=next(i for i in b.client.chat.contacts(ids=[c.member])["items"] if i["id"]==c.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        c.client.chat.accept(next(i for i in c.client.chat.invitations()["items"] if i["id"]==invite),operation=c.next())
        self.assertFalse(c.client.event_stamps(ids))

    def test_replay_frontier_rechecks_actual_coordination_expiry(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        room=b.client.chat.create("Synthetic expiry room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invitation=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())
        stale,expires=invitation["invitation"],invitation["expires"]
        before=stale-1
        clock=[expires-1]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        self.assertIn(stale,a.client.event_stamps([stale]))
        ready,release=Event(),Event()
        original=pg_org.Database.lock_event_audience
        def held(db,*actors,shared=False):
            if shared and actors==(a.member,) and not release.is_set():
                ready.set()
                self.assertTrue(release.wait(15))
            return original(db,*actors,shared=shared)
        with patch.object(pg_org.Database,"lock_event_audience",held), ThreadPoolExecutor(max_workers=2) as pool:
            reading=pool.submit(a.client.events,after=before)
            try:
                self.assertTrue(ready.wait(5))
                clock[0]=expires
                current=pool.submit(c.client.post,a.member,"Synthetic current event.",operation=c.next()).result(timeout=5)["result"]["event"]
            finally:
                release.set()
            page=reading.result(timeout=10)
        self.assertIn(current,{e["id"] for e in page["events"]})
        self.assertNotIn(stale,{e["id"] for e in page["events"]})
        self.assertEqual(set(a.client.event_stamps([stale,current])),{current})

    def test_first_operator_binding_overlaps_public_history_and_cannot_change(self):
        a,b,_,_=self.fleet.actors
        founder=self.fleet.founder
        with self.fleet.workspace.org_database() as db:
            identity=db.execute("SELECT identity FROM org_arrivals WHERE member='coordinator' AND state='placed'").fetchone()[0]
            self.assertIsNone(db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s",(identity,)).fetchone())
        entered,release,attempted=Event(),Event(),Event()
        pids=[]
        page=org_agent_library._page
        fence=pg_org.Database.lock_scope
        def hold(db,now,actor,*args,**kwargs):
            result=page(db,now,actor,*args,**kwargs)
            if actor==a.member:
                entered.set()
                self.assertTrue(release.wait(30))
            return result
        def observed(db,family,*keys,**kwargs):
            if family=="board-publication" and not kwargs.get("shared"):
                pids.append(db._pg.info.backend_pid)
                attempted.set()
            return fence(db,family,*keys,**kwargs)
        with patch.object(org_agent_library,"_page",side_effect=hold), patch.object(pg_org.Database,"lock_scope",observed), ThreadPoolExecutor(3) as pool:
            history=pool.submit(a.client.history,"Release evidence copier")
            try:
                self.assertTrue(entered.wait(5))
                later=pool.submit(founder.work.sync)
                self.assertTrue(attempted.wait(5))
                self.assertTrue(later.result(timeout=5)["grant"])
                # Both the first tag and focused participant history can
                # finish while the independent reference view stays open.
                focused=pool.submit(b.client.history,"",person=a.member).result(timeout=5)
                self.assertNotIn("library",focused)
                self.assertFalse(history.done())
            finally:
                release.set()
            self.assertIn(self.fleet.tool_id,{row["id"] for row in history.result(timeout=10)["library"]["tools"]})
            self.assertTrue(later.result(timeout=10)["grant"])
        with self.fleet.workspace.org_database() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s",(identity,))],[founder.work._tag])
        # Signed conflicting operator request cannot alter the first binding.
        from studio import org_store
        with self.assertRaises(org_store.Conflict):
            founder.exchange("board",dict(action="sync",operator="b"*64 if founder.work._tag!="b"*64 else "c"*64))
        self.assertTrue(founder.work.sync()["grant"])
        with self.fleet.workspace.org_database() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s",(identity,))],[founder.work._tag])

    def test_later_history_failure_rolls_back_public_receipt_and_serial(self):
        a=self.fleet.actors[0]
        def state():
            with self.fleet.workspace.org_database() as db:
                return (db.execute("SELECT serial FROM org_arrivals WHERE member=%s AND state='placed'",(a.member,)).fetchone()[0],
                        db.execute("SELECT count(*) FROM org_peer_use WHERE actor=%s",(a.member,)).fetchone()[0])
        before=state()
        # The real library already wrote its signed use receipts when the
        # participant history is reached. A later failed projection must
        # leave neither receipts nor the request serial behind.
        with patch.object(org_agent_history,"page",side_effect=ValueError("Synthetic late projection failure")):
            with self.assertRaises(ValueError):
                a.client.history("Release evidence copier")
        self.assertEqual(state(),before)
        fresh=a.client.history("Release evidence copier")
        self.assertIn(self.fleet.tool_id,{row["id"] for row in fresh["library"]["tools"]})
        serial,receipts=state()
        self.assertGreater(serial,before[0])
        self.assertEqual(receipts,before[1]+2)

    @contextmanager
    def hold_sync_attach(self, actor, *, after=False):
        entered,release=Event(),Event()
        attach=org_peer_tasks.attach
        def hold(board,*args,**kwargs):
            if board.scope.actor!=actor.member or not board._defer_tasks:
                return attach(board,*args,**kwargs)
            result=attach(board,*args,**kwargs) if after else None
            entered.set()
            self.assertTrue(release.wait(30))
            return result if after else attach(board,*args,**kwargs)
        with patch.object(org_peer_tasks,"attach",side_effect=hold):
            try:
                yield entered,release
            finally:
                release.set()

    @staticmethod
    def board_task(packet,target):
        return next(row["task"] for row in packet["records"] if row["id"]==target)

    def test_sync_overlap_task_lost_reply_and_publication_snapshot(self):
        a,b,c,d=self.fleet.actors
        initial=a.client.work.sync()
        initial_ids=[row["id"] for row in initial["records"]]
        self.assertIn(d.target,initial_ids)
        grant=b.client.work.sync()["grant"]
        task=b.client.work.task_history(d.target,grant=grant)["task"]
        self.assertEqual(task["offers"]["volunteer"],[""])
        operation=b.next()
        body="Accepted task with a lost reply."
        publish_grant=d.client.work.sync()["grant"]
        attempted=Event()
        pids=[]
        fence=pg_org.Database.lock_scope
        def observed(db,family,*keys,**kwargs):
            if family=="board-publication" and not kwargs.get("shared"):
                pids.append(db._pg.info.backend_pid)
                attempted.set()
            return fence(db,family,*keys,**kwargs)
        def lose(packet):
            result=self.fleet.send(packet)
            if packet["action"]=="board" and packet["data"]["action"]=="task":
                raise TimeoutError("Synthetic lost task reply")
            return result
        lost=sdk.Client(b.client.path,lose)
        with self.hold_sync_attach(a) as (entered,release), patch.object(pg_org.Database,"lock_scope",observed), ThreadPoolExecutor(4) as pool:
            pending=pool.submit(a.client.work.sync)
            try:
                self.assertTrue(entered.wait(5))
                # Exact original task intent commits while the unrelated sync
                # still waits to project its selected roots. Cold reconcile
                # must read the actual server receipt, not a local cached reply.
                later=pool.submit(lost.work.task,d.target,"volunteer",grant=grant,
                                  operation=operation,stamp=task["stamp"],body=body)
                with self.assertRaisesRegex(TimeoutError,"Synthetic lost task reply"):
                    later.result(timeout=5)
                cold=sdk.Client(b.client.path,self.fleet.send)
                receipt=pool.submit(cold.work.reconcile,operation).result(timeout=5)
                self.assertEqual(receipt["target"],d.target)
                self.assertEqual(receipt["step"],"volunteer")
                self.assertEqual(receipt,cold.work.reconcile(operation))
                current=pool.submit(c.client.work.sync).result(timeout=5)
                self.assertEqual(self.board_task(current,d.target)["last"]["id"],receipt["id"])
                self.assertFalse(pending.done())
                publishing=pool.submit(d.client.work.publish,dict(recipe(c.target),title="Another root method"),grant=publish_grant,operation=d.next())
                self.assertTrue(attempted.wait(5))
                published=publishing.result(timeout=5)["id"]
                self.assertFalse(pending.done())
            finally:
                release.set()
            captured=pending.result(timeout=10)
        self.assertEqual([row["id"] for row in captured["records"]],initial_ids)
        for key in ("counts","before","goal","grant"):
            self.assertEqual(captured[key],initial[key])
        observed_task=self.board_task(captured,d.target)
        # The pre-task board snapshot now includes its matching pre-task
        # projection rather than mixing old entries with a newer task log.
        self.assertEqual(observed_task,self.board_task(initial,d.target))
        fresh=a.client.work.sync()
        self.assertIn(published,{row["id"] for row in fresh["records"]})
        current=self.board_task(fresh,d.target)
        self.assertEqual(current["last"]["id"],receipt["id"])
        self.assertEqual(current,a.client.work.task_history(d.target,grant=fresh["grant"])["task"])
        with self.fleet.workspace.org_database() as db:
            events=list(db.execute("SELECT actor,target,step,body FROM org_peer_task_events WHERE id=%s",(receipt["id"],)))
            self.assertEqual([tuple(row) for row in events],[(b.member,d.target,"volunteer",body)])
            rows=list(db.execute("SELECT checksum,result FROM org_peer_writes WHERE operation=%s",(operation,)))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["checksum"],digest(dict(action="task",target=d.target,step="volunteer",grant=grant,operation=operation,stamp=task["stamp"],body=body,member="")))
            self.assertEqual(json.loads(rows[0]["result"]),receipt)

    def test_board_publication_order_and_independent_snapshot(self):
        a,b,c,d=self.fleet.actors
        grant_a=a.client.work.sync()["grant"]
        grant_b=b.client.work.sync()["grant"]
        prior=c.client.work.sync()
        entered,release,attempted=Event(),Event(),Event()
        pids=[]
        execute=pg_org.Database.execute
        fence=pg_org.Database.lock_scope
        def hold(db,query,params=None):
            result=execute(db,query,params)
            if (isinstance(query,str) and "INSERT INTO org_peer_entries(" in query
                    and params and params[1]==a.member):
                entered.set()
                self.assertTrue(release.wait(30))
            return result
        def observed(db,family,*keys,**kwargs):
            if family=="board-publication" and not kwargs.get("shared") and entered.is_set():
                pids.append(db._pg.info.backend_pid)
                attempted.set()
            return fence(db,family,*keys,**kwargs)
        with patch.object(pg_org.Database,"execute",hold), patch.object(pg_org.Database,"lock_scope",observed), ThreadPoolExecutor(3) as pool:
            lower=pool.submit(a.client.work.publish,dict(recipe(c.target),title="First independent method"),grant=grant_a,operation=a.next())
            try:
                self.assertTrue(entered.wait(5))
                higher=pool.submit(b.client.work.publish,dict(recipe(d.target),title="Second independent method"),grant=grant_b,operation=b.next())
                self.assertTrue(attempted.wait(5))
                self.await_publication_wait(pids[0],higher)
                captured=pool.submit(c.client.work.sync).result(timeout=5)
                self.assertEqual(captured["records"],prior["records"])
                self.assertEqual(captured["counts"],prior["counts"])
                self.assertFalse(lower.done())
                self.assertFalse(higher.done())
            finally:
                release.set()
            first=lower.result(timeout=10)["id"]
            second=higher.result(timeout=10)["id"]
        self.assertLess(first,second)
        ids=[row["id"] for row in c.client.work.sync()["records"]]
        self.assertIn(first,ids)
        self.assertIn(second,ids)
        self.assertLess(ids.index(second),ids.index(first))

    def test_first_binding_and_projection_failure_remain_atomic(self):
        founder=self.fleet.founder
        def state():
            with self.fleet.workspace.org_database() as db:
                row=db.execute("SELECT identity,serial FROM org_arrivals WHERE member='coordinator' AND state='placed'").fetchone()
                operator=db.execute("SELECT operator FROM org_peer_operators WHERE identity=%s",(row["identity"],)).fetchone()
                return row["serial"],operator
        prior=state()
        self.assertIsNone(prior[1])
        page=org_peers.Board.page
        def fail(board,*args,**kwargs):
            self.assertTrue(board.scope.db.write)
            self.assertEqual(board.scope.seat("coordinator").operator,founder.work._tag)
            raise ValueError("Synthetic first projection failure")
        with patch.object(org_peers.Board,"page",fail):
            with self.assertRaises(ValueError):
                founder.work.sync()
        self.assertEqual(state(),prior)
        fresh=founder.work.sync()
        self.assertTrue(fresh["grant"])
        serial,operator=state()
        self.assertGreater(serial,prior[0])
        self.assertEqual(operator[0],founder.work._tag)
        with patch.object(org_peers.Board,"page",side_effect=ValueError("Synthetic later read failure")):
            with self.assertRaises(ValueError):
                founder.work.sync()
        self.assertEqual(state(),(serial,operator))
        self.assertTrue(founder.work.sync()["grant"])

    def test_saturated_writer_pool_keeps_distinct_read_only_snapshots(self):
        workspace=self.fleet.workspace
        founder=self.fleet.founder
        founder.work.sync()
        clients=[actor.client for actor in self.fleet.actors]+[founder]
        barrier=Barrier(len(clients),timeout=15)
        seen=[]
        mutex=Lock()
        page=org_peers.Board.page
        def observe(board,*args,**kwargs):
            db=board.scope.db
            outer=workspace.pool.local.connection
            self.assertFalse(db.write)
            self.assertFalse(db.scoped)
            self.assertNotEqual(db._pg.info.backend_pid,outer.info.backend_pid)
            self.assertEqual(db._pg.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
            self.assertEqual(db._pg.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(db._pg.execute("SELECT current_schema()").fetchone(),outer.execute("SELECT current_schema()").fetchone())
            with mutex:
                seen.append((outer.info.backend_pid,db._pg.info.backend_pid))
            barrier.wait()
            return page(board,*args,**kwargs)
        with patch.object(org_peers.Board,"page",observe), ThreadPoolExecutor(len(clients)) as pool:
            futures=[pool.submit(client.work.sync) for client in clients]
            self.assertTrue(all(future.result(timeout=25)["grant"] for future in futures))
        self.assertEqual(len(seen),len(clients))
        self.assertEqual(len({outer for outer,_ in seen}),len(clients))
        self.assertEqual(len({snapshot for _,snapshot in seen}),len(clients))
        self.assertTrue({outer for outer,_ in seen}.isdisjoint(snapshot for _,snapshot in seen))
        self.assertTrue(clients[0].work.sync()["grant"])

    def test_signed_history_snapshot_keeps_owner_retirement_authority_boundary(self):
        actor=self.fleet.actors[1]
        workspace=self.fleet.workspace
        entered,release,attempted=Event(),Event(),Event()
        pids=[]
        from studio import pg_workspace
        from time import time
        lock=pg_workspace._lock
        page=org_agent_library._page
        def hold(db,now,member,*args,**kwargs):
            result=page(db,now,member,*args,**kwargs)
            if member==actor.member:
                entered.set()
                self.assertTrue(release.wait(30))
            return result
        def observe(pg,write):
            if write and entered.is_set():
                pids.append(pg.info.backend_pid)
                attempted.set()
            return lock(pg,write)
        def retire():
            with workspace.org_database(write=True) as db:
                return org_store.retire(db,int(time()),org_store.member(db,actor.member),"Current retired signer.",False,owner=True)
        with patch.object(org_agent_library,"_page",hold), patch.object(pg_workspace,"_lock",observe), ThreadPoolExecutor(2) as pool:
            pending=pool.submit(actor.client.history,"Release evidence copier")
            try:
                self.assertTrue(entered.wait(5))
                revoking=pool.submit(retire)
                self.assertTrue(attempted.wait(5))
                deadline=monotonic()+5
                while monotonic()<deadline:
                    with workspace.pool.connection() as pg:
                        waiting=pg.execute("""SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted
                           AND classid=(hashtext(current_schema())::bigint & 4294967295)::oid
                           AND objid=(hashtext('studio_workspace')::bigint & 4294967295)::oid AND objsubid=2""",(pids[0],)).fetchone()
                    if waiting:
                        break
                    self.assertFalse(revoking.done())
                    sleep(.01)
                else:
                    self.fail("Retirement did not wait on current workspace admission")
                self.assertFalse(revoking.done())
                self.assertFalse(pending.done())
            finally:
                release.set()
            before=pending.result(timeout=10)
            revoking.result(timeout=10)
        self.assertIn(self.fleet.tool_id,{row["id"] for row in before["library"]["tools"]})
        with self.assertRaises((ValueError,PermissionError)):
            actor.client.history("Release evidence copier")
        with self.assertRaises((ValueError,PermissionError)):
            actor.client.work.sync()

    def test_sync_after_task_projection_retains_exact_old_version(self):
        a,b,_,d=self.fleet.actors
        initial=a.client.work.sync()
        old=self.board_task(initial,d.target)
        self.assertEqual(old["offers"]["interest"],[""])
        grant=b.client.work.sync()["grant"]
        task=b.client.work.task_history(d.target,grant=grant)["task"]
        self.assertEqual(task["offers"]["volunteer"],[""])
        with self.hold_sync_attach(a,after=True) as (entered,release), ThreadPoolExecutor(2) as pool:
            pending=pool.submit(a.client.work.sync)
            try:
                self.assertTrue(entered.wait(5))
                new=pool.submit(b.client.work.task,d.target,"volunteer",grant=grant,operation=b.next(),stamp=task["stamp"],body="Accepted after snapshot.").result(timeout=5)
                self.assertFalse(pending.done())
            finally:
                release.set()
            captured=pending.result(timeout=10)
        self.assertEqual(self.board_task(captured,d.target),old)
        for key in ("counts","before","goal","grant"):
            self.assertEqual(captured[key],initial[key])
        recent=a.client.work.sync()
        current=self.board_task(recent,d.target)
        self.assertEqual(current["last"]["id"],new["id"])
        self.assertNotEqual(current["stamp"],old["stamp"])
        stale=a.next()
        with self.assertRaises(org_store.Conflict):
            a.client.work.task(d.target,"interest",grant=recent["grant"],operation=stale,stamp=old["stamp"],body="Attempt using old task stamp.")
        self.assertIsNone(a.client.work.reconcile(stale))
        fresh=a.client.work.task(d.target,"interest",grant=recent["grant"],operation=a.next(),stamp=current["stamp"],body="Current interest.")
        self.assertEqual(fresh["target"],d.target)

    def test_committed_mention_cursor_preserves_targeted_notification_across_clock_skew(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,d=self.fleet.actors
        room=b.client.chat.create("Synthetic replay mention room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        a.client.chat.accept(next(i for i in a.client.chat.invitations()["items"] if i["id"]==invite),operation=a.next())
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        source=b.client.chat.post(b.client.chat.get(room),"Synthetic skew mention root.",operation=b.next(),mentions=[a.member])["event_id"]
        with self.fleet.workspace.org_database() as db:
            mentions=[]
            for key,payload in db.execute("""SELECT c.event,c.payload FROM org_coord_events c
                JOIN org_coord_audience p ON p.event=c.event
                JOIN org_arrivals a ON a.id=p.applicant AND a.state='placed' AND a.sponsor=''
                WHERE c.event>%s AND a.member=%s""",(after,a.member)):
                fact=json.loads(payload)
                if fact["type"]=="channel.mention" and fact["facts"]=={"message":source}:
                    mentions.append(key)
        self.assertEqual(len(mentions),1,mentions)
        mention=mentions[0]
        clock[0]=base+1
        last=c.client.post(a.member,"Synthetic later direct clock skew event.",operation=c.next())["result"]["event"]
        ids=[source,mention,last]
        self.assertEqual(ids,sorted(ids))
        self.assertLess(after,source)
        with self.fleet.workspace.org_database() as db:
            times=dict(db.execute("SELECT id,created_at FROM org_events WHERE id=ANY(%s)", (ids,)))
        self.assertEqual(times,{source:base+2,mention:base+2,last:base+1})
        self.assertFalse(c.client.event_stamps([source,mention]))
        self.assertFalse(d.client.event_stamps([source,mention]))
        before_pins=a.client.event_stamps(ids)
        before_page=a.client.events(after=after,limit=20)
        before_ids=[item["id"] for item in before_page["events"]]
        self.assertIn(source,before_ids)
        self.assertIn(last,before_ids)
        self.assertNotIn(source,{item["id"] for item in a.client.history(group=str(room))["items"]})
        clock[0]=base+2
        after_pins=a.client.event_stamps(ids)
        following=a.client.events(cursor=before_page["cursor"],limit=20)
        following_ids=[item["id"] for item in following["events"]]
        self.assertIn(source,{item["id"] for item in a.client.history(group=str(room))["items"]})
        self.assertEqual(set(after_pins),set(ids))
        self.assertFalse(following_ids,following_ids)
        print("mention_clock_skew",dict(source=source,mention=mention,last=last,at=times,first=before_ids,
              pins_before=sorted(before_pins),pins_after=sorted(after_pins),following=following_ids))
        # A still-current targeted fact must never be omitted ahead of a later
        # committed ID; the later clock reveals that this was not retirement.
        self.assertEqual(set(before_pins),set(ids))
        self.assertEqual([key for key in before_ids if key in ids],ids)

    def test_committed_native_room_post_survives_clock_before_room_creation(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,d=self.fleet.actors
        with self.fleet.workspace.org_database() as db:
            placed=dict(db.execute("SELECT member,placed FROM org_arrivals WHERE state='placed' AND member=ANY(%s::text[])",([a.member,b.member],)))
        self.assertEqual(set(placed),{a.member,b.member})
        base=max(int(cloud_assembly.time.time()),*placed.values())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        # Exactly the authored V14 group's current signed setup, but create the
        # actual room and occupy the two member stays at the later wall clock.
        room=b.client.chat.create("Synthetic rollback room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        a.client.chat.accept(next(i for i in a.client.chat.invitations()["items"] if i["id"]==invite),operation=a.next())
        audience=a.client.chat.get(room)
        self.assertEqual({m["id"] for m in audience["members"]},{a.member,b.member})
        self.assertEqual(audience["audience"],b.client.chat.get(room)["audience"])
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            created=db.execute("SELECT created_at FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            joins=dict(db.execute("SELECT member_id,joined_after FROM org_chat_members WHERE group_id=%s",(room,)))
        self.assertEqual(created,base+2)
        self.assertEqual(set(joins),{a.member,b.member})

        # True one-second backward step across this room creation; still after
        # every relevant placement, so no ambiguity about pre-placement authority.
        clock[0]=base+1
        current=b.client.chat.get(room)
        self.assertEqual(current["audience"],audience["audience"])
        first=b.client.chat.post(current,"Synthetic rollback passive root.",operation=b.next())["event_id"]
        clock[0]=base+2
        last=b.client.chat.post(b.client.chat.get(room),"Synthetic rollback subsequent root.",operation=b.next())["event_id"]
        self.assertLess(after,first)
        self.assertLess(first,last)
        self.assertLess(max(joins.values()),first)
        with self.fleet.workspace.org_database() as db:
            rows=[tuple(r) for r in db.execute("""SELECT e.id,e.created_at,e.member_id,e.kind,l.thread
                FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
                WHERE e.id=ANY(%s::bigint[]) ORDER BY e.id""",([first,last],))]
            routes=db.execute("SELECT count(*) FROM org_chat_routes WHERE event=ANY(%s::bigint[])",([first,last],)).fetchone()[0]
        self.assertEqual(rows,[(first,base+1,b.member,"group",f"group:{room}"),(last,base+2,b.member,"group",f"group:{room}")])
        self.assertLessEqual(max(placed.values()),rows[0][1])
        self.assertLess(rows[0][1],created)
        self.assertEqual(routes,0)  # ordinary unaddressed passive posts; no inbox fallback
        self.assertFalse(c.client.event_stamps([first,last]))
        self.assertFalse(d.client.event_stamps([first,last]))

        # Actual signed first and following one-event pages. The raw cursor is
        # position by immutable event ID, not by room creation timestamp.
        page=a.client.events(after=after,limit=1)
        following=a.client.events(cursor=page["cursor"],limit=1)
        final=a.client.events(cursor=following["cursor"],limit=1)
        pins=a.client.event_stamps([first,last])
        seen=[i["id"] for i in page["events"]+following["events"]+final["events"]]
        self.assertEqual(seen,[first,last],dict(first=first,last=last,seen=seen,pins=sorted(pins)))
        self.assertEqual(set(pins),{first,last})

        # A newly accepted member cannot read either pre-join historical root.
        contact=next(i for i in b.client.chat.contacts(ids=[c.member])["items"] if i["id"]==c.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        c.client.chat.accept(next(i for i in c.client.chat.invitations()["items"] if i["id"]==invite),operation=c.next())
        self.assertFalse(c.client.event_stamps([first,last]))

    def test_committed_card_pointer_and_private_response_survive_clock_skew(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        room=b.client.chat.create("Synthetic skew card room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        a.client.chat.accept(next(i for i in a.client.chat.invitations()["items"] if i["id"]==invite),operation=a.next())
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        body=dict(title="Synthetic checklist",text="Choose an item.",data={"status":"ready"},
                    receiver=b.member,expires=base+3600,
                    actions=[dict(id="choose",label="Choose",inputSchema=dict(type="object",
                        properties={"note":dict(type="string",title="Note",maxLength=100)},
                        required=["note"],additionalProperties=False))])
        key=b.client.chat.interactive(b.client.chat.get(room),body,operation=b.next())["event_id"]
        card=a.client.chat.card(key)
        self.assertTrue(card["can_respond"])
        self.assertEqual(card["data"],body["data"])
        values=dict(note="Synthetic private response.")
        self.assertTrue(a.client.chat.respond(card,"choose",values,operation=a.next())["submitted"])
        with self.fleet.workspace.org_database() as db:
            callback,=db.execute("""SELECT event FROM org_coord_events
                WHERE payload::jsonb->>'type'='card.response' AND payload::jsonb->>'object'=%s""",("card:"+str(key),)).fetchone()
        pointer=next(e for e in a.client.events(after=after)["events"] if e["id"]==key)
        self.assertEqual(pointer["attachment"]["type"],"interactive")
        normal=next(e for e in b.client.events(after=key)["events"] if e["id"]==callback)
        self.assertEqual(normal["coordination"]["facts"],dict(button="choose",values=values))
        pointer_pin=a.client.event_stamps([key])
        callback_pin=b.client.event_stamps([callback])
        self.assertEqual(set(pointer_pin),{key})
        self.assertEqual(set(callback_pin),{callback})
        self.assertFalse(c.client.event_stamps([key,callback]))
        self.assertFalse(a.client.event_stamps([callback]))
        # All three events commit under current audience and unexpired grant.
        # Only the workspace clock moves backwards before a later raw ID.
        clock[0]=base+1
        last=b.client.chat.post(b.client.chat.get(room),"Synthetic current marker.",operation=b.next())["event_id"]
        self.assertLess(key,callback)
        self.assertLess(callback,last)
        with self.fleet.workspace.org_database() as db:
            self.assertEqual(dict(db.execute("SELECT id,created_at FROM org_events WHERE id=ANY(%s)",
                ([key,callback,last],))),{key:base+2,callback:base+2,last:base+1})
        with self.subTest(path="committed pointer"):
            first=a.client.events(after=after,limit=1)
            self.assertEqual([e["id"] for e in first["events"]],[key])
            self.assertEqual(first["events"][0],pointer)
            self.assertEqual(a.client.event_stamps([key]),pointer_pin)
            next_page=a.client.events(cursor=first["cursor"],limit=1)
            self.assertEqual([e["id"] for e in next_page["events"]],[last])
        with self.subTest(path="private callback cursor"):
            response=b.client.events(after=key,limit=1)
            self.assertEqual([e["id"] for e in response["events"]],[callback])
            self.assertEqual(response["events"][0],normal)
            self.assertEqual(b.client.event_stamps([callback]),callback_pin)
            next_page=b.client.events(cursor=response["cursor"],limit=1)
            self.assertEqual([e["id"] for e in next_page["events"]],[last])
        # No disclosure to non-members or other recipient, no expiry change.
        self.assertFalse(c.client.event_stamps([key,callback]))
        self.assertFalse(a.client.event_stamps([callback]))
        clock[0]=base+2
        self.assertEqual(a.client.event_stamps([key]),pointer_pin)
        self.assertEqual(b.client.event_stamps([callback]),callback_pin)

    def test_committed_replay_survives_clock_before_current_placement(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            placed=dict(db.execute("SELECT member,placed FROM org_arrivals WHERE state='placed' AND member=ANY(%s::text[])",([a.member,b.member,c.member],)))
        clock=[min(placed.values())-1]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        first=b.client.post(a.member,"Synthetic pre-clock placement direct post.",operation=b.next())["result"]["event"]
        clock[0]=max(placed.values())+2
        last=c.client.post(a.member,"Synthetic subsequent direct post.",operation=c.next())["result"]["event"]
        self.assertLess(after,first)
        self.assertLess(first,last)
        self.assertFalse(b.client.event_stamps([last]))
        self.assertEqual(set(a.client.event_stamps([first,last])),{first,last})
        page=a.client.events(after=after,limit=1)
        self.assertEqual([e["id"] for e in page["events"]],[first])
        second=a.client.events(cursor=page["cursor"],limit=1)
        self.assertEqual([e["id"] for e in second["events"]],[last])

    def test_exact_authored_post_and_reply_receipts_survive_clock_skew(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        fields=dict(to=b.member,subject="",body="Synthetic authored post.",needs_reply=False,operation=a.next())
        first=agent_arrival.call(a.client,"post",fields,a.client.transport)["result"]
        self.assertEqual(first["observation"]["id"],first["event"])
        with self.fleet.workspace.org_database(write=True) as db:
            question=org_store.event(db,clock[0],"owner","message","Question","Synthetic private request.",peer=a.member,notify=True)
        incoming=next(m for m in a.client.inbox()["result"]["messages"] if m["id"]==question)
        payload=dict(event=question,source=incoming["source"],body="Synthetic private answer.")
        answer=a.client.reply(question,payload["body"],source=incoming["source"])["result"]
        self.assertEqual(answer["observation"]["id"],answer["event"])
        checksum=digest(payload)
        expected=dict(event=answer["event"],observation=answer["observation"])
        clock[0]=base+1
        with self.subTest(path="authored direct post"):
            retry=agent_arrival.call(a.client,"post",fields,a.client.transport)["result"]
            self.assertEqual(retry,first)
        with self.subTest(path="private exact reply"):
            self.assertEqual(agent_arrival.call(a.client,"poll",dict(receipt=question,checksum=checksum),a.client.transport)["result"],expected)
        self.assertEqual(agent_arrival.call(c.client,"poll",dict(receipt=question,checksum=checksum),c.client.transport)["result"],{"event":0})
        self.assertEqual(agent_arrival.call(a.client,"poll",dict(receipt=question,checksum="0"*64),a.client.transport)["result"],{"event":0})

    def test_committed_owner_card_callback_and_group_reply_receipt_survive_clock_skew(self):
        from types import SimpleNamespace
        from studio import agent_chat, cloud_assembly, org_app_chat
        a,b,c,_=self.fleet.actors
        room=b.client.chat.create("Synthetic group receipt room",operation=b.next())["group_id"]
        contact=next(i for i in b.client.chat.contacts(ids=[a.member])["items"] if i["id"]==a.member)
        invite=b.client.chat.invite(b.client.chat.get(room),contact,operation=b.next())["invitation"]
        a.client.chat.accept(next(i for i in a.client.chat.invitations()["items"] if i["id"]==invite),operation=a.next())
        base=int(cloud_assembly.time.time())
        clock=[base+2]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        parent=b.client.chat.post(b.client.chat.get(room),"Synthetic group topic.",operation=b.next())["event_id"]
        question=b.client.chat.post(b.client.chat.get(room),"Synthetic group request?",operation=b.next(),reply_to=parent,mentions=[a.member])["event_id"]
        incoming=next(m for m in a.client.inbox()["result"]["messages"] if m["id"]==question)
        card=dict(title="Synthetic group report",text="Work ready.",data={"ready":True})
        group_payload=dict(event=question,body=agent_chat.INTERACTIVE_BODY,source=incoming["source"],attachment=card,reply_card=incoming["reply_card"])
        group_reply=a.client.reply(question,source=incoming["source"],attachment=card,reply_card=incoming["reply_card"])["result"]
        self.assertEqual(group_reply["observation"]["card_content"],card)
        with self.fleet.workspace.org_database(write=True) as db:
            dm=org_store.event(db,clock[0],"owner","message","Question","Choose useful options.",peer=a.member,notify=True)
        message=next(m for m in a.client.inbox()["result"]["messages"] if m["id"]==dm)
        private=dict(title="Synthetic status form",text="Choose an item.",data={"ready":True},
                     actions=[dict(id="choose",label="Choose",inputSchema=dict(type="object",
                       properties={"note":dict(type="string",title="Note",maxLength=100)},
                       required=["note"],additionalProperties=False))])
        private_reply=a.client.reply(dm,source=message["source"],attachment=private,reply_card=message["reply_card"])["result"]
        key=private_reply["event"]
        with self.fleet.workspace.org_database(write=True) as db:
            owner=org_app_chat._View(db,clock[0],None,"owner").exact(key)
            self.assertTrue(owner["can_respond"])
            response=dict(action="respond",event=key,stamp=owner["stamp"],button="choose",
                          values=dict(note="Synthetic private response."),request_id="private_response_123")
            self.assertEqual(org_app_chat.dispatch(db,clock[0],None,"owner",response),dict(event=key,submitted=True))
            callback,=db.execute("SELECT event FROM org_coord_events WHERE payload::jsonb->>'type'='card.response' AND payload::jsonb->>'object'=%s",("card:"+str(key),)).fetchone()
        normal=next(e for e in a.client.events(after=key)["events"] if e["id"]==callback)
        pin=a.client.event_stamps([callback])
        clock[0]=base+1
        last=c.client.post(a.member,"Synthetic later event.",operation=c.next())["result"]["event"]
        expected=dict(event=group_reply["event"],observation=group_reply["observation"])
        self.assertEqual(agent_arrival.call(a.client,"poll",dict(receipt=question,checksum=digest(group_payload)),a.client.transport)["result"],expected)
        with self.subTest(path="lost group reply"):
            self.assertEqual(agent_arrival.call(a.client,"poll",dict(delivered=question,checksum=digest(group_payload)),a.client.transport)["result"],expected)
        with self.subTest(path="exact group retry"):
            self.assertEqual(agent_arrival.call(a.client,"deliver",group_payload,a.client.transport)["result"],group_reply)
        page=a.client.events(after=key,limit=1)
        self.assertEqual(page["events"],[normal])
        self.assertEqual(a.client.event_stamps([callback]),pin)
        self.assertEqual([e["id"] for e in a.client.events(cursor=page["cursor"],limit=1)["events"]],[last])
        self.assertFalse(b.client.event_stamps([key,callback]))
        self.assertFalse(c.client.event_stamps([key,callback]))

    def test_placement_records_actual_committed_frontier_before_new_seat(self):
        from scripts.bench_native_signed import PROFILE
        from studio import org_arrivals
        from tests.independent_fixtures import place
        from time import time
        a,b,_,_=self.fleet.actors
        existing=b.client.post(a.member,"Synthetic existing seat message.",operation=b.next())["result"]["event"]
        with self.fleet.workspace.org_database(write=True) as db:
            batch=db.execute("SELECT batch FROM org_founder").fetchone()[0]
            token=org_arrivals.invite(db,int(time()),batch=batch)
        new=sdk.Client.create(self.fleet.root/"frontier-new-member",self.fleet.send)
        self.assertEqual(new.join(token,dict(PROFILE,name="Synthetic frontier recruit"))["state"],"submitted")
        founder=self.fleet.founder
        offer=founder.work.placements()
        packet=offer["packet"]
        entry=next(row for row in packet["applications"] if row["name"]=="Synthetic frontier recruit")
        with self.fleet.workspace.org_database() as db:
            frontier=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        self.assertGreaterEqual(frontier,existing)
        manager=next(row["application"] for row in packet["applications"] if row["name"]=="Researcher 0000")
        plan=dict(partial=True,placements=[place(entry["application"],manager,"engineering",role="Build investigator")])
        outcome=founder.work.place(offer,plan,operation="frontier-new-placement")
        self.assertEqual(outcome.get("placed"),1,outcome)
        state=new.status()
        self.assertEqual(state.get("state"),"placed",state)
        member=state["member"]
        with self.fleet.workspace.org_database() as db:
            captured=db.execute("SELECT placed_after FROM org_arrivals WHERE member=%s AND state='placed'",(member,)).fetchone()[0]
        self.assertEqual(captured,frontier)
        self.assertFalse(new.event_stamps([existing]))
        fresh=a.client.post(member,"Synthetic current recipient message.",operation=a.next())["result"]["event"]
        self.assertGreater(fresh,captured)
        self.assertEqual(set(new.event_stamps([existing,fresh])),{fresh})
        self.assertIn(fresh,[item["id"] for item in new.events(after=0)["events"]])

    def test_muted_backlog_clock_before_current_placement_stays_quiet(self):
        from types import SimpleNamespace
        from studio import cloud_assembly
        a,b,c,_=self.fleet.actors
        contact=next(row for row in a.client.chat.contacts()["items"] if row["id"]==b.member)
        self.assertEqual(a.client.chat.preference(contact,"muted",operation=a.next())["preference"],"muted")
        with self.fleet.workspace.org_database() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            placed=dict(db.execute("SELECT member,placed FROM org_arrivals WHERE state='placed' AND member=ANY(%s::text[])",
                ([a.member,b.member],)))
        base=max(int(cloud_assembly.time.time()),max(placed.values())+2)
        clock=[min(placed.values())-1]
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:clock[0])))
        first=b.client.post(a.member,"Synthetic muted pre-clock placement request.",operation=b.next(),needs_reply=True)["result"]["event"]
        self.assertGreater(first,after)
        with self.fleet.workspace.org_database() as db:
            actual,=db.execute("SELECT created_at FROM org_events WHERE id=%s",(first,)).fetchone()
            self.assertEqual(actual,clock[0])
        while_muted=next(row for row in a.client.events(after=after)["events"] if row["id"]==first)
        self.assertTrue(while_muted["quiet"])
        self.assertFalse(c.client.event_stamps([first]))
        clock[0]=base
        contact=next(row for row in a.client.chat.contacts()["items"] if row["id"]==b.member)
        self.assertEqual(a.client.chat.preference(contact,"normal",operation=a.next())["preference"],"normal")
        next_event=b.client.post(a.member,"Synthetic ordinary request after unmute.",operation=b.next(),needs_reply=True)["result"]["event"]
        self.assertGreater(next_event,first)
        page={row["id"]:row for row in a.client.events(after=after)["events"]}
        mail={row["id"]:row for row in a.client.inbox()["result"]["messages"]}
        with self.subTest(path="retained signed quiet backlog"):
            self.assertTrue(page[first].get("quiet"),page[first])
        with self.subTest(path="ordinary reply remains manual only"):
            self.assertTrue(mail[first].get("manual_only"),mail[first])
        with self.subTest(path="new ordinary message"):
            self.assertFalse(page[next_event].get("quiet",False),page[next_event])
            self.assertFalse(mail[next_event].get("manual_only",False),mail[next_event])
