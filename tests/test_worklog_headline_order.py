"""Owner assignment headline follows the latest current signed work receipt."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_wasm, cloud_view, org_peer_access, org_peers, org_store, pg_workspace
from tests.borrowed_fixture import setup_fixture
from tests import peer_reviews, test_peer_tasks as tasks
from tests.test_agent_tools import copy_tool
from tests.test_peer_records import need, recipe, records

class Headlines(TestCase):
    def setup_tasks(self):
        t=setup_fixture(self,tasks.Tasks())
        p=t.p
        return t,p

    def empty_log(self):
        t,p=self.setup_tasks()
        actor=t.dan.sync()["actor"]
        first=t.post(t.bob,need(exclusive=True))
        second=t.post(t.bob,dict(need(exclusive=True),title="Second reservation"))
        for root in (second,first):
            t.dan.claim(root,grant=t.dan.sync()["grant"],operation=f"legacy-{root}")
        def empty_schema():
            with org_store.database(p.path) as db:
                return db.execute("SELECT count(*) FROM org_peer_task_events").fetchone()[0]==0
        self.assertTrue(empty_schema())
        roster=cloud_view.snapshot(p.service.swarm,p.now,owner=True)["members"]
        item=next(m["assignment"] for m in roster if m["id"]==actor)
        self.assertEqual(item["key"],f"peer:{second}")
        self.assertTrue(item["active"])
        self.assertTrue(empty_schema()) # reading never creates a task event

    def exercise(self):
        t,p=self.setup_tasks()
        actor=t.dan.sync()["actor"]
        older=t.key
        newer=t.post(t.bob,dict(need(),title="Second task"))
        def act(key, client, step, to=None, **kw):
            t.key=key
            return t.act(client,step,to,**kw)
        def headline():
            roster=cloud_view.snapshot(p.service.swarm,p.now,owner=True)["members"]
            return next(m["assignment"] for m in roster if m["id"]==actor)
        act(newer,t.dan,"volunteer")
        self.assertEqual(headline()["key"],f"peer:{newer}")
        act(older,t.dan,"volunteer")
        first=headline()
        with self.subTest(stage="latest-own-volunteer"):
            self.assertEqual(first["key"],f"peer:{older}")
        t.key=newer
        request=t.request(t.dan,"update",body="Latest update on the second task.")
        committed=t.dan.task(**request)
        self.assertEqual(headline()["key"],f"peer:{newer}")
        act(older,t.dan,"update",body="Latest update on the first task.")
        with self.subTest(stage="latest-own-update"):
            self.assertEqual(headline()["key"],f"peer:{older}")
        self.assertEqual(t.dan.task(**request),committed)
        self.assertEqual(headline()["key"],f"peer:{older}")
        t.key=newer
        stale=t.request(t.dan,"update",body="An outdated task snapshot.")
        act(newer,t.cam,"volunteer")
        self.assertRaises(ValueError,t.dan.task,**stale)
        with self.subTest(stage="unrelated-member-update"):
            self.assertEqual(headline()["key"],f"peer:{older}")
        self.assertEqual(headline()["at"],p.now)
        # Contribution IDs order contributions, not the separate task log.
        # Incomparable streams retain the previous root-order tie.
        t.post(t.dan,recipe(newer))
        self.assertEqual(headline()["key"],f"peer:{newer}")
        t.post(t.dan,recipe(older))
        self.assertEqual(headline()["key"],f"peer:{older}")
        act(older,t.ada,"approve",t.dan)
        self.assertEqual(headline()["key"],f"peer:{newer}")
        act(newer,t.ada,"approve",t.dan)
        self.assertEqual(headline()["key"],f"peer:{newer}")
        self.assertFalse(headline()["active"])
        # Claims without a task receipt likewise retain the deterministic
        # root fallback (their reservation ID is not a task-log ID).
        first=t.post(t.bob,need(exclusive=True))
        second=t.post(t.bob,dict(need(exclusive=True),title="Second reservation"))
        for root in (second,first):
            t.dan.claim(root,grant=t.dan.sync()["grant"],operation=f"headline-{root}")
        self.assertEqual(headline()["key"],f"peer:{second}")
        self.assertTrue(headline()["active"])
        # Current exact owner and ordinary signed task shapes never expose the
        # internal chronology witness.
        t.key=older
        task=t.view(t.dan)
        self.assertNotIn("task_receipts",task)
        self.assertNotIn("_release_id",str(task))
        self.assertNotIn("assignment",next(m for m in cloud_view.snapshot(p.service.swarm,p.now,owner=False)["members"] if m["id"]==actor))

    def release(self):
        t,p=self.setup_tasks()
        actor=t.dan.sync()["actor"]
        older=t.key
        newer=t.post(t.bob,dict(need(),title="Second task"))
        t.key=newer
        t.act(t.dan,"volunteer")
        def headline():
            roster=cloud_view.snapshot(p.service.swarm,p.now,owner=True)["members"]
            return next(m["assignment"]["key"] for m in roster if m["id"]==actor)
        tool=copy_tool()
        tool.pop("tests")
        tool.update(abi=agent_wasm.ABI,runtime="wasmtime=="+agent_wasm.ENGINE)
        candidate=t.post(t.dan,dict(recipe(older),format="tool",artifact=tool))
        self.assertEqual(headline(),f"peer:{newer}")
        # The release event, not the earlier private draft ID, establishes
        # the publication's ordering in the same immutable task-log stream.
        for reviewer,decision,expected in ((t.cam,"evaluate","checked"),(t.cam,"approve","checked"),
                                           (t.aster,"approve","active")):
            page=reviewer.sync()
            card=records(page)[candidate]
            fields=dict(cases=peer_reviews.COPY) if decision=="evaluate" else {}
            receipt=reviewer.review_tool(card,grant=page["grant"],operation=f"review-{expected}-{decision}",
                                         decision=decision,reason="Verified on new examples.",**fields)
            self.assertEqual(receipt["state"],expected)
        self.assertEqual(headline(),f"peer:{older}")
        self.assertNotIn("_release_id",str(t.dan.sync()))
        with org_store.database(p.path) as db:
            for viewer,owner in (("owner",True),(actor,False)):
                scope=org_peer_access.Scope(db,p.now,viewer,owner=owner,read_only=owner)
                normal=org_peers.Board(scope,opportunities=[older,newer])
                ordered=org_peers.Board(scope,opportunities=[older,newer],task_order=True)
                self.assertEqual(normal.records,ordered.records)
                self.assertIsNone(normal.task_receipts)
                if owner:
                    release,=db.execute("SELECT id FROM org_peer_task_events WHERE step='release' AND output=%s",
                                       (candidate,)).fetchone()
                    self.assertEqual(ordered.task_receipts[older,actor],("task",release))
                else:
                    self.assertIsNone(ordered.task_receipts)
        t.act(t.dan,"update",body="The other task has the latest progress.")
        self.assertEqual(headline(),f"peer:{newer}")

    def test_native(self):
        self.exercise()

    def test_release_native(self):
        self.release()

    def test_empty_task_log(self):
        self.empty_log()
