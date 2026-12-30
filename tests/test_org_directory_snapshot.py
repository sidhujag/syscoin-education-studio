"""Current directory results reuse exactly the roster already ranked."""
from copy import copy
from unittest import TestCase
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads, trace_statements

from studio import agent_arrival, agent_peers, cloud_voice, org_directory, org_store
from studio.pg_store import Pool
from tests import test_peer_placement
from tests.independent_fixtures import place


class DirectorySnapshot(TestCase):
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        setup_fixture(self,t)

    def test_wordless_directory_and_large_chart_do_not_read_full_roster(self):
        with self.team.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at)
                VALUES(%s,%s,'studio',%s,%s,'Evidence auditor','Global','','',1,1)""",
                ((f"directory-{i}", "coordinator" if i < 16 else f"directory-{(i-16)//16}",
                  "manager" if i < 4 else "staff", f"Directory person {i:02d}")
                 for i in range(64)))
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0],65)
            expected={**org_directory.overview(db),"partial":True,"matches":[]}
            for query in ("", "  ", "☀", "… 🔧 _"):
                with self.subTest(query=query):
                    with trace_statements() as trace:
                        self.assertEqual(org_directory.lookup(db,query),[])
                    self.assertEqual(len(trace),0)
                    with trace_statements() as trace:
                        self.assertEqual(org_directory.chart(db,query),expected)
                    self.assertEqual(len(trace),2)
            with trace_statements() as trace:
                self.assertEqual(org_directory.search(db,"@roster"),expected)
            self.assertEqual(len(trace),2)
            with trace_statements() as trace:
                rows=org_directory.lookup(db,"Evidence auditor")
            self.assertEqual(len(trace),1)
            self.assertEqual(len(rows),6)

    def test_current_deep_directory_uses_same_ranked_roster(self):
        t=self.team
        managers=[t.submit(f"Hierarchy {i:02d}") for i in range(14)]
        names=[f"Auditor {i:02d}" for i in range(6)]
        auditors=[t.submit(name) for name in names]
        t.submit("☀")
        def chart(packet):
            refs={r["name"]:r["application"] for r in packet["applications"]}
            levels=[refs[f"Hierarchy {i:02d}"] for i in range(14)]
            return dict(placements=[place(key,manager=levels[i-1] if i else "founder",rank="manager",
                                         role="Hierarchy lead") for i,key in enumerate(levels)]+
                        [place(refs[name],manager=levels[-1],role="Evidence auditor") for name in names]+
                        [place(refs["☀"],role="🔧")])
        self.assertEqual(t.call(t.decision("directory-deep",policy=chart))["placed"],21)
        ids=[agent_arrival.call(person,"status",{},t.exchange)["member"] for person in auditors]
        manager=agent_arrival.call(managers[-1],"status",{},t.exchange)["member"]

        def read(*,expected_names=names):
            with t.db() as db:
                people=org_directory.lookup(db,"Evidence auditor")
                self.assertEqual([row["name"] for row in people],expected_names)
                expected=[dict(org_directory._person(org_store.member(db,key)),**org_directory.position(db,key))
                          for key,name in zip(ids,names) if name in expected_names]
                self.assertEqual(people,expected)
                with trace_statements() as trace:
                    self.assertEqual(org_directory.lookup(db,"Evidence auditor"),people)
                # Ranking already reads all current rows. No repeated path and
                # direct-report lookup per matched person in this read.
                with self.subTest(names=expected_names):
                    self.assertEqual(len(trace),1)
                self.assertEqual(cloud_voice._shared_search(db,org_store.member(db,"coordinator"),
                                      "Evidence auditor",t.now,None)["people"],people)
                self.assertEqual(org_directory.lookup(db,"volcano"),[])
                self.assertEqual(org_directory.lookup(db,"?"),[])
                self.assertEqual(org_directory.lookup(db,"Hierarchy 13")[0]["direct_reports"],
                                 org_directory.position(db,manager)["direct_reports"])
                return people

        original=read()
        self.assertTrue(all(len(row["management_chain"])==15 for row in original))

        backends=set()
        def pressure(*, archive_scan=False):
            # Match first-to-first and second-to-second physical connections.
            # A reused backend can already have collation/catalog pages cached
            # at one archive size but not another; that is not roster growth.
            with t.path.pool.connection() as pg:
                schema=pg.execute("SELECT current_schema()").fetchone()[0]
            pool=Pool(t.path.pool.fixture_dsn,schema=schema,shared=True)
            workspace=copy(t.path)
            workspace.pool=pool
            try:
                with org_store.database(workspace) as db:
                    backend=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                    self.assertNotIn(backend,backends)
                    backends.add(backend)
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    version=db.execute("SELECT revision FROM studio_workspace").fetchone()[0]
                    work=[]
                    # Actual native buffers, unchanged planner, two reads on
                    # the same fresh backend; no archive or result masking.
                    for _ in range(2):
                        with measure_reads() as reads:
                            self.assertEqual(org_directory.lookup(db,"Evidence auditor"),original)
                        self.assertEqual(len(reads.statements),1)
                        self.assertEqual(len(reads.plans),1)
                        plan=reads.plans[0]
                        self.assertEqual(plan["Actual Rows"],22)
                        def nodes(node):
                            yield node
                            for child in node.get("Plans",()):
                                yield from nodes(child)
                        scans=[node for node in nodes(plan)
                               if node.get("Relation Name")=="org_members"]
                        self.assertEqual(sum(n["Actual Rows"]*n["Actual Loops"] for n in scans),22)
                        removed=sum(n.get("Rows Removed by Filter",0)*n["Actual Loops"] for n in scans)
                        if archive_scan is not None:
                            self.assertEqual(removed,12000 if archive_scan else 0)
                        work.append(reads.blocks)
                    self.assertEqual(db.execute("SELECT revision FROM studio_workspace").fetchone()[0],version)
                    return work
            finally:
                pool.close()
        pressure()
        def archive(begin,end):
            with t.db() as db:
                # Former identities may share a role with live auditors, but
                # neither their names nor their lineage enter current lookup.
                db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                    VALUES(%s,%s,'engineering','staff',%s,'Evidence auditor','Global','','',0,1,2)""",
                    ((f"old-auditor-{i}",manager,f"Former auditor {i:05d}") for i in range(begin,end)))
        # Compare archived-roster reads at two sizes, not the tiny-table
        # plan against a different fixed-cost indexed path after archive.
        archive(0,1024)
        with t.db() as db:
            db.execute("ANALYZE org_members")
        baseline=pressure()
        archive(1024,12000)
        fresh=pressure()
        for work,small in zip(fresh,baseline):
            self.assertLessEqual(work,small+2)
        with t.db() as db:
            db.execute("ANALYZE org_members")
        analyzed=pressure()
        self.assertLessEqual(analyzed[1],baseline[1]+2)
        with t.db() as db:
            db.execute("DROP INDEX org_active_role")
        # PG can use the general child index for the active predicate without
        # the role index; that alternate path must still return exact current
        # data, not recreate an index as a side effect of a read.
        pressure(archive_scan=None)
        with t.db() as db:
            self.assertIsNone(db.execute("SELECT to_regclass('org_active_role')").fetchone()[0])
            child_ddl=db.execute("SELECT pg_get_indexdef('org_member_children'::regclass)").fetchone()[0]
            db.execute("DROP INDEX org_member_children")
        indexless=pressure(archive_scan=True)
        for indexed,unindexed in zip(analyzed,indexless):
            self.assertLess(indexed*4,unindexed)
        with t.db() as db:
            self.assertIsNone(db.execute("SELECT to_regclass('org_member_children')").fetchone()[0])
            # Restore the general index; retain the original role-index-loss
            # condition for the subsequent signed lifecycle checks.
            db.execute(child_ddl)
        self.assertEqual(read(),original)
        # A later current signed move must be reflected in the next read.
        founder=agent_peers.Client(t.agent,t.exchange)
        view=founder.placements()
        refs={row["name"]:row["application"] for row in view["packet"]["applications"]}
        changed=founder.place(view,dict(partial=True,placements=[place(refs[names[0]],role="Evidence auditor")]),
                              operation="directory-move")
        self.assertEqual(changed["changed"],1)
        moved=read()
        self.assertEqual(len(moved[0]["management_chain"]),1)
        self.assertNotEqual(moved,original)
        agent_arrival.call(auditors[-1],"leave",{},t.exchange)
        read(expected_names=names[:-1])
        # Keep the existing corrupt-lineage refusal. This deliberately invalid
        # synthetic relationship is rolled back; no real roster is modified.
        with t.db() as db:
            db.execute("SAVEPOINT invalid_path")
            try:
                db.execute("UPDATE org_members SET parent_id=%s WHERE id=%s",(ids[1],ids[0]))
                with self.assertRaisesRegex(ValueError,"reporting chain"):
                    org_directory.lookup(db,"Evidence auditor")
            finally:
                db.execute("ROLLBACK TO invalid_path")
                db.execute("RELEASE invalid_path")
        self.assertEqual(read(expected_names=names[:-1])[0],moved[0])
