"""Signed replay stays scoped to exact current conversations, not the workspace log."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_agent_history
from tests import test_event_replay


def instruction_count(db, read):
    ticks = []
    db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
    try:
        return read(), len(ticks)
    finally:
        db.set_progress_handler(None, 0)


class ReplayScaleCases:
    def fixture(self):
        f = test_event_replay.Events()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def seed(self, db, f, count, peer):
        """Bulk equivalent of ordinary owner chat records; no provider or unread effects."""
        first = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
        db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
            VALUES(?,'owner',?,'message','Update','Synthetic conversation.',?)""",
                       ((first+i+1, peer, f.team.now) for i in range(count)))
        db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",
                       ((first+i+1, "dm:"+peer) for i in range(count)))

    def test_quiet_replay_and_dense_own_history_use_scoped_indexes(self):
        f = self.fixture()
        start = f.dm("My original question?")
        f.client.acknowledge_events(f.client.events()["cursor"])
        with f.team.db() as db:
            who = db.execute("SELECT * FROM org_arrivals WHERE member=? AND state='placed'", (f.member,)).fetchone()
            def replay():
                return org_agent_history.events(db,f.team.now,who,dict(after=start,limit=20))
            empty, baseline = instruction_count(db,replay)
            self.seed(db,f,50000,"coordinator")
            quiet, archive = instruction_count(db,replay)
            self.assertEqual(quiet,empty)  # even cursor bytes must not change
            self.assertEqual(quiet["events"],[])
            self.assertLess(archive,baseline*2+50)
            # A dense selected conversation remains a lazy newest-first page.
            self.seed(db,f,1000,f.member)
            def history():
                return org_agent_history.page(db,f.team.now,f.member,"",limit=10)
            first, own = instruction_count(db,history)
            self.seed(db,f,10000,f.member)
            newest, dense = instruction_count(db,history)
            self.assertEqual(len(first["items"]),10)
            self.assertEqual(len(newest["items"]),10)
            self.assertGreater(newest["items"][-1]["id"],first["items"][0]["id"])
            self.assertLess(dense,own*2+100)
        self.assertEqual(len(f.client.events()["events"]),20)

    def test_signed_replay_cursor_bounds_old_unanswered_group_routes(self):
        from studio import org_replies, org_chat_sources
        f = self.fixture()
        room = f.room(["coordinator", f.member])
        f.post(room,"Initial conversation.")
        with f.team.db() as db:
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count=10000
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(?,'owner','group','Workshop','Synthetic addressed group.',?)""",
                ((base+i+1,f.team.now) for i in range(count+3)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",
                ((base+i+1,"group:"+str(room)) for i in range(count+3)))
            org_replies._save(db,base+1,f.member,room,None)
            db.executemany("INSERT INTO org_chat_routes(event,member,room) VALUES(?,?,?)",
                ((base+i+1,f.member,room) for i in range(1,count+3)))
            # A newer route is linked to an amended source before the cursor.
            # The cursor only filters candidate roots, not their ancestry.
            org_chat_sources.add(db,f.team.now,"owner",base+2,base+1)
            db.execute("UPDATE org_chat_routes SET question=? WHERE event=? AND member=?",
                       (base+1,base+count+2,f.member))
            db.execute("UPDATE org_chat_routes SET answer=event WHERE event=? AND member=?",
                       (base+count+3,f.member))
            who=db.execute("SELECT * FROM org_arrivals WHERE member=? AND state='placed'",(f.member,)).fetchone()
            after=base+count
            def replay():
                return org_agent_history.events(db,f.team.now,who,dict(after=after,limit=20))
            pending=org_replies.pending
            # Reproduce the previous complete pending scan in the same
            # transaction, including its full visibility and lineage checks.
            def without_cursor(*args,**kwargs):
                kwargs.pop("after",None)
                return pending(*args,**kwargs)
            with patch.object(org_replies,"pending",side_effect=without_cursor):
                before,baseline=instruction_count(db,replay)
            current,window=instruction_count(db,replay)
            self.assertEqual(current,before) # Includes the signed cursor bytes.
            self.assertLess(window,baseline//5)
            selected=pending(db,f.team.now,actor=f.member,after=after)
            self.assertEqual([r["event"] for r in selected],[base+count+1])
            self.assertEqual([dict(row) for row in selected],
                [dict(row) for row in pending(db,f.team.now,actor=f.member) if row["event"]>after])
            self.assertGreater(len(pending(db,f.team.now,actor=f.member)),count-5)
        page=f.client.events(after=after,limit=1)
        self.assertEqual(page["events"],current["events"][:1])
        self.assertTrue(page["more"])
        rest=f.client.events(cursor=page["cursor"],limit=20)
        self.assertEqual(page["events"]+rest["events"],current["events"])

    def test_exact_historical_names_remain_after_unrelated_archive_growth(self):
        from studio import org_store, org_task_threads
        f=self.fixture()
        own=f.dm("My original question?")
        with f.team.db() as db:
            def seed_archived(identity,name,active):
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                    VALUES(?,?,'engineering','staff',?,'Old role','Global','','',?,1,?)""",
                    (identity,f.member,name,active,None if active else 2))
            seed_archived("former-author","Former Author",1)
            prior=org_store.event(db,f.team.now,"former-author","handoff","Report",
                                  "Historical evidence.",peer=f.member)
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='former-author'",(f.team.now,))
            def exact():
                return org_task_threads._messages(db,f.team.now,"owner",[own,prior],history=True)
            before, baseline=instruction_count(db,exact)
            self.assertEqual(set(before),{own,prior})
            self.assertIn("Former Author",before[prior]["title"])
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(?,?,'engineering','staff',?,'Old role','Global','','',0,1,2)""",
                ((f"archived-{i}",f.member,f"Retired {i}") for i in range(50000)))
            after, archive=instruction_count(db,exact)
            self.assertEqual(after,before)
            self.assertLess(archive,baseline*2+50)
        # The private agent's current peer scope has not been expanded.
        self.assertNotIn(prior,[r["id"] for r in f.client.events(after=0)["events"]])

    def test_mixed_order_current_membership_and_member_alias(self):
        f=self.fixture()
        room=f.room(["coordinator"])
        old=f.post(room,"Before joining.")
        f.act("add_group",group_id=room,revision=1,members=[f.member])
        group=f.post(room,"Current stay.",revision=2)
        dm=f.dm("Owner question?")
        received=f.lead.post(f.member,"Peer message.",operation="peer-received")["result"]["event"]
        sent=f.client.post("coordinator","Peer answer.",operation="peer-sent")["result"]["event"]
        f.dm("Unrelated owner message?","coordinator")
        expected=[group,dm,received,sent]
        events=list(f.client.event_pages(limit=2))
        self.assertEqual([r["id"] for p in events for r in p["events"]],expected)
        self.assertEqual([r["id"] for r in f.client.history()["items"]],expected[::-1])
        self.assertEqual([r["id"] for r in f.client.history(person="Quinn")["items"]],[sent,received])
        self.assertNotIn(old,expected)
        with f.team.db() as db:
            db.execute("UPDATE org_members SET name='Quinn New' WHERE id='coordinator'")
        self.assertEqual([r["id"] for r in f.client.history(person="Quinn New")["items"]],[sent,received])
        f.act("remove_group",group_id=room,revision=2,members=[f.member])
        self.assertEqual([r["id"] for r in f.client.events(after=0)["events"]],[dm,received,sent])
        f.act("add_group",group_id=room,revision=3,members=[f.member])
        newest=f.post(room,"New stay only.",revision=4)
        self.assertEqual([r["id"] for r in f.client.events(after=0)["events"]],[dm,received,sent,newest])


class ReplayScope(ReplayScaleCases,TestCase):
    pass


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresReplayScope(ReplayScaleCases,TestCase):
    def fixture(self):
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool
        f=super().fixture()
        pool=self.enterContext(pg_pool())
        with patch.object(pg_workspace,"_initial_image",return_value=f.team.path.read_bytes()):
            f.team.path=f.team.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        return f
