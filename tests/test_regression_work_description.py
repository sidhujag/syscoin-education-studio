"""Exercise work description limits through offline organization turns."""
from unittest import TestCase

from studio import organization, org_runtime as runtime
from tests import test_org_runtime as scripted


class WorkDescriptionLimit(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.ask("engineering")

    def reject(self, body):
        f = self.f
        with self.assertLogs(runtime.LOG, "WARNING") as logged:
            self.assertTrue(f.tick(deliverable=dict(scripted.BRIEF, body=body)))
        turn = f.one("SELECT status,result FROM org_turns")
        self.assertEqual(turn["status"], "failed")
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        state = organization.read(f.swarm, now=f.now)
        self.assertEqual(state["activity"][0]["kind"], "interruption")
        notice = state["activity"][0]["body"]
        self.assertEqual(notice, turn["result"])
        self.assertNotIn(body.strip()[:40], notice)
        self.assertNotIn(body.strip()[:40], "\n".join(logged.output))
        self.assertEqual(state["config"]["failures"], 1)
        self.assertTrue(state["config"]["enabled"])
        return notice

    def test_one_character_over_then_exactly_at_limit(self):
        body = "word " * 899 + "draft!"
        self.assertEqual(len(body), 4501)
        notice = self.reject(body)
        self.assertIn("work description", notice)
        self.assertIn("4500", notice)
        self.assertIn("4501", notice)
        self.assertIn("Remove 1 character.", notice)

        f = self.f
        self.assertTrue(f.tick(after=900, deliverable=dict(scripted.BRIEF, body=body[:-1])))
        self.assertEqual(f.one("SELECT body FROM org_work")[0], body[:-1])
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='completed'")[0], 1)
        self.assertEqual(f.usage()["calls"], 2)

    def test_count_uses_trimmed_characters_and_reports_full_excess(self):
        body = "  " + "écho " * 899 + "draft!!  "
        self.assertEqual(len(body.strip()), 4502)
        notice = self.reject(body)
        self.assertIn("4502", notice)
        self.assertIn("Remove 2 characters.", notice)
