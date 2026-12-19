"""Optional, scope-bound oversight on a normal hosted turn. No live CPU runner."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, org_arrivals, org_peer_compute as cpu, org_peer_resources as resources
from studio import org_peer_review as review
from studio import org_store as store
from tests import test_org_runtime as runtime, test_peer_compute as fixture
from tests.test_peer_turns import NEED


REVOKE = dict(target="grant:1",reason="Outside the shared objective")
RESTRICT = dict(target="event:1",reason="Excessive use")


class Review(TestCase):
    def setUp(self):
        self.f = f = runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with self.write() as db:
            self.member = fixture.prepare(db,f.now)

    def write(self):
        return store.database(self.f.path,write=True)

    def grant(self,*,limit=4):
        with self.write() as db:
            fixture.sample(db,self.f.now)
            fixture.authorize(db,self.f.now,limit=limit)
            self.member.submit(db,self.f.now)

    def signed(self,db,member,action,**data):
        fields = member.sign(action=action,**data)
        fields.pop("signature")
        request = agent_arrival._signed(member.key,b"request",dict(fields,action="resource"))
        reply = org_arrivals.exchange(db,self.f.now,request,handler=True,deployment="fixture")
        return agent_arrival._verify(member.workspace,b"reply",reply)["result"]

    def search(self,purpose):
        with self.write() as db:
            catalog = self.signed(db,self.member,"catalog")
            return self.signed(db,self.member,"knowledge",grant=catalog["resources"]["knowledge"],
                               purpose=purpose,query="Unrelated query text",ids=[])

    def ordinary(self,actor="protocol",**answer):
        f = self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        f.update("UPDATE org_minds SET next_at=0 WHERE id=?",actor)
        self.assertTrue(f.tick(after=10,**answer))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        return f.sent[-1]

    def test_completed_trial_is_visible_only_up_its_chain_without_raw_material(self):
        self.grant(limit=1)
        with self.write() as db:
            task = cpu.claim(db,self.f.now,fixture.SLOT,1,fixture.IMAGE,deployment="fixture")
            self.assertTrue(cpu.preflight(db,self.f.now,fixture.SLOT,1,task,deployment="fixture"))
            self.assertTrue(cpu.finish(db,self.f.now,fixture.SLOT,1,task,"[8172624]"))
            for actor in ("protocol","engineering","coordinator"):
                grant, = review.notice(db,actor,self.f.now)["grants"]
                self.assertEqual((grant["state"],grant["completed"]),("exhausted",1))
                self.assertEqual(grant["job"]["purpose"],fixture.PURPOSE)
                self.assertEqual(grant["job"]["state"],"completed")
            for actor in ("auxpow","rpc","marketing"):
                self.assertFalse(review.notice(db,actor,self.f.now))
        packet = self.ordinary(peer_restriction=None)
        self.assertEqual(packet["shared_review"]["grants"],[grant])
        for private in ("8172624",fixture.PROGRAM,self.member.identity,self.member.reference,
                        self.member.workspace,"public_key","signature","proof"):
            self.assertNotIn(private,str(packet["shared_review"]))
        self.assertFalse(self.f.tick(after=1))
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)

    def test_signed_search_can_be_restricted_without_revoking_same_numbered_cpu_grant(self):
        self.grant()
        self.assertEqual(self.search("Review the checklist.")["use"],1)
        packet = self.ordinary(peer_restriction=RESTRICT)
        event, = packet["shared_review"]["events"]
        self.assertEqual((event["actor"],event["resource"],event["purpose"]),
                         ("auxpow","knowledge","Review the checklist."))
        self.assertNotIn("Unrelated query text",str(packet))
        self.assertNotIn(self.member.reference,str(packet))
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)
        self.f.restart()
        with self.write() as db:
            rights = self.signed(db,self.member,"catalog")["resources"]
            self.assertNotIn("knowledge",rights)
            self.assertIn("tools",rights)
        self.assertNotIn("events",self.ordinary("coordinator")["shared_review"])
        self.assertEqual(len(self.f.rows("SELECT id FROM org_peer_rulings")),1)
        self.assertEqual(self.f.usage()["calls"],2)

    def test_newer_use_does_not_inherit_older_review(self):
        self.search("Check missing sources.")
        self.ordinary(peer_restriction=RESTRICT,during=lambda:self.search("Check public examples."),peer=NEED)
        self.assertFalse(self.f.rows("SELECT id FROM org_peer_rulings"))
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE title='Shared restriction held'"))
        self.assertEqual(self.f.one("SELECT state FROM org_peer_entries")[0],"open")
        with self.write() as db:
            event, = review.notice(db,"protocol",self.f.now)["events"]
            self.assertEqual((event["id"],event["purpose"]),(2,"Check public examples."))

    def test_signed_manager_sees_its_branch_without_a_hosted_turn(self):
        with self.write() as db:
            manager = fixture.Applicant(db,self.f.now,"protocol")
            other = fixture.Applicant(db,self.f.now,"marketing")
        self.grant()
        self.search("Check the public glossary.")
        self.f.owner_action("stop")
        with self.write() as db:
            page = self.signed(db,manager,"notice")
            self.assertEqual(page,review.notice(db,"protocol",self.f.now))
            self.assertEqual(page["events"][0]["actor"],"auxpow")
            self.assertEqual(page["grants"][0]["job"]["purpose"],fixture.PURPOSE)
            self.assertFalse(self.signed(db,other,"notice"))
        self.assertEqual(self.f.usage()["calls"],0)

    def test_stressed_host_and_one_voluntary_restriction_without_repeat(self):
        self.grant()
        with self.write() as db:
            fixture.sample(db,self.f.now,load100=500,ram_available_mib=300)
        shared = self.ordinary("coordinator",peer_restriction=dict(REVOKE,reason="Capacity pressure"))
        pressure = shared["shared_review"]["grants"][0]["pressure"]
        self.assertIn("CPU",pressure)
        self.assertIn("memory",pressure)
        self.assertEqual(self.f.one("SELECT revoker FROM org_peer_cpu_grants")[0],"coordinator")
        self.assertEqual(self.f.one("SELECT state FROM org_peer_cpu_jobs")[0],"cancelled")
        self.f.restart()
        self.assertNotIn("shared_review",self.ordinary())
        self.assertNotIn("peer_restriction",self.f.request.call_args.args[3]["properties"])
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE title='Shared CPU grant revoked'")),1)
        self.assertEqual(self.f.usage()["calls"],2)

    def test_direct_request_staff_and_unrelated_branch_receive_no_review(self):
        self.grant()
        self.f.ask("protocol","How is the project going?")
        for actor in ("protocol","rpc","marketing"):
            self.assertNotIn("shared_review",self.ordinary(actor))
            self.assertNotIn("peer_restriction",self.f.request.call_args.args[3]["properties"])

    def test_strict_request_has_only_offered_target_and_no_program(self):
        from tests import test_cloud_provider as provider
        self.grant()
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0",self.f.now+86400)
        self.f.update("UPDATE org_minds SET next_at=0 WHERE id='protocol'")
        self.f.swarm.org_api_request = provider.api.Provider(lambda:"offline-fixture")
        result = dict(title="Compare",report="One trial was requested.",focus="Review the next result.",
            outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
            team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""),
            project=dict(action="",id=0,title="",body="",status="",lead_id=""),
            deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
            peer=None,peer_restriction=None)
        with patch.object(provider.api,"HTTPSConnection") as connection:
            http = connection.return_value
            http.getresponse.return_value = provider.reply(provider.response(result))
            self.assertTrue(self.f.tick())
            http.request.assert_called_once()
            wire = json.loads(http.request.call_args.kwargs["body"])
        schema = wire["text"]["format"]["schema"]
        self.assertIn("peer_restriction",schema["required"])
        choice = schema["properties"]["peer_restriction"]["anyOf"][1]
        self.assertEqual(choice["properties"]["target"]["enum"],["grant:1"])
        self.assertIn(fixture.PURPOSE,wire["input"])
        self.assertNotIn(fixture.PROGRAM,wire["input"])
        self.assertEqual(self.f.one("SELECT status FROM org_turns")[0],"completed")

    def test_new_job_or_role_change_holds_only_the_restriction(self):
        self.grant()
        def another_job():
            with self.write() as db:
                self.member.submit(db,self.f.now,operation="second",purpose="Compare newer release checks.")
        def moved():
            self.f.update("UPDATE org_members SET parent_id='marketing',sector='marketing' WHERE id='auxpow'")
        for change in (another_job,moved):
            self.ordinary("engineering",during=change,peer_restriction=REVOKE,
                          messages=[runtime.mail("protocol",change.__name__)])
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE title='Shared restriction held'")),2)
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE kind='handoff'")),2)
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)
        self.assertEqual(self.f.usage()["calls"],2)

    def test_rejected_restriction_rolls_back_without_replaying_work(self):
        self.grant()
        def reject(db,*args):
            db.execute("UPDATE org_peer_cpu_grants SET revoked=1")
            raise store.Conflict("Private service details.")
        with patch.object(cpu,"revoke",side_effect=reject):
            self.ordinary(peer_restriction=REVOKE,peer=NEED)
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)
        self.assertEqual(self.f.one("SELECT state FROM org_peer_entries")[0],"open")
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE title='Shared restriction held'"))
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE body LIKE '%Private service%'"))
        self.assertEqual(self.f.usage()["calls"],1)

    def test_stopped_supervisor_alert_follows_existing_incident_window(self):
        with self.write() as db:
            fixture.Applicant(db,self.f.now,"protocol")
        self.grant()
        self.f.owner_action("stop")
        with self.write() as db:
            now = self.f.now
            fixture.sample(db,now,ram_available_mib=300)
            def summary(after):
                return review.notice(db,"protocol",now+after)["grants"][0]
            self.assertNotIn("alert",summary(24))
            self.assertNotIn("pressure",summary(24))
            self.assertEqual(summary(25)["alert"]["issue"],"Low available memory")
            self.assertNotIn("alert",summary(90))
        self.assertEqual(self.f.usage()["calls"],0)

    def test_role_move_back_does_not_revive_prior_restriction_choice(self):
        self.grant()
        def round_trip():
            with self.write() as db:
                db.execute("UPDATE org_members SET parent_id='engineering' WHERE id='auxpow'")
                db.execute("UPDATE org_members SET parent_id='protocol' WHERE id='auxpow'")
        self.ordinary("engineering",during=round_trip,peer_restriction=REVOKE,peer=NEED)
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)
        self.assertEqual(self.f.one("SELECT state FROM org_peer_entries")[0],"open")
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE title='Shared restriction held'"))

    def test_handoff_can_guide_without_copying_private_intent_to_the_board(self):
        self.grant()
        self.ordinary(peer=dict(NEED,body=fixture.PURPOSE),messages=[runtime.mail("auxpow")])
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE title='Peer post held'"))
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"auxpow")
        self.assertEqual(self.f.one("SELECT revoked FROM org_peer_cpu_grants")[0],0)

    def test_summary_is_bounded_and_does_not_authorize_unseen_resources(self):
        now = self.f.now
        event = dict(id=1,actor="auxpow",name="Worker",resource="knowledge",at=now,allowed=True,
                     purpose="Compare the glossary.",state="completed",summary="Checked three sources.",
                     request="Sensitive input",body="Raw response")
        with self.write() as db:
            fixture.Applicant(db,now,"marketing")
            # Even a broader adapter result cannot confer another branch's rights.
            rows = [dict(event,id=8,actor="marketing"),dict(event,id=7,actor="engineering"),
                    dict(event,id=6,at=now-86400),dict(event,id=5,allowed=False),event]
            with patch.object(resources,"overview",return_value=dict(events=rows)):
                offered, = review.notice(db,"protocol",now)["events"]
                self.assertEqual(offered["id"],1)
                self.assertNotIn("Sensitive input",str(offered))
                self.assertNotIn("Raw response",str(offered))
                rows.extend(dict(event,id=i) for i in range(9,60))
                self.assertEqual(len(review.notice(db,"protocol",now)["events"]),1)

    def test_same_resource_id_with_changed_purpose_cannot_be_restricted(self):
        event = dict(id=1,actor="auxpow",name="Worker",resource="tools",at=self.f.now,allowed=True,
                     purpose="Check release diagrams.",state="completed",summary="Checked two tools.")
        with (patch.object(resources,"overview",return_value=dict(events=[event])),
              patch.object(resources,"restrict") as restrict):
            self.ordinary(peer_restriction=RESTRICT,peer=NEED,
                          during=lambda:event.update(purpose="Compare two source documents."))
            restrict.assert_not_called()
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE title='Shared restriction held'"))
        self.assertEqual(self.f.one("SELECT state FROM org_peer_entries")[0],"open")
