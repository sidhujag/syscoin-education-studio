"""Owner Knowledge. Real public versions, signed peer writes and no tool reads."""
from unittest import TestCase
from unittest.mock import patch

from studio import guide_sources, org_founder, org_guides, org_knowledge, org_library_view as library
from studio import org_peer_resources, org_peers, org_shared_work, org_store as store, org_worklog
from studio.agent_peers import Client
from studio.agent_store import digest, encode
from tests import test_org_agent_library as signed, independent_fixtures as guides
from tests.peer_workspace import peer_workspace
from tests.native_pg_fixture import native_workspace
from tests.native_pg_metrics import trace_statements,index_exists
from tests.native_signed_checks import measured,assert_read_only
from tests.test_peer_records import evidence, need, recipe


class Startup(TestCase):
    def test_public_guides_before_the_first_invitation(self):
        workspace=self.enterContext(native_workspace())
        revision=workspace.revision()
        now=1_800_000_000
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            with patch.object(org_peers,"Board",side_effect=AssertionError("Unopened board")):
                page=library.page(db,now,search="Managed agent sessions")
                card=page["items"][0]
                self.assertEqual(card["title"],"Managed agent sessions")
                item=library.page(db,now,item=card["key"])["item"]
                self.assertEqual(item["kind"],"guide")
                self.assertEqual(item["scope"],"Public guide")
                self.assertIn("sessions.create",item["example"])
                self.assertEqual(item["checked"],"2026-12-17")
                self.assertTrue(item["source"].startswith("https://"))
                self.assertEqual(item["task_key"],"")
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())
        self.assertEqual(workspace.revision(),revision)

    def test_independent_operator_check_and_use_counts_do_not_repeat_as_local(self):
        w = self.enterContext(peer_workspace())
        with w.db(write=True) as db:
            org_shared_work.change(db, w.now, w.goal, True)
        a, b = (Client(x, w.transport) for x in w.agents)
        first, other = a.sync()["grant"], b.sync()["grant"]
        parent = a.publish(need(), grant=first, operation="need")["id"]
        ref = a.publish(recipe(parent), grant=first, operation="recipe")["id"]
        def detail():
            with w.db() as db:
                return library.page(db, w.now, item=f"method:{ref}")["item"]
        check = evidence(ref, "pass", "test")
        b.publish(check, grant=other, operation="check")
        self.assertEqual(detail()["status"], "checked")
        for index in range(2):
            b.publish(evidence(ref, "used", f"new-{index}", validation=check["receipt"]),
                      grant=other, operation=f"use-{index}")
        row = detail()
        self.assertEqual(row["status"], "proven")
        self.assertEqual((row["checks"], row["uses"], row["local_checks"], row["local_uses"]), (1,1,0,0))
        self.assertTrue(all(r["independent"] for r in row["evidence"]))
        self.assertNotIn(check["receipt"], encode(row))


class Owner(TestCase):
    def setUp(self):
        f = self.f = signed.Library()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p, self.t = f.p, f.t
        self.enterContext(patch.object(guide_sources, "OFFICIAL", ()))

    def page(self, **options):
        with store.database(self.p.path) as db,trace_statements() as statements:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            result=library.page(db,self.p.now,**options)
        assert_read_only(statements)
        self.assertFalse(any("org_peer_artifacts" in q or "org_peer_task_events" in q for q in statements),statements)
        return result

    def detail(self, key):
        return self.page(item=key)["item"]

    def test_older_writing_is_a_note_with_its_original_citation_and_no_release(self):
        keys = {f"method:{self.t.post(self.t.bob, dict(recipe(self.t.key), title='Marigold notes'))}",
                f"note:{self.t.post(self.t.bob, dict(recipe(self.t.key), format='note', title='Marigold report'))}"}
        page = self.page(kind="writing", search="Marigold", limit=1)
        later = self.page(kind="writing", search="Marigold", limit=1, before=page["before"])
        self.assertEqual(page["total"], 2)
        self.assertEqual({r["key"] for r in page["items"] + later["items"]}, keys)
        self.assertFalse(self.page(kind="tool", search="Marigold")["items"])
        for key in keys:
            row = self.detail(key)
            self.assertFalse(row["published"])
            self.assertNotIn("skill", row)
            match, = self.page(kind="writing", search=row["citation"])["items"]
            selected, = self.page(kind=row["kind"], search="Marigold")["items"]
            self.assertEqual(selected["key"], key)
            self.assertEqual(match["key"], key)

    def test_current_versions_task_links_local_checks_and_contrary_reports(self):
        ref = self.f.tool()
        key = f"tool:{ref}"
        self.f.tool(target=self.t.post(self.t.ada, need(audience="team")), title="Team compiler")
        self.t.post(self.t.bob, dict(recipe(self.t.key), format="note", title="A compiler tip"))
        row, = self.page(kind="tool")["items"]
        self.assertEqual(row["status"], "untested")  # No reports from users yet.
        self.assertTrue(row["published"])
        self.assertTrue(self.detail(key)["published"])
        self.assertEqual(row["key"], key)
        self.assertNotIn("body", row)
        self.assertEqual(len(self.page(search="compiler")["items"]), 2)
        self.assertEqual([row], self.page(search="Ada")["items"])
        with self.p.db() as db:
            view = org_worklog.View(db, self.p.now, "owner")
            self.assertEqual(view.card(row["task_key"])["key"], f"peer:{self.t.key}")
        check = evidence(ref, "pass", "one")
        self.t.post(self.t.bob, check)
        self.t.post(self.t.bob, evidence(ref, "used", "two", validation=check["receipt"]))
        item = self.detail(key)
        self.assertEqual(item["status"], "local")
        self.assertEqual((item["checks"], item["uses"], item["local_checks"], item["local_uses"]), (0,0,1,1))
        self.assertNotIn("memory.copy", encode(item))
        bad = self.t.post(self.t.bob, dict(evidence(ref, "fail", "three"), body="Missing target flagged."))
        rejected = self.detail(key)
        self.assertEqual(rejected["status"], "contested")
        self.assertEqual(rejected["local_uses"], 0)
        self.assertEqual([e["result"] for e in rejected["evidence"]], ["fail", "used", "pass"])
        self.t.bob.withdraw(bad, grant=self.t.bob.sync()["grant"], operation="withdraw")
        after = self.detail(key)
        self.assertEqual(after["status"], "contested")
        self.assertNotIn("Missing target flagged", encode(after))
        replacement = self.f.tool(replaces=ref, title="Current compiler parser")
        self.assertRaises(store.Conflict, self.detail, key)
        current = self.detail(f"tool:{replacement}")
        self.assertEqual((current["revision"],current["status"],current["evidence"]), (2,"untested",[]))

    def test_private_notes_revisions_contact_details_and_unsafe_sources(self):
        with self.p.db() as db:
            key = self.f.note(db, "Public package", source="https://docs.example.org/input?code=hidethis")
            db.execute("INSERT INTO org_authors VALUES(%s, 'owner')", (key,))
            self.f.note(db, "Member", shared=False, member_id=self.f.actor)
            self.f.note(db, "Team", shared=False, group_id=self.f.ada)
            self.f.note(db, "Department", shared=False)
            self.f.note(db, "Confidential release")
            self.f.note(db, "Contact", source="ops@example.org")
        card, = self.page(kind="note")["items"]
        self.assertEqual((card["byline"],card["source"]), ("Owner", "[link omitted]"))
        self.assertFalse(self.page(search="hidethis")["items"])
        with self.p.db() as db:
            new = org_knowledge.supersede(db,key,title="Compiler",body="Version 13.",source=signed.DOCS,
                                          now=self.p.now)
        self.assertRaises(store.Conflict, self.detail, card["key"])
        self.assertEqual(self.detail(f"knowledge:{new}")["body"], "Version 13.")
        with self.p.db() as db:
            org_knowledge.withdraw(db,new,now=self.p.now)
        self.assertFalse(self.page()["items"])

    def test_owner_link_projection_keeps_authored_words_without_rescreening_urls(self):
        import json
        from types import SimpleNamespace
        from studio import cloud, org_agent_library as public
        with self.p.db() as db:
            ids = [self.f.note(db,
                f"Read HTTPS://docs.example.org/check then https://example.org/restricted?opaqueMarker={i}. "
                "See https://docs.example.org/check and https://meet.google.com/abc-defg-hij",
                title=f"Reference {i}") for i in range(8)]
            literal = self.f.note(db,"Read HTTPS://docs.example.org/check then https://example.org/restricted?opaqueMarker=9. "
                                  "[link omitted] is a literal label.",title="Reference literal")
        def read(data):
            with patch.object(cloud,"time",SimpleNamespace(time=lambda:self.p.now)), patch.object(
                    public,"_public",wraps=public._public) as urls:
                response = cloud.Service.owner_action(self.p.service,"knowledge",data,"")
            return json.loads(response.body),urls.call_count
        before = self.p.path.revision()
        counts = []
        for query, total in (("Reference",9),("opaqueMarker",0),("link omitted",1),("",9)):
            page, calls = read(dict(kind="note",search=query))
            counts.append(calls)
            self.assertEqual(page["total"],total)
            self.assertNotIn("opaqueMarker",encode(page))
            self.assertNotIn("abc-defg-hij",encode(page))
            if query=="link omitted":
                self.assertEqual([row["key"] for row in page["items"]],[f"knowledge:{literal}"])
        detail, calls = read(dict(item=f"knowledge:{ids[0]}"))
        self.assertEqual(detail["item"]["body"],"Read https://docs.example.org/check then [link omitted] "
                         "See https://docs.example.org/check and [link omitted]")
        self.assertNotIn("_search",detail["item"])
        self.assertEqual(self.p.path.revision(),before)
        reader = self.f.f.bob
        args = dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Read the reference.")
        with patch.object(public,"_public",wraps=public._public) as urls:
            note, = reader.knowledge(query="",ids=[ids[0]],**args)["notes"]
        self.assertEqual(note["body"],detail["item"]["body"])
        self.assertEqual(urls.call_count,5)
        # Eight four-link bodies, one two-link body, and one source per row.
        # The same raw matches need not be validated a second time to rank.
        self.assertEqual(counts,[43]*4)
        self.assertEqual(calls,5)

    def test_private_sources_and_split_caption_fragments_do_not_become_public_notes(self):
        with self.p.db() as db:
            note = self.f.note(db, "Work update", shared=False)
            fragment = self.f.note(db, "Spoken fragment")
            visible = self.f.note(db, "Shared directly")
            db.execute("""CREATE TABLE IF NOT EXISTS org_meet_parts(
                       note INTEGER PRIMARY KEY,head INTEGER,position INTEGER,spacer TEXT)""")
            db.execute("INSERT INTO org_meet_parts VALUES(%s,%s,0,'')", (fragment,fragment))
        card, = self.page(kind="note")["items"]
        self.assertEqual(card["key"], f"knowledge:{visible}")
        for hidden in (note, fragment, 2**63):
            self.assertRaises(store.Conflict, self.detail, f"knowledge:{hidden}")
            self.assertFalse(self.page(search=f"knowledge:{hidden}")["items"])

    def test_only_current_shared_goal_and_active_author(self):
        ref = self.t.post(self.t.ada, recipe(self.t.key))
        key = f"method:{ref}"
        self.assertEqual(self.detail(key)["revision"], 1)
        self.p.share(False)
        self.assertRaises(store.Conflict, self.detail, key)
        with self.p.db() as db:
            org_shared_work.change(db, self.p.now, "Change of subject", True)
        self.assertFalse(self.page()["items"])
        self.p.share(True)
        self.assertEqual(self.detail(key)["revision"], 1)
        with self.p.db() as db:
            db.execute("UPDATE org_members SET active=0, retired_at=%s WHERE id=%s", (self.p.now, self.f.ada))
        self.assertFalse(self.page()["items"])
        self.assertRaises(store.Conflict, self.detail, key)

    def test_field_report_can_be_found_after_goal_change_but_not_withdrawal(self):
        with self.p.db() as db:
            grant = org_peer_resources.token(db, self.p.now, self.f.ada, "knowledge")
        knowledge = digest(["reference_guides",dict(kind="guides",grant=grant)])[:16]
        report = dict(kind="lesson", title="Release packaging", body="Check the generated package.")
        ref = self.t.ada.publish(report, operation="report", knowledge=knowledge,
                                 grant=self.t.ada.sync()["grant"])["id"]
        with self.p.db() as db:
            org_shared_work.change(db, self.p.now, "Documentation", True)
        row, = self.page(search="packaging")["items"]
        self.assertEqual((row["scope"],row["kind"],row["byline"]), ("Field report","note","Ada"))
        self.t.ada.withdraw(ref, grant=self.t.ada.sync()["grant"], operation="withdraw")
        self.assertRaises(store.Conflict, self.detail, row["key"])

    def test_public_member_guides_only(self):
        def share(action, **kw):
            item = dict(guides.CARD, action=action, id=0, revision=0, source_note=0)
            with self.p.db() as db:
                return org_guides.apply(db,store.member(db,self.f.ada),{},{"guide":dict(item,**kw)},self.p.now)
        self.assertIn("Studio guide", share("share_studio"))
        self.assertIn("team guide", share("share",title="Team lesson"))
        self.assertIn("Studio guide", share("share_studio", title="Hidden", example="client.demo('confidential')"))
        card, = self.page(kind="guide")["items"]
        item = self.detail(card["key"])
        self.assertEqual((item["example"],item["source"],item["revision"]), (guides.CARD["example"], guides.URL, 1))
        self.assertIn("Studio guide", share("replace",id=1,revision=1,summary="Use the second version."))
        self.assertRaises(store.Conflict, self.detail, card["key"])
        self.assertFalse(self.page(search=card["key"]+" · Word counts · Revision 1")["items"])
        newer, = self.page(kind="guide")["items"]
        self.assertEqual(self.detail(newer["key"])["revision"], 2)
        self.assertIn("Withdrew", share("withdraw",id=1,revision=2))
        self.assertRaises(store.Conflict, self.detail, newer["key"])

    def test_a_single_word_guide_title_needs_no_provider_hint(self):
        item = dict(guides.CARD, title="HTTPS", action="share_studio", id=0, revision=0, source_note=0)
        with self.p.db() as db:
            author = store.member(db,self.f.ada)
            self.assertIn("Studio guide", org_guides.apply(db, author, {}, {"guide":item}, self.p.now))
        self.assertEqual(self.f.page("“https”")["guides"][0]["title"], "HTTPS")
        self.assertFalse(self.f.page("HTTP").get("guides"))

    def test_whole_title_without_keywords_reaches_same_signed_sources(self):
        # Protocol names are deliberately ignored in URL text. A method can
        # still use the protocol itself as its entire title.
        with self.p.db() as db:
            note = self.f.note(db, "Check the transport.", title="HTTPS")
            self.f.note(db, "HTTPS in the body only.", title="Build")
            self.f.note(db, "Local only.", title="HTTPS", member_id=self.f.actor, shared=False)
            grant = org_peer_resources.token(db, self.p.now, self.f.ada, "knowledge")
        ref = self.t.post(self.t.ada, dict(recipe(self.t.key), title="HTTPS"))
        self.f.tool(target=self.t.post(self.t.ada, need(audience="team")), title="HTTPS")
        share = digest(["reference_guides",dict(kind="guides",grant=grant)])[:16]
        report = dict(kind="lesson", title="HTTPS", body="Check redirect behavior.")
        key = self.t.ada.publish(report, operation="transport", knowledge=share,
                                 grant=self.t.ada.sync()["grant"])["id"]
        for query in ("HTTPS", "  “https”  "):
            self.assertEqual({r["key"] for r in self.page(search=query)["items"]},
                             {f"method:{ref}", f"report:{key}", f"knowledge:{note}"})
            signed = self.f.page(query)
            for family, expected in (("notes",note), ("contributions",ref), ("lessons",key)):
                self.assertEqual([r["id"] for r in signed.get(family,())], [expected])
            self.assertFalse(signed["tools"])
        self.t.ada.withdraw(key, grant=self.t.ada.sync()["grant"], operation="withdraw-transport")
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now)
        remaining = self.f.page("HTTPS")
        self.assertFalse(remaining["notes"])
        self.assertFalse(remaining.get("lessons"))
        self.assertEqual([r["id"] for r in remaining["contributions"]], [ref])

    def test_exact_title_paging_and_refresh(self):
        with self.p.db() as db:
            ref = self.f.note(db, "Earlier public result", title="Compiler")
            for i in range(46):
                self.f.note(db, f"Current version {i}", title=f"Compiler example {i}")
        first = self.page(search=" “COMPILER” ")
        self.assertEqual(first["items"][0]["key"], f"knowledge:{ref}")
        self.assertTrue(first["before"])
        self.assertEqual((first["total"], first["disputed"]), (47, 0))
        self.assertRaises(store.Conflict, self.page, search="changed",before=first["before"])
        self.assertRaises(ValueError, self.page, kind="proposal")
        self.assertRaises(ValueError, self.page, before=[])
        self.assertRaises(ValueError, self.page, search="a"*241)
        self.assertEqual(self.page(search="a"*240)["items"], [])
        with self.p.db() as db:
            self.f.note(db, "Another result", title="Compiler example 100")
        keys = [r["key"] for r in first["items"]]
        cursor = first["before"]
        while cursor:
            part = self.page(search="compiler", before=cursor)
            keys.extend(r["key"] for r in part["items"])
            cursor = part["before"]
        self.assertEqual(len(keys), 47)
        self.assertEqual(len(set(keys)), len(keys))
        self.p.share(False)
        self.assertRaises(store.Conflict, self.page, search="compiler", before=first["before"])

    def test_visible_challenge_stays_in_recent_evidence_and_is_searchable_by_reference(self):
        ref = self.t.post(self.t.ada, recipe(self.t.key))
        key = f"method:{ref}"
        self.f.tool()
        self.assertFalse(self.page(kind="contested")["items"])
        self.t.post(self.t.dan, dict(evidence(ref,"fail","failed"), title="Unexpected compiler output"))
        check = evidence(ref,"pass","initial")
        self.t.post(self.t.cam, check)
        for i in range(8):
            self.t.post(self.t.cam, evidence(ref,"used",f"fresh{i}",validation=check["receipt"]))
        item = self.detail(key)
        self.assertEqual(len(item["evidence"]), 6)
        self.assertEqual(item["evidence"][-1]["title"], "Unexpected compiler output")
        disputed = self.page(kind="contested")
        match, = disputed["items"]
        self.assertEqual((disputed["total"], disputed["disputed"]), (1, 1))
        self.assertEqual(self.page()["disputed"], 1)
        with self.p.db() as db:
            board = org_peers.owner(db, self.p.now, attention=True)
            self.assertEqual(board["counts"]["attention"], 1)
            self.assertEqual([r["id"] for r in board["records"]], [ref])
        self.assertEqual((match["status"],match["key"]), ("contested",key))
        self.assertEqual(self.page(search=key)["items"], [match])
        self.assertEqual(self.page(search=f"{key} · Find first error · Revision 1")["items"], [match])
        self.assertEqual(self.page(search=key, kind="tool")["items"], [])
        self.assertEqual(self.page(search="tool:"+str(ref))["items"], [])
        self.t.post(self.t.dan, evidence(ref,"pass","recheck"))
        self.assertFalse(self.page(kind="contested")["items"])
        self.assertNotIn("Unexpected compiler output", encode(self.detail(key)))
        self.assertEqual(self.page()["disputed"], 0)
        with self.p.db() as db:
            self.assertEqual(org_peers.owner(db, self.p.now, attention=True)["records"], [])

    def test_ten_thousand_unrelated_tasks_do_not_expand_the_owner_read(self):
        ref = self.t.post(self.t.ada, recipe(self.t.key))

        def read():
            with store.database(self.p.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                work,queries,relations=[],[],{}
                with measured(db,work=work,sql=queries,relation_work=relations):
                    search=library.page(db,self.p.now,search="first error")
                    card,=search["items"]
                    self.assertEqual(card["key"],f"method:{ref}")
                    detail=library.page(db,self.p.now,item=card["key"])
                    self.assertEqual(detail["item"]["title"],card["title"])
                assert_read_only(queries)
                return encode([search,detail]),sum(work),relations.get("org_peer_entries",0)

        small,small_work,small_board=read()
        with self.p.db() as db:
            before=db.execute("SELECT count(*) FROM org_peer_entries").fetchone()[0]
            db.execute("""WITH RECURSIVE d(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM d WHERE i<10000)
                INSERT INTO org_peer_entries(goal,actor,seat,name,created,kind,target,audience,circle,details,state)
                SELECT goal,actor,seat,name,created,kind,target,audience,circle,details,state
                FROM org_peer_entries, d WHERE id=%s""", (self.t.key,))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_entries").fetchone()[0],before+10000)
        large,large_work,large_board=read()
        self.assertEqual(large,small)
        # The former absolute budget counted SQLite VM progress interrupts.
        # Native executor scans count rows instead. Hold this projection to
        # the same no-archive-growth invariant, with no increase in board scans.
        self.assertLessEqual(large_work,small_work)
        self.assertLessEqual(large_board,small_board)

    def test_old_workspace_without_query_index_has_no_read_side_migration(self):
        ref = self.t.post(self.t.ada, recipe(self.t.key))
        expected = self.detail(f"method:{ref}")
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_references")
        self.assertEqual(self.detail(f"method:{ref}"),expected)
        with store.database(self.p.path) as db:
            self.assertFalse(index_exists(db,"org_peer_references"))
        self.t.bob.sync()
        with self.p.db() as db:
            self.assertFalse(index_exists(db,"org_peer_references"))
            # Explicit fixture-only restoration of the deliberately dropped
            # eager index. Ordinary current reads/writes need no migration DDL.
            org_peers.install(db)
            self.assertTrue(index_exists(db,"org_peer_references"))
        self.assertEqual(self.detail(f"method:{ref}"),expected)
