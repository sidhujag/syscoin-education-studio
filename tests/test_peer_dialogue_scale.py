"""Current signed conversation heads stay bounded by threads, not retained posts."""
import os
from unittest import TestCase, skipUnless

from studio import org_chat, org_chat_cleanup, org_peer_dialogue as dialogue, org_store as store
from tests import test_agent_chat as channels
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads,trace_statements,index_exists,advance_fixture_identity,is_pure_read


class Scale(TestCase):
    fixture=channels.Channels
    def setUp(self):
        self.f = setup_fixture(self,self.fixture())

    def read(self, **options):
        f = self.f
        with store.database(f.team.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            request = dict(action="conversations",**options)
            dialogue.read(db,"coordinator",f.team.now,request)
            with measure_reads() as work:
                page=dialogue.read(db,"coordinator",f.team.now,request)
            self.read_plans = tuple(zip((q for q in work.statements if is_pure_read(q)),work.plans))
            return page,work.blocks

    def retained(self, sender, peer, kind, thread, count=4000):
        # Bulk insert ordinary retained events using the same indexed thread
        # mapping as live messages; avoid thousands of signed transport calls.
        with self.f.team.db() as db:
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<%s)
                INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                SELECT %s+i,%s,%s,%s,'Build notes','Packaging history '||i,%s FROM n""",
                (count,base,sender,peer,kind,self.f.team.now))
            db.execute("""INSERT INTO org_chat_log(event_id,thread,inferred)
                SELECT id,%s,0 FROM org_events WHERE id>%s AND id<=%s""",(thread,base,base+count))
            advance_fixture_identity(db,"org_events")
            db.execute("ANALYZE org_events,org_chat_log")

    def test_current_thread_names_and_rooms_ignore_unrelated_retired_history(self):
        f = self.f
        a,b = (f.ids[n] for n in ("Ada","Bob"))
        pair = org_chat.pair(a,b)
        pair_id = f.bob.post(a,"Current packaging pair report.",operation="exact-pair")["result"]["event"]
        room = f.create()
        f.join(room,f.ada,f.bob)
        f.join(room,f.ada,f.lead,"lead")
        group_id = f.ada.chat.post(f.ada.chat.get(room),"Current packaging group report.",operation="exact-group")["event_id"]
        group = "group:"+str(room)
        options = [dict(thread=pair),dict(thread=group),{}]
        small = [self.read(**q) for q in options]
        self.assertEqual([f.lead.work.conversations(**q) for q in options],[r[0] for r in small])
        with f.team.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,personality,
                interests,active,created_at,retired_at) VALUES(%s,%s,'studio','staff',%s,'Former work','Global','','',0,1,2)""",
                ((f"old-peer-{i}","coordinator",f"Former colleague {i}") for i in range(12000)))
            base = db.execute("SELECT max(id) FROM org_chat_groups").fetchone()[0]
            db.executemany("INSERT INTO org_chat_groups(id,title,creator,created_at) VALUES(%s,%s,%s,1)",
                ((base+i+1,f"Unrelated closed room {i}",a) for i in range(12000)))
            advance_fixture_identity(db,"org_chat_groups")
            db.execute("""CREATE TABLE IF NOT EXISTS org_chat_trash(id TEXT PRIMARY KEY,at INTEGER NOT NULL,
                rooms INTEGER NOT NULL,posts INTEGER NOT NULL,originals TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS org_closed_chats(id INTEGER PRIMARY KEY REFERENCES org_chat_groups(id),
                batch TEXT NOT NULL REFERENCES org_chat_trash(id))""")
            db.execute("INSERT INTO org_chat_trash VALUES('unrelated-archive',1,12000,0,'{}')")
            db.executemany("INSERT INTO org_closed_chats VALUES(%s,'unrelated-archive')",
                           ((base+i+1,) for i in range(12000)))
        for q,(before,ticks) in zip(options,small):
            after,work = self.read(**q)
            self.assertEqual(after,before)
            self.assertLessEqual(work,ticks+20)
            self.assertEqual(f.lead.work.conversations(**q),before)
        f.bob.leave()
        self.assertTrue(any(r["id"]==pair_id and r["name"]=="Bob" for r in self.read(thread=pair)[0]["items"]))
        with f.team.db() as db:
            org_chat_cleanup._trash(db,f.team.now,"selected-archive",[room],[group_id],{})
        self.assertEqual(self.read(thread=group)[0]["items"],[])
        self.assertEqual(f.lead.work.conversations(thread=group)["items"],[])
        self.assertEqual(self.read(thread="group:9999999999999999999")[0]["items"],[])
        with self.assertRaises(ValueError):
            f.cam.work.conversations(thread=pair)

    def test_current_room_lookup_reuses_invariant_title_and_closed_checks(self):
        from tests import historical_session_fixture
        f = self.f
        a,b = (f.ids[n] for n in ("Ada","Bob"))
        def create(start, count):
            with f.team.db() as db:
                for i in range(start,start+count):
                    room = org_chat.change(db,f.team.now,dict(action="create_group",title=f"Review room {i}",
                                           members=[a,b]))["group_id"]
                    org_chat.post(db,f.team.now,dict(group_id=room,revision=1,body=f"Packaging pending review {i}."))
        create(0,8)
        initial,work = self.read()
        empty,miss = self.read(query="not present phrase")
        self.assertEqual(f.lead.work.conversations(),initial)
        self.assertEqual(f.lead.work.conversations(query="not present phrase"),empty)
        self.assertLessEqual(work,160)
        self.assertLessEqual(miss,160)
        create(8,92)
        current,work = self.read()
        empty,miss = self.read(query="not present phrase")
        self.assertEqual(f.lead.work.conversations(),current)
        self.assertEqual(f.lead.work.conversations(query="not present phrase"),empty)
        self.assertLessEqual(work,175)
        self.assertLessEqual(miss,980)
        # Empty auxiliary tables are not required for a bounded ordinary
        # review. A genuine native channel without the coordinator's stay
        # and a separate owner-closed room cannot change these 100 heads.
        untouched = f.create(f.cam)
        f.join(untouched,f.cam,f.dan,"unrelated-stay")
        with f.team.db() as db:
            closed = org_chat.change(db,f.team.now,dict(action="create_group",
                    title="Unrelated closed room",members=[a,b]))["group_id"]
            org_chat_cleanup._trash(db,f.team.now,"unrelated-room", [closed],[],{})
            self.assertTrue(db.execute("SELECT 1 FROM org_agent_channels WHERE room=%s",(untouched,)).fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_closed_chats WHERE id=%s",(closed,)).fetchone())
        after_nonempty,work = self.read()
        absent_nonempty,miss = self.read(query="not present phrase")
        self.assertEqual(after_nonempty,current)
        self.assertEqual(absent_nonempty,empty)
        self.assertEqual(f.lead.work.conversations(),current)
        self.assertEqual(f.lead.work.conversations(query="not present phrase"),empty)
        self.assertLessEqual(work,175)
        self.assertLessEqual(miss,980)
        # Historic title-source tables, if installed, still resolve live
        # exact title and held-source state for each selected room.
        with f.team.db() as db:
            if not db.table_exists("org_sessions"):
                historical_session_fixture.install(db,include_workflow=False)
            db.execute("""CREATE TABLE IF NOT EXISTS org_review_events(
                event BIGINT REFERENCES org_events(id),job BIGINT REFERENCES org_sessions(id),
                source BIGINT NOT NULL REFERENCES org_notes(id),PRIMARY KEY(event,job))""")
            db.execute("""CREATE TABLE IF NOT EXISTS org_group_titles(
                room BIGINT REFERENCES org_chat_groups(id),event BIGINT NOT NULL,job BIGINT NOT NULL,
                PRIMARY KEY(room,job),FOREIGN KEY(event,job) REFERENCES org_review_events(event,job))""")
        after,work = self.read()
        absent,miss = self.read(query="not present phrase")
        self.assertEqual(after,current)
        self.assertEqual(absent,empty)
        self.assertLessEqual(work,210)
        self.assertLessEqual(miss,1140)

    def test_short_index_seeks_exact_eligible_heads(self):
        f = self.f
        a,b,c,d = (f.ids[n] for n in ("Ada","Bob","Cam","Dan"))
        pair,quiet = org_chat.pair(a,b),org_chat.pair(c,d)
        room = f.create()
        ref = "group:"+str(room)
        f.join(room,f.ada,f.bob)
        prejoin = f.ada.chat.post(f.ada.chat.get(room),"Private packaging before coordinator joined.",
                                  operation="prejoin")["event_id"]
        f.join(room,f.ada,f.lead,"lead")
        hidden_room = f.create(f.cam)
        f.join(hidden_room,f.cam,f.dan,"hidden-invite")
        f.cam.chat.post(f.cam.chat.get(hidden_room),"Packaging in another closed audience.",operation="hidden")
        # Compare retained history at two indexed sizes; adding the first
        # tree level to an almost empty log is unrelated to head scanning.
        self.retained(d,c,"handoff",quiet,count=1024)
        self.retained(a,None,"group",ref,count=1024)
        self.retained(b,a,"handoff",pair,count=1024)
        self.retained("owner",a,"message","dm:"+a,count=1024)
        f.dan.post(c,"Packaging quiet team report.",operation="quiet-first")
        f.ada.chat.post(f.ada.chat.get(room),"Packaging visible group report.",operation="visible-first")
        pair_first = f.bob.post(a,"Packaging current pair report.",operation="pair-first")["result"]["event"]
        small,small_work = self.read()
        self.assertEqual({item["thread"] for item in small["items"]},{pair,quiet,ref})

        # Archive growth and additional current rejected heads are independent
        # costs. Match both situations before and after growing retained history.
        def invalid_heads():
            with f.team.db() as db:
                store.event(db,f.team.now+1,b,"handoff","Future","Packaging next day.",peer=a)
                inferred = store.event(db,f.team.now,b,"handoff","Old inference","Packaging unconfirmed.",peer=a)
                db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
                hidden = store.event(db,f.team.now,a,"group","Release discussion","Packaging prejoin branch.",
                                     reply_to=prejoin)
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(hidden,ref))
            return hidden

        invalid_heads()
        small_adversarial,small_adversarial_work = self.read()
        self.assertEqual(small_adversarial,small)

        self.retained(d,c,"handoff",quiet)
        quiet_id = f.dan.post(c,"Packaging quiet team's last report.",operation="quiet-last")["result"]["event"]
        self.retained(a,None,"group",ref)
        visible = f.ada.chat.post(f.ada.chat.get(room),"Packaging shared result.",operation="visible-last")["event_id"]
        self.retained(b,a,"handoff",pair)
        latest = f.bob.post(a,"Packaging pair result.",operation="pair-last")["result"]["event"]
        self.retained("owner",a,"message","dm:"+a)
        def bounded_heads():
            visits={"org_chat_log":0,"org_events":0}
            def visit(node):
                if node.get("Relation Name") in visits and "Scan" in node["Node Type"]:
                    visits[node["Relation Name"]]+=node.get("Actual Loops",0)*sum(
                        node.get(k,0) for k in ("Actual Rows","Rows Removed by Filter","Rows Removed by Index Recheck"))
                for child in node.get("Plans",()):
                    visit(child)
            for query,plan in self.read_plans:
                if query.startswith("WITH RECURSIVE threads") or query.startswith("SELECT l.event_id,e.id,e.member_id"):
                    visit(plan)
            # Four candidate threads, two raw keys per eligible thread and
            # at most two extra exact event projections. No retained scan.
            self.assertGreater(visits["org_chat_log"],0)
            self.assertGreater(visits["org_events"],0)
            self.assertLessEqual(visits["org_chat_log"],12,visits)
            self.assertLessEqual(visits["org_events"],5,visits)
        dense_clean,clean_work = self.read()
        bounded_heads()
        self.assertEqual([i["id"] for i in dense_clean["items"]],[latest,visible,quiet_id])
        self.assertEqual(dense_clean["before"],0)
        self.assertLess(clean_work,small_work+30)

        hidden = invalid_heads()
        page,work = self.read()
        bounded_heads()
        self.assertEqual(page,dense_clean)
        self.assertEqual([i["id"] for i in page["items"]],[latest,visible,quiet_id])
        self.assertEqual(page["before"],0)
        print("MATCHED_DIALOGUE_WORK",small_work,clean_work,small_adversarial_work,work,flush=True)
        self.assertLess(work,small_adversarial_work+30)
        self.assertEqual([i["id"] for i in self.read(before=latest)[0]["items"]],[visible,quiet_id])
        self.assertEqual(self.read(query="PACKAGING")[0],page)
        self.assertEqual(self.read(query="not in any observation")[0]["items"],[])
        self.assertEqual([i["id"] for i in self.read(query="current pair report")[0]["items"]],[pair_first])
        self.assertEqual(self.read(query="current pair report",before=pair_first)[0]["items"],[])
        self.assertEqual(self.read(thread=pair)[0]["items"][0]["id"],latest)
        self.assertEqual(f.lead.work.conversations(),page)
        with self.assertRaises(ValueError):
            f.bob.work.conversations()

        # A held current head has to fall back within the same thread without
        # widening the audience or reviving a hidden prior branch.
        with f.team.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(visible,f.team.now+60))
        held,_ = self.read()
        self.assertEqual({i["thread"] for i in held["items"]},{pair,quiet,ref})
        self.assertNotIn(visible,[i["id"] for i in held["items"]])
        self.assertNotIn(hidden,[i["id"] for i in held["items"]])
        with f.team.db() as db:
            db.execute("DELETE FROM org_held_events WHERE event_id=%s",(visible,))
        f.lead.chat.leave(f.lead.chat.get(room),operation="leave")
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[latest,quiet_id])
        f.join(room,f.ada,f.lead,"lead-rejoin")
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[latest,quiet_id])
        visible = f.ada.chat.post(f.ada.chat.get(room),"Packaging new shared result.",operation="after-rejoin")["event_id"]
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[visible,latest,quiet_id])
        with f.team.db() as db:
            # More than one page of normal owner-created shared groups uses
            # the ordinary event-order scan and the same before cursor.
            extra = []
            for i in range(6):
                group = org_chat.change(db,f.team.now,dict(action="create_group",title=f"Review {i}",
                                            members=[a,b]))["group_id"]
                extra.append(org_chat.post(db,f.team.now,dict(group_id=group,revision=1,
                                            body=f"Packaging extra review {i}."))["event_id"])
        full,_ = self.read()
        self.assertEqual([i["id"] for i in full["items"]],[*reversed(extra),visible,latest])
        self.assertEqual(full["before"],latest)
        older,older_work = self.read(before=full["before"])
        self.assertEqual([i["id"] for i in older["items"]],[quiet_id])
        self.assertEqual(older["before"],0)
        # Nine thread heads need roughly three times the three-thread read,
        # not every retained post in those threads on the final page.
        self.assertLess(older_work,clean_work*4)


    def test_native_stay_cutoff_bounds_exact_room_and_short_thread_views(self):
        f = self.f
        room = f.create()
        ref = f"group:{room}"
        f.join(room,f.ada,f.bob)
        first = f.ada.chat.post(f.ada.chat.get(room),"Old private packaging result.",
                                operation="native-prior")["event_id"]
        options = [dict(thread=ref),dict(thread=ref,query="packaging"),{},dict(query="packaging")]
        small = [self.read(**q) for q in options]
        self.assertTrue(all(not page["items"] for page,_ in small))
        for _ in range(3):
            self.retained(f.ids["Ada"],None,"group",ref)
        for q,(before,ticks) in zip(options,small):
            result,work = self.read(**q)
            self.assertEqual(result,before)
            self.assertLessEqual(work,ticks+20)
            self.assertEqual(f.lead.work.conversations(**q),result)

        f.join(room,f.ada,f.lead,"native-join")
        visible = f.ada.chat.post(f.ada.chat.get(room),"Current packaging result.",
                                  operation="native-visible")["event_id"]
        with f.team.db() as db:
            hidden = store.event(db,f.team.now,f.ids["Ada"],"group","Release discussion",
                                 "Packaging hidden parent",reply_to=first)
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(hidden,ref))
        for q in options:
            result,work = self.read(**q)
            self.assertEqual([item["id"] for item in result["items"]],[visible])
            self.assertLess(work,220)
            self.assertEqual(f.lead.work.conversations(**q),result)
        for q in (dict(thread=ref,query="not present"),dict(query="not present"),dict(thread=ref,before=visible)):
            result,work = self.read(**q)
            self.assertEqual(result["items"],[])
            self.assertLess(work,220)
            self.assertEqual(f.lead.work.conversations(**q),result)
        with f.team.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(visible,f.team.now+60))
        for q in options:
            self.assertEqual(self.read(**q)[0]["items"],[])
        f.lead.chat.leave(f.lead.chat.get(room),operation="native-leave")
        for q in options:
            result,work=self.read(**q)
            self.assertEqual(result["items"],[])
            self.assertLess(work,80)
        f.join(room,f.ada,f.lead,"native-rejoin")
        for q in options:
            result,work=self.read(**q)
            self.assertEqual(result["items"],[])
            self.assertLess(work,80)
        fresh = f.ada.chat.post(f.ada.chat.get(room),"Packaging after rejoin.",
                                operation="native-rejoined")["event_id"]
        for q in options:
            result,work=self.read(**q)
            self.assertEqual([item["id"] for item in result["items"]],[fresh])
            self.assertLess(work,220)
            self.assertEqual(f.lead.work.conversations(**q),result)
        with f.team.db() as db:
            # Restored indexless images preserve the exact reader contract.
            requests=[dict(action="conversations",**q) for q in options]
            expected=[dialogue.read(db,"coordinator",f.team.now,q) for q in requests]
            db.execute("SAVEPOINT legacy")
            db.execute("DROP INDEX org_chat_history")
            db.execute("DROP INDEX org_chat_thread_keys")
            self.assertEqual([dialogue.read(db,"coordinator",f.team.now,q) for q in requests],expected)
            self.assertFalse(index_exists(db,"org_chat_history"))
            self.assertFalse(index_exists(db,"org_chat_thread_keys"))
            db.execute("ROLLBACK TO legacy")
            db.execute("RELEASE legacy")
            org_chat_cleanup._trash(db,f.team.now,"native-cutoff-archive",[room],[fresh],{})
        for q in options:
            result,work=self.read(**q)
            self.assertEqual(result["items"],[])
            self.assertLess(work,220)
            self.assertEqual(f.lead.work.conversations(**q),result)

    def test_current_human_author_names_are_resolved_once_per_search(self):
        from unittest.mock import patch
        from studio import org_people, org_people_chat, org_replies
        f = self.f
        room = f.create()
        thread = f"group:{room}"

        def revision(db):
            return db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]

        def add(db, name, email):
            return org_people.change(db,f.team.now,dict(action="add",group_id=room,revision=revision(db),
                name=name,email=email),owner="owner@example.org")["id"]

        def post(db, actor, index, message):
            return org_people_chat.post(db,f.team.now,actor,dict(group_id=room,revision=revision(db),
                request_id=f"human-report-{index}",body=message))["event_id"]

        with f.team.db() as db:
            first=add(db,"Pat Person","pat@example.org")
            second=add(db,"Ren Lane","ren@example.org")
            earlier=post(db,first,"earlier","Cedar reading before the coordinator joined.")
        f.join(room,f.ada,f.lead,"current-lead")
        expected={}
        with f.team.db() as db:
            for i in range(120):
                actor,name=(first,"Pat Person") if i%3 else (second,"Ren Lane")
                body=f"{'Cedar result' if i%11==0 else 'Packaging progress'} {i}."
                event=post(db,actor,i,body)
                expected[event]=(actor,name,body)
        latest=f.ada.chat.post(f.ada.chat.get(room),"Current signed agent observation.",operation="agent-observation")["event_id"]
        expected[latest]=(f.ids["Ada"],"Ada","Current signed agent observation.")

        def read(**options):
            with store.database(f.team.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                with trace_statements() as statements, patch.object(org_people,"names",wraps=org_people.names) as names, \
                        patch.object(org_replies,"visible_parent",wraps=org_replies.visible_parent) as ancestry:
                    page=dialogue.read(db,"coordinator",f.team.now,dict(action="conversations",thread=thread,**options))
                work=sum("SELECT id,name FROM org_people" in q for q in statements)
                checks={call.args[3] for call in ancestry.call_args_list}
                # Ancestry itself can resolve a complete author set; count only
                # this reader's single-author display lookup, not its guards.
                direct=sum(type(call.args[1]) is list for call in names.call_args_list)
                self.assertGreaterEqual(work,direct)
            self.assertEqual(page,f.lead.work.conversations(thread=thread,**options))
            self.assertNotIn(earlier,[i["id"] for i in page["items"]])
            print("HUMAN_DISPLAY_READ",options,"display",direct,"name_sql",work,flush=True)
            return page,direct,checks

        small,work,checks=read()
        self.assertEqual([item["id"] for item in small["items"]],sorted(expected,reverse=True)[:8])
        self.assertTrue({i["id"] for i in small["items"]}<=checks)
        absent,miss,checks=read(query="unspecified distinct phrase")
        self.assertEqual(absent["items"],[])
        self.assertFalse(checks)
        first_page,one,checks=read(query="Cedar result")
        next_page,two,older_checks=read(query="Cedar result",before=first_page["before"])
        rows=first_page["items"]+next_page["items"]
        wanted=[i for i in sorted(expected,reverse=True) if "Cedar result" in expected[i][2]]
        self.assertEqual([item["id"] for item in rows],wanted)
        self.assertTrue(set(wanted)<=checks|older_checks)
        for item in small["items"]+rows:
            self.assertEqual((item["sender"],item["name"],item["text"]),expected[item["id"]])
        self.assertEqual(next_page["before"],0)
        print("HUMAN_DISPLAY_LOOKUPS",work,miss,one,two,flush=True)
        self.assertLessEqual(max(work,miss,one,two),2)

        with f.team.db() as db:
            org_people.change(db,f.team.now,dict(action="remove",group_id=room,revision=revision(db),
                id=first),owner="owner@example.org")
            renamed=add(db,"Pat Reader","pat@example.org")
            new=post(db,renamed,"renamed","Cedar result from a new stay.")
        self.assertNotEqual(first,renamed)
        current,work,checks=read(query="Cedar result")
        self.assertEqual((current["items"][0]["id"],current["items"][0]["name"]),(new,"Pat Reader"))
        self.assertTrue(any(item["sender"]==first and item["name"]=="Pat Person" for item in current["items"]))
        self.assertTrue({i["id"] for i in current["items"]}<=checks)
        self.assertLessEqual(work,3)
        with store.database(f.team.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
