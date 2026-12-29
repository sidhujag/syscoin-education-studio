"""Owner projection of Studio-wide skills on a disposable native workspace."""

from unittest import TestCase

from studio import org_economy as economy, org_knowledge, org_skills as skills, org_store as store
from tests import numeric_history as history
from tests import seeded_roster, test_org_economy
from tests.native_pg_fixture import reopen_workspace
from tests.test_org_economy import run, tool
from tests.test_org_shared_skills import APPROVE, CHECK, SHARE, WITHDRAW, approved, release
from tests.test_org_skills import NOW, apply


class TeamSkills(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, now=NOW)

    def test_review_progress_reopens_without_private_labels_examples_or_team_tools(self):
        with store.database(self.path, write=True) as db:
            self.assertIn("awaits", apply(db, "operations", **dict(SHARE, field="lookup_speedup")))
            expected = dict(key="skill:1:1", kind="skill", title="Lookup speedup, largest absolute adjacent gap", version=1,
                            author="operations", state="pending", updated=NOW, reviewer="engineering-team",
                            reviews_left=3, reference="")
            self.assertEqual(list(skills.team_versions(db, NOW)), [expected])
            self.assertIn("passed", apply(db, "engineering-team", now=NOW+1, **CHECK))
            expected.update(state="checked", updated=NOW+1)
            self.assertEqual(list(skills.team_versions(db, NOW+1)), [expected])
            self.assertIn("endorsed", apply(db, "engineering-team", now=NOW+2, **APPROVE))
            expected.update(reviewer="engineering", reviews_left=2, updated=NOW+2)
            tool(db, "auxpow", "private_method", ["max"])
        self.path = reopen_workspace(self, self.path)
        with store.database(self.path) as db:
            self.assertEqual(list(skills.team_versions(db, NOW+2)), [expected])
        with store.database(self.path, write=True) as db:
            self.assertIn("withdrawn", apply(db, "operations", now=NOW+3, **WITHDRAW))
            self.assertFalse(list(skills.team_versions(db, NOW+3)))

    def test_real_runs_replay_failed_checks_and_current_independent_adoption(self):
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            approved(db)

            def counts(runs, people):
                row, = skills.team_versions(db, NOW)
                self.assertEqual((row["state"], row["reviewer"], row["reviews_left"]), ("approved", "", 0))
                self.assertNotIn("runs", row)
                skills.team_usage(db, [row], NOW)
                self.assertEqual((row["runs"], row["reusers"]), (runs, people))

            counts(0, 0)
            trial = run(db, 1, "visual", turn=-81, call_id="original")
            self.assertEqual(trial, run(db, 1, "visual", turn=-81, call_id="original"))
            refs = skills.trial(db, "visual", trial)["refs"]
            self.assertFalse(history.call(db, "visual", NOW, 1, 1, refs[:1])["ok"])
            counts(1, 0)
            use = history.adopt_use(db, "visual", NOW, trial, "largest_gap", "Used in a report.")
            other = run(db, 1, "marketing")
            history.adopt_use(db, "marketing", NOW, other, "spread", "Unreliable comparison.")
            counts(2, 1)
            db.execute("SAVEPOINT good")
            db.execute("UPDATE org_skill_trials SET artifact='stale' WHERE id=%s", (trial,))
            counts(1, 0)
            db.execute("ROLLBACK TO good")
            db.execute("INSERT INTO org_reading(member_id) VALUES('visual')")
            counts(1, 0)
            db.execute("ROLLBACK TO good")
            counts(2, 1)
            economy.withdraw(db, "visual", NOW, use["id"], "Superseded.")
            counts(2, 0)

    def test_same_calculation_new_revision_and_rollback_keep_usage_separate(self):
        with store.database(self.path, write=True) as db:
            approved(db)
            run(db, 1, "visual")
            self.assertIn("awaits", apply(db, "operations", **dict(SHARE, id=1, revision=1)))
            self.assertIn("passed", apply(db, "engineering-team", **dict(CHECK, revision=2)))

            def items():
                rows = list(skills.team_versions(db, NOW))
                skills.team_usage(db, rows, NOW)
                return {(r["key"], r["state"], r.get("runs")) for r in rows}

            self.assertEqual(items(), {("skill:1:1", "approved", 1), ("skill:1:2", "checked", None)})
            self.assertIn("approved", release(db, **dict(APPROVE, revision=2)))
            self.assertEqual(items(), {("skill:1:2", "approved", 0)})
            history.adopt(db, "engineering-team", NOW, 1, 2, "rollback", "Restore the original.")
            self.assertEqual(items(), {("skill:1:1", "approved", 1)})
            self.assertIn("withdrawn", apply(db, "operations", **WITHDRAW))
            self.assertFalse(items())
            self.assertTrue(skills.trial(db, "rpc", run(db, 1, "rpc"))["ok"])

    def test_withdrawn_input_cannot_back_a_run_or_adoption(self):
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            approved(db, proposal=dict(SHARE, field="lookup_speedup", steps=["max"], expected=10),
                     check=dict(CHECK, expected=9))
            job = test_org_economy.Economy().benchmark(db, NOW, 1)
            trial = run(db, 1, "rpc", refs=[str(job)], now=NOW+2)
            history.adopt_use(db, "rpc", NOW+2, trial, "max", "Used the peak.")

            def usage():
                row, = skills.team_versions(db, NOW+4)
                skills.team_usage(db, [row], NOW+4)
                return row["runs"], row["reusers"]

            self.assertEqual(usage(), (1, 1))
            note = db.execute("SELECT note FROM org_compute WHERE id=%s", (job,)).fetchone()[0]
            org_knowledge.withdraw(db, note, now=NOW+3)
            self.assertEqual(usage(), (0, 0))

    def test_stale_approval_or_examples_hide_the_version_until_recovered(self):
        with store.database(self.path, write=True) as db:
            approved(db)
            for change in ("UPDATE org_members SET parent_id='protocol' WHERE id='operations'",
                           "UPDATE org_skill_trials SET artifact='stale' WHERE phase='review'",
                           "UPDATE org_skill_versions SET steps='[\"max\"]'",
                           "DELETE FROM org_skill_decisions WHERE decision='promote_studio'"):
                with self.subTest(change=change):
                    db.execute("SAVEPOINT supported")
                    db.execute(change)
                    self.assertFalse(list(skills.team_versions(db, NOW)))
                    db.execute("ROLLBACK TO supported")
                    self.assertEqual(len(list(skills.team_versions(db, NOW))), 1)
