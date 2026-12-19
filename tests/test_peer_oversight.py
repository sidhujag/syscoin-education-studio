"""Project progress and personal activity are independent on a manager's normal turn."""
from unittest import TestCase

from studio import org_checkins, org_projects, org_store as store
from tests import test_org_runtime as scripted


MANAGER, LEAD = "protocol", "auxpow"
QUIET = org_checkins.QUIET


class Oversight(TestCase):
    def setUp(self):
        self.f = f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET last_at=?,next_at=?,review_at=?",f.now,f.now+store.DAY,f.now+2*store.DAY)
        f.ask(MANAGER,"Please assign the guide.")
        goal = dict(action="create",id=0,title="Finality guide",body="Draw the sequence.",status="active",lead_id=LEAD)
        self.assertTrue(f.tick(project=goal,revisit_minutes=1440))
        self.assertTrue(f.tick(after=5,revisit_minutes=1440))
        self.assertEqual(f.sent[-1]["you"]["id"],LEAD)
        self.project = f.sent[-1]["projects"][0]["id"]
        self.progress = dict(action="update",id=self.project,title="",body="First diagram ready.",status="",lead_id="")

    def chat(self,at,**answer):
        f = self.f
        f.now = at
        # Keep other branches active so they have no independent overview due.
        f.update("UPDATE org_minds SET last_at=? WHERE id!=?",at-org_checkins.HOUR,LEAD)
        f.ask(LEAD,"What day is the staff lunch?")
        self.assertTrue(f.tick(report="Friday.",revisit_minutes=1440,**answer))
        self.assertEqual(f.sent[-1]["you"]["id"],LEAD)

    def check(self,at):
        f = self.f
        f.now = at
        f.ask(MANAGER,"What needs your attention?")
        self.assertTrue(f.tick(revisit_minutes=1440))
        self.assertEqual(f.sent[-1]["you"]["id"],MANAGER)
        return f.sent[-1].get("team_check",[])

    def test_unrelated_chat_cannot_hide_the_project_or_buy_a_check(self):
        f = self.f
        due = scripted.NOW+QUIET
        self.chat(due-60)
        with store.database(f.path) as db:
            self.assertFalse(org_checkins.prepare(db,store.member(db,MANAGER),due-1))
        self.assertFalse(f.tick(after=60))
        row, = self.check(due)
        self.assertEqual((row["member_id"],row["reason"],row["project_id"],row["since"]),
                         (LEAD,"quiet assignment",self.project,scripted.NOW))
        self.assertNotIn("staff lunch",str(row))
        self.assertEqual(f.one("SELECT extra FROM org_checkins")[0],0)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertEqual(f.usage()["calls"],4)

    def test_check_survives_restart_and_progress_starts_a_new_interval(self):
        f = self.f
        due = scripted.NOW+QUIET
        self.chat(due-60)
        self.assertTrue(self.check(due))
        f.restart()
        self.chat(due+QUIET-60)
        self.assertFalse(self.check(due+QUIET))
        updated = due+QUIET+10
        self.chat(updated,project=self.progress)
        self.assertNotIn(LEAD,[r["member_id"] for r in self.check(updated+QUIET-1)])
        self.chat(updated+QUIET+5)
        row, = self.check(updated+QUIET+10)
        self.assertEqual((row["project_id"],row["since"]),(self.project,updated))

    def test_progress_on_a_second_assignment_does_not_refresh_the_first(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            second = org_projects.apply(db,store.member(db,MANAGER),f.now+5,
                dict(action="create",id=0,title="Translations",body="Edit the copy.",status="active",lead_id=LEAD))
        self.chat(scripted.NOW+QUIET+10,project=dict(self.progress,id=second,body="Edited the copy."))
        row, = self.check(f.now+5)
        self.assertEqual(row["project_id"],self.project)
        self.assertEqual(f.sent[-1]["projects"][0]["id"],self.project)
        self.chat(f.now+QUIET)
        row, = self.check(f.now+5)
        self.assertEqual(row["project_id"],second)

    def test_quiet_assignment_is_shown_on_a_routine_turn(self):
        f = self.f
        due = scripted.NOW+QUIET
        self.chat(due-60)
        f.update("UPDATE org_minds SET next_at=? WHERE id=?",due,MANAGER)
        self.assertTrue(f.tick(after=60))
        self.assertEqual(f.sent[-1]["you"]["id"],MANAGER)
        self.assertEqual(f.sent[-1]["team_check"][0]["project_id"],self.project)
        self.assertEqual(f.one("SELECT extra FROM org_checkins")[0],0)
        self.assertFalse(f.tick(after=5))

    def test_activity_before_an_early_check_preserves_the_spare_call(self):
        f = self.f
        due = f.now+QUIET
        f.update("UPDATE org_minds SET last_at=? WHERE id!=?",due-org_checkins.HOUR,LEAD)
        self.assertTrue(f.tick(after=QUIET,before=lambda:f.update(
            "UPDATE org_minds SET last_at=? WHERE id=?",due,LEAD)))
        self.assertEqual(f.usage()["calls"],2)
        self.assertEqual(self.check(due+5)[0]["project_id"],self.project)

    def test_progress_during_a_routine_turn_cancels_obsolete_help(self):
        f = self.f
        due = scripted.NOW+QUIET
        self.chat(due-60)
        f.now = due
        f.ask(MANAGER,"What needs your attention?")
        def changed():
            with store.database(f.path,write=True) as db:
                org_projects.apply(db,store.member(db,LEAD),f.now,self.progress)
        self.assertTrue(f.tick(during=changed,messages=[scripted.mail(LEAD,"Do you need help?")]))
        self.assertEqual(f.sent[-1]["team_check"][0]["project_id"],self.project)
        self.assertEqual(f.usage()["calls"],4)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        with store.database(f.path) as db:
            self.assertFalse(org_checkins.prepare(db,store.member(db,MANAGER),due+5))
            self.assertNotIn("included",org_checkins.schedule(db,LEAD,due+5))
