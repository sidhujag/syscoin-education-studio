"""Application-driven placement against an isolated workspace and local signed exchanges."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_provider, model, org_arrivals, org_economy, org_formation as formation
from studio import org_capacity, org_grants, org_knowledge, org_roster, org_store as store
from studio.agent import Agent
from tests import test_org_economy as economy, test_org_grants as grants, test_org_learning as learning
from tests import test_org_quality as quality


NOW = grants.NOW


def place(ref, manager="founder", sector="studio", rank="staff", role="Product researcher"):
    return dict(application=ref, manager=manager, sector=sector, rank=rank, role=role)


def defer(ref):
    return place(ref, "", "", "defer", "")


def current(packet):
    return {r["name"]:place(r["application"], role=r["role"], **r["assignment"])
            for r in packet["applications"] if r["current"]}


class Formation(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.tmp/"workspace"
        store.init(self.path, NOW)
        self.db = self.enterContext(store.database(self.path, write=True))
        self.clients = []

    def submit(self, name, sponsor="", *, batch="launch", role="Product manager"):
        client = Agent.create(self.tmp/f"person-{len(self.clients)}", name)
        self.clients.append(client)
        binding = (dict(sponsor=sponsor, identity=client.identity, public_key=agent_arrival.public_key(client))
                   if sponsor else {})
        invitation = org_arrivals.invite(self.db, NOW, batch=batch, **binding)
        profile = dict(name=name, role=role, region="Global", qualifications="I can review proposals.",
                       introduction="I prefer working from examples.")
        result = agent_arrival.join(client, invitation, profile, self.exchange)
        self.assertEqual(result["state"], "submitted")
        return client

    def exchange(self, request):
        return org_arrivals.exchange(self.db, NOW, request)

    def bulk(self, count):
        # The boundary cases need a full cohort, independent of transport signing.
        org_arrivals.install(self.db)
        self.db.executemany("""INSERT INTO org_arrivals(batch,identity,public_key,name,role,region,
             qualifications,introduction,state,reference,invite_hash,expires)
             VALUES('launch',?,?,?,'Researcher','Global','Field studies','I run tests.',
                    'submitted',?,'',?)""",
             ((f"{i:032x}", f"{i:064x}", f"Person {i}", str(i), NOW+86400) for i in range(count)))

    def applications(self, batch="launch"):
        return {r["name"]:r["application"] for r in formation.packet(self.db,batch,NOW)["applications"]}

    def rows(self, table):
        return [tuple(r) for r in self.db.execute("SELECT * FROM "+table)]

    def test_signed_applications_without_old_chart_or_secrets(self):
        founder = self.submit("Aster Venn", "coordinator")
        contributor = self.submit("Bina Voss", "auxpow")
        self.submit("Mika Soren", "engineering", role="Manager")
        deferred = self.submit("Romi Tejada", "marketing")
        outsider = self.submit("Aster Venn")
        self.db.execute("UPDATE org_control SET goal='Help readers finish a tutorial.'")
        version = store.settings(self.db)["version"]
        self.db.execute("UPDATE org_minds SET focus='Private old focus' WHERE id='auxpow'")
        packet = formation.packet(self.db, "launch", NOW)
        self.assertEqual(packet["objective"], "Help readers finish a tutorial.")
        self.assertEqual([l["manager"] for l in packet["leads"]], ["founder"])
        people = {r["name"]:r for r in packet["applications"]}
        self.assertEqual(people["Bina Voss"]["role"], "Product")
        self.assertEqual(people["Mika Soren"]["role"], "General contributor")
        for row in people.values():
            self.assertEqual(set(row), {"name","role","region","qualifications","introduction","application","current"})
        spec = formation.schema(self.db, "launch", NOW)
        cloud_provider._strict(spec)
        ids = self.applications()
        plan = dict(placements=[
            place(ids["Mika Soren"], ids["Bina Voss"], "developers", role="  Demo   writer "),
            defer(ids["Romi Tejada"]), place(ids["Aster Venn"]),
            place(ids["Bina Voss"], sector="developers", rank="manager", role="Workshop lead")])
        self.assertTrue(model._matches(plan, spec))
        normalized = formation.validate(self.db, "launch", NOW, plan)
        self.assertTrue(model._matches(normalized, spec))
        result = formation.apply(self.db, "launch", NOW, normalized)
        self.assertEqual((result["active"],result["placed"],result["declined"]), (4,4,1))
        self.assertEqual(store.settings(self.db)["version"], version+1)
        status = lambda client: agent_arrival.call(client, "status", {}, self.exchange)
        self.assertEqual(status(founder)["member"], "coordinator")
        self.assertEqual(status(contributor)["member"], "auxpow")
        self.assertEqual(status(deferred)["state"], "declined")
        self.assertFalse(store.member(self.db, "marketing", active=False)["active"])
        new = store.member(self.db, status(outsider)["member"])
        self.assertTrue(new["id"].startswith("member-"))
        self.assertNotEqual(new["name"], "Aster Venn")
        member = store.member(self.db, "engineering")
        self.assertEqual((member["role"], member["sector"], member["parent_id"]),
                         ("Demo writer", "developers", "auxpow"))
        self.assertEqual(store.member(self.db, "auxpow")["rank"], "manager")
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_arrivals WHERE placed=?", (NOW,)).fetchone()[0], 4)
        self.assertFalse(self.rows("org_milestones"))
        for hidden in ("Private old focus", *[c.identity for c in self.clients],
                       *[agent_arrival.public_key(c) for c in self.clients]):
            self.assertNotIn(hidden, store.compact([packet, spec, result]))
        self.assertNotIn("auxpow", store.compact([packet, spec]))
        with self.assertRaises(ValueError):
            formation.apply(self.db, "launch", NOW, plan)
        self.db.commit()
        store.init(self.path, NOW+100)
        self.assertEqual(store.member(self.db, "engineering")["parent_id"], "auxpow")
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_founder_only_and_later_entrants_keep_existing_hierarchy(self):
        self.submit("Aster Venn", "coordinator")
        self.submit("Jo", "rpc")
        first = formation.apply(self.db, "launch", NOW, dict(placements=[defer(self.applications()["Jo"])]))
        self.assertEqual(first["active"], 1)
        self.submit("Jules", batch="2")
        ids = self.applications("2")
        second = formation.apply(self.db, "2", NOW, dict(placements=[
            place(ids["Jules"], sector="community", rank="manager")]))
        lead = second["members"][0]["member"]
        old = self.rows("org_members")
        self.submit("Kim", batch="3")
        choices = formation.packet(self.db, "3", NOW)
        manager, = [r["manager"] for r in choices["leads"] if r["name"] == "Jules"]
        added = formation.apply(self.db, "3", NOW, dict(placements=[
            place(self.applications("3")["Kim"],manager,"community")]))
        self.assertEqual(store.member(self.db, added["members"][0]["member"])["parent_id"], lead)
        self.assertEqual(old, self.rows("org_members")[:-1])
        self.assertEqual(added["changed"], [])

    def test_missing_founder_or_retired_sponsor_cannot_form(self):
        self.submit("Nyx Feld", "rpc")
        with self.assertRaises(ValueError):
            self.applications()
        self.submit("Aster Venn", "coordinator")
        org_roster.retire(self.db, "rpc", "Left", NOW)
        with self.assertRaises(ValueError):
            self.applications()

    def test_no_application_or_mandatory_hire(self):
        with self.assertRaises(store.Conflict):
            self.applications()
        self.submit("Aster Venn", "coordinator")
        packet = formation.packet(self.db, "launch", NOW)
        self.assertEqual(packet["applications"], [])
        result = formation.apply(self.db, "launch", NOW, dict(placements=[]))
        self.assertEqual((result["placed"], result["active"]), (1, 1))

    def test_planned_chart_survives_clean_image_with_simulated_readers(self):
        from studio import org_clean_start
        self.submit("Aster Venn", "coordinator")
        self.submit("Bina Voss", "auxpow")
        self.db.execute("INSERT INTO org_reading VALUES('rpc',NULL)")
        packet = formation.packet(self.db, "launch", NOW)
        plan = dict(placements=[place(self.applications()["Bina Voss"])])
        with closing(store.connect(":memory:")) as fresh:
            fresh.deserialize(org_clean_start.build(self.db, NOW+1))
            fresh.execute("PRAGMA foreign_keys=ON")
            fresh.execute("BEGIN")
            self.assertEqual(formation.packet(fresh,"launch",NOW+1), packet)
            result = formation.apply(fresh,"launch",NOW+1,plan)
            self.assertEqual(result["active"], 2)
            self.assertFalse(store.member(fresh,"rpc",active=False)["active"])
            self.assertFalse(fresh.execute("PRAGMA foreign_key_check").fetchall())
        self.submit("Nyx Feld","rpc")
        with self.assertRaises(store.Conflict):
            self.applications()

    def test_left_applicant_cannot_be_replaced_under_an_offered_reference(self):
        original = self.submit("Jules")
        plan = dict(placements=[place(self.applications()["Jules"])])
        self.assertEqual(agent_arrival.call(original, "leave", {}, self.exchange)["state"], "left")
        self.submit("Jules")
        with self.assertRaises(ValueError):
            formation.apply(self.db,"launch",NOW,plan)
        self.assertEqual([r[0] for r in self.db.execute("SELECT state FROM org_arrivals ORDER BY id")],
                         ["left", "submitted"])

    def test_invalid_plans_do_not_modify_members_or_submissions(self):
        self.submit("Aster Venn", "coordinator")
        self.bulk(2)
        a, b = self.applications().values()
        base = [self.rows(t) for t in ("org_members","org_arrivals","org_control")]
        for choices in ([place(a)], [place(a), defer(a)], [place(a), place("coordinator")],
                        [place(a,b,rank="manager"), place(b,a,rank="manager")],
                        [place(a), place(b,a)], [defer(a),place(b,a)],
                        [place(a,sector="marketing"),defer(b)],
                        [place(a,sector="marketing",rank="manager"),place(b,a,"engineering")],
                        [place(a,sector="marketing",rank="manager"),place(b,sector="marketing",rank="manager")],
                        [dict(place(a), account="shared"), defer(b)],
                        [place(a,rank="coordinator"), defer(b)], [place(a,role=" "), defer(b)],
                        [place(a,role="https://example.org"), defer(b)], [dict(defer(a),role="Staff"), defer(b)]):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                formation.apply(self.db,"launch",NOW,dict(placements=choices))
        self.assertEqual(base, [self.rows(t) for t in ("org_members","org_arrivals","org_control")])

    def test_failure_inside_caller_transaction_rolls_back_every_write(self):
        self.submit("Founder","coordinator")
        self.bulk(1)
        role = place(next(iter(self.applications().values())))
        tables = ("org_members","org_minds","org_arrivals","org_reserved_names","org_control")
        base = [self.rows(t) for t in tables]
        self.db.execute("""CREATE TEMP TRIGGER delayed BEFORE UPDATE OF state ON org_arrivals WHEN NEW.sponsor=''
            BEGIN SELECT RAISE(ABORT,'test interruption'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            formation.apply(self.db, "launch", NOW, dict(placements=[role]))
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(base, [self.rows(t) for t in tables])

    def test_last_depth_only_for_staff_and_existing_report_limit_counts(self):
        self.submit("Founder","coordinator")
        self.bulk(17)
        keys = list(self.applications().values())
        chain = [place(k, keys[i-1] if i else "founder", rank="manager") for i,k in enumerate(keys)]
        for entries in ([place(k) for k in keys], chain, chain[:-1]+[defer(keys[-1])]):
            with self.assertRaises(ValueError):
                formation.validate(self.db, "launch", NOW, dict(placements=entries))
        chain[-2]["rank"] = "staff"
        chain[-1] = defer(keys[-1])
        result = formation.apply(self.db, "launch", NOW, dict(placements=chain))
        self.assertEqual(result["active"], 17)

    def test_hundred_including_founder_then_one_more_must_defer(self):
        self.submit("Founder","coordinator")
        self.bulk(100)
        keys = list(self.applications().values())
        choices = [place(k,rank="manager") for k in keys[:6]] + [
            place(k,keys[i%6]) for i,k in enumerate(keys[6:])]
        with self.assertRaises(ValueError):
            formation.validate(self.db,"launch",NOW,dict(placements=choices))
        choices[-1] = defer(keys[-1])
        self.assertEqual(formation.apply(self.db,"launch",NOW,dict(placements=choices))["active"], 100)

    def test_later_batch_respects_existing_capacity_and_retains_team_grant_scope(self):
        grants.issue(self.db)
        for _ in range(org_roster.MAX_REPORTS-org_roster._reports(self.db,"engineering")):
            org_roster.add(self.db, "engineering", "staff", "", "", "", NOW)
        self.submit("Mika Soren")
        packet = formation.packet(self.db,"launch",NOW)
        managers = {r["name"]:r["manager"] for r in packet["leads"]}
        key, = self.applications().values()
        self.assertEqual(packet["rules"]["text_only"],[key])
        with self.assertRaises(ValueError):
            formation.apply(self.db,"launch",NOW,dict(placements=[place(key,managers["Mika Soren"],"engineering")]))
        placed = formation.apply(self.db,"launch",NOW,dict(placements=[
            place(key,managers["Flint Ochoa"],"engineering")]))
        fresh = placed["members"][0]["member"]
        self.assertIsNone(org_grants.find(self.db,NOW,fresh,"draft_pr",grants.REPO))
        self.assertTrue(org_grants.find(self.db,NOW,"engineering","draft_pr",grants.REPO))

    def test_reorg_keeps_active_members_and_private_data_and_swaps_sector_leads(self):
        self.submit("Quin")
        self.db.execute("UPDATE org_minds SET outlook='Private history' WHERE id='marketing'")
        packet = formation.packet(self.db,"launch",NOW,reorganize=True)
        old = current(packet)
        new, = [a["application"] for a in packet["applications"] if not a["current"]]
        self.assertEqual(packet["rules"]["text_only"],[new])
        with self.assertRaises(ValueError):
            formation.validate(self.db,"launch",NOW,dict(placements=[
                defer(item["application"]) for item in packet["applications"]]),reorganize=True)
        mika, romi = old["Mika Soren"], old["Romi Tejada"]
        for item in old.values():
            if item["manager"] == mika["application"]:
                item["manager"] = romi["application"]
            elif item["manager"] == romi["application"]:
                item["manager"] = mika["application"]
        mika.update(sector="marketing", role="Editor")
        romi.update(sector="engineering", role="Builder")
        receipt = formation.apply(self.db,"launch",NOW,dict(placements=[
            place(new,romi["application"],"engineering"), *old.values()]),reorganize=True)
        self.assertEqual(receipt["retired"], [])
        self.assertEqual(receipt["active"], len(old)+2)
        self.assertIn("rpc", receipt["changed"])
        self.assertNotIn("developers", receipt["changed"])
        self.assertEqual(store.member(self.db, "marketing")["outlook"], "Private history")
        self.assertEqual(store.member(self.db, "engineering")["outlook"], "")
        self.assertNotIn("Private history", store.compact([packet, receipt]))
        self.assertEqual(store.member(self.db, "protocol")["parent_id"], "marketing")
        next_offer=formation.packet(self.db,"launch",NOW,reorganize=True)
        external,=[a["application"] for a in next_offer["applications"] if a["name"]=="Quin"]
        self.assertEqual(next_offer["rules"]["text_only"],[external])

    def test_reorg_cannot_restore_a_stale_grant_without_owner_review(self):
        grants.issue(self.db)
        def move(manager):
            plan = current(formation.packet(self.db, "", NOW, reorganize=True))
            plan["Nyx Feld"]["manager"] = plan[manager]["application"]
            formation.apply(self.db, "", NOW, dict(placements=list(plan.values())), reorganize=True)
        move("Flint Ochoa")
        self.assertIsNone(org_grants.find(self.db, NOW, "rpc", "draft_pr", grants.REPO))
        with self.assertRaisesRegex(store.Conflict, "permission"):
            move("Dario Moss")
        self.assertEqual(store.member(self.db, "rpc")["parent_id"], "protocol")

    def test_reorg_revalidates_role_and_staffing_even_on_a_noop(self):
        plan = current(formation.packet(self.db,"",NOW,reorganize=True))
        self.db.execute("UPDATE org_members SET role='New role' WHERE id='coordinator'")
        with self.assertRaises(ValueError):
            formation.apply(self.db,"",NOW,dict(placements=list(plan.values())),reorganize=True)
        self.db.execute("UPDATE org_control SET staffing=0")
        with self.assertRaises(store.Conflict):
            formation.packet(self.db,"",NOW,reorganize=True)

    def test_reputation_is_current_verified_peer_use_only(self):
        self.db.execute("UPDATE org_control SET enabled=1, budget=8")
        self.submit("Bina Voss", "auxpow")
        self.submit("Aster Venn", "coordinator")
        tool = economy.tool(self.db,"auxpow","counter",["sort","max"])
        use = economy.adopt(self.db,tool)
        first = formation.packet(self.db, "launch", NOW)
        self.assertNotIn("evidence", first["applications"][0])
        packet = formation.packet(self.db,"",NOW,reorganize=True)
        facts = {r["name"]:r["evidence"] for r in packet["applications"]}
        self.assertEqual(facts["Bina Voss"]["credits"], {"source_words":1})
        self.assertEqual(facts["Bina Voss"]["reputation"], 1)
        org_economy.withdraw(self.db,"rpc",NOW,use["id"],"Retract this measurement.")
        with self.assertRaises(ValueError):
            formation.apply(self.db,"",NOW,dict(placements=list(current(packet).values())),reorganize=True)
        now = formation.packet(self.db,"",NOW,reorganize=True)
        bina, = [r["evidence"] for r in now["applications"] if r["name"] == "Bina Voss"]
        self.assertEqual((bina["reputation"],bina["credits"]), (0,{}))

    def test_studies_require_independent_verification_and_disappear_on_withdrawal(self):
        case = learning.Learning()
        case.db, case.now = self.db, NOW
        due = case.due()
        def scores():
            packet = formation.packet(self.db,"",case.now,reorganize=True)
            return next(r["evidence"]["studies"] for r in packet["applications"] if r["name"]=="Nyx Feld")
        self.assertEqual(scores(), {})
        verified = case.verify(due)
        self.assertEqual(scores(), {"onboarding_completion":dict(met=1,missed=0)})
        case.call(verified,"stop_study",reason="The source became unreliable.")
        self.assertEqual(scores(), {})

    def test_negative_study_is_measured_separately(self):
        case = learning.Learning()
        case.db, case.now = self.db, NOW
        case.verify(case.due(sample={"numerator":2}))
        packet = formation.packet(self.db, "", case.now, reorganize=True)
        result, = [r for r in packet["applications"] if r["name"] == "Nyx Feld"]
        self.assertEqual(result["evidence"]["studies"], {"onboarding_completion":dict(met=0,missed=1)})

    def test_current_managed_evidence_is_read_only_and_omits_review_text(self):
        org_capacity.start(self.db,2,NOW,deployment="",ceiling=2)
        review = quality.Quality()
        review.configure(self.db,quality.ASTRA)
        job = review.launch(self.db, "engineering-tools")
        source = review.finish(self.db, job)
        self.assertEqual(review.review(self.db,quality.vote(job),actor="engineering-team"), "met")
        def verified():
            packet = formation.packet(self.db, "", NOW+5, reorganize=True)
            self.assertNotIn(quality.EVIDENCE[0]["quote"], store.compact(packet))
            return next(r["evidence"]["verified"] for r in packet["applications"] if r["name"]=="Keiko Tann")
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(verified(), {"research":1})
        self.db.execute("PRAGMA query_only=OFF")
        org_knowledge.withdraw(self.db, source, now=NOW+5)
        self.assertEqual(verified(), {})
