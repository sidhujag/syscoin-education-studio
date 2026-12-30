"""Named departments in hosted reviews and real local signed placement exchanges."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_arrival, agent_models, agent_peers, agent_placement, org_formation, org_grants
from studio import org_shared_work, org_store as store, org_team_plan, org_roster, org_knowledge
from studio.agent import Agent
from studio.agent_peers import Client
from tests import test_org_formation as charts, test_org_grants as grants, test_peer_placement as signed
from tests.independent_fixtures import current, place
from tests.test_peer_records import need, records


FIRST = "Révision des versions"
SECOND = "資料校對"
PLANNED = [dict(name=FIRST, purpose="Review the release notes.")]


def chart(packet):
    ids = {a["name"]:a["application"] for a in packet["applications"]}
    return dict(placements=[
        place(ids["Bob"], ids["Ada"], "REVISION DES VERSIONS"),
        place(ids["Ada"], sector="  Révision  des versions ", rank="manager"),
        place(ids["Cam"], sector=SECOND, rank="manager"),
        place(ids["Dee"], sector="Studio")])


class Departments(TestCase):
    def start(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_exact_department_labels_are_chosen_not_predefined(self):
        team = self.start(signed.Placement())
        names = ("Engineering", "MARKETING", "community", "Developers")
        with team.db() as db:
            self.assertTrue(org_roster.known_department(db, "studio"))
            for name in names:
                self.assertEqual(org_roster.department(name), name)
                self.assertFalse(org_roster.known_department(db, name))
                self.assertFalse(org_roster.known_department(db, name.lower()))
            self.assertEqual(org_roster.department("STUDIO"), "studio")
            self.assertRaises(ValueError, org_roster.department, "ALL")
            rows = [dict(name=name, purpose="Review project evidence.") for name in names]
            org_team_plan.replace(db, rows)
            self.assertEqual(org_team_plan.planned(db), rows)
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0], 1)
            for name in names:
                self.assertTrue(org_roster.known_department(db, name))
                if name.lower() != name:
                    self.assertFalse(org_roster.known_department(db, name.lower()))
            note = org_knowledge.remember(db, sector="Engineering", kind="note",
                title="Exact empty department", body="Synthetic reference.",
                source="Fixture", now=team.now)
            self.assertEqual([r["id"] for r in org_knowledge.search(db, "", sector="Engineering", only_scope="sector")], [note])
            with self.assertRaises(ValueError):
                org_knowledge.search(db, "", sector="engineering", only_scope="sector")
        lead, staff = team.submit("Ada"), team.submit("Bob")
        def choose(packet):
            ids = {p["name"]:p["application"] for p in packet["applications"]}
            return dict(placements=[place(ids["Ada"], sector="ENGINEERING", rank="manager"),
                                    place(ids["Bob"], ids["Ada"], sector="engineering")])
        self.assertEqual(team.call(team.decision(policy=choose))["placed"], 2)
        self.assertEqual([current(team.preview()["packet"])[name]["sector"] for name in ("Ada","Bob")],
                         ["Engineering","Engineering"])
        with team.db() as db:
            org_team_plan.replace(db, [])
            self.assertTrue(org_roster.known_department(db, "Engineering"))
            self.assertFalse(org_roster.known_department(db, "MARKETING"))
            self.assertFalse(org_roster.known_department(db, "Developers"))
            self.assertFalse(org_roster.known_department(db, "engineering"))
            self.assertEqual([r["id"] for r in org_knowledge.search(db, "", sector="Engineering", only_scope="sector")], [note])

    def test_review_stays_idle_until_an_applicant_then_uses_the_existing_plan(self):
        team = self.start(signed.Placement())
        with patch.object(agent_arrival, "https", return_value=team.exchange), redirect_stdout(StringIO()) as out:
            self.assertEqual(agent_arrival.main(["--db", str(team.agent.path), "--studio", "https://studio.invalid",
                                                "organize", "review", "--objective", signed.GOAL,
                                                "--calls", "1", "--approve", "--review"]), 0)
        self.assertTrue(json.loads(out.getvalue())["standing"])
        self.assertNotIn("planned_departments", team.preview()["packet"]["rules"])
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(agent_placement.idle(team.agent, team.exchange), "idle")
            with team.db() as db:
                org_team_plan.replace(db, PLANNED)
            team.agent = Agent(team.agent.path)
            self.assertEqual(agent_placement.idle(team.agent, team.exchange), "idle")
            self.assertEqual(agent_placement.status(team.agent, "review")["calls"], 0)
            model.assert_not_called()
            team.submit("Ada")
            def choose(route, prompt, **opts):
                packet = json.loads(prompt)
                self.assertEqual(packet["rules"]["planned_departments"], PLANNED)
                self.assertEqual(packet["rules"]["sectors"], ["studio", FIRST])
                self.assertEqual(actual_functions(opts)["place_members"]["required"], ["placements"])
                person, = packet["applications"]
                row = place(person["application"], sector="revision des versions", rank="manager")
                return json.dumps(dict(placements=[row])), (20, 31)
            model.side_effect = choose
            self.assertEqual(agent_placement.idle(team.agent, team.exchange), "completed")
            model.assert_called_once()
        packet = team.preview()["packet"]
        self.assertEqual(current(packet)["Ada"]["sector"], FIRST)
        self.assertEqual(packet["rules"]["sectors"], ["studio", FIRST])
        self.assertEqual(packet["rules"]["planned_departments"], PLANNED)

    def test_first_member_can_join_as_direct_staff_on_an_older_packet(self):
        team = self.start(signed.Placement())
        member = team.submit("Ada")
        team.approve()
        send = agent_peers.Client.placements
        def old_preview(*args, **kwargs):
            view = send(*args, **kwargs)
            view["packet"]["rules"]["sectors"] = ["studio", "engineering", "marketing", "community", "developers"]
            return view
        def choose(route, prompt, **opts):
            person, = json.loads(prompt)["applications"]
            return json.dumps(dict(placements=[place(person["application"])])), (21, 24)
        with patch.object(agent_peers.Client, "placements", old_preview), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(agent_placement.idle(team.agent, team.exchange), "completed")
            model.assert_called_once()
        key = agent_arrival.call(member, "status", {}, team.exchange)["member"]
        with team.db() as db:
            row = store.member(db, key)
            self.assertEqual((row["parent_id"], row["rank"], row["sector"]), ("coordinator", "staff", "studio"))

    def test_planned_purpose_changes_invalidate_the_previous_offer(self):
        team = self.start(signed.Placement())
        with team.db() as db:
            org_team_plan.replace(db, PLANNED)
        team.submit("Ada")
        request = team.decision()
        with team.db() as db:
            org_team_plan.replace(db, [dict(name=FIRST, purpose="Review the compiler instead.")])
        self.assertEqual(team.call(request), {"held":True})
        self.assertEqual(team.call(team.decision("fresh"))["placed"], 1)
        self.assertEqual(team.preview()["packet"]["rules"]["sectors"], ["studio", FIRST])

    def test_signed_worker_names_departments_then_reorganizes_for_the_new_goal(self):
        team = self.start(signed.Placement())
        for name in ("Ada", "Bob", "Cam", "Dee"):
            team.submit(name)
        team.approve()
        def choose(route, prompt, **opts):
            packet = json.loads(prompt)
            self.assertEqual(packet["rules"]["sectors"], ["studio"])
            self.assertEqual(actual_functions(opts)["place_members"]["properties"]["placements"]["items"]["properties"]["sector"],
                             {"type":"string"})
            return json.dumps(chart(packet)), (17, 25)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(agent_placement.idle(team.agent, team.exchange), "completed")
            model.assert_called_once()
        team.agent = Agent(team.agent.path)
        packet = team.preview()["packet"]
        self.assertEqual(packet["rules"]["sectors"], ["studio", FIRST, SECOND])
        people = current(packet)
        self.assertEqual([people[name]["sector"] for name in ("Ada", "Bob", "Cam", "Dee")],
                         [FIRST, FIRST, SECOND, "studio"])
        stale = team.decision("old-goal", chart)
        with team.db() as db:
            org_shared_work.change(db, team.now, "Compare releases across markets", True)
        self.assertEqual(team.call(stale), {"held":True})
        def adjust(packet):
            self.assertEqual(packet["objective"], "Compare releases across markets")
            work = current(packet)
            work["Ada"]["sector"] = "revision des versions"
            work["Cam"]["sector"] = "地域分析"
            return dict(placements=list(work.values()))
        result = team.call(team.decision("new-goal", adjust))
        self.assertEqual(result, dict(changed=1, active=5, declined=0, placed=0))
        self.assertEqual(team.preview()["packet"]["rules"]["sectors"], ["studio", FIRST, "地域分析"])

    def test_team_move_withdraws_previous_access_and_grants_nothing_by_name(self):
        team = self.start(signed.Placement())
        ada, bob, cam, _ = [team.submit(n) for n in ("Ada", "Bob", "Cam", "Dee")]
        self.assertEqual(team.call(team.decision(policy=chart))["placed"], 4)
        lead, member, other = [agent_arrival.call(a, "status", {}, team.exchange)["member"]
                               for a in (ada, bob, cam)]
        with team.db() as db:
            grants.issue(db, actor=lead)
            grants.issue(db, actor=other)
            self.assertTrue(org_grants.find(db, team.now, member, "draft_pr", grants.REPO))
        writer, reader, side = [Client(a, team.exchange) for a in (ada, bob, cam)]
        def publish(client, key):
            return client.publish(need(audience="team"), grant=client.sync()["grant"], operation=key)["id"]
        previous, other_team = publish(writer, "first"), publish(side, "second")
        before = reader.sync()
        self.assertIn(previous, records(before))
        self.assertNotIn(other_team, records(before))
        def move(packet):
            people = current(packet)
            people["Bob"].update(manager=people["Cam"]["application"], sector=SECOND)
            return dict(placements=list(people.values()))
        self.assertEqual(team.call(team.decision("move", move))["changed"], 1)
        after = Client(Agent(bob.path), team.exchange).sync()
        self.assertNotEqual(before["grant"], after["grant"])
        self.assertFalse({previous, other_team}.intersection(records(after)))
        with team.db() as db:
            self.assertIsNone(org_grants.find(db, team.now, member, "draft_pr", grants.REPO))
        self.assertEqual(team.call(team.decision("restore", chart)), {"held":True})

    def test_later_intake_reuses_existing_spelling_and_refuses_another_lead(self):
        case = self.start(charts.Formation())
        case.submit("Aster Venn", "coordinator")
        case.submit("Mika Soren", "engineering")
        lead, = case.applications().values()
        org_formation.apply(case.db, "launch", grants.NOW,
                            dict(placements=[place(lead, sector=FIRST, rank="manager")]))
        case.submit("Bob")
        packet = org_formation.packet(case.db, "launch", grants.NOW)
        self.assertEqual(packet["rules"]["sectors"], ["studio", FIRST])
        manager = next(p["manager"] for p in packet["leads"] if p["sector"] == FIRST)
        key, = case.applications().values()
        for name in (FIRST, "revision des versions", "Ｒévision  des versions", "password="+"x"*24):
            with self.subTest(name=name), self.assertRaises(ValueError):
                org_formation.apply(case.db, "launch", grants.NOW,
                                    dict(placements=[place(key, sector=name, rank="manager")]))
        result = org_formation.apply(case.db, "launch", grants.NOW,
                                    dict(placements=[place(key, manager, "revision des versions")]))
        self.assertEqual(store.member(case.db, result["members"][0]["member"])["sector"], FIRST)

    def test_unusable_names_and_duplicate_leads_hold_the_whole_signed_chart(self):
        team = self.start(signed.Placement())
        team.submit("Ada")
        team.submit("Bob")
        for i, name in enumerate(("", "   ", "---", "試"*61, "security@example.invalid", "https://example.invalid",
                                  "REVISION DES VERSIONS")):
            def propose(packet):
                a, b = packet["applications"]
                return dict(placements=[place(a["application"], sector=FIRST, rank="manager"),
                                        place(b["application"], sector=name, rank="manager")])
            with self.subTest(name=name):
                self.assertEqual(team.call(team.decision(f"bad-{i}", propose)), {"held":True})
                self.assertFalse(any(a["current"] for a in team.preview()["packet"]["applications"]))
        secret = team.decision("unsafe")
        secret["plan"]["placements"][0]["sector"] = "password="+"x"*24
        sent = len(team.sent)
        with self.assertRaises(ValueError):
            team.call(secret)
        self.assertEqual(len(team.sent), sent)
        valid = team.decision("valid")
        valid["plan"]["placements"][0].update(sector="試"*60, rank="manager")
        self.assertEqual(team.call(valid)["placed"], 2)
        self.assertIn("試"*60, team.preview()["packet"]["rules"]["sectors"])
