"""Archived ordinary usage remains truthful without a retired hosted writer."""
from studio import cloud_learning, cloud_usage, cloud_view, org_expenses, org_outcome_costs, org_store as store
from tests.historical_workspace_fixture import History


class UnspentStatus(History):
    def turn(self, *, charged, counts=(None,None)):
        # Import the exact completed historical record, not a runnable turn
        # or another provider receipt. A dispatched row has its original pin.
        with store.database(self.path,write=True) as db:
            original=org_expenses.current(db)
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
                charged,sent_at,finished_at,input_tokens,output_tokens)
                VALUES(1,'rpc',1,%s,%s,'historical-fixture','failed',%s,%s,%s,%s,%s)""",
                (self.now-5,self.now+60,int(charged),self.now-5,self.now,*counts))
            if charged:
                org_expenses.bind(db,self.now-5,"turn:1","ordinary","rpc")
            db.execute("UPDATE org_control SET epoch=2,goal='Another objective' WHERE id=1")
            self.assertNotEqual(org_expenses.current(db),original)
        return original

    def check(self, original, charged, counts):
        # Both current views and cold repeated accounting reads must preserve
        # the former epoch's physical row and never invent another charge.
        for step in (2,3):
            self.restart()
            revision=self.path.revision()
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(tuple(db.execute("SELECT epoch FROM org_control").fetchone()),(2,))
                self.assertEqual([tuple(row) for row in db.execute(
                    "SELECT epoch,status,charged,input_tokens,output_tokens,finished_at FROM org_turns")],
                    [(1,"failed",int(charged),*counts,self.now)])
                view=cloud_learning.view(db,self.now+step)
                if charged:
                    obj,=view["objectives"]
                    self.assertEqual(view["objectives"],org_outcome_costs.oversight(db,self.now+step)["objectives"])
                    self.assertEqual((obj["objective"],obj["current"],obj["attempts"],obj["charges"],obj["failed"],
                                      obj["inputs"],obj["outputs"],obj["reported_micros"],obj["unknown"]),
                                     (original,False,1,1,1,*counts,11,0))
                    receipt,=view["confirmed_usage"]
                    self.assertEqual((receipt["usage_ref"],receipt["objective"],receipt["cost_micros"]),("turn:1",original,11))
                else:
                    self.assertEqual(view["objectives"],[])
                    self.assertNotIn("ordinary",view["costs"])
                    self.assertEqual(view["confirmed_usage"],[])
                self.assertEqual(view["unpriced"],[])
                # The central voice aggregate is not the ordinary turn ledger.
                self.assertIsNone(cloud_usage.summary(db,self.now+step)["inputs"])
            self.assertEqual(cloud_view.snapshot(self.swarm,self.now+step)["usage"]["calls"],int(charged))
            self.assertEqual(self.usage()["calls"],int(charged))
            self.assertEqual(self.path.revision(),revision)

    def test_legacy_receipt_is_read_only_and_epoch_scoped(self):
        original=self.turn(charged=False)
        with store.database(self.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,self.now+1,dict(action="cost_receipt",request_id="old-unspent",
                    usage_ref="turn:1",cost_micros=11))
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_receipts").fetchone()[0],0)
        self.check(original,False,(None,None))
        self.request.assert_not_called()

    def test_late_nonzero_usage_never_refunded_or_duplicated(self):
        original=self.turn(charged=True,counts=(19,3))
        with store.database(self.path,write=True) as db:
            waiting,=cloud_learning.view(db,self.now+1)["unpriced"]
            self.assertEqual((waiting["usage_ref"],waiting["objective"]),("turn:1",original))
            # The current owner can reconcile the missing USD price once;
            # this is not the removed hosted provider settlement mechanism.
            data=dict(action="cost_receipt",request_id="old-charge",usage_ref="turn:1",cost_micros=11)
            receipt=cloud_learning.decide(db,self.now+1,data)
            self.assertEqual(cloud_learning.decide(db,self.now+2,data),receipt)
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,self.now+2,dict(data,request_id="refund",cost_micros=0))
            self.assertEqual([tuple(row) for row in db.execute("SELECT charge_ref,cost_micros FROM org_cost_receipts")],
                             [("turn:1",11)])
        self.check(original,True,(19,3))
        self.request.assert_not_called()
