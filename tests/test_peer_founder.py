"""First hosted image, signed applications and an offline, metered Aster turn."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_assembly, model, org_arrivals, org_arrival_mail, org_founder
from studio import org_store as store, pg_workspace
from studio.agent import Agent
from tests import test_org_runtime as scripted
from tests.hosted_fixture import hosted
from tests.test_assembly_journey import _Blocks
from tests.test_org_formation import current, defer, place


class _EmptyStore(_Blocks):
    """Run the real Workspace constructor against the offline block adapter."""
    local = None

    @contextmanager
    def connection(self):
        if self.db.in_transaction:
            yield self
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self

    def execute(self, sql, args=()):
        if "to_regclass" in sql and "IS NULL" in sql:
            return self.db.execute("SELECT NOT EXISTS(SELECT 1 FROM sqlite_master WHERE name=?)",(sql.split("'")[1],))
        if "FROM studio_media" in sql and "event_id=ANY" in sql:
            return []
        return super().execute(sql.replace("''::bytea","X''"),args)


class Founder(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))

    def image(self, mode):
        path = self.root/"workspace"
        with patch.dict(os.environ,{"STUDIO_INITIAL_ROSTER":mode}):
            path.write_bytes(pg_workspace._initial_image(None))
        return path

    def open(self, pool, mode):
        with patch.dict(os.environ,{"STUDIO_INITIAL_ROSTER":mode}):
            return pg_workspace.Workspace(pool,None)

    def test_minimal_seed_stays_stopped_and_preserves_later_hires(self):
        path = self.image("founder")
        with store.database(path,write=True) as db:
            self.assertEqual(list(map(tuple,db.execute("SELECT id,name FROM org_members"))),
                             [("coordinator","Aster Venn")])
            self.assertEqual(db.execute("SELECT count(*) FROM org_reserved_names").fetchone()[0],1)
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(store.settings(db)["budget"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(cloud_assembly.current(db))
            lead = store.hire(db,scripted.NOW,store.member(db,"coordinator"),"manager","Mika Soren","Art director")
        for mode in ("demo","invalid"):
            with patch.dict(os.environ,{"STUDIO_INITIAL_ROSTER":mode}):
                store.init(path,scripted.NOW+1)
            with store.database(path) as db:
                self.assertEqual(store.member(db,lead)["role"],"Art director")
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],2)
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_new_hosted_workspaces_default_to_an_unclaimed_coordinator(self):
        for mode in (None, "", " \t", "independent"):
            env = {} if mode is None else {"STUDIO_INITIAL_ROSTER": mode}
            with self.subTest(mode=mode), patch.dict(os.environ, env, clear=True):
                pool = _EmptyStore(sqlite3.connect(":memory:"))
                self.addCleanup(pool.db.close)
                workspace = pg_workspace.Workspace(pool, None)
                with store.database(workspace) as db:
                    self.assertTrue(org_founder.pending(db))
                    self.assertTrue(cloud_assembly.current(db))
                    person, = db.execute("SELECT * FROM org_members")
                    self.assertEqual((person["id"], person["name"], person["rank"]),
                                     ("coordinator", "Awaiting coordinator", "coordinator"))
                    self.assertFalse(person["personality"] or person["interests"])
                    ctl = store.settings(db)
                    self.assertFalse(ctl["enabled"] or ctl["budget"])
                    self.assertEqual(ctl["goal"], store.DEFAULT_GOAL.replace("Aster, help", "Help"))
                    self.assertNotIn("42", ctl["goal"])
                    self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())

    def test_explicit_demo_and_clean_schema_leave_existing_members_alone(self):
        path = self.image("demo")
        with patch.dict(os.environ,{"STUDIO_INITIAL_ROSTER":"founder"}):
            store.init(path,scripted.NOW,founder_only=True)
            schema = self.root/"clean"
            schema.write_bytes(pg_workspace._bootstrap(None))
        for workspace in (path,schema):
            with store.database(workspace) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active").fetchone()[0],42)
                self.assertEqual(store.member(db,"engineering")["name"],"Mika Soren")

    def test_invalid_first_choice_rolls_back_and_existing_workspace_ignores_setting(self):
        pool = _EmptyStore(sqlite3.connect(":memory:"))
        self.addCleanup(pool.db.close)
        with self.assertRaisesRegex(ValueError,"STUDIO_INITIAL_ROSTER"):
            self.open(pool,"foundre")
        self.assertFalse(pool.db.execute("SELECT 1 FROM sqlite_master WHERE name='studio_workspace'").fetchone())
        for mode in ("demo","founder","foundre"):
            workspace = self.open(pool,mode)
            self.assertEqual(workspace.revision(),1)
            with store.database(workspace) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],42)

    def request(self, name, route, packet, schema, instructions, **options):
        if "placements" not in schema["properties"]:
            return self.w.provider(name,route,packet,schema,instructions,**options)
        self.assertFalse(packet["formation"])
        self.assertEqual(packet["objective"],self.goal)
        self.assertEqual([r["manager"] for r in packet["leads"]],["founder"])
        kept = current(packet)
        fresh, = [r for r in packet["applications"] if not r["current"]]
        ref = fresh["application"]
        self.assertIn(ref,packet["rules"]["text_only"])
        if not kept:
            placement = place(ref,"founder","community","manager","Exhibition director")
        elif fresh["name"]=="Rio Moon":
            placement = place(ref,kept["Sam Green"]["application"],"community",role="Ceramics tutor")
        else:
            placement = defer(ref)
        answer = dict(placements=[*kept.values(),placement])
        self.assertTrue(model._matches(answer,schema))
        options["before_send"]()
        self.w.sent.append(packet)
        return answer,scripted.USAGE

    def exchange(self, packet):
        with store.database(self.w.path,write=True) as db:
            return org_arrivals.exchange(db,self.w.now,packet)

    def submit(self, name):
        client = Agent.create(self.root/name,name)
        with store.database(self.w.path,write=True) as db:
            invitation = org_arrivals.invite(db,self.w.now,batch="open")
        profile = dict(name=name,role="Sculptor",region="Global",qualifications="Ceramics",
                       introduction="I run pottery workshops.")
        self.assertEqual(agent_arrival.join(client,invitation,profile,self.exchange)["state"],"submitted")
        return client

    def test_signed_first_leader_then_report_and_deferral_without_demo_formation(self):
        self.w = w = scripted.OrganizationRuntime()
        self.goal = "Organize a local ceramics exhibition."
        pool = _EmptyStore(sqlite3.connect(":memory:"))
        self.addCleanup(pool.db.close)
        w.path,w.now,w.sent = self.open(pool,"founder"),scripted.NOW,[]
        w.swarm = hosted(w.path,Path(__file__).resolve().parents[1]/"sources")
        w.swarm.org_api_model,w.swarm.org_api_request = "test-hosted",self.request
        w.swarm.org_cloud_engineering = True
        # Emulate the existing-roster access receipt without running a formation.
        with store.database(w.path,write=True) as db:
            db.execute(cloud_assembly._TABLE)
            db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,
                revision,cap,synced) VALUES('open','active',?,1,'','','',0,0,1)""",(w.now,))
        first = self.submit("Sam Green")
        self.assertFalse(w.tick())
        self.assertEqual(w.usage()["calls"],0)
        w.owner_action("start",goal=self.goal,budget=20,staffing=True)
        self.assertTrue(w.tick())  # The ordinary Start notice has priority.
        self.assertEqual(w.sent[0]["you"]["id"],"coordinator")
        self.assertNotIn("applications",w.sent[0])
        self.assertTrue(w.tick(after=30))
        head = agent_arrival.call(first,"status",{},self.exchange)
        self.assertEqual(head["state"],"placed")
        w.swarm.db_path = w.path = self.open(pool,"demo")
        second = self.submit("Rio Moon")
        self.assertTrue(w.tick(after=30))
        report = agent_arrival.call(second,"status",{},self.exchange)
        self.assertEqual(report["state"],"placed")
        third = self.submit("Jo Birch")
        self.assertTrue(w.tick(after=30))
        self.assertEqual(agent_arrival.call(third,"status",{},self.exchange)["state"],"declined")
        self.assertFalse(w.tick(after=30))
        self.assertEqual(w.usage()["calls"],4)
        with store.database(w.path) as db:
            self.assertEqual(org_arrival_mail.external(db),{head["member"],report["member"]})
            manager = store.member(db,head["member"])
            self.assertEqual((manager["rank"],manager["role"],manager["parent_id"]),
                             ("manager","Exhibition director","coordinator"))
            self.assertEqual(store.member(db,report["member"])["parent_id"],head["member"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],3)
            self.assertEqual(set(r[0] for r in db.execute("SELECT member_id FROM org_turns")),{"coordinator"})
