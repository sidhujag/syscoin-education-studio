"""Private repair attempts and public reading links in commissioned Studio work."""
from unittest import TestCase
from unittest.mock import patch

from studio import attention, organization
from tests import test_org_coordination as coordination, test_org_runtime as turns


BAD = dict(kind="program",title="Arithmetic check",body="Check the example.",
           code="return 1 / 0",fixture='{"example":"private input"}')
ERROR = "Division by zero. Check for a zero denominator in the arithmetic."


class HandoffEvidence(TestCase):
    def setUp(self):
        self.c = coordination.Coordination()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.r = self.c.r

    def accept(self):
        self.c.turn("coordinator",status="done")
        self.c.call("stop")
        self.c.decide("accept")
        self.r.restart()
        return organization.read(self.r.swarm,"handoff",
            {"project_id":"1","revision":str(self.c.item()["revision"])},now=self.r.now)

    def fail_calculation(self, **kw):
        with patch("studio.org_lab.run",return_value={"ok":False,"output":ERROR}):
            self.c.turn("engineering",deliverable={**BAD,**kw})
        self.assertEqual(self.c.item()["phase"],"engineering")
        self.assertIn(ERROR,self.r.one("SELECT body FROM org_events WHERE kind='returned'")[0])
        self.r.restart()

    def test_failed_program_is_private_repair_material_not_a_submission(self):
        self.c.create("engineering")
        self.c.turn("coordinator",lead="engineering",status="active")
        self.fail_calculation()
        self.assertIsNone(self.c.item()["work"]["engineering"])
        with self.assertRaises(ValueError):
            self.c.decide("accept")
        self.c.call("message",member_id="coordinator",body="Check the status of Work #1.")
        self.assertTrue(self.r.tick(after=6))
        self.assertNotIn(BAD["code"],str(self.r.sent[-1]))
        self.assertNotIn("private input",str(self.r.sent[-1]))
        self.c.call("message",member_id="engineering",body="Fix the calculation.")
        with patch("studio.org_lab.run",return_value={"ok":True,"output":"1"}):
            reply = self.c.turn("engineering",deliverable={**BAD,"code":"return 1","revision_of":1})
        failed = reply["my_work"]["inspect"]
        self.assertEqual((failed["code"],failed["output"],failed["ok"]),(BAD["code"],ERROR,0))
        self.assertEqual(failed["input"],{"example":"private input"})
        receipt = self.accept()
        self.assertEqual(receipt["work"]["engineering"]["output"],"1")
        for private in (BAD["code"],ERROR,"private input"):
            self.assertNotIn(private,str(receipt))

    def test_failed_revision_keeps_the_last_usable_version_current(self):
        self.c.create("engineering")
        self.c.turn("coordinator",lead="engineering",status="active")
        self.c.turn("engineering",deliverable=turns.BRIEF)
        self.c.turn("coordinator",lead="engineering",status="active",note="Check the arithmetic.")
        self.fail_calculation(revision_of=1)
        self.assertEqual(self.c.item()["issue"],"")
        self.assertEqual(self.c.item()["work"]["engineering"]["id"],1)
        self.assertEqual(tuple(self.r.one("SELECT root,version,ok FROM org_work WHERE id=2")),(2,1,0))
        self.c.call("message",member_id="engineering",body="Revise the explanation.")
        context = self.c.turn("engineering",deliverable={**turns.BRIEF,"revision_of":1})
        self.assertIn(BAD["code"],str(context["my_work"]))
        self.assertEqual(self.accept()["work"]["engineering"]["version"],2)

    def test_holding_a_source_withholds_the_attempt_on_the_next_turn(self):
        source = self.c.source()
        self.c.create("engineering",**source)
        self.c.turn("coordinator",lead="engineering",status="active")
        self.fail_calculation()
        attention.enqueue(self.r.path,event_key="review",title="Review",body="Recheck the source.",
                          category="release_authority",run_id=source["source_id"],mode="openai")
        self.c.call("message",member_id="engineering",body="Check the brief.")
        self.assertTrue(self.r.tick(after=6))
        self.assertNotIn(BAD["code"],str(self.r.sent[-1]))
        self.assertNotIn("private input",str(self.r.sent[-1]))

    def test_marketing_download_preserves_only_the_submitted_reading(self):
        self.c.create("marketing")
        self.c.turn("coordinator",lead="marketing",status="active")
        self.c.turn("marketing",read="library",reference="auxpow-core")
        self.r.now += 120
        view = self.c.turn("marketing",deliverable=turns.BRIEF,read="library",reference="data-availability")
        expected = view["last_read"]["sources"]
        self.assertEqual(expected[0]["url"],self.r.swarm.catalog["auxpow-core"]["url"])
        receipt = self.accept()
        self.assertIsNone(receipt["investigation"])
        self.assertEqual(receipt["work"]["marketing"]["sources"],expected)
        self.assertNotIn(self.r.swarm.catalog["data-availability"]["url"],str(receipt))
