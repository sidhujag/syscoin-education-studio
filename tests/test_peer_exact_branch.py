"""Exact signed contribution reads must remain scoped to their own task."""
from contextlib import contextmanager
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peers, org_store as store
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads,index_exists,trace_statements
from tests.test_peer_records import evidence, recipe, records
from tests.test_agent_peer_tools import echo


class ExactBranch(TestCase):
    def fixture(self):
        from tests.test_peer_tasks import Tasks
        t=setup_fixture(self,Tasks())
        return t

    def check(self):
        t=self.fixture()
        ref=t.post(t.dan,recipe(t.key))
        t.post(t.bob,evidence(ref,"fail","Synthetic contrary evidence"))
        pending=t.post(t.dan,dict(recipe(t.key),format="tool",artifact=echo()))
        bob_page=t.bob.sync()
        bob=bob_page["grant"]
        cam=t.cam.sync()
        card=records(cam)[pending]
        def fetch():
            return t.bob.fetch(ref,grant=bob)
        def inspect():
            return t.cam.review_source(card,grant=cam["grant"])
        self.assertTrue(fetch()["record"]["contested"])
        self.assertEqual(inspect()["artifact"],echo())

        def measured(read):
            with measure_reads() as work:
                value=read()
            return value,work.blocks
        reads=(fetch,inspect)
        before=[measured(read) for read in reads]
        t.archive_tasks()
        for (expected,small),read in zip(before,reads):
            actual,large=measured(read)
            self.assertEqual(actual,expected)
            self.assertLessEqual(large,small+40)
        with t.p.db() as db:
            db.execute("DROP INDEX org_peer_references")
        # Pure historical read on a legacy image preserves the same output
        # without creating an optional index. The signed receiver has its
        # own ordinary existing writer/installation contract.
        with store.database(t.p.path) as db:
            first=org_peers._current(db,bob_page["actor"],t.p.now)
            reviewer=org_peers._current(db,cam["actor"],t.p.now)
            self.assertEqual(org_peers._contribution_board(first,ref).fetch(ref),before[0][0])
            self.assertEqual(org_peers.methods.inspect(org_peers._contribution_board(reviewer,pending),
                                                      pending,digest(card["review"])),before[1][0])
            self.assertFalse(index_exists(db,"org_peer_references"))

    def test_exact_fetch_and_review_do_not_project_unrelated_goal_archive(self):
        self.check()

    def test_missing_index_uses_same_plan_with_temp_namesake(self):
        t=self.fixture()
        ref=t.post(t.dan,recipe(t.key))
        actor=t.bob.sync()["actor"]
        with t.p.db() as db:
            scope=org_peers._current(db,actor,t.p.now)
            db.execute("DROP INDEX org_peer_references")
            with trace_statements() as before:
                expected=org_peers._contribution_board(scope,ref).fetch(ref)
            db.execute("CREATE TEMP TABLE org_peer_references (id bigint) ON COMMIT DROP")
            with trace_statements() as after:
                actual=org_peers._contribution_board(scope,ref).fetch(ref)
        self.assertEqual(expected,actual)
        self.assertEqual(before,after)


    def test_exact_signed_task_and_review_decisions_ignore_archive(self):
        self.check_decisions()


    def check_decisions(self):
        from studio import org_peer_methods as review, agent_wasm
        from studio.agent_peers import Client
        from tests.test_peer_signoffs import CASES
        t=self.fixture();p=t.p;root=t.key
        def measured(read):
            with measure_reads() as work:
                value=read()
            return value,work.blocks
        t.act(t.dan,'volunteer')
        output=t.post(t.dan,recipe(root));t.post(t.bob,evidence(output,'fail','Independent negative check'))
        request=t.request(t.ada,'changes',t.dan,body='Address the contrary result.')
        bob_grant=t.bob.sync()['grant']
        pending=t.post(t.dan,dict(recipe(root),format='tool',artifact=echo()))
        page=t.cam.sync();actor=page['actor'];card=records(page)[pending];inner=card['review'];grant=page['grant']
        def native_read():
            with p.db() as db:return review.source(db,actor,inner['id'],inner['version'],p.now)
        source,small=measured(native_read)
        before=t.ada.task_history(root,grant=request['grant'])
        self.assertEqual(before['task']['stamp'],request['stamp'])
        t.archive_tasks()
        with p.db() as db:db.execute('ANALYZE org_peer_entries,org_peer_task_events,org_peer_artifacts')
        self.assertEqual(t.ada.task_history(root,grant=request['grant']),before)
        large,work=measured(native_read);self.assertEqual(large,source);self.assertLessEqual(work,small+100)
        def deny():
            with self.assertRaises(ValueError):t.ada.task(**dict(request,step='approve',operation='contested-denial'))
        _,work=measured(deny);self.assertLess(work,500)
        accepted,work=measured(lambda:t.ada.task(**request))
        self.assertEqual(accepted['state'],'changes');self.assertLess(work,500)
        self.assertEqual(t.ada.reconcile(request['operation']),accepted)
        self.assertTrue(t.bob.fetch(output,grant=bob_grant)['record']['contested'])
        def lost(packet):
            answer=p.exchange(packet)
            if packet["data"]["action"]=="review_tool":
                raise TimeoutError('Synthetic lost review receipt')
            return answer
        broken=Client(t.cam.agent,lost)
        def evaluate():
            with self.assertRaises(TimeoutError):
                broken.review_tool(card,grant=grant,operation='exact-check',decision='evaluate',cases=CASES)
        _,work=measured(evaluate);self.assertLess(work,500)
        self.assertEqual(t.cam.resume('exact-check'),dict(id=pending,state='checked'))
        refreshed=records(t.cam.sync(before=pending+1))[pending]
        with patch.object(agent_wasm,'run',side_effect=AssertionError('No execution on review approval or stale request')):
            with self.assertRaises(ValueError):
                t.cam.review_tool(card,grant=grant,operation='stale-review',decision='approve',reason='Stale offer.')
            checked,work=measured(lambda:t.cam.review_tool(refreshed,grant=grant,operation='exact-sign',decision='approve',reason='Reviewed exact examples.'))
            self.assertEqual(checked,dict(id=pending,state='checked'));self.assertLess(work,500)
            self.assertEqual(t.cam.reconcile('exact-sign'),checked)
            with p.db() as db:final=next(r for r in review.reviews(db,'coordinator',p.now) if r['id']==inner['id'])
            def approve():
                with p.db() as db:return review.act(db,'coordinator',final,p.now,'approve',reason='Exact tested public source.')
            released,work=measured(approve)
            self.assertEqual(released,dict(id=pending,state='active'));self.assertLess(work,500)
        self.assertEqual(t.bob.fetch(pending,grant=bob_grant)['artifact'],echo())
        self.assertTrue(t.bob.fetch(output,grant=bob_grant)['record']['contested'])
        with p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_task_events WHERE target=%s AND step='changes'",(root,)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_task_events WHERE target=%s AND step='release' AND output=%s",(root,pending)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='peer_review'").fetchone()[0],1)
