"""Operational mailbox requests with no provider, credential or network access."""
from unittest import TestCase
from studio import cloud_mail, org_chat, org_directory, org_inboxes, org_mailbox, org_store as store
from tests import test_org_runtime as scripted


class Requests(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)

    def test_two_questions_retain_the_answer_and_a_private_receipt_route(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox:auxpow",1,True,f.now)
        request=f.ask("engineering","Please set up an inbox for Bina.")
        other=f.ask("engineering","Who covers protocol?")
        self.assertTrue(f.tick(inbox_for="auxpow",inbox_question=request,
                               report="I created it.",other_answer="Flint Ochoa covers protocol."))
        with store.database(f.path) as db:
            msg=org_chat.history(db,f.now,"dm:engineering")["items"][-1]
            self.assertIn("Flint Ochoa",msg["body"])
            self.assertIn("queued",msg["body"])
            self.assertNotIn("I created",msg["body"])
            self.assertCountEqual(msg["answers"],[request,other])
            self.assertEqual(db.execute("SELECT question FROM org_inbox_receipts").fetchone()[0],request)

    def test_every_active_member_can_request_a_private_inbox(self):
        f=self.f
        people=[r[0] for r in f.rows("SELECT id FROM org_members WHERE active")]
        for actor in people:
            cloud_mail.configure(f.path,"botsinbox:"+actor,1,True,f.now)
        with store.database(f.path,write=True) as db:
            self.assertEqual(len(people),42)
            for actor in people:
                schema={"properties":{}}
                org_mailbox.offer(db,store.member(db,actor),{},schema)
                self.assertIn("inbox_for",schema["properties"])
                self.assertIn("queued",org_mailbox.request(db,actor,f.now,{},{"inbox_for":"self"}))
                self.assertEqual(org_inboxes._email_state(db,actor)["state"],"proposed")
            self.assertEqual(db.execute("SELECT count(*) FROM org_enrollment WHERE plan='botsinbox:'||member_id").fetchone()[0],42)
        leases=[cloud_mail._reserve(f.swarm,f.now) for _ in people]
        self.assertCountEqual([row[0] for row in leases],people)
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now))
        f.restart()
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now+181)[3],leases[0][3])
        self.assertEqual(f.usage()["calls"],0)

    def test_simultaneous_workers_serialize_creation_per_connection(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        with store.database(f.path,write=True) as db:
            for actor in ("auxpow","marketing"):
                org_mailbox.request(db,actor,f.now,{},{"inbox_for":"self"})
        claim=cloud_mail._reserve(f.swarm,f.now)
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now))
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now+181)[3],claim[3])

    def test_paused_grant_retains_one_result_until_the_request_is_resolved(self):
        f=self.f
        slot="botsinbox:auxpow"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        question=f.ask("engineering","Get an address for Bina and confirm it.")
        f.tick(inbox_for="auxpow")
        claim=cloud_mail._reserve(f.swarm,f.now)
        cloud_mail.configure(f.path,slot,2,False,f.now+1)
        f.restart()
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now+301))
        cloud_mail.configure(f.path,slot,3,True,f.now+302)
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now+303)[3],claim[3])
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now+304,address="member@example.invalid")
            messages=org_chat.history(db,f.now+305,"dm:engineering")["items"]
            self.assertEqual(len(messages),4)
            self.assertIn("member@example.invalid",messages[-1]["body"])
            self.assertEqual(messages[-1]["reply_to"],question)

    def test_outstanding_text_receipt_survives_the_voice_update(self):
        f=self.f
        question=f.ask("engineering","Please confirm setup.")
        with store.database(f.path,write=True) as db:
            db.execute("""CREATE TABLE org_inbox_receipts(member_id TEXT,requester TEXT,question INTEGER,
                       waiting INTEGER DEFAULT 0,PRIMARY KEY(member_id,requester))""")
            db.execute("INSERT INTO org_inbox_receipts VALUES('auxpow','engineering',?,1)",(question,))
        f.restart()
        with store.database(f.path,write=True) as db:
            for _ in range(2):
                org_mailbox.receipt(db,"auxpow",f.now,address="member@example.invalid")
            history=org_chat.history(db,f.now,"dm:engineering")["items"]
            self.assertEqual(len(history),2)
            self.assertEqual(history[-1]["reply_to"],question)
            self.assertIn("member@example.invalid",history[-1]["body"])

    def test_delegated_private_request_keeps_the_original_question_after_restart(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        q=f.ask("coordinator","Have Engineering arrange an address and report back.")
        with store.database(f.path,write=True) as db:
            context={"owner_followups":[{"id":q,"answer":q+2},{"id":q,"answer":q+3}]}
            org_mailbox.request(db,"coordinator",f.now,context,{"inbox_for":"auxpow"})
        f.restart()
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now+1,address="member@example.invalid")
            answer=org_chat.history(db,f.now+1,"dm:coordinator")["items"][-1]
            self.assertEqual(answer["reply_to"],q)
            self.assertIn("member@example.invalid",answer["body"])

    def test_replacement_cannot_inherit_a_pending_address_request(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        q=f.ask("engineering","Set up an address for Bina.")
        f.tick(inbox_for="auxpow",email_plan="defer")
        with store.database(f.path,write=True) as db:
            store.retire(db,f.now+1,store.member(db,"auxpow"),"Seat changed.",True,owner=True)
            answer=org_chat.history(db,f.now+1,"dm:engineering")["items"][-1]
            self.assertEqual(answer["reply_to"],q)
            self.assertIn("left the team",answer["body"])
            self.assertFalse(db.execute("SELECT 1 FROM org_inbox_receipts").fetchall())
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now+2))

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
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now)[:2],("spanish-examples",slot))
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now))

    def test_self_request_is_delivered_once_even_after_a_temporary_hold(self):
        f=self.f
        slot="agentmail:auxpow"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        question=f.ask("auxpow","Make yourself an inbox and tell me the address.")
        self.assertTrue(f.tick(inbox_for="self",email_plan="agentmail",report="Already verified."))
        self.assertEqual(f.sent[-1]["you"]["email"]["connected_providers"],["agentmail"])
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now)[:2],("auxpow",slot))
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
                                  ("auxpow",{"voice_followup":{"source":"Studio call"}}),
                                  ("coordinator",{"voice_followup":{"source":"Meet"}}),
                                  ("community",{"group_request":{"owner":True}})):
                org_mailbox.request(db,actor,f.now,context,{"inbox_for":"self"})
                org_mailbox.receipt(db,actor,f.now,address=actor+"@example.invalid")
                items=org_chat.history(db,f.now,"dm:"+actor)["items"]
                self.assertEqual(len(items),int(actor in ("engineering","auxpow")))

    def test_existing_address_is_only_returned_in_a_private_conversation(self):
        f=self.f
        address="member@example.invalid"
        f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                 VALUES('auxpow','email','agentmail','one',?,'agentmail',?)""",address,f.now)
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        with store.database(f.path,write=True) as db:
            for context in ({"voice_request":{"source":"Meet"}},{"voice_followup":{"source":"Meet"}},
                            {"group_request":{"owner":True}},{}):
                self.assertNotIn(address,org_mailbox.request(db,"engineering",f.now,context,{"inbox_for":"auxpow"}))
            for context in ({"voice_request":{"source":"Studio call"}},{"voice_followup":{"source":"Studio call"}},
                            {"owner_followups":[{"id":1}]}):
                self.assertIn(address,org_mailbox.request(db,"engineering",f.now,context,{"inbox_for":"auxpow"}))
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now))

    def test_expired_creation_reconciles_before_a_same_second_new_request(self):
        f=self.f
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        def ask(actor):
            with store.database(f.path,write=True) as db:
                org_mailbox.request(db,"coordinator",f.now,{},dict(inbox_for=actor))
        ask("protocol")
        claim=cloud_mail._reserve(f.swarm,f.now)
        ask("auxpow")
        f.restart()
        self.assertIsNone(cloud_mail._reserve(f.swarm,f.now+179))
        recovered=cloud_mail._reserve(f.swarm,f.now+180)
        self.assertEqual(recovered[:5],claim[:5])
        self.assertNotEqual(recovered[5],claim[5])

    def test_reconnect_renews_only_the_discontinuous_cursor(self):
        f=self.f
        with store.database(f.path) as db:
            rows=[dict(member_id=key,name=store.member(db,key)["name"],account_id=key,
                       address=key+"@botsinbox.com") for key in ("engineering","auxpow")]
        def grant(revision,links):
            cloud_mail.configure(f.path,"botsinbox",revision,bool(links),f.now+revision*10,links=links)
        def cursors():
            return dict(f.rows("SELECT member_id,cursor FROM org_accounts"))
        grant(1,rows)
        grant(2,rows[:1])
        f.restart()
        grant(3,rows)
        self.assertEqual(cursors(),{"engineering":f.now+11,"auxpow":f.now+31})
        grant(4,None)
        f.restart()
        grant(5,rows)
        self.assertEqual(cursors(),dict.fromkeys(("engineering","auxpow"),f.now+51))
        self.assertEqual(f.usage()["calls"],0)

    def test_no_setup_offer_for_an_unrelated_manager_or_consumed_grant(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        with store.database(f.path,write=True) as db:
            for key in ("marketing","engineering","coordinator","auxpow"):
                spec={"properties":{}}
                org_mailbox.offer(db,store.member(db,key),{},spec)
                self.assertEqual("inbox_for" in spec["properties"],key!="marketing")
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                       VALUES('auxpow','email','agentmail:auxpow','item','test@example.invalid','agentmail:auxpow')""")
            self.assertFalse(org_inboxes.provisioning(db))
        cloud_mail.configure(f.path,"botsinbox",1,True,f.now)
        cloud_mail.configure(f.path,"botsinbox",2,False,f.now+1)
        with store.database(f.path) as db:
            self.assertEqual(org_inboxes.coverage(db)["email"]["choosing"],0)
            self.assertEqual(org_directory.email(db,"rpc")["setup"],"unassigned")

    def test_revocation_replaces_transient_notice_without_losing_original_question(self):
        f=self.f
        slot="botsinbox:auxpow"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        question=f.ask("engineering","Set up an inbox for Bina.")
        self.assertTrue(f.tick(inbox_for="auxpow"))
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now,problem="Checking",waiting=True)
        cloud_mail.configure(f.path,slot,2,False,f.now+1)
        cloud_mail.configure(f.path,slot,3,False,f.now+2)
        f.restart()
        with store.database(f.path) as db:
            items=org_chat.history(db,f.now+3,"dm:engineering")["items"]
            self.assertIn("no longer permits",items[-1]["body"])
            self.assertEqual(items[-1]["reply_to"],question)
            self.assertEqual(len(items),4)
            self.assertEqual(org_inboxes.summary(db,"How many inboxes are linked?")["team_inboxes"]["need_attention"],1)

    def test_routed_inbox_observes_a_verified_result_without_resubmission(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        source=f.ask("coordinator","Have Mika get Bina an inbox and confirm her address.")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","Get Bina an inbox and let me know.")]))
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",messages=[scripted.mail("coordinator","Pending.")]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Checking with Mika."))
        self.assertEqual(f.sent[-1]["owner_followups"][0]["id"],source)
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now,address="verified@example.invalid")
            items=org_chat.history(db,f.now,"dm:coordinator")["items"]
            self.assertEqual(items[-1]["reply_to"],source)
            self.assertIn("verified@example.invalid",items[-1]["body"])
            self.assertFalse(db.execute("SELECT 1 FROM org_inbox_receipts").fetchone())
        self.assertEqual(f.usage()["calls"],3)

    def _ask_manager(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        q=f.ask("coordinator","Ask Mika for Bina’s inbox.")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","Arrange an inbox for Bina.")]))
        return q,f.one("SELECT id FROM org_events WHERE kind='handoff'")[0]

    def test_delegate_receipt_ignores_a_different_dm_and_survives_a_pause_before_return(self):
        f=self.f
        q,handoff=self._ask_manager()
        other=f.ask("engineering","Who covers protocol?")
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",inbox_question=handoff,
                               other_answer="Flint Ochoa covers protocol.",
                               messages=[scripted.mail("coordinator","Waiting for verification.")]))
        self.assertEqual(tuple(f.one("SELECT requester,question,handoff FROM org_inbox_receipts")),
                         ("coordinator",q,handoff))
        with store.database(f.path,write=True) as db:
            reply=org_chat.history(db,f.now,"dm:engineering")["items"][-1]
            self.assertEqual((reply["answers"],reply["body"]),([other],"Flint Ochoa covers protocol."))
            org_mailbox.receipt(db,"auxpow",f.now,problem="Checking again later.",waiting=True)
        cloud_mail.configure(f.path,"agentmail:auxpow",2,False,f.now+1)
        f.restart()
        self.assertTrue(f.tick(after=5,report="No request submitted."))
        with store.database(f.path) as db:
            self.assertIn("on hold",org_chat.history(db,f.now,"dm:coordinator")["items"][-1]["body"])
        cloud_mail.configure(f.path,"agentmail:auxpow",3,True,f.now+1)
        f.restart()
        self._assert_private_receipt(q)

    def _assert_private_receipt(self,q):
        f=self.f
        with store.database(f.path,write=True) as db:
            for _ in range(2):
                org_mailbox.receipt(db,"auxpow",f.now+2,address="verified@example.invalid")
            history=org_chat.history(db,f.now+3,"dm:coordinator")["items"]
            self.assertEqual(sum("verified@example.invalid" in m["body"] for m in history),1)
            self.assertEqual(history[-1]["reply_to"],q)
            self.assertNotIn("verified@example.invalid",str(org_chat.history(db,f.now+3,"dm:engineering")))

    def test_nested_with_restarts_keeps_one_delivery_on_the_root_question(self):
        f=self.f
        q,handoff=self._ask_manager()
        self.assertTrue(f.tick(after=5,messages=[scripted.mail("protocol","Set up the requested inbox.")]))
        f.restart()
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",messages=[scripted.mail("engineering","Requested.")]))
        self.assertEqual(tuple(f.one("SELECT requester,question FROM org_inbox_receipts")),("coordinator",q))
        f.restart()
        self.assertTrue(f.tick(after=5,messages=[dict(scripted.mail("coordinator","Pending."),answering=[handoff])]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Still pending."))
        self._assert_private_receipt(q)

    def test_unrelated_setup_does_not_replace_a_check_or_a_private_answer(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:engineering",1,True,f.now)
        f.ask("coordinator","Ask Mika which release Flint is checking.")
        self.assertTrue(f.tick(messages=[scripted.mail("engineering","Which release is he checking?")]))
        f.ask("engineering","Who covers protocol?")
        self.assertTrue(f.tick(after=5,email_plan="agentmail",inbox_for="self",inbox_question=0,
                               messages=[scripted.mail("coordinator","Flint is checking release 7.3.")],
                               other_answer="Flint covers protocol."))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Flint is checking release 7.3."))
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"engineering",f.now+2,address="verified@example.invalid")
            for thread,answer in [("dm:engineering","Flint covers protocol."),("dm:coordinator","7.3")]:
                entries=org_chat.history(db,f.now+3,thread)["items"]
                self.assertIn(answer,entries[-1]["body"])
                self.assertNotIn("verified@example.invalid",str(entries))

    def test_one_of_two_checks_is_selected_without_using_their_wording(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        other=f.ask("coordinator","Please ask who covers protocol.")
        original=f.ask("coordinator","Please check setup too.")
        self.assertTrue(f.tick(messages=[dict(scripted.mail("engineering","First question"),for_owner=other),
                                        dict(scripted.mail("engineering","Second question"),for_owner=original)]))
        checks=[r[0] for r in f.rows("SELECT id FROM org_events WHERE kind='handoff' ORDER BY id")]
        both=dict(scripted.mail("coordinator","Flint covers protocol. Pending."),answering=checks)
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",inbox_question=checks[1],messages=[both]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Flint covers protocol."))
        self.assertEqual(len(f.sent[-1]["owner_followups"]),2)
        with store.database(f.path) as db:
            self.assertIn("Flint covers protocol.",org_chat.history(db,f.now,"dm:coordinator")["items"][-1]["body"])
        self._assert_private_receipt(original)

    def test_retired_delegate_cannot_pass_the_address_to_a_replacement(self):
        f=self.f
        self._ask_manager()
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",messages=[scripted.mail("coordinator","Pending.")]))
        self.assertTrue(f.tick(after=5))
        with store.database(f.path,write=True) as db:
            replacement=store.retire(db,f.now+1,store.member(db,"engineering"),"New branch owner.",True,owner=True)
        f.restart()
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now+2,address="private@example.invalid")
            for actor in ("coordinator","engineering",replacement):
                self.assertNotIn("private@example.invalid",str(org_chat.history(db,f.now+3,"dm:"+actor)))

    def test_private_plan_only_intent_and_repeated_grant(self):
        f=self.f
        slot="botsinbox:auxpow"
        cloud_mail.configure(f.path,slot,1,True,f.now)
        f.ask("auxpow","Ask for help choosing an inbox.")
        self.assertTrue(f.tick(email_plan="manager"))
        cloud_mail.configure(f.path,slot,2,True,f.now+1)
        with store.database(f.path) as db:
            self.assertEqual(org_inboxes.followup(db,"protocol"),{"auxpow":"needs_manager"})
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now+2)
        q=f.ask("auxpow","Please make an inbox and tell me when it's verified.")
        self.assertTrue(f.tick(after=5,email_plan="agentmail"))
        self.assertEqual(tuple(f.one("SELECT member_id,requester,question FROM org_inbox_receipts")),("auxpow","auxpow",q))

    def test_current_count_replaces_inference_snapshot_and_scopes_duplicate_setup_notice(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:marketing",1,True,f.now)
        ask="Could you connect an inbox provider for Bina so she can receive invitations?"
        for _ in range(2):
            f.update("UPDATE org_minds SET next_at=? WHERE id='coordinator'",f.now)
            self.assertTrue(f.tick(after=5,signal="owner",report=ask))
            f.restart()
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE body=?",ask)[0],1)
        f.ask("coordinator","How many people have a linked inbox?")
        def finish():
            f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                        VALUES('auxpow','email','agentmail','item','test@example.invalid','agentmail')""")
        self.assertTrue(f.tick(after=5,report="I saw none.",during=finish))
        self.assertEqual(f.sent[-1]["team_inboxes"]["linked"],0)
        self.assertIn("1 linked inbox",f.one("SELECT body FROM org_events WHERE title='Account setup'")[0])

    def test_zero_is_independent_even_for_email_plan_alone_on_an_inbox_topic(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        f.ask("auxpow","Can you send email from Studio?")
        self.assertTrue(f.tick(email_plan="agentmail",inbox_question=0,report="I chose a provider.",
                               other_answer="I can read notifications."))
        f.restart()
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now+2,address="verified@example.invalid")
            self.assertEqual(org_chat.history(db,f.now+3,"dm:auxpow")["items"][-1]["body"],
                             "I can read notifications.")

    def test_email_plan_can_answer_an_explicit_request_without_keywords(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        q=f.ask("auxpow","Please make one and send it here.")
        self.assertTrue(f.tick(email_plan="agentmail",inbox_question=q))
        self.assertEqual(f.one("SELECT question FROM org_inbox_receipts")[0],q)

    def test_ordinary_email_plan_does_not_capture_an_owner_inventory_question(self):
        f=self.f
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        f.ask("auxpow","How many people have an inbox?")
        self.assertTrue(f.tick(email_plan="agentmail",report="The team has no linked inboxes."))
        self.assertFalse(f.rows("SELECT 1 FROM sqlite_master WHERE name='org_inbox_receipts'"))
        self.assertEqual(cloud_mail._reserve(f.swarm,f.now)[:2],("auxpow","agentmail:auxpow"))
