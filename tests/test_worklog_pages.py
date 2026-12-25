"""Owner and channel lists must match the complete board on every surface."""
from itertools import islice
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_access, org_peer_tasks, org_peers, org_people_view, org_worklog, org_store
from tests import test_org_people_view as people
from tests.test_peer_records import evidence, need, recipe


NOW = people.NOW


class Pages(TestCase):
    def setUp(self):
        self.f = people.PublicTasks()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.t = self.f.t
        self.author = self.t.bob.sync()["actor"]

    def fill(self, db, count, actor=None):
        board = org_peers.Board(org_peer_access.Scope(db, NOW, actor or self.author))
        return [board.add(dict(need(), title=f"Build {n}"))["id"] for n in range(count)]

    def test_owner_chronology_matches_complete_board_and_preserves_detail_and_member_filter(self):
        with self.t.p.db() as db:
            self.fill(db, 110)
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,
                created_at,updated_at) VALUES(?,'coordinator',?,'Legacy','Check the output.','active',?,?)""",
                (self.author, self.f.worker, NOW, NOW))
            full = org_worklog.View(db, NOW, "owner")
            self.assertEqual(len(full.board.records), 112)
            view = org_worklog.View(db, NOW, "owner")
            cursor, keys = None, []
            while True:
                with patch.object(org_peer_tasks, "_project", wraps=org_peer_tasks._project) as project:
                    page = view.page(before=cursor)
                    self.assertLessEqual(project.call_count, 2*(org_worklog._PAGE+1))
                self.assertEqual(page, full.page(before=cursor))
                keys.extend(row["key"] for row in page["items"])
                cursor = page["before"]
                if not cursor:
                    break
            self.assertEqual(len(keys), 113)
            self.assertEqual(keys, sorted(set(keys), reverse=True))
            filtered = view.page(member=self.f.worker)
            self.assertEqual(filtered, full.page(member=self.f.worker))
            self.assertIn(self.f.key, [row["key"] for row in filtered["items"]])
            self.assertEqual(view.detail(self.f.key), full.detail(self.f.key))

    def test_public_numeric_ties_and_duplicate_runs_fill_past_the_window(self):
        with self.t.p.db() as db:
            ids = self.fill(db, 130)
            with patch.object(org_peer_tasks, "_project", wraps=org_peer_tasks._project) as project:
                page = org_people_view.overview(db, NOW, self.f.sam)
                self.assertLessEqual(project.call_count, 2*(org_people_view._TASK_PAGE+1))
            self.assertEqual(page["before"], f"{NOW}:{ids[-40]}")
            manager = org_peers.Board(org_peer_access.Scope(db, NOW, "coordinator"))
            for key in ids[-85:]:
                org_peer_tasks.apply(manager, dict(target=key, step="duplicate", body="Already tracked.",
                    stamp=manager.records[key]["task"]["stamp"]))
            first = org_people_view.overview(db, NOW, self.f.sam)
            second = org_people_view.overview(db, NOW, self.f.sam, before=first["before"])
            self.assertEqual([r["key"] for r in first["tasks"] + second["tasks"]],
                             [f"peer:{key}" for key in reversed(ids[:-85])] + [self.f.key])
            self.assertNotIn("before", second)
            self.assertEqual(second["tasks"][-1]["links"], [dict(thread=self.f.thread, id=self.f.item)])
            self.assertEqual(org_worklog.View(db, NOW, "owner").card(f"peer:{ids[-1]}")["state"], "duplicate")

    def test_late_approval_contested_evidence_and_withdrawal_preserve_stamps(self):
        t = self.t
        first = t.post(t.dan, recipe(t.key))
        output = t.post(t.dan, recipe(t.key, replaces=first))
        t.p.now += 10
        t.act(t.ada, "approve", t.dan)
        with t.p.db() as db:
            self.fill(db, 100)

        def proof(state, updated):
            with t.p.db() as db:
                view = org_worklog.View(db, t.p.now, "owner")
                card = view.page()["items"][0]
                self.assertEqual(card, view.card(self.f.key))
                self.assertEqual((card["state"], card["updated"]), (state, updated))
                public = org_people_view.overview(db, t.p.now, self.f.sam)["tasks"][0]
                self.assertEqual((public["key"], public["state"], public["updated"]), (self.f.key, state, updated))
                return card["stamp"]

        prior = proof("approved", NOW+10)
        t.p.now += 10
        t.post(t.bob, evidence(output, "fail", "Another runner"))
        # Evidence changes the signature, while the work timestamp still
        # comes from the last task action or output, not the evidence itself.
        self.assertNotEqual(prior, proof("submitted", NOW+10))
        t.p.now += 10
        t.dan.withdraw(output, grant=t.dan.sync()["grant"], operation="withdraw")
        proof("open", NOW+30)

    def test_public_task_links_skip_prejoin_archive(self):
        self._public_task_links(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
    def test_public_task_links_skip_prejoin_archive_postgres(self):
        self._public_task_links(postgres=True)

    def _public_task_links(self, *, postgres):
        from studio import org_task_threads as threads
        f,p=self.f,self.t.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)

        def read(actor):
            with org_store.database(p.path) as db:
                db.execute("PRAGMA query_only=ON")
                work=[]
                db.set_progress_handler(lambda:work.append(1) or 0,100)
                try:
                    data=org_people_view.overview(db,NOW,actor)
                finally:
                    db.set_progress_handler(None,0)
                return data,len(work),db.execute("PRAGMA schema_version").fetchone()[0]

        def links(data):
            card,=data["tasks"]
            self.assertEqual(card["key"],f.key)
            return card["links"]

        def link(db,event,thread=f.thread):
            threads.bind(db,NOW,"owner",f.key,thread,event)

        with p.db() as db:
            other=people.create(db,"Earlier stay",["coordinator",f.worker])
            mixed=people.add(db,other,"Mixed Person")
            other_event=people.post(db,other,"Current other room reference.")
            other_thread=f"group:{other}"
            link(db,other_event,other_thread)
        initial,small,_=read(mixed)
        self.assertEqual(links(initial),[dict(thread=other_thread,id=other_event)])
        with p.db() as db:
            count=12000
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            sample=dict(db.execute("SELECT * FROM org_events WHERE id=?",(f.item,)).fetchone())
            source=dict(db.execute("SELECT * FROM org_task_threads WHERE task=? AND event=?",(f.key,f.item)).fetchone())
            keys=range(base+1,base+count+1)
            db.executemany("INSERT INTO org_events("+",".join(sample)+") VALUES("+",".join(":"+k for k in sample)+")",
                           (dict(sample,id=key) for key in keys))
            db.executemany("INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(?,?,0)",((key,f.thread) for key in keys))
            db.executemany("INSERT INTO org_task_threads("+",".join(source)+") VALUES("+",".join(":"+k for k in source)+")",
                           (dict(source,event=key) for key in keys))
            fresh=people.add(db,f.g,"Fresh Person")
            self.assertEqual(people.add(db,f.g,"Mixed Person"),mixed)
        for analyze in (False,True):
            if analyze:
                with p.db() as db:
                    db.execute("ANALYZE")
            empty,work,_=read(fresh)
            self.assertEqual(links(empty),[])
            self.assertLessEqual(work,small+300)
            current,mixed_work,_=read(mixed)
            self.assertEqual(links(current),links(initial))
            self.assertLessEqual(mixed_work,small+2200)
            self.assertEqual([row["id"] for row in links(read(f.sam)[0])],list(range(base+count,base+count-3,-1)))
        with p.db() as db:
            child=people.post(db,f.g,"New child of prejoin root.",parent=f.item)
            link(db,child)
            visible=people.post(db,f.g,"Current independent root.")
            link(db,visible)
            hidden=people.post(db,f.g,"Held current post.")
            link(db,hidden)
            db.execute("INSERT INTO org_held_events VALUES(?,?)",(hidden,NOW+10))
            held_child=people.post(db,f.g,"New child of held root.",parent=hidden)
            link(db,held_child)
        self.assertEqual(links(read(fresh)[0]),[dict(thread=f.thread,id=visible)])
        self.assertEqual(links(read(mixed)[0]),[dict(thread=f.thread,id=visible),dict(thread=other_thread,id=other_event)])
        with p.db() as db:
            people.remove(db,f.g,mixed)
            self.assertEqual(people.add(db,f.g,"Mixed Person"),mixed)
            threads.unbind(db,NOW,"owner",f.key,f.thread,visible)
        self.assertEqual(links(read(fresh)[0]),[])
        self.assertEqual(links(read(mixed)[0]),links(initial))
        # Old read-only snapshots without the optional discussion index
        # keep the same current floor and original parent/hold checks.
        expected=[read(actor)[0] for actor in (fresh,mixed)]
        with p.db() as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'org_discussion_*'").fetchall():
                db.execute("DROP TRIGGER "+name)
            db.execute("DROP TABLE org_discussion_posts")
            db.execute("DROP TABLE org_discussion_rooms")
        with org_store.database(p.path) as db:
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        for actor,data in zip((fresh,mixed),expected):
            actual,_,after=read(actor)
            self.assertEqual(actual,data)
            self.assertEqual(after,schema)

    def test_older_work_cursor_skips_younger_outputs(self):
        self._cursor_archive(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
    def test_older_work_cursor_skips_younger_outputs_postgres(self):
        self._cursor_archive(postgres=True)

    def _cursor_archive(self, *, postgres):
        p = self.t.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path = p.service.swarm.db_path = pg_workspace.Workspace(pool,None)
        output = self.t.post(self.t.dan,recipe(self.t.key))
        with p.db() as db:
            self.fill(db,90)
            owner_before = org_worklog.View(db,NOW,"owner").page()["before"]
            public_before = org_people_view.overview(db,NOW,self.f.sam)["before"]
        self.assertTrue(owner_before and public_before)
        def sample():
            with org_store.database(p.path) as db:
                db.execute("PRAGMA query_only=ON")
                scope=org_peer_access.Scope(db,NOW,"owner",owner=True)
                results=[]
                for public,cursor,limit in ((False,org_worklog._cursor(owner_before),34),
                    (True,tuple(map(int,public_before.split(":"))),82)):
                    work=[]
                    db.set_progress_handler(lambda:work.append(1) or 0,100)
                    try:
                        candidates=list(islice(org_worklog._candidates(scope,cursor,public=public),limit))
                    finally:
                        db.set_progress_handler(None,0)
                    results.append((candidates,len(work)))
                owner=org_worklog.View(db,NOW,"owner").page(before=owner_before)
                public=org_people_view.overview(db,NOW,self.f.sam,before=public_before)
                return results,(owner["items"],owner["before"],public["tasks"],public.get("before"))
        original=sample()[1]
        count=6000
        with p.db() as db:
            root=db.execute("SELECT * FROM org_peer_entries WHERE id=?",(self.t.key,)).fetchone()
            first=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            # These ordinary current/closed roots are all too young for the
            # saved cursor, regardless of whether they later receive outputs.
            db.executemany("""INSERT INTO org_peer_entries(id,goal,actor,seat,name,created,kind,target,
                audience,circle,details,state,reason,changed) VALUES(?,?,?,?,?,?,'opportunity',0,?,?,?,?,'',?)""",
                ((first+i+1,root["goal"],root["actor"],root["seat"],root["name"],NOW+10,
                  root["audience"],root["circle"],root["details"],"closed" if i%2 else "open",NOW+10)
                 for i in range(count)))
        before,rows=sample()
        self.assertEqual(rows,original)
        with p.db() as db:
            source=db.execute("SELECT * FROM org_peer_entries WHERE id=?",(output,)).fetchone()
            db.executemany("""INSERT INTO org_peer_entries(id,goal,actor,seat,name,created,kind,target,
                audience,circle,details,state,reason,changed) VALUES(?,?,?,?,?,?,'contribution',?,?,?,?, 'active','',?)""",
                ((first+count+i+1,source["goal"],source["actor"],source["seat"],source["name"],NOW+10,
                  first+i+1,source["audience"],source["circle"],source["details"],NOW+10)
                 for i in range(count)))
        after,rows=sample()
        self.assertEqual(rows,original)
        for (keys,small),(current,large) in zip(before,after):
            self.assertEqual(keys,current)
            # Reading root rows is still proportional to the board, but the
            # older cursor must not aggregate every younger contribution.
            self.assertLessEqual(large,small+count//6)
        with p.db() as db:
            db.execute("DROP INDEX org_peer_references")
        legacy,rows=sample()
        self.assertEqual(rows,original)
        self.assertEqual([r[0] for r in legacy],[r[0] for r in after])
        with org_store.database(p.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_references'").fetchone())
        with p.db() as db:
            org_peers.install(db)
        self.assertEqual(sample()[1],original)

    def test_previous_schema_stale_author_and_closed_history(self):
        self.t.bob.close(self.t.key, grant=self.t.bob.sync()["grant"], operation="retire")
        with self.t.p.db() as db:
            db.execute("ALTER TABLE org_peer_task_events RENAME TO old_task_events")
            self.fill(db, 100)
            other, = self.fill(db, 1, self.f.worker)
            db.execute("UPDATE org_members SET role='New seat' WHERE id=?", (self.author,))
            owner = org_worklog.View(db, NOW, "owner").page()["items"]
            self.assertEqual({r["key"] for r in owner}, {self.f.key, f"peer:{other}"})
            public = org_people_view.overview(db, NOW, self.f.sam)
            self.assertEqual([r["key"] for r in public["tasks"]], [f"peer:{other}"])
            scope = org_peer_access.Scope(db, NOW, self.f.worker)
            complete = org_peers.Board(scope)
            selected = org_peers.Board(scope, opportunities=[other])
            self.assertEqual(selected.records[other],complete.records[other])
            self.assertEqual(set(selected.records),{other})
