"""Unresolved historical registrations remain sealed and visible, cannot start new accounts."""
from unittest import TestCase
from unittest.mock import patch

from tests.independent_pg_fixture import IndependentService
from tests.test_signup_returns import check_registration_view
from studio import cloud_resources, cloud_signup, org_enrollment_signup as ledger, org_store as store


class RegistrationHistory(TestCase):
    def setUp(self):
        f=self.f=IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path=f.owner.swarm.db_path
        self.actor=f.members["engineering"]
        for name in ("socket.getaddrinfo","socket.socket.connect"):
            guard=self.enterContext(patch(name,side_effect=AssertionError("Offline receipt only")))
            self.addCleanup(guard.assert_not_called)

    def test_inactive_registration_view_skips_unrecorded_roster(self):
        check_registration_view(self,self.path,self.f.now,self.actor)

    def seed(self,state="unknown"):
        with store.database(self.path,write=True) as db:
            ledger.install(db)
            pin,_=ledger._path(db,self.actor)
            db.execute("""INSERT INTO org_agent_signup(actor,revision,status,username,path,requester,approved_at,
               expires_at,epoch,deployment,deadline,sent_at,receipt,organization_id,inbox_id,seal)
               VALUES(?,2,?,'saved-alias',?,'',?,?,1,'previous-deployment',?,?,
                       'synthetic-receipt','synthetic-org','synthetic-inbox','sealed-material')""",
               (self.actor,state,pin,self.f.now-90,self.f.now-30,self.f.now-1,self.f.now-60))

    def test_unknown_signup_and_restart_never_resend_or_allow_a_second_registration(self):
        self.seed()
        cold=self.f.cold()
        card=cloud_resources.read(cold)["registration"][self.actor]
        self.assertEqual((card["status"],card["can_approve"]),("unknown",False))
        for field in ("synthetic-receipt","synthetic-org","synthetic-inbox","sealed-material"):
            self.assertNotIn(field,str(card))
        for action in ("approve_registration","attach_registration","verify_registration"):
            with self.assertRaisesRegex(ValueError,"Agents manage"):
                cloud_signup.manage(cold,dict(action=action,actor=self.actor))
        self.assertFalse(cloud_signup.tick(cold,clock=lambda:self.f.now+100))
        with store.database(cold.swarm.db_path) as db:
            self.assertEqual(ledger.record(db,self.actor)["status"],"unknown")
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_unknown_readback_keeps_unrecoverable_secret_sealed_and_inactive(self):
        self.seed("held")
        slot="agentmail:"+self.actor
        with self.assertRaisesRegex(ValueError,"Mailboxes and credentials"):
            cloud_resources.edit(self.f.owner,dict(action="save",slot=slot,revision=0,value="fixture-account-key"))
        with store.database(self.path) as db:
            row=ledger.record(db,self.actor)
            self.assertEqual((row["status"],row["seal"]),("held","sealed-material"))
            self.assertFalse(db.execute("SELECT 1 FROM org_accounts WHERE member_id=?",(self.actor,)).fetchone())
