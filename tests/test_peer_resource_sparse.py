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
from tests.native_pg_metrics import measure_reads,index_exists


class SparseResourceHistory(TestCase):
    def fixture(self):
        f=self.f=test_peer_review.Review()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p=p=f.p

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
                supervisors,request,result_digest FROM org_peer_use WHERE id=%s""",(event,)).fetchone()
            start=db.execute("SELECT max(id) FROM org_peer_use").fetchone()[0]
            db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                ((*tuple(row),f"{prefix}-{i}") for i in range(count)))
            return start,start+count

    def read(self,*,client=None,before=0,seek=None):
        with measure_reads() as work:
            packet=self.resource(client or self.f.manager).overview(before=before)
        if seek is not None:
            stream=[q for q in work.statements if "SELECT id,actor,name,resource,purpose,summary,at,reference,binding,supervisors" in q and "ORDER BY id DESC" in q]
            self.assertEqual(len(stream),1)
            self.assertEqual("AND id = ANY" in stream[0],seek)
        if client is None:
            with store.database(self.p.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(packet,resources.overview(db,self.f.lead,self.p.now,before=before))
        return packet,work.blocks

    def exercise(self):
        self.fixture()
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
        legacy,legacy_work=self.read(seek=True)
        self.assertEqual(legacy,sparse)
        self.assertGreater(legacy_work,work*2)
        with store.database(p.path) as db:
            self.assertFalse(index_exists(db,"org_peer_use_current"))
            self.assertEqual(resources.inspect(db,p.now,None,moved)["id"],moved)
        with p.db() as db:
            db.execute("CREATE INDEX org_peer_use_current ON org_peer_use(actor,resource,binding,at,id)")
            db.execute("ANALYZE org_peer_use")
        self.assertLess(self.read(seek=True)[1],legacy_work//2)

        # Exactly one complete page qualifies; the seventeenth candidate
        # switches to the established descending receipt stream and retains its cursor.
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
            db.execute("DELETE FROM org_peer_use WHERE id>%s AND id<=%s",(start,last))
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

    def test_bounded_raw_pages_preserve_eligible_lookahead(self):
        self.fixture()
        event=self.search(self.f.member,"Current worker evidence.")
        start,last=self.copies(event,50,"bounded-raw")
        self.assertEqual(start,event)
        raw=list(range(last,event-1,-1))
        expected=raw[::2]
        original=resources._can_review
        checked=[]

        def screen(db,scope,row,**kw):
            checked.append(row["id"])
            return original(db,scope,row,**kw) and (row["id"]-last)%2==0

        with patch.object(resources,"_can_review",side_effect=screen), measure_reads() as work:
            first=self.resource(self.f.manager).overview()
        self.assertEqual(checked,raw[:33])
        stream=[q for q in work.statements if "SELECT id,actor,name,resource,purpose,summary,at,reference,binding,supervisors" in q and "ORDER BY id DESC" in q]
        self.assertEqual(len(stream),2)
        self.assertTrue(all("LIMIT %s" in query for query in stream))
        self.assertEqual([r["id"] for r in first["events"]],expected[:16])
        self.assertEqual(first["before"],expected[15])
        with patch.object(resources,"_can_review",side_effect=screen):
            tail=self.resource(self.f.manager).overview(before=first["before"])
        self.assertEqual([r["id"] for r in tail["events"]],expected[16:])
        self.assertEqual(tail["before"],0)
        with store.database(self.p.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            owner=resources.overview(db,None,self.p.now)
            self.assertEqual([r["id"] for r in owner["events"]],raw[:16])
            self.assertEqual(owner["before"],raw[15])

    def test_sparse_manager_history(self):
        self.exercise()
