"""Trusted intake on a disposable Studio. No sessions, accounts, imports or remote workers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import model, org_brain, org_candidates as intake, org_capacity, org_dispatch
from studio import org_reviews, org_roster as roster, org_store as store


NOW = 1_800_000_000
PROFILE = dict(binding="fedcba9876543210"*2, intended_role="Research engineer",
               qualifications="Compared release packages on three platforms and documented differences.")
FIT = dict(role="Packaging specialist", region="Global", reason="We need release comparisons on all platforms.")


class Placement(TestCase):
    def journey(self,interrupt=None):
        from tests.test_org_runtime import OrganizationRuntime
        worker=OrganizationRuntime()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        with store.database(worker.path,write=True) as db:
            ticket=intake.submit(db,worker.now,**PROFILE)
            self.assertEqual(intake.status(db,ticket)["state"],"submitted")
        self.assertTrue(worker.tick(management=dict(candidate=ticket,action="refer",member_id="engineering",
                                                    reason="Engineering needs release comparisons.")))
        self.assertEqual(worker.sent[-1]["you"]["id"],"coordinator")
        self.assertEqual(worker.sent[-1]["candidate"]["id"],ticket)
        worker.restart()
        def during():
            if interrupt=="staffing":
                worker.update("UPDATE org_control SET staffing=0")
            if interrupt=="stop":
                worker.stop()
        self.assertTrue(worker.tick(after=5,management=dict(candidate=ticket,action="hire",rank="staff",**FIT),
                                    during=during))
        self.assertEqual(worker.sent[-1]["you"]["id"],"engineering")
        self.assertEqual(worker.sent[-1]["candidate"]["id"],ticket)
        self.assertNotIn(PROFILE["binding"],str(worker.sent))
        self.assertEqual(len(worker.sent),2)
        worker.restart()
        with store.database(worker.path) as db:
            status=intake.status(db,ticket)
            self.assertEqual(status["state"],"referred" if interrupt else "placed")
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='hire'").fetchone()[0],
                             0 if interrupt else 1)
            if interrupt:
                self.assertIsNone(status["member_id"])
            else:
                actor=status["member_id"]
                self.assertEqual(intake.binding(db,actor),PROFILE["binding"])
                member=store.member(db,actor)
                self.assertEqual((member["rank"],member["parent_id"],member["role"]),
                                 ("staff","engineering",FIT["role"]))
                self.assertEqual(db.execute("SELECT assessment FROM org_candidates WHERE id=?",(ticket,)).fetchone()[0],
                                 FIT["reason"])
                self.assertNotIn(FIT["reason"],str([r[0] for r in db.execute(
                    "SELECT body FROM org_events WHERE kind='hire' UNION ALL SELECT body FROM org_notes WHERE source='Hiring decision'")]))

    def test_manager_places_a_new_member_after_referral(self):
        self.journey()

    def test_placement_obeys_stop_in_flight(self):
        self.journey("stop")

    def test_placement_obeys_disabled_staffing(self):
        self.journey("staffing")

    def test_failed_placement_leaves_independent_owner_dm_pending(self):
        from tests.test_org_runtime import OrganizationRuntime
        f=OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            ticket=intake.submit(db,f.now,**PROFILE)
        lead="engineering-team"
        self.assertTrue(f.tick(management=dict(candidate=ticket,action="refer",member_id=lead,
                                                reason="Consider a role.")))
        dm=f.owner_action("message",member_id=lead,body="Who do you report to?")["event_id"]
        answer="I report to Mika Soren."
        self.assertTrue(f.tick(after=5,report=answer,management=dict(candidate=ticket,for_owner=0,action="hire",
                              rank="staff",role="RPC engineer",region="Global",reason="Assess the client.")))
        f.restart()
        self.assertTrue(f.one("SELECT unread FROM org_events WHERE id=?",dm)[0])
        self.assertTrue(f.tick(after=5,report=answer,management=dict(candidate=0,for_owner=0)))
        self.assertEqual(f.one("""SELECT e.body FROM org_chat_answers a JOIN org_events e ON e.id=a.report
            WHERE a.message=?""",dm)[0],answer)


class Candidates(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.db"
        store.init(self.path, NOW-10)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1, budget=96")
            self.ticket = intake.submit(db, NOW, **PROFILE)

    def packet(self, db, actor="coordinator", **extra):
        who = store.member(db, actor)
        ctx = dict(dict(you=dict(id=actor), messages=[]), **extra)
        schema = org_brain.schema(who["rank"] != "staff", {})
        guide = intake.offer(db, NOW, who, ctx, schema)
        self.assertNotIn(PROFILE["binding"], str((ctx, schema, guide)))
        if "candidate" in ctx:
            self.assertIn("unverified", guide)
            self.assertEqual(intake.offer(db, NOW, who, ctx, schema), "")
            self.assertEqual(schema["properties"]["management"]["required"].count("candidate"), 1)
            self.assertFalse(ctx["candidate"]["verified"])
            self.assertEqual(ctx["candidate"]["qualifications"], PROFILE["qualifications"])
            self.assertTrue(model._matches(dict(action="", member_id="", rank="", role="", region="",
                reason="", candidate=0), schema["properties"]["management"]))
        return ctx

    def refer(self, db, actor="engineering", context=None):
        ctx = context or self.packet(db)
        return intake.review(db, NOW, store.member(db, "coordinator"),
            dict(action="refer", candidate=self.ticket, member_id=actor, reason=FIT["reason"]), ctx)

    def place(self, db, actor="engineering", context=None, **changes):
        ctx = context or self.packet(db, actor)
        proposal = dict(dict(action="hire", candidate=self.ticket, member_id="", rank="staff", **FIT), **changes)
        return intake.hire(db, NOW, store.member(db, actor), proposal, ctx, **FIT)

    def test_submission_and_repeat_create_no_identity_or_turn_and_offer_only_to_aster(self):
        with store.database(self.path, write=True) as db:
            self.assertEqual(intake.submit(db, NOW+1, **PROFILE), self.ticket)
            self.assertEqual(intake.status(db, self.ticket), dict(state="submitted", member_id=None))
            self.assertIsNone(intake.binding(db, "engineering"))
            self.assertFalse(db.execute("SELECT 1 FROM org_members WHERE created_at>=?", (NOW,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events").fetchone())
            self.assertEqual(self.packet(db)["candidate"]["id"], self.ticket)
            for actor in ("engineering", "rpc"):
                self.assertNotIn("candidate", self.packet(db, actor))
            for extra in (dict(group_request={}), dict(voice_request={}), dict(simulation=True), dict(public=True),
                          dict(shared=True), dict(messages=[dict(sender="marketing")]),
                          dict(group_chats=[dict(posts=[dict(body="Shared")])])):
                self.assertNotIn("candidate", self.packet(db, **extra))

    def test_intake_cannot_supply_an_actor_authority_credentials_or_history(self):
        with store.database(self.path, write=True) as db:
            for change in (dict(binding="engineering"), dict(binding="x"*32), dict(intended_role=""),
                           dict(qualifications=""), dict(qualifications="Contact person@example.invalid"),
                           dict(qualifications="Changed after submission."), dict(qualifications=PROFILE["binding"])):
                with self.assertRaises(ValueError):
                    intake.submit(db, NOW, **dict(PROFILE, **change))
            for key in ("member_id", "name", "rank", "history", "credentials"):
                with self.assertRaises(TypeError):
                    intake.submit(db, NOW, **PROFILE, **{key:"engineering"})
            self.assertEqual(db.execute("SELECT count(*) FROM org_candidates").fetchone()[0], 1)

    def test_review_profile_accepts_project_evidence_and_omits_personal_contact(self):
        with store.database(self.path,write=True) as db:
            for contact in ("Call +12025550104","Contact 202-555-0196 for details",
                            "Reach me at 2025550196","Phone +44 20 7946 0812"):
                for field in ("qualifications","intended_role"):
                    profile=PROFILE|{"binding":"e"*32,field:contact}
                    with self.assertRaisesRegex(ValueError,"contact"):
                        intake.submit(db,NOW,**profile)
            self.assertGreater(intake.submit(db,NOW,**(PROFILE|dict(binding="e"*32,
                qualifications="QA on mobile build 12345678. Improved reach to 12000000 impressions. "
                "Checked 1000000000 lines with version 3.10.132 on 2026-12-17."))),self.ticket)

    def test_private_referral_and_manager_chosen_role_commit_once_across_restarts(self):
        with store.database(self.path, write=True) as db:
            card = self.packet(db)
            self.assertIn("referred", self.refer(db, context=card))
            with self.assertRaises(ValueError):
                self.refer(db, context=card)
        store.init(self.path, NOW)
        with store.database(self.path, write=True) as db:
            self.assertNotIn("candidate", self.packet(db, "marketing"))
            ctx = self.packet(db, "engineering")
            new = self.place(db, context=ctx)
            self.assertRegex(new, r"^member-[0-9a-f]{32}$")
            m = store.member(db, new)
            self.assertEqual((m["parent_id"],m["rank"],m["role"],m["turns"]),
                             ("engineering","staff",FIT["role"],0))
            self.assertEqual(org_reviews.level(db, new), 0)
            self.assertFalse(db.execute("SELECT 1 FROM org_milestones WHERE member_id=?", (new,)).fetchone())
            with self.assertRaises(ValueError):
                self.place(db, context=ctx)
        store.init(self.path, NOW+1)
        with store.database(self.path, write=True) as db:
            self.assertEqual(intake.submit(db, NOW+1, **PROFILE), self.ticket)
            self.assertEqual(intake.status(db, self.ticket), dict(state="placed", member_id=new))
            self.assertEqual(intake.binding(db, new), PROFILE["binding"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='hire'").fetchone()[0], 1)
            successor = store.retire(db, NOW+2, store.member(db, new), "Staff change", True)
            self.assertIsNone(intake.binding(db, new))
            self.assertEqual(intake.binding(db, new, active=False), PROFILE["binding"])
            self.assertIsNone(intake.binding(db, successor, active=False))

    def test_rollback_preserves_referral_and_declining_the_next_ticket_is_independent(self):
        with store.database(self.path, write=True) as db:
            second = intake.submit(db, NOW, **dict(PROFILE, binding="a"*32))
            self.refer(db)
            review = self.packet(db)
            self.assertEqual(review["candidate"]["id"], second)
            intake.review(db, NOW, store.member(db, "coordinator"),
                dict(action="decline", candidate=second, reason="No further openings."), review)
            db.execute("SAVEPOINT managed_turn")
            first = self.place(db)
            db.execute("ROLLBACK TO managed_turn")
            db.execute("RELEASE managed_turn")
            self.assertIsNone(intake.binding(db, first, active=False))
            self.assertEqual(intake.status(db, self.ticket)["state"], "referred")
            self.assertFalse(db.execute("SELECT 1 FROM org_members WHERE id=?", (first,)).fetchone())
            self.assertNotEqual(self.place(db), first)
            self.assertEqual(intake.status(db, second), dict(state="declined", member_id=None))

    def test_departed_reviewer_returns_to_aster_without_transferring_the_offer(self):
        with store.database(self.path, write=True) as db:
            original = self.packet(db)
            self.refer(db, context=original)
            old = self.packet(db, "engineering")
            successor = store.retire(db, NOW, store.member(db, "engineering"), "Staff change", True)
            self.assertNotIn("candidate", self.packet(db, successor))
            with self.assertRaises(ValueError):
                self.place(db, successor, old)
            with self.assertRaises(ValueError):
                self.refer(db, "marketing", original)
            self.refer(db, "marketing")
            self.assertTrue(self.place(db, "marketing"))

    def test_manager_may_decline_but_not_claim_or_elevate_a_seat(self):
        with store.database(self.path, write=True) as db:
            for actor in ("rpc", "coordinator", "absent"):
                with self.assertRaises(ValueError):
                    self.refer(db, actor)
            with self.assertRaises(ValueError):
                self.place(db, "coordinator")
            self.refer(db)
            ctx = self.packet(db, "engineering")
            for change in (dict(rank="manager"), dict(rank="expert"), dict(member_id="rpc"),
                           dict(candidate=True), dict(candidate=2), dict(reason=""), dict(role="Unreviewed")):
                with self.assertRaises(ValueError):
                    self.place(db, context=ctx, **change)
            self.assertIn("declined", intake.review(db, NOW, store.member(db, "engineering"),
                dict(action="decline", member_id="", candidate=self.ticket, reason="No opening."), ctx))
            with self.assertRaises(ValueError):
                self.place(db, context=ctx)
            self.assertIsNone(intake.status(db, self.ticket)["member_id"])
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='hire'").fetchone())

    def test_permission_cooldown_and_uncertain_dispatch_are_rechecked_at_review(self):
        with store.database(self.path, write=True) as db:
            card = self.packet(db)
            for field in ("staffing", "enabled"):
                db.execute(f"UPDATE org_control SET {field}=0")
                self.assertNotIn("candidate", self.packet(db))
                with self.assertRaises(ValueError):
                    self.refer(db, context=card)
                db.execute(f"UPDATE org_control SET {field}=1")
            org_capacity.start(db, 1, NOW, deployment="", ceiling=1)
            org_capacity.signal(db, NOW, NOW, 30)
            with self.assertRaises(ValueError):
                self.refer(db, context=card)
            db.execute("UPDATE org_api_capacity SET retry_at=0")
            org_dispatch.install(db)
            key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES('engineering',0,?,?, 'example','expired')""", (NOW-400, NOW-1)).lastrowid
            self.assertTrue(org_dispatch.bind(db, "engineering", key))
            with self.assertRaises(ValueError):
                self.refer(db, context=card)
            self.assertNotIn("engineering", [m["id"] for m in self.packet(db)["candidate"]["managers"]])
            self.assertEqual(org_dispatch.blocked(db), {"engineering"})

    def test_duplicate_role_and_capacity_loss_hold_placement_without_binding(self):
        with store.database(self.path, write=True) as db:
            self.refer(db)
            ctx = self.packet(db, "engineering")
            lead = store.member(db, "engineering")
            store.hire(db, NOW, lead, "staff", role=FIT["role"].upper())
            with self.assertRaisesRegex(ValueError, "already"):
                self.place(db, context=ctx)
            while roster.capacity(db, lead["id"], "staff"):
                store.hire(db, NOW, lead, "staff")
            with self.assertRaisesRegex(ValueError, "available"):
                self.place(db, context=ctx)
            self.assertIsNone(intake.status(db, self.ticket)["member_id"])
