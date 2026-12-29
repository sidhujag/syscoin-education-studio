"""Signed current resource grants stay bounded by authority, not retired approvals."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_grants, org_store as store
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity, index_exists, plan_blocks, trace_statements
from tests.native_pg_fixture import reopen_workspace
from tests import test_peer_services as fixture

INDEX="org_grant_current_target"


def nodes(plan):
    out=[]
    if plan.get("Relation Name") in ("org_grants","org_grant_members"):
        out.append(dict(relation=plan.get("Relation Name"),node=plan.get("Node Type"),
                        index=plan.get("Index Name"),rows=plan.get("Actual Rows"),
                        loops=plan.get("Actual Loops"),rejected=plan.get("Rows Removed by Filter",0),
                        blocks=plan_blocks(plan)))
    for child in plan.get("Plans",[]):
        out.extend(nodes(child))
    return out


class ResourceGrantArchiveScale(TestCase):
    def test_signed_service_inventory_with_retired_permissions(self):
        f=setup_fixture(self,fixture.SignedServices())
        f.share()
        approval=f.approve()
        actor,other=f.actor,f.w.members[1]
        now=f.w.now
        original=Database.execute

        def inspect(label, *, bounded=False):
            values,report={},{}
            for index in (0,1):
                plans=[]
                def observe(db,query,params=None):
                    if isinstance(query,str) and "SELECT g.* FROM org_grant_members m JOIN org_grants g ON m.grant_id=g.id" in query:
                        plan=original(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                        plans.append(dict(blocks=plan_blocks(plan),nodes=nodes(plan)))
                    return original(db,query,params)
                with patch.object(Database,"execute",observe):
                    values[index]=f.menu(index)
                self.assertTrue(plans)
                if bounded:
                    self.assertLessEqual(max(p["blocks"] for p in plans),32,(index,plans))
                report[index]=plans
            with f.w.db() as db:
                size=dict(db.execute("""SELECT c.relname,pg_relation_size(c.oid)
                    FROM pg_class c WHERE c.relnamespace=to_regnamespace(current_schema())
                    AND c.relname=ANY(%s::text[])""",(["org_grants_pkey","org_grant_members_pkey",INDEX],)))
                entries=tuple(db.execute("""SELECT count(*),count(*) FILTER (WHERE status='active'),
                    count(*) FILTER (WHERE status='active' AND created_at<=%s AND expires_at>%s)
                    FROM org_grants""",(now,now)).fetchone())
            print("RESOURCE_GRANT_ARCHIVE",label,json.dumps(dict(plans=report,sizes=size,counts=entries),sort_keys=True),flush=True)
            return values,{i:sum(p["blocks"] for p in plans) for i,plans in report.items()}

        with f.w.db() as db:
            self.assertTrue(index_exists(db,INDEX))
        expected,_=inspect("small",bounded=True)
        self.assertEqual([r["grant_id"] for r in expected[0]["services"]],[approval["id"]])
        self.assertEqual(expected[1]["services"],[])

        with f.w.db(write=True) as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            grant=dict(db.execute("SELECT * FROM org_grants WHERE id=%s",(approval["id"],)).fetchone())
            keys=list(grant)
            paths={member:org_grants._path(db,member) for member in (actor,other)}
            binding=db.execute("SELECT deployment,seat FROM org_peer_service_grants WHERE grant_id=%s",
                               (approval["id"],)).fetchone()
            head=db.execute("SELECT max(id) FROM org_grants").fetchone()[0]
            # Mixed archive: 2k former approvals for this actor, 10k for a
            # different actor. Include revoked, paused-expired, and
            # status-active-but-expired rows, retaining actual target and path.
            def grants():
                for i in range(12000):
                    member=actor if i%6==0 else other
                    state=("active","revoked","paused")[(i//6)%3]
                    row=dict(grant,id=head+i+1,actor=member,revision=2,status=state,
                             created_at=now-7200-(i//3),expires_at=now-3600)
                    yield tuple(row[k] for k in keys)
            db.executemany("INSERT INTO org_grants("+",".join(keys)+") VALUES("+",".join("%s" for _ in keys)+")",grants())
            db.executemany("INSERT INTO org_grant_members(grant_id,member,path) VALUES(%s,%s,%s)",
                ((head+i+1,actor if i%6==0 else other,paths[actor if i%6==0 else other]) for i in range(12000)))
            db.executemany("INSERT INTO org_managed_grants(grant_id) VALUES(%s)",((head+i+1,) for i in range(12000)))
            # Existing actor's actual old service-binding shape. No current
            # permission for the other actor is manufactured by these rows.
            db.executemany("INSERT INTO org_peer_service_grants(grant_id,deployment,seat) VALUES(%s,%s,%s)",
                ((head+i+1,binding["deployment"],binding["seat"]) for i in range(0,12000,6)))
            advance_fixture_identity(db,"org_grants")
            db.execute("ANALYZE org_grants,org_grant_members")
        indexed,blocks=inspect("large_fresh",bounded=True)
        self.assertEqual(indexed,expected)
        with f.w.db(write=True) as db:
            db.execute(f"DROP INDEX {INDEX}")
        old,old_blocks=inspect("large_without_index")
        self.assertEqual(old,expected)
        for index in blocks:
            self.assertGreater(old_blocks[index],4*blocks[index],(index,blocks,old_blocks))
        with f.w.db() as db:
            self.assertFalse(index_exists(db,INDEX))

        # A cold current-format native workspace restores only the missing
        # index. The actual signed receiver uses the reopened database pool.
        def reopen():
            prior=f.w.workspace
            revision=prior.revision()
            fresh=reopen_workspace(self,prior)
            self.assertEqual(fresh.revision(),revision)
            self.assertEqual(fresh.record_namespace,prior.record_namespace)
            f.w.workspace=f.w.service.swarm.db_path=fresh
            f.w.service.pool=fresh.pool
            prior.pool.close()
            return fresh
        reopen()
        with f.w.db() as db:
            self.assertTrue(index_exists(db,INDEX))
            oid=db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0]
        self.assertEqual(inspect("cold_repaired",bounded=True)[0],expected)
        with trace_statements() as statements:
            reopen()
        self.assertFalse(any("CREATE INDEX" in q and INDEX in q for q in statements))
        with f.w.db() as db:
            self.assertEqual(db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0],oid)
        self.assertEqual(inspect("cold_repeated",bounded=True)[0],expected)

        # Actual owner revocation with indexed lookup: neither current actor
        # can fall back to retained expired/revoked permissions.
        f.revoke()
        denied,_=inspect("revoked_with_index",bounded=True)
        self.assertEqual(denied[0]["services"],[])
        self.assertEqual(denied[1]["services"],[])
        with f.w.db() as db:
            self.assertTrue(index_exists(db,INDEX))
            self.assertEqual(db.execute("SELECT status FROM org_grants WHERE id=%s",(approval["id"],)).fetchone()[0],"revoked")
        f.transport.assert_not_called()
