"""Exact historical skill receipt selection without a hosted inference turn."""
from unittest import TestCase

from studio import org_skills as skills, org_store as store
from tests import numeric_history as history
from tests import historical_workspace_fixture as historical, test_org_shared_skills as shared
from tests.test_org_skills import apply, lookup_refs


QUESTION="What does the last measurement show?"


class SkillInputs(TestCase):
    def worker(self, *, pending=False, run=False):
        f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            if pending:
                self.assertIn("awaits",apply(db,"operations",**shared.SHARE))
            else:
                shared.approved(db)
            if run:
                history.call(db,"marketing",f.now,1,1,lookup_refs(db,"marketing"))
        f.restart()
        return f

    def offered(self,db,actor,now,question=QUESTION):
        context=dict(messages=[dict(body=question)])
        history.offer(db,store.member(db,actor),context,now)
        return context

    def test_stale_measurement_alone_is_held_after_withdrawal_rollback_or_promotion(self):
        for decision in ("withdraw_studio","rollback","promote"):
            with self.subTest(decision=decision):
                f=self.worker(run=True)
                with store.database(f.path,write=True) as db:
                    shown=self.offered(db,"marketing",f.now)
                    self.assertNotIn("skills",shown)
                    self.assertTrue(shown["skill_measurements"])
                    self.assertTrue(skills.offer_current(db,f.now,"marketing",shown))
                    if decision=="promote":
                        proposal=dict(shared.SHARE,action="propose",id=1,revision=1,steps=["spread"])
                        self.assertIn("awaits",apply(db,"operations",f.now,**proposal))
                        self.assertIn("passed",apply(db,"engineering-team",f.now,
                                                     **dict(shared.CHECK,revision=2,expected=6)))
                    reviewer="operations" if decision=="withdraw_studio" else "engineering-team"
                    history.adopt(db,reviewer,f.now,1,2 if decision=="promote" else 1,decision,"Scope changed.")
                    self.assertFalse(skills.offer_current(db,f.now,"marketing",shown))
                f.restart()
                with store.database(f.path) as db:
                    self.assertNotIn("skill_measurements",self.offered(db,"marketing",f.now))

    def test_catalogue_without_run_rechecks_sharing(self):
        f=self.worker()
        with store.database(f.path,write=True) as db:
            shown=self.offered(db,"marketing",f.now,shared.TOPIC)
            self.assertNotIn("skill_measurements",shown)
            self.assertEqual(shown["skills"][0]["scope"],"studio")
            history.adopt(db,"operations",f.now,1,1,"withdraw_studio","Scope changed.")
            self.assertFalse(skills.offer_current(db,f.now,"marketing",shown))

    def test_author_sees_sharing_withdrawn_by_manager(self):
        f=self.worker()
        with store.database(f.path,write=True) as db:
            shown=self.offered(db,"operations",f.now)
            self.assertEqual(shown["my_skills"][0]["sharing"],"studio")
            history.adopt(db,"engineering-team",f.now,1,1,"withdraw_studio","Scope changed.")
            self.assertFalse(skills.offer_current(db,f.now,"operations",shown))

    def test_withdrawn_review_without_measurement_suppresses_stale_claim(self):
        f=self.worker(pending=True)
        with store.database(f.path,write=True) as db:
            shown=self.offered(db,"engineering-team",f.now)
            self.assertEqual(shown["skill_review"][0]["decision"],"test or reject")
            self.assertNotIn("skill_measurements",shown)
            history.adopt(db,"operations",f.now,1,1,"withdraw_studio","Scope changed.")
            self.assertFalse(skills.offer_current(db,f.now,"engineering-team",shown))

    def test_newer_runs_can_displace_a_still_valid_measurement(self):
        f=self.worker(run=True)
        with store.database(f.path,write=True) as db:
            shown=self.offered(db,"marketing",f.now)
            prior,=shown["skill_measurements"]
            for _ in range(65):
                history.call(db,"marketing",f.now,1,1,lookup_refs(db,"marketing"))
            self.assertNotIn(prior,skills.recent(db,"marketing",f.now))
            self.assertTrue(skills.offer_current(db,f.now,"marketing",shown))

    def test_same_trial_id_with_intervening_rollback_is_stale(self):
        f=self.worker()
        with store.database(f.path,write=True) as db:
            shown=self.offered(db,"engineering-team",f.now)
            before,=shown["skill_measurements"]
            history.adopt(db,"engineering-team",f.now,1,1,"rollback","Scope changed.")
            after,=skills.recent(db,"engineering-team",f.now)
            self.assertEqual(before["trial_id"],after["trial_id"])
            self.assertTrue(before["active"])
            self.assertFalse(after["active"])
            self.assertFalse(skills.offer_current(db,f.now,"engineering-team",shown))

    def test_external_withdrawal_does_not_revoke_team_calculation(self):
        f=self.worker()
        with store.database(f.path,write=True) as db:
            history.call(db,"rpc",f.now,1,1,lookup_refs(db,"rpc"))
            shown=self.offered(db,"rpc",f.now,shared.TOPIC)
            self.assertEqual(shown["skills"][0]["name"],shared.SHARE["name"])
            self.assertTrue(shown["skill_measurements"][0]["active"])
            history.adopt(db,"operations",f.now,1,1,"withdraw_studio","Scope changed.")
            self.assertTrue(skills.offer_current(db,f.now,"rpc",shown))
