"""Point host operations use the existing current actor lineage, never the unrelated roster."""
from contextlib import contextmanager
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from studio import org_peer_access as access, org_peer_hosts as hosts, org_peer_resources as resources, org_roster
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads
from tests.test_peer_hosts import Host


@contextmanager
def original_scope():
    """Only restore the broad scope selection of the original point paths."""
    current=resources._scope
    def full(db, now, actor, *, actor_only=False, targets=None):
        return current(db,now,actor,actor_only=False,targets=targets)
    with patch.object(resources,"_scope",side_effect=full):
        yield


class HostPointScope(TestCase):
    def test_signed_point_host_lifecycle_keeps_exact_grants_and_receipts(self):
        f=setup_fixture(self,Host())
        for count in (0,1000):
            with self.subTest(unrelated=count):
                if count:
                    with f.f.db(True) as db:
                        db.executemany(org_roster._INSERT,((f"host-other-{i:05d}","coordinator","studio","staff",
                            f"Other {i:05d}","Reviewer","Global","","",f.f.now) for i in range(count)))
                        db.execute("ANALYZE org_members,org_arrivals,org_reading")
                with f.f.db() as db:
                    for actor in (f.member,"coordinator"):
                        full=access.Scope(db,f.f.now,actor)
                        narrow=access.Scope.current_actors(db,f.f.now,actor)
                        self.assertEqual(full.seat(actor),narrow.seat(actor))
                        self.assertEqual(full.grant,narrow.seat(actor).grant)
                        self.assertGreaterEqual(len(full._members),count+2)
                        self.assertLessEqual(len(narrow._members),3)

                def compare(label, old, new=None, *, same=True):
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
                    print("HOST_POINT_SCOPE_PG",dict(unrelated=count,operation=label,
                        before=dict(queries=len(before.statements),blocks=before.blocks,traced_s=round(old_s,4)),
                        after=dict(queries=len(after.statements),blocks=after.blocks,traced_s=round(new_s,4))),flush=True)
                    if count:
                        self.assertLess(after.blocks,before.blocks)
                    return prior,actual

                _,offer=compare("offer",f.offer)
                with patch.object(resources,"_scope",wraps=resources._scope) as scopes:
                    host,=f.listed(f.manager)
                self.assertEqual(host["host"],offer["host"])
                self.assertTrue(scopes.call_args_list)
                self.assertFalse(scopes.call_args_list[0].kwargs.get("actor_only",False))
                old_op,new_op=f"scope-{count}-old",f"scope-{count}-current"
                first,second=compare("request",lambda:f.request(f.manager,host,operation=old_op),
                                     lambda:f.request(f.manager,host,operation=new_op),same=False)
                self.assertEqual((first["state"],second["state"]),("queued","queued"))
                self.assertNotEqual(first["id"],second["id"])
                _,result=compare("queued result",lambda:f.result(f.manager,host,operation=new_op))
                self.assertEqual(result,second)
                def key(job):
                    return dict(host=host["host"],id=job["id"])
                def principal():
                    with f.f.db() as db:
                        provider=db.execute("SELECT * FROM org_arrivals WHERE member=%s",(f.member,)).fetchone()
                        row,grant,method,args,op=hosts.principal(db,f.f.now,provider,**key(second))
                        return dict(member=row["member"],grant=grant,method=method,arguments=args,operation=op)
                _,proof=compare("principal",principal)
                self.assertEqual(proof,dict(member="coordinator",grant=f.manager.catalog()["grant"],method="review",
                                           arguments={"body":"Private candidate"},operation=new_op))
                checked=compare("check",lambda:f.call(f.reader,"host_check",**key(first)),
                                lambda:f.call(f.reader,"host_check",**key(second)))
                self.assertEqual(checked,({"current":True},{"current":True}))
                def finish(job):
                    return f.call(f.reader,"host_finish",**key(job),state="succeeded",response={"value":"Synthetic answer"})
                first_done,second_done=compare("finish",lambda:finish(first),lambda:finish(second),same=False)
                self.assertEqual(first_done,dict(id=first["id"],state="succeeded"))
                self.assertEqual(second_done,dict(id=second["id"],state="succeeded"))
                _,settled=compare("settled result",lambda:f.result(f.manager,host,operation=new_op))
                self.assertEqual(settled,dict(second_done,response={"value":"Synthetic answer"}))
                self.assertEqual(finish(second),second_done)
                self.assertEqual(f.request(f.manager,host,operation=new_op),settled)
                with f.f.db() as db:
                    for job in (first,second):
                        self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use WHERE resource='services' AND reference=%s",
                                                   (-job["id"],)).fetchone()[0],1)
                self.assertFalse(f.call(f.reader,"host_check",**key(second))["current"])
                self.assertFalse(f.call(f.reader,"host_pull",host=host["host"])["jobs"])
