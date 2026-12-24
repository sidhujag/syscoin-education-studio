"""Historical private proposal receipts; independent workers use the signed board."""
from studio import cloud_learning, org_grants, org_initiative as patches, org_store as store
from tests.historical_engineering_fixture import PriorEngineering, REPO, BASE
from tests.test_org_grants import payload


class PriorProposal(PriorEngineering):
    """Seed old proposal metadata directly; no central proposal/turn/queue is executed."""
    def setUp(self):
        super().setUp()
        self.target="historical-engineering-scope"
        with store.database(self.path,write=True) as db:
            grant=org_grants.manage(db,self.now,payload(actor="rpc",team=False,target=self.target),
                                    [dict(action="draft_pr",target=self.target)])
            db.execute("""CREATE TABLE org_patch_scopes(grant_id INTEGER PRIMARY KEY,repo,base,registration,
                epoch,category,goal,proposals,attempts,terms,retired INTEGER DEFAULT 0)""")
            db.execute("INSERT INTO org_patch_scopes VALUES(?,?,?,?,?,'Correctness','Exact amount',2,2,'Prior permission',0)",
                       (grant["id"],REPO,BASE,self.repo["registration"],store.settings(db)["epoch"]))
            db.execute("""CREATE TABLE org_patch_proposals(id INTEGER PRIMARY KEY,grant_id,actor,reviewer,issue,evidence,
                regression,digest,proposed,decision DEFAULT '',reason DEFAULT '',reviewed,job,case_id,predecessor)""")

    def proposal(self,key=1,*,decision="decline",job=None,case=None,predecessor=None):
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,finished_at,charged)
                VALUES(?,'rpc',?,?,?,'historical','completed',?,0)""",
                       (key,store.settings(db)["epoch"],self.now-2,self.now,self.now-1))
            db.execute("""INSERT INTO org_patch_proposals(id,grant_id,actor,reviewer,issue,evidence,regression,digest,
                proposed,decision,reason,job,case_id,predecessor)
                VALUES(?,1,'rpc','engineering','Retained issue','Private observation','Private regression',?,?,?,
                       'Earlier review',?,?,?)""",
                       (key,patches._key(key),key,decision,job,case,predecessor))


class HistoricalInitiative(PriorProposal):
    def test_existing_permission_and_proposal_never_offer_new_central_work(self):
        self.proposal(decision="")
        with store.database(self.path) as db:
            self.assertFalse(patches.targets(db,self.now))
            packet,schema={},dict(properties={})
            self.assertFalse(patches.offer(db,store.member(db,"rpc"),packet,schema,self.now))
            self.assertNotIn("private_engineering",packet)
            self.assertNotIn("repo_change",schema["properties"])
            with self.assertRaisesRegex(store.Conflict,"retired"):
                patches.authorize(db,self.now,1,"rpc",{})
            self.assertFalse(db.execute("SELECT * FROM org_coding").fetchone())

    def test_prior_decline_and_revision_preserve_lineage_but_no_new_permission(self):
        self.proposal()
        self.proposal(2,predecessor=1)
        self.restart()
        with store.database(self.path) as db:
            state=cloud_learning._permissions(db,self.now,[])
            row,=state
            self.assertFalse(row["available"])
            self.assertFalse(row["initiative"]["pending"])
            self.assertEqual(row["initiative"]["used"],2)
            self.assertIn("Proposal #2 revises #1",row["initiative"]["latest"])
            self.assertNotIn("Private observation",str(state))
            self.assertNotIn("Private regression",str(state))
            self.assertFalse(patches.targets(db,self.now))

    def test_private_case_history_bound_to_actual_prior_case(self):
        self.job()
        self.proposal(decision="approve",job=1,case=1)
        with store.database(self.path) as db:
            self.assertEqual(patches.private_case(db,1)[0],"engineering")
            self.assertFalse(patches.private_case(db,2))
            self.assertFalse(patches.attempts(db,self.now,db.execute("SELECT * FROM org_coding WHERE id=1").fetchone()))
