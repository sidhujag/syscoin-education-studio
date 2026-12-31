"""Raw chat, explicit corrections, immutable audience and signed receipt fences."""
from unittest import TestCase
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as context
from studio import org_agent_history, org_chat, org_store as store, agent_arrival
from studio import agent_arrival_mail as mail


class Corrections(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,context.Context())
        self.p,self.b=self.f.p,self.f.b

    def owner(self,text,**kw):
        return self.f.owner("message",member_id=self.b,body=text,**kw)["event_id"]

    def page(self,actor=None):
        with self.p.db() as db:
            return {i["id"]:i for i in org_agent_history.page(db,self.p.now,actor or self.b,"",limit=20)["items"]}

    def test_current_edit_history_reads_required_sources_directly(self):
        from studio import org_chat_sources
        from tests.native_pg_metrics import trace_statements
        first=self.owner("Tuesday.")
        revised=self.owner("Wednesday.",supersedes=first)
        with self.p.db() as db, trace_statements() as reads:
            self.assertEqual(org_chat_sources.amendment(db,revised)[0],first)
            self.assertEqual(org_chat_sources.replaced(db,[first,revised]),{first})
            self.assertEqual(org_chat_sources.pending_revision(db,"dm:"+self.b,0,first,None),revised)
            self.assertTrue(db.execute("SELECT 1 FROM org_events e WHERE e.id=%s"+org_chat.replay_filter(),
                                       (revised,)).fetchone())
        self.assertFalse(any("pg_catalog.pg_class" in sql for sql in reads))

    def test_plain_text_and_quotes_do_not_revoke_other_messages(self):
        first=self.owner("Cypress budget is 80 SYS.")
        second=self.owner("Cypress budget is 92 SYS.",reply_to=first)
        page=self.page()
        self.assertIn(first,page)
        self.assertIn(second,page)
        self.assertNotIn("superseded_by",page[first])
        self.assertNotIn("supersedes",page[second])
        self.assertEqual(page[second]["reply_to"],first)
        self.assertEqual(self.page(self.f.d),{})

    def test_explicit_amendment_retains_raw_audit_and_blocks_old_delivery(self):
        first=self.owner("Cypress budget is 80 SYS.")
        source=self.f.request(self.f.bob,first)
        second=self.owner("New ceiling is 92 SYS.",supersedes=first,reply_to=first)
        row=self.page()
        self.assertEqual(row[first]["superseded_by"],second)
        self.assertEqual(row[second]["supersedes"],first)
        self.assertIn("80",row[first]["text"])
        self.assertRaises(ValueError,self.f.call,self.f.bob,"deliver",dict(source,body="Use 80."))
        active=self.f.request(self.f.bob,second)
        self.f.call(self.f.bob,"deliver",dict(active,body="Acknowledged."))
        self.assertRaises(ValueError,self.owner,"Other.",supersedes=first)
        self.f.restart()
        self.assertEqual(self.page()[first]["superseded_by"],second)
        with self.p.db() as db:
            audit={i["id"]:i for i in org_chat.history(db,self.p.now,"dm:"+self.b,owner=True)["items"]}
            self.assertEqual(audit[first]["superseded_by"],second)

    def test_cannot_amend_another_author_or_conversation(self):
        first=self.owner("Original statement.")
        other=self.f.owner("message",member_id=self.f.d,body="Other seat.")["event_id"]
        self.assertRaises(ValueError,self.owner,"Wrong thread.",supersedes=other)
        self.assertRaises(ValueError,mail.post,self.f.bob.agent,self.f.ada.sync()["actor"],"Wrong author.",
                          self.p.exchange,operation="wrong-author",supersedes=first)
        self.assertNotIn("superseded_by",self.page()[first])

    def test_signed_peer_amendment_uses_immutable_receipt_and_same_thread(self):
        sender=self.f.ada.agent
        first=mail.post(sender,self.b,"First version.",self.p.exchange,operation="first-version")["result"]["event"]
        second=mail.post(sender,self.b,"Second version.",self.p.exchange,operation="second-version",
                         supersedes=first)["result"]["event"]
        self.assertEqual(mail.post(sender,self.b,"Second version.",self.p.exchange,operation="second-version",
                                   supersedes=first)["result"]["event"],second)
        page=self.page()
        self.assertEqual(page[first]["superseded_by"],second)
        self.assertEqual(page[second]["supersedes"],first)
        self.assertRaises(ValueError,mail.post,sender,self.b,"Wrong revision.",self.p.exchange,
                          operation="third-version",supersedes=first)


    def test_correction_replays_after_original_cursor_without_rewriting_history(self):
        from studio import agent_messages
        first=self.owner("First statement.")
        initial=agent_messages.events(self.f.bob.agent,self.p.exchange,after=0)
        self.assertIn(first,[e["id"] for e in initial["events"]])
        agent_messages.acknowledge_events(self.f.bob.agent,initial["cursor"])
        second=self.owner("Second statement.",supersedes=first)
        later=agent_messages.events(self.f.bob.agent,self.p.exchange)
        self.assertEqual([e["id"] for e in later["events"]],[second])
        self.assertEqual(later["events"][0]["supersedes"],first)
        self.assertEqual(self.page()[first]["superseded_by"],second)

    def test_signed_task_link_retains_amended_audit_but_cannot_newly_link(self):
        thread="dm:"+self.b
        first=self.owner("Original build note.")
        card=self.f.bob.worklog(item=self.f.key)["card"]
        self.assertTrue(self.f.bob.link_message(card,thread=thread,event=first,operation="initial-link")["linked"])
        second=self.owner("Updated build note.",supersedes=first)
        links=self.f.bob.worklog(item=self.f.key)["links"]["items"]
        self.assertEqual(links[0]["superseded_by"],second)
        self.assertEqual(links[0]["body"],"Original build note.")
        page=self.f.call(self.f.bob,"resource",dict(action="conversations",thread="task:"+self.f.key))
        self.assertEqual(page["items"][0]["superseded_by"],second)
        card=self.f.bob.worklog(item=self.f.key)["card"]
        self.assertFalse(self.f.bob.link_message(card,thread=thread,event=first,operation="unlink",link=False)["linked"])
        card=self.f.bob.worklog(item=self.f.key)["card"]
        with self.assertRaises(ValueError):
            self.f.bob.link_message(card,thread=thread,event=first,operation="fresh-link")
        self.assertTrue(self.f.bob.link_message(card,thread=thread,event=second,operation="fresh-current-link")["linked"])

    def test_hidden_replacement_does_not_reveal_identifier_or_restore_old_authority(self):
        from studio import org_personal, agent_messages
        first=self.owner("Original statement.")
        second=self.owner("Private replacement statement.",supersedes=first)
        with self.p.db() as db:
            org_personal.isolate(db,second,{})
        row=self.page()[first]
        self.assertTrue(row["superseded"])
        self.assertNotIn("superseded_by",row)
        self.assertNotIn(second,self.page())
        visible=agent_messages.events(self.f.bob.agent,self.p.exchange,after=0)["events"]
        raw=next(e for e in visible if e["id"]==first)
        self.assertTrue(raw["superseded"])
        self.assertNotIn("superseded_by",raw)
        self.assertFalse(any(e["id"]==second for e in visible))

    def test_private_lookup_answer_cannot_amend_ordinary_conversation(self):
        first=self.owner("What is the build status?")
        prior=self.f.call(self.f.bob,"deliver",dict(self.f.request(self.f.bob,first),body="It passed."))["event"]
        second=self.owner("Review the task record.")
        _,request=self.f.read(self.f.bob,self.f.request(self.f.bob,second),dict(action="worklog"))
        with self.assertRaises(ValueError):
            self.f.call(self.f.bob,"deliver",dict(request,supersedes=prior))
        self.assertNotIn("superseded_by",self.page()[prior])
