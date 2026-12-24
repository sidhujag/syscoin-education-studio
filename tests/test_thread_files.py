"""Synthetic owner history, using the same document and metadata readers as chat."""
from contextlib import nullcontext
from types import SimpleNamespace
from tests import historical_hosted_receipts as archived
from unittest import TestCase

from studio import cloud_briefing, cloud_thread_files as library
from studio import org_chat, org_chat_cleanup, org_store as store, org_work
from tests import historical_workspace_fixture as runtime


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
        # Only the metadata SELECT is available. No object bytes or network access.
        def execute(sql, bindings):
            self.assertEqual(" ".join(sql.split()), "SELECT event_id,id,mime,size FROM studio_media "
                             "WHERE size>0 AND event_id=ANY(%s) ORDER BY event_id,position")
            selected, = bindings
            self.assertLessEqual(len(selected), library._SCAN)
            return [row for row in files if row[0] in selected and row[3] > 0]

        def database(*, write):
            self.assertFalse(write)
            return store.database(self.f.path)
        pool = SimpleNamespace(connection=lambda: nullcontext(SimpleNamespace(execute=execute)))
        return SimpleNamespace(db_path=SimpleNamespace(org_database=database, pool=pool))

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
        from tests.legacy_media_fixture import SCHEMA
        key, removed = self.messages(["Clips", "Removed"])
        with store.database(self.f.path, write=True) as db:
            db.execute(SCHEMA)
            db.execute("""INSERT INTO org_clip_access(event,actor,attachment,model,route,expires,receipt)
                         VALUES(?,'engineering','b','private-model',1,?,?)""",
                       (key, self.f.now+60, store.compact(dict(state="completed", tokens=20))))
        swarm = self.hosted([(key, "a", "image/png", 100), (key, "b", "video/mp4", 200),
                             (removed, "c", "audio/wav", 0)])
        page = cloud_briefing.conversation(swarm, "dm:engineering", None)
        media = next(i["media"] for i in page["items"] if i["id"] == key)
        self.assertEqual(media[1]["analysis"], [dict(actor="engineering", state="completed", tokens=20)])
        self.messages(["Plain"] * (org_chat.PAGE+2))
        self.assertEqual(self.page(category="media", swarm=swarm)["items"],
                         [dict(id=key, member_id="owner", created_at=self.f.now, media=media)])
        self.assertEqual(self.page(category="media")["items"], [])

    def test_history_omits_held_simulated_and_inferred_rows(self):
        ids = self.messages(["See https://e.test"] * 3)
        self.f.update("INSERT INTO org_held_events VALUES(?,?)", ids[0], self.f.now+15)
        self.f.update("INSERT INTO org_simulated_events VALUES(?)", ids[1])
        self.f.update("UPDATE org_chat_log SET inferred=1 WHERE event_id=?", ids[2])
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
        self.f.update("INSERT INTO org_simulated_work VALUES(?)", revision)
        self.assertEqual(self.page(category="files")["items"], [])

    def test_corrected_evidence_removes_attachments_on_next_read(self):
        from studio import org_capacity, org_knowledge, org_review_links
        from tests import test_org_quality as quality
        event, _ = self.attach()
        link = self.f.ask("engineering", "Check https://copy.test")
        swarm = self.hosted([(event, "a", "image/png", 99)])
        with store.database(self.f.path, write=True) as db:
            q = quality.Quality()
            org_capacity.start(db, 2, self.f.now, deployment="", ceiling=2)
            q.configure(db, self.f.swarm.org_api_model)
            q.boss = store.member(db, quality.AUTHOR)["parent_id"]
            job = q.launch(db)
            note = q.finish(db, job)
            self.assertEqual(q.review(db, quality.vote(job)), "met")
            org_review_links.bind(db, event, {job})
            org_review_links.bind(db, link, {job})
        for category in ("media", "files", "links"):
            self.assertEqual(len(self.page(category=category, swarm=swarm)["items"]), 1)
        with store.database(self.f.path, write=True) as db:
            org_knowledge.supersede(db, note, now=self.f.now+10, title="Correction",
                                    body="A new finding.", source="Revised facts")
        self.f.now += 10
        self.f.restart()
        for category in ("media", "files", "links"):
            self.assertEqual(self.page(category=category, swarm=swarm)["items"], [])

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
