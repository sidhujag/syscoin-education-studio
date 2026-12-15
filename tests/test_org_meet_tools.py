"""Private Aster requests against the real turn ledger and synthetic Meet history."""

from unittest import TestCase
from unittest.mock import patch

from studio import org_meet_console, org_meet_memory, org_store
from tests import test_org_meet_history as history, test_org_runtime as scripted


class PrivateMeetActions(TestCase):
    def setUp(self):
        f = self.f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.stop()
        ctl = self.ctl = org_meet_console.Controller(f.swarm, clock=lambda: f.now)
        f.swarm.meet = ctl
        self.addCleanup(ctl.close)
        self.enterContext(patch.object(ctl, "_configured", return_value=True))
        fixture = history.History()
        fixture.setUp()
        self.api = self.enterContext(patch.object(ctl, "_api", return_value=fixture.get))
        self.check = self.enterContext(patch.object(ctl, "_check"))
        self.start = self.enterContext(patch.object(ctl, "_start"))
        self.action = "none"
        f.request.side_effect = self.provider

    def provider(self, name, model, context, schema, instructions, *, before_send, **options):
        self.assertEqual(name, "organization_reply")
        before_send()
        self.f.sent.append(context)
        if self.f.during:
            self.f.during()
        result = {"answer": "I remember the checklist."}
        if "meet_action" in schema["properties"]:
            result["meet_action"] = self.action
        return result, scripted.USAGE

    def ask(self, member="coordinator"):
        return self.f.owner_action("ask", member_id=member, body="What was Riley's checklist reference?")["item_id"]

    def allow_return(self):
        with org_store.database(self.f.path) as db:
            epoch = org_store.settings(db)["epoch"]
            self.ctl.rejoin = org_meet_console.Permission(
                epoch,False,self.f.now+300,"abc-defg-hij",True,org_meet_memory.snapshot(db))
        self.action = "rejoin"

    def test_recall_is_for_aster_only_and_does_not_import_messages(self):
        self.ask()
        self.assertTrue(self.f.tick())
        self.assertIn("782041",str(self.f.sent[0]["private_recollection"]))
        self.ask("marketing")
        self.assertTrue(self.f.tick(after=6))
        self.assertNotIn("private_recollection",self.f.sent[1])
        self.assertEqual(self.api.call_count,1)
        with org_store.database(self.f.path) as db:
            self.assertNotIn("782041", "\n".join(db.iterdump()))
        self.start.assert_not_called()
        self.check.assert_not_called()

    def test_prepare_follows_the_committed_owner_reply(self):
        self.action = "prepare"
        self.ask()
        self.check.side_effect = lambda: self.assertEqual(
            self.f.one("SELECT status FROM org_questions")[0],"answered")
        self.assertTrue(self.f.tick())
        self.check.assert_called_once_with()
        self.assertTrue(self.ctl.state()["suggested"])
        self.f.now += 600
        state = self.ctl.state()
        self.assertFalse(state["ready"])
        self.assertNotIn("Ready to request admission",state["detail"])
        self.start.assert_not_called()

    def test_cancellation_prevents_action_even_after_send(self):
        self.allow_return()
        item = self.ask()
        self.assertTrue(self.f.tick(during=lambda:self.f.owner_action("cancel_ask",item_id=item)))
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertEqual(self.f.one("SELECT status FROM org_questions")[0],"cancelled")
        self.start.assert_not_called()

    def test_rejoin_grant_revoked_while_thinking(self):
        self.allow_return()
        self.ask()
        def revoke():
            self.ctl.action(dict(action="forget",revision=self.ctl.state()["revision"]))
        self.assertTrue(self.f.tick(during=revoke))
        self.assertIn("rejoin",self.f.sent[0]["voice_access"]["meet"]["actions"])
        self.assertFalse(self.ctl.state()["rejoin_until"])
        self.start.assert_not_called()

    def test_only_same_authorized_session_can_be_requested(self):
        self.allow_return()
        self.f.owner_action("ask",member_id="coordinator",body="Please come back to our call.")
        self.assertTrue(self.f.tick())
        self.start.assert_called_once_with(self.ctl.rejoin,True)
        self.assertFalse(self.ctl.state()["enabled"])
