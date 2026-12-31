"""Native archive candidate scope against unrelated current membership history."""
from unittest import TestCase
from studio import org_chat, org_empty_archives, org_groups, org_store
from tests import test_hosted_empty_archives
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import trace_statements, plan_blocks


class SelectedArchiveHistory(TestCase):
    def test_selected_archives_do_not_materialize_unrelated_owner_history(self):
        web=setup_fixture(self,test_hosted_empty_archives.ArchiveHTTP())
        web.seed(2)
        path=web.service.swarm.db_path
        now=int(test_hosted_empty_archives.web.time.time())
        with org_store.database(path) as db:
            expected=org_empty_archives.candidates(db,org_groups.groups(db,now))
            self.assertEqual(len(expected),2)
        with org_store.database(path,write=True) as db:
            room=org_chat.change(db,now,dict(action="create_group",title="Unrelated owner archive history",
                members=[web.engineering,web.marketing]))["group_id"]
            # Actual complete membership changes on one unrelated owner
            # channel. Every row is a real current revision, not a copied
            # historical marker or an invented identity.
            for n in range(1200):
                revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                org_chat.change(db,now,dict(action="remove_group" if n%2==0 else "add_group",
                    group_id=room,revision=revision,members=[web.marketing]))
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_changes WHERE room=%s AND actor='owner'",
                                        (room,)).fetchone()[0],1201)
        with org_store.database(path) as db:
            current=org_groups.groups(db,now)
            with trace_statements() as statements:
                actual=org_empty_archives.candidates(db,current)
            self.assertEqual(actual,expected)
            self.assertEqual(org_empty_archives.digest(actual),org_empty_archives.digest(expected))
            relevant=[q for q in statements if "org_chat_changes" in q and "actor='owner'" in q]
            self.assertEqual(len(relevant),1)
            query,=relevant
            original_query="SELECT room FROM org_chat_changes WHERE actor='owner'"
            selected_ids=sorted(r["group_id"] for r in expected)
            args=(selected_ids,) if "room=ANY" in query else ()
            # Warm and compare both actual statements under the same current
            # snapshot; measure physical plan work, not cold planning hints.
            def explain(sql,params):
                db.execute(sql,params).fetchall()
                return db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+sql,params).fetchone()[0][0]["Plan"]
            original=explain(original_query,())
            plan=explain(query,args)
            self.assertEqual(set(r[0] for r in db.execute(query,args)) & set(selected_ids),
                             set(r[0] for r in db.execute(original_query,())) & set(selected_ids))
            self.assertGreaterEqual(original["Actual Rows"],1201)
            print("ARCHIVE_HISTORY_ROWS",original["Actual Rows"],plan["Actual Rows"],
                  "BLOCKS",plan_blocks(original),plan_blocks(plan),flush=True)
            if plan["Actual Rows"]>len(expected):
                self.assertEqual(plan["Actual Rows"],original["Actual Rows"])
                self.fail("Unrelated owner history was materialized for selected archives.")
            self.assertLess(plan_blocks(plan),plan_blocks(original))
        # A newly owner-managed selected archive cannot use the old digest.
        selected=expected[0]
        with org_store.database(path,write=True) as db:
            group=org_groups.groups(db,now,[selected["group_id"]])[selected["group_id"]]
            revision=group["revision"]
            org_chat.change(db,now,dict(action="remove_group",group_id=group["id"],revision=revision,
                                        members=[web.marketing]))
            current=org_empty_archives.candidates(db,org_groups.groups(db,now))
            self.assertEqual([row["group_id"] for row in current],[expected[1]["group_id"]])
        web.login()
        endpoint=test_hosted_empty_archives.URL
        old=dict(archives=org_empty_archives.digest(expected),all=True)
        self.assertEqual(web.client.post(endpoint,json=old).status_code,409)
        payload=dict(archives=org_empty_archives.digest(current),selected=[current[0]["key"]])
        self.assertEqual(web.client.post(endpoint,json=payload).json()["count"],1)
