"""Exact signed manager history with a quiet current branch and a large former branch."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_resources as resources, org_store as store
from studio.agent_peers import Client
from studio.agent_resources import Client as ResourceClient
from tests.independent_fixtures import current, place
from tests import test_peer_review


class SparseResourceHistory(TestCase):
    def fixture(self, postgres):
        f=self.f=test_peer_review.Review()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p=p=f.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)

    def add(self,name,sector,parent=None):
        client=Client(self.p.submit(name),self.p.exchange)
        preview=self.f.founder.placements()
        plan=current(preview["packet"])
        applicant=next(r for r in preview["packet"]["applications"] if r["name"]==name)
        plan[name]=(place(applicant["application"],plan[parent]["application"],sector,role="Build support") if parent else
                    place(applicant["application"],sector=sector,rank="manager",role="Review lead"))
        self.assertEqual(self.f.founder.place(preview,dict(placements=list(plan.values())),
            operation="place-"+name.lower().replace(" ","-"))["placed"],1)
        return client

    def resource(self,client):
        return ResourceClient(client.agent,self.p.exchange)

    def search(self,client,purpose):
        resource=self.resource(client)
        grant=resource.catalog()["resources"]["knowledge"]
        self.p.now+=1
        return resource.knowledge(grant=grant,purpose=purpose,query="Synthetic local references",ids=[])["use"]

    def copies(self,event,count,prefix):
        with self.p.db() as db:
            row=db.execute("""SELECT at,actor,name,resource,purpose,summary,reference,binding,
                supervisors,request,result_digest FROM org_peer_use WHERE id=?""",(event,)).fetchone()
            start=db.execute("SELECT max(id) FROM org_peer_use").fetchone()[0]
            db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ((*tuple(row),f"{prefix}-{i}") for i in range(count)))
            return start,start+count

    def read(self,*,client=None,before=0,seek=None):
        work,queries=[],[]
        database=store.database
        @contextmanager
        def counted(path,write=False):
            with database(path,write=write) as db:
                db.set_progress_handler(lambda:work.append(1) or 0,100)
                db.set_trace_callback(queries.append)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
                    db.set_trace_callback(None)
        with patch.object(store,"database",counted):
            packet=self.resource(client or self.f.manager).overview(before=before)
        if seek is not None:
            stream=[q for q in queries if "FROM org_peer_use NOT INDEXED" in q and "ORDER BY id DESC" in q]
            self.assertEqual(len(stream),1)
            self.assertEqual("AND id IN (SELECT value FROM json_each" in stream[0],seek)
        if client is None:
            with store.database(self.p.path) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertEqual(packet,resources.overview(db,self.f.lead,self.p.now,before=before))
        return packet,len(work)

    def exercise(self,postgres):
        self.fixture(postgres)
        p,f=self.p,self.f
        former=self.add("Former worker","engineering","Lead")
        active=self.search(f.member,"Current worker evidence.")
        moved=self.search(former,"Previous branch evidence.")
        preview=f.founder.placements()
        plan=current(preview["packet"])
        plan["Former worker"].update(sector="community",manager=plan["Other"]["application"])
        p.now+=1
        self.assertEqual(f.founder.place(preview,dict(placements=list(plan.values())),operation="former-transfer")["changed"],1)
        small,small_work=self.read(seek=True)
        self.assertEqual([v["id"] for v in small["events"]],[active])
        self.copies(moved,24000,"former-history")

        # A genuine new current receipt on the far side of the unrelated suffix.
        second=self.add("Second worker","engineering","Lead")
        latest=self.search(second,"New current worker evidence.")
        sparse,work=self.read(seek=True)
        self.assertEqual([v["id"] for v in sparse["events"]],[latest,active])
        self.assertEqual(sparse["before"],0)
        self.assertLessEqual(work,small_work+80)
        self.assertEqual([v["id"] for v in self.read(before=latest,seek=True)[0]["events"]],[active])
        self.assertEqual(self.read(before=active,seek=True)[0],dict(events=[],before=0))
        self.assertEqual(self.read(client=f.other,seek=False)[0],dict(events=[],before=0))
        for manager in (f.manager,f.other):
            with self.assertRaises(ValueError):
                self.resource(manager).inspect(moved)
        with self.assertRaises(ValueError):
            self.resource(f.member).overview()

        empty=self.add("Empty lead","developers")
        self.assertEqual(self.read(client=empty)[0],dict(events=[],before=0))
        self.add("Empty worker","developers","Empty lead")
        empty_page,empty_work=self.read(client=empty)
        self.assertEqual(empty_page,dict(events=[],before=0))
        self.assertLessEqual(empty_work,small_work+40)

        # Legacy snapshot: no optional index and no read-side schema update.
        with p.db() as db:
            db.execute("DROP INDEX org_peer_use_current")
        legacy,legacy_work=self.read(seek=False)
        self.assertEqual(legacy,sparse)
        self.assertGreater(legacy_work,work*2)
        with store.database(p.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_use_current'").fetchone())
            self.assertEqual(resources.inspect(db,p.now,None,moved)["id"],moved)
        with p.db() as db:
            resources._install(db)
            db.execute("ANALYZE")
        self.assertLess(self.read(seek=True)[1],legacy_work//2)

        # Exactly one complete page qualifies; the seventeenth candidate
        # switches to the established rowid stream and retains its cursor.
        start,_=self.copies(latest,14,"page-boundary")
        full,_=self.read(seek=True)
        self.assertEqual((len(full["events"]),full["before"]),(16,0))
        _,last=self.copies(latest,1,"page-overflow")
        overflow,_=self.read(seek=False)
        self.assertEqual(len(overflow["events"]),16)
        self.assertEqual(overflow["before"],overflow["events"][-1]["id"])
        tail,_=self.read(before=overflow["before"],seek=False)
        self.assertEqual([v["id"] for v in tail["events"]],[active])
        self.assertEqual(tail["before"],0)

        # Preserve exact supervisor binding after a current placement change,
        # even when the sparse branch candidates all still belong to reports.
        with p.db() as db:
            db.execute("DELETE FROM org_peer_use WHERE id>? AND id<=?",(start,last))
        preview=f.founder.placements()
        plan=current(preview["packet"])
        plan["Lead"]["role"]="Updated build lead"
        p.now+=1
        self.assertEqual(f.founder.place(preview,dict(placements=list(plan.values())),operation="lead-role")["changed"],1)
        self.assertEqual(self.read(seek=True)[0],dict(events=[],before=0))
        with self.assertRaises(ValueError):
            self.resource(f.manager).inspect(active)
        new_event=self.search(f.member,"New supervisor binding.")
        self.assertEqual([v["id"] for v in self.read(seek=True)[0]["events"]],[new_event])

        self.copies(new_event,24000,"current-history")
        dense,dense_work=self.read(seek=False)
        self.assertEqual(len(dense["events"]),16)
        page2,second_work=self.read(before=dense["before"],seek=False)
        self.assertEqual(len(page2["events"]),16)
        self.assertLess(page2["events"][0]["id"],dense["events"][-1]["id"])
        self.assertLessEqual(dense_work,small_work+80)
        self.assertLessEqual(second_work,small_work+80)
        with store.database(p.path) as db:
            self.assertEqual(resources.inspect(db,p.now,None,active)["id"],active)
            self.assertEqual(resources.overview(db,None,p.now,before=moved+1)["events"][0]["id"],moved)

    def test_sparse_manager_history(self):
        self.exercise(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires isolated loopback Postgres.")
    def test_sparse_manager_history_postgres(self):
        self.exercise(postgres=True)
