"""Explicit prior registration receipts; current scheduler may expire, never resend."""
from types import SimpleNamespace
from unittest.mock import patch

from studio import cloud_signup, org_chat, org_enrollment_signup as ledger, org_signup_returns
from studio import org_store as store
from tests.historical_workspace_fixture import History


class SignupReturns(History):
    def setUp(self):
        super().setUp()
        self.service=SimpleNamespace(swarm=self.swarm)
        for symbol in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen","studio.cloud_resources._database"):
            guard=self.enterContext(patch(symbol,side_effect=AssertionError("No automatic registration or provider access")))
            self.addCleanup(guard.assert_not_called)

    def seed(self, state="registering", *, recipient="design", question=None, sent=True, actor="visual"):
        with store.database(self.path,write=True) as db:
            ledger.install(db)
            pin,_=ledger._path(db,actor)
            self.assertTrue(pin)
            db.execute("""INSERT INTO org_agent_signup(actor,revision,status,username,path,requester,approved_at,
                expires_at,epoch,deployment,deadline,sent_at,receipt,organization_id,inbox_id,seal)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (actor,3,state,"fixture-alias",pin,recipient,self.now-90,self.now-15,
                 store.settings(db)["epoch"],"prior-deployment",self.now-1,self.now-30 if sent else None,
                 "private-provider-receipt","private-org-id","private-inbox-id","private-seal"))
            if question is not None:
                db.execute("""CREATE TABLE org_signup_returns(actor TEXT PRIMARY KEY,reporter TEXT NOT NULL,
                    question INTEGER,voice INTEGER,handoff INTEGER,checks TEXT NOT NULL,notice INTEGER)""")
                db.execute("INSERT INTO org_signup_returns VALUES(?,?,?,NULL,NULL,'[]',NULL)",(actor,recipient,question))

    def tick(self):
        result=cloud_signup.tick(self.service,clock=lambda:self.now)
        self.restart()
        self.service.swarm=self.swarm
        return result

    def history(self,actor="design"):
        with store.database(self.path) as db:
            return org_chat.history(db,self.now,"dm:"+actor)["items"]

    def test_delegated_loss_after_dispatch_is_one_unknown_after_restart(self):
        asked=self.ask("design","Check earlier account registration.")
        other=self.ask("design","What is two plus two?")
        self.seed(question=asked)
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(self.one("SELECT status,revision FROM org_agent_signup")[:],("unknown",4))
        result,=[m for m in self.history() if "unconfirmed outcome" in m["body"]]
        self.assertEqual(result["answers"],[asked])
        self.assertNotIn(other,result["answers"])
        self.assertFalse(self.history("coordinator"))
        for secret in ("private-provider-receipt","private-org-id","private-inbox-id","private-seal"):
            self.assertNotIn(secret,str(self.history()))
        self.assertFalse(self.rows("SELECT 1 FROM org_accounts"))
        self.assertFalse(self.rows("SELECT 1 FROM org_signup_returns"))

    def test_independent_signup_is_not_an_answer_to_unrelated_dm(self):
        self.ask("design","What is two plus two?")
        self.seed()
        self.assertTrue(self.tick())
        self.assertFalse(self.rows("SELECT 1 FROM org_events WHERE title='Registration update'"))

    def test_expired_unsent_attachment_does_not_claim_success(self):
        asked=self.ask("design","Check an earlier inbox attachment.")
        self.seed("attaching",question=asked,sent=False)
        self.assertTrue(self.tick())
        self.assertEqual(self.one("SELECT status,seal FROM org_agent_signup")[:],("held","private-seal"))
        self.assertFalse(self.tick())
        report,=[m for m in self.history() if "on hold" in m["body"]]
        self.assertEqual(report["answers"],[asked])
        self.assertFalse(self.rows("SELECT 1 FROM org_accounts"))

    def test_new_reporting_identity_does_not_inherit_old_question(self):
        asked=self.ask("design")
        self.seed(question=asked)
        self.update("UPDATE org_members SET parent_id='editorial' WHERE id='visual'")
        self.assertTrue(self.tick())
        self.assertFalse(self.rows("SELECT 1 FROM org_events WHERE title='Registration update'"))
        self.assertEqual(self.one("SELECT status FROM org_agent_signup")[0],"unknown")

    def test_archived_or_wrong_original_question_gets_no_late_delivery(self):
        asked=self.ask("coordinator")
        self.seed(question=asked,recipient="design")
        self.assertTrue(self.tick())
        self.assertFalse(self.rows("SELECT 1 FROM org_events WHERE title='Registration update'"))
        self.assertFalse(self.rows("SELECT 1 FROM org_signup_returns"))

    def test_shutdown_preserves_prior_unconfirmed_dispatch(self):
        self.seed()
        self.swarm.org_shutdown.set()
        self.assertFalse(cloud_signup.tick(self.service,clock=lambda:self.now))
        self.assertEqual(self.one("SELECT status FROM org_agent_signup")[0],"registering")

    def test_old_permissions_expire_when_central_registration_is_retired(self):
        asked=self.ask("design")
        self.seed("allowed",question=asked,sent=False)
        self.assertTrue(self.tick())
        self.assertEqual(self.one("SELECT status FROM org_agent_signup")[0],"expired")
        result,=[m for m in self.history() if "expired before dispatch" in m["body"]]
        self.assertEqual(result["answers"],[asked])
        with store.database(self.path) as db:
            card=ledger.view(db,self.now,{},only="visual")["visual"]
            self.assertFalse(card["can_approve"])
            self.assertEqual(card["status"],"expired")
