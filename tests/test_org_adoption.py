"""Owner-reviewed experiments and anonymous support trends on synthetic local records."""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import audience, org_adoption, org_brain, org_cases, org_coding, org_signals
from studio import org_standalone, org_store, org_weekly
from tests import test_org_cases as cases, test_org_coding as coding, test_org_runtime as turns


NOW, WEEK = turns.NOW, org_weekly.WEEK
PRIVATE = "private-fixture-phrase"


class Outcomes(TestCase):
    def setUp(self):
        fixture = turns.OrganizationRuntime()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.db = self.enterContext(org_store.database(fixture.path, write=True))
        self.db.execute(audience.WEEKLY)
        self.addCleanup(fixture.request.assert_not_called)

    def read(self, now=NOW):
        result = org_adoption.snapshot(self.db, now)
        self.assertEqual(set(result), {"priority","why","next_action","measure","evidence"})
        self.assertLessEqual(len(result["evidence"]), 4)
        self.assertTrue(all(isinstance(line,str) and line for line in result["evidence"]))
        text = json.dumps(result, allow_nan=False)
        for fragment in (PRIVATE, "https://", "github:", "x:", "org_cases"):
            self.assertNotIn(fragment, text)
        self.assertLess(len(text), 1200)
        return result

    def create(self, at=NOW-3*WEEK, url=cases.ISSUE):
        data = dict(cases.BRIEF, action="case_create", title=PRIVATE, criteria=PRIVATE, url=url)
        return org_cases.act(self.db,at,data)["case_id"]

    def change(self, at, op, key=1, **fields):
        revision, = self.db.execute("SELECT revision FROM org_cases WHERE id=?", (key,)).fetchone()
        return org_cases.act(self.db,at,dict(action="case_update", case_id=key, revision=revision,
                                             operation=op, approved=True, **fields))

    def experiment(self, end, value=None, *, goal="successful_quickstarts", target=3, case=1, decision="review"):
        row = org_weekly.assign(self.db, end-WEEK, dict(case_id=case,goal=goal,target=target))
        org_weekly.review(self.db, end, dict(row, decision=decision, successful_quickstarts=value))

    def test_standalone_and_bootstrap_do_not_create_state_or_use_private_activity(self):
        with closing(sqlite3.connect(":memory:")) as blank:
            self.assertIsNone(org_adoption.snapshot(blank, NOW))
            blank.executescript(org_weekly.SCHEMA)
            self.assertIsNone(org_adoption.snapshot(blank, NOW))
        baseline = self.read()
        self.assertIn("quickstart", baseline["priority"])
        self.assertIn("seven days", baseline["measure"])
        self.assertEqual(baseline["evidence"], [])
        self.db.execute("INSERT INTO org_events(member_id,kind,title,body,created_at) VALUES(?,?,?,?,?)",
                        ("spanish-glossary","reading",PRIVATE,PRIVATE,NOW))
        self.assertEqual(self.read(), baseline)
        self.db.execute(f"PRAGMA application_id={org_standalone.APPLICATION_ID}")
        self.assertIsNone(org_adoption.snapshot(self.db,NOW))

    def test_zero_is_a_miss_and_a_second_miss_changes_the_recommendation(self):
        self.create()
        self.experiment(NOW-WEEK, 0, target=2)
        previous = self.read(NOW-WEEK)
        self.assertIn("0 vs ≥ 2 (missed)", previous["evidence"][0])
        self.assertIn("Revise", previous["priority"])
        self.experiment(NOW, 1)
        result = self.read()
        self.assertIn("different approach", result["priority"])
        self.assertIn("runnable example", result["next_action"])
        self.assertIn("1 vs ≥ 3 (missed)", result["evidence"][0])
        self.assertIn("prior 0 vs ≥ 2 (missed)", result["evidence"][0])
        self.experiment(NOW+WEEK, 3)
        repeated = self.read(NOW+WEEK)
        self.assertIn("(met)", repeated["evidence"][0])
        self.assertIn("unknown", repeated["why"])

    def test_owner_and_managers_share_the_same_priority_without_briefing_simulated_readers(self):
        self.create()
        self.experiment(NOW-WEEK, 1)
        self.experiment(NOW, 0)
        outcome = self.read()
        self.assertEqual(org_signals.snapshot(self.db,NOW)["weekly"]["adoption"], outcome)
        for key in ("coordinator","engineering","marketing","developers","community","protocol"):
            with self.subTest(member=key):
                context = org_brain.prepare(self.db,org_store.member(self.db,key),{},NOW)[0]
                self.assertEqual(context["shared_outcome"], outcome)
        for key in ("auxpow","spanish-glossary"):
            with self.subTest(member=key):
                context = org_brain.prepare(self.db,org_store.member(self.db,key),{},NOW)[0]
                self.assertNotIn("shared_outcome", context)
                self.assertNotIn(outcome["next_action"], str(context))

    def test_unknown_cancellation_and_live_experiment_do_not_invent_results(self):
        self.create()
        self.experiment(NOW-WEEK)
        saved = self.read(NOW-WEEK)
        self.assertIn("unmeasured", saved["evidence"][0])
        self.assertIn("measurement", saved["priority"])
        row = org_weekly.assign(self.db, NOW-WEEK, dict(case_id=1, goal="repeat_questions", target=0))
        self.assertIn("Track", self.read(NOW-1)["priority"])
        due = self.read()
        self.assertIn("Review", due["priority"])
        self.assertIn("≤ 0", due["measure"])
        self.assertEqual(due["evidence"], saved["evidence"])
        org_weekly.review(self.db, NOW, dict(row,decision="cancel"))
        self.assertEqual(self.read(), saved)

    def test_different_cases_do_not_create_a_false_streak(self):
        self.create()
        self.create(url=cases.POST)
        self.experiment(NOW-WEEK, 1)
        self.experiment(NOW, 1, case=2)
        result = self.read()
        self.assertNotIn("prior", result["evidence"][0])
        self.assertIn("Revise", result["priority"])

    def test_reader_results_are_frozen_and_never_combined_across_accounts(self):
        self.create()

        def report(end, account, n):
            day = datetime.fromtimestamp(end-org_store.DAY, timezone.utc).date().isoformat()
            audience._store(self.db,"Owner import","x",account,day,{"returning_readers":{"total":n}})

        report(NOW-WEEK, 1, 2)
        self.experiment(NOW-WEEK, goal="returning_readers")
        report(NOW, 2, 0)
        self.experiment(NOW, goal="returning_readers")
        report(NOW, 2, 99)
        result = self.read()
        self.assertIn("0 vs ≥ 3 (missed)", result["evidence"][0])
        self.assertNotIn("prior", result["evidence"][0])
        report(NOW+WEEK, 1, 2)
        report(NOW+WEEK, 2, 2)
        self.experiment(NOW+WEEK, goal="returning_readers")
        result = self.read(NOW+WEEK)
        self.assertIn("one reporting account", result["next_action"])
        self.assertNotIn("(met)", result["evidence"][0])

    def test_repeats_use_disjoint_windows_and_include_cases_that_started_earlier(self):
        self.create()
        for index, at in enumerate((NOW-2*WEEK, NOW-WEEK, NOW-WEEK+1, NOW, NOW+1), 1):
            self.change(at, "link", url=cases.ISSUE+f"#issuecomment-{index}")
        result = self.read()
        self.assertIn("repeats 1 → 2", result["evidence"][0])
        self.assertIn("repeat questions", result["priority"])
        self.experiment(NOW, goal="repeat_questions", target=2)
        self.assertIn("2 vs ≤ 2 (met)", self.read()["evidence"][0])

    def test_only_current_verified_replies_measure_intake_to_confirmation(self):
        for index, at, duration in ((1,NOW-WEEK,0), (2,NOW,90)):
            url = f"https://github.com/syscoin/syscoin/issues/{index}"
            self.create(at-duration,url)
            self.change(at,"draft",index,evidence=cases.EVIDENCE,draft=PRIVATE)
            self.change(at,"verify",index,url=url,reply_url=url+"#issuecomment-11",observed=PRIVATE)
        result = self.read()
        self.assertIn("reply delays", result["priority"])
        self.assertIn("1 at 0s → 1 at 90s", result["evidence"][-1])
        self.change(NOW, "reopen", 2, note=PRIVATE)
        self.assertIn("1 at 0s → none", self.read()["evidence"][-1])

    def test_unverified_reply_and_future_or_unlinked_events_are_not_observations(self):
        self.create(NOW-30)
        self.change(NOW, "draft", evidence=cases.EVIDENCE, draft=PRIVATE)
        self.change(NOW, "verify", url=cases.ISSUE, reply_url=cases.ISSUE+"#issuecomment-11", observed=PRIVATE)
        self.assertIn("none → 1 at 30s", self.read()["evidence"][-1])
        self.db.execute("UPDATE org_case_sources SET url=? WHERE kind='reply'", (PRIVATE,))
        self.assertNotIn("Verified replies", str(self.read()))
        self.assertEqual(self.read(NOW-WEEK)["evidence"], [])

    def test_zero_verifications_cannot_meet_a_zero_second_target(self):
        self.create()
        self.experiment(NOW, goal="response_seconds", target=0)
        self.assertIn("unmeasured", self.read()["evidence"][0])
        self.experiment(NOW+WEEK, goal="unresolved_deliveries", target=0)
        self.assertIn("0 vs ≤ 0 (met)", self.read(NOW+WEEK)["evidence"][0])

    def test_read_in_the_current_transaction_without_accessing_private_fields(self):
        self.create(NOW)
        self.experiment(NOW+WEEK, 4)

        def restrict(operation, table, column, *unused):
            if operation==sqlite3.SQLITE_READ and column in ("title","body","draft","criteria","next_action"):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.db.set_authorizer(restrict)
        self.db.execute("PRAGMA query_only=ON")
        changes = self.db.total_changes
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected connection")):
            self.assertEqual(self.read(NOW+WEEK), self.read(NOW+WEEK))
        self.assertEqual(self.db.total_changes, changes)
        self.assertTrue(self.db.in_transaction)


class PullRequests(TestCase):
    def test_current_open_pr_and_local_acceptance_do_not_prove_user_success(self):
        r = coding.Assignments()
        self.addCleanup(r.doCleanups)
        r.setUp()

        def read():
            with org_store.database(r.path) as db:
                result = org_adoption.snapshot(db, r.clock)
            for value in (coding.ISSUE, coding.REPO, "https://", "diff --git"):
                self.assertNotIn(value, json.dumps(result))
            return result

        r.send(**dict(r.request,submit_pr=True))
        self.assertFalse(read()["evidence"])
        r.tick()
        opened = read()
        self.assertIn("user outcome", opened["priority"])
        self.assertIn("1 passed local tests · 0 accepted locally", opened["evidence"][0])
        r.review("accept")
        r.restart()
        self.assertIn("1 accepted locally", read()["evidence"][0])
        org_coding.register(r.path, r.source, coding.REPO, allow_pr=False)
        self.assertFalse(read()["evidence"])
        r.submit.assert_called_once()
