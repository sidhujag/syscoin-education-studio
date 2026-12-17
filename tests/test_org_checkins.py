"""Operational check-ins use ordinary capacity. No automated status round-robin."""
from unittest import TestCase

from studio import cloud_view, org_checkins, org_store as store
from tests import test_org_runtime as scripted

H = 3600


class Support(TestCase):
    def setUp(self):
        self.f = f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET last_at=?,next_at=?,review_at=?",f.now,f.now+24*H,f.now+48*H)

    def blocked(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"spanish-examples","blocked","Waiting for material","The transcript is missing.")
            for i in range(7):
                row=(i+1,"community-spanish","community-spanish","spanish-examples" if i==0 else "community-spanish")
                db.execute("""INSERT INTO org_projects(id,proposer_id,manager_id,lead_id,title,body,
                    status,created_at,updated_at,last_update) VALUES(?,?,?,?,?,?,'active',?,?,?)""",
                    (*row,f"Guide {i}","Publish a short guide",f.now,f.now,i+1))
                db.execute("""INSERT INTO org_project_updates(project_id,member_id,kind,title,body,status,
                    manager_id,lead_id,created_at) VALUES(?,?,'update',?,?,'active',?,?,?)""",
                    (i+1,row[3],f"Guide {i}","Needs a transcript" if i==0 else "In progress",row[2],row[3],f.now))
            db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                       VALUES('community-spanish','Wait for the corrections',?,0)""",(f.now+24*H,))

    def test_idle_overview_uses_one_spare_turn_and_preserves_the_regular_schedule(self):
        f=self.f
        self.assertFalse(f.tick(after=6*H-1))
        self.assertTrue(f.tick(after=1))
        self.assertEqual(f.sent[-1]["you"]["id"],"coordinator")
        self.assertEqual({r["member_id"] for r in f.sent[-1]["team_check"]},
                         {"engineering","community","marketing","developers"})
        self.assertFalse(f.sent[-1]["review_due"])
        self.assertEqual(tuple(f.one("SELECT next_at,review_at FROM org_minds WHERE id='coordinator'")),
                         (scripted.NOW+24*H,scripted.NOW+48*H))
        f.restart()
        self.assertFalse(f.tick(after=H))
        self.assertEqual(f.one("SELECT count(*) FROM org_assessments")[0],0)
        self.assertEqual(f.usage()["calls"],1)

    def test_staggered_teams_get_one_overview_and_quiet_descendants_roll_up(self):
        f=self.f
        f.update("UPDATE org_minds SET last_at=last_at+30 WHERE id IN ('engineering','developers','community')")
        self.assertTrue(f.tick(after=6*H))
        overview=f.sent[-1]["team_check"]
        self.assertEqual(f.sent[-1]["you"]["id"],"coordinator")
        community=next(item for item in overview if item["member_id"]=="community")
        self.assertEqual(community["reason"],"branch overview")
        self.assertGreater(community["branch"]["quiet"],0)
        self.assertNotIn("spanish-examples",str(overview))
        f.restart()
        self.assertFalse(f.tick(after=300))
        self.assertFalse(f.tick(after=3*H))
        self.assertEqual(f.usage()["calls"],1)

    def test_preparation_must_still_match_all_reports(self):
        f=self.f
        self.blocked()
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"spanish-glossary","blocked","Other need","Another missing file.")
        self.assertTrue(f.tick(after=H,before=lambda:f.update(
            "UPDATE org_minds SET last_at=? WHERE id='spanish-examples'",f.now)))
        self.assertEqual(f.usage()["calls"],0)
        self.assertFalse(f.sent)
        f.restart()
        self.assertFalse(f.tick(after=299))
        self.assertTrue(f.tick(after=1))
        self.assertEqual([x["member_id"] for x in f.sent[-1]["team_check"]],["spanish-glossary"])
        self.assertEqual(f.usage()["calls"],1)

    def test_resolution_during_inference_preserves_usage_but_cancels_obsolete_followup(self):
        f=self.f
        self.blocked()
        self.assertTrue(f.tick(after=H,during=lambda:f.update(
            "UPDATE org_minds SET last_at=? WHERE id='spanish-examples'",f.now),
            messages=[scripted.mail("spanish-examples","Do you need help finding the transcript?")]))
        self.assertEqual(f.usage()["calls"],1)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        f.restart()
        self.assertFalse(f.tick(after=5))

    def test_search_continuation_remains_one_operational_check(self):
        self.search_check(False)

    def test_resolved_before_continuation_costs_only_the_confirmed_lookup(self):
        self.search_check(True)

    def search_check(self,resolved):
        from unittest.mock import Mock
        from studio.cloud_provider import Provider
        from studio.cloud_tools import Search
        f=self.f
        self.blocked()
        def respond(*args,**kw):
            if "continuation" in kw:
                if resolved:
                    f.update("UPDATE org_minds SET last_at=? WHERE id='spanish-examples'",f.now)
                return f.provider(*args,**kw)
            self.assertTrue(kw.get("lookup"))
            kw["before_send"]()
            return Search("Example","call_example",[]),scripted.USAGE
        provider=Mock(spec=Provider)
        provider.routed.return_value=respond
        f.swarm.org_api_request=provider
        f.swarm.org_cloud_engineering=True
        self.assertTrue(f.tick(after=H))
        self.assertEqual(f.usage()["calls"],1 if resolved else 2)
        self.assertFalse(f.rows("SELECT * FROM org_pending_sends"))
        self.assertEqual(len(f.sent),0 if resolved else 1)
        self.assertEqual(tuple(f.one("SELECT extra,turn FROM org_checkins")),(1,2))
        self.assertEqual(f.one("SELECT next_at FROM org_minds WHERE id='community-spanish'")[0],scripted.NOW+24*H)
        f.restart()
        self.assertFalse(f.tick(after=H))

    def test_later_assignment_cannot_be_named_as_the_cause_of_an_older_blocker(self):
        f=self.f
        self.blocked()
        f.update("UPDATE org_projects SET lead_id='spanish-examples',created_at=?,updated_at=? WHERE id=7",
                 f.now+60,f.now+60)
        self.assertTrue(f.tick(after=H))
        self.assertEqual(f.sent[-1]["team_check"][0]["project_id"],1)

    def test_blocker_reaches_the_right_manager_when_older_than_the_top_four_projects(self):
        f=self.f
        self.blocked()
        self.assertTrue(f.tick(after=H,messages=[scripted.mail("spanish-examples","I can help with that transcript.")]))
        packet=f.sent[-1]
        self.assertEqual(packet["you"]["id"],"community-spanish")
        self.assertEqual(packet["team_check"][0]["reason"],"reported a blocker")
        self.assertEqual(packet["projects"][0]["id"],1)
        self.assertEqual(packet["projects"][0]["last_update"],"Needs a transcript")
        self.assertEqual(f.one("SELECT next_at FROM org_minds WHERE id='community-spanish'")[0],scripted.NOW+24*H)
        f.restart()
        self.assertTrue(f.tick(after=5,revisit_minutes=1440))
        self.assertEqual(f.sent[-1]["you"]["id"],"spanish-examples")
        self.assertNotIn("team_check",f.sent[-1])
        self.assertFalse(f.tick(after=H))
        self.assertEqual(f.usage()["calls"],2)
        self.assertFalse(f.rows("SELECT * FROM org_chat_groups"))

    def test_priority_owner_turn_wins_and_real_activity_is_owner_only(self):
        f=self.f
        f.now+=7*H
        f.ask("engineering","What are we missing?")
        self.assertTrue(f.tick())
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering")
        self.assertEqual(f.one("SELECT count(*) FROM org_checkins WHERE extra")[0],0)
        def card(owner):
            return next(m for m in cloud_view.snapshot(f.swarm,f.now,owner=owner)["members"] if m["id"]=="engineering")
        self.assertEqual(card(True)["last_turn"],f.now)
        self.assertNotIn("last_turn",card(False))
        self.assertIsNone(card(False)["last_at"])

    def test_stop_cooldown_current_activity_and_member_holds_are_respected(self):
        f=self.f
        self.blocked()
        f.now+=H
        with store.database(f.path,write=True) as db:
            from studio import org_dispatch
            org_dispatch.install(db)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                   VALUES('spanish-examples',0,0,0,'fixture','expired')""").lastrowid
            db.execute("INSERT INTO org_pending_sends(member_id,turn_id,follows_lookup) VALUES('spanish-examples',?,0)",(turn,))
        self.assertFalse(f.tick())
        f.update("DELETE FROM org_pending_sends")
        self.assertTrue(f.tick(before=lambda:f.update(
            "UPDATE org_minds SET last_at=? WHERE id='spanish-examples'",f.now)))
        self.assertEqual(f.usage()["calls"],0)
        self.assertFalse(f.sent)
        f.stop()
        self.assertFalse(f.tick(after=8*H))

    def test_low_capacity_and_nearby_manager_turn_never_buy_an_extra_check(self):
        f=self.f
        self.blocked()
        f.now+=H
        with store.database(f.path) as db:
            ctl=dict(store.settings(db))
            self.assertIsNone(org_checkins.candidate(db,f.now,ctl,ctl["budget"]-1))
            self.assertIsNone(org_checkins.candidate(db,f.now,dict(ctl,budget=12),0))
        f.update("UPDATE org_minds SET next_at=? WHERE id='community-spanish'",f.now+15)
        self.assertFalse(f.tick())
        self.assertTrue(f.tick(after=15))
        self.assertIn("team_check",f.sent[0])
        self.assertEqual(f.one("SELECT extra FROM org_checkins")[0],0)
