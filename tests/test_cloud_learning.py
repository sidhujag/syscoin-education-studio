"""Cold owner routes, exact permission scopes and study receipts. No deployment required."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_learning as desk, cloud_snapshot, cloud_source
from studio import org_fleet, org_grants, org_learning, org_public, org_store as store
from tests.test_org_grants import payload, REPO
from tests.test_org_learning import DESIGN, SAMPLE, NOW
from tests.test_rpc_runbook import PLAN


def registration(*names,base="a"*40,branch="main"):
    os.environ.update(CLOUD_REPOSITORIES=",".join(name+"@"+base for name in names),
        CLOUD_DRAFT_REPOSITORIES=json.dumps({name:dict(branch=branch,checks={"Test":"ci"}) for name in names}),
        CLOUD_DRAFT_TOKEN_FILE="/unmounted/synthetic-installation")


class Fixture(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"workspace"
        self.enterContext(patch.dict(os.environ,{},clear=True))
        for method in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen",
                       "studio.cloud_github._send","studio.org_social._request"):
            guard=self.enterContext(patch(method,side_effect=AssertionError("Desk must stay local")))
            self.addCleanup(guard.assert_not_called)
        self.swarm=SimpleNamespace(db_path=self.path)
        self.now=NOW
        store.init(self.path,NOW)

    def write(self):
        return store.database(self.path,write=True)

    def read(self):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            return desk.view(db,self.now)

    def post(self,data):
        with self.write() as db:
            receipt=desk.decide(db,self.now,data)
        return {**self.read(),**receipt}

    def registered(self):
        registration(REPO)
        cloud_source.configure(self.swarm)
        return payload(scope=self.read()["scope"])

    def account(self,revision=1,ready=False,provider="x",**fields):
        data=dict(account_id="42" if provider=="x" else "acct123",handle="SampleProject",
                  subreddit="" if provider=="x" else "example",member_id="marketing",approved=True,
                  custodian="Private Custodian",writable=True,fee=400000 if provider=="x" else 0,
                  purpose="education")
        with self.write() as db:
            org_public.configure(db,self.now,provider,revision,dict(data,**fields))
            if ready:
                db.execute("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider=?",
                           (self.now,provider))

    def study(self,source="owner",**changes):
        with self.write() as db:
            row=org_learning.act(db,self.now,"rpc",dict(DESIGN,action="propose",source=source,**changes))
            row=org_learning.act(db,self.now,"rpc",dict(action="start",id=row["id"],revision=row["revision"]))
        return dict(action="observe",request_id="owner-observation",id=row["id"],revision=row["revision"],**SAMPLE)


class Permissions(Fixture):
    def test_cold_read_is_private_local_metadata_and_never_grants_authority(self):
        initial=self.read()
        self.assertEqual(initial["actions"],list(org_grants.ACTIONS))
        self.assertEqual(len(initial["roster"]),42)
        self.assertRegex(initial["scope"],r"^v1:[a-f0-9]{64}$")
        for name in ("studies","grants","targets","outcomes"):
            self.assertEqual(initial[name],[])
        self.now+=180
        self.assertEqual(dict(initial,now=self.now),self.read())
        with self.assertRaises(ValueError):
            self.post(payload(scope=initial["scope"]))
        with store.database(self.path) as db:
            self.assertFalse(org_grants.installed(db) or org_learning.installed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],0)
            self.assertFalse(store.settings(db)["enabled"])

    def test_drafts_require_exact_current_pin_separate_write_policy_and_factory(self):
        other="example/research"
        registration(REPO,other,cloud_snapshot.REPO.upper())
        self.assertEqual(self.read()["targets"],[])
        cloud_source.configure(self.swarm)
        del os.environ["CLOUD_DRAFT_TOKEN_FILE"]
        self.assertEqual(self.read()["targets"],[])
        registration(REPO,other,cloud_snapshot.REPO.upper())
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({REPO:dict(branch="main",checks={"Tests":"ci"}),
            other:dict(branch="main",checks={}),cloud_snapshot.REPO.upper():dict(branch="main",checks={"Tests":"ci"})})
        with patch("builtins.open",side_effect=AssertionError("No credential reads")):
            before=self.read()
        self.assertEqual([(t["action"],t["target"]) for t in before["targets"]],[("draft_pr",REPO)])
        self.assertNotIn("synthetic-installation",json.dumps(before))
        registration(REPO,base="b"*40)
        self.assertEqual(self.read()["targets"],[])
        cloud_source.configure(self.swarm)
        self.assertEqual(self.read()["targets"][0]["target"],REPO)
        with self.assertRaises(store.Conflict):
            self.post(payload(scope=before["scope"]))
        before=self.read()
        registration(REPO,base="b"*40,branch="release")
        with self.assertRaises(store.Conflict):
            self.post(payload(scope=before["scope"]))
        with self.write() as db:
            db.execute("UPDATE org_repositories SET registration='incorrect'")
        self.assertEqual(self.read()["targets"],[])

    def test_grant_requires_exact_confirmation_and_finite_limits(self):
        decision=self.registered()
        for change in (dict(scope=None),dict(confirm=1),dict(confirm=False),dict(day_limit=False),
                       dict(max_micros=101),dict(limit_micros=2**53),dict(expires_at=NOW+3599),
                       dict(operation="publish"),dict(target=REPO.upper()),dict(actor="owner"),
                       dict(team=1),dict(actor="rpc",team=True),dict(token="ignored"),
                       dict(evidence="password="+"x"*25),dict(remedy=""),dict(request_id="bad id")):
            with self.subTest(change=change),self.assertRaises((store.Conflict,ValueError)):
                self.post(dict(decision,**change))
        self.assertEqual(self.read()["grants"],[])
        approved=self.post(dict(decision,team=False,actor="rpc",limit_micros=0,max_micros=0))
        self.assertEqual(approved["grants"][0]["members"],["rpc"])
        with self.write() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(org_grants.find(db,NOW,"engineering","draft_pr",REPO))
            self.assertFalse(org_grants.claim(db,NOW,"rpc","draft_pr",REPO,"paid",evidence="sha",max_micros=1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_concurrent_retries_leave_one_receipt_and_do_not_reinstate_revoked_access(self):
        decision=self.registered()
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies=list(pool.map(self.post,[decision]*8))
        self.assertEqual([r["result"] for r in replies],[{"id":1,"revision":1}]*8)
        self.assertTrue(all(len(r["grants"])==1 for r in replies))
        with self.assertRaises(store.Conflict):
            self.post(dict(decision,actor="coordinator"))
        with self.assertRaises(store.Conflict):
            self.post(dict(decision,request_id="unsent-old-tab"))
        revoke=dict(action="revoke",request_id="withdraw",**replies[0]["result"])
        last=self.post(revoke)
        self.now+=60
        retry=self.post(dict(reversed(list(decision.items()))))
        self.assertEqual(retry["result"],replies[0]["result"])
        self.assertEqual(retry["grants"],last["grants"])
        self.assertEqual(retry["grants"][0]["status"],"revoked")
        self.assertEqual(self.post(revoke)["result"],last["result"])
        with store.database(self.path) as db:
            receipts=[json.loads(r[0]) for r in db.execute("SELECT response FROM org_receipts ORDER BY rowid")]
            self.assertEqual(receipts,[retry["result"],last["result"]])

    def test_previously_displayed_team_cannot_change_before_or_after_confirmation(self):
        decision=self.registered()
        with self.write() as db:
            hire=store.hire(db,NOW,store.member(db,"engineering-team"),"staff",role="Release coordinator")
        with self.assertRaises(store.Conflict):
            self.post(decision)
        decision["scope"]=self.read()["scope"]
        approved=self.post(decision)
        ids=approved["grants"][0]["members"]
        self.assertTrue({"engineering","rpc",hire}.issubset(ids))
        self.assertNotIn("marketing",ids)
        with self.write() as db:
            later=store.hire(db,NOW,store.member(db,"engineering-team"),"staff",role="Test coordinator")
            self.assertFalse(org_grants.find(db,NOW,later,"draft_pr",REPO))
            self.assertTrue(org_grants.find(db,NOW,hire,"draft_pr",REPO))
        self.assertEqual(self.read()["grants"][0]["members"],ids)

    def test_simulated_reader_is_ineligible_even_under_a_team_permission(self):
        decision=self.registered()
        with self.write() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        with self.assertRaises(store.Conflict):
            self.post(decision)
        decision["scope"]=self.read()["scope"]
        for change in ({},dict(actor="rpc",team=False)):
            with self.assertRaises(ValueError):
                self.post(dict(decision,**change))
        self.assertEqual(self.read()["grants"],[])

    def test_gone_target_can_be_paused_then_revoked_and_late_cost_is_preserved(self):
        first=self.post(self.registered())
        with self.write() as db:
            claim=org_grants.claim(db,NOW,"rpc","draft_pr",REPO,"dispatch",evidence="commit",max_micros=50)
            self.assertTrue(org_grants.current(db,NOW,claim))
        del os.environ["CLOUD_DRAFT_TOKEN_FILE"]
        pause=dict(action="pause",request_id="pause",**first["result"])
        current=self.post(pause)
        self.assertFalse(current["grants"][0]["available"])
        self.assertEqual(current["grants"][0]["held_micros"],50)
        with self.assertRaises(store.Conflict):
            self.post(dict(pause,action="revoke",request_id="stale"))
        self.post(dict(action="revoke",request_id="withdraw",**current["result"]))
        with self.write() as db:
            self.assertFalse(org_grants.current(db,NOW,claim))
            self.assertTrue(org_grants.finish(db,NOW,claim,"succeeded",spent_micros=23))
        final=self.post(pause)["grants"][0]
        self.assertEqual((final["status"],final["held_micros"],final["spent_micros"]),("revoked",0,23))


class Integrations(Fixture):
    def test_pending_read_is_a_separate_explicit_permission_for_the_actual_operator(self):
        self.account()
        board=self.read()
        target,=board["targets"]
        self.assertEqual((target["action"],target["target"],target["operator"],target["minimum_micros"]),
                         ("social_read","x:42","marketing",400000))
        self.assertNotIn("Private Custodian",json.dumps(board))
        request=payload(scope=board["scope"],target=target["target"],operation="social_read",
                        actor="marketing",team=False,limit_micros=900000,max_micros=400000)
        for invalid in (dict(operation="correct"),dict(operation="publish"),dict(target="x:43"),
                        dict(actor="engineering"),dict(target="x:SampleProject"),dict(max_micros=399999)):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.post(dict(request,**invalid))
        with store.database(self.path) as db:
            self.assertFalse(org_public.grant(db,NOW,org_public.account(db,"x"),"social_read"))
        reply=self.post(request)
        self.assertEqual(reply["grants"][0]["spent_micros"],0)
        with store.database(self.path) as db:
            a=org_public.account(db,"x")
            self.assertTrue(org_public.grant(db,NOW,a,"social_read"))
            self.assertFalse(org_public.grant(db,NOW,a,"publish"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_public_attempts").fetchone()[0],0)

    def test_public_scope_follows_account_identity_and_connection_revision(self):
        self.account(ready=True)
        first=self.read()
        self.assertEqual([t["action"] for t in first["targets"]],["social_read","publish","correct"])
        request=payload(scope=first["scope"],target="x:42",operation="publish",actor="marketing",
                        team=False,max_micros=400000,limit_micros=400000)
        self.account(2,ready=True)
        self.assertEqual(first["targets"],self.read()["targets"])
        with self.assertRaises(store.Conflict):
            self.post(request)
        grant=self.post(dict(request,scope=self.read()["scope"]))
        with store.database(self.path) as db:
            a=org_public.account(db,"x")
            self.assertTrue(org_public.grant(db,NOW,a,"publish"))
            self.assertFalse(org_public.grant(db,NOW,a,"correct"))
        self.account(3,ready=True,account_id="43")
        self.assertFalse(self.read()["grants"][0]["available"])
        with store.database(self.path) as db:
            self.assertFalse(org_public.grant(db,NOW,org_public.account(db,"x"),"publish"))
        with self.write() as db:
            org_public.configure(db,NOW,"x",4,None)
        self.assertEqual(self.read()["targets"],[])
        self.post(dict(action="revoke",request_id="remove-disconnected",**grant["result"]))

    def test_read_only_degraded_and_unavailable_accounts_never_gain_public_write_access(self):
        self.account(ready=True,writable=False,provider="reddit")
        board=self.read()
        t,=board["targets"]
        self.assertEqual((t["action"],t["target"],t["minimum_micros"]),("social_read","reddit:acct123",0))
        for state,issue,retry_at in (("blocked","",0),("ready","Private diagnostic",0),
                                    ("ready","",NOW+60),("disconnected","",0)):
            with self.write() as db:
                db.execute("UPDATE org_public_accounts SET state=?,issue=?,retry_at=?",(state,issue,retry_at))
            current=self.read()
            self.assertNotIn("Private diagnostic",json.dumps(current))
            self.assertEqual(current["targets"],[])
            with self.assertRaises(ValueError):
                self.post(payload(scope=current["scope"],actor="marketing",team=False,
                                  operation="social_read",target=t["target"]))

    def test_public_outcomes_expose_counts_only(self):
        self.account(ready=True)
        with self.write() as db:
            db.execute("""INSERT INTO org_public_posts(provider,account_id,revision,author,reviewer,
                stage,source,title,text,copy,digest,state,created,grant_id,grant_revision)
                VALUES('x','42',1,'marketing','coordinator','guide','source','Hidden title',
                   'Private draft','Private copy','hidden-digest','unknown',?,1,1)""",(NOW,))
        board=self.read()
        outcome,=board["outcomes"]
        self.assertIn("Unconfirmed posts 1",outcome["detail"])
        for text in ("Hidden title","Private","hidden-digest","SampleProject"):
            self.assertNotIn(text,json.dumps(board))

    def test_rpc_scope_binds_plan_and_required_budget_even_if_a_slot_name_stays_the_same(self):
        def manifest(plan):
            os.environ["STUDIO_RPC_ROLLOUTS"]=json.dumps(dict(enabled=True,plans=[asdict(plan)]))
        manifest(PLAN)
        board=self.read()
        target,=board["targets"]
        self.assertEqual(target["minimum_micros"],PLAN.max_cost_micros)
        request=payload(scope=board["scope"],operation="rpc_rollout",target=target["target"],
                        max_micros=PLAN.max_cost_micros)
        with self.assertRaises(ValueError):
            self.post(dict(request,max_micros=PLAN.max_cost_micros-1))
        manifest(replace(PLAN,candidate="f"*64))
        changed=self.read()
        self.assertNotEqual(changed["targets"][0]["target"],target["target"])
        with self.assertRaises(store.Conflict):
            self.post(request)
        with self.assertRaises(ValueError):
            self.post(dict(request,scope=changed["scope"]))
        self.post(dict(request,scope=changed["scope"],target=changed["targets"][0]["target"]))
        manifest(PLAN)
        self.assertFalse(self.read()["grants"][0]["available"])
        manifest(replace(PLAN,candidate="f"*64))
        self.assertTrue(self.read()["grants"][0]["available"])
        with self.write() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_operations'").fetchone())
            self.assertFalse(store.settings(db)["enabled"])
        self.now=PLAN.expires_at
        self.assertFalse(self.read()["targets"])
        self.assertFalse(self.read()["grants"][0]["available"])

    def test_rpc_requires_both_registered_healthy_servers_and_rechecks_on_submit(self):
        slots=["server-"+c*16 for c in "ab"]
        plan=replace(PLAN,target=slots[0],peer=slots[1])
        os.environ["STUDIO_RPC_ROLLOUTS"]=json.dumps(dict(enabled=True,plans=[asdict(plan)]))
        self.assertEqual(self.read()["targets"],[])
        with self.write() as db:
            for slot in slots:
                org_fleet.configure(db,slot,1,"Private server",NOW)
        self.assertFalse(self.read()["targets"])
        with self.write() as db:
            for slot in slots:
                org_fleet.sample(db,slot,1,"Private server",NOW,{},service="active")
        board=self.read()
        target,=board["targets"]
        self.assertNotIn("Private server",json.dumps(board))
        with self.write() as db:
            org_fleet.sample(db,slots[1],1,"Private server",NOW,{},service="failed")
        self.assertEqual(self.read()["targets"],[])
        stale=payload(scope=board["scope"],operation="rpc_rollout",target=target["target"],max_micros=100)
        with self.assertRaises(store.Conflict):
            self.post(stale)
        with self.write() as db:
            org_fleet.sample(db,slots[1],2,"New registration",NOW,{},service="active")
        with self.assertRaises(ValueError):
            self.post(dict(stale,scope=self.read()["scope"]))
        self.now+=90
        self.assertFalse(self.read()["targets"])


class Studies(Fixture):
    def test_outcome_labels_follow_each_count_independently(self):
        from studio import org_economy
        for earned,allocated,unknown,tools,costs in (
                (1,0,1,"1 verified contribution · 0 active priority allocations","1 unconfirmed cost"),
                (2,1,0,"2 verified contributions · 1 active priority allocation","0 unconfirmed costs"),
                (2,2,2,"2 verified contributions · 2 active priority allocations","2 unconfirmed costs")):
            scores=dict(members=[dict(earned=earned)],allocations=[{}]*allocated)
            with self.subTest(tools=tools),patch.object(org_economy,"installed",return_value=True),\
                    patch.object(org_economy,"overview",return_value=scores),\
                    patch.object(org_learning,"summary",return_value=dict(verified=1,unknown_costs=unknown,counts={})):
                studies,shared=self.read()["outcomes"]
                self.assertEqual(studies["detail"],f"1 verified · {costs} across started studies")
                self.assertEqual(shared["detail"],tools)

    def test_only_distinct_owner_aggregate_reports_are_recorded(self):
        request=self.study()
        for invalid in (dict(numerator=11),dict(denominator=0),dict(cost_micros=-1),dict(missing=1),
                        dict(actor="rpc"),dict(raw="private message"),dict(source_ref="https://example.invalid"),
                        dict(source_ref="name@example.invalid"),dict(action="decide")):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.post(dict(request,**invalid))
        request["source_ref"]="private-ledger-reference"
        first=self.post(request)
        self.assertEqual(self.post(request),first)
        result=first["result"]
        row,=first["studies"]
        self.assertEqual(result,{"id":row["id"],"revision":row["revision"]})
        self.assertEqual(row["observed"],dict(numerator=6,denominator=10,missing=0))
        self.assertEqual(row["cost_per_success_micros"],200000)
        self.assertIs(row["evidence_verified"],False)
        for hidden in (request["source_ref"],"baseline_ref","artifact","receipt","method_digest"):
            self.assertNotIn(hidden,json.dumps(first))
        with self.assertRaises(store.Conflict):
            self.post(dict(request,request_id="duplicate",source_ref=request["source_ref"].upper(),**result))
        with self.assertRaises(store.Conflict):
            self.post(dict(request,request_id="stale",source_ref="second report"))
        another=self.post(dict(request,request_id="second",source_ref="second report",cost_micros=None,**result))
        self.assertIsNone(another["studies"][0]["spend_micros"])
        self.assertIsNone(another["studies"][0]["cost_per_success_micros"])
        self.assertEqual(another["studies"][0]["observed"]["denominator"],20)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_study_samples").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],2)

    def test_simulation_has_no_measured_results_or_owner_observations(self):
        data=self.study(source="simulation")
        with self.assertRaises(PermissionError):
            self.post(data)
        with self.write() as db:
            org_learning.act(db,NOW,"rpc",{k:v for k,v in data.items() if k!="request_id"})
        board=self.read()
        row,=board["studies"]
        self.assertTrue(row["simulated"])
        self.assertEqual(row["source"],"simulation")
        for field in ("observed","baseline","spend_micros","cost_per_success_micros"):
            self.assertIsNone(row[field])
        self.assertFalse(row["verified"] or board["outcomes"])

    def test_stop_after_cold_review_projection_checks_revision_and_deduplicates(self):
        from tests.test_org_learning import with_control
        with self.write() as db:
            design=with_control(db,self.now,DESIGN)
        first=self.post(self.study(baseline_ref=design["baseline_ref"]))
        self.now=first["studies"][0]["end"]
        row,=[r for r in self.read()["studies"] if r["id"]==first["result"]["id"]]
        self.assertEqual(row["status"],"review")
        stale=dict(action="stop_study",reason="Test completed",request_id="stop",**first["result"])
        with self.assertRaises(store.Conflict):
            self.post(stale)
        proper=dict(stale,revision=row["revision"])
        stopped=self.post(proper)
        self.now+=70
        self.assertEqual(self.post(proper)["result"],stopped["result"])
        self.assertEqual(self.read()["studies"][0]["status"],"stopped")
        with self.assertRaises(store.Conflict):
            self.post(dict(proper,request_id="another-stop",**stopped["result"]))

    def test_community_rollup_never_takes_owner_counts_or_keeps_a_withdrawn_result(self):
        from tests.test_org_learning import Onboarding
        trial=Onboarding()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        f=trial.f
        self.path=f.path
        control,treatment=f.viewers[:6],f.viewers[6:]
        baseline=f.invite(control[0])
        trial.period(control,baseline,completions=2,resolved=3,returns=1)
        f.now+=7*store.DAY
        project=f.invite(treatment[0],baseline=baseline)
        study=trial.begin(project)
        self.now=f.now
        with self.assertRaises(PermissionError):
            self.post(dict(action="observe",request_id="manual",id=study["id"],
                           revision=study["revision"],**SAMPLE))
        trial.period(treatment,project,completions=5,resolved=5,returns=4)
        self.now=f.now+7*store.DAY
        before=self.read()
        for hidden in ("Private question","Private guidance","Private name","example.invalid","community_receipts"):
            self.assertNotIn(hidden,json.dumps(before))
        self.assertEqual(before["studies"][0]["observed"]["numerator"],5)
        f.submit(treatment[0],"withdraw")
        row,=self.read()["studies"]
        self.assertEqual((row["status"],row["lesson"],row["observed"]["denominator"]),("withdrawn","",0))


@skipUnless(all(find_spec(d) for d in ("fastapi","cryptography","psycopg","psycopg_pool"))
            and any(find_spec(d) for d in ("httpx","httpx2")),"Requires the hosted HTTP dependencies.")
class OwnerRoute(Fixture):
    def setUp(self):
        super().setUp()
        from studio import cloud_identity
        self.enterContext(patch("time.time",side_effect=lambda:self.now))
        self.people={role:cloud_identity.Principal(role+"@example.invalid",role,NOW+3600,NOW+300)
                     for role in ("owner","viewer")}
        self.people["old"]=replace(self.people["owner"],fresh_until=NOW)
        self.restart()

    def restart(self):
        from fastapi.testclient import TestClient
        from studio import cloud
        self.service=service=cloud.Service.__new__(cloud.Service)
        service.config=SimpleNamespace(origin="https://studio.example.invalid",alias="")
        service.swarm=self.swarm
        service.identity=SimpleNamespace(validate=self.validate)
        self.client=self.enterContext(TestClient(cloud.routes(service),base_url=service.config.origin,
            headers={"x-studio-request":"1","origin":service.config.origin}))

    def validate(self,session,fresh=False):
        actor=self.people.get(session)
        if actor and self.now<(actor.fresh_until if fresh else actor.expires_at):
            return actor

    def http(self,body=None,*,session="owner",op=None,status=200,**extra):
        from studio import cloud
        headers={"cookie":cloud.SESSION+"="+session,**extra}
        op=op or ("learning_action" if body is not None else "learning")
        path="/api/studio?op="+op
        reply=(self.client.get(path,headers=headers) if body is None
               else self.client.post(path,json=body,headers=headers))
        self.assertEqual(reply.status_code,status,reply.text[:200])
        self.assertEqual(reply.headers["cache-control"],"private, no-store")
        return reply.json()

    def test_owner_read_only_and_fresh_write_gate_without_dispatch(self):
        decision=self.registered()
        for method in (None,decision):
            self.http(method,session="anonymous",status=401)
            self.http(method,session="viewer",status=403)
            self.http(method,origin="https://unrelated.invalid",status=403)
        self.http(decision,session="old",status=428)
        self.http(op="learning_action",status=404)
        self.http(decision,op="learning",status=404)
        self.http(op="learning&member=rpc",status=400)
        self.http(dict(decision,confirm=1),status=400)
        self.http(dict(decision,scope="stale"),status=409)
        board=self.http(session="old")
        self.assertEqual((board["grants"],board["scope"]),([],decision["scope"]))
        self.now=NOW+3600
        self.http(status=401)

    def test_authorization_rechecked_after_workspace_lock(self):
        decision=self.registered()
        def delayed(session,fresh=False):
            if fresh:
                # The permission expired while the write waited for a prior transaction.
                self.now=NOW+300
            return self.validate(session,fresh=fresh)
        self.service.identity.validate=delayed
        self.http(decision,status=428)
        self.assertFalse(self.read()["grants"])
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_receipts").fetchone())

    def test_cold_receipt_replay_needs_fresh_auth_and_returns_current_board(self):
        decision=self.registered()
        saved=self.http(decision)
        self.assertEqual(saved["result"],dict(id=1,revision=1))
        self.assertEqual(saved["request_id"],decision["request_id"])
        self.restart()
        self.http(decision,session="old",status=428)
        self.http(dict(decision,operation="rpc_rollout"),status=409)
        self.http(dict(action="pause",request_id="pause",**saved["result"]))
        self.http(dict(action="revoke",request_id="withdraw",id=1,revision=2))
        self.restart()
        replay=self.http(decision)
        self.assertEqual(replay["result"],saved["result"])
        self.assertEqual(replay["grants"][0]["status"],"revoked")
        self.assertEqual(self.http()["scope"],replay["scope"])

    def test_refresh_failure_cannot_roll_back_a_revocation(self):
        saved=self.http(self.registered())
        revoke=dict(action="revoke",request_id="stop-now",**saved["result"])
        with patch.object(desk,"view",side_effect=RuntimeError("private diagnostic")):
            with self.assertLogs("studio.cloud","ERROR") as logs:
                answer=self.http(revoke,status=503)
            self.assertNotIn("private diagnostic",str(answer)+str(logs.output))
        self.restart()
        self.assertEqual(self.http()["grants"][0]["status"],"revoked")
        self.assertEqual(self.http(revoke)["result"],{"id":1,"revision":2})

    def test_withdraw_closed_result_and_replay_after_restart(self):
        from tests.test_org_learning import LEARN, with_control
        with self.write() as db:
            design=with_control(db,self.now,DESIGN)
        trial=self.study(baseline_ref=design["baseline_ref"],end=self.now+30)
        self.http(dict(trial,cost_micros=None))
        self.now+=30
        with self.write() as db:
            row=org_learning.get(db,self.now,trial["id"])
            reviewed=org_learning.act(db,self.now,"developers",dict(action="review",id=row["id"],
                revision=row["revision"],decision="verify",receipt=row["receipt"],
                reason="I checked both cohorts.",evidence_ref="separate check"))
            kept=org_learning.act(db,self.now,"rpc",dict(action="decide",id=row["id"],
                revision=reviewed["revision"],**LEARN))
            self.assertTrue(kept["verified"] and org_learning.lessons(db,self.now))
        current=self.http()
        self.assertIn("1 unconfirmed cost across",current["outcomes"][0]["detail"])
        request=dict(action="stop_study",id=kept["id"],revision=kept["revision"],request_id="withdraw-result",
                     reason="The source counted one person twice.")
        self.http(request,session="viewer",status=403)
        self.http(request,session="old",status=428)
        self.http(dict(request,reason=" "),status=400)
        self.http(dict(request,revision=reviewed["revision"]),status=409)
        result=self.http(request)
        self.assertEqual(result["result"],dict(id=kept["id"],revision=kept["revision"]+1))
        self.restart()
        self.assertEqual(self.http(request),result)
        self.http(dict(request,request_id="again",**result["result"]),status=409)
        withdrawn=next(item for item in result["studies"] if item["id"]==kept["id"])
        self.assertEqual((withdrawn["status"],withdrawn["decision"],withdrawn["reason"]),
                         ("withdrawn","withdrawn",request["reason"]))
        self.assertFalse(withdrawn["verified"] or withdrawn["lesson"] or withdrawn["reviewers"] or result["outcomes"])
        self.assertEqual(withdrawn["observed"]["denominator"],0)
        with store.database(self.path) as db:
            self.assertFalse(org_learning.lessons(db,self.now))
            self.assertEqual(db.execute("SELECT count(*) FROM org_study_history WHERE action='stop_study'").fetchone()[0],1)

    def test_study_only_owner_actions_and_exact_response_contract(self):
        exercise=self.study(source="simulation")
        self.http(exercise,status=403)
        request=self.study()
        for action in ("propose","start","review","decide","share","reconcile","transfer"):
            self.http(dict(request,action=action),status=400)
        self.http(request,session="old",status=428)
        first=self.http(request)
        self.restart()
        self.assertEqual(first,self.http(request))
        self.http(dict(request,request_id="new"),status=409)
        self.http(dict(request,cost_micros=0),status=409)
        stop=dict(action="stop_study",request_id="withdraw",reason="Check first",**first["result"])
        self.http(stop,session="viewer",status=403)
        self.http(stop,session="old",status=428)
        self.assertEqual(self.http(stop)["result"]["revision"],first["result"]["revision"]+1)
