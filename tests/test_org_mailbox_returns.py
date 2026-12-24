"""Retained exact private inbox receipt bindings, not automatic model-directed setup."""
from studio import org_chat, org_mailbox, org_store as store
from tests.historical_workspace_fixture import History


class HistoricalMailboxReturns(History):
    def listen(self, target, recipient, question):
        with store.database(self.path,write=True) as db:
            # Pure schema/binding for an explicit prior request only.
            org_mailbox._listen(db,target,recipient,question)

    def receipt(self,target="visual",**values):
        with store.database(self.path,write=True) as db:
            org_mailbox.receipt(db,target,self.now,**values)
        self.restart()

    def history(self,actor):
        with store.database(self.path) as db:
            return org_chat.history(db,self.now,"dm:"+actor)["items"]

    def test_pending_private_status_is_a_reply_and_root_uses_current_verification(self):
        asked=self.ask("design","Check the prior inbox.")
        other=self.ask("design","Do not answer another question.")
        self.listen("visual","design",asked)
        self.receipt(waiting=True,problem="Waiting for verification.")
        self.receipt(waiting=True,problem="Waiting for verification.")
        self.assertEqual(len([m for m in self.history("design") if m["body"]=="Waiting for verification."]),1)
        self.receipt(address="visual@example.invalid")
        self.receipt(address="visual@example.invalid")
        result,=[m for m in self.history("design") if "visual@example.invalid" in m["body"]]
        self.assertEqual(result["answers"],[asked])
        self.assertNotIn(other,result["answers"])
        self.assertFalse(self.history("coordinator"))
        self.assertFalse(self.rows("SELECT 1 FROM org_inbox_receipts"))

    def test_routed_inbox_observes_a_verified_result_without_resubmission(self):
        asked=self.ask("visual")
        self.listen("visual","visual",asked)
        self.receipt(address="visual@example.invalid")
        self.receipt(address="visual@example.invalid")
        result,=[m for m in self.history("visual") if "visual@example.invalid" in m["body"]]
        self.assertEqual(result["answers"],[asked])
        self.assertFalse(self.rows("SELECT 1 FROM org_mail_requests"))

    def test_replacement_cannot_inherit_a_pending_address_request(self):
        asked=self.ask("design")
        self.listen("visual","design",asked)
        self.update("UPDATE org_members SET parent_id='editorial' WHERE id='visual'")
        self.receipt(address="visual@example.invalid")
        result,=[m for m in self.history("design") if "reporting line changed" in m["body"]]
        self.assertEqual(result["answers"],[asked])
        self.assertNotIn("visual@example.invalid",str(self.history("design")))
        self.assertFalse(self.history("coordinator"))
