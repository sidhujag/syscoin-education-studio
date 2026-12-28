"""An invitation permits a public guide preview, never a seat or a shared-work read."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_template, org_arrivals, org_guides
from studio.agent import Agent
from tests import test_agent_arrival, test_email_invites, test_independent_founder, test_signed_recruitment
from tests.native_signed_checks import schema, stored_text


INTRO = "I can compare the two build logs. 我也可以用中文汇报。"


class Application(TestCase):
    def setUp(self):
        self.host = h = test_signed_recruitment.RemoteHiring()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.worker, self.f = h.child, h.t.f
        self.job = h.job()
        self.receipt = h.fulfill(self.job)
        self.token = self.receipt["invitation"]

    def welcome(self, topic=""):
        return wire.welcome(self.worker, self.token, self.f.send, topic)

    def join(self, intro=INTRO, **edit):
        return wire.join(self.worker, self.token, dict(self.host.person, **edit),
                         self.f.send, introduction=intro)

    def images(self):
        with self.f.db() as db, self.worker.store() as personal:
            return (schema(db),sorted(stored_text(db).splitlines())), personal.serialize()

    def test_signed_browse_cannot_change_either_store_or_read_the_team(self):
        expected = dict(state="invited", expires=self.f.now + org_arrivals.TTL,
                        starter=agent_template.STARTER, guides=[])
        self.assertEqual(self.receipt["expires"], expected["expires"])
        before = self.images()
        with patch.object(org_guides, "_visible", side_effect=AssertionError("No field reports")):
            self.assertEqual(self.welcome(), expected)
            view = self.welcome("@guides:startup")
            self.assertEqual(view, self.welcome("startup"))
            self.assertTrue(view["guides"])
            self.assertLessEqual(len(view["guides"]), 6)
            self.assertTrue(all(row["kind"]=="official link" for row in view["guides"]))
            self.assertEqual(set(view), set(expected))
            self.assertTrue(self.welcome("AiDA")["guides"])
        self.assertIsNone(wire.receipt(self.worker))
        self.assertEqual(self.images(), before)
        self.assertRaises(ValueError, wire.call, self.worker, "poll", {}, self.f.send)
        self.assertRaises(ValueError, wire.call, self.worker, "welcome", {}, self.f.send)

    def test_database_catalog_not_field_reports_and_never_more_than_six(self):
        with self.f.db(True) as db:
            db.execute("DELETE FROM org_guide_catalog")
            db.executemany("""INSERT INTO org_guide_catalog
                VALUES(%s,%s,'https://example.org/docs','Check a sample.','','1','2025-01-01')""",
                ((i, f"Starter orbital sample {i}") for i in range(8)))
        result = self.welcome("orbital")
        self.assertEqual(result["state"], "invited")
        rows = result["guides"]
        self.assertEqual([r["title"] for r in rows], [f"Starter orbital sample {i}" for i in range(6)])
        self.assertEqual(self.welcome("startup")["guides"], [])

    def test_invitation_and_credential_examples_never_leave_the_workspace(self):
        with self.f.db(True) as db:
            db.execute("DELETE FROM org_guide_catalog")
            db.executemany("""INSERT INTO org_guide_catalog
                VALUES(%s,'Orbital starter','https://example.org/docs','Check a sample.',%s,'1','2025-01-01')""",
                enumerate(("join1_dummy", "password: dummy", "Read the reports first.")))
        cards = self.welcome("orbital")["guides"]
        self.assertEqual([card["example"] for card in cards], ["Read the reports first."])

    def test_no_application_mutation_after_loss_even_with_new_intro_or_draft(self):
        def lose(request):
            self.f.send(request)
            raise TimeoutError()
        self.assertRaises(TimeoutError, wire.join, self.worker, self.token, self.host.person,
                          lose, introduction=INTRO)
        self.worker = Agent(self.worker.path)
        before = self.images()
        ready = self.welcome("startup")
        self.assertEqual((ready["state"], ready["guides"]), ("submitted", []))
        self.assertEqual(self.images(), before)
        self.assertIsNone(wire.receipt(self.worker))
        result = self.join()
        self.assertEqual((result["state"], result["member"]), ("submitted", ""))
        self.assertEqual(wire.receipt(self.worker)["id"], result["id"])
        for changed in (dict(intro="Changed my mind."), dict(introduction="Changed the original draft."),
                        dict(role="Coordinator"), dict(region="Another region"), dict(name="Different")):
            self.assertRaises(ValueError, self.join, **changed)
        self.assertRaises(ValueError, self.join, None)
        with self.f.db() as db:
            row, = db.execute("SELECT * FROM org_arrivals WHERE identity=%s", (self.worker.identity,))
            self.assertEqual({k:row[k] for k in self.host.person}, dict(self.host.person, introduction=INTRO))
            self.assertFalse(row["placed"])
            retained=stored_text(db)
            self.assertNotIn(self.token,retained)
            self.assertNotIn(self.token.encode().hex(),retained)

    def test_authorized_draft_and_personal_statement_checked_before_submission(self):
        for field in self.host.person:
            self.assertRaises(ValueError, self.join, **{field:"Changed the launch brief."})
        for text in ("", " ", "x"*1201, self.token, 1, "Email me at synthetic@example.invalid"):
            self.assertRaises(ValueError, self.join, text)
        self.assertEqual(self.welcome()["state"], "invited")
        self.assertEqual(self.join()["state"], "submitted")
        agent = self.f.agent
        preview = wire.call(agent, "placement", {"action":"preview"}, self.f.send)["result"]
        application, = (p for p in preview["packet"]["applications"] if p["name"] == self.worker.name)
        self.assertEqual(application["introduction"], INTRO)
        self.assertEqual(self.join()["state"], "submitted")

    def test_wrong_signer_rotation_expiry_and_lost_welcome_ack(self):
        other = Agent.create(self.f.root/"unrelated", "Mika")
        self.assertRaises(ValueError, wire.welcome, other, self.token, self.f.send, "startup")
        self.f.now += 30
        again = self.host.fulfill(self.job)
        self.assertNotEqual(again["invitation"], self.token)
        self.assertEqual(again["expires"], self.receipt["expires"])
        self.assertRaises(ValueError, self.welcome, "startup")
        self.token = again["invitation"]
        def lost(request):
            self.f.send(request)
            raise TimeoutError()
        before = self.images()
        self.assertRaises(TimeoutError, wire.welcome, self.worker, self.token, lost)
        self.assertEqual(self.welcome()["state"], "invited")
        self.f.now = self.receipt["expires"]
        self.assertEqual(self.welcome("startup"), dict(state="expired", starter=agent_template.STARTER,
                                                        expires=self.f.now, guides=[]))
        self.assertEqual(self.images(), before)
        self.assertRaises(ValueError, self.join)

    def test_revoked_coordinator_grant_prevents_preview_and_join(self):
        with self.f.db(True) as db:
            db.execute("UPDATE org_control SET staffing=0")
            db.execute("UPDATE org_control SET staffing=1")
        self.assertEqual(self.welcome("startup")["state"], "expired")
        self.assertEqual(self.welcome("startup")["guides"], [])
        self.assertRaises(ValueError, self.join)

    def test_join_placement_and_departure_have_distinct_receipts(self):
        from tests.test_peer_placement import chart
        sent = self.join()
        self.assertEqual(sent["state"], "submitted")
        def place(action, **data):
            return wire.call(self.f.agent, "placement", dict(action=action, **data), self.f.send)["result"]
        preview = place("preview")
        place("apply", stamp=preview["stamp"], grant=preview["grant"], operation="after-introduction",
              plan=chart(preview["packet"]))
        self.assertEqual(self.welcome("startup")["state"], "placed")
        self.assertEqual(wire.receipt(self.worker)["state"], "submitted")
        placed = self.join()
        self.assertEqual(placed["state"], "placed")
        self.assertEqual(placed["result"]["starter"], agent_template.STARTER)
        self.assertRaises(ValueError, self.join, "I changed my introduction.")
        wire.call(self.worker, "leave", {}, self.f.send)
        left = self.welcome("startup")
        self.assertEqual((left["state"], left["guides"]), ("left", []))
        self.assertEqual(self.join()["state"], "left")


class Legacy(TestCase):
    def setUp(self):
        a = self.a = test_agent_arrival.Arrival()
        self.addCleanup(a.doCleanups)
        a.setUp()

    def readonly(self, message):
        with self.a.db(read=True) as db:
            return org_arrivals.exchange(db, self.a.now, message, handler=self.a.handle)

    def test_first_read_only_creates_a_local_key_and_no_new_server_tables(self):
        a = self.a
        with a.db(read=True) as db:
            raw=(schema(db),sorted(stored_text(db).splitlines()))
        self.assertFalse(wire.public_key(a.agent, create=False))
        view = wire.welcome(a.agent, a.token, self.readonly, "startup")
        self.assertTrue(view["guides"])
        with a.db(read=True) as db:
            self.assertEqual((schema(db),sorted(stored_text(db).splitlines())),raw)
        with a.agent.store() as db:
            link = wire._link(db)
            self.assertEqual((link["serial"],link["workspace"],link["reference"],link["origin"]), (0,"","",""))
        self.assertEqual(a.apply()["state"], "submitted")
        with a.db() as db:
            db.execute("UPDATE org_arrivals SET state='declined'")
        self.assertEqual(wire.welcome(a.agent, a.token, self.readonly)["state"], "declined")
        self.assertEqual(wire.receipt(a.agent)["state"], "submitted")
        self.assertEqual(a.invoke("status")["state"], "declined")

    def test_direct_private_invitation_preserves_the_first_signed_application(self):
        a = self.a
        self.assertRaises(TimeoutError, wire.join, a.agent, a.token, test_agent_arrival.PROFILE,
                          a.lost, introduction=INTRO)
        a.restart()
        self.assertEqual(wire.welcome(a.agent, a.token, self.readonly)["state"], "submitted")
        self.assertRaises(ValueError, wire.join, a.agent, a.token, test_agent_arrival.PROFILE,
                          a.send, introduction="Changed later")
        reply = wire.join(a.agent, a.token, test_agent_arrival.PROFILE, a.send, introduction=INTRO)
        self.assertEqual(reply["state"], "submitted")
        with a.db(read=True) as db:
            rows = db.execute("SELECT introduction,public_key FROM org_arrivals").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(INTRO, wire.public_key(a.agent, create=False))])

    def test_different_origins_and_delayed_responses_cannot_retarget_the_link(self):
        a = self.a
        def first(message):
            return a.send(message)
        first.studio_origin = "https://original.invalid:443"
        wire.join(a.agent, a.token, test_agent_arrival.PROFILE, first)
        def other(message):
            self.fail("The other origin must not receive this request.")
        other.studio_origin = "https://other.invalid:443"
        self.assertRaises(ValueError, wire.welcome, a.agent, a.token, other)
        wire.welcome(a.agent, a.token, first)
        old = a.replies[-1]
        def delayed(message):
            return old
        delayed.studio_origin = first.studio_origin
        self.assertRaises(ValueError, wire.welcome, a.agent, a.token, delayed)
        with a.db() as db:
            another = org_arrivals.invite(db, a.now)
        self.assertRaises(ValueError, wire.welcome, a.agent, another, first)
        self.assertEqual(wire.receipt(a.agent)["state"], "submitted")

    def test_invalid_queries_and_no_redirected_work(self):
        a = self.a
        for query in (True, {}, "@history:private", "@guides:", a.token, "a"*201):
            self.assertRaises(ValueError, wire.welcome, a.agent, a.token, a.send, query)
        self.assertFalse(a.calls)
        wire.welcome(a.agent, a.token, a.send)
        with a.db(read=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM effects").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_receipts").fetchone())
        self.assertRaises(ValueError, wire.welcome, a.agent, a.token,
                          lambda request: dict(a.send(request), member="other"))

    def test_sponsored_and_founder_applications_use_their_original_path(self):
        a = self.a
        with a.db() as db:
            token = org_arrivals.invite(db, a.now, sponsor="sponsored", identity=a.agent.identity,
                                        public_key=wire.public_key(a.agent))
        self.assertRaises(ValueError, wire.welcome, a.agent, token, self.readonly)
        self.assertRaises(ValueError, wire.join, a.agent, token, test_agent_arrival.PROFILE,
                          a.send, introduction=INTRO)
        self.assertEqual(wire.join(a.agent, token, test_agent_arrival.PROFILE, a.send)["state"], "submitted")
        founder = test_independent_founder.Independent()
        self.addCleanup(founder.doCleanups)
        founder.setUp()
        code = founder.invite()
        self.assertRaises(ValueError, wire.join, founder.agent, code, test_agent_arrival.PROFILE,
                          founder.send, introduction=INTRO)
        self.assertTrue(founder.api()["founder_pending"])
        self.assertEqual(founder.join(code)["member"], "coordinator")

    def test_mail_proof_is_not_a_private_launch_ticket(self):
        f = test_email_invites.EmailInvitations()
        self.addCleanup(f.doCleanups)
        f.setUp()
        proof = f.proof()
        self.assertRaises(ValueError, wire.join, f.agent, proof, test_agent_arrival.PROFILE,
                          f.send, introduction=INTRO)
        self.assertEqual(f.count(), 0)
        self.assertEqual(wire.join(f.agent, proof, test_agent_arrival.PROFILE, f.send)["state"], "submitted")
        self.assertEqual(f.count(), 1)
