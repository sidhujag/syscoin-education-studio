"""A signed chart reads work evidence without constructing unused action menus."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_tasks
from studio.agent_store import digest
from tests import test_peer_standing_roles as fixture


class TaskSummary(TestCase):
    def exercise(self, postgres=False):
        f = fixture.StandingRoles()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p = f.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)

        root=f.post()
        published=f.post(kind="contribution",target=root)
        f.act(root,"approve","Useful proof.",name="Ada",person="Bo")
        check=f.post("Cal","evidence",target=published,result="pass",receipt=digest("check"),sample=digest("case"))
        f.post("Cal","evidence",target=published,result="used",receipt=digest("use"),sample=digest("case-2"),validation=digest("check"))
        private=f.post(audience="team")
        f.post(kind="contribution",target=private)
        f.act(private,"changes","Check another case.",name="Ada",person="Bo")
        previous=f.post()
        old=f.post(kind="contribution",target=previous)
        f.act(previous,"approve","Previous proof.",name="Ada",person="Bo")
        bo=f.by["Bo"]
        bo.withdraw(old,grant=bo.sync()["grant"],operation="withdraw-previous")
        f.post(kind="record",body="Ad hoc coordination without task evidence.")
        empty=f.post()
        f.act(root,"interest","A future direction.")
        grant=bo.sync()["grant"]
        history=bo.task_history(empty,grant=grant)
        self.assertTrue(history["task"]["offers"])
        self.assertTrue(history["task"]["stamp"])

        attach=org_peer_tasks.attach
        def full(board,**kwargs):
            if "actions" in kwargs:
                kwargs["actions"]=True
            return attach(board,**kwargs)
        def snapshots():
            return [p.call(dict(action="preview",standing=standing)) for standing in (False,True)]
        def compare():
            with patch.object(org_peer_tasks,"attach",full):
                expected=snapshots()
            with patch.object(org_peer_tasks,"_choices",wraps=org_peer_tasks._choices) as choices:
                actual=snapshots()
            self.assertEqual(actual,expected)
            self.assertFalse(choices.called)
            return actual
        initial=compare()
        evidence=fixture.member(initial[1]["packet"])["evidence"]
        self.assertEqual(evidence["peer_work"]["adopters"],1)
        self.assertEqual(evidence["task_work"]["approved"],1)
        self.assertEqual(evidence["task_work"]["changes_requested"],1)
        self.assertTrue(evidence["past_public_work"])

        with p.db() as db:
            def clone(key, count=1, **changes):
                row=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(key,)).fetchone(),**changes)
                fields=[k for k in row if k!="id"]
                db.executemany(f"INSERT INTO org_peer_entries({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                               [tuple(row[k] for k in fields)]*count)
            clone(empty,12000)
            db.execute("ANALYZE")
        self.assertEqual(compare(),initial)
        with p.db() as db:
            # Restored receipts with broken lineage remain held; they still
            # participate in original public history and exact chart stamps.
            clone(published,target=999999999)
            clone(check,target=999999999)
        malformed=compare()
        self.assertNotEqual(malformed[1]["stamp"],initial[1]["stamp"])
        self.assertEqual(bo.task_history(empty,grant=grant),history)
        # A real current task action still consumes its own exact stamp.
        f.act(empty,"interest","An additional direction.")
        self.assertEqual(p.call(p.decision("current-chart",
            lambda packet: dict(placements=list(fixture.current(packet).values()))))["changed"],0)

    def test_signed_summary(self):
        self.exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Disposable PostgreSQL fixture required")
    def test_signed_summary_postgres(self):
        self.exercise(postgres=True)
