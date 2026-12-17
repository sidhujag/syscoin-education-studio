"""Exercise work description limits through offline organization turns."""
from unittest import TestCase

from studio import cloud_briefing, cloud_view, org_improve, org_runtime as runtime, org_store
from tests import test_org_runtime as scripted


CAUSE = "The work description exceeds 4500 characters."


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
        state = cloud_view.snapshot(f.swarm, now=f.now)
        self.assertEqual(state["activity"][0]["kind"], "interruption")
        self.assertNotIn("body",state["activity"][0])
        notice, = [r["title"] for r in cloud_briefing.read(f.swarm,now=f.now)["items"]
                   if r["category"]=="Turn" and r["lead_id"]=="engineering"]
        self.assertEqual(turn["result"], f"Turn rejected. {CAUSE} No changes applied.")
        self.assertIn(CAUSE, notice)
        self.assertNotIn(body.strip()[:40], notice)
        self.assertNotIn(body.strip()[:40], "\n".join(logged.output))
        self.assertEqual(f.one("SELECT failures FROM org_control")[0],1)
        self.assertTrue(state["enabled"])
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
        f.restart()
        self.assertTrue(f.tick(after=900, deliverable=dict(scripted.BRIEF, body=body[:-1])))
        instructions = f.request.call_args.args[4]
        self.assertIn(CAUSE, instructions)
        self.assertIn("Check both deliverable.title and deliverable.body", instructions)
        self.assertNotIn("Received 4501", instructions)
        self.assertEqual(f.one("SELECT body FROM org_work")[0], body[:-1])
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='completed'")[0], 1)
        self.assertEqual(f.usage()["calls"], 2)
        self.assertFalse([r for r in cloud_briefing.read(f.swarm,now=f.now)["items"] if r["category"]=="Turn"])

    def test_count_uses_trimmed_characters_and_reports_full_excess(self):
        body = "  " + "écho " * 899 + "draft!!  "
        self.assertEqual(len(body.strip()), 4502)
        notice = self.reject(body)
        self.assertIn("4502", notice)
        self.assertIn("Remove 2 characters.", notice)

    def test_different_lengths_share_the_exact_field_cause(self):
        f = self.f
        with self.assertLogs(runtime.LOG, "WARNING"):
            for after, length in ((0, 4501), (900, 12000)):
                self.assertTrue(f.tick(after=after, deliverable=dict(scripted.BRIEF, body="x" * length)))
        with org_store.database(f.path) as db:
            issues = org_improve._opportunities(db, f.now, org_improve._causes(), {}, set())
        issue, = issues
        self.assertEqual((issue["signal"], issue["count"]), ("turn:field: " + CAUSE, 2))
        self.assertNotIn("Received", issue["title"])

        f.restart()
        notices = [item["title"] for item in cloud_briefing.read(f.swarm, now=f.now)["items"]
                   if item["category"] == "Turn"]
        self.assertEqual(notices, [f"{CAUSE} Received 12000 characters. Remove 7500 characters."])
        activity = cloud_view.snapshot(f.swarm, now=f.now)["activity"]
        self.assertEqual(len(activity), 2)
        for entry in activity:
            self.assertEqual(set(entry), {"id", "member_id", "kind", "at"})

    def test_appended_prose_never_selects_a_field_cause(self):
        f = self.f
        with self.assertLogs(runtime.LOG, "WARNING"):
            self.assertTrue(f.tick(deliverable=dict(scripted.BRIEF, body="x" * 4501)))
        for detail in ("private note", "Received 4501 characters. Remove 42 characters.",
                       "Received 4501 characters. Remove 1 character."):
            forged = f"Turn rejected. {CAUSE} {detail} No changes applied."
            f.update("UPDATE org_turns SET result=?", forged)
            self.assertNotIn(forged, org_improve._causes())
            with org_store.database(f.path) as db:
                hint = runtime._repair_hint(db, "engineering", 500)
            self.assertNotIn(CAUSE, hint)
            self.assertNotIn(detail, hint)
            self.assertNotIn("Check both deliverable.title and deliverable.body", hint)
