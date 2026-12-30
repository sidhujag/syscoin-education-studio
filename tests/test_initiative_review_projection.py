"""Bounded current review-recipient projection for the independent worker."""
from copy import deepcopy
from unittest import TestCase

from studio import agent_initiative as initiative
from studio.agent_store import digest


class _Recipients(list):
    def __init__(self, values):
        super().__init__(values)
        self.comparisons = self.iterated = 0

    def __contains__(self, member):
        for candidate in super().__iter__():
            self.comparisons += 1
            if candidate == member:
                return True
        return False

    def __iter__(self):
        for candidate in super().__iter__():
            self.iterated += 1
            yield candidate


class ReviewProjection(TestCase):
    def test_dense_notice_and_review_membership(self):
        for count in (100, 1000):
            with self.subTest(count=count):
                members = [f"member-{i:032x}" for i in range(1,count+1)]
                # Exact signed IDs, reversed recipients and a duplicate do not
                # change notice order or the already considered receipt keys.
                recipients = _Recipients([*reversed(members), members[-1]])
                commitments = [dict(member=member, state="submitted", submission=i,
                    output=1000+i if i%3==0 else 0, help_id=10000+i, interest=20000+i)
                    for i,member in enumerate(members,1)]
                row = dict(id=42,actor="author",task=dict(commitments=commitments,
                    offers=dict(changes=recipients,useful=[""],question=[""]),
                    curation=dict(actor="author",step="answer",id=777777)))
                seen = {digest(["public",i]) for i in range(2,count+1,2)}
                seen.update(digest(["team",("activity",i)]) for i in range(2,count+1,2))
                seen.update(digest(["team",("delivery",1000+i)]) for i in range(6,count+1,6))
                original = deepcopy(row)
                recipients.comparisons = recipients.iterated = 0
                notices = list(initiative._notices(row,"reviewer",seen,oversee=True))
                self.assertEqual(notices,[value for i in range(1,count+1)
                    for value in (10000+i,20000+i,i)] + [777777])
                after = count//2
                public = initiative._pending_reviews(row,seen,team=False,after=after)
                team = initiative._pending_reviews(row,seen,team=True,after=after)
                self.assertEqual(public,{member for i,member in enumerate(members,1)
                    if i>after and i%2!=0})
                self.assertEqual(team,{member for i,member in enumerate(members,1)
                    if (i>after and i%2!=0) or i%3==0 and i%6!=0})
                self.assertEqual(recipients.comparisons,0)
                self.assertLessEqual(recipients.iterated,6*len(recipients))
                self.assertEqual(row,original)

    def test_nonstandard_recipient_membership_keeps_existing_reader_behavior(self):
        commitments = [dict(member="alpha",state="submitted",submission=1,output=0),
                       dict(member="beta",state="submitted",submission=2,output=0)]
        for recipients in ("alpha", {"beta":True}, [["unrelated"],"beta"], [1,"alpha"],
                           ("beta","beta")):
            with self.subTest(recipients=recipients):
                row = dict(id=42,actor="author",task=dict(commitments=commitments,
                    offers=dict(changes=recipients)))
                expected = {item["member"] for item in commitments if item["member"] in recipients}
                self.assertEqual(initiative._pending_reviews(row,set(),team=False),expected)
                self.assertEqual(list(initiative._notices(row,"reviewer")),
                                 [item["submission"] for item in commitments if item["member"] in expected])
        for recipients in (None,1):
            row = dict(id=42,actor="author",task=dict(commitments=commitments,offers=dict(changes=recipients)))
            with self.assertRaises(TypeError):
                initiative._pending_reviews(row,set(),team=False)
            with self.assertRaises(TypeError):
                list(initiative._notices(row,"reviewer"))
        for invalid in (None,0,False):
            with self.assertRaises(TypeError):
                initiative._pending_reviews(dict(task=dict(commitments=invalid,offers={})),set(),team=False)
        row = dict(task=dict(commitments=[]))
        self.assertEqual(initiative._pending_reviews(row,set(),team=False),set())
        self.assertEqual(list(initiative._notices(row,"reviewer")),[])
        # The own-only path never interprets other recipients.
        row = dict(id=1,task=dict(commitments=[dict(member="alpha",state="submitted",review_id=9)],
                              offers=dict(changes=None)))
        self.assertEqual(list(initiative._notices(row,"alpha")),[9])
