"""One external founder and real signed applicants. All stores and inference are disposable."""
from tests import seeded_roster
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_inference as ai, agent_models, agent_peers, agent_placement as placement
from studio import cloud_assembly, org_arrival_mail, org_arrivals, org_formation, org_founder, org_grants, org_shared_work
from studio import org_store as store
from studio.agent import Agent
from studio.agent_store import digest
from tests.test_agent_arrival import PROFILE
from tests.independent_fixtures import place, defer
from tests.test_org_grants import NOW, REPO, issue

GOAL = "Check release candidates"


def chart(packet):
    people = {r["name"]:r["application"] for r in packet["applications"]}
    return dict(placements=[defer(key) if name == "Dee" else place(key) for name, key in people.items()])


class Placement(TestCase):
    def workspace(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "workspace"
        self.path.write_bytes(org_founder.initial(None))
        self.now, self.sent = NOW, []
        self.service = SimpleNamespace(swarm=SimpleNamespace(db_path=self.path),
                                       config=SimpleNamespace(deployment="offline"))
        self.enterContext(patch.object(cloud_assembly, "time", SimpleNamespace(time=lambda:self.now)))
        with self.db() as db:
            self.batch, revision = db.execute("SELECT batch,revision FROM org_founder").fetchone()
            team = dict(batch=self.batch, invite=True)
            request = dict(action="invite", batch=self.batch, founder=True, founder_revision=revision)
            return org_founder.change(None, db, NOW, team, request)["invitation"]

    def setUp(self):
        token = self.workspace()
        self.agent = Agent.create(self.root/"founder", "Aster Venn")
        reply = agent_arrival.join(self.agent, token, dict(PROFILE,name="Aster Venn"), self.exchange)
        self.assertEqual(reply["member"], "coordinator")
        self.share(True)
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route="llama:test", private=True)
            ai.prefer(db, self.agent.actor, route="llama:test", now=NOW)

    def db(self):
        return store.database(self.path, write=True)

    def share(self, enabled):
        with self.db() as db:
            org_shared_work.change(db, self.now, GOAL, enabled)

    def exchange(self, request):
        self.sent.append(request)
        return cloud_assembly.exchange(self.service, request)

    def submit(self, name):
        with self.db() as db:
            token = org_arrivals.invite(db, self.now, batch=self.batch)
        agent = Agent.create(self.root/name, name)
        status = agent_arrival.join(agent, token, dict(PROFILE,name=name), self.exchange)
        self.assertEqual(status["state"], "submitted")
        return agent

    def call(self, data, agent=None):
        return agent_arrival.call(agent or self.agent, "placement", data, self.exchange)["result"]

    def preview(self):
        return self.call(dict(action="preview"))

    def decision(self, operation="make", policy=chart):
        p = self.preview()
        return dict(action="apply", stamp=p["stamp"], grant=p["grant"], operation=operation,
                    plan=policy(p["packet"]))

    def approve(self, operation="review", calls=1, **terms):
        return placement.approve(self.agent, operation=operation, objective=GOAL, calls=calls,
                                 transport=self.exchange, **terms)

    def test_local_decode_names_each_person_once_without_prescribing_their_place(self):
        self.submit("Ana")
        self.call(self.decision())
        self.submit("Bob")
        self.submit("Cam")
        packet = self.preview()["packet"]
        staff = packet["applications"]
        offer = placement._Chart(packet, {}, {}, 0, 0, "pin")
        original = org_formation._schema(packet)
        plan = offer.grammar(json.dumps(packet), original)["properties"]["placements"]
        self.assertEqual((plan["minItems"], plan["maxItems"]), (3, 3))
        keys = {"founder"} | {r["application"] for r in staff}
        for person, slot in zip(staff, plan["prefixItems"], strict=True):
            self.assertEqual("anyOf" in slot, not person["current"])
            if not person["current"]:
                slot, deferred = slot["anyOf"]
                self.assertEqual(deferred["properties"]["rank"], {"const": "defer"})
                self.assertEqual(deferred["properties"]["application"]["const"], person["application"])
            fields = slot["properties"]
            self.assertEqual(fields["application"]["const"], person["application"])
            self.assertEqual(set(fields["manager"]["enum"]), keys - {person["application"]})
            self.assertEqual(set(fields["rank"]["enum"]), {"staff", "manager"})
            self.assertEqual(fields["sector"], dict(type="string", minLength=1, maxLength=60))
        self.assertEqual(original, org_formation._schema(packet))

    def test_founder_only_current_active_batch_requires_explicit_sharing_and_staffing(self):
        another = self.submit("Aster Venn")
        request = dict(action="preview")
        self.assertRaises(ValueError, self.call, request, another)
        self.call(self.decision())
        self.assertRaises(ValueError, self.call, request, another)
        self.share(False)
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("UPDATE org_control SET enabled=1")
            db.execute("DELETE FROM org_shared_work")
        self.assertRaises(ValueError, self.preview)
        self.share(True)
        with self.db() as db:
            db.execute("UPDATE org_control SET enabled=0,staffing=0")
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("UPDATE org_control SET staffing=1")
            db.execute("UPDATE org_assembly SET state='held'")
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("UPDATE org_assembly SET state='active',batch='different'")
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("UPDATE org_assembly SET batch=?", (self.batch,))
            db.execute("UPDATE org_founder SET claimed=NULL")
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("DROP TABLE org_founder")
        self.assertRaises(ValueError, self.preview)

    def test_replay_reorg_and_defer_without_inheriting_team_permissions(self):
        with self.db() as db:
            issue(db, actor="coordinator")
        ada, bob, dee = [self.submit(name) for name in ("Ada","Bob","Dee")]
        data = self.decision()
        result = self.call(data)
        self.assertEqual(result, dict(active=3, placed=2, declined=1, changed=0))
        self.assertEqual(self.call(data), result)
        self.assertRaises(ValueError, self.call, dict(data, plan=dict(placements=[])))
        self.assertRaises(ValueError, self.call, dict(action="receipt",operation="make",checksum="a"*64))
        self.assertEqual(self.call(dict(action="receipt",operation="make",checksum=digest(data)))["result"], result)
        def promote(packet):
            ids = {i["name"]:i["application"] for i in packet["applications"]}
            return dict(placements=[place(ids["Bob"], ids["Ada"], "engineering", role="QA"),
                                    place(ids["Ada"], sector="engineering", rank="manager", role="Lead")])
        self.assertEqual(self.call(self.decision("move", promote))["changed"], 2)
        self.assertEqual(agent_arrival.call(dee,"status",{},self.exchange)["state"], "declined")
        lead, staff = [agent_arrival.call(a,"status",{},self.exchange)["member"] for a in (ada,bob)]
        with self.db() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertEqual(store.member(db, staff)["parent_id"], lead)
            self.assertEqual(store.member(db, staff)["role"], "QA")
            self.assertEqual(org_arrival_mail.external(db), {"coordinator",lead,staff})
            self.assertTrue(org_grants.find(db,NOW,"coordinator","draft_pr",REPO))
            for member in (lead,staff):
                self.assertIsNone(org_grants.find(db,NOW,member,"draft_pr",REPO))
            self.assertEqual(db.execute("SELECT count(*) FROM org_placement_receipts").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title='Team review'").fetchone()[0], 2)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_receipts").fetchone())

    def test_hosted_founder_never_gets_signed_placement_rights(self):
        self.path = self.root / "hosted"
        self.service.swarm.db_path = self.path
        seeded_roster.init(self.path, NOW, founder_only=True)
        hosted = Agent.create(self.root / "hosted-agent", "Aster Venn")
        with self.db() as db:
            db.execute(cloud_assembly._TABLE)
            db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                          VALUES(?,'active',?,1,'existing','','',1,3)""", (self.batch,NOW))
            token = org_arrivals.invite(db,NOW,batch=self.batch,sponsor="coordinator",
                                        identity=hosted.identity,public_key=agent_arrival.public_key(hosted))
        agent_arrival.join(hosted, token, dict(PROFILE,name="Aster Venn"), self.exchange)
        with self.db() as db:
            org_formation.apply(db,self.batch,NOW,dict(placements=[]))
            db.execute("UPDATE org_control SET enabled=1")
        self.share(True)
        self.assertEqual(agent_arrival.call(hosted, "status", {}, self.exchange)["member"], "coordinator")
        self.assertRaises(ValueError, self.call, dict(action="preview"), hosted)

    def test_changed_applications_roles_authority_and_expiry_hold_the_exact_plan(self):
        self.submit("Ada")
        self.call(self.decision())
        before = self.decision("role")
        with self.db() as db:
            for role in ("Other role", "Product researcher"):
                db.execute("UPDATE org_members SET role=? WHERE id!='coordinator'", (role,))
        self.assertEqual(self.call(before), dict(held=True))
        before = self.decision("arrival")
        bob = self.submit("Bob")
        self.assertEqual(self.call(before), dict(held=True))
        before = self.decision("departure")
        agent_arrival.call(bob,"leave",{},self.exchange)
        self.assertEqual(self.call(before), dict(held=True))
        self.submit("Dan")
        before = self.decision("grant")
        with self.db() as db:
            issue(db, actor="coordinator", expires_at=NOW+3600)
        self.assertEqual(self.call(before), dict(held=True))
        before = self.decision("expiry")
        self.now += 3600
        self.assertEqual(self.call(before), dict(held=True))
        before = self.decision("off")
        self.share(False)
        self.assertEqual(self.call(before), dict(held=True))
        self.share(True)
        self.assertEqual(self.call(before), dict(held=True))
        self.assertEqual(self.call(dict(before, operation="fresh-key")), dict(held=True))
        invalid = self.decision("malformed")
        invalid["plan"]["placements"] = []
        self.assertEqual(self.call(invalid), dict(held=True))
        self.assertEqual(self.call(self.decision("ok"))["placed"], 1)

    def test_private_experience_can_inform_a_chart_without_becoming_an_application(self):
        self.agent.memory(enabled=True)
        private = "The Bluebell dossier belongs to Lin."
        goal = self.agent.goal("Build verification", text=private)
        reflection = dict(topic="Build verification", insight=private, importance="high", aspect="view")
        with patch.object(agent_models, "complete", return_value=(json.dumps(
                dict(text="Reviewed.", reflection=reflection)), (25,8))):
            self.assertEqual(self.agent.run(goal=goal, route="llama:test")["state"], "completed")
        self.approve()
        self.submit("Ada")
        def decide(route, prompt, **kwargs):
            packet = json.loads(prompt)
            self.assertNotIn("Bluebell", str([packet, kwargs]))
            self.assertIn("verification", str(packet["familiar_topics"]))
            self.assertEqual(packet["familiar_topics"][0]["aspect"], "view")
            return json.dumps(chart(packet)), (21,17)
        with patch.object(agent_models, "complete", side_effect=decide) as model:
            self.assertEqual(placement.idle(Agent(self.agent.path),self.exchange), "completed")
            model.assert_called_once()
        self.assertNotIn("familiar_topics", str(self.sent))
        self.assertNotIn("Bluebell", str(self.sent))

    def test_source_withdrawn_after_private_chart_decision_fences_new_placement(self):
        from tests.received_speech_fixture import received,SPEECH
        from studio import agent_memory
        self.approve()
        self.submit("Ada")
        source=received(self.agent)
        original=ai.infer
        def infer(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertEqual(result["state"],"completed")
            with self.agent.store() as db:
                self.assertIn(source,str(agent_memory.pending(db,kwargs["request_id"])))
            self.agent.consume_observations([source],retain=False)
            return result
        def decide(route,prompt,**kwargs):
            self.assertIn(SPEECH,prompt)
            return json.dumps(chart(json.loads(prompt))), (22,31)
        with patch.object(agent_models,"complete",side_effect=decide) as model,patch.object(ai,"infer",side_effect=infer):
            self.assertEqual(placement.idle(self.agent,self.exchange),"held")
            model.assert_called_once()
        self.assertFalse([p for p in self.sent if p["data"].get("action")=="apply"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)

    def test_opt_in_idle_then_structured_decision_once_after_lost_confirmation(self):
        self.agent.remember("Keep personal facts private.")
        self.assertEqual(placement.idle(self.agent), "idle")
        self.approve()
        self.approve()
        self.assertRaises(ValueError, self.approve, calls=2)
        self.assertRaises(ValueError, self.approve, operation="second")
        self.assertEqual(placement.idle(self.agent,self.exchange), "idle")
        self.submit("Ada")
        def lose(request):
            answer = self.exchange(request)
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return answer
        def decide(route, prompt, **kwargs):
            return json.dumps(chart(json.loads(prompt))), (22,31)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            self.assertRaises(TimeoutError, placement.idle, self.agent, lose)
            self.agent = Agent(self.agent.path)
            self.share(False)
            status = placement.status(self.agent, "review")
            self.assertEqual((status["calls"],status["receipt"]), (1,"completed"))
            with self.agent.store() as db:
                receipt = ai.receipt(db,self.agent.actor,status["pending"])
                self.assertEqual(receipt["tokens"]["output_tokens"], 31)
                self.assertEqual(receipt["context"], "private")
                self.assertEqual(receipt["route"], "llama:test")
            self.assertEqual(placement.idle(self.agent,self.exchange), "completed")
            self.assertEqual(placement.idle(self.agent,self.exchange), "idle")
            model.assert_called_once()
            self.assertEqual(model.call_args.kwargs["schema"]["required"], ["placements"])
            self.assertNotIn("Keep personal facts private", str(model.call_args))
        recovered = placement.status(self.agent,"review")
        self.assertEqual((recovered["calls"],recovered["last"]["placed"]), (1,1))
        self.assertEqual([r["data"].get("action") for r in self.sent][-2:], ["apply","receipt"])
        self.assertNotIn("Keep personal facts private", str(self.sent))
        self.assertNotIn("llama:test", str(self.sent))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_placement_receipts").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_manual_review_then_automatic_only_for_new_applications(self):
        self.submit("Ada")
        self.call(self.decision())
        self.approve(calls=2, review=True)
        def choose(route, prompt, **kwargs):
            plan = chart(json.loads(prompt))
            for p in plan["placements"]:
                p["role"] = "Reviewer"
            return json.dumps(plan), (20,30)
        with patch.object(agent_models,"complete",side_effect=choose) as model:
            self.assertEqual(placement.idle(self.agent,self.exchange), "ready")
            self.assertEqual(placement.idle(self.agent,self.exchange), "idle")
            self.submit("Bob")
            self.assertEqual(placement.idle(self.agent,self.exchange), "completed")
            self.submit("Dan")
            self.assertEqual(placement.idle(self.agent,self.exchange), "idle")
            self.assertEqual(model.call_count, 2)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE role='Reviewer'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 1)

    def test_only_visible_current_evidence_reaches_the_model_and_new_objection_holds_plan(self):
        ada = agent_peers.Client(self.submit("Ada"), self.exchange)
        bob = agent_peers.Client(self.submit("Bob"), self.exchange)
        self.call(self.decision())
        ada._tag, bob._tag = "a"*64, "b"*64
        def post(client, operation, kind, **fields):
            item = dict(kind=kind, title="Check", body="No raw board content here", **fields)
            return client.publish(item, grant=client.sync()["grant"], operation=operation)["id"]
        need = post(bob,"need","opportunity",expected="New results")
        work = post(ada,"answer","contribution",target=need,source="Local",format="note")
        def signal(result, **extra):
            post(bob,result,"evidence",target=work,result=result,receipt=digest(result),
                 sample=digest([result]),**extra)
        signal("pass")
        signal("used", validation=digest("pass"))
        self.approve(review=True, calls=2)
        def choose(route, prompt, **kwargs):
            signal("fail")
            return json.dumps(chart(json.loads(prompt))), (21, 36)
        with patch.object(agent_models, "complete", side_effect=choose) as model:
            self.assertEqual(placement.idle(self.agent,self.exchange), "held")
            self.assertEqual(placement.idle(self.agent,self.exchange), "idle")
            model.assert_called_once()
        prompt = model.call_args.args[1]
        for secret in ("No raw board content", "a"*64, "b"*64, digest("pass"), ada.agent.identity):
            self.assertNotIn(secret, prompt)
        def facts(packet):
            return next(p for p in packet["applications"] if p["name"]=="Ada")["evidence"]["peer_work"]
        self.assertEqual(facts(json.loads(prompt)), dict(checked=1, used=1, contested=0, contributions=1))
        self.assertEqual(facts(self.preview()["packet"]), dict(checked=0, used=0, contested=1, contributions=1))
        self.assertEqual(placement.status(self.agent, "review")["state"], "held")

    def test_pause_or_grant_replacement_during_model_call_cannot_change_the_chart(self):
        self.submit("Ada")
        for change in ("stop", "pause", "local", "remote", "profile", "staffing", "roster"):
            with self.subTest(change=change):
                self.approve(change)
                def choose(route, prompt, **kwargs):
                    if change == "stop":
                        placement.status(self.agent, change, stop=True)
                    if change == "pause":
                        self.agent.pause()
                        self.agent.resume()
                    if change == "local":
                        with self.agent.store(write=True) as db:
                            ai.grant(db, self.agent.actor, route="llama:test", private=True)
                    if change == "remote":
                        self.share(False)
                        self.share(True)
                    if change == "profile":
                        self.agent.memory(enabled=True, profile="I start with a short trial.")
                    if change == "staffing":
                        with self.db() as db:
                            db.execute("UPDATE org_control SET staffing=0")
                    if change == "roster":
                        self.submit("Later")
                    return json.dumps(chart(json.loads(prompt))), (20,30)
                with patch.object(agent_models,"complete",side_effect=choose):
                    self.assertEqual(placement.idle(self.agent,self.exchange), "held")
                status = placement.status(self.agent, change)
                self.assertEqual(status["calls"], 1)
                self.assertEqual(status["state"], "stopped" if change=="stop" else "held")
                with self.db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 1)
                    db.execute("UPDATE org_control SET staffing=1")

    def test_changed_shared_permission_and_nonstructured_route_spend_nothing(self):
        self.submit("Ada")
        self.approve()
        self.share(False)
        self.assertEqual(placement.idle(self.agent,self.exchange), "held")
        self.share(True)
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(placement.idle(self.agent,self.exchange), "held")
            self.assertEqual(placement.status(self.agent,"review")["calls"], 0)
            self.approve("second")
            with self.agent.store(write=True) as db:
                ai.prefer(db,self.agent.actor,route="local:extractive",now=NOW+1)
            self.assertEqual(placement.idle(self.agent,self.exchange), "held")
            self.assertEqual(placement.status(self.agent,"second")["calls"], 0)
            model.assert_not_called()

    def test_lost_before_commit_and_unknown_model_never_repeat_inference(self):
        self.submit("Ada")
        self.approve()
        def timeout(request):
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return self.exchange(request)
        def choose(route, prompt, **kwargs):
            return json.dumps(chart(json.loads(prompt))), (10,20)
        with patch.object(agent_models,"complete",side_effect=choose) as model:
            self.assertRaises(TimeoutError, placement.idle, self.agent, timeout)
            self.agent = Agent(self.agent.path)
            self.assertEqual(placement.idle(self.agent,self.exchange), "completed")
            model.assert_called_once()
        self.submit("Bob")
        self.approve("again")
        with patch.object(agent_models,"complete",side_effect=TimeoutError) as model:
            for _ in range(2):
                self.assertEqual(placement.idle(Agent(self.agent.path),self.exchange), "unknown")
            model.assert_called_once()
        self.assertEqual(placement.status(self.agent,"again")["calls"], 1)
        key = placement.status(self.agent,"again")["pending"]
        with self.agent.store(write=True) as db:
            started, = db.execute("SELECT started FROM agent_model_runs WHERE request_id=?", (key,)).fetchone()
            ai.reconcile(db,self.agent.actor,key,now=started+60,evidence="recovered",
                         spent_micros=0,text="A provider receipt alone cannot appoint a person.")
        sent = len(self.sent)
        self.assertEqual(placement.idle(self.agent,self.exchange), "held")
        self.assertEqual(len(self.sent), sent)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 2)

    def test_personal_meter_requires_separate_paid_opt_in_and_still_limits_calls(self):
        self.submit("Ada")
        route = "openai:example-fixture"
        self.enterContext(patch.dict("os.environ",{"FAKE_MODEL":"synthetic-local-fixture"}))
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=route,private=True,calls=1,key_env="FAKE_MODEL",
                     budget_micros=100000,input_rate=1000,output_rate=1000)
            ai.prefer(db,self.agent.actor,route=route,now=NOW+1)
        self.approve()
        def choose(target, prompt, **kwargs):
            return json.dumps(chart(json.loads(prompt))), (15,30)
        with patch.object(agent_models,"complete",side_effect=choose) as model:
            self.assertEqual(placement.idle(self.agent,self.exchange), "held")
            self.assertEqual(placement.status(self.agent,"review",stop=True)["calls"], 0)
            model.assert_not_called()
            self.approve("paid", calls=2, allow_paid=True)
            self.assertEqual(placement.idle(self.agent,self.exchange), "ready")
            self.submit("Bob")
            self.assertEqual(placement.idle(self.agent,self.exchange), "held")
            self.assertEqual(placement.status(self.agent,"paid")["calls"], 1)
            model.assert_called_once()
        with self.agent.store() as db:
            key, = db.execute("SELECT request_id FROM agent_model_runs").fetchone()
            receipt = ai.receipt(db,self.agent.actor,key)
            self.assertEqual(receipt["estimate_micros"], 45)
            self.assertIsNone(receipt["cost_micros"])
        self.assertNotIn("synthetic-local-fixture", str(self.sent))
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_long_intake_preserves_each_candidate_and_binds_full_profile(self):
        # These are valid individually, but together exceed both the model
        # input budget and (without excerpts) the signed reply envelope.
        facts="Entregas públicas. " * 40
        intro="橋の動作を確認。" * 125
        people={}
        for index in range(70):
            name=f"Colleague {index}"
            with self.db() as db:
                token=org_arrivals.invite(db,self.now,batch=self.batch)
            candidate=Agent.create(self.root/name,name)
            profile=dict(PROFILE,name=name,qualifications=facts.strip(),introduction=intro)
            agent_arrival.join(candidate,token,profile,self.exchange)
            people[name]=profile
        preview=self.preview()
        packet=preview["packet"]
        self.assertLessEqual(len(placement.encode(packet).encode()),64000)
        self.assertEqual({p["name"] for p in packet["applications"]},set(people))
        self.assertTrue(all(p["excerpt"] for p in packet["applications"]))
        first=packet["applications"][0]
        request=dict(action="profile",stamp=preview["stamp"],application=first["application"])
        full=self.call(request)
        self.assertEqual(full["qualifications"],facts.strip())
        self.assertEqual(full["introduction"],intro)
        self.assertRaises(ValueError,self.call,request,candidate)
        self.submit("Zed")
        self.assertRaises(ValueError,self.call,request)
