"""Previously reserved turns can settle exactly without authorizing another provider request."""
from studio import cloud_usage, org_store as store, org_turn_history as history
from tests.historical_workspace_fixture import History


class UnspentStatus(History):
    def turn(self, key=1, actor="rpc"):
        self.update("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,charged,sent_at)
            VALUES(%s,%s,1,%s,%s,'historical-fixture','working',1,%s)""",key,actor,self.now-5,self.now+60,self.now-5)

    def test_legacy_receipt_is_read_only_and_epoch_scoped(self):
        self.turn()
        with store.database(self.path,write=True) as db:
            history.receipt(db,1,self.now,None,"failed","Previously refused",unspent=True)
            self.assertEqual(tuple(db.execute("SELECT charged,status,input_tokens,finished_at FROM org_turns").fetchone()),
                             (0,"failed",None,self.now))
        self.restart()
        self.assertEqual(self.usage()["calls"],0)
        self.assertEqual(self.one("SELECT count(*) FROM org_turns")[0],1)

    def test_late_nonzero_usage_never_refunded_or_duplicated(self):
        self.turn()
        with store.database(self.path,write=True) as db:
            history.receipt(db,1,self.now,None,"failed","Lost receipt",uncertain=True)
            usage=cloud_usage.Usage((19,3),{},cost_micros=11)
            history.receipt(db,1,self.now+1,usage,"completed",unspent=True)
            history.receipt(db,1,self.now+2,usage,"completed")
            self.assertEqual(tuple(db.execute("SELECT status,charged,input_tokens,finished_at FROM org_turns").fetchone()),
                             ("failed",1,19,self.now))
            self.assertEqual(cloud_usage.summary(db,self.now+2)["inputs"],19)
        self.assertEqual(self.usage()["calls"],1)
