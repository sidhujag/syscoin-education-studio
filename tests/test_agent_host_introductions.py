"""Signed invitations and real operator slots with synthetic providers."""
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_hiring as hiring, agent_inference
from studio import agent_local, agent_memory, agent_models, org_arrival_mail, org_arrivals, org_shared_work
from studio.agent import Agent
from studio.agent_store import digest
from tests import test_agent_host as provider, test_agent_hiring as team, test_agent_resource_turn as turns
from tests.test_agent_arrival import PROFILE
from tests.native_signed_checks import stored_text
from tests.native_work_fixture import actual_functions


INTRO = "I like finding overlooked cases and would like to test a fresh build."
NOTE = "I will compare the periwinkle catalog before making recommendations."
STYLE = "Work from the smallest reproducible example."


class Personal(TestCase):
    def setUp(self):
        h = self.h = provider.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.f = h.f
        self.now = team.NOW
        self.enterContext(patch.object(agent_local,"now",side_effect=lambda: self.now))
        self.model = self.enterContext(patch.object(agent_models,"complete",side_effect=self.choose))
        self.decision = "join"
        self.style, self.note = STYLE, NOTE
        self.h.cfg = self.config()

    def config(self, **changes):
        return self.f.load(**dict(dict(self_start=True, grants=[team.LOCAL], memory=True), **changes))

    def choose(self, route, prompt, **kw):
        name={"join":"join_studio","read":"read_public_guide","decline":"decline_invitation"}[self.decision]
        fields=actual_functions(kw)[name]["properties"]
        values=dict(introduction=INTRO,query="startup",profile=self.style,private_note=self.note)
        return agent_models.NativeTurn("",dict(id="invite",name=name,
            arguments={key:values[key] for key in fields})), (73,19)

    def info(self):
        return hiring.summary(self.h.provider,self.h.cfg)

    def child(self, index=0):
        return Agent(self.h.fleet.slot(self.info()["slots"][index]["slot"]))

    def team(self, *, send=None, cfg=None, parallel=1):
        fleet = agent_cloud.Fleet(self.h.fleet.directory,self.h.fleet._key)
        if not send:
            def send(packet):
                self.f.sent.append(packet)
                with self.f.db() as db:
                    return org_arrivals.exchange(db,self.now,packet,handler=org_arrival_mail.handle,
                                                 deployment="test-build")
        send.studio_origin = self.h.cfg.origin
        return hiring.run_team(fleet,cfg or self.h.cfg,transport=send,parallel=parallel)

    def actions(self, action):
        return [p for p in self.f.sent if p["action"]==action and p["identity"]!=self.f.agent.identity]

    def reserve(self, **opts):
        self.assertEqual(self.h.sweep(),"idle")
        ref = self.h.request(**opts)
        self.assertEqual(self.h.sweep(),"completed")
        response = self.h.result(ref)["response"]
        self.assertEqual(response,dict(people=[dict(name=PROFILE["name"],state="invited")]))
        self.model.assert_not_called()
        return self.child()

    def invitation(self, child):
        with child.store() as db:
            operation = db.execute("SELECT operation FROM operator_offer").fetchone()[0]
            return hiring._offer(db,operation)["invitation"]

    def stamp(self, child):
        with child.store() as db:
            return hiring._grants(db,child)

    def test_config_is_explicit_and_preserves_old_terms(self):
        for value in [dict(grants=[]),dict(grants=[dict(route="local:extractive",calls=3)]),
                      dict(self_start=1),dict(self_start="yes")]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.config(**value)
        with self.assertRaises(ValueError):
            self.f.load(team.EMAIL,grants=[team.LOCAL],self_start=True)
        old = self.f.load(grants=[team.LOCAL],memory=True)
        # Exact pre-continuation term payload, not the current dataclass shape.
        data = {key:getattr(old,key) for key in (
            "parent","origin","mode","sender","key_env","grants","memory",
            "resources","owner_resources","participate","allow_paid_participation","oversee_participation")}
        historical = digest(data)
        self.assertIsNone(old.continuation)
        self.assertEqual(hiring._terms(self.h.cfg),historical)
        self.assertEqual(hiring._terms(old),historical)
        terms = dict(route=team.LOCAL["route"],effort="low",steps=4,budget_micros=0,
                     observation_sources=["studio_chat"],observation_wake=True)
        extended = self.config(continuation=terms)
        self.assertEqual(hiring._terms(extended),digest(dict(data,continuation=terms)))
        self.assertNotEqual(hiring._terms(extended),historical)
        self.assertFalse(old.self_start)
        self.h.sweep(cfg=old)
        old_host, = self.h.hosts()
        self.h.sweep()
        new_host, = self.h.hosts()
        self.assertNotEqual(old_host["host"],new_host["host"])
        self.assertIn("introduce themselves",str(new_host))

    def test_silent_seat_keeps_its_grant_when_later_hires_self_start(self):
        child = self.f.invite(self.config(self_start=False))
        with self.f.agent.store() as db:
            self.assertEqual(db.execute("SELECT self_start FROM operator_hires").fetchone()[0],0)
        self.f.place()
        self.assertEqual(self.team(),["idle"])
        before = self.stamp(child)
        self.assertEqual(self.team(),["idle"])
        self.h.sweep()
        ref = self.h.request("later",args=dict(people=[team.OTHER]))
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.h.result(ref)["response"]["people"][0]["state"],"invited")
        with self.f.agent.store() as db:
            self.assertEqual([r["self_start"] for r in hiring._slots(db)],[0,1])
        self.assertEqual(self.stamp(child),before)
        self.assertFalse(self.actions("welcome"))
        self.model.assert_not_called()

    def test_cold_delivery_application_then_placement_never_copy_other_slots(self):
        child = self.reserve()
        self.assertFalse(self.actions("join"))
        self.assertFalse(self.actions("welcome"))
        self.assertFalse(self.actions("voice"))
        self.assertFalse(self.actions("status"))
        self.assertEqual(self.info()["slots"][0]["state"],"invited")
        token = self.invitation(child)
        self.assertTrue(token.startswith("join1_"))
        stamp = self.stamp(child)
        with child.store() as db:
            self.assertFalse(agent_memory._present(db))
            self.assertFalse(wire._link(db)["reference"])
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        with self.h.provider.store() as db:
            self.assertNotIn(token.encode(),db.serialize())
        self.assertNotIn(token,str(self.info()))
        self.assertNotIn(token,str(self.f.sent))
        files=set(self.h.fleet.directory.glob("*.sqlite3"))
        self.assertIn(child.path.file,files)
        self.assertIn(self.h.provider.path.file,files)
        for file in files:
            self.assertNotIn(token.encode(),file.read_bytes())
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(len(self.actions("join")),1)
        self.assertEqual(self.actions("join")[0]["identity"],child.identity)
        self.assertNotIn(token,str(self.model.call_args))
        self.assertNotIn("Lena's private store",str(self.model.call_args))
        self.assertNotIn(NOTE,str(self.f.sent))
        self.assertEqual(self.team(),["submitted"])
        with self.f.db() as db:
            item, = db.execute("SELECT * FROM org_arrivals WHERE identity=%s",(child.identity,))
            self.assertEqual((item["state"],item["introduction"]),("submitted",INTRO))
            for field in set(PROFILE)-{"introduction"}:
                self.assertEqual(item[field],PROFILE[field])
            self.assertNotIn(NOTE,stored_text(db))
        self.f.place()
        self.assertEqual(self.team(),["placed"])
        self.assertFalse(self.invitation(child))
        self.assertEqual(self.stamp(child),stamp)
        self.assertEqual(child.memory()["profile"],STYLE)
        self.assertIn(NOTE,str(child.recall("periwinkle")))
        self.assertFalse(self.f.agent.recall("periwinkle"))
        child.memory(enabled=False)
        self.assertEqual(self.team(),["idle"])
        self.assertFalse(child.memory()["enabled"])
        self.assertEqual(self.model.call_count,1)

    def test_memory_is_optional_and_no_copy_of_a_coordinator_profile(self):
        self.style = self.note = ""
        child = self.reserve()
        self.assertEqual(self.team(),["submitted"])
        self.f.place()
        self.assertEqual(self.team(),["placed"])
        with child.store() as db:
            self.assertIsNone(agent_memory.settings(db))
            self.assertFalse(db.execute("SELECT 1 FROM memories").fetchone())

    def test_another_host_allows_its_own_signed_worker_to_read_before_joining(self):
        self.h.second_host()
        self.h.cfg = self.config(parent="provider",audience=[wire.public_key(self.f.agent)],memory=False)
        self.f.sent.clear()
        child = self.reserve()
        self.decision = "read"
        self.assertEqual(self.team(),["waiting"])
        self.assertFalse(self.actions("join"))
        self.decision = "join"
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.actions("welcome")[-1]["data"],dict(query="@guides:startup"))
        self.assertNotIn("private_note",actual_functions(self.model.call_args.kwargs)["join_studio"]["properties"])
        self.assertEqual(self.actions("join")[0]["identity"],child.identity)
        self.assertEqual(hiring.summary(self.f.agent,self.f.load())["used"],0)

    def test_decline_never_uses_the_draft_as_an_application(self):
        self.decision = "decline"
        child = self.reserve()
        self.assertEqual(self.team(),["declined"])
        self.assertFalse(self.invitation(child))
        self.assertEqual(self.team(),[])
        self.assertFalse(self.actions("join"))
        self.assertEqual(self.info()["slots"][0]["state"],"declined")
        self.assertEqual(self.model.call_count,1)

    def test_missing_signed_reply_then_expired_deadline_checks_original_status(self):
        child = self.reserve()
        def lose(packet):
            reply = self.h.send(packet)
            if packet["action"]=="join":
                raise TimeoutError
            return reply
        self.assertEqual(self.team(send=lose),["waiting"])
        self.now += org_arrivals.TTL+1
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(len(self.actions("join")),1)
        self.assertEqual(wire.receipt(child)["state"],"submitted")
        self.f.place()
        self.assertEqual(self.team(),["placed"])
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.info()["remaining"],1)

    def test_pause_and_resume_after_submission_checks_placement_without_another_decision(self):
        child = self.reserve()
        self.assertEqual(self.team(),["submitted"])
        child.pause()
        self.f.place()
        self.assertEqual(self.team(),["paused"])
        child.resume()
        self.assertEqual(self.team(),["placed"])
        self.assertEqual(len(self.actions("join")),1)
        self.assertEqual(self.model.call_count,1)

    def test_parent_pause_while_welcome_in_flight_stops_first_charge(self):
        self.reserve()
        def pause(packet):
            result = self.h.send(packet)
            self.f.agent.pause()
            return result
        self.assertEqual(self.team(send=pause),["held"])
        self.assertFalse(self.actions("join"))
        self.model.assert_not_called()
        self.f.agent.resume()
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(self.model.call_count,1)

    def test_parent_paused_during_model_waits_then_uses_same_decision(self):
        self.reserve()
        def pause(*args,**kwargs):
            self.f.agent.pause()
            return self.choose(*args,**kwargs)
        self.model.side_effect = pause
        self.assertEqual(self.team(),["held"])
        self.assertFalse(self.actions("join"))
        self.assertEqual(self.team(),["paused"])
        self.f.agent.resume()
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(self.model.call_count,1)

    def test_studio_revocation_before_wake_retires_without_model_or_join(self):
        self.reserve()
        with self.f.db() as db:
            org_shared_work.change(db,self.now,"Verify the build",False)
        self.assertEqual(self.team(),["expired"])
        self.assertEqual(self.team(),[])
        self.assertEqual(self.info()["used"],0)
        self.model.assert_not_called()
        self.assertFalse(self.actions("join"))

    def test_expired_unresponsive_worker_releases_one_seat_and_retains_its_history(self):
        self.h.cfg = self.config(max_agents=1)
        child = self.reserve()
        self.assertEqual(self.info()["remaining"],0)
        child.remember("Private periwinkle marker.")
        child.pause()
        self.assertEqual(self.team(),["paused"])
        self.now += org_arrivals.TTL
        self.assertEqual(self.team(),["expired"])
        self.assertFalse(self.invitation(child))
        self.assertTrue(child.recall("periwinkle"))
        self.assertEqual(self.team(),[])
        self.assertEqual((self.info()["used"],self.info()["remaining"]),(0,1))
        self.assertFalse(self.actions("join"))
        self.model.assert_not_called()
        ref = self.h.request("replacement",args=dict(people=[team.OTHER]))
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.h.result(ref)["response"]["people"][0]["state"],"invited")
        self.assertEqual([s["state"] for s in self.info()["slots"]],["expired","invited"])
        self.assertNotEqual(self.child(1).identity,child.identity)

    def test_operator_pause_configuration_and_signed_identity_hold_unspent_turn(self):
        child = self.reserve()
        self.f.agent.pause()
        self.assertEqual(self.team(),["paused"])
        self.f.agent.resume()
        self.assertEqual(self.team(cfg=self.config(self_start=False)),["held"])
        self.assertEqual(self.team(cfg=self.config(memory=False)),["check slot"])
        with child.store(write=True) as db:
            agent_inference.revoke(db,child.actor,team.LOCAL["route"])
        self.assertEqual(self.team(),["held"])
        self.assertEqual(self.team(),["held"])
        self.assertFalse(self.actions("join"))
        self.model.assert_not_called()
        self.assertFalse(self.actions("welcome"))

    def test_lost_host_progress_ack_reuses_original_grant_token_and_slot(self):
        self.h.sweep()
        ref = self.h.request()
        activate = hiring._activate
        with patch.object(hiring,"_activate",side_effect=TimeoutError):
            self.assertEqual(self.h.sweep(),"held")
        child = self.child()
        token, grant = self.invitation(child), self.stamp(child)
        self.assertEqual(self.team(),[])
        self.assertIs(hiring._activate,activate)
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.h.result(ref)["response"]["people"][0]["state"],"invited")
        self.assertEqual((self.invitation(child),self.stamp(child)),(token,grant))
        self.assertEqual(len([p for p in self.f.sent if p["data"].get("action")=="fulfill"]),1)
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(len(self.actions("join")),1)
        self.assertEqual(self.model.call_count,1)

    def test_interrupted_pre_activation_can_only_expire_on_ordinary_wakes(self):
        self.h.sweep()
        self.h.request()
        with patch.object(hiring,"_activate",side_effect=TimeoutError):
            self.assertEqual(self.h.sweep(),"held")
        self.assertEqual(self.team(),[])
        self.assertEqual(self.info()["used"],1)
        self.now += org_arrivals.TTL
        self.assertEqual(self.team(),["expired"])
        self.assertEqual(self.info()["used"],0)
        self.assertFalse(self.actions("welcome"))
        self.assertFalse(self.actions("join"))
        self.model.assert_not_called()

    def test_private_direct_operator_launcher_uses_the_same_managed_worker(self):
        cfg = self.h.cfg
        child = self.f.private(cfg)
        with self.f.db() as db:
            token = org_arrivals.invite(db, self.now, batch=self.f.batch,identity=child.identity,
                                        public_key=wire.public_key(child))
        with self.assertRaises(ValueError):
            hiring.activate(self.f.agent,cfg,"first")
        self.assertEqual(hiring.stage_private(self.f.agent,cfg,"first",child,token,
                         transport=self.h.send,current=lambda: True),"invited")
        with self.f.db() as db:
            other = org_arrivals.invite(db, self.now, batch=self.f.batch)
        with self.assertRaises(ValueError):
            hiring.stage_private(self.f.agent,cfg,"first",child,other,
                                 transport=self.h.send,current=lambda: True)
        self.assertEqual(self.invitation(child),token)
        self.assertFalse(self.actions("join"))
        self.model.assert_not_called()
        self.assertEqual(self.team(),["submitted"])
        self.assertEqual(self.model.call_count,1)

    def test_unknown_inference_never_submits_a_profile_or_buys_another_choice(self):
        self.reserve()
        self.model.side_effect = TimeoutError
        self.assertEqual(self.team(),["unknown"])
        self.assertEqual(self.team(),["unknown"])
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(self.actions("join"))
        self.now += org_arrivals.TTL+1
        self.assertEqual(self.team(),["expired"])
        self.assertEqual(self.info()["used"],0)

    def test_parallel_members_keep_unknown_receipts_and_applications_separate(self):
        self.h.sweep()
        ref = self.h.request(args=dict(people=[PROFILE,team.OTHER]))
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.h.result(ref)["response"]["people"],
                         [dict(name=p["name"],state="invited") for p in (PROFILE,team.OTHER)])
        first, second = self.child(0), self.child(1)
        self.assertNotEqual(self.invitation(first),self.invitation(second))
        self.assertNotEqual(wire.public_key(first),wire.public_key(second))
        def choose(route,prompt,**kw):
            if PROFILE["name"] in prompt:
                raise TimeoutError
            return self.choose(route,prompt,**kw)
        self.model.side_effect = choose
        self.assertEqual(self.team(parallel=2),["unknown","submitted"])
        self.assertEqual(self.team(parallel=2),["unknown","submitted"])
        self.assertEqual(self.model.call_count,2)
        self.assertEqual([p["identity"] for p in self.actions("join")],[second.identity])
        self.assertIsNone(wire.receipt(first))
        self.assertEqual(wire.receipt(second)["state"],"submitted")

    def test_voice_waits_for_actual_placement_and_never_reinstalls_grants(self):
        from dataclasses import replace
        self.h.cfg=replace(self.f.paired_voice_config(local=True,self_start=True),memory=True)
        child = self.reserve()
        stamp = self.stamp(child)
        self.assertEqual(self.team(),["submitted"])
        self.assertFalse(self.actions("voice"))
        self.f.place()
        self.assertEqual(self.team(),["placed"])
        self.assertEqual(self.team(),["idle"])
        changes = [r["data"] for r in self.actions("voice") if "enabled" in r["data"]]
        self.assertEqual([r["enabled"] for r in changes],[True])
        self.assertEqual(self.stamp(child),stamp)


class Reports(TestCase):
    def setUp(self):
        t = self.t = turns.Resources()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.method = "launch_workers"
        t.args = dict(people=[PROFILE])
        t.h.cfg = t.f.load(grants=[team.PAID],self_start=True)
        self.assertEqual(t.h.sweep(),"idle")

    def report(self):
        t = self.t
        t.ask("Invite a release reviewer.")
        self.assertEqual(t.wake(),"ready")
        self.assertEqual(t.wake(),"waiting")
        self.assertEqual(t.h.sweep(),"completed")
        self.assertEqual(t.wake(),"completed")
        self.assertEqual(len(t.calls),3)
        self.assertEqual(t.model.call_count,2)
        self.assertEqual(t.answers(),[t.calls[-1]["receipt"]["owner_report"]])
        receipt = t.calls[-1]["receipt"]["response"]
        for value in (*team.pool.VALUES,*team.pool.NAMES,"join1_","hire-"):
            self.assertNotIn(value,str(t.calls))
        return receipt

    def test_missing_private_credentials_return_visible_unavailability_before_reservation(self):
        self.t.result = "The host needs its operator to configure inference first."
        del os.environ[team.pool.NAMES[0]]
        receipt = self.report()
        self.assertEqual(receipt["state"],"unavailable")
        self.assertIn("couldn't start", self.t.answers()[0])
        self.assertIn("inference grant",receipt["reason"])
        self.assertEqual(receipt["people"],[])
        self.assertEqual(hiring.summary(self.t.f.agent,self.t.h.cfg)["used"],0)

    def test_receipt_only_claims_a_private_invitation(self):
        self.t.result = "The worker has an invitation and has not applied yet."
        self.assertEqual(self.report(),dict(people=[dict(name=PROFILE["name"],state="invited")]))
        self.assertIn(PROFILE["name"] + " — invited", self.t.answers()[0])
        self.assertFalse(any(p["action"]=="join" and p["identity"]!=self.t.f.agent.identity
                             for p in self.t.f.sent))
