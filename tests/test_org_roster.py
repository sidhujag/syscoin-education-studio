"""Local membership changes and reporting invariants, with no workers or services."""
from collections import Counter, deque
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_projects, org_roster as roster
from tests import seeded_roster


class RosterTests(TestCase):
    def test_workspace_bootstrap_rolls_back_schema_and_team_together(self):
        from studio import org_store
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"workspace.db"
            with patch("studio.org_chat.upgrade",side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError,"interrupted"):
                    seeded_roster.init(path,100)
            with org_store.database(path) as db:
                self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'org_%'").fetchone())
            seeded_roster.init(path,101)
            seeded_roster.init(path,102)
            with org_store.database(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],len(self.members()))
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def setUp(self):
        self.db = self.open_db(":memory:")
        seeded_roster.bootstrap(self.db, 100)
        self.db.commit()

    def open_db(self, path):
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(roster.SCHEMA)
        return db

    def add(self, parent, rank="staff", name="", role="", region=""):
        return roster.add(self.db, parent, rank, name, role, region, 120)

    def member(self, key):
        return self.db.execute("SELECT * FROM org_members WHERE id=?", (key,)).fetchone()

    def members(self):
        return {r["id"]: r for r in self.db.execute("SELECT * FROM org_members WHERE active=1")}

    def check_tree(self):
        members = self.members()
        children = Counter(row["parent_id"] for row in members.values())
        self.assertEqual(children[None], 1)
        self.assertLessEqual(max(children.values()), roster.MAX_REPORTS)
        leads = [m for m in members.values() if m["parent_id"] == "coordinator" and m["sector"] != "studio"]
        self.assertCountEqual([m["sector"] for m in leads], ["engineering", "marketing", "community", "developers"])
        self.assertTrue(all(m["rank"] == "manager" for m in leads))
        for row in members.values():
            self.assertRegex(row["id"], r"^[a-z0-9-]+$")
            visited = set()
            while row["parent_id"]:
                self.assertNotIn(row["id"], visited)
                visited.add(row["id"])
                parent = members[row["parent_id"]]
                if parent["id"] != "coordinator":
                    self.assertEqual(parent["sector"], row["sector"])
                    self.assertEqual(parent["rank"], "manager")
                row = parent
            self.assertEqual(row["id"], "coordinator")
            self.assertLessEqual(len(visited), roster.MAX_DEPTH)
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_seed_includes_distinct_specialists_and_regional_teams(self):
        self.check_tree()
        members = self.members()
        self.assertTrue(28 <= len(members) <= 42)
        for field in ("name", "personality", "interests"):
            self.assertEqual(len({m[field] for m in members.values() if m[field]}), len(members))
        for sector in ("engineering", "marketing", "community", "developers"):
            self.assertEqual(members[sector]["parent_id"], "coordinator")
        expected = {"Spanish-speaking communities", "Africa", "India", "North America", "Europe", "Emerging markets"}
        regional = [m for m in members.values() if m["parent_id"] == "community" and m["rank"] == "manager"]
        self.assertTrue(expected <= {m["region"] for m in regional})
        for manager in regional:
            self.assertTrue(any(m["parent_id"] == manager["id"] and m["region"] == manager["region"]
                                and m["rank"] == "staff" for m in members.values()))
        for key, term in (("wallet-dev", "wallet"), ("zksys-lab", "zksys"), ("product-design", "design"),
                          ("protocol-research", "research"), ("operations", "engineer")):
            self.assertIn(term, members[key]["role"].lower())

    def test_engineering_has_distinct_protocol_research_and_delivery_responsibilities(self):
        members = self.members()
        lead = members["engineering-team"]
        self.assertEqual((lead["role"], lead["parent_id"], lead["rank"]),
                         ("General engineering team leader", "engineering", "manager"))
        expected = {
            "engineering-team": {"RPC engineer", "DevOps engineer", "Visualization and engineering tools developer"},
            "protocol": {"Protocol engineer", "Research and development scientist",
                         "Zero-knowledge engineer and researcher", "zkSYS protocol engineer"},
        }
        for parent, roles in expected.items():
            staff = [m for m in members.values() if m["parent_id"] == parent and m["rank"] == "staff"]
            self.assertTrue(roles <= {m["role"] for m in staff})
            self.assertTrue(all(m["sector"] == "engineering" for m in staff))

    def test_restart_preserves_replacements_retirements_and_parent_links(self):
        folder = self.enterContext(TemporaryDirectory())
        path = Path(folder) / "roster.sqlite"
        db = self.open_db(path)
        with db:
            seeded_roster.bootstrap(db, 100)
            roster.retire(db, "wallet-dev", "Project wrapped up.", 110)
            lead = roster.retire(db, "developers", "New focus.", 120)
            custom = roster.add(db, lead, "staff", "Rin Poe", "Mobile developer", "", 125)
        snapshot = db.execute("SELECT * FROM org_members ORDER BY id").fetchall()
        db.close()
        self.db = self.open_db(path)
        roster.bootstrap(self.db, 200)
        roster.bootstrap(self.db, 300)
        self.assertEqual(self.db.execute("SELECT * FROM org_members ORDER BY id").fetchall(), snapshot)
        self.assertEqual(self.member("developer-products")["parent_id"], lead)
        self.assertEqual(self.member(custom)["parent_id"], lead)
        self.assertEqual(self.member("wallet-dev")["active"], 0)
        self.assertEqual(self.member("developers")["retired_at"], 120)
        self.assertEqual(self.member("developers")["reason"], "New focus.")
        self.check_tree()

    def test_caller_owns_transaction_including_bootstrap(self):
        db = self.open_db(":memory:")
        db.execute("BEGIN IMMEDIATE")
        seeded_roster.bootstrap(db, 100)
        roster.add(db, "protocol", "manager", "", "", "", 101)
        roster.retire(db, "engineering", "Change lead.", 102)
        db.rollback()
        self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 0)

    def test_new_members_inherit_focus_and_can_specialize_without_changing_sector(self):
        manager = self.add("community-india", "manager")
        inherited = self.member(manager)
        self.assertEqual(inherited["sector"], "community")
        self.assertEqual(inherited["region"], "India")
        for field in ("name", "role"):
            self.assertTrue(inherited[field])
        self.assertEqual((inherited["interests"],inherited["personality"]),("",""))
        worker = self.add(manager, name="   Mira    Kale ", role="Language researcher", region="Hindi speakers")
        row = self.member(worker)
        self.assertEqual((row["name"], row["role"], row["region"], row["sector"]),
                         ("Mira Kale", "Language researcher", "Hindi speakers", "community"))
        for parent, rank in ((worker, "staff"), ("missing", "manager"), ("engineering", "coordinator"),
                             ("engineering", "intern")):
            with self.subTest(parent=parent, rank=rank):
                self.assertFalse(roster.capacity(self.db, parent, rank))
                with self.assertRaises(ValueError):
                    self.add(parent, rank)
        self.check_tree()

    def test_coordinator_can_expand_and_retire_its_own_studio_branch(self):
        lead_ids = {m["id"] for m in self.members().values() if m["parent_id"] == "coordinator"}
        self.assertTrue(roster.capacity(self.db, "coordinator", "manager"))
        self.assertTrue(roster.capacity(self.db, "coordinator", "staff"))
        manager = self.add("coordinator", "manager")
        peer = self.add("coordinator", "manager")
        assistant = self.add("coordinator")
        supervisor = self.add(manager, "manager")
        worker = self.add(manager)
        nested = self.add(supervisor)
        keys = {manager, peer, assistant, supervisor, worker, nested}
        self.assertEqual(len(keys), 6)
        self.assertTrue(all(self.member(key)["sector"] == "studio" for key in keys))
        self.assertIsNone(roster.retire(self.db, assistant, "Finished.", 130))
        self.assertIsNone(roster.retire(self.db, manager, "Simplify the team.", 135))
        self.assertEqual(self.member(supervisor)["parent_id"], "coordinator")
        self.assertEqual(self.member(worker)["parent_id"], "coordinator")
        self.assertEqual(self.member(nested)["parent_id"], supervisor)
        self.assertEqual(self.member(peer)["active"], 1)
        self.assertTrue(all(self.member(key)["active"] for key in lead_ids))
        while roster.capacity(self.db, "coordinator", "staff"):
            self.add("coordinator")
        self.assertFalse(roster.capacity(self.db, "coordinator", "manager"))
        successor = roster.retire(self.db, "marketing", "Change lead.", 140)
        self.assertEqual(self.member(successor)["parent_id"], "coordinator")
        self.assertEqual(self.member(successor)["sector"], "marketing")
        self.check_tree()

    def test_labels_are_bounded_and_retired_aliases_cannot_be_reused(self):
        key = self.add("design", name="Vela Finch")
        roster.retire(self.db, key, "Completed the design review.", 150)
        for change in ({"name": "ＶELA   Finch"}, {"name": "N" * 61}, {"name": None},
                       {"role": "R" * 101}, {"region": "R" * 81}, {"region": "One\nTwo"},
                       {"name": "@account"}, {"role": "https://example.org"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.add("design", **change)
        with self.assertRaises(ValueError):
            roster.retire(self.db, key, "Again.", 155)
        self.assertFalse(roster.capacity(self.db, key, "staff"))
        with self.assertRaises(ValueError):
            roster.retire(self.db, "coordinator", "New lead.", 160, replace=True)
        self.check_tree()

    def test_unicode_name_collisions_across_sectors_preserve_the_display_name(self):
        cases = (
            ("Élodie Rowe", ("élodie rowe", "E\u0301lodie Rowe", "ＥＬＯＤＩＥ  Rowe", "Elodie\u00a0Rowe")),
            ("Róisín O’Neil", ("Roisin O'Neil", "roisin o‘neil", "Roisin OʼNeil", "Roisin O＇Neil")),
            ("Grüße Nord", ("GRUSSE NORD",)),
            ("Μαρία Λίμα", ("ΜΑΡΙΑ ΛΙΜΑ",)),
        )
        for name, variants in cases:
            key = self.add("design", name=name)
            for duplicate in variants:
                with self.subTest(duplicate=duplicate), self.assertRaisesRegex(ValueError, "distinct"):
                    self.add("protocol", name=duplicate)
            self.assertEqual(self.member(key)["name"], name)
        self.assertEqual(self.member(self.add("protocol", name="Élodie Rose"))["name"], "Élodie Rose")
        with self.assertRaises(ValueError):
            self.add("protocol", name="\u0301")

    def test_built_in_activity_labels_are_reserved_for_the_owner_and_studio(self):
        for label in ("Owner", "Studio", "  ówner ", "ＳＴＵＤＩＯ"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "reserved"):
                self.add("coordinator", name=label)
        self.assertEqual(self.member(self.add("design", name="Studio Moss"))["name"], "Studio Moss")

    def test_upgrade_reserves_ambiguous_legacy_names_without_rewriting_history(self):
        first = self.add("protocol", name="Élodie Rowe")
        second = self.add("design", name="Legacy spelling")
        former = self.add("design", name="Léon O’Neill")
        roster.retire(self.db, former, "Completed the project.", 135)
        # Recreate a pre-upgrade roster. SQLite's own NOCASE accepts both spellings.
        self.db.execute("DROP TABLE org_reserved_names")
        self.db.execute("UPDATE org_members SET name='élodie rowe' WHERE id=?", (second,))
        before = self.db.execute("SELECT * FROM org_members ORDER BY id").fetchall()
        self.db.executescript(roster.SCHEMA)
        roster.bootstrap(self.db, 140)
        roster.bootstrap(self.db, 150)
        self.assertEqual(self.db.execute("SELECT * FROM org_members ORDER BY id").fetchall(), before)
        self.assertNotEqual(self.member(first)["name"], self.member(second)["name"])
        for reserved in ("ELODIE ROWE", "Leon O'Neill"):
            with self.subTest(reserved=reserved), self.assertRaises(ValueError):
                self.add("engineering-team", name=reserved)

    def test_replacement_skips_reserved_spellings_once_even_across_restart(self):
        # Reserve the next twelve aliases after these twelve manual hires.
        first = len(self.members()) + 12 + 1
        reserved = [roster._alias(first + i) for i in range(12)]
        reserved[0] = reserved[0][0] + "\u0301" + reserved[0][1:]
        existing = [self.add("design", name=name) for name in reserved]
        with patch.object(roster, "_alias", wraps=roster._alias) as generate:
            replacement = roster.retire(self.db, existing[0], "New direction.", 130, replace=True)
            self.assertEqual(generate.call_count, len(reserved) + 1)
            self.assertNotIn(roster._name_key(self.member(replacement)["name"]),
                             {roster._name_key(n) for n in reserved})
            self.db.commit()
            roster.bootstrap(self.db, 140)
            generate.reset_mock()
            self.add("protocol")
            self.assertEqual(generate.call_count, 1)

    def test_caller_rollback_releases_custom_and_generated_names(self):
        self.add("design", name="Élodie Rowe")
        alias = self.member(self.add("design"))["name"]
        self.db.rollback()
        self.add("design", name="Elodie Rowe")
        self.assertEqual(self.member(self.add("design"))["name"], alias)

    def test_invalid_turnover_options_cannot_modify_members(self):
        before = self.members()
        for timestamp in (False, -1, "today", float("nan"), 2**63):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                roster.retire(self.db, "design", "New focus.", timestamp, replace=True)
        with self.assertRaises(ValueError):
            roster.retire(self.db, "design", "New focus.", 140, replace="false")
        self.assertEqual(self.members(), before)

    def test_generated_team_has_distinct_names_and_no_centrally_assigned_persona(self):
        manager = self.add("coordinator", "manager", role="Research manager")
        team = [self.member(self.add(manager)) for _ in range(roster.MAX_REPORTS)]
        self.assertEqual({m["role"] for m in team}, {"Research specialist"})
        self.assertEqual(len({m["name"] for m in team}), len(team))
        for field in ("personality", "interests"):
            self.assertEqual({m[field] for m in team}, {""})

    def test_retirement_moves_active_reports_and_preserves_historical_links(self):
        retired = self.add("protocol")
        roster.retire(self.db, retired, "Complete.", 130)
        child = self.add("protocol", "manager")
        grandchild = self.add(child)
        self.assertIsNone(roster.retire(self.db, "protocol", "Merge teams.", 140))
        self.assertEqual(self.member(retired)["parent_id"], "protocol")
        self.assertEqual(self.member(child)["parent_id"], "engineering")
        self.assertEqual(self.member("auxpow")["parent_id"], "engineering")
        self.assertEqual(self.member(grandchild)["parent_id"], child)
        self.assertFalse(roster.capacity(self.db, "protocol", "staff"))
        self.check_tree()

    def test_replacement_preserves_mandate_without_reusing_identity(self):
        for key in ("community-africa", "africa-workshops", "engineering"):
            before = self.member(key)
            replacement = roster.retire(self.db, key, "New direction.", 135, replace=key != "engineering")
            after = self.member(replacement)
            self.assertEqual(self.member(key)["active"], 0)
            self.assertEqual(after["active"], 1)
            self.assertEqual(after["created_at"], 135)
            for field in ("role", "region", "rank", "sector", "parent_id"):
                self.assertEqual(before[field], after[field])
            for field in ("id", "name"):
                self.assertNotEqual(before[field], after[field])
            for field in ("personality", "interests"):
                self.assertEqual(after[field], "")
                self.assertEqual(self.member(key)[field], before[field])
            self.check_tree()

    def test_replacing_at_full_parent_keeps_team_together(self):
        while roster.capacity(self.db, "community", "staff"):
            self.add("community")
        with self.assertRaises(ValueError):
            self.add("community")
        successor = roster.retire(self.db, "community-spanish", "Review.", 160)
        self.assertTrue(successor)
        for child in ("spanish-glossary", "spanish-examples"):
            self.assertEqual(self.member(child)["parent_id"], successor)
        self.check_tree()

    def test_depth_limit_and_cycles_are_rejected_before_mutating_the_tree(self):
        self.assertEqual(roster.MAX_DEPTH, 16)
        parent = "protocol"
        for _ in range(3, roster.MAX_DEPTH):
            parent = self.add(parent, "manager")
        self.assertFalse(roster.capacity(self.db, parent, "manager"))
        with self.assertRaises(ValueError):
            self.add(parent, "manager")
        self.add(parent)
        self.check_tree()
        # Simulate a damaged preexisting path. A cycle, cross-sector link or staff parent
        # must never receive a new member or be used to move reports on retirement.
        self.db.commit()
        for bad_parent in (parent, "marketing", "rpc"):
            self.db.execute("UPDATE org_members SET parent_id=? WHERE id='protocol'", (bad_parent,))
            self.assertFalse(roster.capacity(self.db, "protocol", "staff"))
            with self.assertRaises(ValueError):
                self.add("protocol")
            with self.assertRaises(ValueError):
                roster.retire(self.db, "protocol", "Move.", 150)
            with self.assertRaises(ValueError):
                roster.retire(self.db, bad_parent, "Move.", 150)
            self.db.rollback()
            self.check_tree()

    def test_roster_keeps_growing_past_5000_while_preserving_reporting_limits(self):
        target = 6000
        remaining = target - len(self.members())
        queue = deque([self.add("engineering", "manager")])
        remaining -= 1
        managers_needed = (remaining + roster.MAX_REPORTS - 1) // roster.MAX_REPORTS
        while remaining:
            parent = queue.popleft()
            for _ in range(min(remaining, roster.MAX_REPORTS)):
                if managers_needed:
                    queue.append(self.add(parent, "manager"))
                    managers_needed -= 1
                else:
                    staff = self.add(parent)
                remaining -= 1
        people = self.members()
        self.assertEqual(len(people), target)
        self.assertEqual(len({roster._name_key(row["name"]) for row in people.values()}), target)
        # Two similar names should not differ only by a generated middle initial at this scale.
        pairs = {(row["name"].split()[0], row["name"].split()[-1]) for row in people.values()}
        self.assertEqual(len(pairs), target)
        # The project tree must not scan all members at each level. Count SQLite
        # operations instead of testing wall time, which varies across machines.
        operations = 0

        def progress():
            nonlocal operations
            operations += 1000
            return False

        self.db.set_progress_handler(progress, 1000)
        try:
            query = org_projects._BRANCH + "SELECT count(*) FROM branch"
            self.assertEqual(self.db.execute(query, {"who": "coordinator"}).fetchone()[0], target)
        finally:
            self.db.set_progress_handler(None, 0)
        self.assertLess(operations, target * 200)
        self.assertTrue(roster.capacity(self.db, "developers", "staff"))
        self.add("developers")
        self.assertTrue(roster.capacity(self.db, "community", "manager"))
        self.add("community", "manager")
        roster.retire(self.db, "engineering", "Handoff.", 130)
        roster.retire(self.db, staff, "Complete.", 135)
        self.assertEqual(len(self.members()), target + 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_members").fetchone()[0], target + 3)
        self.check_tree()
