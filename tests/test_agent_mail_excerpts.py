"""Private mail reminders identify the original without archiving its body."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory,agent_recall as recall,client_agentmail
from studio.agent import Agent
from tests import test_agent_mail_one_brain as mail
from tests.borrowed_fixture import setup_fixture


def correspondence(test):
    class Inbox(mail.MailOneBrain):
        def provider(self,host,key,path,**kwargs):
            self.native["subject"]="Juniper 海外出張"
            if path.endswith("/messages/sent-1"):
                self.assertEqual((host,key),(client_agentmail.HOST,mail.KEY))
                kwargs["before_read"]()
                sent,=self.sent
                return dict(inbox_id=mail.INBOX,message_id="sent-1",thread_id=self.native["thread_id"],
                            timestamp=mail.NOW,labels=["sent"],to=sent["to"],subject=self.native["subject"],
                            text=sent["text"],**{"from":mail.INBOX})
            return super().provider(host,key,path,**kwargs)

    box=setup_fixture(test,Inbox())
    box.consider(reply=True)
    test.assertEqual(box.agent.mailbox.dispatch_reply(),"accepted")
    return box


def reminders(db,query):
    for card in agent_memory.conversation(db,dict(message=query),mail.NOW).cards:
        view=card["view"]
        if view["source_kind"]=="personal_mail":
            yield view["source_id"],view,view["thought"]
        for row in view.get("sources",()):
            if row["source"]=="personal_mail":
                yield row["id"],row,row["text"]


class MailExcerpts(TestCase):
    def test_contact_lookup_and_reminders_keep_the_exact_mail_links_until_withdrawal(self):
        self.enterContext(patch.object(mail,"BODY","更新を確認します。"*40))
        self.enterContext(patch.object(mail,"REPLY","変更を確認しました。"*36))
        self.check_mail_links()

    def test_short_messages_also_stay_with_the_provider(self):
        self.check_mail_links()

    def check_mail_links(self):
        box=correspondence(self)
        request=client_agentmail._request
        request.reset_mock()
        agent=Agent(box.agent.path)
        self.assertEqual(agent.mailbox.dispatch_reply(),"idle")
        expected=dict(incoming=mail.BODY,outgoing=mail.REPLY)
        linked=set()
        with agent.store() as db:
            for term in ("Juniper","海外出張",mail.CONTACT,"maintainer"):
                selector=dict(query=term,cursor="",open=[])
                page,pin=recall.capture_page(db,agent,selector)
                self.assertEqual(page,recall.restore_page(db,agent,selector,pin))
                self.assertEqual(page,agent.history(term)["personal"])
                rows={r["id"]:r for r in page["items"] if r["source"]=="personal_mail"}
                self.assertCountEqual([r["direction"] for r in rows.values()],expected.keys())
                shown=list(reminders(db,term))
                self.assertCountEqual([key for key,_,_ in shown],rows.keys())
                for key,view,text in shown:
                    row=rows[key]
                    if "id" in view:
                        linked.add(key)
                    self.assertEqual(text,box.native["subject"])
                    self.assertEqual(text,row["text"])
                    if row["direction"]=="incoming":
                        self.assertEqual(row["claimed_sender"],mail.CONTACT)
                        self.assertEqual(view["who"],"claimed sender: "+mail.CONTACT)
                    else:
                        self.assertEqual(row["recipient"],mail.CONTACT)
                        self.assertEqual(view["recipient"],mail.CONTACT)
            exact=recall.model_page(db,agent,dict(query="",cursor="",open=list(rows)))
            self.assertTrue(linked)
            self.assertCountEqual([r["id"] for r in exact["items"]],rows.keys())
            for item in exact["items"]:
                self.assertEqual((item["title"],item["text"]),(box.native["subject"],""))
                peer="claimed_sender" if item["direction"]=="incoming" else "recipient"
                self.assertEqual(item[peer],mail.CONTACT)
            self.assertFalse(list(reminders(db,"maintainers")))
        self.assertFalse(agent.history("maintainers")["personal"]["items"])
        for key in rows:
            with self.assertRaises(ValueError):
                agent.mailbox.open(key,purpose="Unrelated purpose")
        request.assert_not_called()

        for key,row in rows.items():
            message=agent.mailbox.open(key,purpose=mail.PURPOSE,offset=0)
            direction=row["direction"]
            self.assertEqual((message["id"],message["direction"],message["text"]),(key,direction,expected[direction]))
            original=box.native if direction=="incoming" else box.sent[0]
            with patch.dict(original,text="Changed at provider"),self.assertRaises(client_agentmail.MailError):
                agent.mailbox.open(key,purpose=mail.PURPOSE)
        with agent.store() as db:
            payloads=[json.loads(r[0]) for r in db.execute("SELECT payload FROM personal_mail_observations")]
            self.assertEqual(len(payloads),2)
            for payload in payloads:
                self.assertFalse(payload["text"])
                self.assertNotIn("preview",payload)

        agent.mailbox.stop()
        request.reset_mock()
        reopened=Agent(agent.path)
        with reopened.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db,reopened,selector,pin)
            self.assertFalse(list(reminders(db,"maintainer")))
        for key in rows:
            with self.assertRaises(ValueError):
                reopened.mailbox.open(key,purpose=mail.PURPOSE)
        request.assert_not_called()
        self.assertEqual(len(box.sent),1)

    def test_long_chat_reminder_keeps_a_bounded_matching_passage(self):
        item=dict(source="studio_chat",body=dict(text="確認作業。"*96+" Québec "+"承認予定。"*96))
        line=recall.observation_text(item)
        excerpt=recall.observation_excerpt(item,line,recall._terms("Quebec"))
        self.assertIn("Québec",excerpt)
        self.assertIn(excerpt,line)
        self.assertLessEqual(len(excerpt.encode()),1000)
