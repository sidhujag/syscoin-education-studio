"""Direct signed services use the same current actor lineage as dispatch."""
from contextlib import contextmanager
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from studio import org_peer_access as access, org_peer_resources as resources, org_roster
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads
from tests.test_peer_services import SignedServices


@contextmanager
def original_scope():
    current=resources._scope
    def full(db,now,actor,*,actor_only=False,targets=None):
        return current(db,now,actor,actor_only=False,targets=targets)
    with patch.object(resources,"_scope",side_effect=full):
        yield


class ServicePointScope(TestCase):
    def test_sparse_signed_service_menu_preview_request_result(self):
        self._check(0)

    def test_dense_signed_service_menu_preview_request_result(self):
        self._check(1000)

    def _check(self,count):
        f=setup_fixture(self,SignedServices())
        f.prepare()
        w=f.w
        if count:
            with w.db(write=True) as db:
                db.executemany(org_roster._INSERT,((f"service-other-{i:05d}","coordinator","studio","staff",
                    f"Other service reader {i:05d}","Reviewer","Global","","",w.now) for i in range(count)))
                db.execute("ANALYZE org_members,org_arrivals,org_reading")
        with w.db() as db:
            wide=access.Scope(db,w.now,f.actor)
            narrow=access.Scope.current_actors(db,w.now,f.actor)
            self.assertEqual(wide.seat(f.actor),narrow.seat(f.actor))
            self.assertEqual(wide.grant,narrow.seat(f.actor).grant)
            self.assertEqual(resources._token(db,wide,"services"),resources._token(db,narrow,"services"))
            supervisors=resources._managers(db,wide)
            self.assertEqual(supervisors,resources._managers(db,narrow))
            self.assertTrue(supervisors)
            self.assertGreaterEqual(len(wide._members),count+2)
            self.assertLessEqual(len(narrow._members),3)

        def compare(label,old,new=None,*,same=True):
            start=perf_counter()
            with original_scope(),measure_reads() as before:
                prior=old()
            old_s=perf_counter()-start
            start=perf_counter()
            with patch.object(access,"_full_roster",wraps=access._full_roster) as wide,measure_reads() as after:
                actual=(new or old)()
            new_s=perf_counter()-start
            wide.assert_not_called()
            if same:
                self.assertEqual(prior,actual)
            print("SERVICE_POINT_SCOPE_PG",dict(unrelated=count,operation=label,
                before=dict(queries=len(before.statements),blocks=before.blocks,traced_s=round(old_s,4)),
                after=dict(queries=len(after.statements),blocks=after.blocks,traced_s=round(new_s,4))),flush=True)
            if count:
                self.assertLess(after.blocks,before.blocks)
            return prior,actual

        _,menu=compare("menu",f.menu)
        self.assertEqual(menu["services"][0]["grant_id"],f.approved["id"])
        preview={k:v for k,v in f.request.items() if k not in ("operation","digest")}
        preview["action"]="preview"
        _,plan=compare("preview",lambda:f.call(preview))
        self.assertEqual(plan["digest"],f.request["digest"])
        old_request=dict(f.request,operation="old-service")
        # Both enqueue paths use their own real signed operation and budget.
        # Settle the first before reserving the second; no external provider.
        def enqueue_old():
            result=f.call(old_request)
            return result
        with original_scope(),measure_reads() as old_work:
            first=enqueue_old()
        self.assertEqual(first["state"],"queued")
        self.assertTrue(f.tick())
        self.assertEqual(f.usage(),(25,0,1))
        with patch.object(access,"_full_roster",wraps=access._full_roster) as wide,measure_reads() as new_work:
            second=f.call(f.request)
        wide.assert_not_called()
        self.assertNotEqual(first["id"],second["id"])
        self.assertEqual({k:v for k,v in first.items() if k!="id"},{k:v for k,v in second.items() if k!="id"})
        print("SERVICE_POINT_SCOPE_PG",dict(unrelated=count,operation="request",
            before=dict(queries=len(old_work.statements),blocks=old_work.blocks),
            after=dict(queries=len(new_work.statements),blocks=new_work.blocks)),flush=True)
        if count:
            self.assertLess(new_work.blocks,old_work.blocks)
        _,queued=compare("queued result",lambda:f.call(f.lookup))
        self.assertEqual(queued,second)
        self.assertTrue(f.tick())
        _,settled=compare("settled result",lambda:f.call(f.lookup))
        self.assertEqual(settled["response"],{"state":"worker-only"})
        self.assertEqual(settled["id"],second["id"])
        _,replay=compare("cold request replay",lambda:f.call(f.request))
        self.assertEqual(replay,settled)
        self.assertEqual(f.transport.call_count,2)
        self.assertEqual(f.usage(),(50,0,2))
        with w.db() as db:
            import json
            for job in (first,second):
                row,=db.execute("SELECT supervisors,binding FROM org_peer_use WHERE resource='services' AND reference=%s",
                               (job["id"],))
                self.assertEqual(json.loads(row["supervisors"]),supervisors)
                self.assertEqual(row["binding"],menu["grant"])
        self.assertFalse(f.menu(1)["services"])
        f.denied(f.lookup,index=1)
        f.share(False)
        f.denied(f.lookup)
        self.assertEqual(f.transport.call_count,2)
