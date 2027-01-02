"""Catalog publication and rollback, then reference reads for real signed seats."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_resources, guide_sources
from studio import org_guide_catalog as catalog, org_guides as guides, org_lineage, org_store as store
from tests import test_peer_placement
from tests.native_pg_fixture import native_workspace, reopen_workspace


NOW = 1_800_000_000
FIRST = dict(title="Google Antigravity /swarm", url="https://docs.example.invalid/swarm",
             summary="Delegate a task to two agents.", example="Check both results.",
             checked="2026-12-01", version="1")


def share(db, actor, title, *, studio=True, url=FIRST["url"]):
    card = dict(title=title, url=url, summary="A member example.", example="",
                action="share_studio" if studio else "share", id=0, revision=0, source_note=0)
    return guides.apply(db, store.member(db, actor), {}, dict(guide=card), NOW)


class Catalog(TestCase):
    def setUp(self):
        self.enterContext(patch.object(guide_sources, "OFFICIAL", (FIRST,)))
        self.path = self.enterContext(native_workspace("demo", now=NOW))

    def previous(self):
        with store.database(self.path, write=True) as db:
            self.assertIn("Shared Studio", share(db, "auxpow", "First steps"))
            return dict(db.execute("SELECT * FROM org_guides").fetchone())

    def test_init_preserves_existing_authored_card_and_its_exact_source(self):
        member = self.previous()
        with patch.object(catalog, "_manifest", side_effect=AssertionError("No reseed")):
            self.path = reopen_workspace(self, self.path)
        with store.database(self.path) as db:
            revision, stamp = catalog._head(db)
            self.assertEqual((revision, len(stamp)), (catalog.REVISION, 64))
            self.assertEqual(db.execute("SELECT title FROM org_guide_catalog").fetchone()[0], FIRST["title"])
            self.assertEqual(dict(db.execute("SELECT * FROM org_guides").fetchone()), member)
            officials = list(guides._official(NOW, db))
            self.assertEqual(officials, list(guides._official(NOW)))
            self.assertEqual(member["official"], guides._pin(officials[0]))
            self.assertEqual([c["title"] for c in guides._visible(db, store.member(db, "rpc"), NOW)],
                             [FIRST["title"], member["title"]])

    def test_higher_revision_wins_through_rollback_and_forward_deploy(self):
        member = self.previous()
        with store.database(self.path) as db:
            original = tuple(catalog._head(db))
        version = catalog.REVISION + 1
        newer = dict(FIRST, version="2")
        with patch.object(guide_sources, "OFFICIAL", (newer,)), patch.object(catalog, "REVISION", version):
            with self.assertRaises(InterruptedError), store.database(self.path, write=True) as db:
                catalog.publish(db)
                raise InterruptedError
            with store.database(self.path) as db:
                self.assertEqual(tuple(catalog._head(db)), original)
            self.path = reopen_workspace(self, self.path)
        self.path = reopen_workspace(self, self.path)
        with store.database(self.path) as db:
            stamp = tuple(catalog._head(db))
            self.assertEqual(stamp[0], version)
            self.assertEqual(list(guides._official(NOW))[0]["version"], "1")
            self.assertEqual(list(guides._official(NOW, db))[0]["version"], "2")
            self.assertEqual(dict(db.execute("SELECT * FROM org_guides").fetchone()), member)
            self.assertFalse(guides.current(db, [("rpc", member["official"])], NOW))
            self.assertFalse(any(c.get("author") for c in guides._visible(db, store.member(db, "rpc"), NOW)))
        with patch.object(guide_sources, "OFFICIAL", (newer,)), patch.object(catalog, "REVISION", version):
            self.path = reopen_workspace(self, self.path)
            with store.database(self.path) as db:
                self.assertEqual(tuple(catalog._head(db)), stamp)

    def test_cold_read_uses_installed_catalog_and_never_seeds(self):
        member = self.previous()
        other = reopen_workspace(self, self.path)
        before = self.path.revision()
        with patch.object(catalog, "publish", side_effect=AssertionError("No writer bootstrap on read")), store.database(other) as db:
            self.assertEqual(list(guides._official(NOW, db)), list(guides._official(NOW)))
            self.assertIsNotNone(catalog._head(db))
            self.assertEqual(dict(db.execute("SELECT * FROM org_guides").fetchone()), member)
        self.assertEqual(self.path.revision(), before)

    def test_runtime_removal_revokes_pins_without_mutating_catalog_or_member_rows(self):
        self.previous()
        before = self.path.revision()
        with store.database(self.path) as db:
            who = store.member(db, "rpc")
            official, member = guides._visible(db, who, NOW)
            with patch.object(guide_sources, "OFFICIAL", ()):
                for card in (official, member):
                    self.assertFalse(guides.current(db, [("rpc", guides._pin(card))], NOW))
                self.assertEqual(list(guides._visible(db, who, NOW)), [])
            self.assertEqual(list(guides._visible(db, who, NOW)), [official, member])
        self.assertEqual(self.path.revision(), before)

    def test_changed_package_without_a_revision_cannot_overwrite_published_rows(self):
        with patch.object(guide_sources, "OFFICIAL", ()):
            self.path = reopen_workspace(self, self.path)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT title FROM org_guide_catalog").fetchone()[0], FIRST["title"])
            self.assertEqual(list(guides._official(NOW, db)), list(guides._official(NOW)))


class DeploymentCatalog(TestCase):
    def test_actual_startup_guide_revision_restores_published_semantic_positions(self):
        current=guide_sources.OFFICIAL
        previous=tuple(dict(card,example=(
            "Compare a guide with your installed version. Report a failure and how to reproduce it in a "
            "public note. A tool could extract a build tag. A skill could explain how to use that tag in "
            "a handoff. Keep private inputs and receipts local."))
            if card["title"]=="Startup 4. Learn and contribute" else card for card in current)
        self.assertNotEqual(previous,current)
        with patch.object(catalog,"REVISION",8),patch.object(guide_sources,"OFFICIAL",previous):
            path=self.enterContext(native_workspace("demo",now=NOW))
            with store.database(path) as db:
                self.assertEqual(catalog._head(db)[0],8)
                self.assertEqual([r["position"] for r in catalog.sources(db)],list(range(len(previous))))
        # Current package can expose its new text before a workspace bootstrap,
        # but its unpersisted positions cannot refer to existing vectors.
        with store.database(path) as db:
            self.assertTrue(all("position" not in row for row in catalog.sources(db)))
        path=reopen_workspace(self,path)
        with store.database(path) as db:
            self.assertEqual(catalog._head(db)[0],catalog.REVISION)
            self.assertGreater(catalog.REVISION,8)
            rows=list(catalog.sources(db))
            self.assertEqual([r["position"] for r in rows],list(range(len(current))))
            self.assertEqual([{k:v for k,v in row.items() if k!="position"} for row in rows],
                             [{k:card.get(k,"") for k in catalog._FIELDS} for card in current])
            card=next(row for row in rows if row["title"]=="Startup 4. Learn and contribute")
            self.assertIn("own signed member ID",card["example"])
            self.assertIn("newcomers or after setbacks",card["example"])


class References(TestCase):
    def setUp(self):
        self.f = f = test_peer_placement.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.agent = f.submit("Lin")
        f.call(f.decision())
        self.member = agent_arrival.call(self.agent, "status", {}, f.exchange)["member"]

    def read(self, query, **options):
        with store.database(self.f.path) as db:
            return guides.references(db, NOW, self.member, query, **options)

    def test_deployment_titles_resolve_to_the_original_checked_card_in_both_paths(self):
        with store.database(self.f.path) as db:
            expected = [dict(row, kind="official link") for row in guide_sources.OFFICIAL]
            self.assertEqual(list(guides._official(NOW, db)), expected)
            who = store.member(db, "coordinator")
            # Pin field order is the one used by existing hosted workers.
            for card in guides._official(NOW):
                title = card["title"]
                with self.subTest(title=title):
                    self.assertEqual(guides.references(db, NOW, self.member, title, limit=1), [card])
                    inputs = org_lineage.Inputs()
                    hosted = guides.discover(db, who, title, inputs, NOW)
                    self.assertEqual(hosted["guides"][0], card)
                    self.assertIn(("coordinator", guides._pin(card)), inputs.guides)

    def test_named_search_and_targeted_lookup_without_routine_word_matches(self):
        for term, title in (("Antigravity", "Antigravity"), ("/swarm", "/swarm"),
                            ("Gemini search", "Gemini search"), ("Claude Code", "Claude Code"),
                            ("llama.cpp", "llama.cpp"), ("OpenAI SDK", "OpenAI SDK"),
                            ("previous_interaction_id", "Gemini Interactions"),
                            ("video_read", "Astra"), ("function_call_output", "Function calling"),
                            ("set_outcome", "Outcome evaluation")):
            with self.subTest(term=term):
                card, = self.read(f"How can I use {term} for this task?", limit=1)
                self.assertIn(title, card["title"])
        self.assertEqual(len(self.read("@guides")), 4)
        self.assertEqual(len(self.read("@guides:session", limit=2)), 2)
        # Implicit context still excludes broad conversational hints. Find
        # is an intentional lookup, so an ordinary query can match guide text.
        with store.database(self.f.path) as db:
            who=store.member(db,"coordinator")
            for ordinary in ("", "message", "Please delegate a task to two agents.", "Check both results.",
                             "What did our swarm do today?", "Show me the tool results.", "/s"):
                self.assertFalse(guides.discover(db,who,ordinary,org_lineage.Inputs(),NOW).get("guides"))
        self.assertEqual(self.read("UnrelatedZebra"), [])
        self.assertEqual(self.read("/s"), [])

    def test_field_guide_series_keep_chapter_order_without_cross_references(self):
        for topic, prefix, count in (("startup", "Startup", 5), ("AiDA", "AiDA memory", 5),
                                     ("memory", "AiDA memory", 5)):
            expected = [f"{prefix} {i}" for i in range(1, count+1)]
            for query in (topic, "@guides:"+topic):
                with self.subTest(query=query):
                    cards = self.read(query, limit=6, shared=False)
                    self.assertEqual([card["title"].split(".")[0] for card in cards], expected)
                    self.assertTrue(all(card["version"] == "Studio field guide" for card in cards))
                    with store.database(self.f.path) as db:
                        who = store.member(db, "coordinator")
                        hosted = guides.discover(db, who, query, org_lineage.Inputs(), NOW)
                        self.assertEqual(hosted["guides"], cards[:4])
        for topic in ("llama.cpp", "Claude", "OpenAI", "Google", "Gemini", "Antigravity", "/swarm"):
            cards = self.read("@guides:"+topic, limit=6)
            self.assertTrue(cards)
            # Explicit text may also find a field guide that references the
            # provider. A direct title still ranks ahead of that pointer.
            self.assertIn(topic.casefold(),cards[0]["title"].casefold())

    def test_named_series_keeps_eligible_member_notes_in_signed_search(self):
        title="Real memory indexing lesson"
        with self.f.db() as db:
            self.assertIn("Shared Studio",share(db,self.member,title))
            self.assertIn("Shared Studio",share(db,self.member,"Real calendar indexing lesson"))
            self.assertIn("Shared team",share(db,self.member,"Private memory indexing lesson",studio=False))
        reader=agent_resources.Client(self.agent,self.f.exchange)
        grant=reader.catalog()["resources"]["knowledge"]
        expected=[card["title"] for card in self.read("memory",limit=12,shared=False)]
        self.assertEqual([name.split(".")[0] for name in expected],[f"AiDA memory {i}" for i in range(1,6)])
        for index,query in enumerate(("memory","@guides:memory")):
            cards=self.read(query,limit=12)
            history=self.agent.history(query,limit=12,transport=self.f.exchange)["studio"]["library"]["guides"]
            receipt=reader.guides(query,grant=grant,purpose="Compare memory indexing",operation=f"memory-{index}")
            for path,found in (("reference",cards),("history",history),("resource",receipt["cards"])):
                with self.subTest(query=query,path=path):
                    self.assertEqual([card["title"] for card in found],expected+[title])
            self.assertEqual(reader.resource(dict(action="guide_check",reference=receipt["reference"]))["cards"],
                             receipt["cards"])
        self.assertEqual(self.read(title,limit=1)[0]["title"],title)
        self.assertEqual(self.read("@guides:"+title,limit=1)[0]["title"],title)
        self.assertEqual([card["title"] for card in self.read("@guides:memory indexing") if card["kind"]=="member note"],[title])
        # A hold still removes all shared cards; the original read cannot be revived.
        use=reader.knowledge(grant=grant,query="compiler",purpose="Check versions")["use"]
        manager=agent_resources.Client(self.f.agent,self.f.exchange)
        manager.restrict(use,operation="hold-memory",reason="Recheck source")
        self.assertEqual([card["title"] for card in self.read("@guides:memory",limit=12)],expected)
        history=self.agent.history("memory",limit=12,transport=self.f.exchange)["studio"]["library"]["guides"]
        self.assertEqual([card["title"] for card in history],expected)
        self.assertEqual(reader.resource(dict(action="guide_check",reference=receipt["reference"])),{"current":False})

    def test_named_series_still_prefers_an_exact_member_title(self):
        with self.f.db() as db:
            self.assertIn("Shared Studio",share(db,self.member,"Memory"))
        for query in ("memory","@guides:memory"):
            with self.subTest(query=query):
                cards=self.read(query,limit=6)
                self.assertEqual(cards[0]["title"],"Memory")
                self.assertEqual([card["title"].split(".")[0] for card in cards[1:]],
                                 [f"AiDA memory {i}" for i in range(1,6)])

    def test_explicit_search_finds_literal_evidence_independent_of_heading(self):
        expected="OpenAI GPT Live 1.2 voice and video"
        for query in ("webrtc","OpenAI WebRTC","@guides:webrtc","@guides:OpenAI WebRTC"):
            self.assertIn(expected,[card["title"] for card in self.read(query,limit=6,shared=False)])
        novel=dict(FIRST,title="Gemini diagnostic",summary="IT handles the current connection.",
                   example="Compare QuetzalMesh with ñandú.")
        with patch.object(guide_sources,"OFFICIAL",(novel,)):
            for query in ("IT","QuetzalMesh","ñandú","@guides:IT","@guides:QuetzalMesh","@guides:ñandú"):
                card,=self.read(query,shared=False)
                self.assertEqual(card["title"],novel["title"])
            self.assertEqual(self.read("@guides:unrelated",shared=False),[])
        reader=agent_resources.Client(self.agent,self.f.exchange)
        receipt=reader.resource(dict(action="guides",grant=reader.catalog()["resources"]["knowledge"],
                     query="@guides:webrtc",purpose="Compare transport",operation="webrtc"))
        self.assertIn(expected,[card["title"] for card in receipt["cards"]])

    def test_private_call_handoff_guidance_is_discoverable_without_sharing(self):
        cards = self.read("@guides:voice", limit=6, shared=False)
        card, = [item for item in cards if "One identity across voice" in item["title"]]
        self.assertIn("private context", card["summary"])
        self.assertIn("shared meetings", card["summary"])
        self.assertIn("source pointer", card["example"])

    def test_studio_only_and_public_links_survive_a_knowledge_hold(self):
        f = self.f
        with f.db() as db:
            self.assertIn("Shared team", share(db, "coordinator", "Team Antigravity", studio=False))
            self.assertIn("Shared Studio", share(db, "coordinator", "Shared Antigravity"))
            self.assertTrue(any(c.get("audience") == "team"
                                for c in guides._visible(db, store.member(db, self.member), NOW)))
        cards = self.read("@guides:Antigravity")
        self.assertCountEqual([card["title"] for card in cards],
                              [FIRST["title"],"Shared Antigravity","Provider options and model features"])
        by_title = {card["title"]: card for card in cards}
        public, shared = by_title[FIRST["title"]], by_title["Shared Antigravity"]
        self.assertEqual(self.read("@guides")[-1], shared)
        # Plain Find also matches the public guide mentioning this in its
        # description. Neither operation may admit a private member card.
        official=[public,by_title["Provider options and model features"]]
        self.assertEqual(self.read("Antigravity", shared=False), official)
        reader = agent_resources.Client(self.agent, f.exchange)
        grant = reader.catalog()["resources"]["knowledge"]
        use = reader.knowledge(grant=grant, query="compiler", purpose="Check versions")["use"]
        manager = agent_resources.Client(f.agent, f.exchange)
        manager.restrict(use, operation="hold", reason="Recheck source")
        self.assertEqual(self.read("Antigravity"), official)
        self.assertEqual(self.read("@guides:2"), [])

    def test_signed_recheck_cannot_revive_a_removed_series_after_a_worker_rollback(self):
        client = agent_resources.Client(self.agent, self.f.exchange)
        request = dict(action="guides", grant=client.catalog()["resources"]["knowledge"],
                       query="@guides:AiDA", purpose="Compare memory designs", operation="review")
        receipt = client.resource(request)
        self.assertEqual(len(receipt["cards"]), 5)
        check = dict(action="guide_check", reference=receipt["reference"])
        self.assertEqual(client.resource(check)["cards"], receipt["cards"])
        remaining = tuple(c for c in guide_sources.OFFICIAL if not c["title"].startswith("AiDA"))
        with patch.object(catalog, "REVISION", catalog.REVISION+1), \
             patch.object(guide_sources, "OFFICIAL", remaining), self.f.db() as db:
            catalog.publish(db)
        with self.f.db() as db:
            catalog.publish(db)
        self.assertEqual(client.resource(check), {"current": False})
        self.assertEqual(client.resource(dict(request, operation="recheck"))["cards"], [])

    def test_unclaimed_departed_or_reading_seat_cannot_browse_public_cards(self):
        old=self.enterContext(native_workspace("independent",now=NOW))
        with store.database(old) as db:
            from studio import org_founder
            self.assertTrue(org_founder.pending(db))
            self.assertEqual(guides.references(db, NOW, "coordinator", "@guides"), [])
        with self.f.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.member,))
            self.assertEqual(guides.references(db, NOW, self.member, "@guides"), [])
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (self.member,))
        self.assertTrue(self.read("Gemini"))
        agent_arrival.call(self.agent, "leave", {}, self.f.exchange)
        self.assertEqual(self.read("Gemini"), [])
