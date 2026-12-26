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
            original=tuple(db.execute("SELECT * FROM org_shared_work").fetchone())
            db.execute("DELETE FROM org_shared_work")
        self.assertRaises(ValueError, self.preview)
        with self.db() as db:
            db.execute("INSERT INTO org_shared_work VALUES(?,?,?)",original)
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
            org_shared_work.change(db,NOW,store.settings(db)["goal"],False,initial=True)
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

    def stale_intake(self, *, lost=False, revoked=False):
        self.approve(calls=None,review=True)
        self.submit("Ada")
        prompts=[]
        def choose(route,prompt,**kwargs):
            packet=json.loads(prompt)
            prompts.append([p["name"] for p in packet["applications"]])
            if len(prompts)==1:
                self.submit("Bob")
                if revoked:
                    self.share(False)
                    self.share(True)
            return json.dumps(chart(packet)),(22,31)
        def timeout(request):
            answer=self.exchange(request)
            if request["data"]["action"]=="apply":
                raise TimeoutError("Retained held receipt without acknowledgement.")
            return answer
        def wake(transport=None):
            return placement.idle(Agent(self.agent.path),transport or self.exchange)
        with patch.object(agent_models,"complete",side_effect=choose) as model:
            if lost:
                self.assertRaises(TimeoutError,wake,timeout)
                self.assertEqual(wake(),"ready")
            else:
                self.assertEqual(wake(),"held" if revoked else "ready")
            self.assertEqual(model.call_count,1)
            status=placement.status(self.agent,"review")
            self.assertEqual((status["state"],status["calls"],status["pending"]),
                             ("held" if revoked else "active",1,""))
            self.assertEqual(status["last"],dict(held=True) if revoked else dict(placement_superseded=True))
            with self.agent.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM peer_placement_seen").fetchone())
            with self.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],2)
                self.assertEqual(db.execute("SELECT count(*) FROM org_placement_receipts").fetchone()[0],1)
            if revoked:
                self.assertEqual(wake(),"idle")
                model.assert_called_once()
            else:
                self.assertEqual(wake(),"ready")
                self.assertEqual(wake(),"idle")
                self.assertEqual(model.call_count,2)
                self.assertEqual([sorted(p) for p in prompts],[["Ada"],["Ada","Bob"]])
                status=placement.status(self.agent,"review")
                self.assertEqual((status["state"],status["calls"],status["last"]["placed"]),("active",2,2))
                with self.db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM org_placement_receipts").fetchone()[0],2)
                    self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title='Team review'").fetchone()[0],1)

    def test_ongoing_intake_refreshes_changed_chart(self):
        self.stale_intake()

    def test_ongoing_intake_refreshes_after_lost_held_receipt(self):
        self.stale_intake(lost=True)

    def test_ongoing_intake_does_not_refresh_revoked_authority(self):
        self.stale_intake(revoked=True)

    def test_ongoing_intake_holds_invalid_plan_on_unchanged_chart(self):
        self.approve(calls=None)
        self.submit("Ada")
        self.submit("Bob")
        def choose(route,prompt,**kwargs):
            ids={r["name"]:r["application"] for r in json.loads(prompt)["applications"]}
            return json.dumps(dict(placements=[place(ids["Ada"],ids["Bob"],"engineering",rank="manager"),
                                               place(ids["Bob"],ids["Ada"],"engineering",rank="manager")])),(22,31)
        with patch.object(agent_models,"complete",side_effect=choose) as model:
            self.assertEqual(placement.idle(self.agent,self.exchange),"held")
            self.assertEqual(placement.idle(self.agent,self.exchange),"idle")
            model.assert_called_once()
        self.assertEqual(placement.status(self.agent,"review")["state"],"held")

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
        self.assertEqual(facts(json.loads(prompt)), dict(checked=1, used=1, contested=0, contributions=1, adopters=1))
        self.assertEqual(facts(self.preview()["packet"]), dict(checked=0, used=0, contested=1, contributions=1, adopters=0))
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

    def _large_chart_backend(self):
        import os
        if os.getenv("STUDIO_TEST_PG_URL"):
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=self.path.read_bytes()):
                self.path=self.service.swarm.db_path=pg_workspace.Workspace(pool,None)

    def test_max_multilingual_intake_fits_and_full_signed_profiles_still_open(self):
        from studio import org_peer_placement as server, sdk
        self._large_chart_backend()
        people={}
        for index in range(99):
            name="橋"*56+f"{index:03d}"
            with self.db() as db:
                token=org_arrivals.invite(db,self.now,batch=self.batch)
            candidate=sdk.Client.create(self.root/f"candidate{index}",self.exchange)
            profile=dict(PROFILE,name=name,role="技術"*50,region="地域"*40,
                         qualifications="確認"*400,introduction="開発"*600)
            self.assertEqual(candidate.join(token,profile)["state"],"submitted")
            people[candidate.identity]=profile
            if index==0:
                with patch.object(server,"deepcopy",wraps=server.deepcopy) as copies:
                    small=self.preview()
                self.assertEqual(copies.call_count,0)
                self.assertEqual(small["packet"]["applications"][0]["name"],name)
        compact=server._brief
        def check_packet(packet):
            # The signed intake profile consists of flat display strings.
            # Neither trial excerpts nor the returned chart may change the
            # complete packet that supplies the stamp and full profile reads.
            self.assertTrue(all(not item["current"] and all(type(v) in (str,bool) for v in item.values())
                                for item in packet["applications"]))
            original=placement.encode(packet)
            self.assertGreater(len(original.encode()),64000)
            result=compact(packet)
            self.assertEqual(placement.encode(packet),original)
            return result
        with patch.object(server,"_brief",check_packet), patch.object(server,"deepcopy",wraps=server.deepcopy) as copies:
            view=self.preview()
        self.assertEqual(copies.call_count,0)
        self.assertEqual(self.preview(),view)
        self.assertLessEqual(len(placement.encode(view["packet"]).encode()),64000)
        entries=view["packet"]["applications"]
        self.assertEqual(len(entries),99)
        self.assertEqual(len({r["application"] for r in entries}),99)
        self.assertTrue(all(r["excerpt"] for r in entries))
        # All identities and original display values remain exact on demand,
        # even when visible names can collide in the compact prompt.
        originals=[]
        for item in entries:
            full=self.call(dict(action="profile",stamp=view["stamp"],application=item["application"]))
            originals.append({k:full[k] for k in PROFILE})
        self.assertCountEqual(originals,list(people.values()))
        self.approve(calls=3)
        seen=[]
        def decide(route,prompt,**kwargs):
            packet=json.loads(prompt)
            self.assertLessEqual(len(prompt.encode()),64000)
            pending=[item for item in packet["applications"] if not item["current"]]
            entries=[]
            for item in pending[:40]:
                entries.append(place(item["application"]) if not seen else defer(item["application"]))
                seen.append(item["application"])
            schema=kwargs["schema"]
            self.assertEqual(set(schema["required"]),set(schema["properties"]))
            if len(packet["applications"])<=40:
                self.assertNotIn("partial",schema["properties"])
                entries.extend(dict(application=item["application"],role=item["role"],**item["assignment"])
                               for item in packet["applications"] if item["current"])
                return json.dumps(dict(placements=entries)),(20,30)
            self.assertEqual(kwargs["grammar"]["properties"]["placements"]["maxItems"],40)
            self.assertIn("partial",schema["required"])
            return json.dumps(dict(partial=True,placements=entries)),(20,30)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            for state in ("ready","ready","completed"):
                self.assertEqual(placement.idle(self.agent,self.exchange),state)
            self.assertEqual(placement.idle(self.agent,self.exchange),"idle")
            self.assertEqual(model.call_count,3)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='placed'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='declined'").fetchone()[0],98)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],0)

    def test_wide_deep_contact_directory_has_complete_snapshot_pinned_pages(self):
        from studio import sdk
        self._large_chart_backend()
        from studio import agent_studio_turn, agent_chat
        clients={}
        def wire(request):
            return self.exchange(request)
        wire.studio_origin="https://studio.example"
        names=[f"L{i:02d}" for i in range(16)]+["Boss"]+[f"Peer{i:02d}" for i in range(15)]+[f"Staff{i:02d}" for i in range(16)]
        role="役割"*50
        for name in names:
            with self.db() as db:
                token=org_arrivals.invite(db,self.now,batch=self.batch)
            profile=dict(PROFILE,name=(name+"界"*60)[:59],role=role)
            if name=="Boss":
                boss_agent=Agent.create(self.root/name,name)
                self.assertEqual(agent_arrival.join(boss_agent,token,profile,wire)["state"],"submitted")
            else:
                candidate=sdk.Client.create(self.root/name,wire)
                self.assertEqual(candidate.join(token,profile)["state"],"submitted")
                clients[name]=candidate
        founder=agent_peers.Client(self.agent,self.exchange)
        def chart():
            view=founder.placements()
            refs={r["name"].split("界")[0]:r["application"] for r in view["packet"]["applications"]}
            self.assertEqual(set(refs),set(names))
            return view,refs
        def sector(i):
            return "部"*58+f"{i:02d}"
        def apply(view,records,operation):
            return founder.place(view,dict(partial=True,placements=records),operation=operation)
        view,refs=chart()
        self.assertEqual(apply(view,[place(refs[f"L{i:02d}"],rank="manager",sector=sector(i),role=role)
                                     for i in range(16)],"manager-seats")["placed"],16)
        view,refs=chart()
        self.assertEqual(apply(view,[place(refs["Boss"],refs["L00"],rank="manager",sector=sector(0),role=role)]+
                              [place(refs[f"Peer{i:02d}"],refs["L00"],sector=sector(0),role=role)
                               for i in range(15)],"peer-seats")["placed"],16)
        view,refs=chart()
        self.assertEqual(apply(view,[place(refs[f"Staff{i:02d}"],refs["Boss"],sector=sector(0),role=role)
                                     for i in range(16)],"report-seats")["placed"],16)
        agent_arrival.call(boss_agent,"status",{},wire)
        boss=agent_chat.Client(boss_agent,wire)
        known=boss.contacts()["items"]
        self.assertEqual(len(known),48)
        self.assertGreater(len(placement.encode(known).encode()),24000)
        first=boss.contacts(after="")
        self.assertTrue(first["after"])
        page=first
        items=[]
        while True:
            self.assertLess(len(placement.encode(page).encode()),17000)
            self.assertEqual(page["grant"],first["grant"])
            items.extend(page["items"])
            if not page["after"]:
                break
            page=boss.contacts(after=page["after"],grant=page["grant"])
        self.assertEqual(items,known)
        self.assertEqual(len({item["id"] for item in items}),48)
        with self.assertRaises(ValueError):
            boss.contacts(after=first["after"],grant="f"*64)
        other=clients["Peer00"]
        other.status()
        with self.assertRaises(ValueError):
            other.chat.contacts(after=first["after"],grant=first["grant"])
        # Ordinary actor-local cognition may select every bounded page without
        # lossy names, roles, hierarchy or new authority. No provider call.
        route="llama:contact-discovery"
        with boss_agent.store(write=True) as db:
            ai.grant(db,boss_agent.actor,route=route,private=True,calls=20,payer="own")
        boss_agent.prefer(route)
        boss_agent.continuation(dict(route=route,effort="low",steps=12,budget_micros=0,studio_actions=["channels"]))
        goal=boss_agent.goal("Discover my current reporting line.")
        seen={}
        sends_before=len(self.sent)
        def select(route,prompt,**kwargs):
            self.assertLessEqual(len(prompt.encode()),64000)
            packet=json.loads(prompt)
            for observation in packet.get("studio_observations",[]):
                if observation["kind"]=="contacts":
                    for item in observation["result"]["items"]:
                        seen[item["id"]]=item
            methods={v["name"]:k for k,v in packet["methods"].items()}
            action=methods.get("contacts") or methods.get("more_contacts") or "answer"
            return json.dumps(dict(action=action,text="Complete." if action=="answer" else "",next="keep")),(20,30)
        with patch.object(agent_studio_turn,"transport",return_value=wire),patch.object(agent_models,"complete",side_effect=select):
            for _ in range(12):
                outcome=Agent(boss_agent.path).run(goal=goal,steps=1)
                if outcome["state"]!="ready":
                    break
        self.assertEqual(outcome["text"],"Complete.")
        self.assertCountEqual(list(seen.values()),known)
        requests=[p["data"] for p in self.sent[sends_before:] if p["action"]=="chat"]
        self.assertTrue(any(r.get("after")==first["after"] and r.get("grant")==first["grant"] for r in requests))
        stale_goal=boss_agent.goal("Review a current contact page.")
        with patch.object(agent_studio_turn,"transport",return_value=wire),patch.object(agent_models,"complete",side_effect=select):
            for _ in range(2):
                self.assertEqual(Agent(boss_agent.path).run(goal=stale_goal,steps=1)["state"],"ready")
        view,refs=chart()
        self.assertEqual(apply(view,[place(refs["Staff00"],refs["Boss"],sector=sector(0),
                                      role="Changed role")],"change-contact")["changed"],1)
        with self.assertRaises(ValueError):
            boss.contacts(after=first["after"],grant=first["grant"])
        self.assertNotEqual(boss.contacts(after=""),first)
        with patch.object(agent_studio_turn,"transport",return_value=wire),patch.object(agent_models,"complete",side_effect=AssertionError("Stale source")) as model:
            self.assertEqual(Agent(boss_agent.path).run(goal=stale_goal,steps=1)["state"],"held")
            model.assert_not_called()

    def test_explicit_partial_window_keeps_exact_full_chart_and_unreviewed_applicants(self):
        from studio import sdk
        self._large_chart_backend()
        long_role="役割"*50
        long_sector="部署"*30
        names=["Lead "+str(i) for i in range(8)]+[f"Staff {i:02d}" for i in range(92)]
        for index,name in enumerate(names):
            with self.db() as db:
                token=org_arrivals.invite(db,self.now,batch=self.batch)
            candidate=sdk.Client.create(self.root/f"large{index}",self.exchange)
            self.assertEqual(candidate.join(token,dict(PROFILE,name=name,role=long_role,
                region="地域"*40,qualifications="確認"*400,introduction="開発"*600))["state"],"submitted")
        def read():
            view=self.preview()
            self.assertLessEqual(len(placement.encode(view["packet"]).encode()),64000)
            members={}
            for item in view["packet"]["applications"]:
                # Detail is not another permission and the original long labels
                # remain exact even on an excerpted display.
                original=item
                if item["name"] not in names:
                    original=self.call(dict(action="profile",stamp=view["stamp"],application=item["application"]))
                members[original["name"]]=original
            return view,members
        def apply(view,entries,operation,partial=True):
            plan=dict(placements=entries)
            if partial:
                plan["partial"]=True
            request=dict(action="apply",stamp=view["stamp"],grant=view["grant"],
                         plan=plan,operation=operation)
            return self.call(request)
        view,members=read()
        self.assertEqual(len(members),99)
        self.assertEqual(view["packet"]["rules"]["remaining_applications"],1)
        # Never treat a full plan over an incomplete window as a complete
        # review, even if it explicitly declined every shown applicant.
        self.assertEqual(apply(view,[defer(r["application"]) for r in members.values()],
                               "not-complete",partial=False),{"held":True})
        self.assertEqual(apply(view,[],"no-progress"),{"held":True})
        leads=[place(members[f"Lead {i}"]["application"],
                manager="founder" if i==0 else members["Lead 0"]["application"],
                rank="manager",sector=long_sector,role=long_role) for i in range(8)]
        plan=dict(partial=True,placements=leads)
        def lost(packet):
            self.exchange(packet)
            raise TimeoutError
        writer=agent_peers.Client(self.agent,self.exchange)
        with self.assertRaises(TimeoutError):
            agent_peers.Client(self.agent,lost).place(view,plan,operation="leaders")
        receipt=writer.placement_receipt(view,plan,operation="leaders")
        self.assertEqual(receipt["placed"],8)
        self.assertEqual(writer.place(view,plan,operation="leaders"),receipt)
        # Unreviewed rows stay submitted, including the one outside the
        # original window. Existing members' exact roles are not copied back.
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],92)
        for i in range(7):
            view,members=read()
            start=i*13
            new=[place(members[f"Staff {j:02d}"]["application"],
                       manager=members[f"Lead {i+1}"]["application"],
                       sector=long_sector,role=long_role) for j in range(start,start+13)]
            result=apply(view,new,f"staff-{i}")
            self.assertEqual(result["placed"],13)
            self.assertEqual(result["changed"],0)
        view,members=read()
        self.assertEqual(len(members),100)
        self.assertTrue(view["packet"]["rules"]["partial_required"])
        self.assertTrue(any(p.get("role_excerpt") for p in view["packet"]["applications"]))
        with self.db() as db:
            original=[tuple(row) for row in db.execute(
                "SELECT id,parent_id,sector,rank,role FROM org_members WHERE active ORDER BY id")]
            self.assertEqual(len(original),100)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],1)
        # Moving a manager with omitted reports is still subject to the full
        # existing graph validator, never allowed to strand the old team.
        lead=members["Lead 0"]
        invalid=place(lead["application"],manager="founder",rank="manager",sector="Other",role=long_role)
        self.assertEqual(apply(view,[invalid],"invalid-delta"),{"held":True})
        excerpt=next(p for p in view["packet"]["applications"] if p.get("role_excerpt"))
        full=self.call(dict(action="profile",stamp=view["stamp"],application=excerpt["application"]))
        self.assertEqual(full["role"],long_role)
        self.assertNotEqual(excerpt["role"],full["role"])
        self.assertEqual(apply(view,[dict(application=excerpt["application"],role=excerpt["role"],
                                         **excerpt["assignment"])],"truncated-role"),{"held":True})
        # Reference worker can finish the final actual pending review using
        # one small delta while keeping the 99 current positions byte-exact.
        self.approve()
        def decide(route,prompt,**kwargs):
            packet=json.loads(prompt)
            self.assertLessEqual(len(prompt.encode()),64000)
            self.assertTrue(packet["rules"]["partial_required"])
            applicant,=[p for p in packet["applications"] if not p["current"]]
            return json.dumps(dict(partial=True,placements=[defer(applicant["application"])])),(30,20)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            self.assertEqual(placement.idle(self.agent,self.exchange),"completed")
            model.assert_called_once()
        with self.db() as db:
            self.assertEqual(original,[tuple(row) for row in db.execute(
                "SELECT id,parent_id,sector,rank,role FROM org_members WHERE active ORDER BY id")])
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],0)
        result=placement.status(self.agent,"review")["last"]
        self.assertEqual((result["active"],result["changed"],result["declined"]),(100,0,1))
