"""Private automatic excerpts are a per-member preference, never a retrieval restriction."""
from unittest import TestCase

from studio import org_continuity as dialogue, org_pods, org_store as store
from tests import test_org_continuity as history


ACTOR="coordinator"
PLACES=("Cedar","Elm","Hazel","Willow","Birch","Juniper","Maple","Oak")


def seed(db,actor,now):
    return [store.event(db,now-10,"owner","message","Earlier",f"The {name} fee is {i+1} SYS.",peer=actor)
            for i,name in enumerate(PLACES)]


class PodRecall(TestCase):
    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_smaller_window_only_for_this_member_and_automatic_views(self):
        h=self.fixture(history.PrivateContinuity)
        actor=history.MEMBER
        first=seed(h.db,actor,h.now)[0]
        seed(h.db,"marketing",h.now)
        default,_=h.read()
        self.assertEqual(len(default),6)
        org_pods.configure(h.db,actor,revision=0,voice="",recall=3)
        self.assertEqual(h.read()[0],default[:3])
        self.assertEqual(len(dialogue.context(h.db,"marketing",h.now)[0]),6)
        self.assertEqual(dialogue.lookup(h.db,actor,h.now,"@dialogue")[0],default)
        self.assertEqual(len(h.find("fee")[0]),6)
        self.assertEqual(h.find(f"dm:{first}")[0][0]["text"],"The Cedar fee is 1 SYS.")
        h.db.commit()
        with store.database(h.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(dialogue.context(db,actor,h.now)[0],default[:3])
            self.assertEqual(len(dialogue.context(db,"marketing",h.now)[0]),6)

    def test_recheck_keeps_original_receipt_including_the_fourth_source(self):
        h=self.fixture(history.PrivateContinuity)
        actor=history.MEMBER
        seed(h.db,actor,h.now)
        rows,large=h.read()
        fourth=int(rows[3]["ref"].split(":")[1])
        saved=org_pods.configure(h.db,actor,revision=0,voice="",recall=3)
        self.assertTrue(dialogue.current(h.db,large,h.now))
        _,small=h.read()
        org_pods.configure(h.db,actor,revision=saved.revision,voice="",recall=6)
        self.assertTrue(dialogue.current(h.db,small,h.now))
        self.assertTrue(dialogue.current(h.db,large,h.now))
        h.dm("Actually use 0.0025 SYS instead.",reply=fourth,unread=True)
        self.assertFalse(dialogue.current(h.db,large,h.now))
        self.assertTrue(dialogue.current(h.db,small,h.now))

    def test_each_quoted_correction_survives_a_coalesced_request(self):
        h=self.fixture(history.PrivateContinuity)
        org_pods.configure(h.db,history.MEMBER,revision=0,voice="",recall=3)
        originals=seed(h.db,history.MEMBER,h.now)[:4]
        corrected=[h.dm(f"Use {10+i} SYS instead.",reply=key) for i,key in enumerate(originals)]
        questions=[h.dm("Does this still apply?",reply=key,unread=True) for key in originals]
        rows,view=h.read(questions=questions)
        self.assertEqual([r["ref"] for r in rows],[f"dm:{key}" for key in reversed(corrected)])
        self.assertEqual(set(view.replaced_events),set(originals))
        self.assertTrue(dialogue.current(h.db,view,h.now))
        self.assertLessEqual(len(store.compact(rows).encode()),1400)
        pair=h.read("What was the original Cedar fee?")[0]
        self.assertEqual([r["kind"] for r in pair[:2]],["correction","historical"])
        self.assertEqual([r["text"] for r in pair[:2]],["Use 10 SYS instead.","The Cedar fee is 1 SYS."])
