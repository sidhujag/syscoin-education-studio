"""Keep overview and DM reads independent of unrelated chat history."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_briefing, cloud_view, org_chat, org_store as store
from tests.native_pg_fixture import native_workspace, reopen_workspace
from tests.native_signed_checks import measured, schema


class ViewIndexes(TestCase):
    now = 1800000000
    indexes = ("org_activity_member", "org_activity_feed", "org_chat_returned", "org_chat_question")

    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=self.now))
        with store.database(self.path, write=True) as db:
            self.shared = store.event(db, self.now-1, "engineering", "progress", "Started")
            # A progress report may instead be a private answer.
            private = store.event(db, self.now, "engineering", "progress", "Private")
            db.execute("INSERT INTO org_chat_log VALUES(%s, 'dm:engineering', 1)", (private,))
            ask = store.event(db, self.now, "owner", "message", "", "Update?", peer="engineering")
            reply = store.event(db, self.now, "engineering", "owner", "", "Sent.")
            db.execute("INSERT INTO org_chat_answers VALUES(%s,%s)", (reply, ask))
            self.before = store.event(db, self.now, "engineering", "returned", "", "Try later.", reply_to=reply)
            org_chat.seen(db, dict(thread="dm:engineering", through=reply))

    def read(self):
        with store.database(self.path) as db:
            swarm = SimpleNamespace(db_path=SimpleNamespace(record_namespace=self.path.record_namespace,
                org_database=lambda write=False: nullcontext(db)))
            steps=[]
            with measured(db,work=steps):
                data = cloud_view.snapshot(swarm, self.now, owner=True)
                page = cloud_briefing.conversation(swarm, "dm:engineering", self.before)
        self.assertEqual([r["id"] for r in data["activity"]], [self.shared])
        member = next(m for m in data["members"] if m["id"] == "engineering")
        self.assertEqual(member["last_at"], self.now-1)
        self.assertIn("Try later.", page["items"][-1]["body"])
        return (data, page), sum(steps)

    def test_owner_history_resolves_only_retired_authors_on_this_page(self):
        with store.database(self.path, write=True) as db:
            name = store.member(db, "engineering")["name"]
            db.execute("""UPDATE org_members SET active=0,retired_at=%s
                WHERE id IN ('engineering','marketing')""", (self.now,))
        swarm = SimpleNamespace(db_path=SimpleNamespace(org_database=self.path.org_database))
        page = cloud_briefing.conversation(swarm, "dm:engineering", self.before)
        self.assertEqual(page["names"], {"engineering":name})
        prior = cloud_briefing.conversation(swarm, "dm:engineering", page["items"][-1]["id"])
        self.assertTrue(any(row.get("inferred") for row in prior["items"]))
        self.assertNotIn("names", prior)
        empty = cloud_briefing.conversation(swarm, "dm:engineering", page["items"][0]["id"])
        self.assertFalse(empty["items"])
        self.assertNotIn("names", empty)

    def test_old_page_and_last_shared_update_skip_later_private_exchanges(self):
        original, small = self.read()
        with store.database(self.path, write=True) as db:
            db.executemany("""INSERT INTO org_events(member_id,peer_id,kind,title,body,created_at)
                VALUES(%s,%s,%s,'','More',%s)""",
                ((actor, peer, kind, self.now) for _ in range(5000)
                 for actor, peer, kind in (("owner", "engineering", "message"), ("engineering", None, "owner"))))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT id,'dm:engineering' FROM org_events WHERE id>%s""", (self.before,))
            db.execute("""INSERT INTO org_chat_answers SELECT id,id-1 FROM org_events
                WHERE kind='owner' AND id>%s""", (self.before,))
            last = db.execute("SELECT max(event_id) FROM org_chat_log").fetchone()[0]
            org_chat.seen(db, dict(thread="dm:engineering", through=last))
        after, large = self.read()
        self.assertEqual(after, original)
        self.assertLess(large, small+100)

    def test_empty_overview_skips_retired_activity_without_changing_the_live_query(self):
        # Keep the original shared event on an owner's private conversation:
        # last_at is now absent for every active actor, not only for the owner.
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_chat_log VALUES(%s,'dm:engineering',1)",(self.shared,))
        def snapshot(owner):
            with store.database(self.path) as db:
                swarm=SimpleNamespace(db_path=SimpleNamespace(record_namespace=self.path.record_namespace,
                    org_database=lambda write=False:nullcontext(db)))
                trace=[];steps=[]
                with measured(db,work=steps,sql=trace):
                    data=cloud_view.snapshot(swarm,self.now,owner=owner)
                queries=[q for q in trace if "SELECT e.id,e.member_id,e.kind,e.created_at AS at" in q]
                return data,sum(steps),queries
        original={owner:snapshot(owner) for owner in (False,True)}
        for data,_,queries in original.values():
            self.assertEqual(data["activity"],[])
            self.assertEqual(queries,[])
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,created_at,active,retired_at)
                VALUES('former','coordinator','studio','staff','Former','Research','Global','','',%s,0,%s)""",
                (self.now-1,self.now))
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                VALUES('former','progress','Report','Retired shared update',%s)""",
                ((self.now-1,) for _ in range(12000)))
            db.executemany("""INSERT INTO org_events(member_id,peer_id,kind,title,body,created_at)
                VALUES('former','owner','owner','Report','Retired private update',%s)""",
                ((self.now-1,) for _ in range(12000)))
            db.execute("ANALYZE")
        for owner in (False,True):
            data,_,queries=snapshot(owner)
            self.assertEqual(data,original[owner][0]);self.assertEqual(queries,[])
        with store.database(self.path,write=True) as db:
            prior=store.event(db,self.now-10,"engineering","progress","First public update")
            newest=store.event(db,self.now-20,"engineering","progress","Later inserted older clock")
            store.event(db,self.now,"former","owner","Private","Latest private history")
        for owner in (False,True):
            data,_,queries=snapshot(owner)
            self.assertEqual([row["id"] for row in data["activity"]],[newest,prior])
            person=next(m for m in data["members"] if m["id"]=="engineering")
            self.assertEqual(person["last_at"],self.now-20)
            self.assertNotIn("last_event",person)
            # The nonempty query is the original unbounded feed, so sparse
            # and dense histories retain their existing index choice.
            self.assertEqual(len(queries),1);self.assertNotIn("e.id<=",queries[0])

    def test_pending_founder_roster_withheld_is_not_an_empty_feed(self):
        from studio import org_founder
        path=self.enterContext(native_workspace("independent",now=self.now))
        with store.database(path,write=True) as db:
            self.assertTrue(org_founder.pending(db))
            # A restored record can precede current onboarding. Never infer
            # no activity from the deliberately withheld public roster.
            event=store.event(db,self.now,"coordinator","progress","Historical shared update")
            swarm=SimpleNamespace(db_path=SimpleNamespace(org_database=lambda write=False:nullcontext(db)))
            data=cloud_view.snapshot(swarm,self.now)
            self.assertEqual(data["members"],[])
            self.assertEqual([row["id"] for row in data["activity"]],[event])

    def test_fresh_workspace_has_no_central_turn_storage(self):
        with store.database(self.path) as db:
            for name in ("org_turns", "org_reasoning", "org_counted_failures", "org_work_lengths",
                         "org_route_uses", "org_primary_uses", "org_primary_preferences", "org_influences"):
                self.assertFalse(db.table_exists(name), name)
            columns = set(store.settings(db).keys())
            self.assertEqual(columns, {"id", "version", "epoch", "goal", "staffing"})

    def test_chat_indexes_survive_a_rollback_and_reopen(self):
        original, _ = self.read()
        with store.database(self.path, write=True) as db:
            before=set(schema(db))
            required={(name,"i") for name in self.indexes}
            self.assertLessEqual(required,before)
            db.execute("SAVEPOINT control")
            for name in self.indexes:
                db.execute("DROP INDEX " + name)
            self.assertTrue(required.isdisjoint(schema(db)))
            db.execute("ROLLBACK TO control")
            db.execute("RELEASE control")
            self.assertEqual(set(schema(db)),before)
        self.assertEqual(self.read()[0], original)
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        self.assertEqual(self.read()[0], original)
        with store.database(self.path) as db:
            self.assertEqual(set(schema(db)),before)
