"""Independent review of generic opt-in cohort measures, no hosted inference."""
from unittest import TestCase

from studio import cloud_learning, org_learning, org_store as store
from tests import test_org_learning as learning
from tests.native_pg_fixture import restart_community


class MeasureReview(TestCase):
    def setUp(self):
        t=self.group=learning.Onboarding()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=f=t.f
        self.control,self.people=f.viewers[:6],f.viewers[6:]
        self.baseline=f.invite(self.control[0])
        t.period(self.control,self.baseline,resolved=2,returns=1)
        f.now+=7*store.DAY
        self.project=f.invite(self.people[0],baseline=self.baseline)

    def start(self,**fields):
        design=dict(source="community",subject=self.project,metric="return_7d",
            title="Community guidance",hypothesis="Clearer replies bring people back.",
            method="Use the same example.",tools=["review"],cases=["First question"],
            minimum=5,threshold=10,consequential=True,artifact="activity",budget_micros=2_000_000,
            stop_rule="Stop if guidance is unavailable.")
        proposal=self.group.action("spanish-examples","propose",**dict(design,**fields))
        return self.group.action("coordinator","start",proposal,reviewers=["protocol-research","engineering-tools"])

    def read(self,row,actor="owner"):
        with store.database(self.f.path) as db:
            return org_learning.get(db,self.f.now,row["id"],actor)

    def finish(self,row,*,people=6,cost=0):
        t,f=self.group,self.f
        t.period(self.people[:people],self.project,resolved=min(people,5),returns=3)
        f.now=row["end"]
        restart_community(self,f)
        row=self.read(row)
        if cost is not None:
            row=t.action("owner","observe",row,cost_micros=cost,source_ref=f"private-ledger-{row['id']}")
        return row

    def test_current_roles_compare_exact_bounded_counts_without_private_posts(self):
        row=self.finish(self.start())
        t,f=self.group,self.f
        for actor in ("owner","community-spanish","coordinator",*row["assigned_reviewers"]):
            report=self.read(row,actor)
            self.assertEqual(report["baseline"],row["baseline"])
            self.assertEqual(report["observed"],row["observed"])
            self.assertEqual(report["measures"],row["measures"])
            self.assertEqual(report["spend_micros"],0)
            self.assertNotIn("comparison",report)
            for secret in ("Private name","private-ledger","Private question","Private guidance","@example.invalid"):
                self.assertNotIn(secret,str(report))
        for measure,before,after in (("question_resolution",2,5),("repeat_questions",4,1)):
            pair=row["measures"][measure]
            self.assertEqual((pair["baseline"]["numerator"],pair["observed"]["numerator"]),(before,after))
            self.assertEqual((pair["baseline"]["denominator"],pair["observed"]["denominator"]),(6,6))
        self.assertEqual((row["baseline"]["numerator"],row["observed"]["numerator"]),(1,3))
        for reviewer in row["assigned_reviewers"]:
            row=t.action(reviewer,"review",row,decision="verify",receipt=row["receipt"],
                         evidence_ref="checked-"+reviewer,reason="Counted return visits.")
        row=t.action("coordinator","decide",row,**learning.LEARN)
        restart_community(self,f)
        self.assertTrue(self.read(row)["verified"])
        with store.database(f.path) as db:
            self.assertEqual(cloud_learning.view(db,f.now)["studies"][0]["observed"],
                             {k:row["observed"][k] for k in ("numerator","denominator","missing")})
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        f.submit(self.people[0],"withdraw")
        restart_community(self,f)
        report=self.read(row)
        self.assertEqual(report["status"],"withdrawn")
        self.assertFalse(report["verified"])
        self.assertEqual(report["measures"],{})

    def test_short_sample_does_not_become_zero_or_verified(self):
        row=self.finish(self.start(),people=4,cost=None)
        self.assertEqual(row["status"],"inconclusive")
        self.assertFalse(row["verified"])
        self.assertEqual(row["observed"]["denominator"],4)
        self.assertIsNone(row["spend_micros"])
        reader=self.read(row,"community-spanish")
        self.assertTrue(reader["observed"]["suppressed"])
        self.assertIsNone(reader["observed"]["numerator"])

    def test_six_questions_from_one_member_do_not_satisfy_distinct_people_floor(self):
        f=self.f
        row=self.start(metric="repeat_questions")
        for index,user in enumerate(self.people):
            if index:
                f.invite(user,self.project)
            f.submit(user,"join",consent=True)
            # A contribution starts the return period but never fabricates a question.
            f.submit(user,"proposal",body="Private contribution")
        user=self.people[0]
        for n in range(6):
            f.submit(user,"question",body=f"Private exchange {n}")
            member=f.member(user)
            post=member["posts"][0]["id"]
            f.act(f.a,"answer",member,body="Private note",approved=True,post=post)
            f.submit(user,"reopen",post=post)
        f.now=row["end"]
        report=self.read(row)
        self.assertEqual(report["status"],"inconclusive")
        self.assertEqual(report["observed"]["denominator"],6)
        self.assertEqual(report["observed"]["people"],1)
        self.assertIsNone(report["meets_threshold"])
        self.assertFalse(report["verified"])
        self.assertTrue(self.read(row,"community-spanish")["observed"]["suppressed"])
        self.assertEqual(report["measures"]["return_7d"]["observed"]["denominator"],6)
