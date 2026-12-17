"""Only active, visible group headings can support a further copy of a finding."""
from unittest import TestCase

from studio import org_chat, org_groups, org_spoken, org_store as store
from tests import test_org_quality as q, test_org_review_handoff as h, test_org_review_memory as memory
from tests.test_org_runtime import mail


TITLE="Result — "+memory.FACT
QUOTE="The heading says «"+memory.FACT+"»"
OPEN="Check the heading for the demo. No reply needed."
AGENDA="The release agenda has moved to Thursday."


def room(title=TITLE,body=OPEN,member=h.PEER):
    return dict(action="create_group",title=title,body=body,members=[member],teams=[])


class GroupSources(TestCase):
    setUp=h.Handoffs.setUp
    correct=h.Handoffs.correct

    def launch(self,*posts):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[*posts,mail(h.PEER,AGENDA)])
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",self.job)[0],"met")

    def history(self,thread="group:1"):
        with store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now+2,thread)

    def join(self):
        self.launch(room(member=q.AUTHOR))
        self.f.owner_action("add_group",group_id=1,revision=1,members=[h.PEER])

    def test_title_after_membership_change_survives_paging_but_not_correction(self):
        self.join()
        sent=self.t.turn(h.PEER,"Which result is in the heading?",report=QUOTE,memory=QUOTE,
                         messages=[mail(self.boss,QUOTE)])
        chat,=sent["group_chats"]
        self.assertEqual((chat["revision"],chat["title"],chat["earlier"],chat["posts"]),(2,TITLE,[],[]))
        self.assertNotIn(memory.FACT,str(sent["messages"]))
        self.assertTrue(self.t.active(QUOTE))
        self.correct()
        self.f.restart()
        self.assertFalse(self.t.active(QUOTE))
        self.assertNotIn(memory.FACT,str(self.history()))
        self.assertNotIn(memory.FACT,str(self.history("dm:"+h.PEER)))
        pair=self.history(org_chat.pair(self.boss,h.PEER))
        self.assertEqual(pair["items"][0]["body"],AGENDA)
        self.assertTrue(pair["items"][1]["held"])
        with store.database(self.f.path) as db:
            self.assertNotIn(memory.FACT,str(org_spoken.history(db,h.PEER,self.f.now)))
        for actor in (self.boss,h.PEER):
            self.assertNotIn(memory.FACT,str(self.t.turn(actor,"Check that agenda.")))
        self.assertEqual(self.f.one("SELECT title FROM org_chat_groups")[0],TITLE)

    def test_withdrawn_coalesced_subject_does_not_replace_or_hide_room_name(self):
        self.launch(room("Weekly updates","For reference only. Week one."),room())
        packet=self.t.turn(h.PEER,"What is the second subject?",messages=[mail(self.boss,QUOTE)])
        chat,=packet["group_chats"]
        self.assertEqual(chat["posts"][1]["subject"],TITLE)
        self.t.withdraw(self.source)
        self.assertTrue(self.history(org_chat.pair(self.boss,h.PEER))["items"][-1]["held"])
        page=self.history()
        self.assertEqual(page["group"]["title"],"Weekly updates")
        self.assertTrue(page["items"][1]["held"])
        self.assertNotIn(memory.FACT,str(page))
        for actor in (self.boss,h.PEER):
            packet=self.t.turn(actor,"Check my agenda.")
            self.assertNotIn(memory.FACT,str(packet))
            self.assertIn("Weekly updates",str(packet["group_chats"]))

    def test_coalesced_subject_inside_visible_quoted_post_is_a_source_too(self):
        self.launch(room("Weekly updates","For reference only. Week one."),room())
        post=self.t.turn(h.PEER)["group_chats"][0]["posts"][1]
        with store.database(self.f.path,write=True) as db:
            for i in range(4):
                org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body=f"Agenda {i}."),actor=self.boss)
        self.t.turn(h.PEER)
        with store.database(self.f.path,write=True) as db:
            org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body="A related update.",
                reply_to=post["id"]),actor=self.boss)
        packet=self.t.turn(h.PEER,"What subject was quoted?",messages=[mail(self.boss,QUOTE)])
        chat,=packet["group_chats"]
        self.assertNotIn(TITLE,str(chat["earlier"]))
        self.assertEqual(chat["posts"][0]["reply"]["subject"],TITLE)
        self.correct()
        self.assertTrue(self.history(org_chat.pair(self.boss,h.PEER))["items"][-1]["held"])
        self.assertNotIn(memory.FACT,str(self.t.turn(h.PEER,"Check the agenda.")))

    def test_later_independent_post_keeps_its_body_without_replaying_the_opening_title(self):
        self.launch(room())
        update="The agenda now includes a spelling check. No reply needed."
        self.t.turn(self.boss,"Post the independent agenda.",
                    messages=[dict(action="group_message",group_id=1,body=update)])
        self.correct()
        self.f.restart()
        packet=self.t.turn(self.boss,"Is the agenda still available?")
        post,=[m for m in packet["last_moves"] if m["body"]==update]
        self.assertEqual(post["title"],"group:1")
        self.assertNotIn(memory.FACT,str(packet))
        self.assertIn(update,str(self.history()))

    def test_independent_group_reply_mention_and_owner_history_keep_their_own_text(self):
        self.launch(room())
        self.f.owner_action("group_message",group_id=1,revision=1,body="@Bina Voss When is the review?")
        text="@owner "+AGENDA
        self.t.turn(h.PEER,group_reply=text)
        self.correct()
        page=self.history()
        self.assertTrue(page["items"][0]["held"])
        self.assertEqual(page["items"][-1]["body"],text)
        self.assertNotIn(memory.FACT,str(page))
        with store.database(self.f.path) as db:
            inbox=org_chat.inbox(db,self.f.now+2)
            self.assertEqual(inbox["latest"][0]["thread"],"group:1")
            for shown in (inbox,org_chat.index(db,self.f.now+2)):
                self.assertIn("Group #1",str(shown))
                self.assertNotIn(memory.FACT,str(shown))
        sent=self.t.turn(self.boss,"When is the agenda?")
        self.assertIn(text,str(sent["group_chats"]))
        self.assertNotIn(memory.FACT,str(sent))

    def test_body_and_heading_can_depend_on_different_tasks(self):
        other,source=self.t.result(h.PEER)
        self.launch(room(body=f"Check task #{other}. No reply needed."))
        self.t.withdraw(source)
        page=self.history()
        self.assertTrue(page["items"][0]["held"])
        self.assertEqual(page["group"]["title"],TITLE)
        with store.database(self.f.path) as db:
            self.assertFalse(org_groups.quiet(db,self.f.now+7200))
        self.correct()
        self.assertNotIn(memory.FACT,str(self.history()))

    def test_withdrawal_expires_a_group_vote_but_does_not_close_the_room(self):
        self.launch(room())
        packet=self.t.turn(h.PEER)
        self.assertTrue(packet["group_chats"][0]["status"]["can_agree"])
        self.correct()
        with store.database(self.f.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                org_groups.dispatch(db,self.f.now,store.member(db,h.PEER),
                    dict(action="conclude_group",group_id=1),packet)
        fresh=self.t.turn(h.PEER)["group_chats"][0]
        self.assertFalse(fresh.get("status",{}).get("can_agree"))
        self.t.turn(self.boss,messages=[dict(action="group_message",group_id=1,body=AGENDA)])
        current=self.t.turn(h.PEER)["group_chats"][0]
        self.assertTrue(current["status"]["can_agree"])
        self.assertIn(AGENDA,str(current["posts"]))
        self.assertNotIn(memory.FACT,str(current))

    def test_title_change_before_send_is_free_when_opening_is_out_of_view(self):
        self.join()
        self.f.ask(h.PEER,"Read the title.")
        count=len(self.f.sent)
        self.assertTrue(self.f.tick(after=5,task=memory.IDLE,before=lambda:self.t.withdraw(self.source)))
        self.assertEqual(len(self.f.sent),count)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        fresh=self.t.turn(h.PEER)
        self.assertIn(AGENDA,str(fresh["messages"]))
        self.assertNotIn(memory.FACT,str(fresh))

    def test_title_correction_in_flight_blocks_the_private_copy_only_while_visible(self):
        self.join()
        sent=self.t.turn(h.PEER,"Read the title.",messages=[mail(self.boss,QUOTE)],during=self.correct)
        chat,=sent["group_chats"]
        self.assertEqual((chat["title"],chat["posts"],chat["earlier"]),(TITLE,[],[]))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE member_id=? AND body=?",h.PEER,QUOTE))
        self.assertNotIn(memory.FACT,str(self.t.turn(h.PEER)))

    def test_coalesced_subject_rechecked_in_flight_and_hidden_in_earlier_history(self):
        self.launch(room("Agenda","No reply needed. Agenda attached."),room())
        packet=self.t.turn(h.PEER,"Check the second subject.",during=self.correct,
                           messages=[mail(self.boss,QUOTE)])
        self.assertIn(TITLE,str(packet["group_chats"]))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertNotIn(memory.FACT,str(self.t.turn(h.PEER)))
        seen=self.t.turn(h.PEER,"Check the agenda.")
        self.assertTrue(seen["group_chats"][0]["earlier"])
        self.assertNotIn(memory.FACT,str(seen))

    def test_an_unrelated_change_does_not_interrupt_but_amended_proof_revokes_the_title(self):
        _,other=self.t.result("engineering")
        self.join()
        packet=self.t.turn(h.PEER,"Which finding was in the title?",memory=QUOTE,
                           during=lambda:self.t.withdraw(other))
        self.assertIn(TITLE,str(packet["group_chats"]))
        self.assertTrue(self.t.active(QUOTE))
        self.f.update("""UPDATE org_quality SET checks='{"failed":1}' WHERE job=?""",self.job)
        self.assertNotIn(memory.FACT,str(self.history()))
        self.assertNotIn(memory.FACT,str(self.t.turn(h.PEER,"Show that heading again.")))
