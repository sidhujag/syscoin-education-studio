"""Current organizational evidence, read-only on one owner's profile."""
from dataclasses import replace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_knowledge, org_standing, org_store as store, org_worklog
from tests import test_library_citations as composer, test_org_economy as economy
from tests import test_org_quality as quality, test_org_reviews as reviews, test_peer_tasks as tasks
from tests import test_peer_records as records


class Standing(TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def read(self, case, member):
        with store.database(case.p.path) as db:
            db.execute("PRAGMA query_only=ON")
            result = org_standing.view(db, member, case.p.now)
            if latest := (result["work"] or {}).get("latest"):
                card = org_worklog.View(db, case.p.now, "owner").card(latest["key"])
                self.assertEqual(latest["title"], card["title"])
            return result

    def test_signed_reviews_follow_the_exact_submission_and_latest_same_second_judgment(self):
        c = self.fixture(tasks.Tasks)
        actor = c.dan.sync()["actor"]
        self.assertIsNone(self.read(c, actor)["work"])
        c.act(c.dan, "volunteer")
        c.act(c.dan, "submit", body="Private output")
        self.assertEqual(self.read(c, actor)["work"]["awaiting"], 1)
        c.act(c.cam, "changes", c.dan, "Private criticism")
        work = self.read(c, actor)["work"]
        self.assertEqual((work["changes"], work["latest"]["outcome"]), (1, "changes"))
        self.assertNotIn("Private", str(work))
        c.act(c.dan, "submit")
        self.assertIsNone(self.read(c, actor)["work"]["latest"])
        c.act(c.ada, "approve", c.dan)
        first = c.key
        c.key = c.post(c.bob, dict(tasks.need(), title="Check documentation"))
        c.act(c.dan, "volunteer")
        c.act(c.dan, "submit")
        c.act(c.cam, "changes", c.dan)
        work = self.read(c, actor)["work"]
        self.assertEqual((work["approved"], work["changes"], work["awaiting"]), (1, 1, 0))
        self.assertEqual(work["latest"], dict(key=f"peer:{c.key}", title="Check documentation",
                                              at=c.p.now, reviewer=c.cam.sync()["actor"], outcome="changes"))
        c.act(c.aster, "duplicate")
        self.assertEqual(self.read(c, actor)["work"]["latest"]["key"], f"peer:{first}")
        with c.p.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE id=?", (actor,))
        self.assertIsNone(self.read(c, actor)["work"]["latest"])

    def test_peer_use_and_contested_output_are_separate_from_workflow_credit(self):
        c = self.fixture(tasks.Tasks)
        actor = c.dan.sync()["actor"]
        output = c.post(c.dan, tasks.recipe(c.key))
        c.act(c.ada, "approve", c.dan)
        check = tasks.evidence(output, "pass", "first")
        c.post(c.bob, check)
        c.post(c.bob, tasks.evidence(output, "used", "second", validation=check["receipt"]))
        view = self.read(c, actor)
        work = view["work"]
        self.assertEqual((work["contributions"], work["approved"], work["contested"]), (1, 1, 0))
        # These standalone stores have no operator attribution.
        self.assertEqual((work["checked"], work["used"]), (0, 0))
        self.assertEqual((view["reputation"], view["credits"]), (0, 0))
        c.post(c.bob, tasks.evidence(output, "fail", "third"))
        work = self.read(c, actor)["work"]
        self.assertEqual((work["approved"], work["checked"], work["used"], work["contested"]), (0, 0, 0, 1))
        c.dan.withdraw(output, grant=c.dan.sync()["grant"], operation="remove")
        self.assertIsNone(self.read(c, actor)["work"])

    def test_different_operator_check_then_fresh_use_then_withdrawal(self):
        c = self.fixture(records.SignedRecords)
        c.start(postgres=False)
        actor = c.b.sync()["actor"]
        output = c.b.publish(tasks.recipe(c.offer()), grant=c.grant_b, operation="publish")["id"]
        check = tasks.evidence(output, "pass", "first")
        c.a.publish(check, grant=c.grant_a, operation="check")
        use = tasks.evidence(output, "used", "second", validation=check["receipt"])

        def counts():
            with c.w.db() as db:
                work = org_standing.view(db, actor, c.w.now)["work"]
                return work["checked"], work["used"]

        self.assertEqual(counts(), (1, 0))
        key = c.a.publish(use, grant=c.grant_a, operation="use")["id"]
        self.assertEqual(counts(), (1, 1))
        c.a.withdraw(key, grant=c.grant_a, operation="remove")
        self.assertEqual(counts(), (1, 0))

    def _exact_submitted_roots(self, postgres):
        from contextlib import contextmanager
        from sqlite3 import OperationalError
        from studio import org_peers
        from tests.test_event_replay_scale import instruction_count
        c=self.fixture(tasks.Tasks)
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=c.p.path.read_bytes()):
                c.p.path=c.p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        actor=c.bob.sync()["actor"]
        c.act(c.bob,"volunteer")
        c.act(c.bob,"submit")
        c.act(c.ada,"approve",c.bob)
        selected=c.key
        index="org_peer_task_submit_actor"

        def profile():
            with store.database(c.p.path) as db:
                db.execute("PRAGMA query_only=ON")
                return instruction_count(db,lambda:org_standing.view(db,actor,c.p.now))

        def installed(db):
            return bool(db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
                AND name=? AND tbl_name='org_peer_task_events'""",(index,)).fetchone())

        original,ticks=profile()
        self.assertEqual(original["work"]["approved"],1)
        self.assertEqual(original["work"]["latest"]["key"],f"peer:{selected}")
        # A genuine other branch's completed workflow, and synthetic
        # retained terminal shapes of unrelated submissions and progress.
        c.key=c.post(c.ada,tasks.need())
        c.act(c.dan,"volunteer")
        updated=c.act(c.dan,"update")
        submitted=c.act(c.dan,"submit")
        c.ada.close(c.key,grant=c.ada.sync()["grant"],operation="close-other-work")
        count=12000
        with c.p.db() as db:
            self.assertTrue(installed(db))
            entry=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(c.key,)).fetchone())
            entry.pop("id")
            events=[dict(db.execute("SELECT * FROM org_peer_task_events WHERE id=?",(r["id"],)).fetchone())
                    for r in (updated,submitted)]
            for e in events:
                e.pop("id")
            base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            keys=range(base+1,base+count+1)
            columns=tuple(entry)
            db.executemany("INSERT INTO org_peer_entries(id,"+",".join(columns)+") VALUES("+
                ",".join("?" for _ in range(len(columns)+1))+")",((key,*entry.values()) for key in keys))
            event_columns=tuple(events[0])
            db.executemany("INSERT INTO org_peer_task_events("+",".join(event_columns)+") VALUES("+
                ",".join("?" for _ in event_columns)+")",(tuple(dict(events[i%2],target=key).values())
                                                         for i,key in enumerate(keys)))
        c.key=selected
        exact,work=profile()
        self.assertEqual(exact,original)
        self.assertLessEqual(work,ticks+20,(ticks,work))
        with c.p.db() as db:
            db.execute("DROP INDEX org_peer_task_submit_actor")
        legacy,legacy_work=profile()
        self.assertEqual(legacy,original)
        self.assertGreater(legacy_work,work*2)
        with store.database(c.p.path) as db:
            self.assertFalse(installed(db))
        page=c.dan.sync()
        task=c.dan.task_history(selected,grant=page["grant"])["task"]
        self.assertIn("volunteer",task["offers"])
        request=dict(target=selected,step="volunteer",member="",stamp=task["stamp"],
                     grant=page["grant"],body="Independent undertaking",operation="new-task-writer")
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with c.p.db() as db:
                scope=org_peers._current(db,page["actor"],c.p.now)
                principal="signed:"+scope._arrivals[scope.actor][1]
                def mutate():
                    return org_peers._write(scope,principal,dict(request,action="task"),signed=True)
                _,cold_work=instruction_count(db,mutate)
                self.assertTrue(installed(db))
                raise RuntimeError("rollback")
        with store.database(c.p.path) as db:
            self.assertFalse(installed(db))
        self.assertEqual(profile()[0],original)
        self.assertEqual(c.dan.task_history(selected,grant=page["grant"])["task"],task)
        c.dan.task(**request)
        with store.database(c.p.path) as db:
            self.assertTrue(installed(db))
            # Report actual index allocation when the SQLite build exposes dbstat.
            indexed_rows=db.execute("SELECT count(*) FROM org_peer_task_events WHERE step='submit'").fetchone()[0]
            try:
                size=db.execute("SELECT sum(pgsize) FROM dbstat WHERE name=?",(index,)).fetchone()[0]
            except OperationalError:
                size=None
        updated=c.dan.task_history(selected,grant=page["grant"])["task"]
        steady=dict(request,step="submit",stamp=updated["stamp"],operation="current-task-submit")
        statements,writer=[],[]
        database=store.database
        @contextmanager
        def counted(path,write=False):
            with database(path,write=write) as db:
                db.set_trace_callback(statements.append)
                db.set_progress_handler(lambda:writer.append(1) or 0,100)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
                    db.set_progress_handler(None,0)
        with patch.object(store,"database",counted):
            c.dan.task(**steady)
        self.assertFalse(any("CREATE INDEX" in sql and index in sql for sql in statements))
        final,final_work=profile()
        self.assertEqual(final,original)
        self.assertLessEqual(final_work,ticks+20,(ticks,final_work))
        print(f"submitted roots work: {ticks} -> {legacy_work} legacy -> {final_work} indexed; "
              f"cold writer {cold_work}, steady submit {len(writer)}, index {indexed_rows} rows/{size} bytes")

    def test_owner_signed_submission_roots_seek_selected_member(self):
        self._exact_submitted_roots(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_owner_signed_submission_roots_seek_selected_member_postgres(self):
        self._exact_submitted_roots(True)

    def test_current_owner_evidence_is_independent_of_retired_roster_size(self):
        self._bounded_owner_evidence(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_owner_evidence_is_independent_of_retired_roster_size_postgres(self):
        self._bounded_owner_evidence(postgres=True)

    def test_current_owner_contribution_branches_seek_the_selected_author(self):
        self._bounded_contribution_author(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL")
    def test_current_owner_contribution_branches_seek_the_selected_author_postgres(self):
        self._bounded_contribution_author(postgres=True)

    def _bounded_contribution_author(self, *, postgres):
        from studio import org_peers
        c = self.fixture(tasks.Tasks)
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=c.p.path.read_bytes()):
                c.p.path=c.p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        actor=c.dan.sync()["actor"]
        contribution=c.post(c.dan,tasks.recipe(c.key))
        other=c.post(c.bob,dict(tasks.need(),title="Separate build requirement"))
        sample=c.post(c.cam,tasks.recipe(other))

        def profile():
            with store.database(c.p.path) as db:
                db.execute("PRAGMA query_only=ON")
                ticks=[]
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    view=org_standing.view(db,actor,c.p.now)
                finally:
                    db.set_progress_handler(None,0)
                return view,len(ticks)

        def index_state():
            with store.database(c.p.path) as db:
                return (bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_contribution_author'").fetchone()),
                        db.execute("SELECT count(*) FROM org_peer_entries").fetchone()[0])

        original,_=profile()
        self.assertEqual(original["work"]["contributions"],1)
        self.assertTrue(index_state()[0])
        with c.p.db() as db:
            db.execute("DROP INDEX org_peer_contribution_author")
            entry=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(sample,)).fetchone())
            del entry["id"]
            # A previously restored store can retain many current, unrelated
            # public contributions. The owner only selected Dan's profile.
            import json
            details=json.loads(entry["details"])
            db.executemany(f"INSERT INTO org_peer_entries({','.join(entry)}) VALUES({','.join('?' for _ in entry)})",
                (tuple(dict(entry,details=store.compact(dict(details,title=f"Other method {n}"))).values())
                 for n in range(12000)))
        old,work=profile()
        self.assertEqual(old,original)
        before=index_state()
        self.assertFalse(before[0]) # The legacy profile read is still passive.
        add=org_peers.Board.add
        def interrupted(board,item):
            add(board,item)
            raise RuntimeError("Rollback contribution")
        extra=dict(tasks.recipe(other),title="Another checked method",body="Separate checked example.")
        with patch.object(org_peers.Board,"add",interrupted),self.assertRaisesRegex(RuntimeError,"Rollback contribution"):
            c.post(c.cam,extra)
        self.assertEqual(index_state(),before)
        c.post(c.cam,extra)
        self.assertEqual(index_state(),(True,before[1]+1))
        after,seek=profile()
        self.assertEqual(after,original)
        self.assertLess(seek,work*3//4)
        c.dan.withdraw(contribution,grant=c.dan.sync()["grant"],operation="withdraw-profile")
        self.assertIsNone(profile()[0]["work"])

    def _bounded_owner_evidence(self, *, postgres):
        from studio import org_library_view, org_peer_access, org_peers
        c=records.SignedRecords()
        self.addCleanup(c.doCleanups)
        c.start(postgres=postgres)
        w=c.w
        actor=w.members[0]
        ref=c.a.publish(tasks.recipe(c.offer()),grant=c.grant_a,operation="contribution")["id"]
        check=tasks.evidence(ref,"pass","original-check")
        check_id=c.b.publish(check,grant=c.grant_b,operation="check")["id"]
        use_id=c.b.publish(tasks.evidence(ref,"used","original-use",validation=check["receipt"]),
                           grant=c.grant_b,operation="use")["id"]

        def project(db):
            return dict(standing=org_standing.view(db,actor,w.now),
                        work=org_worklog.View(db,w.now,"owner").page(),
                        library=org_library_view.page(db,w.now),
                        detail=org_library_view.page(db,w.now,item=f"method:{ref}"),
                        peer=org_peers.owner(db,w.now))

        def profile():
            with w.db() as db:
                db.execute("PRAGMA query_only=ON")
                ticks=[]
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    view=project(db)
                finally:
                    db.set_progress_handler(None,0)
                # Placement and succession still use the full revision map.
                # All four read projections must retain exact owner bytes.
                broad=org_peer_access.Scope
                with patch.object(org_peer_access,"Scope",side_effect=lambda *args,**kw:
                                  broad(*args,**(kw|{"read_only":False}))):
                    self.assertEqual(view,project(db))
                return view,len(ticks)

        original, baseline=profile()
        self.assertEqual(tuple(original["standing"]["work"][k] for k in ("contributions","checked","used","adopters")),(1,1,1,1))
        count=12000
        with w.db(write=True) as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(?,?,'engineering','staff',?,'Prior role','Global','','',0,1,2)""",
                ((f"standing-archive-{i}",actor,f"Former standing member {i}") for i in range(count)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(?,'left',?,?,?,1)""",
                ((w.batch,f"standing-archive-{i}",f"standing-prior-{i}","old") for i in range(count)))
            db.executemany("INSERT INTO org_peer_positions VALUES(?,1)",((f"standing-archive-{i}",) for i in range(count)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(?)",((f"standing-archive-{i}",) for i in range(count)))
        unchanged, work=profile()
        self.assertEqual(unchanged,original)
        self.assertLessEqual(work,baseline+80)
        # An older restored snapshot may not have the optional active-role
        # index. Reads must keep the same authorization without upgrading it.
        if not postgres:
            import sqlite3
            from contextlib import closing
            from hashlib import sha256
            from tempfile import TemporaryDirectory
            from pathlib import Path
            with w.db() as db:
                image=db.serialize()
            with TemporaryDirectory() as root:
                path=Path(root)/"restored.db"
                with closing(sqlite3.connect(":memory:")) as copy:
                    copy.deserialize(image)
                    copy.execute("DROP INDEX org_active_role")
                    path.write_bytes(copy.serialize())
                before=sha256(path.read_bytes()).digest()
                with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as restored:
                    restored.row_factory=sqlite3.Row
                    restored.execute("PRAGMA query_only=ON")
                    self.assertEqual(project(restored),original)
                    self.assertFalse(restored.execute("SELECT 1 FROM sqlite_master WHERE name='org_active_role'").fetchone())
                self.assertEqual(sha256(path.read_bytes()).digest(),before)
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(profile()[0],original)
        with w.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_active_role'").fetchone())
        with w.db(write=True) as db:
            db.execute("CREATE INDEX org_active_role ON org_members(sector,rank) WHERE active=1")
        # A move retires the validator's prior signed receipt without changing
        # attribution or deleting the original public contribution/history.
        c.move_reader("marketing")
        after,_=profile()
        self.assertEqual(tuple(after["standing"]["work"][k] for k in ("contributions","checked","used","adopters")),(1,0,0,0))
        self.assertEqual(after["standing"]["joined_at"],original["standing"]["joined_at"])
        with w.db() as db:
            broad=org_peers.Board(org_peer_access.Scope(db,w.now,"owner",owner=True))
            current=org_peers.Board(org_peer_access.Scope(db,w.now,"owner",owner=True,read_only=True))
            for ident in (ref,check_id,use_id):
                self.assertEqual(broad.records[ident],current.records[ident])
            self.assertEqual(current.records[ref]["actor"],actor)
            self.assertEqual([current.records[k]["state"] for k in (check_id,use_id)],["held","held"])
        # Fresh valid work from the same signer at its new stay can earn
        # current evidence without restoring the old placement grant.
        grant=c.b.sync()["grant"]
        fresh=tasks.evidence(ref,"pass","new-check")
        c.b.publish(fresh,grant=grant,operation="new-check")
        use=c.b.publish(tasks.evidence(ref,"used","new-use",validation=fresh["receipt"]),
                        grant=grant,operation="new-use")["id"]
        current,_=profile()
        self.assertEqual(tuple(current["standing"]["work"][k] for k in ("checked","used","adopters")),(1,1,1))
        c.b.withdraw(use,grant=grant,operation="withdraw-new")
        withdrawn,_=profile()
        self.assertEqual(tuple(withdrawn["standing"]["work"][k] for k in ("checked","used","adopters")),(1,0,0))
        # An archived contributor's public receipt remains attributed to its
        # original member, never promoted into a surviving worker's standing.
        from studio import agent_arrival
        other=c.b.publish(dict(tasks.recipe(c.offer()),title="Alternative finding",
                               body="A separate reproducible method."),grant=grant,
                          operation="alternative")["id"]
        other_check=tasks.evidence(other,"pass","alternative-check")
        c.a.publish(other_check,grant=c.grant_a,operation="alternative-check")
        other_use=c.a.publish(tasks.evidence(other,"used","alternative-use",validation=other_check["receipt"]),
                              grant=c.grant_a,operation="alternative-use")["id"]
        profile()
        departed=w.members[1]
        self.assertEqual(agent_arrival.call(c.b.agent,"leave",{},w.transport)["state"],"left")
        profile()
        with w.db() as db:
            broad=org_peers.Board(org_peer_access.Scope(db,w.now,"owner",owner=True))
            current=org_peers.Board(org_peer_access.Scope(db,w.now,"owner",owner=True,read_only=True))
            self.assertEqual(broad.records[other],current.records[other])
            self.assertEqual(broad.records[other_use],current.records[other_use])
            self.assertEqual((current.records[other]["actor"],current.records[other]["state"]),(departed,"held"))
            self.assertEqual(current.records[other_use]["state"],"held")

    def test_current_tenure_is_the_same_for_owner_colleague_and_placement_review(self):
        self._tenure(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_tenure_postgres(self):
        self._tenure(postgres=True)

    def _tenure(self, *, postgres):
        from studio import agent_arrival, agent_chat, cloud_assembly
        from tests.independent_fixtures import place
        c = self.fixture(records.SignedRecords)
        c.start(postgres=postgres)
        w=c.w
        signer=c.b.agent
        name=w.names[1]
        old=c.b.sync()["actor"]
        def profile():
            review=w.founder.work.placements()
            return review,next(p for p in review["packet"]["applications"] if p["name"]==name)
        def tenure(actor):
            with w.db() as db:
                owner=org_standing.view(db,actor,w.now)
            contact=next(p for p in agent_chat.Client(c.a.agent,w.transport).contacts()["items"] if p["id"]==actor)
            _,member=profile()
            self.assertEqual(owner["joined_at"],contact["joined_at"])
            self.assertEqual(member["joined_at"],contact["joined_at"])
            return owner["joined_at"]
        first=tenure(old)
        w.now+=60
        review,member=profile()
        role=dict(application=member["application"],role="New work",**member["assignment"])
        w.founder.work.place(review,dict(partial=True,placements=[role]),operation="role-change")
        self.assertEqual(tenure(old),first)
        w.now+=60
        agent_arrival.call(signer,"leave",{},w.transport)
        with w.db() as db:
            with self.assertRaises(store.Conflict):
                org_standing.view(db,old,w.now)
        token=cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                    authorize=lambda:True)["invitation"]
        agent_arrival.join(signer,token,dict(name=name,role="Returning contributor",region="Global",
                           qualifications="Build checks",introduction="Returning to the team."),w.transport)
        review,candidate=profile()
        self.assertFalse(candidate["current"])
        self.assertNotIn("joined_at",candidate)
        lead=next(p["application"] for p in review["packet"]["applications"] if p["name"]=="Engineering lead")
        w.founder.work.place(review,dict(partial=True,placements=[place(candidate["application"],lead,"engineering",
                                    role="New work")]),operation="return-role")
        new=agent_arrival.call(signer,"status",{},w.transport)["member"]
        self.assertNotEqual(old,new)
        name=next(p["name"] for p in agent_chat.Client(c.a.agent,w.transport).contacts()["items"] if p["id"]==new)
        self.assertEqual(tenure(new),w.now)
        self.assertGreater(tenure(new),first)

    def test_owner_task_link_loads_only_the_requested_branch_and_matches_full_history(self):
        c = self.fixture(tasks.Tasks)
        first = c.post(c.dan, tasks.recipe(c.key))
        c.act(c.ada, "approve", c.dan)
        output = c.post(c.dan, dict(tasks.recipe(c.key, replaces=first), body="Updated build command."))
        c.act(c.ada, "approve", c.dan)
        extra = c.post(c.bob, dict(tasks.need(audience="team"), title="Team check"))
        other = c.post(c.cam, dict(tasks.need(audience="team"), title="Different team"))
        key, second = f"peer:{c.key}", f"peer:{extra}"
        ids = {17:[key, second], 18:[key]}

        def compare():
            with store.database(c.p.path) as db:
                db.execute("PRAGMA query_only=ON")
                full = org_worklog.View(db, c.p.now, "owner")
                self.assertIn(other, full.board.records)
                owner = org_worklog.View(db, c.p.now, "owner")
                with patch.object(tasks.org_peers, "Board", wraps=tasks.org_peers.Board) as boards:
                    read = owner.detail(key)
                    boards.assert_called_once_with(owner._scope, opportunities=[c.key])
                    self.assertEqual(read, full.detail(key))
                    self.assertEqual(owner._labels(ids), full._labels(ids))
                    self.assertEqual(boards.call_count, 2)
                    self.assertEqual(boards.call_args.kwargs["opportunities"], [c.key, extra])
                    self.assertEqual(owner.card(second), full.card(second))
                    self.assertIn(other, owner.board.records)
                return read

        self.assertEqual(compare()["commitments"][0]["state"], "approved")
        c.post(c.bob, tasks.evidence(output, "fail", "third"))
        self.assertTrue(compare()["outputs"][0]["contested"])
        c.dan.withdraw(output, grant=c.dan.sync()["grant"], operation="remove")
        self.assertFalse(compare()["outputs"])

    def test_workflow_adoption_and_withdrawal_follow_the_current_ledger(self):
        c = self.fixture(economy.Economy)
        with store.database(c.path, write=True) as db:
            use = economy.adopt(db, c.old)
            for expected in (1, 0):
                stats = economy.eco.summary(db, "auxpow", economy.NOW)
                view = org_standing.view(db, "auxpow", economy.NOW)
                self.assertEqual((view["reputation"], view["credits"]), (expected, expected))
                self.assertEqual(view["withdrawn_uses"], 1-expected)
                self.assertEqual((view["reputation"], view["credits"]), (stats["reputation"], stats["earned"]))
                self.assertNotIn("available", view)
                if expected:
                    economy.eco.withdraw(db, "rpc", economy.NOW, use["id"], "Replaced")

    def test_manager_review_withdrawn_proof_requires_reassessment(self):
        c = self.fixture(quality.Quality)
        actor, manager, now = quality.AUTHOR, c.boss, quality.NOW+10
        with store.database(c.path, write=True) as db:
            job=c.launch(db)
            source=c.finish(db,job)
            self.assertEqual(c.review(db,quality.vote(job)),"met")
            db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(now,manager))
            context = reviews.packet(db, manager, now)
            item = next(r for r in context["review_cycle"]["reports"] if r["id"] == actor)
            reviews.submit(db, manager, now, context, [reviews.assess(item, "advance")])
            view = org_standing.view(db, actor, now)
            self.assertEqual(view["assessment"], dict(manager=manager, at=now, outcome="advance"))
            self.assertEqual((view["advances"], view["reassessment"]), (1, 0))
            self.assertTrue(org_knowledge.withdraw(db, source, now=now+5))
        with store.database(c.path) as db:
            view = org_standing.view(db, actor, now+10)
            self.assertEqual((view["advances"], view["reassessment"]), (0, 1))
            self.assertNotIn(quality.EVIDENCE[0]["quote"], str(view))

    def test_profile_is_an_owner_only_read_with_no_simulated_or_retired_members(self):
        c = self.fixture(composer.Composer)
        f = c.f
        owner = c.user
        actor = f.actor
        other = f.f.d
        lead = f.ada
        def get(op):
            return c.client.get("/api/studio?op="+op,headers=c.http)
        url = "member-standing&member="
        self.assertTrue(get("session").json()["standing"])
        def snapshot():
            with f.p.db() as db:
                return [tuple(row) for row in db.execute("SELECT * FROM org_events ORDER BY id")]
        before = snapshot()
        self.assertEqual(get(url+actor).json()["member"],actor)
        self.assertEqual(snapshot(),before)
        for query in ("",actor+"&member="+actor,actor+"&page=1","group:1"):
            self.assertEqual(get(url+query).status_code,400)
        with f.p.db() as db:
            # Historical simulated/retired rows remain unreadable by the owner panel.
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(actor,))
        f.f.call(f.f.dan,"leave",{})
        for member in (actor,other):
            self.assertEqual(get(url+member).status_code,409)
        with patch.object(org_standing,"view",side_effect=AssertionError("No viewer read")):
            c.user=replace(owner,role="viewer")
            self.assertNotIn("standing",get("session").json())
            self.assertEqual(get(url+lead).status_code,403)
        c.service.identity.validate.side_effect=[owner,None]
        self.assertEqual(get(url+lead).status_code,401)
