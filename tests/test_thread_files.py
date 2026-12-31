"""Synthetic owner history, using the same document and metadata readers as chat."""
from tests import shared_receipt_fixture as archived
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import cloud_briefing, cloud_thread_files as library
from studio import org_chat, org_chat_cleanup, org_knowledge, org_store as store, org_voice_followup, org_work
from tests import historical_workspace_fixture as runtime
from tests.native_pg_metrics import measure_reads
from tests.native_signed_checks import assert_read_only


class ThreadFiles(TestCase):
    def setUp(self):
        f = self.f = runtime.History()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def page(self, thread="dm:engineering", category="links", before=0, *, swarm=None):
        return library.read(swarm or self.f.swarm, self.f.now, thread, category, before)

    def messages(self, texts):
        with store.database(self.f.path, write=True) as db:
            return [store.event(db, self.f.now, "owner", "message", "Question", body,
                                peer="engineering", notify=True) for body in texts]

    def hosted(self, files):
        # Synthetic native media rows; the real reader sees metadata only,
        # not these deliberately recognizable preview bytes.
        positions={}
        with self.f.path.pool.connection() as pg:
            for event, _, mime, size in files:
                slot=positions.get(event,0)
                positions[event]=slot+1
                pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                    VALUES(%s,%s,%s,%s,%s,%s)""",(uuid4(),mime,size,b"synthetic-private-preview",event,slot))
        return self.f.swarm

    def attach(self, previous=0):
        with store.database(self.f.path, write=True) as db:
            who = store.member(db, "engineering")
            spec = org_work.prepare(dict(runtime.BRIEF, fixture="", revision_of=previous), None)
            work = org_work.save(db, self.f.now, who, spec, [])
            note = dict(to="owner", subject="Review", body=f"Attached guide {work}.", attach_work=-1)
            event = archived.owner_update(db, self.f.now, who, {}, note, work)
            self.assertIsNotNone(event)
            return event, work

    def test_visible_urls_are_distinct_and_keep_balanced_paths(self):
        body = ("[details](https://a.test/wiki/Title_(part)). "
                "«HTTPS://b.test:8080/c?a=x&b=y#part» "
                "http://[::1]/ok! https://a.test/wiki/Title_(part) "
                "<https://例子.test/紹介> https://d.test/query?q=[test]].")
        key = self.f.ask("engineering", body)
        self.assertEqual(self.page(), dict(thread="dm:engineering", category="links", before=0,
            items=[dict(id=key, member_id="owner", created_at=self.f.now, links=[
                "https://a.test/wiki/Title_(part)", "HTTPS://b.test:8080/c?a=x&b=y#part",
                "http://[::1]/ok", "https://例子.test/紹介", "https://d.test/query?q=[test]"])]))

    def test_prose_links_match_chat_and_respect_explicit_destinations(self):
        root = "https://example.invalid/lesson"
        links = [root + "/" + str(i) for i in range(4)]
        exact = [root + "?q=ماذا" + mark for mark in "،؛؟۔.)"]
        body = "راجع " + " ثم ".join(url + mark for url, mark in zip(links, "،؛؟۔"))
        body += " " + " ".join("<" + url + ">،" for url in exact)
        body += " " + root + "/أ،ب " + root + "/%D8%9F <" + root + "؟"
        self.f.ask("engineering", body)
        self.assertEqual(self.page()["items"][0]["links"],
                         links + exact + [root + "/أ،ب", root + "/%D8%9F", root])

    def test_reject_non_web_malformed_overlong_and_account_urls(self):
        self.messages(["javascript:bad mailto:a@b.test ftp://x.test http:///bad http://[oops "
                       "https://a:b@x.test/ https://x.test:70000 https://x.test:abc "
                       "https://a.test\\@b.test https://b.test/p\u202eq https://a%20b.test "
                       "nothttps://x.test https://user@example.test",
                       "https://big.test/" + "x"*2048])
        self.assertEqual(self.page()["items"], [])

    def test_sparse_history_pages_and_continuation_during_new_messages(self):
        old, = self.messages(["First https://a.test"])
        self.messages(["No attachments"] * (library._SCAN + 1))
        self.f.restart()
        page = self.page()
        self.assertEqual(page["items"], [])
        self.assertGreater(page["before"], old)
        self.f.ask("engineering", "A newer one https://b.test")
        older = self.page(before=page["before"])
        self.assertEqual([r["id"] for r in older["items"]], [old])
        self.assertEqual(older["before"], 0)

    def test_dense_history_is_exhaustive_without_quoting_or_reading(self):
        ids = self.messages([f"See https://e.test/{i}" for i in range(3 * library._PAGE + 1)])
        with store.database(self.f.path, write=True) as db:
            store.event(db, self.f.now, "owner", "message", "https://title.test", "Repeat?",
                        peer="engineering", reply_to=ids[0])
        before, seen = 0, []
        while True:
            page = self.page(before=before)
            self.assertLessEqual(len(page["items"]), library._PAGE)
            seen.extend(item["id"] for item in page["items"])
            before = page["before"]
            if not before:
                break
            self.assertLessEqual(before, seen[-1])
        self.assertEqual(seen, ids[::-1])
        self.assertEqual(self.f.one("SELECT sum(unread) FROM org_events")[0], len(ids))
        self.assertEqual(self.f.rows("SELECT * FROM org_chat_seen"), [])

    def test_pair_group_dm_and_trash_are_separate(self):
        self.f.ask("rpc", "Private https://dm.test")
        with store.database(self.f.path, write=True) as db:
            pair = store.event(db, self.f.now, "rpc", "handoff", "Tip", "Go to https://pair.test",
                               peer="engineering", notify=True)
            group = org_chat.change(db, self.f.now, dict(action="create_group", title="Pilot",
                                     members=["rpc", "engineering"]))["group_id"]
            post = org_chat.post(db, self.f.now, dict(group_id=group, revision=1,
                                 body="Visit https://group.test"), actor="rpc")["event_id"]
        key = f"group:{group}"
        cursors = [tuple(r) for r in self.f.rows("SELECT * FROM org_chat_members")]
        self.assertEqual([r["id"] for r in self.page(key)["items"]], [post])
        self.assertEqual(self.page("pair:engineering:rpc")["items"], [
            dict(id=pair, created_at=self.f.now, member_id="rpc", links=["https://pair.test"])])
        self.assertEqual(self.page("dm:rpc")["items"][0]["links"], ["https://dm.test"])
        self.assertEqual(cursors, [tuple(r) for r in self.f.rows("SELECT * FROM org_chat_members")])
        with store.database(self.f.path, write=True) as db:
            org_chat_cleanup._trash(db, self.f.now, "gone", [group], [pair, post], {})
        self.assertEqual(self.page("pair:engineering:rpc")["items"], [])
        with self.assertRaises(store.Conflict):
            self.page(key)
        with self.assertRaises(ValueError):
            self.page("trash:"+key)

    def test_original_media_metadata_only_beyond_first_page(self):
        key, removed = self.messages(["Clips", "Removed"])
        swarm = self.hosted([(key, "a", "image/png", 100), (key, "b", "video/mp4", 200),
                             (removed, "c", "audio/wav", 0)])
        page = cloud_briefing.conversation(swarm, "dm:engineering", None)
        media = next(i["media"] for i in page["items"] if i["id"] == key)
        self.assertEqual([(item["mime"],item["size"]) for item in media],
                         [("image/png",100),("video/mp4",200)])
        self.assertTrue(all(set(item)=={"id","mime","size"} for item in media))
        self.assertNotIn("synthetic-private-preview",str(media))
        self.messages(["Plain"] * (org_chat.PAGE+2))
        self.assertEqual(self.page(category="media", swarm=swarm)["items"],
                         [dict(id=key, member_id="owner", created_at=self.f.now, media=media)])
        self.assertEqual(self.page(category="media")["items"],
                         [dict(id=key,member_id="owner",created_at=self.f.now,media=media)])

    def test_history_omits_simulated_and_inferred_rows(self):
        ids = self.messages(["See https://e.test"] * 3)
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)", ids[0])
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)", ids[1])
        self.f.update("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s", ids[2])
        swarm = self.hosted([(eid, "a", "image/png", 99) for eid in ids])
        for category in ("links", "media"):
            self.assertEqual(self.page(category=category, swarm=swarm)["items"], [])

    def test_attached_files_are_exact_and_current(self):
        event, work = self.attach()
        self.messages(["Plain"] * (org_chat.PAGE + 2))
        self.assertEqual(self.page(category="files")["items"], [
            dict(id=event, member_id="engineering", created_at=self.f.now,
                 work=dict(id=work, title=runtime.BRIEF["title"], version=1))])
        latest, revision = self.attach(work)
        self.f.restart()
        with self.assertRaises(store.Conflict):
            cloud_briefing.details(self.f.swarm, f"update:{event}", self.f.now)
        details = cloud_briefing.details(self.f.swarm, f"update:{latest}", self.f.now)
        self.assertEqual(details["work"]["id"], revision)
        self.assertEqual(self.page(category="files")["items"], [
            dict(id=latest, member_id="engineering", created_at=self.f.now,
                 work=dict(id=revision, title=runtime.BRIEF["title"], version=2))])
        self.f.update("INSERT INTO org_simulated_work VALUES(%s)", revision)
        self.assertEqual(self.page(category="files")["items"], [])



    def test_files_shelf_checks_only_the_visible_lookahead(self):
        self.assertEqual(self.page(category="files")["items"], [])
        brief, brief_work = self.attach()
        title = "Synthetic design"
        records = []
        with store.database(self.f.path, write=True) as db:
            who = store.member(db, "engineering")
            spec = dict(kind="design", title=title, body="Two local scenarios", revision_of=0,
                        code="", fixture="")
            template = org_work.save(db, self.f.now, who, org_work.prepare(spec, {}), [])
            # Fictional retained revisions with the same valid ordinary design data
            # and distinct native work IDs. Only the local attachment reader runs.
            for _ in range(library._SCAN):
                work = db.execute("""INSERT INTO org_work(member_id,version,created_at,kind,title,body,
                        reader,source_code,ok,sources)
                    SELECT member_id,1,created_at,kind,title,body,reader,source_code,ok,sources
                    FROM org_work WHERE id=%s RETURNING id""", (template,)).fetchone()[0]
                db.execute("UPDATE org_work SET root=id WHERE id=%s", (work,))
                event = archived.owner_update(db, self.f.now, who, {}, dict(to="owner", subject="Review",
                    body="Local example", attach_work=-1), work)
                records.append((event,work))

        def entry(event, work, title):
            return dict(id=event, member_id="engineering", created_at=self.f.now,
                        work=dict(id=work,title=title,version=1))
        expected = [entry(e,w,title) for e,w in reversed(records)] + [entry(brief,brief_work,runtime.BRIEF["title"])]
        def read(before=0):
            revision = self.f.path.revision()
            selected=[]
            original=cloud_briefing._update_work
            def measured(*args,**kwargs):
                result=original(*args,**kwargs)
                selected.append((kwargs.get("limit"),len(result)))
                return result
            with patch.object(cloud_briefing,"_update_work",side_effect=measured), measure_reads() as metric:
                page = self.page(category="files", before=before)
            assert_read_only(metric.statements)
            self.assertEqual(self.f.path.revision(), revision)
            self.assertEqual(len(selected),1)
            self.assertEqual(selected[0][0],library._PAGE+1)
            return page, selected[0][1], len(metric.statements), metric.blocks

        size = library._PAGE
        page, checks, statements, blocks = read()
        self.assertEqual(page, dict(thread="dm:engineering", category="files", before=expected[size-1]["id"],
                                    items=expected[:size]))
        print("Files shelf native selected lookahead",dict(checks=checks,statements=statements,blocks=blocks),flush=True)
        self.assertEqual(checks, size+1)
        self.assertLessEqual(statements, 75)
        next_page, checks, _, _ = read(page["before"])
        self.assertEqual(next_page["items"], expected[size:2*size])
        self.assertEqual(checks, size+1)
        # Unexamined later rows are not described as unavailable.
        with store.database(self.f.path) as db:
            items = [dict(id=m["id"]) for m in expected]
            cloud_briefing.update_attachments(db,self.f.now,items,limit=size+1)
        self.assertEqual(sum(bool(m.get("work")) for m in items),size+1)
        self.assertTrue(all(set(m)=={"id"} for m in items[size+1:]))
        # The generic conversation and detail readers must not use a shelf cap.
        chat = cloud_briefing.conversation(self.f.swarm,"dm:engineering",None)
        self.assertEqual({m["id"] for m in chat["items"] if m.get("work")},
                         {m["id"] for m in expected[:org_chat.PAGE]})
        older = cloud_briefing.details(self.f.swarm,f"update:{records[0][0]}",self.f.now)
        self.assertEqual(older["work"]["id"],records[0][1])

        # Keep exact generic held-message and active historical source
        # exclusions, plus simulated/inferred/superseded attachments below.
        excluded = set()
        with store.database(self.f.path, write=True) as db:
            db.execute("""CREATE TABLE org_voice_followups(note BIGINT PRIMARY KEY REFERENCES org_notes(id),
                       message BIGINT NOT NULL REFERENCES org_events(id), "grant" TEXT NOT NULL,
                       answer BIGINT REFERENCES org_events(id))""")
            for i,(event,work) in enumerate(records[-12::3]):
                note=org_knowledge.remember(db,sector="engineering",member_id="engineering",kind="note",
                    title=f"Historical call {i}",body="A local archived question.",source="Call",now=self.f.now)
                owner=store.event(db,self.f.now,"owner","message",org_voice_followup.SUBJECT,
                    f"Earlier question {i}.",peer="engineering",notify=True)
                db.execute("INSERT INTO org_voice_followups VALUES(%s,%s,'past',%s)",(note,owner,event))
                db.execute("INSERT INTO org_chat_answers VALUES(%s,%s)",(event,owner))
                if i:
                    self.assertTrue(org_knowledge.withdraw(db,note,now=self.f.now))
                    excluded.add(event)
            for index, sql, column in ((-11,"INSERT INTO org_simulated_events VALUES(%s)",0),
                (-8,"INSERT INTO org_simulated_work VALUES(%s)",1),
                (-5,"UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",0)):
                db.execute(sql,(records[index][column],))
                excluded.add(records[index][0])
            event,work = records[-2]
            db.execute("""INSERT INTO org_work(member_id,root,version,created_at,kind,title,body,reader,
                source_code,ok,sources) SELECT member_id,root,2,created_at+1,kind,title,body,reader,
                source_code,ok,sources FROM org_work WHERE id=%s""",(work,))
            excluded.add(event)
        expected = [item for item in expected if item["id"] not in excluded]
        mixed, checks, _, _ = read()
        self.assertEqual(mixed["items"],expected[:size])
        self.assertEqual(mixed["before"],expected[size-1]["id"])
        self.assertEqual(checks,size+1) # actual held messages excluded before bounded projection
        before, seen = 0, []
        while True:
            page = self.page(category="files",before=before)
            seen.extend(page["items"])
            before = page["before"]
            if not before:
                break
        self.assertEqual(seen,expected)
        for event, _ in records[-9::3]:
            with self.assertRaises(store.Conflict):
                cloud_briefing.details(self.f.swarm,f"update:{event}",self.f.now)
        self.messages(["Plain local history"]*(library._SCAN+1))
        sparse, checks, _, _ = read()
        self.assertEqual(sparse["items"],[])
        self.assertEqual(checks,0)
        self.assertGreater(sparse["before"],expected[0]["id"])
        self.f.restart()
        self.assertEqual(self.page(category="files",before=sparse["before"])["items"],expected[:size])

    def test_invalid_selectors_rejected(self):
        for thread in ("", "trash:dm:engineering", "dm:Engineering", "pair:rpc:engineering",
                       "pair:rpc:rpc", "group:01", "dm:rpc:engineering", None, []):
            with self.subTest(thread=thread), self.assertRaises(ValueError):
                self.page(thread)
        for category in ("", "work", "file", None, []):
            with self.subTest(category=category), self.assertRaises(ValueError):
                self.page(category=category)
        for cursor in (-1, True, None, "3", 2**63):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                self.page(before=cursor)
