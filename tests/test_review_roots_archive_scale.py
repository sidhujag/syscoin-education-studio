"""Current manager review roots remain bounded by pending work, not settled archives."""
from unittest import TestCase
from unittest.mock import patch
import json

from studio import org_peer_methods as review, org_store as store, agent_wasm
from studio.pg_org import Database
from tests import test_peer_exact_branch as exact, test_peer_records as records
from tests.test_agent_peer_tools import echo
from tests.native_pg_metrics import advance_fixture_identity, index_exists, plan_blocks, trace_statements
from tests.native_pg_fixture import reopen_workspace

INDEX = "org_peer_pending_review_roots"


def nodes(plan):
    out=[]
    if plan.get("Relation Name")=="org_peer_entries":
        out.append(dict(node=plan.get("Node Type"),index=plan.get("Index Name"),
                        rows=plan.get("Actual Rows"),loops=plan.get("Actual Loops"),
                        rejected=plan.get("Rows Removed by Filter",0),
                        blocks=plan_blocks(plan)))
    for child in plan.get("Plans",[]):
        out.extend(nodes(child))
    return out


class ReviewRootsArchiveScale(TestCase):
    def test_current_manager_review_root_selection_over_settled_archive(self):
        t=exact.ExactBranch.fixture(self)
        p=t.p
        actors={name:getattr(t,name).sync()["actor"] for name in ("aster","ada","bob","cam","dan")}
        first=t.post(t.dan,dict(records.recipe(t.key),format="tool",artifact=echo()))
        another=t.post(t.bob,records.need())
        second=t.post(t.bob,dict(records.recipe(another),format="tool",artifact=echo()))
        old_root=t.post(t.bob,records.need())
        old_output=t.post(t.bob,records.recipe(old_root))
        withdrawal_grant=t.dan.sync()["grant"]
        original=Database.execute

        def inspect(label,path=None,*,first_visible=True,bounded=False):
            path=path or p.path
            values={}
            plans={}
            for who in ("cam","ada","aster","dan"):
                selected=[]
                def observe(db,query,params=None):
                    if isinstance(query,str) and "SELECT DISTINCT actor,target FROM org_peer_entries" in query:
                        plan=original(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                        selected.append(dict(blocks=plan_blocks(plan),nodes=nodes(plan)))
                    return original(db,query,params)
                with store.database(path) as db, patch.object(Database,"execute",observe), patch.object(
                        agent_wasm,"run",side_effect=AssertionError("Review must only inspect")):
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    values[who]=review.reviews(db,actors[who],p.now)
                self.assertEqual(len(selected),1)
                if bounded:
                    self.assertLessEqual(selected[0]["blocks"],32,(who,selected))
                plans[who]=selected
            self.assertEqual([r["id"] for r in values["cam"]],[review.key(first)] if first_visible else [])
            self.assertEqual([r["id"] for r in values["ada"]],[review.key(second)])
            self.assertEqual(values["aster"],[])
            self.assertEqual(values["dan"],[])
            with store.database(path) as db:
                sizes=dict(db.execute("""SELECT c.relname,pg_relation_size(c.oid)
                    FROM pg_class c WHERE c.relnamespace=to_regnamespace(current_schema())
                    AND c.relname=ANY(%s::text[])""",(["org_peer_goal","org_peer_references",INDEX],)))
                counts=tuple(db.execute("""SELECT count(*),count(*) FILTER
                    (WHERE kind='contribution' AND state IN ('pending','checked') AND audience='studio') FROM org_peer_entries""").fetchone())
            print("REVIEW_ROOTS",label,json.dumps(dict(plans=plans,sizes=sizes,counts=counts),sort_keys=True),flush=True)
            return values,{who:items[0]["blocks"] for who,items in plans.items()}

        with store.database(p.path) as db:
            self.assertTrue(index_exists(db,INDEX))
        expected,_=inspect("small",bounded=True)
        with p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            root=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(old_root,)).fetchone())
            output=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(old_output,)).fetchone())
            maximum=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            # Six thousand independent old branches, each with one settled
            # contribution. No retained candidate belongs to a pending review.
            # These clone real signed records' exact data shape, not live calls.
            columns=list(root)
            statement=f"INSERT INTO org_peer_entries({','.join(columns)}) VALUES({','.join('%s' for _ in columns)})"
            def archive():
                for i in range(6000):
                    key=maximum+2*i+1
                    r=dict(root,id=key,state="closed",changed=p.now-86400)
                    c=dict(output,id=key+1,target=key,state=("active","superseded","withdrawn")[i%3])
                    yield tuple(r[k] for k in columns)
                    yield tuple(c[k] for k in columns)
            db.executemany(statement,archive())
            advance_fixture_identity(db,"org_peer_entries")
            db.execute("ANALYZE org_peer_entries")
        indexed,blocks=inspect("large_fresh",bounded=True)
        self.assertEqual(indexed,expected)
        with p.db() as db:
            db.execute(f"DROP INDEX {INDEX}")
        old,old_blocks=inspect("large_without_index")
        self.assertEqual(old,expected)
        for who in blocks:
            self.assertGreater(old_blocks[who],4*blocks[who],(who,blocks,old_blocks))
        with store.database(p.path) as db:
            self.assertFalse(index_exists(db,INDEX))
        # A cold worker of the current native format repairs only its missing
        # read index; no logical coordination records or revision change.
        revision=p.path.revision()
        reopened=reopen_workspace(self,p.path)
        self.assertEqual(reopened.revision(),revision)
        self.assertEqual(reopened.record_namespace,p.path.record_namespace)
        with store.database(reopened) as db:
            self.assertTrue(index_exists(db,INDEX))
            oid=db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0]
        self.assertEqual(inspect("cold_repaired",reopened,bounded=True)[0],expected)
        with trace_statements() as trace:
            again=reopen_workspace(self,reopened)
        self.assertFalse(any("CREATE INDEX" in q and INDEX in q for q in trace))
        self.assertEqual(again.revision(),revision)
        self.assertEqual(again.record_namespace,p.path.record_namespace)
        with store.database(again) as db:
            self.assertEqual(db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0],oid)
        self.assertEqual(inspect("cold_repeated",again,bounded=True)[0],expected)

        # Real signed withdrawal removes only that current pending review.
        t.dan.withdraw(first,grant=withdrawal_grant,operation="withdraw-root-probe",reason="Rework")
        after,_=inspect("withdrawn",again,first_visible=False,bounded=True)
        self.assertEqual(after,dict(expected,cam=[]))
        with store.database(again) as db:
            self.assertEqual(db.execute("SELECT state FROM org_peer_entries WHERE id=%s",(first,)).fetchone()[0],"withdrawn")
            self.assertEqual(db.execute("""SELECT count(*) FROM org_peer_entries WHERE goal=
                (SELECT goal FROM org_peer_entries WHERE id=%s) AND kind='contribution'
                AND state IN ('pending','checked') AND audience='studio'""",(second,)).fetchone()[0],1)
