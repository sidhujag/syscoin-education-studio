"""Fresh owner Community changes must stay authorized through their local write."""
from importlib.util import find_spec
import json
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_identity, org_community, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


_HOSTED = all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))


class FreshCommunity:
    def setUp(self):
        from studio import cloud
        self.now = 1800000000
        self.enterContext(patch("time.time",return_value=self.now))
        path=seeded_roster.init(self,self.now)
        self.owner = cloud_identity.Principal("owner@example.invalid","owner",self.now+3600,self.now+300)
        self.viewer = cloud_identity.Principal("reader@example.invalid","viewer",self.now+3600,self.now+300)
        service = self.service = cloud.Service.__new__(cloud.Service)
        service.config = SimpleNamespace(owner=self.owner.email,viewers=(self.viewer.email,),
            origin="https://studio.example.invalid",alias="",model="offline")
        service.pool=path.pool
        service.swarm = SimpleNamespace(db_path=path)
        service.identity = SimpleNamespace(validate=self.validate,confirm_owner_commit=self.confirm_owner_commit)
        self.path, self.fresh_limit, self.fresh_identity = path, None, self.owner
        self.checks, self.commit_checks = [], []
        self.current_owner = self.owner

    def validate(self,token,fresh=False):
        # Only the shorter freshness window changes. Ordinary login remains
        # valid, and the fixture never verifies or submits real credentials.
        user = {"owner":self.current_owner,"viewer":self.viewer}.get(token)
        if fresh:
            self.checks.append(token)
            if user is None or self.fresh_limit is not None and len(self.checks)>self.fresh_limit:
                return None
            return self.fresh_identity if token=="owner" else user
        return user

    def confirm_owner_commit(self,token,expected,pg):
        from psycopg.pq import TransactionStatus
        # The production Identity helper obtains the auth lock on this same
        # transaction. Model only its exact session/freshness result here.
        self.assertIs(self.service.pool.local.connection,pg)
        self.assertFalse(pg.autocommit)
        self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
        self.commit_checks.append(token)
        return (token=="owner" and self.current_owner==self.fresh_identity==expected
                and (self.fresh_limit is None or len(self.checks)<self.fresh_limit))

    def call(self,token,op="community",data=None,status=200):
        result = self.service.handle(op,data or {},token,"","")
        self.assertEqual(result.status_code,status,
            f"HTTP {result.status_code} for {op}; fresh checks {self.checks!r}, ledger {self.ledger()!r}")
        return json.loads(result.body)

    def ledger(self, db=None):
        if db is None:
            with store.database(self.path) as shared:
                return self.ledger(shared)
        tables=(("org_community_projects","id"),("org_community_members","id"),("org_community_posts","id"),
                ("org_community_changes","id"),("org_cases","id"),("org_case_history","case_id,revision"))
        return [[tuple(row) for row in db.execute("SELECT * FROM "+table+" ORDER BY "+key)]
                for table,key in tables]

    def invite(self):
        return dict(action="invite",email=self.viewer.email,approved=True,kind="general",
                    label="Optional guide review",brief="Use public examples only.",request_id="community-invite-fresh-001")

    def test_invite_freshness_expires_after_preflight(self):
        invite = self.invite()
        before=self.ledger()
        self.fresh_limit = 1
        self.call("owner","contribute",invite,428)
        self.assertEqual(self.checks,["owner","owner"])
        self.assertEqual(self.ledger(),before) # eager schema exists; every edit rolls back
        self.assertEqual(self.call("viewer")["projects"],[])
        self.fresh_limit=None; self.checks.clear()
        original = self.call("owner","contribute",invite)
        self.assertEqual(len(self.checks),3)
        current = self.ledger()
        self.assertEqual(len(current[0]),1)
        self.assertEqual(len(current[1]),1)
        self.assertEqual(len(current[3]),1)
        # A historical exact retry returns the current read view, not a new grant.
        self.fresh_limit=1; self.checks.clear()
        self.assertEqual(self.call("owner","contribute",invite),original)
        self.assertEqual(self.checks,["owner"])
        self.assertEqual(self.ledger(),current)

    def test_historical_replay_rechecks_current_login_not_freshness(self):
        invite=self.invite()
        original=self.call("owner","contribute",invite)
        before=self.ledger()
        view=org_community._view
        rotated=cloud_identity.Principal(self.owner.email,"owner",self.now+7200,self.now+300)
        for current in (None,rotated,self.owner):
            with self.subTest(current=current):
                self.current_owner=self.owner
                self.fresh_limit=None
                self.checks.clear(); self.commit_checks.clear()
                def after_projection(*args,**kwargs):
                    result=view(*args,**kwargs)
                    self.current_owner=current
                    # Ordinary login can remain valid after fresh confirmation
                    # expires. A committed exact retry must not write again.
                    self.fresh_limit=1
                    return result
                with patch.object(org_community,"_view",side_effect=after_projection):
                    result=self.call("owner","contribute",invite,200 if current==self.owner else 403)
                if current==self.owner:
                    self.assertEqual(result,original)
                else:
                    self.assertNotIn("projects",result)
                self.assertEqual(self.checks,["owner"])
                self.assertEqual(self.commit_checks,[])
                self.assertEqual(self.ledger(),before)
        self.current_owner=self.owner
        self.assertEqual(self.call("owner")["projects"],original["projects"])

    def pending_question(self):
        self.call("owner","contribute",self.invite())
        member=self.call("viewer")["projects"][0]["members"][0]
        join=dict(action="join",member=member["id"],revision=member["revision"],consent=True,
                  request_id="community-join-fresh-001")
        self.call("viewer","contribute",join)
        member=self.call("viewer")["projects"][0]["members"][0]
        question=dict(action="question",member=member["id"],revision=member["revision"],body="Which step should I review?",
                      request_id="community-question-fresh-001")
        self.call("viewer","contribute",question)
        member=self.call("viewer")["projects"][0]["members"][0]
        post,=member["posts"]
        return member,post

    def test_answer_freshness_expires_before_commit(self):
        member,post=self.pending_question()
        answer=dict(action="answer",member=member["id"],revision=member["revision"],post=post["id"],
                    approved=True,body="Review the example.",request_id="community-answer-fresh-001")
        before=self.ledger()
        self.fresh_limit=2; self.checks.clear()
        self.call("owner","contribute",answer,428)
        self.assertEqual(self.checks,["owner","owner","owner"])
        self.assertEqual(self.ledger(),before)
        self.assertEqual(self.call("viewer")["projects"][0]["members"][0]["posts"],[post])
        self.fresh_limit=None; self.checks.clear()
        original=self.call("owner","contribute",answer)
        after=self.ledger()
        self.assertEqual(len(after[3]),len(before[3])+1)
        self.assertEqual(len(after[5]),len(before[5])+1)
        replied,=self.call("viewer")["projects"][0]["members"][0]["posts"]
        self.assertEqual((replied["state"],replied["reply"]),("replied","Review the example."))
        self.fresh_limit=1; self.checks.clear()
        self.assertEqual(self.call("owner","contribute",answer),original)
        self.assertEqual(self.checks,["owner"])
        self.assertEqual(self.ledger(),after)

    def test_fresh_confirmation_must_be_the_original_owner_session(self):
        before=self.ledger()
        self.fresh_identity=cloud_identity.Principal(self.owner.email,"owner",self.now+7200,self.now+300)
        self.call("owner","contribute",self.invite(),428)
        self.assertEqual(self.ledger(),before)
        self.assertEqual(self.call("owner")["projects"],[])
        self.assertEqual(self.checks,["owner"])


@skipUnless(_HOSTED and os.getenv("STUDIO_TEST_PG_URL"),"Requires hosted API dependencies and disposable loopback PostgreSQL")
class PostgresFreshCommunity(FreshCommunity,TestCase):
    def late_commit(self, data, *, revoked=False):
        from studio import pg_workspace
        from studio.pg_store import Pool
        original=pg_workspace.Workspace.org_database
        before=self.ledger()
        revision=self.path.revision()
        with self.path.pool.connection() as pg:
            schema,=pg.execute("SELECT current_schema()").fetchone()
        observer=Pool(self.path.pool.fixture_dsn,schema=schema,shared=True)
        self.addCleanup(observer.close)
        expected_receipt=(org_community._hash(self.owner.role,self.owner.email,data["request_id"]),
                          org_community._hash(json.dumps(data,sort_keys=True)))
        self.fresh_limit=None; self.current_owner=self.owner
        self.checks.clear(); self.commit_checks.clear()
        staged=[]
        @contextmanager
        def after_write(workspace,write=False):
            with original(workspace,write=write) as db:
                yield db
            if write:
                pg=self.service.pool.local.connection
                self.assertIsNotNone(pg)
                # The changed rows and exact receipt are staged in the outer
                # owner transaction. The deferred wake revision is published
                # only at commit, after the final owner session check.
                pending=self.ledger(pg)
                self.assertNotEqual(pending,before)
                self.assertEqual(pending[3],sorted([*before[3],expected_receipt]))
                staged.append(pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0])
                # A physically separate, same-schema native reader already
                # sees the old complete state, even while those edits exist.
                with observer.connection() as reader:
                    reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    self.assertEqual(reader.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0],revision)
                    self.assertEqual(self.ledger(reader),before)
                self.assertEqual(self.checks,["owner","owner","owner"])
                if revoked:
                    self.current_owner=None
                else:
                    self.fresh_limit=len(self.checks)
        with patch.object(pg_workspace.Workspace,"org_database",after_write):
            self.call("owner","contribute",data,428)
        self.assertEqual(staged,[revision])
        self.assertEqual(self.commit_checks,["owner"])
        self.assertEqual(self.path.revision(),revision)
        self.assertEqual(self.ledger(),before)
        # A cold process also sees only the original native committed state.
        previous=self.path
        self.path=self.service.swarm.db_path=reopen_workspace(self,previous)
        self.service.pool=self.path.pool
        previous.pool.close()
        self.assertEqual(self.ledger(),before)
        self.fresh_limit=None; self.current_owner=self.owner
        self.checks.clear(); self.commit_checks.clear()
        result=self.call("owner","contribute",data)
        self.assertEqual(self.commit_checks,["owner"])
        self.assertEqual(self.path.revision(),revision+1)
        after=self.ledger()
        self.assertEqual(after[3],sorted([*before[3],expected_receipt]))
        self.fresh_limit=1; self.checks.clear(); self.commit_checks.clear()
        self.assertEqual(self.call("owner","contribute",data),result)
        self.assertEqual(self.checks,["owner"])
        self.assertEqual(self.commit_checks,[])
        self.assertEqual(self.ledger(),after)
        self.assertEqual(self.path.revision(),revision+1)

    def test_first_invite_rolls_back_after_native_write(self):
        self.late_commit(self.invite())
        self.assertEqual(len(self.ledger()[0]),1)

    def test_reply_rolls_back_after_native_write(self):
        member,post=self.pending_question()
        data=dict(action="answer",member=member["id"],revision=member["revision"],post=post["id"],
                  approved=True,body="Review the example.",request_id="community-answer-fresh-002")
        self.late_commit(data,revoked=True)
        replied,=self.call("viewer")["projects"][0]["members"][0]["posts"]
        self.assertEqual((replied["state"],replied["reply"]),("replied","Review the example."))


@skipUnless(_HOSTED and os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL")
class OrdinaryCommunityCommits(TestCase):
    def revoked_cookie(self, *, owner_revoke):
        from concurrent.futures import ThreadPoolExecutor
        from psycopg.pq import TransactionStatus
        from studio import cloud
        from tests import test_vercel_http as web_fixture
        from tests.borrowed_fixture import setup_fixture
        web=setup_fixture(self,web_fixture.VercelHTTP())
        api=web_fixture.API
        path=web.service.swarm.db_path
        web.login()
        viewer=web.open()
        web.login("reader",viewer)
        def ok(client,op="community",data=None):
            reply=client.get(api+op) if data is None else client.post(api+op,json=data)
            self.assertEqual(reply.status_code,200,reply.text)
            return reply.json()
        ok(web.client,"contribute",dict(action="invite",email="reader@example.org",approved=True,
            kind="general",label="Fictional guide review",brief="Use synthetic examples only.",
            request_id="ordinary-community-invite-1"))
        member=ok(viewer)["projects"][0]["members"][0]
        ok(viewer,"contribute",dict(action="join",member=member["id"],revision=member["revision"],
            consent=True,credit="Fictional credit",request_id="ordinary-community-join-1"))
        member=ok(viewer)["projects"][0]["members"][0]
        ok(viewer,"contribute",dict(action="question",member=member["id"],revision=member["revision"],
            body="Which fictional example should I inspect?",request_id="ordinary-community-question-1"))
        member=ok(viewer)["projects"][0]["members"][0]
        post,=member["posts"]
        ticket=post["ticket"]
        self.assertIsNotNone(ticket)
        payload=dict(action="revoke" if owner_revoke else "withdraw",member=member["id"],
                     revision=member["revision"],request_id="ordinary-community-withdrawal-1")
        primary=web.client if owner_revoke else viewer
        alternate=web.open()
        web.login("owner" if owner_revoke else "reader",alternate)
        token=primary.cookies[cloud.SESSION]
        other_token=alternate.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        principal=web.service.identity.validate(token)
        other=web.service.identity.validate(other_token)
        self.assertEqual((principal.email,principal.role),(other.email,other.role))
        receipt=dict(id=org_community._hash(principal.role,principal.email,payload["request_id"]),
                     digest=org_community._hash(json.dumps(payload,sort_keys=True)))
        tables=(("org_community_projects","id"),("org_community_members","id"),
                ("org_community_posts","id"),("org_community_changes","id"),
                ("org_cases","id"),("org_case_history","case_id,revision"))
        def state(db):
            return {table:[dict(r) for r in db.execute("SELECT * FROM "+table+" ORDER BY "+key)]
                    for table,key in tables}
        original=store.database
        def saved():
            with original(path) as db:
                return state(db)
        before=saved()
        revision=path.revision()
        self.assertTrue(any(r["id"]==ticket for r in before["org_cases"]))
        self.assertTrue(any(r["case_id"]==ticket for r in before["org_case_history"]))
        def deleted(after):
            self.assertEqual(after["org_community_projects"],before["org_community_projects"])
            expected=[dict(r) for r in before["org_community_members"]]
            changed=next(r for r in expected if r["id"]==member["id"])
            actual=next(r for r in after["org_community_members"] if r["id"]==member["id"])
            self.assertEqual(changed["state"],"active")
            self.assertGreaterEqual(actual["updated"],changed["updated"])
            changed.update(state="revoked" if owner_revoke else "withdrawn",credit="",joined=None,
                           first_action=None,returned=None,updated=actual["updated"],revision=changed["revision"]+1)
            self.assertEqual(after["org_community_members"],expected)
            self.assertEqual(after["org_community_posts"],[r for r in before["org_community_posts"] if r["author"]!=member["id"]])
            self.assertEqual(after["org_cases"],[r for r in before["org_cases"] if r["id"]!=ticket])
            self.assertEqual(after["org_case_history"],[r for r in before["org_case_history"] if r["case_id"]!=ticket])
            self.assertEqual(after["org_community_changes"],sorted([*before["org_community_changes"],receipt],key=lambda r:r["id"]))
        staged=[]
        @contextmanager
        def revoke_after_current(location,write=False,**kwargs):
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    value=state(db)
                    deleted(value)
                    self.assertIs(db._pg,web.pool.local.connection)
                    self.assertEqual(db._pg.info.transaction_status,TransactionStatus.INTRANS)
                    staged.append(value)
                    def logout():
                        with original(path) as observer:
                            self.assertEqual(state(observer),before)
                        web.service.identity.logout(token)
                    with ThreadPoolExecutor(1) as worker:
                        worker.submit(logout).result(timeout=5)
                    self.assertIsNone(web.service.identity.validate(token))
        with patch.object(web.service.identity,"_clock",return_value=principal.fresh_until):
            self.assertIsNone(web.service.identity.validate(token,fresh=True))
            self.assertEqual(web.service.identity.validate(token),principal)
            with patch.object(store,"database",side_effect=revoke_after_current):
                reply=primary.post(api+"contribute",json=payload)
        self.assertEqual(len(staged),1)
        self.assertIsNone(web.service.identity.validate(token))
        self.assertIsNotNone(web.service.identity.validate(other_token))
        if reply.status_code==200:
            self.assertEqual(saved(),staged[0])
            self.assertEqual(path.revision(),revision+1)
            self.fail("Ordinary Community retirement committed after its exact cookie was revoked.")
        self.assertEqual(reply.status_code,403,reply.text)
        self.assertEqual(saved(),before)
        self.assertEqual(path.revision(),revision)
        self.assertEqual(primary.post(api+"contribute",json=payload).status_code,401)
        import time
        moment=int(time.time())
        with patch("time.time",return_value=moment),patch.object(web.service.identity,"_clock",return_value=other.fresh_until):
            self.assertIsNone(web.service.identity.validate(other_token,fresh=True))
            self.assertEqual(web.service.identity.validate(other_token),other)
            result=ok(alternate,"contribute",payload)
            after=saved()
            deleted(after)
            self.assertEqual(path.revision(),revision+1)
            self.assertEqual(ok(alternate,"contribute",payload),result)
        self.assertEqual(saved(),after)
        self.assertEqual(path.revision(),revision+1)
        self.assertEqual(ok(viewer if owner_revoke else alternate)["projects"],[])
        web.assert_no_hosted()

    def test_owner_revoke_rolls_back_after_exact_ordinary_cookie_logout(self):
        self.revoked_cookie(owner_revoke=True)

    def test_viewer_withdraw_rolls_back_after_exact_ordinary_cookie_logout(self):
        self.revoked_cookie(owner_revoke=False)
