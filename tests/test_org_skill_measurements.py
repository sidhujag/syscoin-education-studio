"""Race real Studio decisions with a scripted worker before send and during inference."""
from unittest import TestCase

from studio import org_skills as skills, org_store as store
from tests import test_org_runtime as runtime, test_org_shared_skills as shared
from tests.test_org_skills import action, apply, PUBLIC


QUESTION = "What does the last measurement show?"
STALE = "The previous version is still available for this team."


class SkillInputs(TestCase):
    def worker(self, *, pending=False, run=False):
        f = runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            if pending:
                self.assertIn("awaits",apply(db,"operations",**shared.SHARE))
            else:
                shared.approved(db)
        if run:
            f.ask("marketing",shared.TOPIC)
            self.assertTrue(f.tick(after=20,skill=action(action="run",id=1,revision=1,refs=PUBLIC)))
        f.restart()
        return f

    def change(self, f, actor, decision):
        with store.database(f.path,write=True) as db:
            skills.adopt(db,actor,f.now,1,2 if decision=="promote" else 1,decision,"Scope changed.")

    def interrupted(self, f, who, question, change, *, when="during"):
        message = f.ask(who,question)
        sent = len(f.sent)
        self.assertTrue(f.tick(after=20,report=STALE,memory=STALE,**{when:change}))
        charged = int(when=="during")
        self.assertEqual(len(f.sent)-sent,charged)
        self.assertEqual(tuple(f.one("SELECT member_id,status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         (who,"interrupted",charged))
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE body=?",STALE))
        self.assertFalse(f.rows("SELECT 1 FROM org_notes WHERE body=?",STALE))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message))
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",message)[0],1)
        return message

    def test_stale_measurement_alone_holds_answer_until_cold_retry(self):
        for when in ("before","during"):
            for decision in ("withdraw_studio","rollback","promote"):
                with self.subTest(when=when,decision=decision):
                    f = self.worker(run=True)
                    with store.database(f.path,write=True) as db:
                        shown, = skills.recent(db,"marketing",f.now)
                        if decision=="promote":
                            proposal = dict(shared.SHARE,action="propose",id=1,revision=1,steps=["spread"])
                            self.assertIn("awaits",apply(db,"operations",f.now,**proposal))
                            check = dict(shared.CHECK,revision=2,expected=6)
                            self.assertIn("passed",apply(db,"engineering-team",f.now,**check))
                    reviewer = "operations" if decision=="withdraw_studio" else "engineering-team"
                    message = self.interrupted(f,"marketing",QUESTION,
                                               lambda: self.change(f,reviewer,decision),when=when)
                    if when=="during":
                        self.assertNotIn("skills",f.sent[-1])
                        self.assertEqual(f.sent[-1]["skill_measurements"],[shown])
                    f.restart()
                    self.assertTrue(f.tick(after=301,report="No current measurement."))
                    self.assertNotIn("skill_measurements",f.sent[-1])
                    self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",message)[0],0)
                    self.assertEqual(len(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message)),1)

    def test_catalogue_without_a_run_rechecks_sharing(self):
        for when in ("before","during"):
            with self.subTest(when=when):
                f = self.worker()
                self.interrupted(f,"marketing",shared.TOPIC,
                                 lambda: self.change(f,"operations","withdraw_studio"),when=when)
                if when=="during":
                    self.assertNotIn("skill_measurements",f.sent[-1])
                    self.assertEqual(f.sent[-1]["skills"][0]["scope"],"studio")

    def test_author_sees_sharing_withdrawn_by_manager(self):
        f = self.worker()
        self.interrupted(f,"operations",QUESTION,lambda: self.change(f,"engineering-team","withdraw_studio"))
        self.assertEqual(f.sent[-1]["my_skills"][0]["sharing"],"studio")

    def test_withdrawn_review_without_any_measurement_suppresses_stale_claim(self):
        f = self.worker(pending=True)
        self.interrupted(f,"engineering-team",QUESTION,lambda: self.change(f,"operations","withdraw_studio"))
        self.assertEqual(f.sent[-1]["skill_review"][0]["decision"],"test or reject")
        self.assertNotIn("skill_measurements",f.sent[-1])

    def test_newer_runs_can_displace_a_still_valid_measurement(self):
        f = self.worker(run=True)

        def append():
            with store.database(f.path,write=True) as db:
                for _ in range(65):
                    skills.call(db,"marketing",f.now,1,1,PUBLIC)

        message = f.ask("marketing",QUESTION)
        self.assertTrue(f.tick(after=20,during=append))
        shown, = f.sent[-1]["skill_measurements"]
        with store.database(f.path) as db:
            self.assertNotIn(shown,skills.recent(db,"marketing",f.now))
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        self.assertEqual(len(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message)),1)

    def test_same_trial_id_with_an_intervening_rollback_is_stale(self):
        f = self.worker()
        self.interrupted(f,"engineering-team",QUESTION,lambda: self.change(f,"engineering-team","rollback"))
        packet = f.sent[-1]
        self.assertFalse({"skills","my_skills","skill_review"}.intersection(packet))
        before, = packet["skill_measurements"]
        with store.database(f.path) as db:
            after, = skills.recent(db,"engineering-team",f.now)
        self.assertEqual(before["trial_id"],after["trial_id"])
        self.assertTrue(before["active"])
        self.assertFalse(after["active"])

    def test_external_withdrawal_does_not_revoke_the_team_calculation(self):
        f = self.worker()
        with store.database(f.path,write=True) as db:
            skills.call(db,"rpc",f.now,1,1,PUBLIC)
        message = f.ask("rpc",shared.TOPIC)
        self.assertTrue(f.tick(during=lambda: self.change(f,"operations","withdraw_studio")))
        self.assertEqual(f.sent[-1]["skills"][0]["name"],shared.SHARE["name"])
        self.assertTrue(f.sent[-1]["skill_measurements"][0]["active"])
        self.assertEqual(len(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message)),1)
