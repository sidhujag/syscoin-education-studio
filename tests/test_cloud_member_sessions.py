"""Funding follows the authenticated worker even on a shared team. Offline, scripted only."""
from contextlib import nullcontext
from types import SimpleNamespace as N
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from studio import cloud_agents, cloud_background, cloud_browser, cloud_sponsor, cloud_voice
from studio import org_coding, org_store as store
from tests import test_meet_receipts as meet, test_session_budgets as budgets


class HostedMembers(TestCase):
    def setUp(self):
        f=self.f=budgets.TeamLimits()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service=f.service
        self.service.config.deployment="local"
        self.loader=self.service.vault.for_sector=Mock(return_value="synthetic-route")
        self.select=self.enterContext(patch.object(cloud_sponsor,"credential",wraps=cloud_sponsor.credential))

    def members(self):
        return [call.args[0] for call in self.select.call_args_list]

    def replace(self,actor="rpc"):
        with self.f.db() as db:
            return store.retire(db,self.f.f.now,store.member(db,actor),"Seat changed",True,owner=True)

    def test_sessions_charge_the_claimed_member_and_clean_up_under_the_original_member(self):
        f=self.f
        f.configure()
        f.stage()
        self.assertTrue(f.tick())
        successor=self.replace()
        self.assertTrue(f.tick())
        self.assertEqual(f.events,["agent.session.input.cancel"])
        f.remote.status="idle"
        f.remote.spend_control.consumed=7
        self.assertTrue(f.tick())
        self.assertEqual(tuple(f.f.one("SELECT state,spent,answer FROM org_sessions")),("cancelled",7,""))
        original=cloud_sponsor.Member("rpc","engineering")
        self.assertEqual(self.members(),[original]*3)
        f.stage(successor)
        # A replacement gets a distinct remote response, even on the same shared route.
        def create(**body):
            remote=f.create(**body)
            remote.id="session_2"
            for item in remote.agent.tools:
                item.store_id=item.type+"_2"
            return remote
        f.api.create=create
        self.assertTrue(f.tick())
        self.assertEqual(self.members()[-1],cloud_sponsor.Member(successor,"engineering"))
        self.assertEqual([c.args[0] for c in self.loader.call_args_list],["engineering"]*4)
        self.assertNotIn("synthetic-route",str(f.requests))

    def test_a_different_member_of_the_same_team_cannot_inherit_a_turn(self):
        f=self.f
        f.configure()
        f.stage()
        f.f.update("UPDATE org_sessions SET actor='auxpow'")
        self.assertFalse(f.tick())
        self.loader.assert_not_called()
        self.assertEqual(f.requests,[])

    def test_browser_approval_uses_the_task_owner_and_accepts_no_identity_from_the_form(self):
        data=self.f.site_request()
        with self.assertRaises(ValueError):
            cloud_browser.respond(self.service,dict(data,actor="rpc"))
        self.assertTrue(cloud_browser.respond(self.service,data)["accepted"])
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.assertEqual(self.members(),[cloud_sponsor.Member("operations","engineering")]*3)
        self.assertEqual(len(self.f.events),1)

    def test_browser_checks_rotation_before_reading_the_remote_session(self):
        data=self.f.site_request()
        self.f.revision+=1
        self.f.api.retrieve=Mock()
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.f.api.retrieve.assert_not_called()
        self.assertFalse(self.f.events)

    def test_browser_cannot_submit_after_the_member_leaves(self):
        data=self.f.site_request()
        def retrieve(session):
            self.replace("operations")
            return self.f.remote
        self.f.api.retrieve=retrieve
        with self.assertRaises(store.Conflict):
            cloud_browser.respond(self.service,data)
        self.assertFalse(self.f.events)

    def test_live_call_uses_the_opening_ticket_then_rechecks_authority_before_send(self):
        reply=N(transport=N(type="webrtc",sdp="v=0"),session=N(id="live"))
        client=N(create=Mock(return_value=reply))
        offer=dict(action="start",member="rpc",ticket="private-live-offer-0001",
                   confirm=True,sdp="v=0\r\nm=audio 9")
        with patch.object(cloud_voice,"sdk",return_value=nullcontext(client)),patch("time.time",return_value=self.f.f.now):
            cloud_voice.start(self.service,offer)
            cloud_voice.end(self.service,offer["ticket"])
            # Retirement while loading the route cannot start a second paid call.
            self.loader.side_effect=lambda sector:self.replace("auxpow") and "synthetic-route"
            with self.assertRaises(RuntimeError):
                cloud_voice.start(self.service,dict(offer,member="auxpow",ticket="private-live-offer-0002"))
        self.assertEqual(self.members(),[cloud_sponsor.Member(a,"engineering") for a in ("rpc","auxpow")])
        self.assertEqual(client.create.call_count,1)
        self.assertNotIn("synthetic-route",str(client.create.call_args))
        self.assertEqual([r[0] for r in self.f.f.rows("SELECT status FROM org_calls ORDER BY id")],
                         ["ended","interrupted"])

    def test_background_poll_and_retired_cancel_keep_the_original_engineer(self):
        now=self.f.f.now
        with self.f.db() as db:
            case=org_coding._new_case(db,now,{"request_id":"demo"},"Check a demo.","engineering-team")
            db.execute("INSERT INTO org_repositories VALUES ('demo','','','base','main',0,'pin','')")
            epoch=store.settings(db)["epoch"]
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,charged)
                 VALUES('rpc',?,?,?,'fixture','working',1)""",(epoch,now,now+300)).lastrowid
            job=db.execute("""INSERT INTO org_coding(case_id,revision,lead,engineer_id,epoch,repo,registration,
                 base,target,branch,description,submit_pr,request_id,status,detail,updated_at,turn_id,lease,deadline)
                 VALUES(?,1,'engineering-team','rpc',?,'demo','pin','base','main','test','Issue',0,'demo',
                 'working','',?,?,'lease',?)""",(case["id"],epoch,now,turn,now+300)).lastrowid
            cloud_background.enable(db,job)
            db.execute("""INSERT INTO org_response_steps(turn,job,attempt,ordinal,digest,spec,route_revision,
                 deadline,due,status,remote) VALUES(?,?,1,1,'digest','{}',1,?,?,'poll','resp_demo')""",
                 (turn,job,now+300,now))
        def raw(status):
            body=dict(id="resp_demo",status=status,usage=dict(input_tokens=32,output_tokens=0))
            return N(http_response=N(status_code=200,headers={},content=store.compact(body).encode()))
        calls=N(retrieve=Mock(return_value=raw("in_progress")),cancel=Mock(return_value=raw("cancelled")))
        client=N(responses=N(with_raw_response=calls))
        with patch.object(cloud_agents,"client_for",return_value=nullcontext(client)):
            self.assertTrue(cloud_background.tick(self.service,lambda:now))
            self.replace()
            self.assertTrue(cloud_background.tick(self.service,lambda:now))
        calls.retrieve.assert_called_once_with("resp_demo")
        calls.cancel.assert_called_once_with("resp_demo")
        self.assertEqual(self.members(),[cloud_sponsor.Member("rpc","engineering")]*2)
        self.assertEqual(tuple(self.f.f.one("SELECT status,input_tokens FROM org_turns WHERE id=?",turn)),
                         ("interrupted",32))


class MeetMember(IsolatedAsyncioTestCase):
    async def test_funding_uses_the_admitted_member_and_retirement_still_settles(self):
        with patch.object(cloud_sponsor,"credential",wraps=cloud_sponsor.credential) as select:
            self.assertEqual(await meet.Departures.simulate(self,"retire",seconds=11),("ended",11,0,0))
        self.assertEqual([c.args[0] for c in select.call_args_list],[cloud_sponsor.Member("auxpow","engineering")])
