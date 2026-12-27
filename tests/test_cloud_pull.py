"""Historical draft evidence only: no GitHub calls or new publication."""
from studio import cloud_pull, org_engineering, org_store as store
from tests.historical_engineering_fixture import PriorEngineering, REPO, BASE, HEAD, RAW


class HistoricalDraft(PriorEngineering):
    def test_unknown_delivery_blocks_another_publication_of_the_case(self):
        self.job()
        self.draft()
        self.job(2,marker=False,receipt=False)
        with store.database(self.path) as db:
            self.assertEqual(cloud_pull.unresolved_case(db,REPO,BASE,"Original issue"),1)
            self.assertIsNone(cloud_pull.unresolved_case(db,REPO,"b"*40,"Original issue"))
            self.assertTrue(cloud_pull.claimed(db,1))
            self.assertFalse(cloud_pull.claimed(db,2))
        self.assertTrue(self.read(1)["unconfirmed"])

    def test_local_and_remote_facts_stay_distinct_for_case_recall(self):
        self.job()
        self.draft(state="open",number=17,report={"head":HEAD,"ci":"passed","status":"open","number":17},tries=1)
        seen=self.read(1)
        self.assertTrue(seen["unconfirmed"])
        self.assertNotIn("ci",seen)
        self.assertNotIn("head",seen)
        self.assertEqual(seen["url"],"https://github.com/"+REPO+"/pull/17")
        self.assertNotIn(RAW,repr(seen))

    def test_commit_mismatch_cannot_be_presented_as_the_tested_revision(self):
        exact=cloud_pull._commit(RAW,BASE,HEAD)
        self.assertEqual(exact["parents"],[BASE])
        self.assertEqual(exact["message"],"Fixture patch\n")
        for args in ((RAW+" ",BASE,HEAD),(RAW,"b"*40,HEAD),(RAW,BASE,"d"*40)):
            with self.assertRaises(org_engineering.Refused): cloud_pull._commit(*args)

    def test_stale_or_unrelated_remote_head_does_not_certify_new_code(self):
        self.job()
        self.draft(state="open",number=17,report={"ci":"passed","head":HEAD})
        self.assertFalse(self.read(1)["unconfirmed"])
        self.update("UPDATE org_coding SET head=%s WHERE id=1","c"*40)
        self.assertIsNone(self.read(1))
