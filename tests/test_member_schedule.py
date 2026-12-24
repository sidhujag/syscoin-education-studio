"""Only the owner profile shows routine wake times and committed team checks."""
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_agenda, org_chat, org_checkins, org_store as store
from tests import historical_workspace_fixture as scripted
from tests.signed_service_fixture import SignedServiceHistory


class MemberSchedule(TestCase):
    def setUp(self):
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_control SET enabled=1")  # synthetic historical control row only

    def read(self, actor, offset=0):
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            return org_checkins.schedule(db,actor,self.f.now+offset)

    def test_missing_history_and_untimed_work_do_not_install_or_wake_anything(self):
        f = self.f
        expected = dict(member="auxpow",at=f.now,enabled=True,next_at=0)
        self.assertEqual(self.read("auxpow"),expected)
        for value in (org_agenda.STOPPED,org_agenda.STOPPED+1):
            f.update("UPDATE org_minds SET next_at=? WHERE id='auxpow'",value)
            self.assertEqual(self.read("auxpow"),dict(expected,next_at=None))
        f.update("DELETE FROM org_minds WHERE id='auxpow'")
        self.assertEqual(self.read("auxpow"),dict(expected,next_at=None))
        self.assertFalse(f.rows("SELECT 1 FROM sqlite_master WHERE name='org_checkins'"))
        self.assertEqual(f.usage()["calls"],0)

    def overview(self):
        f = self.f
        f.update("UPDATE org_minds SET last_at=?,next_at=?,review_at=?",f.now,f.now+store.DAY,f.now+2*store.DAY)
        f.now+=org_checkins.QUIET
        with store.database(f.path,write=True) as db:
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                charged,sent_at,finished_at) VALUES('coordinator',1,?,?, 'fixture','completed',1,?,?)""",
                (f.now-1,f.now+60,f.now-1,f.now)).lastrowid
            org_checkins.record(db,f.now,turn,"coordinator",dict(team_check=[
                dict(member_id=member) for member in ("engineering","marketing","community","developers")]))
        f.restart()

    def test_completed_overview_survives_stop_restart_and_expires_at_one_day(self):
        self.overview()
        f = self.f
        f.stop()
        expected = dict(member="engineering",at=f.now,enabled=False,next_at=scripted.NOW+store.DAY,
                        included=dict(manager="coordinator",at=f.now))
        self.assertEqual(self.read("engineering"),expected)
        self.assertEqual(self.read("coordinator"),dict(member="coordinator",at=f.now,enabled=False,
                         next_at=scripted.NOW+store.DAY,team=dict(reports=4,at=f.now)))
        self.assertNotIn("included",self.read("auxpow"))
        self.assertEqual(self.read("engineering",store.DAY-1)["included"],expected["included"])
        for offset in (-1,store.DAY):
            self.assertNotIn("included",self.read("engineering",offset))
            self.assertNotIn("team",self.read("coordinator",offset))
        self.assertEqual(f.usage()["calls"],1)

    def test_latest_inclusion_and_latest_team_are_independent_and_do_not_transfer(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            def check(manager,ago,reports,status="completed"):
                at = f.now-ago
                turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                    VALUES(?,1,?,?,'fixture',?,?)""",(manager,at,at+60,status,at)).lastrowid
                if reports:
                    org_checkins.record(db,at,turn,manager,dict(team_check=[dict(member_id=r) for r in reports]))
                else:
                    org_checkins.reserve(db,at,turn,manager)
            check("engineering",6,["protocol","engineering-team"])
            check("engineering",5,["engineering-team"])
            check("engineering",5,["engineering-team","protocol"])
            check("engineering",4,["engineering-team"])
            check("protocol",3,["auxpow"])
            check("engineering",2,["protocol","engineering-team"],"interrupted")
            check("engineering",1,[])
        self.assertEqual(self.read("engineering")["team"],dict(reports=1,at=f.now-4))
        self.assertEqual(self.read("protocol")["included"],dict(manager="engineering",at=f.now-5))
        self.assertEqual(self.read("protocol")["team"],dict(reports=1,at=f.now-3))
        self.assertEqual(self.read("auxpow")["included"],dict(manager="protocol",at=f.now-3))
        with store.database(f.path,write=True) as db:
            successor = store.retire(db,f.now,store.member(db,"protocol"),"New lead",True,owner=True)
        f.restart()
        self.assertIsNone(self.read("protocol"))
        self.assertNotIn("included",self.read("auxpow"))
        self.assertNotIn("team",self.read(successor))
        self.assertNotIn("included",self.read(successor))

    def test_current_independent_messages_do_not_project_old_model_wake_as_activity(self):
        import json
        from studio import cloud
        f=SignedServiceHistory(self)
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=? WHERE id=?",(f.now+1800,f.actor))
        response=cloud.Service.owner_action(f.service,"messages",{},f.actor)
        self.assertEqual(response.status_code,200)
        page=json.loads(response.body)
        self.assertNotIn("schedule",page)
        self.assertNotIn("schedule",page.get("preferences",{}))
        self.assertFalse(f.rows("SELECT 1 FROM org_turns"))
