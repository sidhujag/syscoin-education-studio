"""Explicit historical private dialogue reads, never a new hosted turn or transcript."""
from unittest import TestCase
from unittest.mock import Mock

from studio import cloud_voice, org_continuity, org_knowledge, org_store as store
from tests import test_org_continuity as history

MEMBER=history.MEMBER


class PrivateHistory(TestCase):
    def setUp(self):
        self.f=history.PrivateContinuity()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.index=Mock()
        self.index.query.return_value=None

    def bury(self,count=72):
        for i in range(count):
            self.f.dm(f"Check unrelated item {i}?")
            self.f.now+=1

    def lookup(self,query,actor=MEMBER,shared=False):
        f=self.f
        if shared:
            return cloud_voice._shared_search(f.db,store.member(f.db,actor),query,f.now,self.index)
        rows,_=org_continuity.lookup(f.db,actor,f.now,query,direct=True)
        return {"matches":[],"dialogue":rows}

    def test_quote_alone_selects_its_latest_correction_after_other_updates(self):
        f=self.f
        first=f.dm("My Avalon launch color is lavender.")
        second=f.dm("Actually use turquoise instead.",reply=first)
        self.bury(12)
        latest,_=f.find(f"dm:{first}")[0]
        self.assertEqual(latest["ref"],f"dm:{second}")
        self.assertIn("turquoise",latest["text"])

    def test_corrected_preference_beyond_recent_history(self):
        f=self.f
        self.bury(14)
        first=f.dm("My Avalon launch color is lavender.")
        self.bury()
        second=f.dm("Actually use turquoise instead.",reply=first)
        self.bury()
        f.db.commit()
        with store.database(f.path) as db:
            rows,stamp=org_continuity.context(db,MEMBER,f.now,"Which color did I choose for Avalon?")
            self.assertLessEqual(len(store.compact(rows).encode()),1400)
            self.assertEqual(rows[0]["ref"],f"dm:{second}")
            self.assertIn("turquoise",rows[0]["text"])
            self.assertNotIn("lavender",str(rows))
            self.assertTrue(org_continuity.current(db,stamp,f.now))
        old=self.lookup(f"@dialogue:dm:{first}")["dialogue"]
        self.assertEqual([(r["ref"],r["kind"]) for r in old],
                         [(f"dm:{second}","correction"),(f"dm:{first}","historical")])

    def test_voice_pointer_preserves_speaker_and_scope_even_if_ids_overlap(self):
        f=self.f
        user=f.say("My Moonstone launch time is noon.")
        own=f.say("I suggested dawn for Moonstone.",role="assistant")
        another=f.dm("The other member's team prefers orange.",actor="marketing")
        self.assertFalse(self.lookup(f"@dialogue:dm:{another}")["dialogue"])
        for note,speaker,word in ((user,"owner","noon"),(own,"you","dawn")):
            query=f"@dialogue:voice:{note}"
            row,=self.lookup(query)["dialogue"]
            self.assertEqual((row["ref"],row["speaker"]),(f"voice:{note}",speaker))
            self.assertIn(word,row["text"])
            for actor,shared in (("marketing",False),(MEMBER,True)):
                hidden=self.lookup(query,actor,shared)
                self.assertFalse(hidden.get("dialogue") or hidden["matches"])
        self.index.query.assert_not_called()

    def test_long_private_message_keeps_pointer_and_loads_full_detail_only(self):
        f=self.f
        self.bury(14)
        body="My Alder budget is fixed. "+"Keep the label unchanged. "*18+"Use 0.0025 SYS, not 0.025 SYS."
        ref=f"dm:{f.dm(body)}"
        self.bury()
        rows,_=f.read()
        self.assertIn(ref,str(rows))
        self.assertNotIn(body,str(rows))
        match,=self.lookup("@dialogue:"+ref)["dialogue"]
        self.assertEqual((match["speaker"],match["text"]),("owner",body))

    def test_withdrawal_removes_exact_pointer_and_invalidates_evidence(self):
        f=self.f
        note=f.say("My Marigold release time is midday.")
        rows,stamp=f.find(f"voice:{note}")
        self.assertIn("midday",str(rows))
        self.assertTrue(org_continuity.current(f.db,stamp,f.now))
        self.assertTrue(org_knowledge.withdraw(f.db,note,now=f.now))
        self.assertFalse(org_continuity.current(f.db,stamp,f.now))
        self.assertFalse(self.lookup(f"@dialogue:voice:{note}")["dialogue"])

    def test_spoken_correction_changes_evidence_not_owner_authority(self):
        f=self.f
        note=f.say("My Juniper launch color is magenta.")
        _,stamp=f.read("Which Juniper launch color did I choose?")
        self.assertTrue(org_continuity.current(f.db,stamp,f.now))
        f.now+=1
        f.say("Correction, my Juniper launch color is teal instead.")
        self.assertFalse(org_continuity.current(f.db,stamp,f.now))
        recalled=self.lookup("Juniper launch color")
        self.assertNotIn("magenta",str(recalled).lower())
        self.assertIn("teal",str(recalled))
        self.assertEqual(self.lookup(f"@dialogue:voice:{note}")["dialogue"][0]["kind"],"correction")
