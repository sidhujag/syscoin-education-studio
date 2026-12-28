"""Independent signed replies retain exact question identity across reopen."""
from unittest import TestCase

from studio import org_chat, org_replies, org_store, organization, sdk
from tests import test_sdk
from tests.borrowed_fixture import borrow_fixture


class ReplyOrigins(TestCase):
    def setUp(self):
        self.fixture=f=borrow_fixture(self,test_sdk.Independent())
        self.client=f.connect()
        self.team,self.lead=f.team,f.coordinator
        self.member=self.client.status()["member"]

    def action(self, action, **fields):
        self.team.now+=1
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        return organization.act(self.team.service.swarm,
            dict(action=action,version=version,request_id=sdk.request_id(),**fields),now=self.team.now)

    def history(self, thread):
        with self.team.db() as db:
            return org_chat.history(db,self.team.now,thread)["items"]

    def test_same_group_answer_is_valid_for_a_fresh_exact_question(self):
        room=self.action("create_group",title="Build",members=["coordinator",self.member])["group_id"]
        for text in ("Which build are we testing?","Can you check the build again?"):
            event=self.action("group_message",group_id=room,revision=1,
                              body="@"+"Ria"+" "+text)["event_id"]
            message=next(m for m in self.client.inbox()["result"]["messages"] if m["id"]==event)
            answer=self.client.reply(event,"Build 735.",source=message["source"])["result"]
            self.assertEqual(self.history(f"group:{room}")[-1]["answers"],[event])
            self.client=sdk.Client(self.fixture.path,self.team.exchange)
            self.assertEqual(self.client.reply(event,"Build 735.",source=message["source"])["result"],answer)
            with self.assertRaises(ValueError):
                self.client.reply(event,"Different build.",source=message["source"])
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_peer_check_and_unrelated_owner_question_are_separate(self):
        question=self.lead.post(self.member,"Which build are we testing?",operation="check-1",
                                needs_reply=True)["result"]["event"]
        owner=self.action("message",member_id=self.member,body="What is your role?")["event_id"]
        messages={m["id"]:m for m in self.client.inbox()["result"]["messages"]}
        answer=self.client.reply(question,"Build 735.",source=messages[question]["source"])["result"]
        self.client=sdk.Client(self.fixture.path,self.team.exchange)
        self.assertEqual(self.client.reply(question,"Build 735.",source=messages[question]["source"])["result"],answer)
        with self.assertRaises(ValueError):
            self.client.reply(question,"Different build.",source=messages[question]["source"])
        self.assertEqual([m["id"] for m in self.client.inbox()["result"]["messages"]],[owner])
        self.client.reply(owner,"Release reviewer.",source=messages[owner]["source"])
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_routes WHERE event=%s AND answer IS NOT NULL",(question,)).fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
