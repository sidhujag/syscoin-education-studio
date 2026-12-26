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
from tests.native_pg_metrics import measure_reads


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

    def ordered_queries(self,work):
        stream=[q for q in work.statements if 'WITH chosen AS MATERIALIZED' in q and 'studio_peer_use_supervisor_index' in q]
        for query in stream:
            self.assertIn('WHERE manager=%s AND seat_key=%s AND actor=d.member',query)
            self.assertIn('ORDER BY event_id DESC LIMIT %s',query)
            self.assertIn('ORDER BY x.event_id DESC LIMIT %s',query)
            self.assertIn('dense AS MATERIALIZED',query)
            self.assertIn('HAVING count(*)>1 AND max(event_id)=min(event_id)+(count(*)-1)',query)
            self.assertIn('canonical AS MATERIALIZED',query)
            self.assertIn('WHERE id BETWEEN d.lo AND d.hi ORDER BY id OFFSET 0',query)
            self.assertIn('WHERE id=ANY(ARRAY(SELECT event_id FROM chosen',query)
            self.assertIn('WHERE NOT EXISTS(SELECT 1 FROM dense) ORDER BY event_id',query)
            self.assertIn('JOIN chosen ON chosen.event_id=u.id',query)
        return stream

    def read(self,*,client=None,before=0,check_query=False):
        with measure_reads() as work:
            packet=self.resource(client or self.f.manager).overview(before=before)
        if check_query:
            self.assertEqual(len(self.ordered_queries(work)),1)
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
        small,small_work=self.read(check_query=True)
        self.assertEqual([v["id"] for v in small["events"]],[active])
        self.copies(moved,24000,"former-history")

        # A genuine new current receipt on the far side of the unrelated suffix.
        second=self.add("Second worker","engineering","Lead")
        latest=self.search(second,"New current worker evidence.")
        sparse,work=self.read(check_query=True)
        self.assertEqual([v["id"] for v in sparse["events"]],[latest,active])
        self.assertEqual(sparse["before"],0)
        self.assertLessEqual(work,small_work+80)
        self.assertEqual([v["id"] for v in self.read(before=latest,check_query=True)[0]["events"]],[active])
        self.assertEqual(self.read(before=active,check_query=True)[0],dict(events=[],before=0))
        self.assertEqual(self.read(client=f.other,check_query=True)[0],dict(events=[],before=0))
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

        # Explicitly lose both optional native paths. A read must preserve
        # exact current scope and never repair schema; valid alternate plans
        # need not degrade by an invented fixed ratio.
        expected_indexes={
            'org_peer_use_current':('org_peer_use','(actor, resource, binding, at, id)',True,True,True),
            'studio_peer_use_supervisor_order':('studio_peer_use_supervisor_index','(manager, seat_key, actor, event_id DESC)',True,True,True),
        }
        names=list(expected_indexes)
        def definitions(db):
            return {name:(table,definition.split(' USING btree ',1)[1],valid,ready,unpartial)
                for name,table,definition,valid,ready,unpartial in db.execute("""SELECT p.indexname,p.tablename,p.indexdef,
                    i.indisvalid,i.indisready,i.indpred IS NULL FROM pg_indexes p
                    JOIN pg_class c ON c.relname=p.indexname AND c.relnamespace=to_regnamespace(quote_ident(p.schemaname))
                    JOIN pg_index i ON i.indexrelid=c.oid
                    WHERE p.schemaname=current_schema() AND p.indexname=ANY(%s::text[])""",(names,))}
        with store.database(p.path) as db:
            self.assertEqual(definitions(db),expected_indexes)
        with self.assertRaises(InterruptedError):
            with p.db() as db:
                db.execute('DROP INDEX org_peer_use_current, studio_peer_use_supervisor_order')
                self.assertFalse(definitions(db))
                raise InterruptedError('Roll back index loss')
        with store.database(p.path) as db:
            self.assertEqual(definitions(db),expected_indexes)
        with p.db() as db:
            db.execute('DROP INDEX org_peer_use_current, studio_peer_use_supervisor_order')
        indexless,_=self.read(check_query=True)
        self.assertEqual(indexless,sparse)
        with store.database(p.path) as db:
            self.assertFalse(definitions(db))
            self.assertEqual(resources.inspect(db,p.now,None,moved)['id'],moved)
        with p.db() as db:
            db.execute('CREATE INDEX org_peer_use_current ON org_peer_use(actor,resource,binding,at,id)')
            db.execute('CREATE INDEX studio_peer_use_supervisor_order ON studio_peer_use_supervisor_index(manager,seat_key,actor,event_id DESC)')
            db.execute('ANALYZE org_peer_use, studio_peer_use_supervisor_index')
        restored,restored_work=self.read(check_query=True)
        self.assertEqual(restored,sparse)
        self.assertLessEqual(restored_work,small_work+80)
        with store.database(p.path) as db:
            self.assertEqual(definitions(db),expected_indexes)

        # Exactly one complete page qualifies; the seventeenth eligible
        # candidate establishes a continuation.
        start,_=self.copies(latest,14,"page-boundary")
        full,_=self.read(check_query=True)
        self.assertEqual((len(full["events"]),full["before"]),(16,0))
        _,last=self.copies(latest,1,"page-overflow")
        overflow,_=self.read(check_query=True)
        self.assertEqual(len(overflow["events"]),16)
        self.assertEqual(overflow["before"],overflow["events"][-1]["id"])
        tail,_=self.read(before=overflow["before"],check_query=True)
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
        self.assertEqual(self.read(check_query=True)[0],dict(events=[],before=0))
        with self.assertRaises(ValueError):
            self.resource(f.manager).inspect(active)
        new_event=self.search(f.member,"New supervisor binding.")
        self.assertEqual([v["id"] for v in self.read(check_query=True)[0]["events"]],[new_event])

        self.copies(new_event,24000,"current-history")
        dense,dense_work=self.read(check_query=True)
        self.assertEqual(len(dense["events"]),16)
        page2,second_work=self.read(before=dense["before"],check_query=True)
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
        self.assertEqual(len(self.ordered_queries(work)),2)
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

    def test_dense_multi_actor_history_merges_exact_newest_pages(self):
        self.fixture()
        second=self.add('Second worker','engineering','Lead')
        first_actor=self.f.member.sync()['actor']
        second_actor=second.sync()['actor']
        first=self.search(self.f.member,'First current worker evidence.')
        other=self.search(second,'Second current worker evidence.')
        self.copies(first,20,'small-first')
        _,small_end=self.copies(other,20,'small-second')
        small,small_work=self.read(check_query=True)
        self.assertEqual([r['id'] for r in small['events']],list(range(small_end,small_end-16,-1)))
        self.copies(first,12000,'dense-first')
        self.copies(other,12000,'dense-second')
        self.copies(first,8,'latest-first')
        _,last=self.copies(other,8,'latest-second')
        dense,dense_work=self.read(check_query=True)
        self.assertEqual([r['id'] for r in dense['events']],list(range(last,last-16,-1)))
        self.assertEqual([r['actor'] for r in dense['events']],[second_actor]*8+[first_actor]*8)
        self.assertEqual(dense['before'],last-15)
        self.assertLessEqual(dense_work,small_work+40)
        tail,tail_work=self.read(before=dense['before'],check_query=True)
        self.assertEqual([r['id'] for r in tail['events']],list(range(last-16,last-32,-1)))
        self.assertEqual([r['actor'] for r in tail['events']],[second_actor]*16)
        self.assertLessEqual(tail_work,small_work+40)

    def test_native_supervisor_index_preserves_canonical_receipt_custody(self):
        import json
        from tests.native_pg_fixture import reopen_workspace
        self.fixture()
        second=self.add('Second worker','engineering','Lead')
        second_actor=second.sync()['actor']
        event=self.search(self.f.member,'Current worker evidence.')
        def indexed(db,key):
            return [tuple(r) for r in db.execute('SELECT manager,seat_key,actor FROM studio_peer_use_supervisor_index WHERE event_id=%s ORDER BY manager',(key,))]
        with store.database(self.p.path) as db:
            row=db.execute('SELECT actor,supervisors FROM org_peer_use WHERE id=%s',(event,)).fetchone()
            actor=row['actor'];supervisors=json.loads(row['supervisors']);manager=self.f.lead
            key=supervisors[manager]
            expected=sorted((m,k,actor) for m,k in supervisors.items() if isinstance(k,str))
            self.assertEqual(indexed(db,event),expected)
        revision=self.p.path.revision()
        with self.p.db() as db:
            resources.install(db) # explicit idempotent installer, no row writes
            self.assertEqual(indexed(db,event),expected)
            fields='at,actor,name,resource,purpose,summary,reference,binding,supervisors,request,result_digest,operation'
            self.assertEqual(db.execute(f'INSERT INTO org_peer_use({fields}) SELECT {fields} FROM org_peer_use WHERE id=%s ON CONFLICT(actor,resource,operation) DO NOTHING',(event,)).rowcount,0)
            self.assertEqual(indexed(db,event),expected)
        self.assertEqual(self.p.path.revision(),revision)
        # Conflict attempts consume an identity sequence value even without
        # a row. Use the actual returned IDs rather than assume contiguity
        # across an unrelated failed insertion.
        with self.p.db() as db:
            row=db.execute("""SELECT at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest FROM org_peer_use WHERE id=%s""",(event,)).fetchone()
            copies=[db.execute("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (*tuple(row),f'supervisor-index-proof-{i}')).fetchone()[0] for i in range(20)]
        last=copies[-1]
        self.assertEqual(self.p.path.revision(),revision+1)
        rev=self.p.path.revision()
        with self.assertRaises(InterruptedError):
            with self.p.db() as db:
                db.execute('UPDATE org_peer_use SET supervisors=%s WHERE id=%s',(json.dumps({manager:7,'null':None}),last))
                self.assertEqual(indexed(db,last),[])
                raise InterruptedError('Before commit')
        self.assertEqual(self.p.path.revision(),rev)
        with store.database(self.p.path) as db:
            self.assertEqual(indexed(db,last),expected)
        bad=copies[-17:] # an entire raw page of stale derived candidates
        alias=copies[-18]
        with self.p.db() as db:
            db.execute("UPDATE org_peer_use SET supervisors='{}' WHERE id=ANY(%s::bigint[])",(bad,))
            self.assertTrue(all(not indexed(db,i) for i in bad))
            db.executemany('INSERT INTO studio_peer_use_supervisor_index(event_id,manager,seat_key,actor) VALUES(%s,%s,%s,%s)',((i,manager,key,actor) for i in bad))
            db.execute('UPDATE studio_peer_use_supervisor_index SET actor=%s WHERE event_id=%s AND manager=%s',(second_actor,alias,manager))
        packet=self.resource(self.f.manager).overview()
        self.assertEqual([r['id'] for r in packet['events']],[*reversed(copies[:2]),event])
        self.assertEqual(packet['before'],0)
        with store.database(self.p.path) as db:
            self.assertEqual(packet,resources.overview(db,manager,self.p.now))
            self.assertEqual([r['id'] for r in resources.overview(db,None,self.p.now)['events']],list(reversed(copies[-16:])))
        with self.p.db() as db:
            db.execute('DELETE FROM org_peer_use WHERE id=ANY(%s::bigint[])',([alias,*bad],))
            self.assertTrue(all(not indexed(db,i) for i in [alias,*bad]))
        rev=self.p.path.revision()
        cold=reopen_workspace(self,self.p.path)
        self.assertEqual(cold.revision(),rev)
        with store.database(cold) as db:
            self.assertEqual(indexed(db,event),expected)
            self.assertEqual(resources.overview(db,manager,self.p.now),packet)

    def test_ordered_supervisor_index_ignores_same_actor_old_seat_archive(self):
        self.fixture()
        second=self.add('Second worker','engineering','Lead')
        old_first=self.search(self.f.member,'Old first supervisor receipt.')
        old_second=self.search(second,'Old second supervisor receipt.')
        preview=self.f.founder.placements()
        plan=current(preview['packet'])
        plan['Lead']['role']='Updated build lead'
        self.p.now+=1
        self.assertEqual(self.f.founder.place(preview,dict(placements=list(plan.values())),operation='lead-role-stale-archive')['changed'],1)
        self.assertFalse(self.read()[0]['events'])
        first=self.search(self.f.member,'Current first supervisor receipt.')
        other=self.search(second,'Current second supervisor receipt.')
        small,small_work=self.read()
        self.assertEqual([r['id'] for r in small['events']],[other,first])
        self.copies(old_first,24000,'old-first-seat')
        _,last=self.copies(old_second,24000,'old-second-seat')
        with self.p.db() as db:
            db.execute('ANALYZE org_peer_use, studio_peer_use_supervisor_index')
        same,large_work=self.read()
        self.assertEqual(same,small)
        self.assertLessEqual(large_work,small_work+40)
        for event in (old_first,old_second):
            with self.assertRaises(ValueError):self.resource(self.f.manager).inspect(event)
        with store.database(self.p.path) as db:
            self.assertEqual(resources.overview(db,None,self.p.now)['events'][0]['id'],last)
        self.copies(first,12000,'current-first-seat')
        self.copies(other,12000,'current-second-seat')
        self.copies(first,8,'latest-first-seat')
        _,newest=self.copies(other,8,'latest-second-seat')
        with self.p.db() as db:
            db.execute('ANALYZE org_peer_use, studio_peer_use_supervisor_index')
        dense,dense_work=self.read()
        self.assertEqual([r['id'] for r in dense['events']],list(range(newest,newest-16,-1)))
        self.assertEqual(dense['before'],newest-15)
        tail,tail_work=self.read(before=dense['before'])
        self.assertEqual([r['id'] for r in tail['events']],list(range(newest-16,newest-32,-1)))
        self.assertLessEqual(dense_work,small_work+80)
        self.assertLessEqual(tail_work,small_work+80)

    def test_sparse_manager_history(self):
        self.exercise()
