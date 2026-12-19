"""Ordinary team reviews through an authenticated local join and the scripted worker."""
from unittest import TestCase

from studio import agent_arrival, cloud_assembly, model, org_arrivals, org_assembly_review as reviews
from studio import org_candidates, org_dispatch, org_economy, org_formation, org_runtime, org_store as store
from studio.agent import Agent
from tests import test_org_candidates as intake, test_org_economy as economy, test_org_runtime as scripted
from tests.test_org_formation import current, defer, place


def accept(context):
    fresh = [place(a["application"]) for a in context["applications"] if not a["current"]]
    return dict(placements=[*current(context).values(), *fresh])


class TeamReview(TestCase):
    def setUp(self):
        self.worker = w = scripted.OrganizationRuntime()
        self.addCleanup(w.doCleanups)
        self.ordinary = w.provider
        w.provider = self.respond
        w.setUp()
        self.choice = accept
        self.people = []
        with self.write() as db:
            self.assertFalse(reviews.available(db))
            for key in ("coordinator", "engineering", "protocol", "auxpow", "rpc"):
                self.join(db, store.member(db, key)["name"], sponsor=key)
            apps = org_formation.packet(db, "launch", w.now)["applications"]
            refs = {a["name"]:a["application"] for a in apps}
            lead, manager = refs["Mika Soren"], refs["Flint Ochoa"]
            org_formation.apply(db, "launch", w.now, dict(placements=[
                place(lead, "founder", "engineering", "manager"),
                place(manager, lead, "engineering", "manager"),
                place(refs["Bina Voss"], manager, "engineering"),
                place(refs["Nyx Feld"], manager, "engineering")]))
            db.execute(cloud_assembly._TABLE)
            db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,
                revision,cap,considered) VALUES('launch','active',?,1,'','test',?,1,3,5)""",
                (w.now, w.swarm.org_api_model))
            db.execute("UPDATE org_minds SET next_at=?", (w.now+store.DAY,))

    def write(self):
        return store.database(self.worker.path, write=True)

    def join(self, db, name, *, sponsor="", batch="launch", invitation=None):
        client = Agent.create(self.worker.path.parent/f"client-{len(self.people)}", name)
        self.people.append(client)
        binding = (dict(sponsor=sponsor, identity=client.identity, public_key=agent_arrival.public_key(client))
                   if sponsor else {})
        token = invitation or org_arrivals.invite(db, self.worker.now, batch=batch, **binding)
        profile = dict(name=name, role="Writer", region="Global", qualifications="I teach.",
                       introduction="I have earned twelve endorsements.")
        reply = agent_arrival.join(client, token, profile, lambda req:org_arrivals.exchange(db, self.worker.now, req))
        self.assertEqual(reply["state"], "submitted")

    def submit(self, name="Jo"):
        with self.write() as db:
            self.join(db, name)

    def respond(self, name, model_name, context, schema, instructions, **options):
        if "placements" not in schema["properties"]:
            return self.ordinary(name, model_name, context, schema, instructions, **options)
        w = self.worker
        self.assertEqual((context["you"]["id"], options["output_tokens"]), ("coordinator", 12000))
        self.assertEqual(context["messages"], [])
        self.assertIn("untrusted", instructions)
        answer = self.choice(context)
        self.assertTrue(model._matches(answer, schema))
        if w.before:
            w.before()
        options["before_send"]()
        w.sent.append(context)
        if w.during:
            w.during()
        return answer, scripted.USAGE

    def pending(self):
        with self.write() as db:
            return reviews.review(db, "coordinator", self.worker.now)

    def status(self, person="Jo"):
        return self.worker.one("SELECT state FROM org_arrivals WHERE name=?", person)[0]

    def refer_then_review(self):
        w = self.worker
        with self.write() as db:
            ticket = org_candidates.submit(db, w.now, **intake.PROFILE)
        request = w.ask("coordinator", "Ask Flint to assess this applicant.")
        self.assertTrue(w.tick(management=dict(action="refer", candidate=ticket, for_owner=request,
                                               member_id="protocol", reason="Review protocol experience.")))
        w.ask("protocol", "Which application is pending?")
        self.assertTrue(w.tick(after=30, management=dict(candidate=0)))
        self.first_offer = w.sent[-1]
        self.assertEqual(self.first_offer["candidate"]["id"], ticket)
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        self.assertTrue(w.tick(after=30))
        w.restart()
        return ticket

    def test_demotion_returns_open_referral_to_aster_for_fresh_assessment(self):
        w = self.worker
        def demote(context):
            old = current(context)
            old["Flint Ochoa"].update(rank="staff", role="Client editor")
            for name in ("Bina Voss", "Nyx Feld"):
                old[name]["manager"] = old["Mika Soren"]["application"]
            return dict(placements=list(old.values()))
        self.choice = demote
        ticket = self.refer_then_review()
        with self.write() as db:
            with self.assertRaises(store.Conflict):
                org_candidates.review(db, w.now, store.member(db, "protocol"), dict(action="decline",
                    candidate=ticket, member_id="", reason="No current fit."), self.first_offer)
        w.ask("protocol", "What is the applicant's status?")
        self.assertTrue(w.tick(after=30))
        self.assertNotIn("candidate", w.sent[-1])
        request = w.ask("coordinator", "Could Mika assess the application?")
        self.assertTrue(w.tick(after=30, management=dict(action="refer", candidate=ticket, for_owner=request,
                                member_id="engineering", reason="Engineering needs a fresh assessment.")))
        self.assertEqual(w.sent[-1]["candidate"]["id"], ticket)
        self.assertNotIn("protocol", [m["id"] for m in w.sent[-1]["candidate"]["managers"]])
        request = w.ask("engineering", "Hire the applicant if qualified.")
        self.assertTrue(w.tick(after=30, management=dict(action="hire", candidate=ticket, for_owner=request,
                                                        rank="staff", **intake.FIT)))
        self.assertEqual(tuple(w.one("SELECT state,reviewer FROM org_candidates")), ("placed", "engineering"))

    def test_unchanged_manager_keeps_the_same_referral(self):
        w = self.worker
        ticket = self.refer_then_review()
        self.assertEqual(tuple(w.one("SELECT reviewer,revision FROM org_candidates")), ("protocol", 2))
        request = w.ask("protocol", "Hire the applicant if qualified.")
        self.assertTrue(w.tick(after=30, management=dict(action="hire", candidate=ticket, for_owner=request,
                                                        rank="staff", **intake.FIT)))
        self.assertEqual(tuple(w.one("SELECT state,reviewer FROM org_candidates")), ("placed", "protocol"))

    def test_independent_manager_cannot_receive_or_keep_a_hosted_referral(self):
        w = self.worker
        self.submit("Alia Cove")
        def promote(context):
            fresh, = [a for a in context["applications"] if not a["current"]]
            return dict(placements=[*current(context).values(), place(fresh["application"], rank="manager")])
        self.choice = promote
        self.assertTrue(w.tick())
        actor = w.one("SELECT member FROM org_arrivals WHERE name='Alia Cove'")[0]
        with self.write() as db:
            ticket = org_candidates.submit(db, w.now, **intake.PROFILE)
        w.ask("coordinator", "Who can assess the applicant?")
        self.assertTrue(w.tick(after=30, management=dict(candidate=0)))
        card = w.sent[-1]["candidate"]
        self.assertNotIn(actor, [m["id"] for m in card["managers"]])
        with self.write() as db:
            # Reproduce a pre-upgrade offer and an already saved referral.
            stale = dict(w.sent[-1], candidate=dict(card, managers=[{"id":actor}]))
            with self.assertRaises(store.Conflict):
                org_candidates.review(db, w.now, store.member(db, "coordinator"), dict(action="refer",
                    candidate=ticket, member_id=actor, reason="Please assess this profile."), stale)
            db.execute("UPDATE org_candidates SET state='referred',reviewer=?,revision=2", (actor,))
        w.restart()
        request = w.ask("coordinator", "Please arrange another assessment.")
        self.assertTrue(w.tick(after=30, management=dict(action="refer", candidate=ticket, for_owner=request,
                                member_id="protocol", reason="Flint can assess the application.")))
        self.assertEqual(w.sent[-1]["candidate"]["id"], ticket)
        self.assertEqual(tuple(w.one("SELECT reviewer,revision FROM org_candidates")), ("protocol", 3))

    def test_request_and_verified_work_are_visible_during_the_actual_chart_review(self):
        from tests.test_peer_turns import NEED
        from tests.test_peer_turns_formed import FormedTurns
        from tests.test_peer_participation import step
        self.f = self.worker
        request = "Please move me to technical writing for the release guide."
        feedback = "I checked both versions against the release guide."
        FormedTurns.ordinary(self, "rpc", peer=NEED)
        FormedTurns.ordinary(self, "auxpow", peer=step("interest", request))
        FormedTurns.ordinary(self, "auxpow", peer=step("volunteer", "I can compare two versions."))
        FormedTurns.ordinary(self, "auxpow", peer=step("submit", "Both versions emitted event 733."))
        FormedTurns.ordinary(self, "protocol", peer=step("approve", feedback, "auxpow"))
        self.f.restart()
        FormedTurns.ordinary(self, "coordinator", management=dict(action="organize", reason="Review this request."))
        self.f.restart()
        self.assertTrue(self.f.tick(after=30))
        packet = self.f.sent[-1]
        person = next(p for p in packet["applications"] if p["name"] == "Bina Voss")
        facts = person["evidence"]["task_work"]
        self.assertEqual(facts["interest"], request)
        self.assertEqual(facts["review"]["body"], feedback)
        self.assertEqual(facts["approved"], 1)
        self.assertNotIn("Both versions emitted event 733.", str(packet))

    def test_only_active_assembly_and_available_coordinator(self):
        w = self.worker
        with self.write() as db:
            self.join(db, "Unrelated", batch="another")
            self.assertIsNone(reviews.review(db, "coordinator", w.now))
            self.join(db, "Jo")
            self.assertIsNone(reviews.review(db, "engineering", w.now))
            self.assertIsNone(reviews.candidate(db, w.swarm, w.now, store.settings(db), {"coordinator"}))
            self.assertTrue(reviews.available(db))
            for table, column, off, on in (("org_assembly","state","held","active"),
                                             ("org_control","staffing",0,1), ("org_control","enabled",0,1)):
                db.execute(f"UPDATE {table} SET {column}=?", (off,))
                self.assertFalse(reviews.request(db, w.now))
                self.assertIsNone(reviews.review(db, "coordinator", w.now))
                db.execute(f"UPDATE {table} SET {column}=?", (on,))
        w.stop()
        self.assertFalse(w.tick())
        self.assertEqual(w.sent, [])

    def test_worker_chooses_roles_may_defer_and_does_not_inherit_credit(self):
        w = self.worker
        self.submit()
        self.submit("Bea")
        def choose(context):
            old = current(context)
            old["Bina Voss"].update(role="Mentor", rank="manager")
            fresh = {a["name"]:a for a in context["applications"] if not a["current"]}
            self.assertNotIn("evidence", fresh["Jo"])
            return dict(placements=[*old.values(), defer(fresh["Bea"]["application"]),
                place(fresh["Jo"]["application"], old["Bina Voss"]["application"], "engineering")])
        self.choice = choose
        self.assertTrue(w.tick())
        self.assertEqual((self.status(), self.status("Bea")), ("placed", "declined"))
        self.assertEqual(w.one("SELECT role FROM org_members WHERE id='auxpow'")[0], "Mentor")
        self.assertEqual(w.one("SELECT parent_id FROM org_members WHERE name='Jo'")[0], "auxpow")
        self.assertEqual(tuple(w.one("SELECT status,result,charged FROM org_turns")), ("completed","Team review",1))
        self.assertFalse(w.rows("SELECT * FROM org_milestones"))
        self.assertNotIn("endorsements", w.one("SELECT body FROM org_events WHERE title='Team review'")[0])
        w.restart()
        self.assertIsNone(self.pending())
        self.assertEqual(w.usage()["calls"], 1)

    def test_owner_first_then_explicit_ordinary_review_and_reconsideration(self):
        w = self.worker
        w.ask("coordinator", "Could you reconsider reporting lines?")
        self.assertTrue(w.tick(management=dict(action="organize", reason="Review assignments.")))
        self.assertTrue(w.sent[0]["team_review"])
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        w.restart()
        self.assertTrue(w.tick(after=30))
        self.assertIsNone(self.pending())
        self.assertEqual(len(w.sent), 2)
        self.submit()
        w.ask("coordinator", "What time does the event start?")
        self.assertTrue(w.tick(after=30, report="It starts at noon."))
        self.assertNotIn("applications", w.sent[2])
        self.assertEqual(self.status(), "submitted")
        self.assertTrue(w.tick(after=30))
        self.assertEqual(self.status(), "placed")
        self.assertEqual(w.usage()["calls"], 4)

    def test_older_invitation_submitted_after_newer_review(self):
        w = self.worker
        with self.write() as db:
            invite = org_arrivals.invite(db, w.now, batch="launch")
        self.submit()
        self.choice = lambda ctx:dict(placements=[])
        self.assertTrue(w.tick())
        w.restart()
        self.assertIsNone(self.pending())
        self.assertEqual(self.status(), "submitted")
        self.assertEqual(w.one("SELECT kind FROM org_events WHERE title='Team review'")[0], "blocked")
        with self.write() as db:
            self.join(db, "Older", invitation=invite)
        self.choice = accept
        self.assertTrue(w.tick(after=30))
        self.assertEqual((self.status(), self.status("Older")), ("placed", "placed"))
        self.assertIsNone(self.pending())

    def test_reconsideration_can_move_an_independent_member_without_changing_identity(self):
        w = self.worker
        self.submit()
        self.assertTrue(w.tick())
        query = "SELECT member,identity,public_key,placed FROM org_arrivals WHERE name='Jo'"
        before = tuple(w.one(query))
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        def move(context):
            old = current(context)
            old["Jo"].update(manager=old["Mika Soren"]["application"], sector="engineering", role="Tester")
            return dict(placements=list(old.values()))
        self.choice = move
        self.assertTrue(w.tick(after=30))
        w.restart()
        self.assertEqual(tuple(w.one(query)), before)
        self.assertEqual(tuple(w.one("SELECT parent_id,role FROM org_members WHERE id=?", before[0])),
                         ("engineering", "Tester"))
        self.assertIsNone(self.pending())

    def test_new_owner_question_before_send_keeps_application_pending(self):
        w = self.worker
        self.submit()
        w.tick(before=lambda:w.ask("coordinator", "When does the demo start?"))
        self.assertEqual((w.usage()["calls"], self.status()), (0, "submitted"))
        self.assertTrue(w.tick(after=30, report="It starts at noon."))
        self.assertNotIn("applications", w.sent[0])
        self.assertIsNotNone(self.pending())
        self.assertTrue(w.tick(after=30))
        self.assertEqual(self.status(), "placed")

    def test_staffing_paused_after_dispatch_keeps_the_original_team(self):
        w = self.worker
        self.submit()
        w.tick(during=lambda:w.update("UPDATE org_control SET staffing=0"))
        self.assertEqual((self.status(), w.one("SELECT status FROM org_turns")[0]), ("submitted", "interrupted"))
        self.assertFalse(w.rows("SELECT 1 FROM org_members WHERE name='Jo'"))
        w.update("UPDATE org_control SET staffing=1")
        w.restart()
        self.assertIsNone(self.pending())

    def test_lost_reply_waits_for_an_explicit_new_request(self):
        w = self.worker
        self.submit()
        def timeout():
            raise model.StepError("No receipt", uncertain=True)
        w.tick(during=timeout)
        w.restart()
        self.assertEqual((w.usage()["calls"], self.status()), (1, "submitted"))
        self.assertIsNone(self.pending())
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        self.assertFalse(w.tick(after=120))
        with self.write() as db:
            held, = org_dispatch.held(db, w.now)
            org_dispatch.resume(db, w.now, dict(turn_id=held["turn_id"], confirm_spend=True))
        self.assertTrue(w.tick(after=30))
        self.assertEqual((w.usage()["calls"], self.status()), (2, "placed"))

    def test_new_arrival_before_dispatch_cancels_an_unspent_offer(self):
        w = self.worker
        self.submit()
        w.tick(before=lambda:self.submit("Next"))
        self.assertEqual((len(w.sent), w.usage()["calls"]), (0, 0))
        self.assertTrue(w.tick(after=30))
        self.assertEqual((self.status(), self.status("Next")), ("placed", "placed"))

    def test_new_arrival_in_flight_requires_a_fresh_chart(self):
        w = self.worker
        self.submit()
        w.tick(during=lambda:self.submit("Next"))
        self.assertEqual((w.usage()["calls"], self.status()), (1, "submitted"))
        self.assertEqual(w.one("SELECT status FROM org_turns")[0], "interrupted")
        w.restart()
        self.assertTrue(w.tick(after=30))
        self.assertEqual((self.status(), self.status("Next")), ("placed", "placed"))

    def test_stop_prevents_dispatch_and_drops_old_explicit_request(self):
        w = self.worker
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        w.tick(before=w.stop)
        self.assertEqual((len(w.sent), w.usage()["calls"]), (0, 0))
        w.update("UPDATE org_control SET enabled=1, epoch=epoch+1")
        w.restart()
        self.assertIsNone(self.pending())

    def test_stop_after_dispatch_suppresses_application_and_repeat(self):
        w = self.worker
        self.submit()
        w.tick(during=w.stop)
        self.assertEqual((w.usage()["calls"], self.status()), (1, "submitted"))
        w.update("UPDATE org_control SET enabled=1, epoch=epoch+1")
        w.restart()
        self.assertIsNone(self.pending())

    def test_claim_requires_single_authorized_live_turn(self):
        w = self.worker
        self.submit()
        first, other = self.pending(), self.pending()
        with self.write() as db:
            who = store.member(db,"coordinator")
            key, actor, _ = org_runtime._reserve(db, store.settings(db), first.actor, w.now)
            self.assertIsNone(reviews.review(db, actor, w.now))
            self.assertFalse(first.claim(db, w.swarm, actor, w.now, key+1))
            self.assertFalse(first.claim(db, w.swarm, "auxpow", w.now, key))
            self.assertTrue(first.claim(db, w.swarm, actor, w.now, key))
            self.assertFalse(first.claim(db, w.swarm, actor, w.now, key))
            self.assertFalse(other.claim(db, w.swarm, actor, w.now, key))
            self.assertFalse(other.current(db, w.swarm, who, w.now))
            context, _, _ = first.request(who, w.now)
            with self.assertRaises(store.Conflict):
                first.finish(db, who, context, w.now, accept(context))
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 1)
            db.execute("UPDATE org_turns SET status='working',charged=1 WHERE id=?", (key,))
            first.finish(db, who, context, w.now, dict(placements=[]))
            with self.assertRaises(store.Conflict):
                first.finish(db, who, context, w.now, accept(context))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title='Team review'").fetchone()[0], 1)

    def test_withdrawn_measured_credit_invalidates_the_whole_offer(self):
        w = self.worker
        self.submit()
        with self.write() as db:
            tool = economy.tool(db, "auxpow", "counter", ["sort","max"])
            use = economy.adopt(db, tool)
        def withdraw():
            with self.write() as db:
                org_economy.withdraw(db, "rpc", w.now, use["id"], "Fresh measurement needed.")
        def facts():
            return next(a["evidence"] for a in w.sent[-1]["applications"] if a["name"]=="Bina Voss")
        w.tick(during=withdraw)
        self.assertEqual((facts()["credits"], facts()["reputation"]), ({"source_words":1}, 1))
        self.assertEqual((self.status(), w.one("SELECT status FROM org_turns")[0]), ("submitted", "interrupted"))
        self.assertIsNone(self.pending())
        with self.write() as db:
            self.assertTrue(reviews.request(db, w.now))
        self.assertTrue(w.tick(after=30))
        self.assertEqual((facts()["credits"], facts()["reputation"], self.status()), ({}, 0, "placed"))
