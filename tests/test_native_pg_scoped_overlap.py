"""Actual signed different-root/pair overlap, with no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from scripts.bench_native_signed import Fleet
from studio import org_agent_history, org_agent_library, org_arrival_mail, org_peer_tasks, org_store, pg_org, sdk
from studio.agent_store import digest
from tests.test_peer_records import recipe
from tests.native_pg_fixture import native_workspace


class ScopedOverlap(TestCase):
    def setUp(self):
        workspace=self.enterContext(native_workspace())
        root=Path(self.enterContext(TemporaryDirectory()))
        self.fleet=Fleet(workspace,root,4)
        self.fleet.seed()

    def test_distinct_pairs_complete_before_first_event_identity_allocated(self):
        a,b,c,d=self.fleet.actors
        started, release=Event(),Event()
        original=org_arrival_mail._handoff
        def held(db,now,actor,recipient,subject,body,reply=None):
            if body=="Held independent pair":
                self.assertEqual(actor,a.member)
                started.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,recipient,subject,body,reply)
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

    def test_public_history_overlaps_reads_and_tasks_but_not_publication(self):
        a,b,c,d=self.fleet.actors
        query="Release evidence copier"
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
                post=pool.submit(b.client.post,a.member,query+" is ready.",operation=b.next()).result(timeout=5)
                event=post["result"]["event"]
                task=pool.submit(c.client.work.task,d.target,step,grant=grant,operation=c.next(),stamp=stamp,body="Current unrelated task update.")
                self.assertEqual(task.result(timeout=5)["target"],d.target)
                self.assertFalse(pending.done())
                publish=pool.submit(d.client.work.publish,dict(recipe(d.target),title=query),grant=publish_grant,operation=d.next())
                self.assertTrue(attempted.wait(5))
                self.await_publication_wait(pids[0],publish)
                self.assertFalse(publish.done())
            finally:
                release.set()
            history=pending.result(timeout=10)
            self.assertIn(event,{row["id"] for row in history["items"]})
            old=assert_library(history)
            published=publish.result(timeout=10)["id"]
        self.assertNotIn(published,{row["id"] for row in old["contributions"]})
        with self.fleet.workspace.org_database() as db:
            receipts=dict(db.execute("SELECT resource,result_digest FROM org_peer_use WHERE actor=%s",(a.member,)))
        self.assertEqual(receipts["tools"],digest(old["tools"]))
        self.assertEqual(receipts["knowledge"],digest({key:old[key] for key in ("notes","contributions","guides","lessons") if key in ("notes","contributions") or old.get(key)}))
        fresh=assert_library(a.client.history(query))
        self.assertIn(published,{row["id"] for row in fresh["contributions"]})
        self.assertEqual(a.client.history(query)["library"],fresh)
        with self.fleet.workspace.org_database() as db:
            self.assertEqual(dict(db.execute("SELECT resource,count(*) FROM org_peer_use WHERE actor=%s GROUP BY resource",(a.member,))),{"knowledge":2,"tools":1})

    def test_first_operator_binding_waits_for_public_history_and_cannot_change(self):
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
                self.await_publication_wait(pids[0],later)
                # A focused participant history has no reference publication
                # dependency and need not wait behind the pending first tag.
                focused=pool.submit(b.client.history,"",person=a.member).result(timeout=5)
                self.assertNotIn("library",focused)
                self.assertFalse(later.done())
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
                self.await_publication_wait(pids[0],publishing)
            finally:
                release.set()
            captured=pending.result(timeout=10)
            published=publishing.result(timeout=10)["id"]
        self.assertEqual([row["id"] for row in captured["records"]],initial_ids)
        for key in ("counts","before","goal","grant"):
            self.assertEqual(captured[key],initial[key])
        observed_task=self.board_task(captured,d.target)
        self.assertEqual(observed_task["last"]["id"],receipt["id"])
        self.assertEqual(observed_task,a.client.work.task_history(d.target,grant=captured["grant"])["task"])
        self.assertIn(published,{row["id"] for row in a.client.work.sync()["records"]})
        with self.fleet.workspace.org_database() as db:
            events=list(db.execute("SELECT actor,target,step,body FROM org_peer_task_events WHERE id=%s",(receipt["id"],)))
            self.assertEqual([tuple(row) for row in events],[(b.member,d.target,"volunteer",body)])
            rows=list(db.execute("SELECT checksum,result FROM org_peer_writes WHERE operation=%s",(operation,)))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["checksum"],digest(dict(action="task",target=d.target,step="volunteer",grant=grant,operation=operation,stamp=task["stamp"],body=body,member="")))
            self.assertEqual(json.loads(rows[0]["result"]),receipt)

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
