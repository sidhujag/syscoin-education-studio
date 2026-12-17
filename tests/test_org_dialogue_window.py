"""Read-only history across private and room streams with interleaved event IDs."""
from unittest import TestCase

from studio import org_chat, org_dialogue, org_episodes, org_store as store
from tests import test_org_dialogue as fixtures


class DialogueWindow(TestCase):
    def setUp(self):
        self.d = fixtures.Dialogue()
        self.addCleanup(self.d.doCleanups)
        self.d.setUp()

    def test_filter_before_global_limit_and_revalidate_room_after_removal(self):
        d=self.d
        def room(title,*members):
            return org_chat.change(d.db,d.now,dict(action="create_group",title=title,members=list(members)))["group_id"]
        first=room("Captions","auxpow","marketing")
        second=room("Layouts","auxpow","engineering")
        other=room("Separate","marketing","engineering")
        expected=[]
        for i in range(19):
            expected.append(d.send("owner","auxpow",f"Check example {i}?",kind="message"))
            expected.append(d.post(first,f"Caption {i}.","marketing"))
            expected.append(d.send("auxpow","protocol",f"Color {i}."))
            expected.append(d.post(second,f"Layout {i}.","engineering"))
            d.post(other,f"Different audience {i}.")
        d.see("auxpow",first,expected[-3])
        d.see("auxpow",second,expected[-1])
        # Newer unread and excluded rows cannot displace eligible ones.
        for i in range(70):
            d.send("protocol","auxpow",f"Confidential. Example {i}.")
            d.send("engineering","auxpow",f"Unread message {i}.",notify=True)
        d.post(first,"Not delivered yet.","marketing")
        expected.append(d.post(second,"I know my own reply.","auxpow"))
        rows=d.rows("auxpow")
        self.assertEqual([r["id"] for r in rows],expected[::-1][:64])
        self.assertEqual(rows[0]["sender"],"you")
        org_chat.change(d.db,d.now,dict(action="remove_group",group_id=first,revision=1,members=["auxpow"]))
        self.assertFalse(org_dialogue.current(d.db,"auxpow",rows,d.now))
        self.assertTrue(org_dialogue.current(d.db,"auxpow",[r for r in rows if r.get("group_id")!=first],d.now))

    def test_quote_outside_window_with_unread_owner_and_unrelated_room(self):
        d=self.d
        key=d.send("owner","auxpow","The Juniper sign uses blue.",kind="message")
        room=d.group("auxpow","marketing")
        wrong=d.post(room,"Separate room.")
        d.see("auxpow",room,wrong)
        for i in range(80):
            d.send("protocol","auxpow",f"Review sample {i}.")
        d.send("owner","auxpow","Use yellow instead.",kind="message",reply_to=key,notify=True)
        d.send("owner","auxpow","Check this one too.",kind="message",reply_to=wrong,notify=True)
        self.assertEqual(d.rows("auxpow")[0]["text"],"Review sample 79.")
        newest,correction,*_=org_dialogue.rows(d.db,"auxpow",d.now,direct=True)
        self.assertNotIn("reply",newest)
        self.assertEqual(correction["reply"]["text"],"The Juniper sign uses blue.")
        self.assertTrue(org_dialogue.amended(d.db,"auxpow",d.now,wrong,[key]))
        self.assertFalse(org_dialogue.amended(d.db,"protocol",d.now,wrong,[key]))

    def test_read_only_window_does_not_sort_the_entire_private_history(self):
        d=self.d
        # No continuity index is required, even for a workspace from before its introduction.
        def grow(start,end):
            for i in range(start,end):
                key=d.send("owner","auxpow",f"How is diagram {i}?",kind="message")
                reply=store.event(d.db,d.now,"auxpow","progress","Diagram",f"Juniper sample {i} is ready.")
                org_chat.answer(d.db,"auxpow",reply,[dict(id=key,body="Question")])
        def steps():
            count=0
            def sample():
                nonlocal count
                count+=1
                return 0
            d.db.execute("PRAGMA query_only=ON")
            d.db.set_progress_handler(sample,100)
            try:
                self.assertTrue(org_episodes.statements(d.db,"Juniper",d.now,member="auxpow",direct=True))
            finally:
                d.db.set_progress_handler(None,0)
                d.db.execute("PRAGMA query_only=OFF")
            return count
        grow(0,500)
        first=steps()
        grow(500,5000)
        self.assertGreater(first,0)
        self.assertLess(steps(),first*2)
