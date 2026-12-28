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
            db.execute("""CREATE TABLE org_patch_scopes(grant_id BIGINT PRIMARY KEY,repo TEXT,base TEXT,registration TEXT,
                epoch BIGINT,category TEXT,goal TEXT,proposals BIGINT,attempts BIGINT,terms TEXT,retired INTEGER DEFAULT 0)""")
            db.execute("INSERT INTO org_patch_scopes VALUES(%s,%s,%s,%s,%s,'Correctness','Exact amount',2,2,'Prior permission',0)",
                       (grant["id"],REPO,BASE,self.repo["registration"],store.settings(db)["epoch"]))
            db.execute("""CREATE TABLE org_patch_proposals(id BIGINT PRIMARY KEY,grant_id BIGINT,actor TEXT,reviewer TEXT,issue TEXT,evidence TEXT,
                regression TEXT,digest TEXT,proposed BIGINT,decision TEXT DEFAULT '',reason TEXT DEFAULT '',
                reviewed BIGINT,job BIGINT,case_id BIGINT,predecessor BIGINT)""")

    def proposal(self,key=1,*,decision="decline",job=None,case=None,predecessor=None):
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,finished_at,charged)
                VALUES(%s,'rpc',%s,%s,%s,'historical','completed',%s,0)""",
                       (key,store.settings(db)["epoch"],self.now-2,self.now,self.now-1))
            db.execute("""INSERT INTO org_patch_proposals(id,grant_id,actor,reviewer,issue,evidence,regression,digest,
                proposed,decision,reason,job,case_id,predecessor)
                VALUES(%s,1,'rpc','engineering','Retained issue','Private observation','Private regression',%s,%s,%s,
                       'Earlier review',%s,%s,%s)""",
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

    def test_prior_decline_and_revision_preserve_private_lineage_without_hosted_permission(self):
        self.proposal()
        self.proposal(2,predecessor=1)
        self.restart()
        with store.database(self.path) as db:
            state=cloud_learning._permissions(db,self.now,[])
            row,=state
            self.assertFalse(row["available"])
            # Current permission projection deliberately omits the retired
            # central initiative UI, without deleting the private prior audit.
            self.assertNotIn("initiative",row)
            self.assertNotIn("Private observation",str(state))
            self.assertNotIn("Private regression",str(state))
            lineage=list(map(tuple,db.execute("""SELECT id,grant_id,actor,reviewer,decision,predecessor
                FROM org_patch_proposals ORDER BY id""")))
            self.assertEqual(lineage,[(1,row["id"],"rpc","engineering","decline",None),
                                      (2,row["id"],"rpc","engineering","decline",1)])
            self.assertFalse(db.execute("SELECT 1 FROM org_coding").fetchone())
            turns=list(map(tuple,db.execute("SELECT id,member_id,status,charged FROM org_turns ORDER BY id")))
            self.assertEqual(turns,[(1,"rpc","completed",0),(2,"rpc","completed",0)])
            self.assertFalse(patches.targets(db,self.now))

    def test_private_case_history_bound_to_actual_prior_case(self):
        self.job()
        self.proposal(decision="approve",job=1,case=1)
        with store.database(self.path) as db:
            self.assertEqual(patches.private_case(db,1)[0],"engineering")
            self.assertFalse(patches.private_case(db,2))
            self.assertFalse(patches.attempts(db,self.now,db.execute("SELECT * FROM org_coding WHERE id=1").fetchone()))


from unittest import TestCase
from tests.native_pg_fixture import native_workspace


class CurrentNoCentralInitiative(TestCase):
    def test_current_permission_catalog_cannot_admit_a_retired_patch_executor(self):
        now=1800000000
        workspace=self.enterContext(native_workspace("demo",now=now))
        with store.database(workspace,write=True) as db:
            # A retained explicit standing grant is not proof of a current
            # integration offer, and cannot create a proposal or a job.
            target="historical-engineering-scope"
            grant=org_grants.manage(db,now,payload(actor="rpc",team=False,target=target),
                                    [dict(action="draft_pr",target=target)])
            self.assertFalse(patches.installed(db))
            self.assertFalse(patches.targets(db,now))
            packet,schema={},dict(properties={})
            self.assertFalse(patches.offer(db,store.member(db,"rpc"),packet,schema,now))
            self.assertNotIn("private_engineering",packet)
            self.assertNotIn("repo_change",schema["properties"])
            with self.assertRaisesRegex(store.Conflict,"retired"):
                patches.authorize(db,now,grant["id"],"rpc",{})
            self.assertFalse(patches.private_case(db,1))
            self.assertFalse(db.execute("SELECT 1 FROM org_coding").fetchone())
        with store.database(workspace) as db:
            row,=[r for r in cloud_learning._permissions(db,now,[]) if r["id"]==grant["id"]]
            self.assertFalse(row["available"])
            self.assertNotIn("initiative",row)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.table_exists("org_patch_scopes"))
            self.assertFalse(db.table_exists("org_patch_proposals"))
