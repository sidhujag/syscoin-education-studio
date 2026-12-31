"""Cold owner routes, exact permission scopes and study receipts. No deployment required."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from importlib.util import find_spec
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_learning as desk
from studio import org_fleet, org_grants, org_learning, org_store as store
from tests.test_org_grants import payload, REPO
from tests.test_org_learning import DESIGN, SAMPLE, NOW
from tests.test_rpc_runbook import PLAN
from tests.test_org_requests import profile
from tests import seeded_roster


def registration(*names,base="a"*40,branch="main"):
    os.environ.update(CLOUD_REPOSITORIES=",".join(name+"@"+base for name in names),
        CLOUD_DRAFT_REPOSITORIES=json.dumps({name:dict(branch=branch,checks={"Test":"ci"}) for name in names}),
        CLOUD_DRAFT_TOKEN_FILE="/unmounted/synthetic-installation")


class Fixture(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)
        self.enterContext(patch.dict(os.environ,{"STUDIO_TEST_PG_URL":os.environ["STUDIO_TEST_PG_URL"]},clear=True))
        for method in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen",
                       "studio.project_channels._https"):
            guard=self.enterContext(patch(method,side_effect=AssertionError("Desk must stay local")))
            self.addCleanup(guard.assert_not_called)
        self.swarm=SimpleNamespace(db_path=self.path)
        self.now=NOW

    def write(self):
        return store.database(self.path,write=True)

    def read(self):
        with store.database(self.path) as db:
            return desk.view(db,self.now)

    def post(self,data):
        with self.write() as db:
            receipt=desk.decide(db,self.now,data)
        return {**self.read(),**receipt}

    def registered(self):
        os.environ.update(CLOUD_SERVICE_CONNECTIONS=json.dumps([profile("service_read")]),
                          STUDIO_CONNECTION_SAMPLE_KEY="synthetic-fixture")
        board=self.read()
        target,=[t for t in board["targets"] if t["action"]=="service_read"]
        return payload(scope=board["scope"],operation="service_read",target=target["target"],
                       max_micros=80,limit_micros=100)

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
            self.assertEqual(db.execute("SELECT count(*) FROM org_grants").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_studies").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],0)
            self.assertFalse(store.settings(db)["enabled"])

    def test_retired_central_draft_registration_never_offers_new_authority(self):
        registration(REPO,"example/research","EXAMPLE/STUDIO")
        with patch("builtins.open",side_effect=AssertionError("No credential reads")):
            before=self.read()
        self.assertEqual(before["targets"],[])
        self.assertNotIn("synthetic-installation",json.dumps(before))
        with self.assertRaises(ValueError):
            self.post(payload(scope=before["scope"]))
        self.assertEqual(self.read()["grants"],[])

    def test_grant_requires_exact_confirmation_and_finite_limits(self):
        decision=self.registered()
        for change in (dict(scope=None),dict(confirm=1),dict(confirm=False),dict(day_limit=False),
                       dict(max_micros=101),dict(limit_micros=2**53),dict(expires_at=NOW+3599),
                       dict(operation="publish"),dict(target=decision["target"].upper()),dict(actor="owner"),
                       dict(team=1),dict(actor="rpc",team=True),dict(token="ignored"),
                       dict(evidence="password="+"x"*25),dict(remedy=""),dict(request_id="bad id")):
            with self.subTest(change=change),self.assertRaises((store.Conflict,ValueError)):
                self.post(dict(decision,**change))
        self.assertEqual(self.read()["grants"],[])
        approved=self.post(dict(decision,team=False,actor="rpc",limit_micros=80,max_micros=80))
        self.assertEqual(approved["grants"][0]["members"],["rpc"])
        with self.write() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(org_grants.find(db,NOW,"engineering",decision["operation"],decision["target"]))
            self.assertFalse(org_grants.claim(db,NOW,"rpc",decision["operation"],decision["target"],"paid",evidence="sha",max_micros=81))
            self.assertFalse(db.table_exists("org_turns") and db.execute("SELECT 1 FROM org_turns LIMIT 1").fetchone())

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
            receipts=[json.loads(r[0]) for r in db.execute("SELECT response FROM org_receipts")]
            self.assertCountEqual(receipts,[retry["result"],last["result"]])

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
            self.assertFalse(org_grants.find(db,NOW,later,decision["operation"],decision["target"]))
            self.assertTrue(org_grants.find(db,NOW,hire,decision["operation"],decision["target"]))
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
        decision=self.registered()
        first=self.post(decision)
        with self.write() as db:
            claim=org_grants.claim(db,NOW,"rpc",decision["operation"],decision["target"],"dispatch",evidence="commit",max_micros=50)
            self.assertTrue(org_grants.current(db,NOW,claim))
        del os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]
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
    def test_retired_central_social_and_rpc_targets_never_grant_authority(self):
        os.environ["STUDIO_RPC_ROLLOUTS"]=json.dumps(dict(enabled=True,plans=[asdict(PLAN)]))
        board=self.read()
        self.assertFalse(board["targets"] or board["outcomes"])
        self.assertNotIn("mail",board)
        for action in ("mail_contact","mail_withdraw","mail_cancel"):
            with self.subTest(action=action),self.assertRaises(ValueError):
                self.post(dict(action=action,id=1,request_id=action))
        for operation,target in (("social_read","reddit:acct123"),("publish","x:42"),
                                 ("correct","x:42"),("rpc_rollout",PLAN.target)):
            with self.subTest(operation=operation),self.assertRaises(ValueError):
                self.post(payload(scope=board["scope"],actor="marketing",team=False,
                                  operation=operation,target=target,max_micros=80,limit_micros=80))
        self.assertFalse(self.read()["grants"])
        with store.database(self.path) as db:
            self.assertFalse(db.table_exists("org_mail_outbox"))
            self.assertFalse(db.table_exists("org_public_posts"))
            self.assertFalse(db.table_exists("org_operations"))
            self.assertFalse(store.settings(db)["enabled"])

    def test_registered_healthy_servers_do_not_offer_old_rollout_but_real_service_targets_remain(self):
        slots=["server-"+c*16 for c in "ab"]
        plan=replace(PLAN,target=slots[0],peer=slots[1])
        os.environ["STUDIO_RPC_ROLLOUTS"]=json.dumps(dict(enabled=True,plans=[asdict(plan)]))
        with self.write() as db:
            for slot in slots:
                org_fleet.configure(db,slot,1,"Private server",NOW)
                org_fleet.sample(db,slot,1,"Private server",NOW,{},service="active")
        board=self.read()
        self.assertFalse(board["targets"])
        self.assertNotIn("Private server",json.dumps(board))
        self.registered()
        self.assertEqual({t["action"] for t in self.read()["targets"]},{"service_read"})



class Studies(Fixture):
    def test_owner_desk_reuses_bounded_study_page_without_changing_costs(self):
        from studio import org_outcome_costs
        original=org_outcome_costs.snapshot
        def without_page(*args,**kwargs):
            kwargs.pop("owner_page",None)
            return original(*args,**kwargs)
        # A small desk and one beyond the 100-row display cap, with pending,
        # priced, unpriced, free and simulated study actions.
        previous=0
        for count in (3,105):
            with self.write() as db:
                for i in range(previous,count):
                    at=NOW+i
                    simulated=i%11==10
                    row=org_learning.act(db,at,"rpc",dict(DESIGN,action="propose",title=f"Study {i}",
                        subject=f"Separate study subject {i}",source="simulation" if simulated else "owner"))
                    if i%5==0 or simulated:
                        row=org_learning.act(db,at,"rpc",dict(action="start",id=row["id"],revision=row["revision"]))
                        cost=None if i%10==5 else 0 if i%20==0 else 100_000+i
                        org_learning.act(db,at,"rpc" if simulated else "owner",dict(SAMPLE,action="observe",
                            id=row["id"],revision=row["revision"],source_ref=f"Observation {i}",cost_micros=cost))
            previous=count
            self.now=NOW+125
            revision=self.path.revision()
            with store.database(self.path) as db:
                with patch.object(org_outcome_costs,"snapshot",side_effect=without_page):
                    expected=desk.view(db,self.now)
                with patch.object(org_learning,"_report",wraps=org_learning._report) as report, \
                     patch.object(db,"execute",wraps=db.execute) as reads:
                    actual=desk.view(db,self.now)
                coordinator_reads=sum("SELECT id FROM org_members WHERE active=1 AND rank='coordinator'" in call.args[0]
                                      for call in reads.call_args_list)
                self.assertLessEqual(coordinator_reads,1)
                self.assertEqual(actual,expected)
                self.assertEqual(len(actual["studies"]),min(count,100))
                self.assertEqual(report.call_count,count)
            self.assertEqual(self.path.revision(),revision)

    def test_outcome_labels_follow_unconfirmed_study_costs(self):
        for unknown,costs in ((1,"1 unconfirmed cost"),(0,"0 unconfirmed costs"),(2,"2 unconfirmed costs")):
            with self.subTest(costs=costs),patch.object(org_learning,"summary",
                    return_value=dict(verified=1,unknown_costs=unknown,counts={})):
                studies,=self.read()["outcomes"]
                self.assertEqual(studies["title"],"Independently verified experiments")
                self.assertEqual(studies["detail"],f"1 verified · {costs} across experiments that have started")

    def test_only_distinct_owner_aggregate_reports_are_recorded(self):
        request=self.study()
        for invalid in (dict(numerator=11),dict(denominator=0),dict(cost_micros=-1),dict(missing=-1),
                        dict(missing=1.5),dict(missing=10**9),dict(numerator=0,denominator=0,missing=0),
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
        trial.period(control,baseline,resolved=3,returns=1)
        f.now+=7*store.DAY
        project=f.invite(treatment[0],baseline=baseline)
        study=trial.begin(project)
        self.now=f.now
        with self.assertRaises(PermissionError):
            self.post(dict(action="observe",request_id="manual",id=study["id"],
                           revision=study["revision"],**SAMPLE))
        with self.assertRaises(PermissionError):
            self.post(dict(action="observe",request_id="manual-missing",id=study["id"],
                           revision=study["revision"],missing=1,source_ref="Unavailable outcomes"))
        trial.period(treatment,project,resolved=5,returns=4)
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
        service.pool=self.path.pool
        service.identity=SimpleNamespace(validate=self.validate,confirm_owner_commit=self.confirm_owner_commit)
        self.client=self.enterContext(TestClient(cloud.routes(service),base_url=service.config.origin,
            headers={"x-studio-request":"1","origin":service.config.origin}))

    def validate(self,session,fresh=False):
        actor=self.people.get(session)
        if actor and self.now<(actor.fresh_until if fresh else actor.expires_at):
            return actor

    def confirm_owner_commit(self,session,user,pg):
        from psycopg.pq import TransactionStatus
        self.assertIs(getattr(self.path.pool.local,"connection",None),pg)
        self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
        return self.validate(session,fresh=True)==user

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

    def test_older_studies_remain_reachable_with_full_desk_totals(self):
        from tests.test_org_learning import LEARN, with_control
        from urllib.parse import quote
        with self.write() as db:
            design=with_control(db,NOW,dict(DESIGN,subject="Old comparison",end=NOW+10))
            old=org_learning.act(db,NOW,"rpc",dict(design,action="propose"))
            old=org_learning.act(db,NOW,"rpc",dict(action="start",id=old["id"],revision=old["revision"]))
            org_learning.act(db,NOW,"owner",dict(SAMPLE,action="observe",id=old["id"],revision=old["revision"]))
            org_learning.tick(db,NOW+10)
            old=org_learning.get(db,NOW+10,old["id"])
            old=org_learning.act(db,NOW+10,"developers",dict(action="review",id=old["id"],revision=old["revision"],
                decision="verify",receipt=old["receipt"],reason="Checked both cohorts.",evidence_ref="review-old"))
            old=org_learning.act(db,NOW+10,"rpc",dict(action="decide",id=old["id"],revision=old["revision"],**LEARN))
            self.assertTrue(old["verified"] and old["shared"])
            for i in range(101):
                row=org_learning.act(db,NOW+20,"rpc",dict(DESIGN,action="propose",subject=f"Later comparison {i}"))
                if i%20==0:
                    row=org_learning.act(db,NOW+20,"rpc",dict(action="start",id=row["id"],revision=row["revision"]))
                    org_learning.act(db,NOW+20,"owner",dict(SAMPLE,action="observe",id=row["id"],revision=row["revision"],
                        source_ref=f"Later report {i}",cost_micros=None if i%40 else 0))
        self.now=NOW+21;revision=self.path.revision()
        first=self.http();self.assertEqual(len(first["studies"]),100)
        cursor=first["older_studies"];self.assertTrue(cursor)
        second=self.http(op="learning&study_before="+quote(cursor,safe=""))
        self.assertFalse(second["older_studies"])
        ids=[r["id"] for page in (first,second) for r in page["studies"]]
        with store.database(self.path) as db:
            expected=[r[0] for r in db.execute("""SELECT id FROM org_studies
                ORDER BY status IN ('proposed','running','review') DESC,updated DESC,id DESC""")]
            with patch.object(org_learning,"_report",wraps=org_learning._report) as reports:
                self.assertEqual(desk.view(db,self.now,study_before=cursor),second)
            # Control lineage is a separate evidence read, not a page lookahead.
            normal=[call.args[2]["id"] for call in reports.call_args_list if call.kwargs.get("ancestors",True)]
            self.assertCountEqual(normal,expected)
            controls=[call.args[2]["id"] for call in reports.call_args_list if not call.kwargs.get("ancestors",True)]
            self.assertEqual(controls,[int(design["baseline_ref"].split(":")[1])])
        self.assertEqual(ids,expected);self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(self.path.revision(),revision)
        def totals(page):return {k:v for k,v in page.items() if k not in ("studies","older_studies")}
        self.assertEqual(totals(first),totals(second))
        found=next(row for row in second["studies"] if row["id"]==old["id"])
        self.assertTrue(found["verified"]);self.assertEqual(found["revision"],old["revision"])
        request=dict(action="stop_study",id=old["id"],revision=old["revision"],request_id="withdraw-older-study",reason="The source counted one person twice.")
        receipt=self.http(request);self.assertEqual(receipt["result"],dict(id=old["id"],revision=old["revision"]+1))
        self.assertEqual(self.http(request),receipt)
        after=self.http(op="learning&study_before="+quote(cursor,safe=""))
        withdrawn=next(row for row in after["studies"] if row["id"]==old["id"])
        self.assertEqual((withdrawn["status"],withdrawn["revision"]),("withdrawn",old["revision"]+1))
        self.assertEqual([r["id"] for r in first["studies"]],[r["id"] for r in receipt["studies"]])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts WHERE request_id=%s",(request["request_id"],)).fetchone()[0],1)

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

    def test_native_owner_observations_include_missing(self):
        request=self.study()
        for invalid in (dict(missing=-1),dict(missing=1.5),dict(missing=10**9),
                        dict(numerator=0,denominator=0,missing=0),dict(numerator=1,denominator=0,missing=1)):
            self.http(dict(request,**invalid),status=400)
        self.http(dict(action="stop_study",id=request["id"],revision=request["revision"],
                       request_id="invalid-stop",reason="Pause",missing=1),status=400)
        first=self.http(dict(request,missing=1))
        self.assertEqual(first["studies"][0]["observed"],dict(numerator=6,denominator=10,missing=1))
        second=dict(request,**first["result"],request_id="missing-only",
                    numerator=0,denominator=0,missing=2,source_ref="Unavailable comparison")
        result=self.http(second)
        self.assertEqual(result["studies"][0]["observed"],dict(numerator=6,denominator=10,missing=3))
        self.assertEqual(self.http(second),result)
        with store.database(self.path) as db:
            samples=list(db.execute("SELECT numerator,denominator,missing FROM org_study_samples WHERE study=%s ORDER BY observed,ref",(request["id"],)))
            self.assertCountEqual([tuple(r) for r in samples],[(6,10,1),(0,0,2)])
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts WHERE request_id IN (%s,%s)",
                (request["request_id"],second["request_id"])).fetchone()[0],2)

    def test_native_learning_write_rolls_back_if_owner_retires_after_decide(self):
        from studio import cloud_identity
        from studio.pg_store import Pool
        from tests.test_cloud_identity import CLIENT, OWNER, CREDENTIAL, claims
        with self.path.pool.connection() as pg:
            schema,=pg.execute("SELECT current_schema()").fetchone()
        other_pool=Pool(self.path.pool.fixture_dsn,schema=schema,shared=True)
        self.addCleanup(other_pool.close)
        identity=cloud_identity.Identity(CLIENT,OWNER,[],pool=self.path.pool,clock=lambda:self.now)
        other=cloud_identity.Identity(CLIENT,OWNER,[],pool=other_pool,clock=lambda:self.now)
        self.service.identity=identity
        def login():
            nonce=identity.nonce()
            with patch.object(cloud_identity,"_verify",return_value=claims(self.now,nonce)):
                return identity.login(CREDENTIAL,nonce)
        request=self.study()
        real=desk.decide
        for mode in ("logout","freshness"):
            with self.subTest(mode=mode):
                token,principal=login()
                revision=self.path.revision()
                def decide(db,*args,**kwargs):
                    receipt=real(db,*args,**kwargs)
                    self.assertTrue(db.execute("SELECT 1 FROM org_receipts WHERE request_id=%s",
                                              (request["request_id"],)).fetchone())
                    self.assertTrue(db.execute("SELECT 1 FROM org_study_samples WHERE study=%s",
                                              (request["id"],)).fetchone())
                    if mode=="logout":
                        other.logout(token)
                        self.assertIsNone(other.validate(token))
                    else:
                        self.now=principal.fresh_until
                        self.assertIsNone(other.validate(token,fresh=True))
                    return receipt
                with patch.object(desk,"decide",side_effect=decide) as dispatched:
                    self.http(request,session=token,status=428)
                    dispatched.assert_called_once()
                self.assertEqual(self.path.revision(),revision)
                with store.database(self.path) as db:
                    self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id=%s",
                                               (request["request_id"],)).fetchone())
                    self.assertFalse(db.execute("SELECT 1 FROM org_study_samples WHERE study=%s",
                                               (request["id"],)).fetchone())
                    self.assertEqual(db.execute("SELECT revision FROM org_studies WHERE id=%s",
                                                (request["id"],)).fetchone()[0],request["revision"])
        token,_=login()
        saved=self.http(request,session=token)
        self.assertEqual(saved["result"]["revision"],request["revision"]+1)
        self.assertEqual(self.http(request,session=token),saved)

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
