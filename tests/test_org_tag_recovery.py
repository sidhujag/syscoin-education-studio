"""Opening a pre-routing chat image must never replay arbitrary conversation history."""
from unittest import TestCase

from studio import org_chat, org_store
from tests import test_org_runtime as scripted


class TagRecovery(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        self.group=f.owner_action("create_group",title="Team roster verification",
                                  members=["coordinator","developers","engineering","marketing","community"])["group_id"]

    def legacy(self, body, sender="owner", *, age=0, reply=None):
        # The old worker moved the seen cursor upon delivery, even without responding.
        with org_store.database(self.f.path,write=True) as db:
            event=org_store.event(db,self.f.now-age,sender,"group","Team roster verification",body,reply_to=reply)
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",(event,f"group:{self.group}"))
            db.execute("UPDATE org_chat_members SET seen=? WHERE group_id=?",(event,self.group))
            return event

    def test_one_public_reply_to_the_actual_tag_after_restart(self):
        f=self.f
        opening=self.legacy("Please check your current team roster for Dario Moss","coordinator")
        anyone=self.legacy("anyone?")
        tag=self.legacy("@suki")
        f.restart()
        self.assertTrue(f.tick(group_reply="He is not on my team."))
        self.assertEqual(f.sent[0]["you"]["id"],"developers")
        self.assertEqual(f.sent[0]["group_request"]["posts"],[tag])
        self.assertEqual({p["id"] for p in f.sent[0]["group_chats"][0]["earlier"]},{opening,anyone})
        f.restart()
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],1)
        with org_store.database(f.path) as db:
            items=org_chat.history(db,f.now,f"group:{self.group}")["items"]
            self.assertEqual(len(items),4)
            self.assertEqual(items[-1]["body"],"He is not on my team.")
            self.assertEqual(items[-1]["answers"],[tag])
            self.assertEqual(org_chat.inbox(db,f.now)["latest"][0]["id"],items[-1]["id"])

    def test_no_replay_after_even_an_unquoted_response(self):
        self.legacy("@suki")
        self.legacy("Already checked.","developers")
        self.assertFalse(self.f.tick())

    def test_old_ambiguous_or_untagged_messages_cannot_generate_work(self):
        f=self.f
        for n,body in enumerate(("anyone?","@unknown","@owner","@suki @mika","@suki thank you!","@suki")):
            self.group=f.owner_action("create_group",title=f"Room {n}",members=["developers","engineering"])["group_id"]
            self.legacy(body,age=86401 if body=="@suki" else 0)
        self.assertFalse(f.tick())
        f.restart()
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],0)

    def test_a_rejoined_member_cannot_recover_an_old_tag(self):
        self.legacy("@suki")
        for revision,action in enumerate(("remove_group","add_group"),1):
            self.f.owner_action(action,group_id=self.group,revision=revision,members=["developers"])
        self.assertFalse(self.f.tick())

    def test_short_tag_is_not_reinterpreted_when_another_matching_member_leaves(self):
        f=self.f
        f.update("UPDATE org_members SET name='Suki Lin' WHERE id='marketing'")
        self.legacy("@Suki")
        f.owner_action("remove_group",group_id=self.group,revision=1,members=["marketing"])
        # A real previous release retained the revision but no membership history.
        f.update("DROP TABLE IF EXISTS org_chat_changes")
        f.restart()
        self.assertFalse(f.tick())
        self.assertEqual(f.usage()["calls"],0)

    def test_inactive_seat_also_disqualifies_legacy_tag(self):
        self.f.update("UPDATE org_members SET name='Suki Jones' WHERE id='marketing'")
        self.legacy("@suki")
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='marketing'",self.f.now)
        self.assertFalse(self.f.tick())

    def test_unambiguous_full_name_survives_another_seat_leaving(self):
        self.f.update("UPDATE org_members SET name='Suki Lee' WHERE id='marketing'")
        self.legacy("@Suki Verne")
        self.f.owner_action("remove_group",group_id=self.group,revision=1,members=["marketing"])
        self.assertTrue(self.f.tick(group_reply="Got it."))
        self.assertEqual(self.f.sent[0]["you"]["id"],"developers")

    def test_stop_and_reserved_calls_still_win(self):
        f=self.f
        self.legacy("@suki")
        f.owner_action("stop")
        self.assertFalse(f.tick())
        f.owner_action("start",budget=1,reserve=1)
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],0)
        f.owner_action("stop")
        f.owner_action("start",budget=2,reserve=0)
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[0]["you"]["id"],"developers")

    def test_new_routed_message_is_never_assigned_twice(self):
        f=self.f
        event=f.owner_action("group_message",group_id=self.group,revision=1,body="@suki")["event_id"]
        f.restart()
        self.assertTrue(f.tick())
        self.assertEqual(f.sent[0]["group_request"]["posts"],[event])
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_routes")[0],1)
        self.assertFalse(f.tick(after=5))
