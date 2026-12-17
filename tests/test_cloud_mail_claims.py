"""Real local worker, SQLite and adapters. The provider and grants stay in memory."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests.hosted_fixture import authorize
from studio import cloud_mail, org_botsinbox, org_mail, org_mailbox, org_store as store


class Claims(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline fixture")))
        self.path=Path(self.enterContext(TemporaryDirectory()))/"test.db"
        self.now=1_800_000_000
        self.keys={}
        self.boxes={}
        self.posts=[]
        self.before_list=self.before_accept=self.after_accept=None
        self.enterContext(patch.object(cloud_mail,"_key",side_effect=lambda _,p,r:self.keys[p,r]))
        self.enterContext(patch.object(org_mail,"_request",side_effect=self.provider))
        self.enterContext(patch.object(org_botsinbox,"read",side_effect=lambda key,ident,**kw:
            dict(account_id=ident,handle=kw["expected"],items=[])))
        self.restart()
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.grant(1)
        self.ask("protocol")

    def grant(self,revision,tenant="first",slot="botsinbox"):
        self.keys[slot,revision]=tenant
        cloud_mail.configure(self.path,slot,revision,bool(tenant),self.now)

    def ask(self,actor):
        with store.database(self.path,write=True) as db:
            body="Please get an inbox for "+actor
            q=store.event(db,self.now,"owner","message","Question",body,peer="coordinator",notify=True)
            context=dict(messages=[dict(id=q,kind="message",sender="owner",body=body)])
            result=org_mailbox.request(db,"coordinator",self.now,context,dict(inbox_for=actor,inbox_question=q))
            self.assertIn("queued",result)

    def provider(self,host,tenant,path,*,body=None):
        self.assertEqual((host,path),(org_botsinbox.HOST,"/v0/inboxes"))
        boxes=self.boxes.setdefault(tenant,[])
        if body is None:
            if self.before_list:
                self.before_list()
            return dict(inboxes=list(boxes))
        address=body["local_part"]+"@botsinbox.com"
        self.posts.append((tenant,address))
        if self.before_accept:
            self.before_accept()
        row=dict(id="box-"+str(len(self.posts)),address=address,active=True)
        boxes.append(row)
        if self.after_accept:
            self.after_accept()
        return row

    def restart(self):
        store.init(self.path,self.now)
        self.service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event()))
        authorize(self.service.swarm,self.now,lambda *a,**kw:self.fail("Unexpected model call"))

    def rows(self,sql):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql)]

    def tick(self,delta=0):
        self.now+=delta
        cloud_mail.tick(self.service,clock=lambda:self.now)

    def verified(self):
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.rows("SELECT member_id,handle FROM org_accounts"),[("protocol",self.posts[0][1])])
        for table in ("org_mail_requests","org_mail_permits","org_inbox_receipts"):
            self.assertFalse(self.rows("SELECT * FROM "+table))
        updates=self.rows("SELECT body FROM org_events WHERE title='Inbox update'")
        self.assertEqual(sum(self.posts[0][1] in row[0] for row in updates),1)

    def test_standby_cannot_provision_or_poll_and_active_worker_still_reads(self):
        swarm=self.service.swarm
        with patch.object(swarm,"org_deployment","other",create=True):
            self.tick()
            cloud_mail._key.assert_not_called()
            self.assertIsNone(cloud_mail._reserve(swarm,self.now))
            self.assertFalse(self.rows("SELECT * FROM org_mail_requests"))
        self.tick()
        self.verified()
        original=self.rows("SELECT * FROM org_accounts")
        org_botsinbox.read.reset_mock()
        cloud_mail._key.reset_mock()
        for field,value in (("org_deployment","other"),("org_parallelism",8),("org_api_model","wrong")):
            with self.subTest(field=field),patch.object(swarm,field,value,create=True):
                self.tick(700)
                self.assertEqual(self.rows("SELECT * FROM org_accounts"),original)
                org_botsinbox.read.assert_not_called()
                cloud_mail._key.assert_not_called()
        self.tick()
        org_botsinbox.read.assert_called_once()
        self.assertEqual(len(self.posts),1)

    def test_deployment_change_during_list_prevents_create_and_stale_read_commit(self):
        def handover():
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_api_capacity SET deployment='next'")
        self.before_list=handover
        self.tick()
        self.assertEqual(self.posts,[])
        self.before_list=None
        self.service.swarm.org_deployment="next"
        self.tick()
        self.verified()
        initial=self.rows("SELECT * FROM org_accounts")
        def read(key,ident,**kw):
            kw["check"]()
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_api_capacity SET deployment='final'")
            with self.assertRaises(ValueError):
                kw["check"]()
            return dict(account_id=ident,handle=kw["expected"],items=[])
        with patch.object(org_botsinbox,"read",side_effect=read) as attempted:
            self.tick(700)
            attempted.assert_called_once()
        self.assertEqual(self.rows("SELECT * FROM org_accounts"),initial)
        self.service.swarm.org_deployment="final"
        self.tick()
        self.assertEqual(self.rows("SELECT checked_at FROM org_accounts"),[(self.now,)])

    def test_live_claim_survives_renewal_until_the_original_returns(self):
        sent,release=Event(),Event()
        def wait():
            sent.set()
            self.assertTrue(release.wait(10))
        self.before_accept=wait
        with ThreadPoolExecutor(1) as pool:
            first=pool.submit(self.tick)
            try:
                self.assertTrue(sent.wait(5))
                lease=self.rows("SELECT client_id,attempt,next_at FROM org_mail_requests")
                self.grant(2)
                self.tick(1)
                self.assertEqual(self.rows("SELECT client_id,attempt,next_at FROM org_mail_requests"),lease)
                self.assertEqual(len(self.posts),1)
            finally:
                release.set()
            first.result(5)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.restart()
        self.tick()
        self.verified()

    def test_old_callback_cannot_release_a_replacement_lease(self):
        sent,release,checking,resume=Event(),Event(),Event(),Event()
        def wait():
            sent.set()
            self.assertTrue(release.wait(10))
        def read():
            checking.set()
            self.assertTrue(resume.wait(10))
        self.before_accept=wait
        with ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.tick)
            try:
                self.assertTrue(sent.wait(5))
                self.before_list=read
                second=pool.submit(self.tick,181)
                self.assertTrue(checking.wait(5))
                lease=self.rows("SELECT attempt FROM org_mail_requests")
                release.set()
                first.result(5)
                self.assertEqual(self.rows("SELECT attempt FROM org_mail_requests"),lease)
                self.assertIsNone(cloud_mail._reserve(self.service.swarm,self.now))
            finally:
                release.set()
                resume.set()
            second.result(5)
        self.verified()

    def test_lost_post_and_delayed_visibility_survive_expiry_and_restart(self):
        pending=[]
        def timeout():
            pending.append(self.boxes["first"].pop())
            self.now+=3
            self.grant(2)
            self.now+=7
            raise TimeoutError
        self.after_accept=timeout
        self.tick()
        self.after_accept=None
        for delta in (5,181,3601,86400):
            self.restart()
            self.tick(delta)
            self.assertEqual(len(self.posts),1)
            self.assertFalse(self.rows("SELECT * FROM org_accounts"))
            self.assertEqual(self.rows("SELECT enabled FROM org_mail_pool"),[(1,)])
        self.boxes["first"].extend(pending)
        self.tick(3601)
        self.verified()

    def test_withdrawal_and_changed_tenant_do_not_clone_the_alias(self):
        def withdraw():
            self.grant(2,None)
            raise OSError
        self.after_accept=withdraw
        self.tick()
        self.after_accept=None
        self.restart()
        self.tick(3601)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.grant(3,"second")
        self.tick()
        self.assertEqual(self.boxes["second"],[])
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.grant(4,None)
        self.now+=30
        self.grant(5)
        self.tick()
        self.tick(1)
        self.verified()
        self.assertEqual(self.rows("SELECT cursor FROM org_accounts"),[(self.now,)])

    def test_another_member_can_use_a_separate_grant_during_recovery(self):
        def lost():
            raise TimeoutError
        self.after_accept=lost
        self.tick()
        self.after_accept=None
        self.grant(1,"second","botsinbox:auxpow")
        self.ask("auxpow")
        self.tick()
        self.tick(3601)
        self.assertEqual([p[0] for p in self.posts],["first","second"])
        self.assertCountEqual(self.rows("SELECT member_id,provider FROM org_accounts"),
                              [("protocol","botsinbox"),("auxpow","botsinbox:auxpow")])

    def test_unspent_permission_survives_interruption_before_dispatch(self):
        def grant_changes_during_listing():
            self.grant(2,None)
        self.before_list=grant_changes_during_listing
        self.tick()
        self.assertFalse(self.posts)
        self.restart()
        self.grant(3,"second")
        self.before_list=None
        self.tick(1)
        self.assertEqual(self.posts[0][0],"second")
        self.verified()

    def test_legacy_unknown_creation_reconciles_only(self):
        # A request left by an older release has no evidence that it was unsent.
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_mail_requests VALUES('protocol','botsinbox',?,'Flint','',0)",("a"*32,))
        self.tick()
        self.assertFalse(self.posts)
        self.assertTrue(self.rows("SELECT * FROM org_mail_requests"))
        self.boxes["first"]=[dict(id="imported",address="flint-"+"a"*20+"@botsinbox.com",active=True)]
        self.tick(3601)
        self.assertFalse(self.posts)
        self.assertEqual(self.rows("SELECT account_id FROM org_accounts"),[("imported",)])

    def test_changed_grant_after_definite_capacity_refusal_can_still_provision(self):
        def refused():
            self.grant(2,"second")
            raise org_mail.MailCapacity
        self.before_accept=refused
        self.tick()
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.boxes["first"])
        self.before_accept=None
        self.restart()
        self.tick(1)
        self.assertEqual([key for key,_ in self.posts],["first","second"])
        self.assertEqual(self.posts[0][1],self.posts[1][1])
        self.assertEqual(self.rows("SELECT handle FROM org_accounts"),[(self.posts[1][1],)])
        self.assertFalse(self.rows("SELECT * FROM org_mail_permits"))

    def test_agentmail_keeps_its_stable_client_id_retry_protocol(self):
        self.grant(1,"other","agentmail")
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_enrollment SET plan='agentmail' WHERE member_id='protocol'")
        clients=[]
        def submit(host,tenant,path,*,body=None):
            self.assertEqual((host,tenant),(org_mail.HOST,"other"))
            if body:
                clients.append(body["client_id"])
                if len(clients)==1:
                    raise TimeoutError
            return dict(inbox_id="verified",email="inbox@example.invalid",client_id=clients[-1])
        with patch.object(org_mail,"_request",side_effect=submit),patch.object(org_mail,"read",
                return_value=dict(account_id="verified",handle="inbox@example.invalid",items=[])):
            self.tick()
            self.restart()
            self.tick(3599)
            self.assertEqual(len(clients),1)
            self.tick(1)
        self.assertEqual(clients,[clients[0],clients[0]])
        self.assertEqual(self.rows("SELECT provider FROM org_accounts"),[("agentmail",)])
