"""Pure historical permission projections, never hosted turn dispatch."""
from unittest import TestCase
from unittest.mock import patch
import json
import os
from studio import cloud_learning, cloud_tools, org_access, org_grants, org_lineage, org_store as store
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


    def lookup(self,actor="rpc",context=None,query="@access",inputs=None):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            return cloud_tools.search(db,store.member(db,actor),query,None,
                         inputs or org_lineage.Inputs(),[],self.now,context=context)


    def test_private_access_tracks_visible_changes_and_expiry_only(self):
        self.permission()  # Register the target before the first grant.
        empty=org_lineage.Inputs()
        self.assertEqual(self.lookup("rpc",{},inputs=empty)["access"]["grants"],[])
        self.grant("engineering",team=True)
        team=org_lineage.Inputs()
        self.lookup("engineering",{},inputs=team)
        with self.db() as db:
            self.assertFalse(empty.current(db,self.now))
            self.assertTrue(team.current(db,self.now+3599))
            self.assertFalse(team.current(db,self.now+3600))
            target=org_grants.view(db,self.now)[0]["target"]
            self.assertTrue(org_grants.claim(db,self.now,"rpc","service_read",target,"one",
                                             evidence="receipt",max_micros=80))
            self.assertFalse(team.current(db,self.now))


    def test_discover_scope_limits_and_unavailable_integration_without_secrets(self):
        self.grant()
        mine=self.lookup()["access"]
        self.assertEqual(mine["ready"],["service_read"])
        self.assertTrue(mine["grants"][0]["managed"])
        self.assertIn("service_write",mine["no_integration"])
        for hidden in ("api.example.invalid","STUDIO_CONNECTION","synthetic-offline","Private owner","/items"):
            self.assertNotIn(hidden,str(mine))
        other=self.lookup("marketing")["access"]
        self.assertEqual(other["approval_required"],["service_read"])
        self.assertEqual(other["grants"],[])
        with self.db() as db:
            target=org_grants.view(db,self.now)[0]["target"]
            self.assertTrue(org_grants.claim(db,self.now,"rpc","service_read",target,"one",
                                        evidence="receipt",max_micros=80))
        self.assertEqual(self.lookup()["access"]["limited"],["service_read"])
        del os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]
        self.assertIn("service_read",self.lookup()["access"]["no_integration"])
        self.assertFalse(self.lookup()["access"]["ready"])
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]="synthetic-new-value"
        renewed=self.lookup()["access"]
        self.assertEqual(renewed["approval_required"],["service_read"])
        self.assertFalse(renewed["ready"])


    def test_private_coordinator_only_no_shared_or_simulated_authority(self):
        self.grant()
        for context in ({"group_request":{"posts":[1]}},{"huddle":{}},{"simulation":True},
                        {"decision_request":{"id":1}},{"voice_request":{"source":"Meet"}}):
            self.assertEqual(self.lookup("coordinator",context),{"matches":[]})
            with self.db() as db:
                self.assertFalse(org_access.offer(db,store.member(db,"coordinator"),context,{},self.now))
        # A separate managed job or voice lookup gets only the member's own scope.
        self.assertFalse(self.lookup("coordinator")["access"]["grants"])
        with self.db() as db:
            self.assertFalse(org_access.offer(db,store.member(db,"rpc"),{}, {},self.now))
        self.assertIn("error",self.lookup(query="@access:other")["access"])
        self.assertNotIn("access",self.lookup(query="some ordinary topic"))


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
