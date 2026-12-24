"""Signed inbox approvals retain one provider client ID/lease across loss and revocation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_mail, org_botsinbox, org_mail, org_store as store
from tests import seeded_roster, test_app_worker_mail as fixture


class Claims(TestCase):
    def setUp(self):
        self.h=h=fixture.WorkerMail()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.now=lambda:h.f.now
        self.path=h.f.path
        self.actor="coordinator"
        self.clients=[]
        self.reads=[]
        self.before=self.after=None
        self.remote=h.remote.copy()
        self.provider=self.enterContext(patch.object(org_mail,"_request",side_effect=self.send))
        self.vault=self.enterContext(patch.object(cloud_mail,"_key",return_value=fixture.fixture.KEY))

    def approve(self,hours=24):
        item=self.h.option("provision")
        return self.h.call("open_inbox",selection=item["selection"],confirm=True,hours=hours)["id"]

    def send(self,host,key,path,*,params=None,body=None,before_send=None):
        self.assertEqual((host,key),(org_mail.HOST,fixture.fixture.KEY))
        if path=="/v0/inboxes":
            self.clients.append(body["client_id"])
            if self.before:
                self.before()
            self.remote.update(client_id=body["client_id"])
            if self.after:
                self.after()
            return self.remote
        self.reads.append(path)
        if path.endswith("/messages"):
            return {"messages":[]}
        return self.remote

    def tick(self,delta=0):
        self.h.f.now+=delta
        cloud_mail.tick(self.h.s,clock=self.now)

    def rows(self,sql,*args):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql,args)]

    def verified(self):
        self.assertEqual(self.h.worker("mail_status")["data"]["status"],"verified")
        self.assertEqual(len(set(self.clients)),1)
        self.assertFalse(self.rows("SELECT * FROM org_mail_requests"))

    def test_standby_cannot_provision_or_poll_and_active_worker_still_reads(self):
        self.approve()
        prior=self.h.s.swarm.org_deployment
        self.h.s.swarm.org_deployment="wrong-release"
        self.tick(1)
        self.vault.assert_not_called()
        self.assertFalse(self.clients)
        self.h.s.swarm.org_deployment=prior
        self.tick()
        self.verified()
        self.provider.reset_mock()
        self.vault.reset_mock()
        self.h.s.swarm.org_deployment="older-release"
        self.tick(700)
        self.provider.assert_not_called()
        self.vault.assert_not_called()
        self.h.s.swarm.org_deployment=prior
        self.tick()
        self.assertEqual(self.clients,[self.clients[0]])
        self.assertTrue(self.provider.called)

    def test_deployment_change_during_create_prevents_old_commit(self):
        self.approve()
        prior=self.h.s.swarm.org_deployment
        self.after=lambda:setattr(self.h.s.swarm,"org_deployment","wrong-release")
        self.tick(1)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.assertEqual(len(self.clients),1)
        self.assertFalse(self.reads)
        self.after=None
        self.h.s.swarm.org_deployment=prior
        self.tick()
        self.verified()

    def test_live_claim_survives_renewal_until_the_original_returns(self):
        self.approve()
        sent,release=Event(),Event()
        def wait():
            sent.set()
            self.assertTrue(release.wait(5))
        self.before=wait
        with ThreadPoolExecutor(1) as pool:
            first=pool.submit(self.tick,1)
            try:
                self.assertTrue(sent.wait(3))
                lease=self.rows("SELECT client_id,attempt,next_at FROM org_mail_requests")
                self.h.configure(2)
                self.approve()
                self.tick(1)
                self.assertEqual(self.rows("SELECT client_id,attempt,next_at FROM org_mail_requests"),lease)
                self.assertEqual(len(self.clients),1)
            finally:
                release.set()
            first.result(5)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.before=None
        self.tick()
        self.verified()

    def test_old_callback_cannot_release_a_replacement_lease(self):
        self.approve()
        sent,release,checking,resume=Event(),Event(),Event(),Event()
        def wait():
            if len(self.clients)==1:
                sent.set(); self.assertTrue(release.wait(5))
            else:
                checking.set(); self.assertTrue(resume.wait(5))
        self.before=wait
        with ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.tick,1)
            try:
                self.assertTrue(sent.wait(3))
                second=pool.submit(self.tick,181)
                self.assertTrue(checking.wait(3))
                lease=self.rows("SELECT attempt FROM org_mail_requests")
                release.set()
                first.result(5)
                self.assertEqual(self.rows("SELECT attempt FROM org_mail_requests"),lease)
                self.assertFalse(self.rows("SELECT * FROM org_accounts"))
            finally:
                release.set(); resume.set()
            second.result(5)
        self.verified()

    def test_lost_post_does_not_extend_expired_owner_approval(self):
        self.approve(hours=1)
        def lost():
            raise TimeoutError
        self.after=lost
        self.tick(1)
        self.after=None
        self.assertEqual(len(self.clients),1)
        self.tick(3600)
        self.tick(86400)
        self.assertEqual(len(self.clients),1)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        seeded_roster.init(self.path,self.now())
        self.approve()
        self.tick()
        self.verified()

    def test_another_signed_member_can_use_a_separate_grant_during_recovery(self):
        from studio import agent_arrival
        other,member=self.h.place_other()
        slot="agentmail:"+member
        cloud_mail.configure(self.path,slot,1,True,self.now())
        choices=self.h.call("inboxes")["items"]
        for actor in (self.actor,member):
            selection=next(row["selection"] for row in choices if row["seat"]==actor)
            self.h.call("open_inbox",selection=selection,confirm=True)
        clients={}
        attempts=[]
        def backend(host,key,path,*,body=None,**other):
            self.assertEqual(host,org_mail.HOST)
            if body:
                client=body["client_id"]
                attempts.append(client)
                if len(attempts)==1:
                    raise TimeoutError
                if client not in clients:
                    suffix=str(len(clients))
                    clients[client]=dict(client_id=client,inbox_id="mailbox"+suffix+"@provider.invalid",
                                         email="member"+suffix+"@example.invalid")
                return clients[client]
            return next(value for value in clients.values() if path.endswith(value["inbox_id"].replace("@","%40")))
        with patch.object(org_mail,"_request",side_effect=backend):
            self.tick(1)
            self.tick()
            self.assertEqual(len(attempts),2)
            self.assertNotEqual(attempts[0],attempts[1])
            # The blocked independent first seat's earlier provider lease is
            # retained while the other seat completes; no forced retry.
            self.assertEqual(len(self.rows("SELECT * FROM org_accounts")),1)
            self.assertEqual(self.rows("SELECT client_id FROM org_mail_requests"),[(attempts[0],)])
            self.tick(3600)
            self.assertEqual(attempts,[attempts[0],attempts[1],attempts[0]])
        self.assertCountEqual(self.rows("SELECT member_id,provider FROM org_accounts"),
                              [(self.actor,self.h.slot),(member,slot)])

    def test_key_rotation_needs_fresh_owner_approval(self):
        self.approve()
        self.after=lambda:self.h.configure(2)
        self.tick(1)
        self.after=None
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.tick(4000)
        self.assertEqual(len(self.clients),1)
        self.approve()
        self.tick()
        self.verified()

    def test_legacy_botsinbox_unknown_creation_cannot_dispatch_without_signed_inbox_or_repeat_write(self):
        self.h.configure(2,False)
        with store.database(self.path,write=True) as db:
            # Explicit old unresolved alias and provider pool grant only.
            db.execute("INSERT INTO org_mail_requests VALUES(?,?,?,?,?,?)",
                       (self.actor,"botsinbox","a"*32,"Old alias","",0))
        cloud_mail.configure(self.path,"botsinbox",1,True,self.now())
        choices=self.h.owner(action="catalog")["items"]
        self.assertEqual([r["id"] for r in choices],["studio.mail"])
        self.assertEqual(self.h.option("provision")["provider"],"botsinbox")
        self.tick(3601)
        self.vault.assert_not_called()
        self.provider.assert_not_called()
        self.assertEqual(self.rows("SELECT client_id FROM org_mail_requests"),[("a"*32,)])
        self.approve()
        def reconcile(key,actor,name,client,**options):
            self.assertEqual(client,"a"*32)
            options["check"]()
            # An old unknown dispatch never gets a new POST permit.
            with self.assertRaises(ValueError):
                options["before_write"]()
            raise OSError("unresolved")
        with patch.object(org_botsinbox,"provision",side_effect=reconcile) as lookup:
            self.tick(1)
            lookup.assert_called_once()
        self.provider.assert_not_called()
        self.assertEqual(self.rows("SELECT client_id FROM org_mail_requests"),[("a"*32,)])

    def test_definite_capacity_refusal_requires_new_owner_approval(self):
        self.approve()
        def refused():
            raise org_mail.MailCapacity
        self.before=refused
        self.tick(1)
        self.before=None
        self.assertEqual(len(self.clients),1)
        self.assertFalse(self.rows("SELECT * FROM org_accounts"))
        self.tick(3601)
        self.assertEqual(len(self.clients),1)
        self.h.configure(2)
        self.approve()
        self.tick()
        self.assertEqual(len(self.clients),2)
        self.assertEqual(self.h.worker("mail_status")["data"]["status"],"verified")

    def test_agentmail_keeps_its_stable_client_id_retry_protocol(self):
        self.approve()
        def lost():
            if len(self.clients)==1:
                raise TimeoutError
        self.after=lost
        self.tick(1)
        seeded_roster.init(self.path,self.now())
        self.tick(3599)
        self.assertEqual(len(self.clients),1)
        self.tick(1)
        self.assertEqual(len(self.clients),2)
        self.verified()
