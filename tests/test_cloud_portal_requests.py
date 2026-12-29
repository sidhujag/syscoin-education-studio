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
        self.assertEqual(self.client.get(route).json(),response.json())
        self.assertEqual(self.state(),starting)

    def test_retired_hosted_operations_cannot_create_work_or_authorize_provider(self):
        before=self.state()
        for role in ("owner","viewer"):
            self.service.identity.validate.return_value=cloud_identity.Principal("owner@example.invalid",role,
                self.owner.expires_at,self.owner.fresh_until)
            for op,data in (("control",dict(action="start",confirm_spend=True,model="fixture",version=1)),
                            ("sessions",dict(daily=10,revision=0,confirm_spend=True)),
                            ("save-key",dict(value="fixture-only",revision=0)),
                            ("direct",dict(member_id="coordinator",event_id=1,confirm_spend=True)),
                            ("browser",dict(job=1,ticket="a"*64,decision="submit"))):
                self.post(op,data,404)
        self.assertEqual(self.state(),before)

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

    def test_retired_research_assign_denied_but_historical_revision_and_approval_stay_bound(self):
        from studio import org_research
        actor="protocol-research"
        payload=dict(version=1,request_id="old-scope",member_id=actor,decision="assign",title="Client check",
                     brief="Compare all clients.",criterion="Report method support.",trial_rule=None,
                     subjects=["Red","Blue","Green","Amber"])
        before=self.state()
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        self.post("research-scope",payload,403)
        self.service.identity.validate.return_value=self.owner
        self.post("research-scope",payload,400)
        self.post("research-preview",{k:payload[k] for k in ("decision","title","brief","criterion","trial_rule")},400)
        self.assertEqual(self.state(),before)
        self.assertEqual(self.client.get(API+"briefing").json()["research"],[])
        # An archived old assignment is an explicit historical record, not a
        # way of creating a new operation or running a managed worker.
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            result=org_research._create(db,1_800_000_000,org_store.member(db,actor),payload["title"],
                payload["brief"],payload["criterion"],payload["subjects"],rule=None)
            ident=result["scope_id"]
        board=self.client.get(API+"briefing").json()
        item,=board["research"]
        self.assertEqual((item["author"],item["subjects"],item["scope_revision"]),(actor,payload["subjects"],1))
        self.assertIn("no managed worker",item["waiting"])
        amendment=dict(version=1,request_id="research-2",member_id=actor,decision="amend",scope_id=ident,
            scope_revision=1,subjects=["Red"],brief="Check Red separately.",
            criterion="Report method support for Red.",reason="One client per round.")
        self.post("research-scope",dict(amendment,member_id="engineering"),409)
        changed=self.post("research-scope",amendment)
        self.assertEqual(changed["scope_revision"],2)
        self.client=self.open()
        self.assertEqual(self.post("research-scope",amendment),changed)
        self.post("research-scope",dict(amendment,request_id="stale"),409)
        closed=dict(version=1,request_id="research-3",member_id=actor,decision="decline",
                    scope_id=ident,scope_revision=2,reason="Close historical testing.")
        self.assertEqual(self.post("research-scope",closed)["scope_revision"],3)
        self.assertEqual(self.client.get(API+"briefing").json()["research"],[])
        self.assertEqual(self.state(),before)

    def test_historical_amendment_preview_preserves_exact_decimal_and_is_read_only(self):
        from studio import org_research
        actor="protocol-research"
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            receipt=org_research._create(db,1_800_000_000,org_store.member(db,actor),"Compare",
                "Use archived benchmark results.","Measure each result.",["Throughput"],rule=None)
        edit=dict(decision="amend",scope_id=receipt["scope_id"],scope_revision=1,member_id=actor,
                  brief="Measure throughput.",criterion="Check each result.",
                  trial_rule=dict(minimum_executions=2,trial_check="target",comparator="gte",
                                  target="replace",benchmark_minimums={}))
        def submit(token,status,op="research-preview"):
            data=edit if op=="research-preview" else dict(edit,version=1,request_id="target-1",
                                                            subjects=["Throughput"],reason="Refresh terms.")
            body=json.dumps(data).replace('"replace"',token)
            reply=self.client.post(API+op,content=body,headers={"Content-Type":"application/json"})
            self.assertEqual(reply.status_code,status,reply.text)
            return reply.json()
        before=self.client.get(API+"briefing").json()["research"]
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        submit("0.37500000000000001",403)
        self.service.identity.validate.return_value=self.owner
        for op in ("research-preview","research-scope"):
            self.assertEqual(submit("0.37500000000000001",400,op)["code"],"trial_rule")
        self.assertEqual(submit("375e-3",200)["trial_rule"]["target"],0.375)
        self.assertEqual(self.client.get(API+"briefing").json()["research"],before)
        first=submit("0.375",200,"research-scope")
        self.assertEqual(first["scope_revision"],2)
        submit("0.37500000000000001",400,"research-scope")
        self.assertEqual(submit("375e-3",200,"research-scope"),first)
        item,=self.client.get(API+"briefing").json()["research"]
        self.assertEqual(item["trial_rule"]["target"],0.375)

    def test_historical_subject_decisions_use_authoritative_keys_and_correctable_errors(self):
        from studio import org_research
        actor="protocol-research"
        path=self.service.swarm.db_path
        with org_store.database(path,write=True) as db:
            # Seed a past proposal rather than reopening hosted creation.
            receipt=org_research._create(db,1_800_000_000,org_store.member(db,actor),"Compare",
                "Compare both subjects.","Cited result per subject.",["(Bitcoin)","Straße"],rule=None)
            ident=receipt["scope_id"]
            db.execute("UPDATE org_research_scopes SET origin=%s WHERE id=%s",(actor,ident))
            db.execute("UPDATE org_research_versions SET decision='propose',reviewer=%s,trial_rule='{}' WHERE scope=%s",(actor,ident))

        def saved():
            with org_store.database(path) as db:
                return (tuple(db.execute("SELECT revision,open FROM org_research_scopes WHERE id=%s",(ident,)).fetchone()),
                        *[db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                          for table in ("org_research_versions","org_receipts","org_events","org_turns")])

        base=dict(version=1,member_id=actor,scope_id=ident,scope_revision=1,decision="confirm",
                  reason="Preserve the required subjects.",trial_rule=None)
        valid=dict(base,request_id="subject-valid",subjects=["Bitcoin","STRASSE",
                   *(chr(0x20BB7+i)*60 for i in range(6))])
        before=saved()
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        self.post("research-scope",valid,403)
        self.service.identity.validate.return_value=self.owner
        for key,subjects in (("duplicate",["Bitcoin","(BITCOIN)","STRASSE"]),
                             ("missing",["Bitcoin"]),("long",["Bitcoin","STRASSE","𠮷"*61])):
            with self.subTest(key=key):
                error=self.post("research-scope",dict(base,request_id="subject-"+key,subjects=subjects),400)
                self.assertEqual((error["code"],error["field"]),("research_subjects","subjects"))
                self.assertEqual(saved(),before)

        confirmed=self.post("research-scope",valid)
        self.assertEqual(confirmed["scope_revision"],2)
        item,=self.client.get(API+"briefing").json()["research"]
        self.assertEqual(item["subjects"],valid["subjects"])
        after=saved()
        self.assertEqual(self.post("research-scope",valid),confirmed)
        self.post("research-scope",dict(valid,request_id="subject-stale"),409)
        self.assertEqual(saved(),after)

        narrower=dict(base,decision="amend",scope_revision=2,subjects=["Bitcoin"],
                      brief="Compare both subjects.",criterion="Cited result per subject.",request_id="subject-narrow")
        error=self.post("research-scope",narrower,400)
        self.assertEqual((error["code"],error["field"]),("research_subjects","criterion"))
        self.assertEqual(saved(),after)
        amended=self.post("research-scope",dict(narrower,criterion="Cited result for Bitcoin.",request_id="subject-amend"))
        self.assertEqual(amended["scope_revision"],3)
        self.assertEqual(saved()[-1],before[-1])  # no new hosted turn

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
