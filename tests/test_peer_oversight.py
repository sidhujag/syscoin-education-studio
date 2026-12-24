"""Historical check-in projection and exact project progress; no paid scheduler."""
from unittest import TestCase

from studio import org_checkins, org_projects, org_reviews, org_store as store
from tests import historical_workspace_fixture as historical


MANAGER, LEAD = "protocol", "auxpow"
QUIET = org_checkins.QUIET


class Oversight(TestCase):
    def setUp(self):
        self.f=f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            org_reviews.install(db)
            db.execute("UPDATE org_minds SET last_at=?,next_at=?,review_at=?",(f.now,f.now+store.DAY,f.now+2*store.DAY))
            self.project=org_projects.apply(db,store.member(db,MANAGER),f.now,
                dict(action="create",id=0,title="Finality guide",body="Draw the sequence.",
                     status="active",lead_id=LEAD))

    def chat(self,at):
        self.f.update("UPDATE org_minds SET last_at=?",at)
        self.f.now=at
        self.f.ask(LEAD,"What day is the staff lunch?")

    def check(self,at):
        with store.database(self.f.path) as db:
            return org_checkins.prepare(db,store.member(db,MANAGER),at)

    def progress(self,at,project=None):
        with store.database(self.f.path,write=True) as db:
            org_projects.apply(db,store.member(db,LEAD),at,
                dict(action="update",id=project or self.project,title="",body="First diagram ready.",
                     status="",lead_id=""))

    def record(self,at,page):
        with store.database(self.f.path,write=True) as db:
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                                VALUES(?,1,?,?,'fixture','completed',?)""",(MANAGER,at,at+60,at)).lastrowid
            org_checkins.record(db,at,turn,MANAGER,dict(team_check=page))

    def test_unrelated_chat_cannot_hide_the_project_or_buy_a_check(self):
        due=historical.NOW+QUIET
        self.chat(due-60)
        self.assertFalse(self.check(due-1))
        row,=self.check(due)
        self.assertEqual((row["member_id"],row["reason"],row["project_id"],row["since"]),
                         (LEAD,"quiet assignment",self.project,historical.NOW))
        self.assertNotIn("staff lunch",str(row))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))

    def test_recorded_check_survives_restart_and_progress_starts_new_interval(self):
        due=historical.NOW+QUIET
        self.chat(due-60)
        page=self.check(due)
        self.assertTrue(page)
        self.record(due,page)
        self.f.restart()
        self.chat(due+QUIET-60)
        self.assertFalse(self.check(due+QUIET))
        updated=due+QUIET+10
        self.progress(updated)
        self.chat(updated+QUIET-1)
        self.assertFalse(self.check(updated+QUIET-1))
        row,=self.check(updated+QUIET+1)
        self.assertEqual((row["project_id"],row["since"]),(self.project,updated))

    def test_progress_on_second_assignment_does_not_refresh_first(self):
        with store.database(self.f.path,write=True) as db:
            second=org_projects.apply(db,store.member(db,MANAGER),historical.NOW+5,
                    dict(action="create",id=0,title="Translations",body="Edit copy.",
                         status="active",lead_id=LEAD))
        due=historical.NOW+QUIET+10
        self.chat(due)
        self.progress(due,second)
        row,=self.check(due+5)
        self.assertEqual(row["project_id"],self.project)
        self.record(due+5,[row])
        self.chat(due+QUIET)
        row,=self.check(due+QUIET+5)
        self.assertEqual(row["project_id"],second)

    def test_progress_invalidates_exact_old_check_before_recording(self):
        due=historical.NOW+QUIET
        self.chat(due-60)
        page=self.check(due)
        self.assertEqual(page[0]["project_id"],self.project)
        self.progress(due)
        with store.database(self.f.path) as db:
            self.assertFalse(org_checkins.current(db,due,MANAGER,dict(team_check=page)))
            self.assertFalse(org_checkins.prepare(db,store.member(db,MANAGER),due+5))
            self.assertNotIn("included",org_checkins.schedule(db,LEAD,due+5))
