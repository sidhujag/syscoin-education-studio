"""Narrow native writer acceptance: independent signed roots actually overlap."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import org_peer_tasks, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_tasks as tasks
from tests.test_peer_records import need


class IndependentRoots(TestCase):
    def test_disjoint_task_commit_finishes_while_another_root_is_uncommitted(self):
        t=setup_fixture(self,tasks.Tasks())
        first_root=t.key
        first=t.request(t.dan,"volunteer",body="First root commitment.")
        t.key=t.post(t.bob,dict(need(),title="Independent second opportunity"))
        second_root=t.key
        second=t.request(t.cam,"volunteer",body="Independent root commitment.")
        self.assertNotEqual(first_root,second_root)
        self.assertNotEqual(first["grant"],second["grant"])
        entered,release=Event(),Event()
        original=org_peer_tasks.apply
        def hold(board,data):
            result=original(board,data)
            if data["target"]==first_root:
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("Synthetic first-root commit barrier timed out")
            return result
        with patch.object(org_peer_tasks,"apply",side_effect=hold), ThreadPoolExecutor(2) as pool:
            pending=pool.submit(t.dan.task,**first)
            self.assertTrue(entered.wait(5))
            other=pool.submit(t.cam.task,**second)
            try:
                # Not a statement-count proxy: the second real signed receipt
                # must commit while the first transaction is still held.
                committed=other.result(timeout=5)
                self.assertEqual(committed["target"],second_root)
                self.assertFalse(pending.done())
                # Use an ordinary independent native read snapshot, not a
                # mocked result or shared connection. It sees B but not A.
                with store.database(t.p.path) as db:
                    rows=list(db.execute("SELECT target,step FROM org_peer_task_events WHERE target=ANY(%s::bigint[])",([first_root,second_root],)))
                    self.assertEqual([tuple(r) for r in rows],[(second_root,"volunteer")])
            finally:
                release.set()
            accepted=pending.result(timeout=10)
        self.assertEqual(accepted["target"],first_root)
        for client,request,receipt in ((t.dan,first,accepted),(t.cam,second,committed)):
            self.assertEqual(client.reconcile(request["operation"]),receipt)
        with store.database(t.p.path) as db:
            rows=list(db.execute("SELECT target,step FROM org_peer_task_events WHERE target=ANY(%s::bigint[]) ORDER BY target",([first_root,second_root],)))
            self.assertEqual([tuple(r) for r in rows],[(key,"volunteer") for key in sorted((first_root,second_root))])
