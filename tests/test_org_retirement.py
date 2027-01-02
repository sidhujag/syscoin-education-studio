"""Prior stored receipt attribution never transfers to an unrelated new actor."""
from unittest import TestCase
from studio import org_chat, org_directory, org_knowledge, org_store as store
from tests import historical_work_receipts
from tests import historical_workspace_fixture as historical


class Retirement(TestCase):
    def test_replacement_inherits_neither_history_nor_reputation(self):
        f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        answer="The original member's private task result."
        private="An old member's private lesson."
        dm="Private owner message for the original member."
        f.owner_action("message",member_id="rpc",body=dm)
        with store.database(f.path,write=True) as db:
            old=store.member(db,"rpc")
            note=store.remember(db,f.now,"rpc","personal",old,"lesson","Experiment",private,"Self review")
            historical_work_receipts.record_milestone(db,f.now,"rpc","accepted","fixture","Verified result","Observed.")
            store.event(db,f.now,"rpc","owner","Earlier task",answer)
            successor=store.retire(db,f.now,old,"Reorganize earlier chart.",True,owner=True)
        f.restart()
        with store.database(f.path) as db:
            new=store.member(db,successor)
            self.assertNotEqual(old["id"],new["id"])
            self.assertNotEqual(old["name"],new["name"])
            self.assertEqual((new["role"],new["parent_id"],new["sector"]),
                             (old["role"],old["parent_id"],old["sector"]))
            self.assertFalse(db.table_exists("org_minds"))
            self.assertFalse(store.member(db,"rpc",active=False)["active"])
            items=org_chat.history(db,f.now,"dm:rpc")["items"]
            self.assertEqual({item["body"] for item in items},{dm,answer})
            self.assertFalse(org_chat.history(db,f.now,"dm:"+successor)["items"])
            for table,column in (("org_notes","member_id"),("org_milestones","member_id")):
                counts=dict(db.execute(f"SELECT {column},count(*) FROM {table} GROUP BY {column}"))
                self.assertGreater(counts["rpc"],0)
                self.assertNotIn(successor,counts)
            self.assertFalse(org_knowledge.visible(db,[note],sector=new["sector"],member_id=successor,
                                                   group_ids=store.ancestors(db,new)))
            self.assertFalse(db.table_exists("org_member_stores"))
            context=org_directory.private(db,new,f.now)
            for absent in (answer,dm,private,"Verified result"):
                self.assertNotIn(absent,str(context))
        with self.assertRaises(ValueError):
            f.owner_action("message",member_id="rpc",body="One more request.")
        f.request.assert_not_called()
