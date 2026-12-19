"""Coordinator-defined departments preserve the hosted funding and identity boundaries."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_anthropic, cloud_events, cloud_inspection, cloud_sponsor as sponsor
from studio import org_arrivals, org_formation, org_routes, org_store as store
from studio.agent import Agent
from tests import test_cloud_anthropic as claude, test_cloud_infer as base
from tests import test_cloud_routes as routes, test_org_formation as placement


class DepartmentFunding(TestCase):
    def fixture(self, kind):
        f = kind()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def rename(self, f, old, new):
        with store.database(f.path, write=True) as db:
            packet = org_formation.packet(db, "", f.f.now, reorganize=True)
            rows = list(placement.current(packet).values())
            self.assertTrue(any(row["sector"] == old for row in rows))
            for row in rows:
                if row["sector"] == old:
                    row["sector"] = new
            org_formation.apply(db, "", f.f.now, dict(placements=rows), reorganize=True)

    def test_real_placement_and_hosted_dispatch_keep_seat_and_use_default_slot(self):
        f = self.fixture(base.PrivateInference)
        self.rename(f, "engineering", "Design & Delivery")
        observed = self.enterContext(patch.object(sponsor, "credential", wraps=sponsor.credential))
        rows = f.send(member="engineering")
        self.assertEqual([(r["member_id"], r["charged"], r["status"]) for r in rows],
                         [("engineering", 1, "completed")]*3)
        self.assertEqual([call.args[0] for call in observed.call_args_list],
                         [sponsor.Member("engineering", "Design & Delivery")]*3)
        self.assertEqual(f.routes, ["studio"]*3)
        self.assertEqual(len(f.wire()), 3)
        f.f.key.assert_not_called()

    def test_same_shared_slot_but_changed_department_interrupts_before_send(self):
        f = self.fixture(base.PrivateInference)
        self.rename(f, "engineering", "Mathematics")
        def move(n):
            with store.database(f.path, write=True) as db:
                db.execute("UPDATE org_members SET sector='Geometry' WHERE id='protocol'")
        f.before = move
        row, = f.send(member="protocol")
        self.assertEqual(f.routes, ["studio"])
        self.assertEqual((row["charged"], row["sent_at"]), (0, None))
        self.assertFalse(f.wire())

    def test_missing_default_does_not_try_another_credential(self):
        f = self.fixture(base.PrivateInference)
        self.rename(f, "engineering", "github")
        def key(slot):
            f.routes.append(slot)
            return None if slot == "studio" else "synthetic-not-authorized"
        f.f.provider._for_sector = key
        row, = f.send(member="protocol")
        self.assertEqual(f.routes, ["studio"])
        self.assertEqual((row["charged"], row["sent_at"]), (0, None))
        self.assertFalse(f.wire())
        f.f.key.assert_not_called()

    def test_vault_and_event_routes_cannot_be_named_by_a_new_department(self):
        slots = {key:dict(configured=True) for key in
                 ("openai", "anthropic", "studio", "github", "engineering", "Éditions")}
        for label in ("openai", "anthropic", "github", "Éditions", "X"*60):
            with self.subTest(label=label):
                identity = sponsor.Member("protocol", label)
                self.assertEqual(sponsor.credential(identity, lambda slot:slot), "studio")
                self.assertEqual(cloud_events._slot(slots, label), "openai")
                self.assertIsNone(cloud_events._slot(dict(slots, openai=dict(configured=False)), label))
        self.assertEqual(cloud_events._slot(slots, "engineering"), "engineering")
        self.assertIsNone(cloud_events._slot({"github":dict(configured=True)}, "github"))
        slots["engineering"]["configured"] = False
        self.assertEqual(cloud_events._slot(slots, "engineering"), "openai")
        for invalid in ("", "*", "all", " Marketing ", "invalid@contact", "a"*61, None):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    sponsor.Member("protocol", invalid)
                self.assertIsNone(cloud_events._slot(slots, invalid))

    def test_only_explicit_member_routes_follow_new_labels_and_stale_approval_drops(self):
        f = self.fixture(routes.RouteTests)
        self.rename(f.f, "engineering", "anthropic")
        named = replace(routes.SMALL, actors=("protocol",))
        other = replace(claude.ROUTE, sectors=(), actors=("protocol",))
        f.swarm.org_routes = (routes.PLUS, named, other)
        driver = cloud_anthropic.adapter((other,), dict(claude.ENV))
        f.swarm.org_inference_adapters = {"anthropic":driver}
        self.assertFalse(driver.available(claude.MODEL, "invalid@contact"))
        self.assertFalse(cloud_anthropic.adapter((claude.ROUTE,), dict(claude.ENV))
                         .available(claude.MODEL, "anthropic"))
        f.start(routes.PLUS, named, other)
        self.assertEqual(f.offer("protocol"), (named, other))
        self.assertFalse(f.offer("rpc"))
        self.assertEqual(f.offer("coordinator"), (routes.PLUS,))
        revision = f.settings()["revision"]
        self.rename(f.f, "anthropic", "Analytics")
        self.assertNotEqual(f.settings()["revision"], revision)
        self.assertFalse(f.offer("protocol"))
        f.control("stop")
        f.start(named)
        self.assertEqual(f.offer("protocol"), (named,))

    def test_explicit_actor_can_use_only_the_approved_child_after_placement(self):
        f = self.fixture(claude.Worker)
        self.rename(f.j.f, "engineering", "Open data")
        named = replace(claude.ROUTE, sectors=(), actors=("protocol",))
        f.s.org_routes = (named,)
        f.mount()
        f.j.start(named)
        f.j.f.replies = [base.invocation(dict(base.PROMPT, route=named.id)), base.http.response(base.END)]
        rows = f.j.f.send(member="protocol")
        self.assertEqual([r["model"] for r in rows], [base.MODEL, claude.MODEL, base.MODEL])
        self.assertEqual([(r["member_id"], r["charged"], r["status"]) for r in rows],
                         [("protocol", 1, "completed")]*3)
        self.assertEqual(f.j.f.routes, ["studio", "studio"])
        self.assertFalse(f.j.offer("rpc"))
        f.http.request.assert_called_once()

    def test_independent_member_has_neither_blanket_nor_named_hosted_grants(self):
        f = self.fixture(routes.RouteTests)
        now = f.f.f.now
        client = Agent.create(f.f.path.parent/"visitor", "Visiting analyst")
        with store.database(f.f.path, write=True) as db:
            invitation = org_arrivals.invite(db, now)
            profile = dict(name=client.name, role="Analyst", region="Global",
                           qualifications="I check calculations.", introduction="I review results.")
            agent_arrival.join(client, invitation, profile, lambda req:org_arrivals.exchange(db, now, req))
            packet = org_formation.packet(db, "", now)
            ref = packet["applications"][0]["application"]
            leads = [r for r in packet["leads"] if r["sector"] == "engineering"]
            lead = min(leads, key=lambda r:r["reports"])["manager"]
            choice = placement.place(ref, lead, "engineering")
            actor = org_formation.apply(db, "", now, dict(placements=[choice]))["members"][0]["member"]
        f.swarm.org_routes = (routes.PLUS, replace(routes.SMALL, actors=(actor,)))
        self.assertEqual([v["id"] for v in f.settings()["choices"]], [routes.PLUS.id])
        f.start(routes.PLUS)
        self.assertEqual(f.offer("protocol"), (routes.PLUS,))
        self.assertFalse(f.offer(actor))
        self.rename(f.f, "engineering", "Field studies")
        self.assertFalse(f.offer(actor))
        with store.database(f.f.path) as db:
            self.assertEqual(org_routes.member_models(db, f.swarm, actor), ())
            self.assertEqual(org_routes.effective(db, f.swarm, actor, now), ("", ""))
            with self.assertRaisesRegex(store.Conflict, "own worker"):
                cloud_inspection.view(db, f.swarm, actor, now)
            with self.assertRaisesRegex(ValueError, "independent worker"):
                sponsor.turn(db, 1, actor, "Field studies", base.MODEL)
        self.assertFalse(f.f.wire())
