"""Portal payloads through the coordination HTTP boundary, using local data and no provider calls."""
from importlib.util import find_spec
import json
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if (not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx","httpx2"))):
    raise SkipTest("Requires the coordination API and test client dependencies.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_store
from tests import neutral_portal_fixture as local


API="/api/studio?op="
ORIGIN="https://studio.example.invalid"


class PortalRequests(TestCase):
    def setUp(self):
        fixture=local.Projection()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("offline")))
        self.service=service=fixture.s
        service.config=SimpleNamespace(origin=ORIGIN,alias="",model="",workers=2)
        service.presence=lambda:(fixture.now,True)
        service.swarm.org_deployment="test-build"
        service.identity=Mock()
        self.owner=cloud_identity.Principal("owner@example.invalid","owner",fixture.now+900,fixture.now+300)
        service.identity.validate.return_value=self.owner
        self.token="a"*43
        def confirm(token,expected,pg,*,fresh=True):
            from psycopg.pq import TransactionStatus
            self.assertIs(service.pool.local.connection,pg)
            self.assertFalse(pg.autocommit)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            return token==self.token and expected==self.owner and service.identity.validate(token,fresh=fresh)==expected
        service.identity.confirm_owner_commit.side_effect=confirm
        self.client=self.open()
    def open(self):
        client=self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN,
            headers={"X-Studio-Request":"1","Origin":ORIGIN}))
        client.cookies.set(cloud.SESSION,self.token)
        return client

    def post(self,op,data,status=200):
        result=self.client.post(API+op,json=data)
        self.assertEqual(result.status_code,status,result.text)
        return result.json()

    def state(self):
        with org_store.database(self.service.swarm.db_path) as db:
            ctl=org_store.settings(db)
            return (ctl["version"],ctl["enabled"],db.execute("SELECT count(*) FROM org_turns").fetchone()[0])

    def test_member_standing_is_owner_only_and_has_no_calculation_actions(self):
        from studio import organization
        route=API+"member-standing&member=rpc"
        starting=self.state()
        response=self.client.get(route)
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn("work",response.json())
        self.assertFalse({"calculation_repairs","repair_before"} & response.json().keys())
        self.assertEqual(self.client.get(route+"&before=1").status_code,400)
        payload=dict(request_id="verify",version=starting[0],revision="1",work=2,failed_work=1,
                     expected="null",controls='[{"input":[1,3,5],"expected":3},{"input":[2,4,6],"expected":4}]')
        for user in (self.owner,SimpleNamespace(role="viewer")):
            self.service.identity.validate.return_value=user
            self.post("calculation-check",payload,404)
            self.post("calculation-check",dict(payload,passed=True),404)
        self.assertEqual(self.client.get(route).status_code,403)
        self.service.identity.validate.return_value=self.owner
        with self.assertRaisesRegex(ValueError,"Unknown owner action"):
            organization.act(self.service.swarm,dict(payload,action="calculation_check"))
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id=%s",("verify",)).fetchone())
        # This is a fresh report on every read, not a stored receipt.
        # Wall-clock time can cross a second while the refused actions run.
        before,after=response.json(),self.client.get(route).json()
        first,last=before.pop("as_of"),after.pop("as_of")
        self.assertIs(type(first),int)
        self.assertIs(type(last),int)
        self.assertGreaterEqual(last,first)
        self.assertEqual(after,before)
        self.assertEqual(self.state(),starting)

    def test_retired_and_unknown_owner_actions_share_the_current_version_check(self):
        from studio import organization
        before = self.state()
        for action in ("cancel_coding", "unknown"):
            request = dict(action=action, request_id="unsupported-"+action, version=before[0])
            with self.assertRaises(org_store.Conflict):
                organization.act(self.service.swarm, dict(request, version=before[0]-1))
            with self.assertRaisesRegex(ValueError, "Unknown owner action"):
                organization.act(self.service.swarm, request)
            with org_store.database(self.service.swarm.db_path) as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id=%s",
                                            (request["request_id"],)).fetchone())
        self.assertEqual(self.state(),before)

    def test_retired_hosted_operations_cannot_create_work_or_authorize_provider(self):
        before=self.state()
        for role in ("owner","viewer"):
            self.service.identity.validate.return_value=cloud_identity.Principal("owner@example.invalid",role,
                self.owner.expires_at,self.owner.fresh_until)
            for op,data in (("control",dict(action="start",confirm_spend=True,model="fixture",version=1)),
                            ("sessions",dict(daily=10,revision=0,confirm_spend=True)),
                            ("save-key",dict(value="fixture-only",revision=0)),
                            ("direct",dict(member_id="coordinator",event_id=1,confirm_spend=True)),
                            ("browser",dict(job=1,ticket="a"*64,decision="submit")),
                            ("research-scope",dict(member_id="coordinator",decision="assign",title="Check")),
                            ("research-preview",dict(decision="amend",scope_id=1,scope_revision=1,trial_rule={"target":0.375}))):
                self.post(op,data,404)
        self.assertEqual(self.state(),before)
        self.service.identity.validate.return_value=self.owner
        board=self.client.get(API+"briefing").json()
        for retired in ("research","research_readers","benchmarks","measurements"):
            self.assertNotIn(retired,board)
        with org_store.database(self.service.swarm.db_path) as db:
            for retired in ("org_research_scopes","org_session_policy","org_sessions","org_compute","org_compute_policy"):
                self.assertFalse(db.table_exists(retired))

    def test_nested_duplicates_and_cross_operation_objects_stay_invalid(self):
        before=self.state()
        with patch.object(self.service,"handle",side_effect=AssertionError("Unexpected dispatch")) as handle:
            # A duplicate key in a retained signed/owner message or group
            # declaration must be refused before any current service handler.
            self.assertEqual(self.client.post(API+"group",content='{"title":"Review","title":"Other","members":["coordinator"]}',
                headers={"Content-Type":"application/json"}).status_code,400)
            self.assertEqual(self.client.post(API+"message",content='{"member_id":"coordinator","body":"Question","media":[{"id":"x","id":"y"}]}',
                headers={"Content-Type":"application/json"}).status_code,400)
            for op,data in (("message",dict(member_id="coordinator",body={"text":"Question"})),
                            ("group",dict(title="Review",members=[{"id":"coordinator"}])),
                            ("message",dict(member_id="coordinator",body="Question",media=[{}]))):
                self.post(op,data,400)
            handle.assert_not_called()
        # These scalar-only requests cross the shape filter but are not legal
        # operations. Check the actual handler rejects them before a mutation.
        for op,data in (("message",dict(job=1,ticket="a"*64,decision="submit")),
                        ("group",dict(member_id="coordinator",body="Wrong operation"))):
            self.post(op,data,400)
        self.assertEqual(self.state(),before)

    def test_knowledge_list_and_source_are_repeatable_owner_reads(self):
        before=self.state()
        listing=self.client.get(API+"knowledge&kind=guide")
        self.assertEqual(listing.status_code,200,listing.text[:160])
        body=listing.json()
        self.assertGreater(body["total"],0)
        entry=body["items"][0]
        self.assertNotIn("body",entry)
        request=API+"knowledge&item="+entry["key"]
        first=self.client.get(request).json()
        self.assertEqual(first["item"]["key"],entry["key"])
        self.assertTrue(first["item"]["body"])
        self.assertEqual(first,self.client.get(request).json())
        self.assertEqual(before,self.state())

    def test_knowledge_rejects_invalid_queries_and_unavailable_references(self):
        for query,status in [("kind=role",400),("search="+"a"*241,400),("member=coordinator",400),
                            ("kind=note&kind=guide",400),("item=method:99999",409)]:
            with self.subTest(query=query):
                result=self.client.get(API+"knowledge&"+query)
                self.assertEqual(result.status_code,status,result.text[:160])

    def test_knowledge_and_board_attention_do_not_grant_owner_reads_to_guests(self):
        for role in ("viewer","participant",None):
            self.service.identity.validate.return_value=(
                cloud_identity.Principal("reader@example.invalid",role,self.owner.expires_at,self.owner.fresh_until)
                if role else None)
            for query in ("knowledge","knowledge&item=method:17","peers&resource=attention"):
                with self.subTest(role=role,query=query):
                    result=self.client.get(API+query)
                    self.assertIn(result.status_code,(401,403),result.text[:160])
