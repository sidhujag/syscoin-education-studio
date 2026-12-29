"""A contact can identify long mail without appearing in the author's words."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory,agent_recall as recall
from studio.agent import Agent
from tests import test_agent_mail_one_brain as mail
from tests.borrowed_fixture import setup_fixture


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
        box=setup_fixture(self,mail.MailOneBrain())
        box.consider(reply=True)
        self.assertEqual(box.agent.mailbox.dispatch_reply(),"accepted")
        agent=Agent(box.agent.path)
        self.assertEqual(agent.mailbox.dispatch_reply(),"idle")
        expected=dict(incoming=mail.BODY,outgoing=mail.REPLY)
        with agent.store() as db:
            for term in ("Juniper",mail.CONTACT,"maintainer"):
                selector=dict(query=term,cursor="",open=[])
                page,pin=recall.capture_page(db,agent,selector)
                self.assertEqual(page,recall.restore_page(db,agent,selector,pin))
                rows={r["id"]:r for r in page["items"] if r["source"]=="personal_mail"}
                self.assertCountEqual([r["direction"] for r in rows.values()],expected.keys())
                shown=list(reminders(db,term))
                self.assertCountEqual([key for key,_,_ in shown],rows.keys())
                for key,view,text in shown:
                    row=rows[key]
                    self.assertTrue(view["excerpt"] and row["excerpt"])
                    self.assertEqual(text,row["text"])
                    self.assertLessEqual(len(text.encode()),1000)
                    self.assertNotIn(mail.CONTACT,text)
                    if row["direction"]=="incoming":
                        self.assertEqual(row["claimed_sender"],mail.CONTACT)
                        self.assertEqual(view["who"],"claimed sender: "+mail.CONTACT)
                    else:
                        self.assertEqual(row["recipient"],mail.CONTACT)
                        self.assertEqual(view["recipient"],mail.CONTACT)
            exact=recall.model_page(db,agent,dict(query="",cursor="",open=list(rows)))
            self.assertEqual({r["direction"]:r["text"] for r in exact["items"]},expected)
            self.assertFalse(list(reminders(db,"maintainers")))
        self.assertFalse(agent.history("maintainers")["personal"]["items"])
        agent.mailbox.stop()
        reopened=Agent(agent.path)
        with reopened.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db,reopened,selector,pin)
            self.assertFalse(list(reminders(db,"maintainer")))
        self.assertEqual(len(box.sent),1)
