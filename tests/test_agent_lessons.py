"""Two independent workers. Signed public lessons stay separate from the starter text."""
from unittest import TestCase

from studio import org_guide_catalog
from studio.agent import Agent
from studio.agent_resources import Client
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_resources as resources
from tests.native_signed_checks import unvalidated_fks


TITLE = "Compiler checks at startup"
TEXT = "On the clean Linux image the build passed after installing Graphviz."
PURPOSE = "Check build results before trying a clean install."


class Lessons(TestCase):
    def setUp(self):
        self.w = w = resources.Resources()
        self.addCleanup(w.doCleanups)
        w.setUp()
        self.addCleanup(w.tearDown)
        self.f = w.f
        self.reader, self.manager = w.reader, w.manager
        self.author = self.reader.catalog()

    def append(self, operation, body=TEXT, *, client=None, grant=None):
        client = client or self.reader
        auth = grant or self.author
        return client.lesson(TITLE,body,operation=operation,grant=auth["grant"],
                             knowledge=auth["resources"]["knowledge"])

    def page(self, operation, topic="", *, before=0, client=None):
        client = client or self.manager
        return client.lessons(topic,grant=client.catalog()["resources"]["knowledge"],
                              purpose=PURPOSE,operation=operation,before=before)

    def test_explicit_public_report_accepts_ordinary_technical_discourse_not_codes(self):
        text = "Current dense verification notes. Authentication architecture comparison. Verification: a comparison of methods. Autenticación：«métodos revisados». Verification: a comparison (methods). Authentication architecture [comparison]."
        item = self.append("public-technical", text)
        self.assertEqual(item["state"], "active")
        self.assertEqual(self.append("public-technical", text), item)
        for operation, body in (
            ("private", "Keep the verification result confidential."),
            ("credential-code", "Authentication code 123456."),
            ("assigned-code", "Verification: AB12CD."),
            ("quoted-code", "Verification: “AB12CD”."),
            ("wide-colon", 'Verification："AB12CD".'),
            ("localized-code", "Autenticación：«CD34EF»."),
            ("quoted-authentication", "Authentication = ‘EF56GH’."),
            ("wrapped-wide-code", "“Verification” : 「AB１２CD」."),
            ("parentheses-code", "Verification: (AB12CD)."),
            ("square-code", "Authentication: [CD34EF]."),
            ("braces-code", "Verification: {EF56GH}."),
            ("opaque-value", "Proof verification abcdefghijklmnopqrstuvwxy."),
        ):
            self.assertEqual(self.append(operation, body), {"state": "held"})
        with self.f.db() as db:
            report, = db.execute("SELECT id,body FROM org_field_reports")
            self.assertEqual((report["id"],report["body"]),(item["id"],text))
        for operation, topic in (("browse",""),("search","verification")):
            result = self.page(operation,topic)["cards"]
            self.assertEqual([(row["id"],row["body"]) for row in result],[(item["id"],text)])
        def cite(operation):
            return self.manager.guides(f"report:{item['id']}",purpose=PURPOSE,operation=operation,
                                       grant=self.manager.catalog()["resources"]["knowledge"])["cards"]
        self.assertEqual([(row["id"],row["body"]) for row in cite("exact")],[(item["id"],text)])
        self.reader.withdraw(item["id"],grant=self.author["grant"],operation="withdraw-technical")
        self.assertFalse(cite("withdrawn"))
        self.assertFalse(self.page("after-withdrawal","verification")["cards"])

    def test_public_report_keeps_prior_signed_query_private(self):
        original = self.append("public-original","Current dense verification notes.")
        self.assertEqual(original["state"],"active")
        direct = self.reader.lesson("Authentication architecture comparison","Compare the verified build.",
            operation="explicit-title",grant=self.author["grant"],knowledge=self.author["resources"]["knowledge"])
        self.assertEqual(direct["state"],"active")
        def reference(query, operation):
            seen = self.reader.guides(query,purpose=PURPOSE,operation=operation,
                                      grant=self.author["resources"]["knowledge"])
            self.assertIn(original["id"],{row.get("id") for row in seen["cards"]})
            return seen["reference"]
        title = "Independent authentication architecture"
        body = "Current verification comparison."
        held = self.reader.lesson(title,body,reference=reference("verification","private-topic"),
                                  operation="held-topic",grant=self.author["grant"])
        self.assertEqual(held,{"state":"held"})
        allowed = self.reader.lesson(title,body,reference=reference("Compiler","public-topic"),
                                     operation="allowed-topic",grant=self.author["grant"])
        self.assertEqual(allowed["state"],"active")
        with self.f.db() as db:
            rows = {row["id"]:tuple(row[k] for k in ("topic","title","body"))
                    for row in db.execute("SELECT id,topic,title,body FROM org_field_reports")}
        self.assertEqual(set(rows),{original["id"],direct["id"],allowed["id"]})
        self.assertEqual(rows[direct["id"]],("Authentication architecture comparison",
                                            "Authentication architecture comparison","Compare the verified build."))
        self.assertEqual(rows[allowed["id"]],("Compiler",title,body))

    def test_same_and_different_signers_restart_and_independent_evidence(self):
        original = self.append("first")
        cold = Client(Agent(self.f.root/"lin"),self.f.send)
        self.assertEqual(self.append("first",client=cold),original)
        self.assertEqual(self.append("again",client=cold),original)
        with self.assertRaises(ValueError):
            self.append("again",TEXT+" Changed.",client=cold)
        second = self.append("first",client=self.manager,grant=self.manager.catalog())
        self.assertNotEqual(original,second)
        report,other = self.page("lookup","graphviz")["cards"]
        self.assertEqual([report["id"],other["id"]],[second["id"],original["id"]])
        for item in (report,other):
            self.assertEqual((item["body"],item["verified"],item["kind"]),(TEXT,False,"field report"))
            self.assertNotIn("identity",item)
            self.assertNotIn("grant",item)
        self.assertNotEqual(report["author"],other["author"])
        self.assertNotIn(TEXT,str(self.reader.sync()))
        self.assertNotIn(TEXT,str(self.manager.sync()))
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_field_reports").fetchone()[0],2)
            self.assertFalse(unvalidated_fks(db))

    def test_changed_topic_or_withdrawn_source_cannot_support_a_post(self):
        own = self.append("first")
        seen = self.page("lookup","graphviz")
        auth = self.manager.catalog()["grant"]
        with self.assertRaises(ValueError):
            self.page("lookup","another subject")
        with self.assertRaises(ValueError):
            self.manager.withdraw(own["id"],grant=auth,operation="not-mine")
        with self.assertRaises(ValueError):
            self.reader.lesson(TITLE,TEXT,reference=seen["reference"],
                               grant=self.author["grant"],operation="wrong-signer")
        self.reader.withdraw(own["id"],grant=self.author["grant"],operation="withdraw")
        with self.assertRaises(ValueError):
            self.manager.lesson(TITLE,"This was observed elsewhere.",operation="stale",
                                grant=auth,reference=seen["reference"])
        self.assertFalse(self.page("cold","graphviz")["cards"])
        self.assertEqual(self.manager.resource(dict(action="guide_check",reference=seen["reference"])),
                         {"current":False})
        with self.f.db() as db:
            row, = db.execute("SELECT body,withdrawn FROM org_field_reports")
            self.assertEqual(row[0],TEXT)
            self.assertIsNotNone(row[1])

    def test_member_can_add_to_a_chapter_without_overwriting_it(self):
        with self.f.db() as db:
            official = list(org_guide_catalog.sources(db))
        known = self.reader.guides("@guides:AiDA",purpose=PURPOSE,operation="find",
                                   grant=self.author["resources"]["knowledge"])
        self.assertTrue(known["cards"])
        note = self.reader.lesson("Recovery experiment","The new checkpoint retained the last two steps.",
                                 reference=known["reference"],operation="checkpoint",grant=self.author["grant"])
        packet = self.f.agent.history("@guides:AiDA",transport=self.f.send)["studio"]["library"]
        self.assertIn("guides",packet)
        self.assertEqual(packet["lessons"][0]["id"],note["id"])
        self.assertEqual(packet["lessons"][0]["topic"],"AiDA")
        with self.f.db(True) as db:
            org_guide_catalog.publish(db)
            self.assertEqual(list(org_guide_catalog.sources(db)),official)
        self.assertFalse(self.manager.resource(dict(action="guide_check",reference=known["reference"]))["current"])

    def test_older_observations_are_reachable_without_replaying_recent_ones(self):
        ids = [self.append(f"build-{i}",f"{TEXT} Run {i}.")["id"] for i in range(16)]
        results = self.page("first","compiler")["cards"]
        self.assertTrue(0<len(results)<16)
        self.append("extra",TEXT+" An update.")
        for n in range(1,18):
            older = self.page(f"older-{n}","compiler",before=results[-1]["id"])["cards"]
            if not older:
                break
            results += older
        self.assertEqual([r["id"] for r in results],ids[::-1])
        self.assertFalse(self.page("irrelevant","quasars")["cards"])
        with self.assertRaises(ValueError):
            self.page("invalid","compiler",before=True)

    def test_stale_knowledge_grant_and_private_text(self):
        held = self.append("contact","Find my notes via private-contact@example.org")
        self.assertEqual(held,{"state":"held"})
        self.assertFalse(self.page("empty")["cards"])
        event = self.w.read()["use"]
        self.manager.restrict(event,operation="pause",reason="Review report scope")
        with self.assertRaises(ValueError):
            self.append("revoked")
        self.f.api(dict(action="resource_restore",batch=self.w.batch,id=event,
                        operation="open",reason="Ready to resume"))
        with self.assertRaises(ValueError):
            self.append("stale")
        self.assertEqual(self.append("fresh",grant=self.reader.catalog())["state"],"active")

    def test_an_older_goal_does_not_imprison_a_lesson_or_its_author(self):
        item = self.append("first")
        self.f.api(dict(action="access",enabled=True,goal="Run a clean build",
                        preview=self.f.api()["access"]["preview"]))
        fresh = self.reader.catalog()["grant"]
        self.assertNotEqual(self.author["grant"],fresh)
        self.assertEqual(self.page("new","compiler")["cards"][0]["id"],item["id"])
        self.reader.withdraw(item["id"],grant=fresh,operation="retire")
        self.assertFalse(self.page("latest")["cards"])


class RejoiningLessons(TestCase):
    def test_original_signer_can_withdraw_public_observation_after_rejoining(self):
        from studio import agent_arrival,org_arrivals
        from tests.test_peer_tasks import Tasks
        from tests.test_peer_placement import PROFILE
        from tests.independent_fixtures import place

        f = setup_fixture(self,Tasks())
        p = f.p
        original = Client(f.bob.agent,p.exchange)
        old = original.sync()["actor"]
        def publish(client, operation):
            auth=client.catalog()
            return client.lesson(TITLE,TEXT,operation=operation,grant=auth["grant"],
                                 knowledge=auth["resources"]["knowledge"])
        item = publish(original,"first")
        old_grant=original.catalog()["grant"]
        self.assertEqual(agent_arrival.call(f.bob.agent,"leave",{},p.exchange)["state"],"left")
        with p.db() as db:
            code=org_arrivals.invite(db,p.now,batch=p.batch)
        self.assertEqual(agent_arrival.join(f.bob.agent,code,dict(PROFILE,name="Bob"),p.exchange)["state"],"submitted")
        view=f.aster.placements()
        candidate=next(a["application"] for a in view["packet"]["applications"] if not a["current"])
        manager=next(a["application"] for a in view["packet"]["applications"] if a["name"]=="Ada" and a["current"])
        self.assertEqual(f.aster.place(view,dict(partial=True,placements=[
            place(candidate,manager,"engineering",role="New role")]),operation="rejoin")["placed"],1)
        current=agent_arrival.call(f.bob.agent,"status",{},p.exchange)
        self.assertNotEqual(current["member"],old)
        returned=Client(f.bob.agent,p.exchange)
        self.assertEqual(publish(returned,"same-report"),item)
        with self.assertRaises(ValueError):
            original.withdraw(item["id"],grant=old_grant,operation="old")
        with self.assertRaises(ValueError):
            returned.withdraw(item["id"],grant=old_grant,operation="old-grant")
        other=Client(f.ada.agent,p.exchange)
        with self.assertRaises(ValueError):
            other.withdraw(item["id"],grant=other.catalog()["grant"],operation="not-my-report")
        auth=returned.catalog()["grant"]
        result=returned.withdraw(item["id"],grant=auth,operation="withdraw")
        self.assertEqual(result,dict(id=item["id"],state="withdrawn"))
        self.assertEqual(returned.withdraw(item["id"],grant=auth,operation="withdraw"),result)
        self.assertFalse(other.guides(f"report:{item['id']}",purpose=PURPOSE,operation="former",
                                     grant=other.catalog()["resources"]["knowledge"])["cards"])
        with p.db() as db:
            row=db.execute("SELECT author,identity,withdrawn FROM org_field_reports WHERE id=%s",(item["id"],)).fetchone()
            self.assertEqual(row["author"],old)
            self.assertIsNotNone(row["withdrawn"])
            old_identity,new_identity=[tuple(db.execute("SELECT identity,public_key FROM org_arrivals WHERE member=%s",
                (member,)).fetchone()) for member in (old,current["member"])]
            self.assertEqual(old_identity,new_identity)
            self.assertEqual(row["identity"],old_identity[0])
            self.assertEqual(db.execute("SELECT actor FROM org_peer_entries WHERE id=%s",(item["id"],)).fetchone()[0],old)
