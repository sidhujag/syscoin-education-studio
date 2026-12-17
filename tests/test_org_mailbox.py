"""Operational mailbox requests with no provider, credential or network access."""
from unittest import TestCase
from studio import cloud_mail, org_chat, org_inboxes, org_mailbox, org_store as store
from tests import test_org_runtime as scripted


class Requests(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)

    def test_every_active_member_can_request_a_private_inbox(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        with store.database(f.path,write=True) as db:
            people=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active")]
            self.assertEqual(len(people),42)
            for actor in people:
                schema={"properties":{}}
                org_mailbox.offer(db,store.member(db,actor),{},schema)
                self.assertIn("inbox_for",schema["properties"])
                self.assertIn("queued",org_mailbox.request(db,actor,f.now,{},{"inbox_for":"self"}))
                self.assertEqual(org_inboxes._email_state(db,actor)["state"],"proposed")
            self.assertEqual(db.execute("SELECT count(*) FROM org_enrollment WHERE plan='botsinbox'").fetchone()[0],42)
        leases=[cloud_mail._reserve(f.path,f.now) for _ in people]
        self.assertCountEqual([row[0] for row in leases],people)
        self.assertIsNone(cloud_mail._reserve(f.path,f.now))
        f.restart()
        self.assertEqual(cloud_mail._reserve(f.path,f.now+181)[3],leases[0][3])
        self.assertEqual(f.usage()["calls"],0)

    def test_requester_can_only_use_the_current_reporting_tree(self):
        f=self.f
        slot="botsinbox:spanish-examples"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        with store.database(f.path,write=True) as db:
            for actor in ("engineering","spanish-glossary"):
                self.assertIn("No inbox",org_mailbox.request(db,actor,f.now,{},{"inbox_for":"Kiko Lerma"}))
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment WHERE plan!=''").fetchone())
            for actor in ("community-spanish","community","coordinator"):
                self.assertIn("queued",org_mailbox.request(db,actor,f.now,{},{"inbox_for":"Kiko Lerma"}))
        self.assertEqual(cloud_mail._reserve(f.path,f.now)[:2],("spanish-examples",slot))
        self.assertIsNone(cloud_mail._reserve(f.path,f.now))

    def test_self_request_is_delivered_once_even_after_a_temporary_hold(self):
        f=self.f
        slot="agentmail:auxpow"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        question=f.ask("auxpow","Make yourself an inbox and tell me the address.")
        self.assertTrue(f.tick(inbox_for="self",email_plan="agentmail",report="Already verified."))
        self.assertEqual(f.sent[-1]["you"]["email"]["connected_providers"],["agentmail"])
        self.assertEqual(cloud_mail._reserve(f.path,f.now)[:2],("auxpow",slot))
        f.restart()
        with store.database(f.path,write=True) as db:
            for _ in range(2):
                org_mailbox.receipt(db,"auxpow",f.now+1,problem="Still checking",waiting=True)
            for _ in range(2):
                org_mailbox.receipt(db,"auxpow",f.now+2,address="member@example.invalid")
            history=org_chat.history(db,f.now+5,"dm:auxpow")["items"]
            self.assertEqual(len(history),4)
            self.assertIn("queued",history[1]["body"])
            self.assertEqual(history[2]["body"],"Still checking")
            self.assertIn("member@example.invalid",history[-1]["body"])
            self.assertEqual(history[-1]["reply_to"],question)
        self.assertEqual(f.usage()["calls"],1)

    def test_private_voice_returns_to_owner_chat_and_shared_contexts_do_not(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail",1,True,f.now)
        with store.database(f.path,write=True) as db:
            for actor,context in (("engineering",{"voice_request":{"source":"Studio call"}}),
                                  ("marketing",{"voice_request":{"source":"Meet"}}),
                                  ("community",{"group_request":{"owner":True}})):
                org_mailbox.request(db,actor,f.now,context,{"inbox_for":"self"})
                org_mailbox.receipt(db,actor,f.now,address=actor+"@example.invalid")
                items=org_chat.history(db,f.now,"dm:"+actor)["items"]
                self.assertEqual(len(items),int(actor=="engineering"))

    def test_existing_address_is_only_returned_in_a_private_conversation(self):
        f=self.f
        address="member@example.invalid"
        f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                 VALUES('auxpow','email','agentmail','one',?,'agentmail',?)""",address,f.now)
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        with store.database(f.path,write=True) as db:
            for context in ({"voice_request":{"source":"Meet"}},{"group_request":{"owner":True}},{}):
                self.assertNotIn(address,org_mailbox.request(db,"engineering",f.now,context,{"inbox_for":"auxpow"}))
            self.assertIn(address,org_mailbox.request(db,"engineering",f.now,
                         {"voice_request":{"source":"Studio call"}},{"inbox_for":"auxpow"}))
        self.assertIsNone(cloud_mail._reserve(f.path,f.now))
