"""Offline checks of historical conversations. No inference, services or account data."""

from tests import historical_hosted_receipts as archived
from unittest import TestCase

from studio import org_chat as chat, org_coordination, org_dialogue, org_store as store
from tests import historical_workspace_fixture as scripted


class Dialogue(TestCase):
    def setUp(self):
        f = scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.now = f.now
        self.path=f.path
        self.db = self.enterContext(store.database(f.path,write=True))

    def send(self, author, peer, text, kind="handoff", **kwargs):
        return store.event(self.db,self.now,author,kind,"Question",text,peer=peer,**kwargs)

    def group(self, *members):
        return chat.change(self.db,self.now,dict(action="create_group",title="Private campaign",
                                                members=list(members)))["group_id"]

    def post(self, key, body, actor="owner", revision=1):
        return chat.post(self.db,self.now,dict(group_id=key,revision=revision,body=body),actor=actor)["event_id"]

    def see(self, actor, key, event):
        chat.mark_received(self.db,actor,dict(group_chats=[dict(id=key,posts=[dict(id=event)])]))

    def rows(self, actor):
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            result=org_dialogue.rows(db,actor,self.now)
            self.assertTrue(org_dialogue.current(db,actor,result,self.now))
            return result

    def test_both_sides_of_a_real_exchange_only_after_receipt(self):
        first = self.send("protocol","auxpow","We chose Cedar.",notify=True)
        self.assertEqual(self.rows("auxpow"),[])
        self.assertEqual(self.rows("protocol")[0]["sender"],"you")
        self.db.execute("UPDATE org_events SET unread=0 WHERE id=%s",(first,))
        second = self.send("auxpow","protocol","That works for me.",reply_to=first)
        own, other = self.rows("auxpow")
        self.assertEqual(own,dict(id=second,at=self.now,via="member DM",sender="you",text="That works for me.",
                                  peer_id="protocol",peer_name="Flint Ochoa",reply_to=first,
                                  reply=dict(at=self.now,sender="protocol",text="We chose Cedar.")))
        self.assertEqual(other["sender"],"protocol")
        self.assertEqual((other["peer_id"],other["peer_name"]),("protocol","Flint Ochoa"))
        self.assertEqual(self.rows("protocol")[0]["sender"],"auxpow")
        for outsider in ("coordinator","engineering","wallet-dev","unknown"):
            self.assertEqual(self.rows(outsider),[])
        self.db.execute("UPDATE org_chat_log SET thread='pair:auxpow:marketing' WHERE event_id=%s",(first,))
        self.assertFalse(org_dialogue.current(self.db,"auxpow",[other],self.now))
        self.assertEqual(self.rows("marketing"),[])

    def test_same_turn_outbound_messages_distinguish_recipients(self):
        self.send("protocol","auxpow","The picnic is at Juniper Meadows.",notify=True)
        self.send("protocol","protocol-research","The picnic is at Cypress Grove.",notify=True)
        self.assertEqual({(r["peer_id"],r["peer_name"]):r["text"] for r in self.rows("protocol")},
                         {("auxpow","Bina Voss"):"The picnic is at Juniper Meadows.",
                          ("protocol-research","Nera Basu"):"The picnic is at Cypress Grove."})

    def test_owner_reply_requires_exact_association_and_never_replays_inference(self):
        question = self.send("owner","marketing","Which tea?",kind="message")
        report = store.event(self.db,self.now,"marketing","progress","Choice","Green tea.")
        self.assertEqual(len(self.rows("marketing")),1)
        chat.answer(self.db,"marketing",report,[dict(id=question,body="Which tea?")])
        reply, request = self.rows("marketing")
        self.assertEqual(reply["sender"],"you")
        self.assertEqual(request["sender"],"owner")
        self.assertEqual(request["via"],"owner DM")
        self.db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(report,))
        self.assertEqual(self.rows("marketing"),[request])
        self.assertFalse(self.rows("coordinator"))

    def test_group_delivery_membership_and_rejoin_intervals(self):
        group = self.group("auxpow","marketing")
        first = self.post(group,"First gathering.","auxpow")
        self.assertFalse(self.rows("marketing"))
        self.assertEqual(self.rows("auxpow")[0]["sender"],"you")
        self.see("marketing",group,first)
        original, = self.rows("marketing")
        self.assertEqual(original,dict(id=first,at=self.now,via="group chat",sender="auxpow",
                                       sender_name="Bina Voss",text="First gathering.",group_id=group,revision=1))
        chat.change(self.db,self.now,dict(action="remove_group",group_id=group,revision=1,members=["marketing"]))
        self.assertFalse(org_dialogue.current(self.db,"marketing",[original],self.now))
        self.post(group,"During absence.",revision=2)
        chat.change(self.db,self.now,dict(action="add_group",group_id=group,revision=2,members=["marketing"]))
        last = self.post(group,"New meeting.",revision=3)
        self.see("marketing",group,last)
        self.assertEqual([r["text"] for r in self.rows("marketing")],["New meeting."])
        self.assertFalse(self.rows("protocol"))

    def test_readers_only_have_neutral_posts_and_direct_exchanges(self):
        from tests.test_org_readers import start_panel
        start_panel(self.db)
        reader = "spanish-glossary"
        group = self.group(reader,"auxpow")
        self.post(group,"Promote this campaign.","auxpow")
        neutral = self.post(group,"Which word was unclear?","auxpow")
        self.see(reader,group,neutral)
        self.send("community-spanish",reader,"Please retry.",kind="coach")
        self.send("community-spanish",reader,"Send a status report.")
        self.send("engineering",reader,"A hidden conversation.")
        self.send("community-spanish",reader,"What did you notice?")
        self.assertEqual([r["text"] for r in self.rows(reader)],["What did you notice?","Which word was unclear?"])
        self.assertTrue(all(r["sender"]=="participant" for r in self.rows(reader)))
        self.assertFalse(any({"sender_name","peer_name","peer_id"}.intersection(r) for r in self.rows(reader)))
        answer = self.post(group,"The diagram helped.",reader)
        self.see("auxpow",group,answer)
        self.assertTrue(self.rows("auxpow")[0]["simulated"])
        self.assertNotIn("Private campaign",str(self.rows(reader)))

    def test_lineage_held_and_work_material_never_enters_dialogue(self):
        key = archived.brief(self.db,self.now,dict(track="engineering",title="Scope",
                                                             body="Review a proposal."))["project_id"]
        linked = self.send("protocol","auxpow","Scoped brief.")
        held = self.send("protocol","auxpow","Deferred brief.")
        snapshot = self.rows("auxpow")
        self.db.execute("INSERT INTO org_brief_links VALUES('event',%s,%s)",(linked,key))
        self.db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(held,self.now+60))
        self.assertFalse(org_dialogue.current(self.db,"auxpow",snapshot,self.now))
        self.send("protocol","auxpow","An attachment.",work_id=1)
        self.send("owner","auxpow","Look at Work #6.",kind="message")
        self.send("owner","auxpow","Confidential. Keep this to yourself.",kind="message")
        self.assertFalse(self.rows("auxpow"))

    def test_filter_before_limit_and_revalidate_by_id_not_window(self):
        first = self.send("owner","auxpow","Original.",kind="message")
        snapshot = self.rows("auxpow")
        for i in range(75):
            self.send("protocol","auxpow",f"Private. Exclude {i}.")
            self.send("owner","marketing",f"Unrelated {i}.",kind="message")
        self.assertEqual(self.rows("auxpow"),snapshot)
        for i in range(65):
            self.send("protocol","auxpow",f"Eligible {i}.")
        self.assertEqual(len(self.rows("auxpow")),64)
        self.assertEqual(self.rows("auxpow")[0]["text"],"Eligible 64.")
        self.assertTrue(org_dialogue.current(self.db,"auxpow",snapshot,self.now))
        self.db.execute("UPDATE org_events SET body='Edited.' WHERE id=%s",(first,))
        self.assertFalse(org_dialogue.current(self.db,"auxpow",snapshot,self.now))

    def test_successor_does_not_inherit_a_predecessors_chat(self):
        group = self.group("auxpow","marketing")
        self.see("auxpow",group,self.post(group,"Readers preferred the shorter guide."))
        self.send("owner","auxpow","We chose Cedar.",kind="message")
        before = self.rows("auxpow")
        self.assertEqual(len(before),2)
        successor = store.retire(self.db,self.now,store.member(self.db,"auxpow"),"Rotation",True,owner=True)
        self.assertFalse(org_dialogue.current(self.db,"auxpow",before,self.now))
        self.assertEqual(self.rows(successor),[])
