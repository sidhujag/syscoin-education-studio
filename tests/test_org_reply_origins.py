"""Follow up on an existing private check without inventing a request or an urgent turn."""
from unittest import TestCase

from studio import org_chat, org_replies, org_store
from tests import test_org_runtime as scripted


class ReplyOrigins(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)

    def tick(self, actor, **reply):
        f=self.f
        f.restart()
        self.assertTrue(f.tick(after=5,**reply))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        return f.sent[-1]

    def history(self, thread):
        with org_store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now,thread)["items"]

    def check(self):
        f=self.f
        first=f.ask("coordinator","Please verify the reporting line.")
        self.tick("coordinator",messages=[scripted.mail("engineering","Who manages Dario Moss?")])
        return first,self.history("pair:coordinator:engineering")[-1]["id"]

    def answer_with_note(self,needs_reply):
        source=self.f.ask("coordinator","Check the build with Mika.")
        self.tick("coordinator",messages=[dict(action="create_group",title="Build",teams=[],
            members=["engineering","marketing"],body="@Mika Confirm the build.")],revisit_minutes=10080)
        note=scripted.mail("engineering-team","Please confirm." if needs_reply else "Design reserved the room.")
        self.tick("engineering",group_reply="The build is Juniper.",revisit_minutes=10080,
                  messages=[dict(note,needs_reply=needs_reply)])
        return source

    def test_fresh_group_checks_can_return_the_same_build(self):
        f=self.f
        room=f.owner_action("create_group",title="Build",members=["coordinator","marketing"])["group_id"]
        for prompt in ("Check the build with Mika.", "Check with Mika again."):
            source=f.owner_action("group_message",group_id=room,revision=1,body="@Aster "+prompt)["event_id"]
            self.tick("coordinator",group_reply="Checking.",messages=[
                dict(scripted.mail("engineering","Which build are we testing?"),needs_reply=True)])
            check=f.one("SELECT event FROM org_chat_routes WHERE question=? AND member='engineering'",source)[0]
            self.tick("engineering",messages=[scripted.mail("coordinator","Build 735.")])
            self.assertIsNotNone(f.one("SELECT answer FROM org_chat_routes WHERE event=?",check)[0])
            packet=self.tick("coordinator",group_reply="Build 735.")
            self.assertEqual(packet["group_request"]["posts"],[source])
            self.assertIn("Build 735.",packet["team_result"]["result"])
            self.assertEqual(self.history(f"group:{room}")[-1]["answers"],[source])

    def test_one_check_cannot_be_answered_twice_with_changed_wording(self):
        question,check=self.check()
        self.tick("engineering",messages=[scripted.mail("coordinator","I manage Dario."),
                                          scripted.mail("coordinator","He reports to Engineering.")])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE reply_to=? AND kind='handoff'",check)[0],1)
        packet=self.tick("coordinator",report="Mika manages Dario.")
        self.assertEqual(packet["owner_followups"][0]["id"],question)

    def test_independent_private_note_does_not_hold_up_group_answer(self):
        question=self.answer_with_note(False)
        packet=self.tick("coordinator",report="The build is Juniper.")
        self.assertEqual(packet["owner_followups"][0]["id"],question)
        self.assertEqual(packet["owner_followups"][0]["result"],"The build is Juniper.")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE kind='handoff'")[0],1)

    def test_unanswered_child_bounds_next_wake_even_after_an_interruption_and_restart(self):
        f=self.f
        question=self.answer_with_note(True)
        deadline=f.now+1800
        self.assertEqual(f.one("SELECT next_at FROM org_minds WHERE id='coordinator'")[0],deadline)
        f.ask("coordinator","What is your role?")
        self.assertNotIn("owner_followups",self.tick("coordinator",report="Coordinator.",revisit_minutes=10080))
        self.tick("engineering-team",report="Not ready yet.",revisit_minutes=10080)
        f.restart()
        f.now=deadline-1
        self.assertFalse(f.tick())
        self.assertTrue(f.tick(after=1,report="The build is Juniper."))
        self.assertEqual(f.sent[-1]["owner_followups"][0]["id"],question)
        self.assertFalse(f.tick(after=5))

    def test_reply_is_not_a_new_check_on_a_different_owner_dm(self):
        f=self.f
        first,_=self.check()
        other=f.ask("engineering","What is your role?")
        self.tick("engineering",report="Engineering manager.",
                  messages=[scripted.mail("coordinator","I manage Dario.")])
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_routes")[0],1)
        # A new question to the same person can arrive with their answer.
        second=f.ask("coordinator","Check his title as well.")
        self.tick("coordinator",messages=[scripted.mail("engineering","What is Dario's title?")])
        reply=self.tick("coordinator",report="Mika confirmed.")
        self.assertEqual([r["id"] for r in reply["owner_followups"]],[first])
        self.tick("engineering",messages=[scripted.mail("coordinator","Team lead.")])
        reply=self.tick("coordinator",report="Team lead.")
        self.assertEqual([r["id"] for r in reply["owner_followups"]],[second])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_chat_routes")[0],2)
        self.assertEqual([r["answers"] for r in self.history("dm:engineering")],[[],[other]])
        self.assertFalse(f.tick(after=5))

    def test_unanswered_check_gets_one_ordinary_delivery_after_owner_question(self):
        f=self.f
        first,check=self.check()
        f.ask("engineering","What is your role?")
        self.tick("engineering",report="Engineering manager.")
        f.restart()
        with org_store.database(f.path) as db:
            self.assertFalse(org_replies.due(db,owner_only=True,now=f.now))
        later=self.tick("engineering",messages=[scripted.mail("coordinator","I manage Dario.")])
        self.assertEqual([m["id"] for m in later["messages"]],[check])
        reply=self.tick("coordinator",report="Mika confirmed.")
        self.assertEqual(reply["owner_followups"][0]["id"],first)
        self.assertEqual(self.history("dm:coordinator")[-1]["answers"],[first])
        self.assertEqual(f.usage()["calls"],4)
        self.assertFalse(f.tick(after=5))

    def test_second_interruption_does_not_keep_waking_the_member(self):
        f=self.f
        _,check=self.check()
        for question in ("What is your role?","Which team?"):
            f.ask("engineering",question)
            ctx=self.tick("engineering",report="Engineering.")
            self.assertIn(check,[m["id"] for m in ctx["messages"]])
        f.restart()
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_routes WHERE answer IS NULL")[0],1)
        self.assertEqual(f.usage()["calls"],3)

    def test_explicit_answer_wins_over_a_single_owner_question(self):
        f=self.f
        _,check=self.check()
        self.tick("engineering",revisit_minutes=60)
        f.ask("engineering","What is your role?")
        self.tick("engineering",report="Engineering manager.",
                  messages=[dict(scripted.mail("coordinator","I manage Dario."),answering=[check])])
        self.tick("coordinator",report="Mika confirmed.")
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_routes")[0],1)
        self.assertFalse(f.tick(after=5))

    def test_nested_member_request_has_no_owner_priority_when_paced(self):
        f=self.f
        f.update("UPDATE org_control SET budget=36")
        for i in range(4):
            f.ask("marketing","Independent question "+str(i))
            self.tick("marketing")
        f.update("UPDATE org_minds SET next_at=? WHERE id='coordinator'",f.now)
        self.tick("coordinator",messages=[dict(action="create_group",title="Leads",members=["engineering"],
                  teams=[],body="@Mika, can you check?")])
        self.tick("engineering",group_reply="Checking.",messages=[dict(action="create_group",
                  title="Verification",members=["protocol"],teams=[],body="@Flint, what did you find?")])
        f.restart()
        with org_store.database(f.path) as db:
            self.assertIn("protocol",org_replies.due(db,now=f.now))
            self.assertNotIn("protocol",org_replies.due(db,owner_only=True,now=f.now))
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],6)
        f.now+=3600
        ctx=self.tick("protocol",group_reply="Confirmed.")
        self.assertFalse(ctx["group_request"]["owner"])
        returned=self.tick("engineering",group_reply="Flint confirmed.")
        self.assertEqual(returned["team_result"]["result"],"Confirmed.")
