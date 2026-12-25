"""Current directory results reuse exactly the roster already ranked."""
import os
from unittest import TestCase, skipUnless

from studio import agent_arrival, agent_peers, cloud_voice, org_directory, org_store
from tests import test_peer_placement
from tests.independent_fixtures import place


class DirectorySnapshot:
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        t.setUp()
        self.addCleanup(t.doCleanups)
        if self.postgres:
            t._large_chart_backend()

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
                trace=[]
                db.set_trace_callback(trace.append)
                try:
                    self.assertEqual(org_directory.lookup(db,"Evidence auditor"),people)
                finally:
                    db.set_trace_callback(None)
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

        def pressure():
            with org_store.database(t.path) as db:
                db.execute("PRAGMA query_only=ON")
                version=db.execute("PRAGMA schema_version").fetchone()[0]
                work=[]
                # ANALYZE can load retained planner statistics on the first
                # statement of a fresh connection. Measure both cold and
                # repeated lookup, without changing the reader or its schema.
                for _ in range(2):
                    trace,ticks=[],[]
                    db.set_trace_callback(trace.append)
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try:
                        self.assertEqual(org_directory.lookup(db,"Evidence auditor"),original)
                    finally:
                        db.set_trace_callback(None)
                        db.set_progress_handler(None,0)
                    self.assertEqual(len(trace),1)
                    work.append(len(ticks))
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)
                return work
        baseline=pressure()
        with t.db() as db:
            # Former identities may share a role with live auditors, but
            # neither their names nor their lineage enter the current lookup.
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(?,?,'engineering','staff',?,'Evidence auditor','Global','','',0,1,2)""",
                ((f"old-auditor-{i}",manager,f"Former auditor {i:05d}") for i in range(12000)))
        fresh=pressure()
        for work,small in zip(fresh,baseline):
            self.assertLessEqual(work,small+2)
        with t.db() as db:
            db.execute("ANALYZE")
        analyzed=pressure()
        self.assertLessEqual(analyzed[1],baseline[1]+2)
        with t.db() as db:
            db.execute("DROP INDEX org_active_role")
        indexless=pressure()
        for indexed,unindexed in zip(analyzed,indexless):
            self.assertLess(indexed*4,unindexed)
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
                db.execute("UPDATE org_members SET parent_id=? WHERE id=?",(ids[1],ids[0]))
                with self.assertRaisesRegex(ValueError,"reporting chain"):
                    org_directory.lookup(db,"Evidence auditor")
            finally:
                db.execute("ROLLBACK TO invalid_path")
                db.execute("RELEASE invalid_path")
        self.assertEqual(read(expected_names=names[:-1])[0],moved[0])


class SQLiteDirectorySnapshot(DirectorySnapshot,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresDirectorySnapshot(DirectorySnapshot,TestCase):
    postgres=True
