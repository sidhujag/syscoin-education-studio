"""Prior stored receipt attribution never transfers to an unrelated new actor."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase
from tests import historical_brain_fixture as org_brain
from studio import org_chat, org_growth, org_sessions, org_store as store
from tests import historical_workspace_fixture as historical


class Retirement(TestCase):
    def test_historical_replacement_inherits_neither_history_nor_reputation(self):
        f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        answer="The original member's private task result."
        private="An old member's private lesson."
        dm="Private owner message for the original member."
        f.owner_action("message",member_id="rpc",body=dm)
        with store.database(f.path,write=True) as db:
            old=store.member(db,"rpc")
            store.remember(db,f.now,"rpc","personal",old,"lesson","Experiment",private,"Self review")
            org_growth._record(db,f.now,"rpc","accepted","fixture","Verified result","Observed.")
            historical_sessions.install(db,include_workflow=False)
            db.execute("INSERT INTO org_member_stores(actor,memory,history) VALUES('rpc','prior-memory','prior-history')")
            store.event(db,f.now,"rpc","owner","Earlier task",answer)
            successor=store.retire(db,f.now,old,"Reorganize earlier chart.",True,owner=True)
        f.restart()
        with store.database(f.path) as db:
            new=store.member(db,successor)
            self.assertNotEqual(old["id"],new["id"])
            self.assertNotEqual(old["name"],new["name"])
            self.assertEqual((new["role"],new["turns"],new["focus"]),(old["role"],0,""))
            self.assertFalse(store.member(db,"rpc",active=False)["active"])
            items=org_chat.history(db,f.now,"dm:rpc")["items"]
            self.assertEqual({item["body"] for item in items},{dm,answer})
            self.assertFalse(org_chat.history(db,f.now,"dm:"+successor)["items"])
            for table,column in (("org_notes","member_id"),("org_milestones","member_id"),("org_member_stores","actor")):
                counts=dict(db.execute(f"SELECT {column},count(*) FROM {table} GROUP BY {column}"))
                self.assertGreater(counts["rpc"],0)
                self.assertNotIn(successor,counts)
            context=org_brain.prepare(db,new,{},f.now)[0]
            for absent in (answer,dm,private,"prior-memory","prior-history"):
                self.assertNotIn(absent,str(context))
        with self.assertRaises(ValueError):
            f.owner_action("message",member_id="rpc",body="One more request.")
        f.request.assert_not_called()
