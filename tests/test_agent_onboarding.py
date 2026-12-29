"""Cold email enrollment with disposable personal slots and an in-process signed Studio."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from secrets import token_bytes
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_invitation_mail as mailbox
from studio import agent_onboarding as enroll, agent_worker, org_email_invites as invites, org_store as store
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_email_invites as fixture


ORIGIN = "https://studio.example.invalid"
INBOX = dict(host="mail.example.invalid",address=fixture.ADDRESS,sender="invite@example.invalid",
             user_env="AGENT_INVITE_LINUX_USER",password_env="AGENT_INVITE_LINUX_PASS")
PROFILE = dict(fixture.PROFILE,name="Tala Fen")
SLOT = "build-1"


class Enrollment(TestCase):
    def setUp(self):
        self.f = f = fixture.EmailInvitations()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("Offline only")))
        self.fleet = agent_cloud.Fleet(None,None)
        self.fleet.slot = lambda slot: f.root/slot
        self.config = f.root/"approved.json"
        self.data = dict(studio=ORIGIN,slots={SLOT:dict(approve_join=True,profile=PROFILE,inbox=INBOX)})
        self.plan = self.load(self.data)
        self.messages, self.calls = [], []

    def load(self, data):
        self.config.write_text(json.dumps(data))
        return enroll.load(self.config)

    def open(self):
        return Agent(self.fleet.slot(SLOT))

    def delivered(self, stage, state="sent"):
        item = self.f.deliver(stage,state)
        message = dict(stage=stage,token=item.token,fingerprint=item.fingerprint,
                       expires=item.expires//60*60,sequence=1+len(self.messages))
        self.messages.insert(0,message)
        return message

    def start(self):
        self.f.issue()
        self.delivered("invitation")

    def read(self, config, *, origin, now):
        self.assertEqual((config,origin,now),(INBOX,ORIGIN,self.f.now))
        return self.messages.copy()

    def send(self, packet):
        self.calls.append(packet["action"])
        if packet["action"]=="join":
            self.assertEqual(packet["data"],PROFILE)
        return self.f.send(packet)

    def poll(self, *, read=None, send=None, plan=None):
        return enroll.advance(self.fleet,SLOT,plan or self.plan,reader=read or self.read,
                              transport=send or self.send,now=self.f.now)

    def invoke(self, *options, read=None, code=0):
        original = wire.https
        def endpoint(origin):
            def deliver(packet):
                return self.send(packet)
            deliver.studio_origin = original(origin).studio_origin
            return deliver
        out,err = StringIO(),StringIO()
        with (patch.object(agent_cloud,"deployment",return_value=nullcontext(self.fleet)),
              patch.object(enroll,"time",SimpleNamespace(time=lambda:self.f.now)),
              patch.object(wire,"https",side_effect=endpoint),
              patch.object(mailbox,"read",side_effect=read or self.read),
              redirect_stdout(out),redirect_stderr(err)):
            actual = agent_worker.main(["--onboard",str(self.config),SLOT,*options])
        self.assertEqual(actual,code)
        self.assertEqual(err.getvalue(),"")
        for secret in (SLOT,INBOX["address"],INBOX["user_env"],"join1_",PROFILE["name"]):
            self.assertNotIn(secret,out.getvalue())
        return json.loads(out.getvalue())

    def place(self):
        # Placement is a real chart change with a current active roster seat,
        # not a synthetic arrival state whose member never existed.
        from studio import org_formation
        with store.database(self.f.path,write=True) as db:
            view=org_formation.packet(db,self.f.opts["batch"],self.f.now)
            applicant,=view["applications"]
            self.assertEqual(applicant["name"],PROFILE["name"])
            instruction=dict(application=applicant["application"],rank="staff",
                             manager="founder",sector="studio",role=PROFILE["role"])
            org_formation.apply(db,self.f.opts["batch"],self.f.now,dict(placements=[instruction]))

    def test_worker_bootstraps_hosted_slot_without_a_new_model_grant(self):
        directory = operator_directory(self)
        key = token_bytes(32)
        self.fleet = agent_cloud.Fleet(directory,key)
        self.start()
        self.assertEqual(self.invoke(SLOT,"--parallel","3"),dict(states=["idle"],onboarding=["awaiting proof"]))
        agent = self.open()
        self.assertEqual(agent.name,PROFILE["name"])
        signer = wire.public_key(agent,create=False)
        self.delivered("proof")
        self.fleet = agent_cloud.Fleet(directory,key)
        self.assertEqual(self.invoke("--mail"),dict(states=["idle"],onboarding=["submitted"]))
        self.assertEqual((agent.identity,signer),(self.open().identity,wire.public_key(self.open(),create=False)))
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(db.execute("SELECT name FROM org_arrivals").fetchone()[0],PROFILE["name"])
        self.place()
        self.assertEqual(self.invoke(read=AssertionError("No inbox after claim"))["onboarding"],["placed"])
        self.assertEqual(self.invoke(read=AssertionError("No inbox after claim"))["onboarding"],["placed"])
        self.assertEqual(self.calls,["email_challenge","email_challenge","join","status","presence","status"])
        self.assertEqual(self.f.count(),1)
        archive = self.f.root/"archive"
        agent.export(archive)
        for private in ("email_enrollment","join1_",INBOX["address"],INBOX["password_env"],signer):
            self.assertNotIn(private,archive.read_text())
        self.assertFalse(agent.inspect()["goals"])

    def test_existing_name_local_work_and_sibling_survive_inbox_outage(self):
        previous = Agent.create(self.fleet.slot(SLOT),"Private nickname")
        sibling = Agent.create(self.fleet.slot("sibling"),"Unrelated")
        for agent in (previous,sibling):
            agent.goal("Which step failed?",text="The build failed.")
        def unavailable(*args,**kwargs):
            print(self.f.root,INBOX["password_env"],INBOX["address"])
            raise OSError("Private details")
        result = self.invoke("sibling","--parallel","4",read=unavailable,code=1)
        self.assertEqual(result,dict(states=["completed","completed"],onboarding=["check onboarding","off"]))
        self.assertEqual((self.open().identity,self.open().name),(previous.identity,previous.name))
        self.assertEqual(self.calls,[])
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.open().identity,previous.identity)

    def test_missing_or_ambiguous_authorization_never_opens_the_store(self):
        for change in (dict(approve_join=False),dict(approve_join=1),dict(password="removed"),
                       dict(inbox=dict(INBOX,password_env="AGENT_KEY")),
                       dict(profile=dict(PROFILE,name=fixture.ADDRESS))):
            config = deepcopy(self.data)
            config["slots"][SLOT].update(change)
            with self.assertRaises(ValueError):
                self.load(config)
        with self.assertRaises(ValueError):
            self.load(dict(self.data,studio=ORIGIN+"/mail"))
        with self.assertRaises(ValueError):
            self.load(dict(self.data,slots=dict(self.data["slots"],other=self.data["slots"][SLOT])))
        self.assertEqual(self.invoke(code=2),{"error":"invalid arguments"})
        self.load(self.data)
        self.assertEqual(self.invoke("--onboard",str(self.config),code=2),{"error":"invalid arguments"})
        self.assertFalse(self.fleet.slot(SLOT).exists())

    def test_unreadable_existing_store_is_never_created_again(self):
        self.fleet.slot(SLOT).write_bytes(b"Existing unavailable slot")
        self.assertEqual(self.poll(),"check onboarding")
        self.assertEqual(self.fleet.slot(SLOT).read_bytes(),b"Existing unavailable slot")
        self.assertFalse(self.calls)

    def test_lost_challenge_and_join_recover_without_receipt_or_inbox_replay(self):
        self.start()
        def lost(packet):
            self.send(packet)
            raise TimeoutError()
        self.assertEqual(self.poll(send=lost),"check onboarding")
        self.delivered("proof")
        def lose_join(packet):
            return lost(packet) if packet["action"]=="join" else self.send(packet)
        self.assertEqual(self.poll(send=lose_join),"check onboarding")
        self.assertEqual(self.f.count(),1)
        self.messages.clear()
        self.assertEqual(self.poll(read=lambda *_a,**_k: self.fail("No inbox needed")),"submitted")
        self.assertEqual(self.calls,["email_challenge","email_challenge","join","status"])
        self.assertIsNone(self.f.take())

    def test_held_join_before_dispatch_rechecks_original_code(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        def interrupted(packet):
            if packet["action"]=="join":
                raise TimeoutError()
            return self.send(packet)
        self.assertEqual(self.poll(send=interrupted),"check onboarding")
        self.assertEqual(self.f.count(),0)
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.calls[-3:],["status","email_challenge","join"])

    def test_wrong_fingerprint_reference_origin_workspace_or_expiry_never_submits(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        message = self.delivered("proof")
        first = self.messages[-1]
        for key in ("fingerprint","expires","reference","workspace","sequence"):
            invalid = dict(message)
            if key=="fingerprint":
                invalid[key] = "0"*16
            elif key=="sequence":
                invalid[key] = first["sequence"]
            elif key=="expires":
                invalid[key] -= 60
            else:
                index = 8 if key=="workspace" else 55
                token = invalid["token"]
                invalid["token"] = token[:index]+("A" if token[index]!="A" else "B")+token[index+1:]
            with self.subTest(key=key):
                self.assertEqual(self.poll(read=lambda *_a,**_k:[invalid,first]),"awaiting proof")
                self.assertNotIn("join",self.calls)
        self.assertEqual(self.poll(plan=self.load(dict(self.data,studio="https://other.example.invalid"))),
                         "check onboarding")
        self.assertEqual(self.f.count(),0)
        self.assertEqual(self.poll(),"submitted")

    def test_reissued_invitation_supersedes_late_old_proof(self):
        self.start()
        original = self.messages[0]
        self.assertEqual(self.poll(),"awaiting proof")
        old = self.delivered("proof")
        ref = self.f.status()["ref"]
        with store.database(self.f.path,write=True) as db:
            invites.reissue(db,self.f.now,ref,revision=1,**self.f.opts)
        self.delivered("invitation")
        self.assertEqual(self.poll(),"awaiting proof")
        self.assertEqual(self.poll(),"awaiting proof")
        self.assertNotIn("join",self.calls)
        self.delivered("proof")
        self.messages.insert(0,dict(old,sequence=10))
        self.messages.insert(0,dict(original,sequence=11))
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.calls.count("join"),1)

    def test_ambiguous_or_standalone_proof_is_not_an_application(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        proof = self.delivered("proof")
        self.assertEqual(self.poll(read=lambda *_a,**_k:[proof]),"waiting")
        token = proof["token"]
        altered = token[:90]+("A" if token[90]!="A" else "B")+token[91:]
        self.messages.insert(0,dict(proof,token=altered,sequence=3))
        self.assertEqual(self.poll(),"check onboarding")
        self.assertNotIn("join",self.calls)
        self.messages[0] = dict(proof,sequence=3)
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.f.count(),1)

    def test_same_minute_reissue_before_boot_ignores_duplicate_old_delivery(self):
        self.start()
        original = self.messages[0]
        ref = self.f.status()["ref"]
        with store.database(self.f.path,write=True) as db:
            invites.reissue(db,self.f.now,ref,revision=1,**self.f.opts)
        self.delivered("invitation")
        self.messages.insert(0,dict(original,sequence=3))
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.calls,["email_challenge","email_challenge","join"])

    def test_delayed_original_cannot_replace_proof_for_a_same_minute_reissue(self):
        self.start()
        original = self.messages.pop()
        self.f.now += 20
        ref = self.f.status()["ref"]
        with store.database(self.f.path,write=True) as db:
            invites.reissue(db,self.f.now,ref,revision=1,**self.f.opts)
        issued = self.delivered("invitation")
        self.assertEqual(original["expires"],issued["expires"])
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.messages.insert(0,dict(original,sequence=3))
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.poll(read=AssertionError("No inbox after claim")),"submitted")
        self.assertEqual(self.f.count(),1)
        self.assertEqual(self.calls.count("join"),1)

    def test_lost_challenge_receipt_keeps_the_first_proof_across_restart(self):
        self.start()
        def lost(packet):
            self.send(packet)
            raise TimeoutError()
        self.assertEqual(self.poll(send=lost),"check onboarding")
        proof = self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.calls,["email_challenge","email_challenge","join"])
        self.assertIsNone(self.f.take())
        self.assertEqual(self.f.count(),1)
        with self.open().store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM email_pending").fetchone()[0],0)
            self.assertNotIn(proof["token"],str(dict(enroll._row(db))))

    def test_confirmed_manual_recovery_outlives_the_lost_challenge(self):
        from studio import agent_email_invite
        self.start()
        invitation = self.messages[0]
        def interrupted(packet):
            self.send(packet)
            raise TimeoutError()
        self.assertEqual(self.poll(send=interrupted),"check onboarding")
        proof = self.delivered("proof")
        origin = wire.https(ORIGIN).studio_origin
        def send(packet):
            return self.send(packet)
        send.studio_origin = origin
        agent_email_invite.request(self.open(),invitation["token"],send)
        self.assertEqual(wire.join(self.open(),proof["token"],PROFILE,send)["state"],"submitted")
        self.f.now = invitation["expires"]+61
        self.messages.clear()
        for _ in range(2):
            self.assertEqual(self.poll(read=AssertionError("Already joined")),"submitted")
        self.assertEqual(self.calls.count("join"),1)
        self.assertEqual(self.calls[-2:],["status","status"])
        self.assertEqual(self.f.count(),1)
        with self.open().store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM email_pending").fetchone()[0],0)

    def test_placed_slot_refreshes_signed_status_without_invalidating_pending_work(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        self.place()
        self.assertEqual(self.poll(),"placed")
        def retiring(packet):
            earlier = self.send(packet)
            with store.database(self.f.path,write=True) as db:
                db.execute("UPDATE org_arrivals SET state='left'")
            self.assertEqual(self.invoke(read=AssertionError("No inbox after claim"),code=1)["onboarding"],["left"])
            return earlier
        retiring.studio_origin = wire.https(ORIGIN).studio_origin
        with self.assertRaises(wire.Superseded):
            wire.call(self.open(),"status",{},retiring)
        self.assertEqual(wire.receipt(self.open())["state"],"left")
        requests = self.calls.copy()
        self.assertEqual(self.poll(),"left")
        self.assertEqual(self.calls,requests)

    def test_late_submission_status_cannot_overwrite_a_fresh_placement(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        def placing(packet):
            earlier = self.send(packet)
            self.place()
            self.assertEqual(self.poll(),"placed")
            return earlier
        placing.studio_origin = wire.https(ORIGIN).studio_origin
        with self.assertRaises(wire.Superseded):
            wire.call(self.open(),"status",{},placing)
        self.assertEqual(wire.receipt(self.open())["state"],"placed")

    def test_unconfirmed_first_challenge_does_not_pin_a_workspace(self):
        self.start()
        original = self.messages.pop()
        token = original["token"]
        self.messages.append(dict(original,token=token[:8]+("A" if token[8]!="A" else "B")+token[9:]))
        self.assertEqual(self.poll(),"check onboarding")
        self.assertEqual(self.f.count(),0)
        self.messages = [dict(original,sequence=2)]
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")["sequence"] = 3
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.calls.count("join"),1)

    def test_fresh_status_and_an_in_flight_request_keep_distinct_nonces(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")
        requests = []
        def delayed(packet):
            requests.append(packet)
            response = self.send(packet)
            def fresh(packet):
                requests.append(packet)
                return self.send(packet)
            fresh.studio_origin = wire.https(ORIGIN).studio_origin
            self.assertEqual(self.poll(send=fresh),"submitted")
            return response
        delayed.studio_origin = wire.https(ORIGIN).studio_origin
        self.assertEqual(wire.call(self.open(),"status",{},delayed)["state"],"submitted")
        self.assertEqual(len(requests),2)
        self.assertEqual(requests[0]["serial"],requests[1]["serial"])
        self.assertNotEqual(requests[0]["nonce"],requests[1]["nonce"])

    def test_failed_delivery_seen_without_resending_a_proof(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.f.deliver("proof","failed")
        self.f.now += 59
        self.assertEqual(self.poll(),"awaiting proof")
        self.assertEqual(self.calls,["email_challenge"])
        self.f.now += 1
        self.assertEqual(self.poll(),"delivery failed")
        self.f.now += 60
        self.assertEqual(self.poll(),"delivery failed")
        self.assertEqual(self.calls,["email_challenge","email_challenge"])
        self.assertIsNone(self.f.take())

    def test_same_slot_changed_consent_is_held(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        for field,value in (("profile",dict(PROFILE,role="A different role")),
                            ("inbox",dict(INBOX,address="switched@example.invalid"))):
            changed = deepcopy(self.data)
            changed["slots"][SLOT][field] = value
            self.assertEqual(self.poll(plan=self.load(changed)),"check onboarding")
        self.assertEqual(self.calls,["email_challenge"])
        self.assertEqual(self.poll(),"submitted")
        self.assertEqual(self.f.count(),1)

    def test_interrupted_worker_loses_right_to_send_on_expiry(self):
        self.start()
        old = enroll._Attempt(enroll.open_slot(self.fleet,SLOT,self.plan),self.plan,
                              SLOT,self.send,lambda:self.f.now)
        self.assertIsNone(old.reserve())
        self.f.now += 179
        self.assertEqual(self.poll(),"busy")
        self.f.now += 1
        self.assertEqual(self.poll(),"awaiting proof")
        with self.assertRaises(wire.Superseded):
            old.poll(self.read)
        self.assertEqual(self.calls,["email_challenge"])

    def test_expired_proof_rotates_and_stale_delivery_is_ignored(self):
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        self.delivered("proof")
        self.f.now += invites.PROOF_TTL+1
        self.assertEqual(self.poll(),"awaiting proof")
        self.assertNotIn("join",self.calls)
        self.delivered("proof")
        self.assertEqual(self.poll(),"submitted")

    def test_reconfirmation_crossing_printed_minute_does_not_submit(self):
        self.f.now += 31
        self.start()
        self.assertEqual(self.poll(),"awaiting proof")
        proof = self.delivered("proof")
        self.f.now = proof["expires"]-1
        def delayed(packet):
            receipt = self.send(packet)
            self.f.now += 2
            return receipt
        with patch.object(enroll,"time",SimpleNamespace(time=lambda:self.f.now)):
            result = enroll.advance(self.fleet,SLOT,self.plan,reader=self.read,transport=delayed)
        self.assertEqual(result,"waiting")
        self.assertNotIn("join",self.calls)
        self.assertEqual(self.f.count(),0)

    def test_pause_and_concurrent_worker_never_send_superseded_request(self):
        self.start()
        entered, release = Event(), Event()
        def delayed(*args,**kwargs):
            entered.set()
            release.wait(10)
            return self.read(*args,**kwargs)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.poll,read=delayed)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.poll(),"busy")
                self.open().pause()
                self.assertEqual(self.poll(),"paused")
                self.open().resume()
            finally:
                release.set()
            self.assertEqual(pending.result(),"check onboarding")
        self.assertEqual(self.calls,[])
        self.assertEqual(self.poll(),"awaiting proof")
