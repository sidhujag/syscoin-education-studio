"""Read-only history across private and room streams with interleaved event IDs."""
from unittest import TestCase

from studio import org_chat, org_dialogue, org_store as store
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

    def test_answer_proof_requires_the_exact_owner_message_and_recipient(self):
        d=self.d
        report=store.event(d.db,d.now,"auxpow","progress","Answer","Ready answer.")
        # A stored report-to-chat mapping alone is not an owner answer.
        d.db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,'dm:auxpow')",(report,))
        def visible():
            return [r for r in org_dialogue.rows(d.db,"auxpow",d.now,direct=True) if r["id"]==report]
        self.assertFalse(visible())
        unrelated=(
            d.send("owner","marketing","Another recipient.",kind="message"),
            d.send("protocol","auxpow","Another sender.",kind="message"),
            d.send("owner","auxpow","Another kind.",kind="owner_update"),
            d.send("owner",None,"No recipient.",kind="message"),
        )
        # Synthetic malformed associations model retained data. Revalidation
        # must reject every wrong source even with an exact report ID.
        d.db.executemany("INSERT INTO org_chat_answers VALUES(%s,%s)",((report,key) for key in unrelated))
        self.assertFalse(visible())
        questions=(d.send("owner","auxpow","Which answer?",kind="message"),
                   d.send("owner","auxpow","Is it confirmed?",kind="decision"))
        org_chat.answer(d.db,"auxpow",report,[dict(id=key,body="Question") for key in questions])
        row,=visible()
        self.assertEqual((row["via"],row["sender"],row["text"]),("owner DM","you","Ready answer."))
        d.db.execute("DELETE FROM org_chat_answers WHERE report=%s AND message=%s",(report,questions[0]))
        self.assertEqual(visible(),[row])
        d.db.execute("DELETE FROM org_chat_answers WHERE report=%s AND message=%s",(report,questions[1]))
        self.assertFalse(visible())

    def test_private_streams_continue_past_multiple_ineligible_batches(self):
        d=self.d
        expected=[]
        for i in range(40):
            expected.append(d.send("auxpow","protocol",f"Outgoing eligible sample {i}."))
            expected.append(d.send("protocol","auxpow",f"Incoming eligible sample {i}."))
        # Both native streams have more than two complete batches of rows
        # which match the SQL audience but fail the existing body filter.
        for i in range(130):
            d.send("auxpow","protocol",f"Confidential. Outgoing hidden {i}.")
            d.send("protocol","auxpow",f"Confidential. Incoming hidden {i}.")
        visible=org_dialogue.rows(d.db,"auxpow",d.now,direct=True)
        self.assertEqual([r["id"] for r in visible],expected[::-1][:64])
        self.assertTrue(org_dialogue.current(d.db,"auxpow",visible,d.now))
        self.assertFalse(org_dialogue.current(d.db,"marketing",visible,d.now))

    def test_read_only_window_does_not_sort_the_entire_private_history(self):
        d=self.d
        # The current native bounded history query cannot rescan every older row.
        def grow(start,end):
            for i in range(start,end):
                key=d.send("owner","auxpow",f"How is diagram {i}?",kind="message")
                reply=store.event(d.db,d.now,"auxpow","progress","Diagram",f"Juniper sample {i} is ready.")
                org_chat.answer(d.db,"auxpow",reply,[dict(id=key,body="Question")])
        def steps():
            from tests.native_pg_metrics import measure_reads
            with measure_reads() as work:
                rows=org_dialogue.rows(d.db,"auxpow",d.now,direct=True)
                self.assertTrue(any("Juniper" in row["text"] for row in rows))
            return work.blocks
        grow(0,500)
        first=steps()
        grow(500,5000)
        self.assertGreater(first,0)
        self.assertLess(steps(),first*2)
