"""Actual signed different-root/pair overlap, with no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from scripts.bench_native_signed import Fleet
from studio import org_arrival_mail, org_peer_tasks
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
