"""Signed replay stays scoped to exact current conversations, not the workspace log."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_agent_history
from tests.borrowed_fixture import setup_fixture


def instruction_count(db, read):
    if not hasattr(db,"set_progress_handler"):
        from tests.native_signed_checks import measured
        work = []
        with measured(db, work=work):
            value = read()
        return value, sum(work)
    # Actor-local SQLite tests deliberately use their own genuine VM metric.
    ticks = []
    db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
    try:
        return read(), len(ticks)
    finally:
        db.set_progress_handler(None, 0)


class ReplayScaleCases:
    def fixture(self):
        from tests import test_event_replay
        return setup_fixture(self,test_event_replay.Events())

    def seed(self, db, f, count, peer):
        """Bulk equivalent of ordinary owner chat records; no provider or unread effects."""
        from tests.native_signed_checks import advance_identity
        first = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
            VALUES(%s,'owner',%s,'message','Update','Synthetic conversation.',%s)""",
                       ((first+i+1, peer, f.team.now) for i in range(count)))
        db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                       ((first+i+1, "dm:"+peer) for i in range(count)))
        advance_identity(db,"org_events")

    def seed_rooms(self, db, f, count, *, closed):
        """Retained room metadata, including an ordinary bulk archive batch."""
        from studio import org_store
        from tests.native_signed_checks import advance_identity
        first = db.execute("SELECT coalesce(max(id),0) FROM org_chat_groups").fetchone()[0]
        prefix = "Closed archive" if closed else "Other workshop"
        db.executemany("""INSERT INTO org_chat_groups(id,title,creator,created_at,revision)
            VALUES(%s,%s,'coordinator',%s,%s)""",((first+i+1,f"{prefix} {i}",
            f.team.now-86400,2 if closed else 1) for i in range(count)))
        if closed:
            ids = list(range(first+1,first+count+1))
            db.execute("INSERT INTO org_chat_trash VALUES(%s,%s,%s,0,%s)",
                ("archive-probe",f.team.now,count,org_store.compact(dict(archives=ids,messages=[],members=[]))))
            db.executemany("INSERT INTO org_closed_chats VALUES(%s,'archive-probe')",((i,) for i in ids))
        else:
            db.executemany("INSERT INTO org_chat_members(group_id,member_id,joined_after,seen) VALUES(%s,'coordinator',0,0)",
                           ((first+i+1,) for i in range(count)))
        advance_identity(db,"org_chat_groups")

    def test_exact_group_sources_resolve_native_rooms_once(self):
        from studio import org_store, org_task_threads
        from tests.native_signed_checks import measured, assert_read_only
        f=self.fixture()
        room=f.client.chat.create("Native packaging",operation="native-batch-room")["group_id"]
        lead,=f.client.chat.contacts(ids=["coordinator"])["items"]
        invitation=f.client.chat.invite(f.client.chat.get(room),lead,operation="native-batch-invite")["invitation"]
        offer=next(i for i in f.lead.chat.invitations()["items"] if i["id"]==invitation)
        f.lead.chat.accept(offer,operation="native-batch-accept")
        posts=[f.client.chat.post(f.client.chat.get(room),f"Packaging report {i}.",
                  operation=f"native-batch-{i}")["event_id"] for i in range(20)]
        classic=f.room(["coordinator",f.member])
        shared=f.post(classic,"Classic group evidence.")
        hidden=f.lead.chat.create("Unjoined packaging",operation="native-hidden-room")["group_id"]
        # The owner can address the native room's sole current member;
        # f.member has never joined this room, so the negative is real.
        private=f.post(hidden,"Unjoined room note.")
        self.assertEqual(set(f.lead.event_stamps([private])),{private})
        ids=[private,shared,*posts[::-1]]
        with org_store.database(f.team.path) as db:
            sql=[]
            with measured(db,sql=sql):
                visible=org_task_threads._messages(db,f.team.now,f.member,ids,
                    history=True,wire=True,retain_authors=True)
            self.assertEqual(set(visible),{*posts,shared})
            self.assertEqual([visible[key]["body"] for key in posts],
                             [f"Packaging report {i}." for i in range(20)])
            reads=[query for query in sql if "FROM org_agent_channels WHERE room" in query]
            self.assertEqual(len(reads),1)
            assert_read_only(sql)
        self.assertEqual(set(f.client.event_stamps(ids)),{*posts,shared})

    def test_exact_room_metadata_skips_unrelated_and_closed_history(self):
        from studio import org_chat_cleanup, org_store, org_task_threads
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        group=f.post(room,"Current shared packaging report.")
        dm=f.dm("Current private packaging question.")
        peer=f.lead.post(f.member,"Packaging peer update.",operation="current-peer")["result"]["event"]
        other=f.act("create_group",title="Other workshop",members=["coordinator"])["group_id"]
        hidden=f.post(other,"Other private packaging group.")
        closed=f.act("create_group",title="Closed workshop",members=["coordinator",f.member])["group_id"]
        prior=f.post(closed,"Earlier closed packaging group.")
        with f.team.db() as db:
            org_chat_cleanup._trash(db,f.team.now,"closed-room-fixture",[closed],[prior])

        def sample():
            with org_store.database(f.team.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                who=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()
                readers = (
                    lambda:org_agent_history.events(db,f.team.now,who,dict(after=0,limit=20)),
                    lambda:org_agent_history.page(db,f.team.now,f.member,"Packaging",group=str(room),wire=True),
                    lambda:org_agent_history.page(db,f.team.now,f.member,"Packaging",direct_only=True,wire=True),
                    lambda:org_task_threads._messages(db,f.team.now,f.member,[group,dm,peer,hidden,prior],history=True,wire=True),
                )
                for read in readers:
                    read()
                return [instruction_count(db,read) for read in readers]

        initial=sample()
        self.assertEqual([e["id"] for e in initial[0][0]["events"]],[group,dm,peer])
        self.assertEqual([e["id"] for e in initial[1][0]["items"]],[group])
        self.assertEqual(set(initial[3][0]),{group,dm,peer})
        with f.team.db() as db:
            self.seed_rooms(db,f,12000,closed=True)
            self.seed_rooms(db,f,12000,closed=False)
        current=sample()
        self.assertEqual([x[0] for x in current],[x[0] for x in initial])
        for (_,before),(_,after) in zip(initial,current):
            self.assertLessEqual(after,before+40)
        self.assertEqual(f.client.events(after=0),initial[0][0])
        self.assertEqual(f.client.history("Packaging",group=str(room)),initial[1][0])
        f.act("remove_group",group_id=room,revision=1,members=[f.member])
        self.assertEqual([e["id"] for e in f.client.events(after=0)["events"]],[dm,peer])
        self.assertEqual(f.client.history("Packaging",group=str(room))["items"],[])
        f.act("add_group",group_id=room,revision=2,members=[f.member])
        newest=f.post(room,"Packaging new stay.",revision=3)
        self.assertEqual([e["id"] for e in f.client.events(after=0)["events"]],[dm,peer,newest])
        self.assertEqual([e["id"] for e in f.client.history("Packaging",group=str(room))["items"]],[newest])

    def test_dense_new_room_subject_projection_seeks_exact_group(self):
        from studio import org_chat_cleanup, org_store
        f=self.fixture()

        def dense(title):
            room=f.act("create_group",title=title,members=["coordinator",f.member])["group_id"]
            ids=[f.post(room,f"Packaging ordinary update {i}.") for i in range(22)]
            with org_store.database(f.team.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                def read():
                    return org_agent_history.page(db,f.team.now,f.member,"Packaging",group=str(room),limit=20,wire=True)
                read()
                page,work=instruction_count(db,read)
                self.assertEqual([r["id"] for r in page["items"]],ids[2:][::-1])
                self.assertEqual(page["before"],ids[2])
                older=org_agent_history.page(db,f.team.now,f.member,"Packaging",group=str(room),limit=20,
                                             before=page["before"],wire=True)
                self.assertEqual([r["id"] for r in older["items"]],ids[:2][::-1])
                return work

        ordinary=dense("First active workshop")
        old=f.act("create_group",title="Earlier closed",members=["coordinator",f.member])["group_id"]
        with f.team.db() as db:
            org_chat_cleanup._trash(db,f.team.now,"early-empty-trash",[old],[])
            self.seed_rooms(db,f,12000,closed=True)
            self.seed_rooms(db,f,12000,closed=False)
        # A newer room's title is not at the front of the historical table.
        # Each selected post must resolve it by its exact ID, not scan rooms.
        self.assertLessEqual(dense("New active workshop"),ordinary+100)

    def test_quiet_replay_and_dense_own_history_use_scoped_indexes(self):
        f = self.fixture()
        start = f.dm("My original question?")
        f.client.acknowledge_events(f.client.events()["cursor"])
        with f.team.db() as db:
            who = db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'", (f.member,)).fetchone()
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

    def test_inferred_history_stays_excluded_across_pages_and_exact_anchors(self):
        from studio import org_store
        f=self.fixture()
        initial=f.dm("Original visible message.")
        with f.team.db() as db:
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            self.seed(db,f,75,f.member)
            db.execute("""UPDATE org_chat_log SET inferred=1
                WHERE thread=%s AND event_id>%s AND mod(event_id-%s,3)<>1""",
                ("dm:"+f.member,base,base))
            db.execute("ANALYZE org_chat_log")
        visible=[base+i for i in range(1,76,3)]
        with org_store.database(f.team.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                 (f.member,)).fetchone()
            first=org_agent_history.events(db,f.team.now,applicant,dict(after=base,limit=20))
            self.assertEqual([r["id"] for r in first["events"]],visible[:20])
            self.assertTrue(first["more"])
            later=org_agent_history.events(db,f.team.now,applicant,dict(cursor=first["cursor"],limit=20))
            self.assertEqual([r["id"] for r in later["events"]],visible[20:])
            self.assertFalse(later["more"])
            newest=org_agent_history.page(db,f.team.now,f.member,"",direct_only=True,limit=20)
            self.assertEqual([r["id"] for r in newest["items"]],visible[-20:][::-1])
            self.assertEqual(newest["before"],visible[-20])
            older=org_agent_history.page(db,f.team.now,f.member,"",direct_only=True,limit=20,
                                         before=newest["before"])
            self.assertEqual([r["id"] for r in older["items"]],visible[:-20][::-1]+[initial])
            chosen=[visible[-1],base+2,visible[0]]
            exact=org_agent_history.events(db,f.team.now,applicant,dict(ids=chosen))
            self.assertEqual(set(exact["stamps"]),{str(visible[-1]),str(visible[0])})
            anchors=org_agent_history.anchors(db,f.team.now,f.member,visible[-1],chosen)
            self.assertEqual([r["id"] for r in anchors],[visible[-1],visible[0]])
        self.assertEqual([r["id"] for r in f.client.history(limit=20)["items"]],visible[-20:][::-1])

    def test_signed_replay_cursor_bounds_old_unanswered_group_routes(self):
        from studio import org_replies, org_chat_sources
        from tests.native_signed_checks import advance_identity
        f = self.fixture()
        room = f.room(["coordinator", f.member])
        f.post(room,"Initial conversation.")
        with f.team.db() as db:
            base=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            count=10000
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,'owner','group','Workshop','Synthetic addressed group.',%s)""",
                ((base+i+1,f.team.now) for i in range(count+3)))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((base+i+1,"group:"+str(room)) for i in range(count+3)))
            org_replies._save(db,base+1,f.member,room,None)
            db.executemany("INSERT INTO org_chat_routes(event,member,room) VALUES(%s,%s,%s)",
                ((base+i+1,f.member,room) for i in range(1,count+3)))
            # A newer route is linked to an amended source before the cursor.
            # The cursor only filters candidate roots, not their ancestry.
            org_chat_sources.add(db,f.team.now,"owner",base+2,base+1)
            db.execute("UPDATE org_chat_routes SET question=%s WHERE event=%s AND member=%s",
                       (base+1,base+count+2,f.member))
            db.execute("UPDATE org_chat_routes SET answer=event WHERE event=%s AND member=%s",
                       (base+count+3,f.member))
            who=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()
            after=base+count
            def replay():
                return org_agent_history.events(db,f.team.now,who,dict(after=after,limit=20))
            pending=org_replies.pending
            # Reproduce the previous complete pending scan in the same
            # transaction, including its full visibility and lineage checks.
            def without_cursor(db,now,actor,after,limit,events=None):
                return sorted(pending(db,now,actor=actor,incoming_groups=True,events=events,
                                      committed=True),key=lambda r:r["event"])
            with patch.object(org_replies,"replay_routes",side_effect=without_cursor):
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

    def test_replay_and_inbox_seek_only_the_recipient_open_room_routes(self):
        from studio import org_arrival_mail, org_chat_sources, org_replies, org_shared_work, org_store
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        other=f.act("create_group",title="Unrelated workshop",members=["coordinator"])["group_id"]
        old=f.post(room,"Original addressed request.")
        with f.team.db() as db:
            after=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        current=f.post(room,"Current addressed request.")
        amended=f.post(room,"Updated context.")
        with f.team.db() as db:
            for key in (old,current,amended):
                if not db.execute("SELECT 1 FROM org_chat_routes WHERE event=%s AND member=%s",(key,f.member)).fetchone():
                    org_replies._save(db,key,f.member,room,None)
            org_chat_sources.add(db,f.team.now,"owner",amended,old)
            who=org_store.member(db,f.member)
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()
            def replay():
                return org_agent_history.events(db,f.team.now,applicant,dict(after=after,limit=20))
            def inbox():
                return list(org_arrival_mail._incoming(db,f.team.now,who,applicant,org_shared_work.access(db)))
            pending=org_replies.pending
            def prior(*args,**kwargs):
                kwargs.pop("incoming_groups",None)
                return pending(*args,**kwargs)
            small=[instruction_count(db,reader) for reader in (replay,inbox)]
            self.assertIn(current,[r["id"] for r in small[0][0]["events"]])
            self.assertIn(current,[r["id"] for r in small[1][0]])
            self.assertNotIn(old,[r["id"] for r in small[1][0]])
            start=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                VALUES('owner','group','Unrelated addressed','Other request.',%s)""",
                ((f.team.now,) for _ in range(12000)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT id,%s FROM org_events WHERE id>%s""",(f"group:{other}",start))
            db.execute("""INSERT INTO org_chat_routes(event,member,room)
                SELECT id,'coordinator',%s FROM org_events WHERE id>%s""",(other,start))
            def without_recipient(db,now,actor,after,limit,events=None):
                return sorted(pending(db,now,actor=actor,after=after,events=events,
                                      committed=True),key=lambda r:r["event"])
            with patch.object(org_replies,"pending",side_effect=prior), \
                 patch.object(org_replies,"replay_routes",side_effect=without_recipient):
                baseline=[instruction_count(db,reader) for reader in (replay,inbox)]
            scoped=[instruction_count(db,reader) for reader in (replay,inbox)]
            for (expected,old_work),(actual,new_work),(original,small_work) in zip(baseline,scoped,small):
                self.assertEqual(actual,expected)
                self.assertEqual(actual,original)
                self.assertLess(new_work,small_work+50)
                self.assertGreater(old_work,new_work+1000)
            # Other generic scheduling and return-route readers are untouched.
            self.assertGreater(len(pending(db,f.team.now,actor="coordinator")),12000)
        self.assertEqual(f.client.events(after=after),scoped[0][0])
        self.assertEqual(f.client.inbox()["result"]["messages"],scoped[1][0])

    def test_exact_historical_names_remain_after_unrelated_archive_growth(self):
        from studio import org_store, org_task_threads
        f=self.fixture()
        own=f.dm("My original question?")
        with f.team.db() as db:
            def seed_archived(identity,name,active):
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                    VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',%s,1,%s)""",
                    (identity,f.member,name,active,None if active else 2))
            seed_archived("former-author","Former Author",1)
            prior=org_store.event(db,f.team.now,"former-author","handoff","Report",
                                  "Historical evidence.",peer=f.member)
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='former-author'",(f.team.now,))
            def exact():
                return org_task_threads._messages(db,f.team.now,"owner",[own,prior],history=True)
            before, baseline=instruction_count(db,exact)
            self.assertEqual(set(before),{own,prior})
            self.assertIn("Former Author",before[prior]["title"])
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"archived-{i}",f.member,f"Retired {i}") for i in range(50000)))
            after, archive=instruction_count(db,exact)
            self.assertEqual(after,before)
            self.assertLess(archive,baseline*2+50)
        # The private agent's current peer scope has not been expanded.
        self.assertNotIn(prior,[r["id"] for r in f.client.events(after=0)["events"]])

    def test_sparse_forward_pair_discovery_skips_unrelated_current_seats(self):
        from studio import org_roster, org_store
        from tests.native_pg_metrics import measure_reads
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        group=f.post(room,"Current shared report.")
        dm=f.dm("Current private question?")
        incoming=f.lead.post(f.member,"Current colleague.",operation="sparse-incoming")["result"]["event"]
        outgoing=f.client.post("coordinator","Current answer.",operation="sparse-outgoing")["result"]["event"]
        before=f.client.events(after=outgoing-1)
        idle=f.client.events(after=outgoing)
        self.assertEqual([i["id"] for i in before["events"]],[outgoing])
        self.assertFalse(idle["events"])
        # The callback after a current cursor needs at most one pair even if
        # the roster has thousands of current seats with no conversations.
        with f.team.db() as db:
            db.executemany(org_roster._INSERT,((f"unrelated-{i:05d}","coordinator","studio","staff",
                f"Unrelated {i:05d}","Reviewer","Global","","",f.team.now) for i in range(1000)))
        for analyzed in (False,True):
            if analyzed:
                with f.team.db() as db:
                    db.execute("ANALYZE org_members,org_reading,org_chat_log")
            for position,expected in ((outgoing,idle),(outgoing-1,before)):
                with patch.object(org_agent_history,"_forward_pairs",return_value=None),measure_reads() as old:
                    previous=f.client.events(after=position)
                with patch.object(org_agent_history,"_names",wraps=org_agent_history._names) as names,measure_reads() as current:
                    actual=f.client.events(after=position)
                self.assertEqual((actual,previous),(expected,expected))
                self.assertTrue(names.call_args_list)
                self.assertTrue(all(call.kwargs.get("ids") is not None for call in names.call_args_list))
                self.assertLess(current.blocks,old.blocks)  # same complete signed packet
                print(f"Sparse pair replay {position}, analyzed={analyzed}: {old.blocks} -> {current.blocks} native blocks")
        self.assertEqual([i["id"] for i in f.client.events(after=group-1)["events"]],
                         [group,dm,incoming,outgoing])

        # Genuine dense direct traffic exhausts a small discovery window.
        # A later eligible pair must still appear through a signed cursor,
        # with exact ascending order and no lost/duplicated events.
        recent=[f.dm(f"Independent question {i}?") for i in range(12)]
        late=f.lead.post(f.member,"Later eligible peer.",operation="sparse-late")["result"]["event"]
        hidden=f.dm("Private unrelated message.",actor="coordinator")
        with f.team.db() as db:
            stale=org_store.event(db,f.team.now,"unrelated-00000","handoff","Old member report",
                                  "Former peer.",peer=f.member)
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='unrelated-00000'",(f.team.now,))
        def drain():
            pages=[]
            page=f.client.events(after=outgoing,limit=3)
            while True:
                pages.append(page)
                if not page["more"]:
                    return pages
                self.assertLess(len(pages),10)
                page=f.client.events(cursor=page["cursor"],limit=3)
        with patch.object(org_agent_history,"_forward_pairs",return_value=None):
            expected=drain()
        with patch.object(org_agent_history,"_forward_pairs",wraps=org_agent_history._forward_pairs) as probe:
            actual=drain()
            self.assertGreater(probe.call_count,1)
        self.assertEqual(actual,expected)
        ids=[i["id"] for p in actual for i in p["events"]]
        self.assertEqual(ids,[*recent,late])
        self.assertFalse({hidden,stale}&set(ids))
        self.assertEqual([i["id"] for i in f.client.events(after=recent[-1],limit=20)["events"]],[late])
        # Group-only replay cannot rely on a pair endpoint for its author.
        native=f.client.chat.create("Native report",operation="scope-room")["group_id"]
        coordinator,=f.client.chat.contacts(ids=["coordinator"])["items"]
        invitation=f.client.chat.invite(f.client.chat.get(native),coordinator,operation="scope-invite")["invitation"]
        offer=next(i for i in f.lead.chat.invitations()["items"] if i["id"]==invitation)
        f.lead.chat.accept(offer,operation="scope-accept")
        with f.team.db() as db:
            floor=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
        group_only=f.lead.chat.post(f.lead.chat.get(native),"Current named author.",operation="scope-group")["event_id"]
        with patch.object(org_agent_history,"_forward_pairs",return_value=None):
            expected=f.client.events(after=floor)
        with patch.object(org_agent_history,"_names",wraps=org_agent_history._names) as names:
            actual=f.client.events(after=floor)
        self.assertEqual(actual,expected)
        self.assertEqual([i["id"] for i in actual["events"]],[group_only])
        self.assertEqual(actual["events"][0]["name"],coordinator["name"])
        self.assertTrue(all(call.kwargs.get("ids") is not None for call in names.call_args_list))

    def test_sparse_backward_history_scopes_current_and_former_authors(self):
        from studio import org_chat, org_roster
        from tests.native_pg_metrics import measure_reads
        f=self.fixture()
        actor=f.member
        direct=f.dm("Historic owner question.")
        incoming=f.lead.post(actor,"Historic peer report.",operation="backward-peer")["result"]["event"]
        with f.team.db() as db:
            db.execute(org_roster._INSERT,("former-history","coordinator","studio","staff",
                "Former History","Reviewer","Global","","",f.team.now))
        room=f.act("create_group",title="Former report",members=[actor,"former-history"])["group_id"]
        with f.team.db() as db:
            former=org_chat.post(db,f.team.now,dict(group_id=room,revision=1,body="Historic former report."),
                actor="former-history",passive=True)["event_id"]
        f.act("remove_group",group_id=room,revision=1,members=["former-history"])
        with f.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='former-history'",(f.team.now,))
        hidden=f.dm("Historic hidden question.",actor="coordinator")
        edge=f.dm("Current newer question.")
        options=({"before":edge},{"before":edge,"query":"Historic"})
        expected=[f.client.history(**opts) for opts in options]
        for page in expected:
            self.assertEqual([r["id"] for r in page["items"]],[former,incoming,direct])
            self.assertEqual(page["items"][0]["name"],"Former History")
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"backward-worker-{i:05d}" for i in range(100)]
            db.executemany(org_roster._INSERT,((key,"coordinator" if i==0 else actors[(i-1)//16],
                "studio","manager" if i*16+1<len(actors) else "staff",
                f"Unrelated worker {i}","Reviewer","Global","","",f.team.now)
                for i,key in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((f.team.batch,key,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
                  f.team.now+3600,f.team.now) for i,key in enumerate(actors)))
        for opts,prior in zip(options,expected):
            with patch.object(org_agent_history,"_forward_pairs",return_value=None),measure_reads() as old:
                broad=f.client.history(**opts)
            with patch.object(org_agent_history,"_names",wraps=org_agent_history._names) as names,measure_reads() as scoped:
                actual=f.client.history(**opts)
            self.assertEqual((actual,broad),(prior,prior))
            self.assertTrue(names.call_args_list)
            self.assertTrue(all(call.kwargs.get("ids") is not None for call in names.call_args_list))
            self.assertLess(scoped.blocks,old.blocks)
        # Dense later history must still reach all older authorized sources;
        # the completed endpoint proof is only a discovery optimization.
        recent=[f.dm(f"Current later question {i}.") for i in range(24)]
        late=f.lead.post(actor,"Current late peer.",operation="backward-dense")["result"]["event"]
        def drain():
            pages=[]
            options=dict(limit=8)
            while True:
                page=f.client.history(**options)
                pages.extend(row["id"] for row in page["items"])
                if not page["before"]:
                    return pages
                self.assertLess(len(pages),100)
                options["before"]=page["before"]
        with patch.object(org_agent_history,"_forward_pairs",return_value=None):
            broad=drain()
        self.assertEqual(drain(),broad)
        self.assertEqual(broad,[late,*recent[::-1],edge,former,incoming,direct])
        self.assertNotIn(hidden,broad)

    def test_pair_streams_seek_only_nonempty_current_event_intervals(self):
        from studio import org_chat, org_roster, org_store
        from tests.native_signed_checks import measured, schema, relations
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        group=f.post(room,"Current package group.")
        dm=f.dm("Current private package question.")
        peer=f.lead.post(f.member,"Current peer package.",operation="pair-package")["result"]["event"]
        # The signed recipient remains in its genuine placement. Add a valid
        # wide reporting chart with no pair history in those threads yet.
        with f.team.db() as db:
            db.executemany(org_roster._INSERT,(
                (f"chart-manager-{i}","coordinator",f"Sector {i}","manager",f"Chart Manager {i}",
                 "Reviewer","Global","","",f.team.now) for i in range(6)))
            db.executemany(org_roster._INSERT,(
                (f"chart-peer-{i}",f"chart-manager-{i//15}",f"Sector {i//15}","staff",f"Chart Peer {i}",
                 "Reviewer","Global","","",f.team.now) for i in range(90)))
            db.execute("ANALYZE")

        def snapshot(*, sparse=False, idle=peer):
            with org_store.database(f.team.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()
                checks=(
                    lambda:org_agent_history.events(db,f.team.now,applicant,dict(after=idle,limit=20)),
                    lambda:org_agent_history.events(db,f.team.now,applicant,dict(after=0,limit=2)),
                    lambda:org_agent_history.page(db,f.team.now,f.member,"",limit=20,wire=True),
                    lambda:org_agent_history.page(db,f.team.now,f.member,"package",before=peer,wire=True),
                )
                def all_pairs(db,params,names,indexed):
                    return [org_chat.pair(params["actor"],other) for other in names if other!=params["actor"]]
                def capture(read):
                    queries=[]
                    with measured(db,sql=queries):
                        value=read()
                    return value,len(queries)
                values=[]
                for read in checks:
                    with patch.object(org_agent_history,"_pair_threads",all_pairs), patch.object(org_agent_history,"_forward_pairs",return_value=None):
                        expected,old_queries=capture(read)
                    actual,new_queries=capture(read)
                    self.assertEqual(actual,expected)
                    if sparse:
                        self.assertLess(new_queries,old_queries-80)
                    else:
                        self.assertLessEqual(new_queries,old_queries+2)
                    values.append(actual)
                return values

        small=snapshot(sparse=True)
        self.assertEqual(small[0]["events"],[])
        self.assertEqual([r["id"] for r in small[1]["events"]],[group,dm])
        self.assertEqual([r["id"] for r in small[2]["items"]],[peer,dm,group])
        self.assertEqual([r["id"] for r in small[3]["items"]],[dm,group])
        self.assertEqual(f.client.events(after=peer),small[0])
        self.assertEqual(f.client.history(limit=20),small[2])

        with f.team.db() as db:
            dense=[]
            for i in range(90):
                sender=f"chart-peer-{i}"
                key=db.execute("""INSERT INTO org_events(member_id,peer_id,kind,title,body,created_at)
                    VALUES(%s,%s,'handoff','Package','Current package report',%s) RETURNING id""",
                    (sender,f.member,f.team.now)).fetchone()[0]
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                           (key,org_chat.pair(f.member,sender)))
                dense.append(key)
            db.execute("ANALYZE")
        current=snapshot(idle=dense[-1])
        self.assertEqual(current[0]["events"],[])
        self.assertEqual([r["id"] for r in current[2]["items"]],dense[-20:][::-1])
        self.assertEqual([r["id"] for r in f.client.history(before=current[2]["before"],limit=20)["items"]],
                         dense[-40:-20][::-1])
        with f.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='chart-peer-89'",(f.team.now,))
            db.execute("DROP INDEX org_chat_history")
        # Missing optional restored-image index: no DDL during a pure read,
        # and exactly the same visible dense page minus the retired peer.
        with org_store.database(f.team.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            before_schema=schema(db)
            fallback=org_agent_history.page(db,f.team.now,f.member,"",limit=20,wire=True)
            self.assertEqual([r["id"] for r in fallback["items"]],dense[-21:-1][::-1])
            self.assertEqual(schema(db),before_schema)
            self.assertNotIn("org_chat_history",relations(db,"i"))
        with f.team.db() as db:
            db.execute("CREATE INDEX IF NOT EXISTS org_chat_history ON org_chat_log(thread,event_id)")
        self.assertEqual(f.client.history(limit=20),fallback)
        f.act("remove_group",group_id=room,revision=1,members=[f.member])
        f.act("add_group",group_id=room,revision=2,members=[f.member])
        newest=f.post(room,"Current new stay package.",revision=3)
        self.assertEqual([r["id"] for r in f.client.history(group=str(room))["items"]],[newest])
        self.assertEqual([r["id"] for r in f.client.events(after=dense[-1])["events"]],[newest])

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
    def test_forward_probe_seeks_both_actor_edges_after_a_skewed_history(self):
        from studio import org_roster, org_store
        from tests.native_pg_metrics import measure_reads
        from tests.native_signed_checks import advance_identity
        f=self.fixture()
        f.dm("Current question?")
        with f.team.db() as db:
            db.executemany(org_roster._INSERT,((f"unrelated-{i:05d}","coordinator","studio","staff",
                f"Unrelated {i:05d}","Reviewer","Global","","",f.team.now) for i in range(30)))
            base=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            # Both exact actor indexes have a dense earlier prefix, followed
            # by current unrelated activity. These are not chat-body rows.
            db.execute("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                SELECT %s::bigint+i,CASE WHEN i<=20000 THEN %s ELSE 'coordinator' END,
                    CASE WHEN i<=20000 THEN 'coordinator' WHEN i<=40000 THEN %s ELSE 'unrelated-00000' END,
                    'progress','Update','Synthetic retained report.',%s
                FROM generate_series(1,90000) n(i)""",(base,f.member,f.member,f.team.now))
            advance_identity(db,"org_events")
            db.execute("ANALYZE org_events")
        def nodes(plan):
            yield plan
            for child in plan.get("Plans",()):
                yield from nodes(child)
        with org_store.database(f.team.path) as db:
            names=org_agent_history._names(db)
            params=dict(actor=f.member,after=base+40000,before=2**63-1,batch=20)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            with measure_reads() as reads:
                result=org_agent_history._forward_pairs(db,params,names,len(names)-1)
            self.assertEqual(result,set())
            scans=[n for plan in reads.plans for n in nodes(plan) if n.get("Relation Name")=="org_events"]
            self.assertEqual({n.get("Index Name") for n in scans},{"org_sender","org_recipient"})
            self.assertTrue(all(n.get("Actual Rows")==0 and not n.get("Rows Removed by Filter",0) for n in scans))
            self.assertLessEqual(reads.blocks,32)
            with measure_reads() as dense:
                result=org_agent_history._forward_pairs(db,dict(params,after=0),names,len(names)-1)
            self.assertIsNone(result)  # Full interval is larger than the page window.
            scans=[n for plan in dense.plans for n in nodes(plan) if n.get("Relation Name")=="org_events"]
            self.assertTrue(all(n.get("Actual Rows")<=21 for n in scans))
            print(f"Skewed endpoint seeks: {reads.blocks} idle, {dense.blocks} dense probe native blocks")

    def test_pair_prefilter_ignores_dense_nonpair_history_after_statistics(self):
        from studio import org_chat, org_store
        from tests.native_signed_checks import advance_identity, assert_read_only, measured
        f=self.fixture()
        f.dm("Initial ordinary question.")
        now=f.team.now

        def seek(expected,**bounds):
            with org_store.database(f.team.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                names=org_agent_history._names(db)
                self.assertEqual(set(names),{"owner","coordinator",f.member})
                params=dict(actor=f.member,before=2**63-1)
                params.update(bounds)
                work,queries,relations=[],[],{}
                with measured(db,work=work,sql=queries,relation_work=relations):
                    found=org_agent_history._pair_threads(db,params,names,True)
                self.assertEqual(found,expected)
                self.assertEqual(len(queries),1)
                self.assertEqual(len(work),1)
                assert_read_only(queries)
                if expected:
                    self.assertIn("org_chat_log",relations)
                # At most one matching row per candidate. An archive-wide
                # scan must not pass merely because two large reads agree.
                self.assertLessEqual(relations.get("org_chat_log",0),2)
                self.assertLessEqual(sum(work),16)
        seek([])
        with f.team.db() as db:
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.execute("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                SELECT %s::bigint+i,'owner',CASE WHEN i<=11000 THEN %s ELSE 'coordinator' END,
                       'message','Update','Retained non-pair conversation.',%s
                FROM generate_series(1,61000) n(i)""",(base,f.member,now))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT %s::bigint+i,CASE WHEN i<=11000 THEN %s ELSE 'dm:coordinator' END
                FROM generate_series(1,61000) n(i)""",(base,"dm:"+f.member))
            advance_identity(db,"org_events")
            db.execute("ANALYZE org_chat_log")
        seek([])
        self.assertEqual(f.client.events(after=base+61000)["events"],[])
        peer=f.lead.post(f.member,"Current peer report.",operation="pair-prefilter")["result"]["event"]
        pair=org_chat.pair(f.member,"coordinator")
        seek([pair])
        seek([],before=peer)
        seek([],after=peer)
        self.assertEqual([r["id"] for r in f.client.events(after=base+61000)["events"]],[peer])
        self.assertEqual([r["id"] for r in f.client.history(person="Quinn")["items"]],[peer])
        # Add a dense eligible pair without changing the unrelated history.
        with f.team.db() as db:
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.execute("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                SELECT %s::bigint+i,'coordinator',%s,'handoff','Update','Retained pair report.',%s
                FROM generate_series(1,2499) n(i)""",(base,f.member,f.team.now))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT %s::bigint+i,%s FROM generate_series(1,2499) n(i)""",(base,pair))
            advance_identity(db,"org_events")
            db.execute("ANALYZE org_chat_log")
        seek([pair],after=peer)
        seek([],after=base+2499)
        self.assertEqual([r["id"] for r in f.client.events(after=peer,limit=20)["events"]],
                         list(range(base+1,base+21)))
        self.assertEqual([r["id"] for r in f.client.history(person="Quinn",limit=20)["items"]],
                         list(range(base+2499,base+2479,-1)))


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresReplayScope(ReplayScaleCases,TestCase):
    def fixture(self):
        from tests.native_pg_fixture import reopen_workspace
        f=super().fixture()
        f.team.path=f.team.service.swarm.db_path=reopen_workspace(self,f.team.path)
        return f
