"""Signed Board writes hydrate only the goal records they actually need."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from studio import org_peers
from tests.native_pg_metrics import advance_fixture_identity
from tests.peer_workspace import peer_workspace
from tests.test_peer_records import evidence, need, recipe
from studio.agent_peers import Client


@contextmanager
def hydrated(method):
    """Observe the real signed mutation's already authorized Board projection."""
    calls = []
    original = getattr(org_peers.Board, method)

    def observe(board, *args, **kwargs):
        calls.append(set(board.records))
        return original(board, *args, **kwargs)

    with patch.object(org_peers.Board, method, observe):
        yield calls


class PeerWriteScope(TestCase):
    def setUp(self):
        self.w = self.enterContext(peer_workspace())
        self.a, self.b = (Client(x, self.w.transport) for x in self.w.agents)
        self.ga, self.gb = self.a.sync()["grant"], self.b.sync()["grant"]

    def publish(self, client, grant, item, operation):
        return client.publish(item, grant=grant, operation=operation)["id"]

    def denied(self, fn, *args, **kwargs):
        with self.assertRaises(HTTPStatusError) as error:
            fn(*args, **kwargs)
        return error.exception.response.status_code, error.exception.response.json()

    def test_signed_record_evidence_and_close_skip_unrelated_history(self):
        root = self.publish(self.a,self.ga,need(),"root")
        old = self.publish(self.a,self.ga,recipe(root),"old")
        old_check = self.publish(self.b,self.gb,evidence(old,"pass","old check"),"old-check")
        old_negative = self.publish(self.b,self.gb,evidence(old,"fail","old fault"),"old-negative")
        self.b.withdraw(old_negative,grant=self.gb,operation="withdraw-negative")
        target = self.publish(self.a,self.ga,recipe(root,replaces=old),"replacement")
        check = evidence(target,"pass","validation")
        check_id = self.publish(self.b,self.gb,check,"check")
        other = self.publish(self.a,self.ga,need(),"other")
        with self.w.db(write=True) as db:
            # Real public opportunity shape, but closed and unrelated to the
            # selected contribution, on the very same goal.
            sample = dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(other,)).fetchone())
            fields = list(sample)
            base = db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            count = 1200
            db.executemany(f"INSERT INTO org_peer_entries({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                (tuple(dict(sample,id=base+i+1,state="closed")[k] for k in fields) for i in range(count)))
            advance_fixture_identity(db,"org_peer_entries")
            db.execute("ANALYZE org_peer_entries")

        note = dict(kind="record",title="Decision",body="Keep a shared decision.")
        # Unscoped baseline control for the same real signed path. The root
        # record has no dependencies, so no historical record is needed.
        with patch.object(org_peers,"_publish_roots",return_value=None), hydrated("add") as baseline:
            self.publish(self.b,self.gb,note,"baseline-record")
        self.assertEqual(len(baseline),1)
        self.assertGreaterEqual(len(baseline[0]),count+5)
        with hydrated("add") as seen:
            self.publish(self.b,self.gb,note,"scoped-record")
        self.assertEqual(seen,[set()])

        # Preserve the whole selected branch including the superseded
        # contribution and its current replacement's independent check.
        use = evidence(target,"used","new build",validation=check["receipt"])
        with hydrated("add") as seen:
            used = self.publish(self.b,self.gb,use,"use")
        branch = {root,old,old_check,old_negative,target,check_id}
        self.assertEqual(seen,[branch])
        self.assertTrue(self.a.fetch(target,grant=self.ga)["record"]["recommended"])

        neg = evidence(target,"fail","different output")
        with hydrated("add") as seen:
            self.publish(self.b,self.gb,neg,"negative")
        self.assertEqual(seen,[branch | {used}])
        self.assertTrue(self.a.fetch(target,grant=self.ga)["record"]["contested"])
        with hydrated("amend") as seen:
            result = self.a.close(other,grant=self.ga,operation="close")
        self.assertEqual(seen,[{other}])
        self.assertEqual(result,{"id":other,"state":"closed"})
        cold = Client(self.w.reopen(0),self.w.transport)
        with hydrated("amend") as seen:
            self.assertEqual(cold.close(other,grant=self.ga,operation="close"),result)
        self.assertFalse(seen)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_writes WHERE operation='close'").fetchone()[0],1)

    def test_signed_evidence_denial_matches_full_history_control(self):
        root = self.publish(self.a,self.ga,need(),"root")
        old = self.publish(self.a,self.ga,recipe(root),"old")
        target = self.publish(self.a,self.ga,recipe(root,replaces=old),"new")
        original = evidence(target,"pass","real validation")
        self.publish(self.b,self.gb,original,"pass")
        second_root = self.publish(self.a,self.ga,need(),"second-root")
        second = self.publish(self.a,self.ga,recipe(second_root),"second")
        # A receipt reused on a different branch must still be rejected by
        # the workspace-wide unique receipt check, not the projection.
        duplicate = dict(evidence(second,"pass","other validation"),receipt=original["receipt"])
        hidden = self.w.leads["marketing"].work
        hg = hidden.sync()["grant"]
        hidden_root = self.publish(hidden,hg,need(audience="team"),"private-root")
        hidden_target = self.publish(hidden,hg,recipe(hidden_root),"private-method")
        cases = [duplicate, evidence(old,"pass","stale"), evidence(root,"pass","wrong kind"),
                 evidence(hidden_target,"pass","private"), evidence(2**62,"pass","absent"),
                 evidence("bad","pass","malformed"), evidence(True,"pass","wrong type"),
                 dict(evidence(target,"pass","repeat"),sample=original["sample"])]
        for i,item in enumerate(cases):
            with self.subTest(i=i):
                with patch.object(org_peers,"_publish_roots",return_value=None):
                    before = self.denied(self.b.publish,item,grant=self.gb,operation=f"baseline-{i}")
                after = self.denied(self.b.publish,item,grant=self.gb,operation=f"candidate-{i}")
                self.assertEqual(after,before)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_proofs").fetchone()[0],1)
        init = org_peers.Board.__init__
        def full(board, scope, **kwargs):
            init(board,scope,**dict(kwargs,opportunities=None))
        for i,key in enumerate((second_root,target,hidden_root,2**62,"bad")):
            with self.subTest(close=i):
                with patch.object(org_peers.Board,"__init__",full):
                    before = self.denied(self.b.close,key,grant=self.gb,operation=f"baseline-close-{i}")
                after = self.denied(self.b.close,key,grant=self.gb,operation=f"candidate-close-{i}")
                self.assertEqual(after,before)
