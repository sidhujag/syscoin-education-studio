"""Signed Board writes hydrate only the goal records they actually need."""
from contextlib import contextmanager
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from studio import org_peers
from tests.native_pg_metrics import advance_fixture_identity, measure_reads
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


    def test_signed_withdraw_scales_with_the_selected_branch(self):
        # Same signed operation on paired equivalent branches, before and
        # after importing unrelated closed work. Measure only real SELECTs
        # through the existing native PostgreSQL instrumentation.
        for count in (0,2400):
            with self.subTest(unrelated=count):
                branches=[]
                for side in ("baseline","candidate"):
                    root=self.publish(self.a,self.ga,need(),f"{count}-{side}-root")
                    output=self.publish(self.a,self.ga,recipe(root),f"{count}-{side}-out")
                    proof=self.publish(self.b,self.gb,evidence(output,"pass",f"{count}-{side}"),f"{count}-{side}-check")
                    branches.append((root,output,proof))
                if count:
                    with self.w.db(write=True) as db:
                        sample=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(branches[0][0],)).fetchone())
                        fields=list(sample)
                        base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
                        db.executemany(f"INSERT INTO org_peer_entries({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                            (tuple(dict(sample,id=base+i+1,state="closed")[k] for k in fields) for i in range(count)))
                        advance_fixture_identity(db,"org_peer_entries")
                        db.execute("ANALYZE org_peer_entries")
                (before_root,before_out,before_check),(root,output,check)=branches
                start=perf_counter()
                with patch.object(org_peers,"_withdraw_roots",return_value=None), hydrated("amend") as before_seen, measure_reads() as before:
                    result=self.a.withdraw(before_out,grant=self.ga,operation=f"{count}-baseline-withdraw",reason="New method")
                before_time=perf_counter()-start
                self.assertEqual(result,{"id":before_out,"state":"withdrawn"})
                start=perf_counter()
                with hydrated("amend") as seen, measure_reads() as after:
                    result=self.a.withdraw(output,grant=self.ga,operation=f"{count}-candidate-withdraw",reason="New method")
                after_time=perf_counter()-start
                self.assertEqual(result,{"id":output,"state":"withdrawn"})
                self.assertGreaterEqual(len(before_seen[0]),count+6)
                self.assertEqual(seen,[{root,output,check}])
                print("PEER_WITHDRAW_PG",dict(unrelated=count,
                    baseline=dict(rows=len(before_seen[0]),queries=len(before.statements),blocks=before.blocks,traced_s=round(before_time,4)),
                    candidate=dict(rows=len(seen[0]),queries=len(after.statements),blocks=after.blocks,traced_s=round(after_time,4))))
                if count:
                    self.assertLess(after.blocks,before.blocks)
                cold=Client(self.w.reopen(0),self.w.transport)
                with hydrated("amend") as retry:
                    self.assertEqual(cold.withdraw(output,grant=self.ga,operation=f"{count}-candidate-withdraw",reason="New method"),result)
                self.assertEqual(retry,[])
                with self.w.db() as db:
                    for ident in (before_out,output):
                        self.assertEqual(tuple(db.execute("SELECT state,reason FROM org_peer_entries WHERE id=%s",(ident,)).fetchone()),
                                         ("withdrawn","New method"))
                    self.assertEqual(db.execute("SELECT count(*) FROM org_peer_writes WHERE operation=%s",
                                               (f"{count}-candidate-withdraw",)).fetchone()[0],1)

    def test_signed_withdraw_exact_record_ancestry_and_evidence(self):
        root=self.publish(self.a,self.ga,need(),"root")
        output=self.publish(self.a,self.ga,recipe(root),"method")
        check=self.publish(self.b,self.gb,evidence(output,"pass","check"),"check")
        unrelated=self.publish(self.a,self.ga,need(),"unrelated")
        note=dict(kind="record",title="Decision",body="Consider the evidence.")
        standalone=self.publish(self.b,self.gb,note,"standalone")
        parent=check
        chain=[]
        for i in range(12):
            parent=self.publish(self.b,self.gb,dict(note,target=parent),f"record-{i}")
            chain.append(parent)
        sibling=self.publish(self.b,self.gb,dict(note,target=check),"sibling")
        with hydrated("amend") as seen:
            self.assertEqual(self.b.withdraw(chain[-1],grant=self.gb,operation="linked-withdraw"),
                             {"id":chain[-1],"state":"withdrawn"})
        self.assertEqual(seen,[{root,output,check,*chain}])
        with hydrated("amend") as seen:
            self.assertEqual(self.b.withdraw(standalone,grant=self.gb,operation="standalone-withdraw"),
                             {"id":standalone,"state":"withdrawn"})
        self.assertEqual(seen,[{standalone}])
        with hydrated("amend") as seen:
            self.assertEqual(self.b.withdraw(check,grant=self.gb,operation="check-withdraw"),
                             {"id":check,"state":"withdrawn"})
        self.assertEqual(seen,[{root,output,check}])
        with hydrated("amend") as seen:
            self.assertEqual(self.a.withdraw(unrelated,grant=self.ga,operation="root-withdraw"),
                             {"id":unrelated,"state":"withdrawn"})
        self.assertEqual(seen,[{unrelated}])
        # This sibling is still stored but its now-withdrawn parent prevents
        # the current ordinary mutation. Compare the original full Board.
        with patch.object(org_peers,"_withdraw_roots",return_value=None):
            before=self.denied(self.b.withdraw,sibling,grant=self.gb,operation="sibling-before")
        self.assertEqual(self.denied(self.b.withdraw,sibling,grant=self.gb,operation="sibling-after"),before)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT state FROM org_peer_entries WHERE id=%s",(sibling,)).fetchone()[0],"active")

    def test_signed_withdraw_denied_matches_full_history_control(self):
        root=self.publish(self.a,self.ga,need(),"root")
        output=self.publish(self.a,self.ga,recipe(root),"method")
        old=self.publish(self.a,self.ga,recipe(root,replaces=output),"replacement")
        other=self.publish(self.b,self.gb,need(),"other")
        hidden=self.w.leads["marketing"].work
        hg=hidden.sync()["grant"]
        private=self.publish(hidden,hg,need(audience="team"),"private-root")
        for i,key in enumerate((root,output,old,private,other,2**62,"bad",True)):
            client,grant=(self.a,self.ga) if key==other or key==output else (self.b,self.gb)
            with self.subTest(key=key):
                with patch.object(org_peers,"_withdraw_roots",return_value=None):
                    before=self.denied(client.withdraw,key,grant=grant,operation=f"before-{i}")
                after=self.denied(client.withdraw,key,grant=grant,operation=f"after-{i}")
                self.assertEqual(after,before)
