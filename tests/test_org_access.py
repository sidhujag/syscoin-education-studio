"""Current owner permissions and private historical context; no hosted turn."""
from unittest import TestCase
from unittest.mock import patch
import json
import os
from studio import cloud_learning, org_access, org_grants, org_store as store
from tests.historical_workspace_fixture import History
from tests import test_org_requests as regular


class MemberAccess(TestCase):
    def setUp(self):
        f=History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f=f
        self.path,self.now=f.path,f.now
        self.enterContext(patch.dict(os.environ,{},clear=True))
        # Reconstruct the read-only prior work-on projection without
        # enabling an actual Service, route, or provider.
        f.update("UPDATE org_control SET enabled=1")

    def db(self):
        return store.database(self.path,write=True)


    def permission(self,actor="rpc",request="example",**changes):
        os.environ.update(CLOUD_SERVICE_CONNECTIONS=json.dumps([regular.profile("service_read")]),
                          STUDIO_CONNECTION_SAMPLE_KEY="synthetic-offline-service")
        with self.db() as db:
            board=cloud_learning.view(db,self.now)
            target=next(t["target"] for t in board["targets"] if t["action"]=="service_read")
            payload=dict(action="grant",request_id=request,scope=board["scope"],operation="service_read",
                   target=target,actor=actor,team=False,day_limit=2,limit_micros=100,max_micros=80,
                   managed=True,evidence="Private owner evidence",remedy="Private owner remedy",
                   expires_at=self.now+3600,confirm=True)
            return dict(payload,**changes)


    def grant(self,*args,**kwargs):
        p=self.permission(*args,**kwargs)
        with self.db() as db:
            return cloud_learning.decide(db,self.now,p)["result"]


    def grants(self):
        with store.database(self.path) as db:
            return org_grants.view(db,self.now)


    def test_private_context_guard_for_retained_records(self):
        self.assertTrue(org_access.private({}))
        self.assertTrue(org_access.private({"voice_request":{"source":"Studio call"}}))
        for context in ({"group_request":{"posts":[1]}},{"huddle":{}},{"simulation":True},
                        {"decision_request":{"id":1}},{"voice_request":{"source":"Meet"}},
                        {"team_result":{}}, {"reading_project":1}):
            self.assertFalse(org_access.private(context))

    def test_current_owner_grant_scope_and_expiry_keep_original_accounting(self):
        self.grant("engineering",team=True)
        with self.db() as db:
            item,=org_grants.view(db,self.now)
            target=item["target"]
            self.assertIsNotNone(org_grants.find(db,self.now,"rpc","service_read",target))
            self.assertIsNone(org_grants.find(db,self.now,"marketing","service_read",target))
            self.assertIsNotNone(org_grants.find(db,self.now+3599,"rpc","service_read",target))
            self.assertIsNone(org_grants.find(db,self.now+3600,"rpc","service_read",target))
            self.assertIsNotNone(org_grants.claim(db,self.now,"rpc","service_read",target,"one",
                                                evidence="receipt",max_micros=80))
            self.assertEqual(tuple(org_grants._usage(db,self.now,item["id"])),(0,80,1))
            self.assertIsNone(org_grants.claim(db,self.now,"rpc","service_read",target,"two",
                                             evidence="another",max_micros=80))
        del os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]
        with self.db() as db:
            grant,=cloud_learning.view(db,self.now)["grants"]
            self.assertFalse(grant["available"])
            self.assertEqual((grant["spent_micros"],grant["held_micros"]),(0,80))

    def test_historical_pause_metadata_survives_current_owner_review_and_revoke(self):
        old=self.grant()
        with self.db() as db:
            paused=cloud_learning.decide(db,self.now,dict(action="pause",id=old["id"],
                revision=old["revision"],request_id="owner-pause"))["result"]
            # Explicit historical pause evidence, not a current actor decision route.
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES('coordinator',1,?,?,'fixture','completed')""",(self.now,self.now+60)).lastrowid
            db.execute("""CREATE TABLE org_grant_pauses(
                grant_id INTEGER PRIMARY KEY REFERENCES org_grants(id),revision INTEGER NOT NULL,
                actor TEXT NOT NULL REFERENCES org_members(id),turn INTEGER UNIQUE NOT NULL REFERENCES org_turns(id),
                cause TEXT NOT NULL,at INTEGER NOT NULL)""")
            db.execute("INSERT INTO org_grant_pauses VALUES(?,?,?,?,?,?)",
                       (old["id"],paused["revision"],"coordinator",turn,"a safety review",self.now))
        with store.database(self.path) as db:
            grant,=cloud_learning.view(db,self.now)["grants"]
            self.assertEqual(grant["pause"],dict(actor="coordinator",at=self.now,cause="a safety review"))
            self.assertEqual(grant["status"],"paused")
        with self.db() as db:
            cloud_learning.decide(db,self.now,dict(action="revoke",id=old["id"],
                revision=paused["revision"],request_id="owner-revoke"))
        grant,=self.grants()
        self.assertEqual(grant["status"],"revoked")
        self.assertEqual(grant["pause"]["cause"],"a safety review")

    def test_only_visible_grant_revision_can_be_paused_in_owner_control(self):
        first=self.grant()
        second=self.grant("marketing","second")
        with self.db() as db:
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,self.now,dict(action="pause",id=first["id"],revision=99,request_id="stale"))
            cloud_learning.decide(db,self.now,dict(action="revoke",id=first["id"],revision=first["revision"],request_id="revoke"))
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,self.now,dict(action="revoke",id=first["id"],revision=first["revision"],request_id="again"))
        self.assertEqual({g["id"]:g["status"] for g in self.grants()},{first["id"]:"revoked",second["id"]:"active"})


class PostgresMemberAccess(MemberAccess):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        from studio import pg_workspace
        pool=self.enterContext(pg_pool())
        super().setUp()
        with patch.object(pg_workspace,"_initial_image",return_value=self.path.read_bytes()):
            self.path=self.f.path=self.f.swarm.db_path=pg_workspace.Workspace(pool,None)
