"""Shared reference lookup on disposable signed placements. No external providers."""
import os
from psycopg import Error, IntegrityError
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_wasm, org_agent_library as library, org_knowledge as knowledge
from studio import org_peer_resources as resources, org_peers, org_semantic, org_shared_work
from studio import org_store as store
from studio.agent_store import digest, encode
from tests.borrowed_fixture import setup_fixture
from tests import peer_reviews
from tests import test_arrival_context as context, test_peer_records as peers
from tests.test_agent_tools import copy_tool
from tests.test_org_semantic import Vectors
from tests.native_pg_metrics import measure_reads, trace_statements, index_exists
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import schema as native_schema

def packed(x, y):
    from struct import pack
    return pack('=ff',x,y).ljust(1536,b'\0')

def publish(db, model, docs):
    db.vectors.prepare(db,False)
    db.vectors.publish(db, [('note', ident, [(str(n),model,raw) for n,raw in enumerate(values)]) for ident,values in docs])
from tests.test_peer_records import evidence, need, recipe


DOCS = "https://docs.example.org/guide/build#compiler"


def method(target, **kw):
    artifact = copy_tool()
    artifact.pop("tests")
    artifact.update(abi=agent_wasm.ABI, runtime="wasmtime==" + agent_wasm.ENGINE)
    if "replaces" in kw:
        artifact["source"] += "\n"
    item = dict(recipe(target), title="Compiler parser", format="tool", artifact=artifact)
    return dict(item, **kw)


class PublicScore(TestCase):
    def test_projected_score_matches_full_index_weights_for_literal_terms(self):
        from random import Random
        from studio import client_terms
        rng = Random(623)
        samples = ["Syscoin", "DA", "data availability", "district attorney", "SYS", "minería"]
        samples += ["Proof https://intranet.local/hidden of work", "compiler omitted",
                    "Código y documentación", "Ｃａｆｅ́", "℉", "℃", "㏋", "𝕸", "ᴬ", "🄰",
                    "a" * 80, "proof\0of work", "é\0\u0301ﬁ", "İ\0ß", "a\u0301\0b\u0300", ""]
        # Exercise literal terms and mixed repeated locations,
        # Unicode compatibility and redaction separators.
        for query in (*samples, "merge mining finality recovery", "compiler docs"):
            terms = set(knowledge._terms(query))
            for fields in ([query, "", ""], ["", query, ""], ["", "", query],
                           rng.sample(samples, 3), [query + "\0" + rng.choice(samples), rng.choice(samples), query]):
                fields = [library._search_field(field) for field in fields]
                expected = knowledge._weights(*fields, terms=library._projected_terms)
                matched=set()
                self.assertEqual(library._visible_score(fields, terms, matched=matched),
                                 sum(expected.get(term, 0) for term in terms), (query, fields))
                self.assertEqual(matched,terms.intersection(expected), (query, fields))

    def test_plain_rank_reuses_the_existing_normalized_field(self):
        from studio import client_terms
        fields=["Release evidence copier","Another observation","Fixture"]
        terms=set(knowledge._terms(fields[0]))
        with patch.object(client_terms,"_normalized",wraps=client_terms._normalized) as normalize:
            matched=set()
            self.assertEqual(library._visible_score(fields,terms,matched=matched),36)
        self.assertEqual(matched,terms)
        normalize.assert_called_once_with(fields[0])


class Library(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, STUDIO_PGVECTOR='1'))
        f = self.f = setup_fixture(self,context.Context())
        self.p, self.t, self.actor = f.p, f.t, f.b
        self.p.service.swarm.org_index = org_semantic.Index(Vectors())
        self.ada = f.ada.sync()["actor"]
        self.runner = agent_wasm.run
        self.enterContext(patch.object(agent_wasm, "run", side_effect=AssertionError("No tool execution")))
        self.enterContext(patch.object(org_peers.Board, "fetch", side_effect=AssertionError("No artifact")))

    def note(self, db, body, **kw):
        fields = dict(sector="engineering", kind="note", title="Compiler", source=DOCS, shared=True)
        return knowledge.remember(db, now=self.p.now, body=body, **dict(fields, **kw))

    def tool(self, *, target=None, author=None, **kw):
        ref = self.t.post(author or self.f.ada, method(target or self.t.key, **kw))
        with self.p.db() as db, patch.object(agent_wasm, "run", self.runner):
            peer_reviews.review(db, self.p.now, ref)
        return ref

    def page(self, query="Compiler", *, actor=None, **options):
        with store.database(self.p.path) as db, trace_statements() as statements:
            result = library.page(db, self.p.now, actor or self.actor, query, **options)
        self.assertFalse(any("org_peer_artifacts" in query.lower() for query in statements))
        return result

    def binding(self):
        with store.database(self.p.path) as db:
            return library.binding(db, self.p.now, self.actor)

    def signed(self, event=1):
        selector = digest([event, "Owner question about the compiler"])
        data = dict(purpose=library.PURPOSE, selector=selector)
        return agent_arrival._request(self.f.bob.agent, "reference-search", data, "")

    def record(self, page, signed):
        with self.p.db() as db:
            return library.record(db, self.p.now, self.actor, signed, page, purpose=library.PURPOSE)

    def test_explicit_shared_discourse_and_private_controls(self):
        f=self
        reader=f.f.bob
        with f.p.db() as db:
            positives=[
                f.note(db,"Current dense verification notes.",title="Compiler ordinary A"),
                f.note(db,"Authentication architecture comparison.",title="Compiler ordinary B"),
                f.note(db,"Proof verification notes.",title="Compiler existing C"),
                f.note(db,"Notas de autenticación y verificación técnica.",title="Compiler ordinary D"),
                f.note(db,"Verification: a comparison of methods.",title="Compiler ordinary E"),
                f.note(db,"Autenticación：«métodos revisados».",title="Compiler ordinary F"),
                f.note(db,"Verification: a comparison (methods).",title="Compiler ordinary G"),
                f.note(db,"Authentication architecture [comparison].",title="Compiler ordinary H"),
            ]
            hidden=[
                f.note(db,"Keep the result confidential.",title="Compiler hidden A"),
                f.note(db,"Verification code: 123456.",title="Compiler hidden B"),
                f.note(db,"My password is synthetic.",title="Compiler hidden C"),
                f.note(db,"Authentication code 123456.",title="Compiler hidden F"),
                f.note(db,"Verification: AB12CD.",title="Compiler hidden J"),
                f.note(db,"Verification: “AB12CD”.",title="Compiler hidden L"),
                f.note(db,'Verification："AB12CD".',title="Compiler hidden M"),
                f.note(db,"Autenticación：«CD34EF».",title="Compiler hidden N"),
                f.note(db,"Authentication = ‘EF56GH’.",title="Compiler hidden O"),
                f.note(db,"“Verification” : 「AB１２CD」.",title="Compiler hidden P"),
                f.note(db,"Verification: (AB12CD).",title="Compiler hidden Q"),
                f.note(db,"Authentication: [CD34EF].",title="Compiler hidden R"),
                f.note(db,"Verification: {EF56GH}.",title="Compiler hidden S"),
                f.note(db,"Proof verification abcdefghijklmnopqrstuvwxy.",title="Compiler hidden K"),
                f.note(db,"Asset verification 456123.",title="Compiler hidden G"),
                f.note(db,"Asset verification and token.",title="Compiler hidden H"),
                f.note(db,"Código de autenticación 123456.",title="Compiler hidden I"),
                f.note(db,"Ordinary verification.",title="Compiler hidden D",member_id=f.actor,shared=False),
            ]
            retired=f.note(db,"Ordinary verification.",title="Compiler hidden E")
            knowledge.withdraw(db,retired,now=f.p.now)
            hidden.append(retired)
        scope=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Review technical references.")
        browse=reader.knowledge(query="",**scope)["notes"]
        search=reader.knowledge(query="Compiler",**scope)["notes"]
        exact={i:reader.knowledge(query=f"knowledge:{i}",**scope)["notes"] for i in positives+hidden}
        for label,rows in (("browse",browse),("search",search)):
            ids={r["id"] for r in rows}
            self.assertFalse(ids.intersection(hidden))
            self.assertIn(positives[2],ids)
        for i in hidden:
            self.assertEqual(exact[i],[])
        self.assertEqual([i for i in positives if exact[i]],positives)
        from studio import client_dialogue
        for topic in ("Current dense verification notes.", "Authentication architecture comparison."):
            self.assertTrue(client_dialogue.confidential(topic))
            self.assertTrue(client_dialogue.reference_confidential(topic))
            self.assertFalse(client_dialogue.reference_confidential(topic,published=True))
        for rows in (browse,search):
            self.assertTrue(set(positives)<={r["id"] for r in rows})

    def test_published_discourse_in_board_and_guide_citations(self):
        from studio import org_guides
        from tests.independent_fixtures import CARD
        public=dict(recipe(self.t.key),title="Compiler review artifact",format="note")
        good=self.t.post(self.f.ada,dict(public,body="Verification and authentication architecture."))
        hidden=self.t.post(self.f.ada,dict(public,title="Compiler review withheld",body="Keep the result confidential."))
        parent=self.t.post(self.f.ada,need(audience="team"))
        private=self.t.post(self.f.ada,dict(public,title="Compiler review team",target=parent))
        guide_ids=[]
        for title,example in (("Compiler review guide","Compare verification and authentication approaches."),
                              ("Compiler review secret","Authentication code 123456.")):
            with self.p.db() as db:
                fields=dict(CARD,title=title,id=0,revision=0,source_note=0,action="share_studio",example=example)
                result=org_guides.apply(db,store.member(db,"coordinator"),{},dict(guide=fields),self.p.now)
                self.assertIn("Shared",result)
                guide_ids.append(int(result.split("#")[1].split()[0]))
        reader=self.f.bob
        def read(query):
            return reader.agent.history(query,transport=self.p.exchange)["studio"]["library"]
        page=read("Compiler review")
        self.assertIn(good,{r["id"] for r in page["contributions"]})
        self.assertFalse({hidden,private}&{r["id"] for r in page["contributions"]})
        self.assertIn(guide_ids[0],{r.get("id") for r in page["guides"]})
        self.assertNotIn(guide_ids[1],{r.get("id") for r in page["guides"]})
        self.assertEqual([r["id"] for r in read(f"note:{good}")["contributions"]],[good])
        for key in (hidden,private):
            self.assertFalse(read(f"note:{key}")["contributions"])
        self.assertEqual([r["id"] for r in read(f"guide:{guide_ids[0]}:1")["guides"]],[guide_ids[0]])
        self.assertFalse(read(f"guide:{guide_ids[1]}:1").get("guides"))

    def test_shared_only_complete_notes_public_links_and_withdrawal(self):
        with self.p.db() as db:
            first = self.note(db, f"Use {DOCS} for the release packages.")
            second = self.note(db, "Read https://docs.example.org/abc?code=hidden instead.",
                               source="https://intranet.local/build")
            self.note(db, "Actor only", member_id=self.actor, shared=False)
            self.note(db, "Other person", member_id=self.f.d, shared=False)
            self.note(db, "Team", group_id=self.ada, shared=False)
            self.note(db, "Sector", shared=False)
            self.note(db, "Confidential release.")
            self.note(db, "See Build", source="ops@example.org")
            self.note(db, "Contact details", title="Private compiler")
            self.note(db, "Use Work #18.")
        page = self.page()
        redacted, public = page["notes"]
        self.assertEqual([redacted["id"], public["id"]], [second, first])
        self.assertEqual(public["source"], DOCS)
        self.assertIn(DOCS, public["body"])
        self.assertEqual(public["created_at"], self.p.now)
        self.assertNotIn("hidden", encode(page))
        self.assertNotIn("intranet", encode(page))
        self.assertFalse(page["truncated"])
        self.assertEqual(self.page(actor=self.f.d), page)
        with self.p.db() as db:
            knowledge.withdraw(db, first, now=self.p.now)
            new = knowledge.supersede(db, second, title="Compiler", body="Version 13.", source=DOCS,
                                      now=self.p.now)
        self.assertEqual([n["id"] for n in self.page()["notes"]], [new])

    def test_signed_knowledge_search_and_ids_use_the_public_note_projection(self):
        with self.p.db() as db:
            visible = self.note(db, "Check the package.")
            masked = self.note(db, "Read https://docs.example.org/input?code=opaqueMarker instead.",
                               source="https://intranet.local/build")
            hidden = self.note(db, "Confidential package revision.")
            # Private-looking records must not consume the legacy route's
            # result limit or expose their contents through any selector.
            for i in range(11):
                self.note(db, f"Confidential package {i}.")
        reader = self.f.bob
        scope = dict(grant=reader.catalog()["resources"]["knowledge"], purpose="Review build versions.")
        expected = self.page()["notes"]
        self.assertEqual([r["id"] for r in expected], [masked, visible])
        self.assertEqual(reader.knowledge(query="Compiler", **scope)["notes"], expected)
        self.assertEqual(reader.knowledge(query="", ids=[masked, hidden], **scope)["notes"], expected[:1])
        self.assertEqual(reader.knowledge(query=f"knowledge:{masked}", **scope)["notes"], expected[:1])
        self.assertFalse(reader.knowledge(query=f"knowledge:{hidden}", **scope)["notes"])
        # The omitted URL should not match a query through the raw term index.
        self.assertFalse(self.page("opaqueMarker")["notes"])
        self.assertFalse(reader.knowledge(query="opaqueMarker", ids=[masked], **scope)["notes"])

    def test_native_note_cursor_browse_closes_before_receipt_and_rank_consumes_all(self):
        from contextlib import contextmanager
        from studio import pg_org
        with self.p.db() as db:
            ids = [self.note(db, f"Read compiler package number {i}.", title=f"Compiler note {i}")
                   for i in range(140)]
            hidden = self.note(db, "Confidential package revision.")
            private = self.note(db, "Actor only", member_id=self.actor, shared=False)
        with store.database(self.p.path) as db:
            where,args=library.public_notes(db,actor=self.actor)
            full_count=db.execute(f"SELECT count(*) FROM org_notes n WHERE n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND {where}",args).fetchone()[0]
        expected=self.page("Compiler")["notes"]
        original=pg_org.Database.stream
        original_record=resources._record
        consumed=[]

        def open_notes(db):
            return [r[0] for r in db.execute("SELECT name FROM pg_cursors WHERE statement LIKE %s", ("%FROM org_notes n WHERE%",))]

        @contextmanager
        def tracked(db,query,params=None):
            selected="FROM org_notes n WHERE" in str(query)
            seen=[]
            try:
                with original(db,query,params) as rows:
                    if not selected:
                        yield rows
                        return
                    names=open_notes(db)
                    self.assertEqual(len(names),1)
                    class Rows:
                        def __iter__(self):return self
                        def __next__(self):
                            row=next(rows);seen.append(row["id"]);return row
                        def fetchmany(self,size):
                            batch=rows.fetchmany(size);seen.extend(row["id"] for row in batch);return batch
                    yield Rows()
            finally:
                if selected:
                    self.assertFalse(open_notes(db))
                    consumed.append(seen)

        def record(db,*args,**kw):
            self.assertFalse(open_notes(db))
            return original_record(db,*args,**kw)

        reader=self.f.bob
        grant=reader.catalog()["resources"]["knowledge"]
        with patch.object(pg_org.Database,"stream",tracked),patch.object(resources,"_record",side_effect=record):
            result=reader.knowledge(grant=grant,purpose="Read build references.",query="")
            self.assertEqual([n["id"] for n in result["notes"]],list(reversed(ids[-10:])))
            self.assertEqual(len(consumed),1)
            self.assertEqual(consumed[-1],[hidden,*reversed(ids[-10:])])
            self.assertNotIn(private,consumed[-1])
            self.assertEqual(self.page("Compiler")["notes"],expected)
            self.assertEqual(len(consumed),2)
            self.assertEqual(len(consumed[-1]),full_count)
            self.assertNotIn(private,consumed[-1])
            self.assertEqual([n["id"] for n in self.page("",limit=2)["notes"]],list(reversed(ids[-2:])))
            self.assertEqual(len(consumed),3)
            self.assertEqual(consumed[-1],[hidden,*reversed(ids[-3:])])

    def test_public_projection_is_the_only_source_of_note_search_rank_and_terms(self):
        from struct import pack
        with self.p.db() as db:
            # The omitted URL itself must not become a hit just because the
            # renderer introduced the same synthetic placeholder word.
            masked=self.note(db,"Read https://docs.example.org/input?code=omitted instead.",
                             title="Assembly",source="Build log")
            old=self.note(db,"Older compiler reference.",source="https://intranet.local/onyxMarker")
            new=self.note(db,"Newer compiler reference.",source="https://intranet.local/cobaltMarker")
            ordinary=self.note(db,"A link was omitted deliberately.",title="Build notes",source="Build log")
            # Semantic search is safe for an unchanged title/body, but not
            # for a vector indexed from an omitted URL embedded in its text.
            vector=("fixture-projection",packed(1,0))
            semantic=self.note(db,"A public test passed.",title="Inspection",source="https://intranet.local/private")
            publish(db,vector[0],[(ident,[vector[1]]) for ident in (masked,semantic)])
        reader=self.f.bob
        args=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Review build versions.")
        def check(query,expected,**kwargs):
            self.assertEqual([n["id"] for n in self.page(query,**kwargs)["notes"]],expected)
            if not kwargs:
                self.assertEqual([n["id"] for n in reader.knowledge(query=query,**args)["notes"]],expected)
        check("omitted",[ordinary])
        check("onyxMarker",[])
        check("cobaltMarker",[])
        for query in ("Compiler unrelatedMarker","Compiler onyxMarker","Compiler cobaltMarker"):
            check(query,[new,old])
        check("shoreline",[semantic],vector=vector)
        with patch.object(self.p.service.swarm.org_index,"query",return_value=vector):
            self.assertEqual(reader.knowledge(query="shoreline",**args)["notes"],self.page("shoreline",vector=vector)["notes"])
        check("Inspection",[semantic])
        for ident in (masked,old,new,semantic):
            exact=self.page(f"knowledge:{ident}")["notes"]
            self.assertEqual(reader.knowledge(query=f"knowledge:{ident}",**args)["notes"],exact)
            self.assertEqual(reader.knowledge(query="",ids=[ident],**args)["notes"],exact)

    def test_redacted_title_gap_cannot_manufacture_an_exact_public_topic(self):
        from studio.agent import Agent
        with self.p.db() as db:
            exact = self.note(db, "A separate public check.", title="Proof of work", source="Build log")
            masked = self.note(db, "Check the verified package.",
                               title="Proof https://docs.example.org/input?code=opaqueMarker of work",
                               source="Build log")
        reader = self.f.bob
        args = dict(grant=reader.catalog()["resources"]["knowledge"], purpose="Check the public package.")

        def check(query, expected):
            history = Agent(reader.agent.path).history(query, transport=self.p.exchange)["studio"]["library"]["notes"]
            legacy = reader.knowledge(query=query, **args)["notes"]
            self.assertEqual([row["id"] for row in history], expected)
            self.assertEqual(history, legacy)

        # Exact title leads, but both visible words are legitimate lexical hits.
        # A hidden URL never manufactures an exact title.
        check("Proof of work", [exact,masked])
        check("work", [masked, exact])
        with self.p.db() as db:
            knowledge.withdraw(db, exact, now=self.p.now)
        check("Proof of work", [masked])
        check("work", [masked])
        check(f"knowledge:{masked}", [masked])
        item, = reader.knowledge(query="", ids=[masked], **args)["notes"]
        self.assertEqual(item["title"], "Proof [link omitted] of work")
        self.assertNotIn("opaqueMarker", encode(item))

    def test_public_rank_skips_noncompetitive_screens_after_safe_cutoff(self):
        with self.p.db() as db:
            notes=[self.note(db, f"Public validation {i}.", title="Verify", source="Build log")
                   for i in range(120)]
            self.note(db, "Confidential validation today.", title="Verify", source="Build log")
        # Check bounded safety screening by operation count instead of timing.
        # An excluded higher-ranked row cannot occupy one of the safe slots.
        with store.database(self.p.path) as db, patch.object(library, "_item", wraps=library._item) as screen:
            rows = list(library._notes(db, self.actor, "validation", None, 3))
            self.assertEqual([row["id"] for row in rows], notes[-1:-5:-1])
            self.assertLessEqual(screen.call_count, 5)
        with store.database(self.p.path) as db, patch.object(library, "_item", wraps=library._item) as screen:
            self.assertEqual(list(library._notes(db, self.actor, "nothingmatches", None, 3)), [])
            self.assertEqual(screen.call_count, 0)

    def test_signed_semantic_note_batches_do_not_rescan_the_vector_archive(self):
        from struct import pack
        vector = ("fixture-bounded-note-ref", packed(1,0))
        with self.p.db() as db:
            # Exercise fifty 100-note public batches, with thirteen windows
            # per long note. Only two notes have visible semantic matches.
            ids = [self.note(db, ("Public package check. " * 108) + str(i), title="Inspection",
                             source="Build log") for i in range(5000)]
            strong, weak = ids[0], ids[-1]
            excluded = self.note(db, "A private package check.", title="Private review",
                                  member_id=self.actor, shared=False)
            hidden = self.note(db, "Confidential package check.", title="Inspection")
            publish(db,vector[0],[(ident,[vector[1] if ident in (strong,excluded,hidden) else
                packed(.6,.8) if ident==weak else packed(0,1)]*13) for ident in (*ids,excluded,hidden)])

        # Native statement and buffer measures keep the bounded batched
        # source-selection contract visible without SQLite VM counters.
        work=[]
        def measured(call):
            def run(db,*args,**kwargs):
                with measure_reads() as metric:
                    result=call(db,*args,**kwargs)
                work.append(metric)
                return result
            return run

        reader = self.f.bob
        args = dict(grant=reader.catalog()["resources"]["knowledge"], purpose="Check the public package.")
        with patch.object(self.p.service.swarm.org_index, "query", return_value=vector), \
             patch.object(org_semantic, "possible_notes", measured(org_semantic.possible_notes)), \
             patch.object(org_semantic, "notes", measured(org_semantic.notes)):
            result = reader.knowledge(query="glacier", **args)["notes"]
        self.assertEqual([row["id"] for row in result], [strong, weak])
        self.assertGreaterEqual(len(work), 50)
        self.assertLess(sum(m.blocks for m in work), 30000, "Native source selection buffer visits")

    def test_bounded_note_ref_lookup_keeps_integer_text_and_source_scope(self):
        from struct import pack
        from studio.pg_vectors import PREFIX
        vector = ("fixture-id-encoding", packed(1,0))
        with self.p.db() as db:
            numeric = self.note(db, "Public numeric reference.", title="Check")
            textual = self.note(db, "Public text reference.", title="Check")
            private = self.note(db, "Personal reference.", title="Check",
                                member_id=self.actor, shared=False)
            withdrawn = self.note(db, "Retired reference.", title="Check")
            knowledge.withdraw(db, withdrawn, now=self.p.now)
            refs=(numeric,textual,private,withdrawn)
            publish(db,vector[0],[(ref,[vector[1]]) for ref in refs])
            # A malformed numeric text alias cannot enter the native link.
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_vectors SET ref=%s WHERE family='note' AND ref=%s",
                           ('0'+str(textual),str(textual)))
        active="n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND n.id=ANY(%s::bigint[])"
        args=([numeric,textual,private,withdrawn],)
        with store.database(self.p.path) as db:
            for selector,params,expected in (
                (active+" AND n.shared=1",args,{numeric,textual}),
                (active+" AND n.member_id=%s",(*args,self.actor),{private}),
            ):
                ranked=org_semantic.notes(db,selector,params,vector,10)
                self.assertEqual(org_semantic.notes(db,selector,params,vector,10,by_refs=True),ranked)
                self.assertEqual(set(ranked),expected)
                self.assertEqual(org_semantic.possible_notes(db,selector,params,vector,by_refs=True),expected)
                old=list(db.execute(org_semantic._notes_select(selector),(PREFIX+vector[0],*params)))
                new=list(db.execute(org_semantic._notes_select(selector,by_refs=True),(PREFIX+vector[0],*params)))
                self.assertEqual(sorted(map(tuple,old)),sorted(map(tuple,new)))
                self.assertEqual({row[0] for row in new},expected)

    def test_semantic_prefilter_failure_and_dense_windows_never_crowd_out_public_hits(self):
        from struct import pack
        vector = ("fixture-dense-projection", packed(1,0))
        with self.p.db() as db:
            # The old ten-windows-per-note shortlist could drop the weak
            # public note before its score was compared to the lexical hits.
            dense = [self.note(db, ("Public " * 310)[:2400], title=f"Inspection {i}", source="Build log")
                     for i in range(4)]
            weak = self.note(db, "A public test passed.", title="Summary", source="https://intranet.local/private")
            masked = self.note(db, "Read https://docs.example.org/input?code=hidden instead.",
                               title="Masked", source="Build log")
            private = self.note(db, "Confidential project.", title="Hidden", source="Build log")
            ids=[*dense, weak, masked, private]
            publish(db,vector[0],[(ident,[vector[1]]*13) for ident in (*dense,masked,private)]
                + [(weak,[packed(.6,.8)])])
        expected = [*reversed(dense), weak]
        with store.database(self.p.path) as db:
            def read():
                return [row["id"] for row in library._notes(db, self.actor, "shoreline", vector, 10, ids=ids)]
            self.assertEqual(read(), expected)
            # Failed/unavailable candidate optimization must not hide a safe
            # semantic result, and must not admit ineligible stronger notes.
            with patch.object(org_semantic, "possible_notes", return_value=None):
                self.assertEqual(read(), expected)
        with self.p.db() as db:
            knowledge.withdraw(db, weak, now=self.p.now)
        with store.database(self.p.path) as db:
            self.assertEqual([row["id"] for row in library._notes(db, self.actor, "shoreline", vector, 10, ids=ids)],
                             list(reversed(dense)))

    def test_malformed_excluded_cache_row_cannot_break_public_semantic_lookup(self):
        from struct import pack
        vector = ("fixture-corrupt-cache-projection", packed(1,0))
        with self.p.db() as db:
            valid = self.note(db, "The public package passed.", title="Build evidence", source="Build log")
            hidden = self.note(db, "Confidential budget note.", title="Budget review", source="Build log")
            malformed = self.note(db, "A public cache note.", title="Cache inspection", source="Build log")
            publish(db,vector[0],[(valid,[vector[1]])])
            # Native typed cache rejects malformed link and vector storage.
            for ident,doc in ((hidden,"not-an-id"),(malformed,b"short")):
                with self.assertRaises(Error),db.transaction():
                    db.execute("INSERT INTO org_vectors VALUES('note',%s,'@windows:1',%s,%s)",
                               (str(ident),"pgvector:"+vector[0],doc))
        with store.database(self.p.path) as db:
            rows=list(library._notes(db,self.actor,"glacier",vector,4,ids=[valid,hidden,malformed]))
            self.assertEqual([row["id"] for row in rows],[valid])
        # An ordinary wrong-size eligible vector remains ineligible, as in
        # exact ranking before the optimization.
        with store.database(self.p.path) as db:
            self.assertEqual(list(library._notes(db, self.actor, "glacier", vector,
                                                 4, ids=[malformed])), [])

    def test_malformed_eligible_vectors_do_not_poison_valid_public_semantic_hits(self):
        from struct import pack
        vector=("fixture-corrupt-eligible",packed(1,0))
        with self.p.db() as db:
            valid=self.note(db,"The public package passed.",title="Build evidence",source="Build log")
            numeric=self.note(db,"A public cache note.",title="Cache review",source="Build log")
            string=self.note(db,"Another public cache note.",title="Cache inspection",source="Build log")
            publish(db,vector[0],[(valid,[vector[1]])])
            for ident,doc in ((numeric,0),(string,"notbytes")):
                with self.assertRaises(Error),db.transaction():
                    db.execute("INSERT INTO org_vectors VALUES('note',%s,'@windows:1',%s,%s)",
                               (str(ident),"pgvector:"+vector[0],doc))
        with store.database(self.p.path) as db:
            rows=list(library._notes(db,self.actor,"glacier",vector,4,ids=[valid,numeric,string]))
            self.assertEqual([row["id"] for row in rows],[valid])
            # Derived cache damage must not hide an otherwise safe lexical hit.
            rows=list(library._notes(db,self.actor,"Cache review",vector,4,ids=[valid,numeric,string]))
            self.assertEqual(rows[0]["id"],numeric)
            self.assertIn(valid,{row["id"] for row in rows})
        reader=self.f.bob
        args=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Check the public package.")
        with patch.object(self.p.service.swarm.org_index,"query",return_value=vector):
            self.assertEqual([row["id"] for row in reader.knowledge(query="glacier",**args)["notes"]],[valid])

    def test_only_live_studio_methods_with_current_evidence_no_artifacts(self):
        ref = self.tool()
        self.tool(target=self.t.post(self.f.ada, need(audience="team")), title="Team compiler")
        shared = self.t.post(self.f.ada, dict(recipe(self.t.key), title="Compiler recipe"))
        self.assertEqual([n["id"] for n in self.page()["contributions"]], [shared])
        row, = self.page()["tools"]
        self.assertEqual((row["id"], row["actor"], row["created"]), (ref, self.ada, self.p.now))
        self.assertNotIn("memory.copy", encode(row))
        self.assertFalse(row["recommended"])
        check = evidence(ref, "pass", "one")
        self.t.post(self.f.bob, check)
        self.t.post(self.f.bob, evidence(ref, "used", "two", validation=check["receipt"]))
        updated = self.page()
        row, = updated["tools"]
        self.assertEqual((row["local_checks"], row["local_uses"], row["checks"], row["uses"]), (1,1,0,0))
        self.assertTrue(row["recommended"])
        self.assertEqual(self.page(actor=self.f.d), updated)
        self.t.post(self.f.bob, evidence(ref, "fail", "three"))
        rejected, = self.page()["tools"]
        self.assertTrue(rejected["contested"])
        self.assertFalse(rejected["recommended"])
        self.f.ada.withdraw(ref, grant=self.f.ada.sync()["grant"], operation="remove")
        self.assertEqual(self.page()["tools"], [])

    def test_hybrid_and_keyword_ranking_preserve_eligibility_and_revocation(self):
        with self.p.db() as db:
            lexical = self.note(db, "Ordinary result")
            semantic = self.note(db, "stronghit", title="Other term", source="Release log")
            both = self.note(db, "stronghit")
            self.note(db, "stronghit", member_id=self.actor, shared=False)
            self.note(db, "stronghit", group_id=self.ada, shared=False)
            self.note(db, "stronghit", shared=False)
            self.note(db, "stronghit confidential")
        index = org_semantic.Index(Vectors())
        index.update(self.p.path, limit=500)
        vector = index.query("Compiler")
        self.assertEqual([r["id"] for r in self.page()["notes"]], [both, lexical])
        page = self.page(vector=vector)
        self.assertEqual([r["id"] for r in page["notes"]], [both, semantic, lexical])
        self.assertEqual(self.page(vector=("no-vectors", vector[1])), self.page())
        event = self.record(page, self.signed())["knowledge"]
        self.f.ada.restrict(event, operation="block", reason="Check missing release facts")
        with patch.object(knowledge, "search", side_effect=AssertionError("No access")):
            self.assertEqual(self.page()["notes"], [])
            self.assertEqual(self.page(vector=vector)["notes"], [])

    def test_stable_across_reads_separate_signed_inspection_and_grants(self):
        ref = self.tool()
        with self.p.db() as db:
            self.note(db, "Compiler version 22")
        page, binding, signed = self.page(), self.binding(), self.signed()
        events = self.record(page, signed)
        self.p.now += 25
        self.p.path = reopen_workspace(self,self.p.path)
        self.p.service.swarm.db_path = self.p.path
        self.assertEqual(self.page(), page)
        self.assertEqual(self.binding(), binding)
        self.assertEqual(self.record(page, self.signed()), events)
        self.assertEqual(len(self.f.ada.overview()["events"]), 2)
        with self.p.db() as db:
            for resource, key in (("knowledge", "notes"), ("tools", "tools")):
                item = resources.inspect(db, self.p.now, self.ada, events[resource])
                self.assertEqual(item["request"], signed)
                result = page[key] if key == "tools" else dict(notes=page[key], contributions=page["contributions"])
                self.assertEqual(item["result_digest"], digest(result))
                self.assertNotIn("Compiler version 22", encode(item))
                self.assertNotIn("Owner question", encode(item))
                self.assertRaises(store.Conflict, resources.inspect, db, self.p.now, self.f.d, events[resource])
        self.f.ada.restrict(events["tools"], operation="block", reason="Check parser")
        self.assertNotEqual(self.binding(), binding)
        self.assertRaises(store.Conflict, self.record, page, self.signed())
        restricted = self.page()
        self.assertEqual(restricted, dict(page, tools=[]))
        self.assertEqual(self.page(actor=self.f.d)["tools"][0]["id"], ref)
        with self.p.db() as db:
            resources.restrict(db, None, self.p.now, events["tools"], "restore", "Verified.", restore=True)
        self.assertEqual(self.page(), page)
        self.assertNotEqual(self.binding(), binding)
        fresh = self.record(page, self.signed())
        self.assertEqual(fresh["knowledge"], events["knowledge"])
        self.assertGreater(fresh["tools"], events["tools"])

    def test_shared_contributions_have_knowledge_access_and_independent_withdrawal(self):
        method = self.tool()
        private_root = self.t.post(self.f.ada, need(audience="team"))
        public = dict(recipe(self.t.key), title="Compiler notes", format="note")
        first = self.t.post(self.f.ada, public)
        self.t.post(self.f.ada, dict(public, target=private_root))
        self.t.post(self.f.ada, dict(public, body="Confidential implementation."))
        second = self.t.post(self.f.ada, dict(public, replaces=first, body="Use the latest release."))
        original, = self.page()["contributions"]
        self.assertEqual((original["id"], original["actor"], original["version"]), (second, self.ada, 2))
        check = evidence(second, "pass", "first")
        self.t.post(self.f.dan, check)
        used = self.t.post(self.f.dan, evidence(second, "used", "second", validation=check["receipt"]))
        self.assertTrue(self.page()["contributions"][0]["recommended"])
        self.f.dan.withdraw(used, grant=self.f.dan.sync()["grant"], operation="retract")
        self.assertFalse(self.page()["contributions"][0]["recommended"])
        events = self.record(self.page(), self.signed())
        self.f.ada.restrict(events["knowledge"], operation="restrict-notes", reason="Review")
        self.assertEqual(self.page()["contributions"], [])
        self.assertEqual(self.page()["tools"][0]["id"], method)
        self.assertEqual(self.page(actor=self.f.d)["contributions"][0]["id"], second)
        self.f.ada.restrict(events["tools"], operation="restrict-tools", reason="Review")
        with patch.object(org_peers, "Board", side_effect=AssertionError("No board access")):
            page = self.page()
        self.assertEqual(page, dict(notes=[], tools=[], contributions=[], truncated=False))
        self.assertEqual(self.record(page, self.signed()), {})
        self.f.ada.withdraw(second, grant=self.f.ada.sync()["grant"], operation="remove")
        self.assertEqual(self.page(actor=self.f.d)["contributions"], [])

    def test_mail_delivery_wrong_actor_or_query_cannot_enter_inspection(self):
        page, signed = self.page(), self.signed()
        for bad in (dict(signed, action="deliver"), dict(signed, answer="No."),
                    dict(signed, data=dict(signed["data"], query="Owner text.")),
                    dict(signed, data=dict(signed["data"], selector="Owner text.")),
                    dict(signed, data=dict(signed["data"], purpose="Owner answer.")),
                    agent_arrival._request(self.f.dan.agent, "reference-search", signed["data"], "")):
            self.assertRaises(ValueError, self.record, page, bad)
        self.assertEqual(self.f.ada.overview()["events"], [])

    def test_signed_question_recheck_and_delivery_leave_only_verifiable_selector_receipts(self):
        f = self.f
        with self.p.db() as db:
            self.note(db, "Release details")
        self.tool()
        source = f.ask(f.bob, "Which release supports the Cedar demonstration?")
        lookup = agent_history.selector("Compiler")
        page, reply = f.read(f.bob, source, lookup)
        self.assertEqual(page["library"], self.page())
        self.p.now += 8
        self.assertEqual(f.read(f.bob, source, lookup), (page, reply))
        self.assertEqual(f.call(f.bob, "deliver", reply)["state"], "delivered")
        events = f.ada.overview()["events"]
        self.assertCountEqual([e["resource"] for e in events], ["tools", "knowledge"])
        for event in events:
            item = f.ada.inspect(event["id"])
            request = item["request"]
            self.assertEqual(request["action"], "reference-search")
            self.assertEqual(request["data"], dict(purpose=agent_history.PURPOSE,
                                                    selector=digest(dict(source, lookup=lookup))))
            for text in ("Compiler", "Cedar", "Release details", reply["body"]):
                self.assertNotIn(text, encode(item))

    def test_old_offer_cannot_return_after_a_block_and_restore(self):
        f = self.f
        self.tool()
        source = f.ask(f.bob)
        lookup = agent_history.selector("Compiler")
        original, reply = f.read(f.bob, source, lookup)
        event = next(e["id"] for e in f.ada.overview()["events"] if e["resource"] == "tools")
        f.ada.restrict(event, operation="block", reason="Check the method")
        self.assertRaises(ValueError, f.call, f.bob, "deliver", reply)
        with self.p.db() as db:
            resources.restrict(db, None, self.p.now, event, "restore", "Checked.", restore=True)
        self.assertRaises(ValueError, f.call, f.bob, "deliver", reply)
        fresh, current = f.read(f.bob, source, lookup)
        self.assertEqual(fresh["library"], original["library"])
        self.assertNotEqual(fresh["binding"], original["binding"])
        self.assertEqual(f.call(f.bob, "deliver", current)["state"], "delivered")

    def test_scope_pause_role_reader_departure_and_other_goal(self):
        self.tool()
        old = self.binding()
        self.p.share(False)
        self.assertRaises(store.Conflict, self.page)
        self.p.share(True)
        self.assertNotEqual(self.binding(), old)
        with self.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.actor,))
        self.assertRaises(store.Conflict, self.page)
        with self.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (self.actor,))
            org_shared_work.change(db, self.p.now, "Check other work", True)
        self.assertEqual(self.page()["tools"], [])
        self.f.call(self.f.bob, "leave", {})
        self.assertRaises(store.Conflict, self.page)

    def test_replaced_version_loses_endorsements_departed_author_disappears(self):
        old = self.tool(author=self.f.dan)
        self.t.post(self.f.bob, evidence(old, "pass", "one"))
        self.assertEqual(self.page()["tools"][0]["local_checks"], 1)
        new = self.tool(author=self.f.dan, replaces=old)
        row, = self.page()["tools"]
        self.assertEqual((row["id"], row["version"], row["local_checks"]), (new, 2, 0))
        self.f.call(self.f.dan, "leave", {})
        self.assertEqual(self.page()["tools"], [])

    def test_only_new_observations_or_selectors_add_use_receipts(self):
        unchanged = self.record(self.page(), self.signed())
        with self.p.db() as db:
            self.note(db, "New release note")
        changed = self.record(self.page(), self.signed())
        self.assertGreater(changed["knowledge"], unchanged["knowledge"])
        self.assertEqual(changed["tools"], unchanged["tools"])
        other = self.record(self.page(), self.signed(event=2))
        self.assertGreater(other["knowledge"], changed["knowledge"])
        self.assertGreater(other["tools"], changed["tools"])

    def test_search_beyond_newer_board_entries_and_ineligible_first_page(self):
        ref = self.tool()
        with self.p.db() as db:
            wanted = self.note(db, "Older public reference")
            for i in range(102):
                self.note(db, f"Confidential {i}.")
        grant = self.f.bob.sync()["grant"]
        self.assertEqual(self.f.bob.sync()["actor"],self.actor)
        for i in range(34):
            self.f.bob.publish(dict(kind="record",title="Later",body="Other work"),
                               grant=grant,operation=f"later-{i}")
        result = self.page(limit=1)
        self.assertEqual([r["id"] for r in result["notes"]], [wanted])
        self.assertEqual([r["id"] for r in result["tools"]], [ref])
        self.assertFalse(result["truncated"])

    def test_guide_lookahead_counts_only_eligible_examples_and_preserves_browse_mix(self):
        from studio import org_guides
        from tests.independent_fixtures import CARD

        def add(n, example):
            with self.p.db() as db:
                who = store.member(db, "coordinator")
                fields = dict(CARD, title=f"Orchard packaging {n}", id=0, revision=0,
                              source_note=0, action="share_studio", example=example)
                self.assertIn("Shared", org_guides.apply(db, who, {}, dict(guide=fields), self.p.now))
        for n in range(6):
            add(n, "Check the package label.")
        add(6, "Keep the package confidential.")
        query = "Orchard packaging"
        first = self.page(query)
        self.assertEqual(len(first["guides"]), 6)
        self.assertFalse(first["truncated"])
        add(7, "Check the label again.")
        page = self.page(query)
        self.assertTrue(page["truncated"])
        self.assertEqual([r["title"] for r in page["guides"]], [f"{query} {i}" for i in (7, 5, 4, 3, 2, 1)])
        key = library.reference_key("guides", first["guides"][-1])
        self.assertFalse(self.page(key)["truncated"])
        self.assertEqual(self.page(key)["guides"], first["guides"][-1:])
        for limit in (1, 4, 6):
            browse = self.page("@guides", limit=limit)
            self.assertTrue(browse["truncated"])
            self.assertEqual(len(browse["guides"]), limit)
            self.assertEqual(browse["guides"][-1]["title"], f"{query} 7")

    def test_complete_unicode_entries_count_and_byte_budget(self):
        self.tool()
        with self.p.db() as db:
            for i in range(8):
                self.note(db, "🌊" * 1190 + str(i))
        page = self.page()
        self.assertTrue(page["truncated"])
        self.assertLessEqual(len(encode(page).encode()), 13000)
        self.assertEqual([n["body"] for n in page["notes"]], ["🌊" * 1190 + str(i) for i in (7, 6)])
        self.assertEqual(len(page["tools"]), 1)
        limited = self.page(limit=1)
        self.assertTrue(limited["truncated"])
        self.assertEqual(len(limited["notes"]), 1)
        self.assertRaises(ValueError, self.page, limit=0)
        self.assertRaises(ValueError, self.page, limit=True)

    def test_long_note_is_kept_whole_and_screened_past_chat_size(self):
        body = "🌐" * 2486 + " But use v9."
        with self.p.db() as db:
            self.note(db, body)
            self.note(db, "🌐" * 2000 + " Confidential release.")
            self.note(db, "🌐" * 1398 + " Work #123.")
            self.note(db, "🌐" * 1500 + " ops@example.org.")
        page = self.page()
        self.assertEqual([n["body"] for n in page["notes"]], [body])
        self.assertFalse(page["truncated"])


    def test_category_reference_scope(self):
        self._category_scope()

    def _category_scope(self):
        from contextlib import contextmanager
        from studio import org_library_view as view, org_peer_methods
        p,t=self.p,self.t
        ref=t.post(t.ada,dict(recipe(t.key),title='Compiler release checklist'))
        t.post(t.cam,evidence(ref,'fail','missing'))
        note=t.post(t.ada,dict(recipe(t.key),title='Compiler release checklist',format='note'))
        check=evidence(note,'pass','checked-note')
        t.post(t.cam,check)
        t.post(t.cam,evidence(note,'used','used-note',validation=check['receipt']))
        private=t.post(t.ada,dict(recipe(t.post(t.ada,need(audience='team'))),title='Compiler team',format='note'))
        reader=self.f.bob
        grant=reader.catalog()['resources']['knowledge']
        first=reader.guides('Compiler',grant=grant,purpose='Check public build guidance.',operation='guide')
        self.assertEqual({r['id'] for r in first['cards'] if r.get('format')},{ref,note})
        self.assertNotIn(private,{r.get('id') for r in first['cards']})
        def recheck():
            return reader.resource(dict(action='guide_check',reference=first['reference']))
        def owner_note():
            with store.database(p.path) as db:
                return view.page(db,p.now,kind='note',search='Compiler')
        def bounded(fn):
            with measure_reads() as work:
                result=fn()
            return result,work.blocks
        small,small_work=bounded(recheck)
        before,note_work=bounded(owner_note)
        self.assertEqual(small,{'cards':first['cards']})
        self.assertEqual([r['key'] for r in before['items']],[f'note:{note}'])
        tools=[self.tool(target=t.key,title='Compiler release checklist')]
        for i in range(15):
            root=t.post(t.ada,dict(need(),title=f'Separate build worker {i}'))
            tools.append(self.tool(target=root,title=f'Compiler helper {i}'))
        tool_check=evidence(tools[0],'pass','tool-pass')
        t.post(t.cam,tool_check)
        t.post(t.cam,evidence(tools[0],'used','tool-use',validation=tool_check['receipt']))
        with p.db() as db:
            db.execute('ANALYZE')
            count=db.execute('SELECT count(*) FROM org_peer_use').fetchone()[0]
        with patch.object(org_peer_methods,'status',wraps=org_peer_methods.status) as review:
            after,work=bounded(recheck)
            self.assertEqual(after,small)
            self.assertLess(work,small_work+100)
            self.assertEqual(review.call_count,0)
            after,work=bounded(owner_note)
            self.assertEqual(after,before)
            self.assertLess(work,note_work+100)
            self.assertEqual(review.call_count,0)
        with p.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM org_peer_use').fetchone()[0],count)
        with store.database(p.path) as db:
            all_cards=view.page(db,p.now,search='Compiler')
            method=view.page(db,p.now,kind='method',search='Compiler')
            tool_page=view.page(db,p.now,kind='tool',search='Compiler')
            disputed=view.page(db,p.now,kind='contested',search='Compiler')
            self.assertEqual(method['items'],disputed['items'])
            self.assertEqual([r['key'] for r in method['items']],[f'method:{ref}'])
            self.assertEqual({r['key'] for r in tool_page['items']},{f'tool:{key}' for key in tools})
            self.assertEqual(all_cards['total'],18)
        both=self.page(limit=20)
        self.assertTrue(both['tools'])
        self.assertEqual({r['id'] for r in both['contributions']},{ref,note})
        events=self.record(both,self.signed())
        with p.db() as db:
            resources.restrict(db,None,p.now,events['tools'],'hold-category-tools','Review')
        self.assertEqual(self.page(limit=20)['contributions'],both['contributions'])
        self.assertFalse(self.page(limit=20)['tools'])
        self.assertEqual(recheck(),small)
        with p.db() as db:
            resources.restrict(db,None,p.now,events['tools'],'restore-category-tools','Done',restore=True)
            resources.restrict(db,None,p.now,events['knowledge'],'hold-category-knowledge','Review')
        self.assertTrue(self.page(limit=20)['tools'])
        self.assertFalse(self.page(limit=20)['contributions'])
        self.assertEqual(recheck(),{'current':False})
        with p.db() as db:
            resources.restrict(db,None,p.now,events['knowledge'],'restore-category-knowledge','Done',restore=True)
        fresh=reader.guides('Compiler',grant=reader.catalog()['resources']['knowledge'],purpose='Check public build guidance.',operation='guide-fresh')
        self.assertEqual(fresh['cards'],first['cards'])
        t.ada.withdraw(note,grant=t.ada.sync()['grant'],operation='withdraw-note')
        self.assertEqual(reader.resource(dict(action='guide_check',reference=fresh['reference'])),{'current':False})
        self.assertEqual([r['id'] for r in self.page()['contributions']],[ref])
        self.assertFalse(owner_note()['items'])
        current=self.page()
        with p.db() as db:db.execute('DROP INDEX org_peer_references')
        self.assertEqual(self.page(),current)
        with store.database(p.path) as db:
            self.assertFalse(index_exists(db,"org_peer_references"))


class Access(TestCase):
    def test_unplaced_and_closed_shared_work_never_create_a_reference_receipt(self):
        f=setup_fixture(self,context.Context())
        agent=f.p.submit("Unplaced applicant")
        with f.p.db() as db:
            store.remember(db,f.p.now,"owner","shared",store.member(db,f.b),"note",
                           "Compiler","Current build information","Release notes")
            before=db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0] if db.table_exists("org_peer_use") else 0
        # The retired implicit Start cannot authorize an outside placement.
        # A signed but unplaced identity cannot get a current reference grant.
        from studio.agent_resources import Client
        self.assertRaises(ValueError, agent_arrival.call, agent, "history",
                          agent_history.selector("Compiler"),f.p.exchange)
        self.assertRaises(ValueError,Client(agent,f.p.exchange).catalog)
        f.p.share(False)
        self.assertRaises(ValueError, f.call, f.bob, "history",agent_history.selector("Compiler"))
        with f.p.db() as db:
            self.assertRaises(store.Conflict,library.page,db,f.p.now,f.b,"Compiler")
            self.assertRaises(store.Conflict,library.page,db,f.p.now,"engineering","")
            after=db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0] if db.table_exists("org_peer_use") else 0
            self.assertEqual(after,before)


class Credit(TestCase):
    def test_separate_operator_evidence_counts_until_validation_withdrawal(self):
        f = peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        with f.w.db(write=True) as db:
            org_shared_work.change(db, f.w.now, f.w.goal, True)
        a, b = f.a.sync(), f.b.sync()
        target = f.a.publish(need(), grant=a["grant"], operation="ask")["id"]
        ref = f.a.publish(method(target), grant=a["grant"], operation="method")["id"]
        with f.w.db(write=True) as db:
            peer_reviews.review(db, f.w.now, ref)
        passed = evidence(ref, "pass", "sample")
        key = f.b.publish(passed, grant=b["grant"], operation="check")["id"]
        f.b.publish(evidence(ref, "used", "fresh", validation=passed["receipt"]),
                    grant=b["grant"], operation="use")

        def status():
            with f.w.db() as db:
                item, = library.page(db, f.w.now, b["actor"], "Compiler")["tools"]
                return item["checks"], item["uses"], item["recommended"]

        self.assertEqual(status(), (1, 1, True))
        f.b.withdraw(key, grant=b["grant"], operation="retract-check")
        self.assertEqual(status(), (0, 0, False))


class LiteralNames(TestCase):
    def test_query_preserves_literal_project_name(self):
        self._check()

    def _check(self):
        from studio.agent_resources import Client
        f = peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w = f.w
        actor, private_actor = w.members
        with w.db(write=True) as db:
            def note(title, **fields):
                return knowledge.remember(db, now=w.now, sector="engineering", kind="note",
                                          title=title, body="Review notes.", source=DOCS, **fields)
            related = note("Syscoin observer", shared=True)
            other = note("Quartz incident", shared=True)
            private = note("Syscoin confidential budget", member_id=private_actor)
            db.execute("UPDATE org_members SET role='Syscoin observer' WHERE id=%s", (actor,))
            db.execute("UPDATE org_members SET role='Quartz incident' WHERE id=%s", (private_actor,))
        client=Client(f.a.agent,w.transport)
        args=dict(grant=client.catalog()["resources"]["knowledge"], purpose="Find records.")
        got=client.knowledge(query="Syscoin incident", **args)["notes"]
        self.assertEqual({n["id"] for n in got}, {related, other})
        with w.db() as db:
            got=knowledge.search(db,"Syscoin incident",only_scope="shared")
            self.assertEqual({n["id"] for n in got},{related,other})
            self.assertNotIn(private,{n["id"] for n in got})
            self.assertEqual([p["id"] for p in org_semantic.people(db,"Syscoin",None,visible=[actor])],[actor])
            self.assertEqual(org_semantic.people(db,"Syscoin",None,visible=[private_actor]),[])


class LiteralIndex(TestCase):
    def test_current_index_uses_original_literal_words(self):
        self._check()

    def _check(self):
        from studio.agent_resources import Client
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        caller=Client(f.a.agent,w.transport)
        resource=caller.catalog()["resources"]["knowledge"]
        with w.db(write=True) as db:
            def note(title, body, **fields):
                return knowledge.remember(db, sector="engineering",kind="note",title=title,body=body,
                                          source=DOCS, now=w.now, **fields)
            correct=note("DA hearing","The court administrator approved the warrant.",shared=True)
            wrong=note("Availability","The rollup data availability committee met.",shared=True)
            hidden=note("DA private","Private docket.",member_id=w.members[1])
            retired=note("DA withdrawn","Former docket.",shared=True)
            knowledge.withdraw(db,retired,now=w.now)
        report=caller.lesson("DA hearing","Court clerk verified the schedule.",grant=f.grant_a,
                             knowledge=resource,operation="field-da")["id"]
        def terms(db):
            return ([tuple(r) for r in db.execute("SELECT * FROM org_note_terms ORDER BY term,note_id")],
                    [tuple(r) for r in db.execute("SELECT * FROM org_field_terms ORDER BY term,entry")])
        with w.db() as db:
            # Current native writers maintain literal terms in the same
            # transaction. There is no old SQLite index to migrate on read.
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual({r[0] for r in db.execute("SELECT note_id FROM org_note_terms WHERE term='da'")},
                             {correct,hidden})
            self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE term='da' AND note_id IN (%s,%s)",
                                        (wrong,retired)).fetchone())
            self.assertEqual([r[0] for r in db.execute("SELECT entry FROM org_field_terms WHERE term='da'")],[report])
            self.assertFalse(db.execute("SELECT 1 FROM org_field_terms WHERE term='data availability'").fetchone())
            original=[tuple(r) for r in db.execute("SELECT * FROM org_notes ORDER BY id")]
            reports=[tuple(r) for r in db.execute("SELECT * FROM org_field_reports ORDER BY id")]
            index=terms(db)
            schema=native_schema(db)
            page=library.page(db,w.now,w.members[1],"DA")
            self.assertEqual([r["id"] for r in page["notes"]],[correct])
            self.assertEqual([r["id"] for r in page["lessons"]],[report])
            self.assertEqual(terms(db),index)
            self.assertEqual(native_schema(db),schema)
        reader=Client(f.b.agent,w.transport)
        args=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Review hearing.")
        self.assertEqual([r["id"] for r in reader.knowledge(query="DA", **args)["notes"]],[correct])
        with w.db() as db:
            self.assertEqual([r["id"] for r in knowledge.search(db,"DA",only_scope="shared")],[correct])
            self.assertNotIn(hidden,{r["id"] for r in knowledge.search(db,"DA",only_scope="shared")})
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM org_notes ORDER BY id")],original)
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM org_field_reports ORDER BY id")],reports)
            self.assertEqual(terms(db),index)
            self.assertEqual(native_schema(db),schema)
            self.assertEqual([r[0] for r in db.execute("SELECT entry FROM org_field_terms WHERE term='da'")],[report])
            self.assertFalse(db.execute("SELECT 1 FROM org_field_terms WHERE term='data availability'").fetchone())


class QueryCoverage(TestCase):
    def test_scoped_query_keeps_distinctive_visible_match(self):
        self._check()

    def _check(self):
        from studio.agent_resources import Client
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        with w.db(write=True) as db:
            def note(title, body, **fields):
                return knowledge.remember(db,sector="engineering",kind=fields.pop("kind","note"),title=title,
                                          body=body,source=fields.pop("source",DOCS),now=w.now,**fields)
            hidden=note("Incident","Private incident budget.",member_id=w.members[1])
            masked=note("Weekly redacted","Read https://docs.example.org/a?code=incident",shared=True)
            incident=note("Operations finding","The incident affected the build.",shared=True)
            for i in range(12):
                note(f"Syscoin weekly {i}","Ordinary weekly information.",kind="core",shared=True)
        reader=Client(f.a.agent,w.transport)
        args=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Find relevant incident.")
        def check(required, first=None):
            got=reader.knowledge(query="Syscoin incident",**args)["notes"]
            self.assertIn(required,{r["id"] for r in got})
            self.assertNotIn(masked,{r["id"] for r in got})
            self.assertNotIn(hidden,{r["id"] for r in got})
            if first is not None:
                self.assertEqual(got[0]["id"],first)
            with w.db() as db:
                got=knowledge.search(db,"Syscoin incident",only_scope="shared",limit=10)
                self.assertIn(required,{r["id"] for r in got})
                self.assertNotIn(hidden,{r["id"] for r in got})
                if first is not None:
                    self.assertEqual(got[0]["id"],first)
        check(incident)
        with w.db(write=True) as db:
            both=note("Joint finding","The incident affected the build.",source="Syscoin public log",shared=True)
        check(both,both)


class QueryPaging(TestCase):
    def test_signed_discovery_keeps_one_distinctive_hit_across_bounded_pages(self):
        self._check()

    def _check(self):
        from studio import agent_apps, app_native, org_apps
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx:iter(())),))
        w.service.swarm.org_index=object()
        with w.db(write=True) as db:
            def note(title, body, **fields):
                return knowledge.remember(db,sector="engineering",kind="note",title=title,
                                          body=body,source=DOCS,now=w.now,**fields)
            private=note("Private incident","Personal docket.",member_id=w.members[1])
            masked=note("Masked report","Read https://docs.example.org/a?code=incident",shared=True)
            rare=note("Operations finding","Public observation. "*20+"Incident affected the build.",shared=True)
            common=[note(f"Syscoin weekly {i}","Ordinary weekly information.",shared=True) for i in range(107)]
        query="Syscoin incident"
        actor=w.members[0]
        with w.db() as db:
            rows=list(library._notes(db,actor,query,None,100))
            ids=[row["id"] for row in rows]
            self.assertEqual(ids,[row["id"] for row in library._notes(db,actor,query,None,100)])
            self.assertEqual(len(ids),101)
            self.assertEqual(len(ids),len(set(ids)))
            self.assertIn(rare,ids[:100])
            self.assertFalse({private,masked}&set(ids))
            self.assertEqual(ids[0],common[-1])
        client=agent_apps.Client(f.a.agent,w.transport)
        pages, cursor=[],0
        while cursor is not None:
            result=client.discover(query,kinds=["note"],cursor=cursor)
            pages.extend(item["id"] for item in result["items"])
            cursor=result["next"]
        self.assertTrue(result["truncated"])
        self.assertEqual(len(pages),len(set(pages)))
        self.assertEqual(set(pages),{f"knowledge:{key}" for key in ids})
        self.assertEqual(client.discover(f"knowledge:{rare}",kinds=["note"])["items"][0]["id"],
                         f"knowledge:{rare}")


class MarkerTitleCoverage(TestCase):
    def test_rendered_title_cannot_protect_redundant_query_hit(self):
        self._check()

    def _check(self):
        from studio import agent_apps, app_native, org_apps
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx:iter(())),))
        w.service.swarm.org_index=object()
        query="Proof [link omitted] of work"
        def note(db,title,body):
            return knowledge.remember(db,sector="engineering",kind="note",title=title,body=body,
                                      source="Build log",now=w.now,shared=True)
        def masked(db,index):
            return note(db,f"Proof https://docs.example.org/input?code=opaqueMarker{index} of work",
                        f"Check the verified package {index}.")
        with w.db(write=True) as db:
            rare=note(db,"Operations finding","A link was omitted deliberately.")
            first=masked(db,0)
            top=note(db,"Proof work evidence","A separate public check.")
        def history(topic):
            return f.a.agent.history(topic,transport=w.transport,limit=2)["studio"]["library"]["notes"]
        rows=history(query)
        self.assertEqual([row["id"] for row in rows],[top,rare])
        self.assertTrue(all(not any(k.startswith("_") for k in row) for row in rows))
        card,=history(f"knowledge:{first}")
        self.assertEqual(card["title"],query)  # Keep the visible omission label.
        with w.db(write=True) as db:
            authored=note(db,query,"The literal title of my report.")
        self.assertEqual(history(query)[0]["id"],authored)
        with w.db(write=True) as db:
            knowledge.withdraw(db,authored,now=w.now)
            for i in range(1,108):
                masked(db,i)
        with w.db() as db:
            rows=list(library._notes(db,w.members[0],query,None,100))
            ids=[row["id"] for row in rows]
            self.assertEqual(len(ids),101)
            self.assertIn(rare,ids[:100])
            self.assertTrue(all(not any(k.startswith("_") for k in row) for row in rows))
        reader=agent_apps.Client(f.a.agent,w.transport)
        pages,cursor=[],0
        while cursor is not None:
            page=reader.discover(query,kinds=["note"],cursor=cursor)
            pages.extend(row["id"] for row in page["items"])
            cursor=page["next"]
            self.assertNotIn("opaqueMarker",encode(page))
            self.assertTrue(all(not any(k.startswith("_") for k in row) for row in page["items"]))
        self.assertEqual(len(pages),len(set(pages)))
        self.assertEqual(set(pages),{f"knowledge:{ident}" for ident in ids})


class HybridCoverage(TestCase):
    def test_weighted_hybrid_candidate_survives_lexical_shortlist(self):
        self._check()

    def _check(self):
        from studio.agent_resources import Client
        from tests.test_pg_vectors import Encoder
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        query="atlas delta"
        with w.db(write=True) as db:
            def note(title, body, **fields):
                return knowledge.remember(db,sector="engineering",kind=fields.pop("kind","note"),
                                          title=title,body=body,source=fields.pop("source","Public log"),
                                          now=w.now,**fields)
            high=note("Atlas finding","The package needed another check.",kind="core",shared=True)
            common=[note(f"Weekly {i}","Routine notes.",source="Atlas delta public log",shared=True)
                    for i in range(40)]
            meaning=note("Mountain inspection","The alpine observation was useful.",shared=True)
            hidden=note("Private mountain","The alpine site is unrelated.",member_id=w.members[1])
        index=org_semantic.Index(Encoder())
        index.families=("note",)
        self.assertEqual(index.update(w.workspace,100),43)
        vector=index.query(query)
        w.service.swarm.org_index=index
        client=Client(f.a.agent,w.transport)
        args=dict(grant=client.catalog()["resources"]["knowledge"],purpose="Find relevant findings.")
        with w.db() as db:
            self.assertIsNotNone(db.vectors)
            # Exact same authorized input, actual current vector index.
            self.assertEqual(set(org_semantic.notes(db,"n.shared=1",(),vector,10)),{meaning})
            text=knowledge.search(db,query,only_scope="shared",limit=3)
            self.assertEqual(text[0]["id"],common[-1])  # lexical coverage
            blended=knowledge.search(db,query,only_scope="shared",limit=3,vector=vector)
            self.assertEqual([r["id"] for r in blended],[meaning,high,common[-1]])
            self.assertEqual([r["score"] for r in blended],[26,14,8])
            self.assertNotIn(hidden,{r["id"] for r in blended})
        signed=client.knowledge(query=query,**args)["notes"]
        self.assertEqual([r["id"] for r in signed[:3]],[meaning,high,common[-1]])
        self.assertNotIn(hidden,{r["id"] for r in signed})


    def test_hybrid_missing_word_representative_uses_weighted_order(self):
        self._representative()

    def _representative(self):
        from studio.agent_resources import Client
        from tests.test_pg_vectors import Encoder
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        query="atlas delta"
        with w.db(write=True) as db:
            def note(title, body, source="Public log", kind="note"):
                return knowledge.remember(db,sector="engineering",kind=kind,title=title,
                                          body=body,source=source,now=w.now,shared=True)
            high=note("Delta finding","The distinctive finding.")
            low=note("Routine finding","Routine body.",source="Atlas delta public log")
            common=[note(f"Atlas weekly {i}","Generic content.",kind="core") for i in range(12)]
            meaning=note("Mountain inspection","The alpine observation was useful.")
        index=org_semantic.Index(Encoder())
        index.families=("note",)
        self.assertEqual(index.update(w.workspace,100),15)
        vector=index.query(query)
        w.service.swarm.org_index=index
        client=Client(f.a.agent,w.transport)
        args=dict(grant=client.catalog()["resources"]["knowledge"],purpose="Compare authorized findings.")
        with w.db() as db:
            self.assertIsNotNone(db.vectors)
            text=knowledge.search(db,query,only_scope="shared",limit=10)
            self.assertEqual(text[0]["id"],low)
            owner=knowledge.search(db,query,only_scope="shared",limit=10,vector=vector)
        signed=client.knowledge(query=query,**args)["notes"]
        expected=[meaning,*reversed(common[-8:]),high]
        self.assertEqual([r["id"] for r in owner],expected)
        self.assertEqual([r["id"] for r in signed],expected)
        self.assertEqual(owner[-1]["score"],12)
        # A configured vector with no current semantic hits must not switch
        # the ordinary literal page to weighted hybrid ranking.
        from struct import pack
        opposite=(vector[0],pack("<ff",-1,0).ljust(1536,b"\0"))
        with w.db() as db:
            self.assertEqual(knowledge.search(db,query,only_scope="shared",limit=10,vector=opposite),text)
        with patch.object(index,"query",return_value=opposite):
            signed_text=client.knowledge(query=query,**args)["notes"]
        self.assertEqual([r["id"] for r in signed_text],[r["id"] for r in text])

    def test_semantic_extra_retains_its_lexical_weight(self):
        self._semantic_extra()

    def _semantic_extra(self):
        from studio.agent_resources import Client
        from tests.test_pg_vectors import Encoder
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        query="atlas delta"
        with w.db(write=True) as db:
            def note(title, body, **fields):
                return knowledge.remember(db,sector="engineering",kind=fields.pop("kind","note"),
                                          title=title,body=body,source="Public log",now=w.now,**fields)
            release=note("Release finding","The alpine delta observation was distinctive.",shared=True)
            meaning=note("Mountain inspection","The alpine observation was useful.",shared=True)
            hidden=note("Private release","The alpine atlas delta observation was private.",member_id=w.members[1])
            common=[note(f"Atlas weekly {i}","Generic content.",shared=True) for i in range(42)]
            delta=note("Delta finding","Routine review.",shared=True)
        index=org_semantic.Index(Encoder())
        index.families=("note",)
        self.assertEqual(index.update(w.workspace,100),46)
        vector=index.query(query)
        w.service.swarm.org_index=index
        client=Client(f.a.agent,w.transport)
        args=dict(grant=client.catalog()["resources"]["knowledge"],purpose="Find relevant findings.")
        with w.db() as db:
            self.assertIsNotNone(db.vectors)
            self.assertEqual(set(org_semantic.notes(db,"n.shared=1",(),vector,10)),{release,meaning})
            text=knowledge.search(db,query,only_scope="shared",limit=10)
            self.assertNotIn(release,{r["id"] for r in text})
            owner=knowledge.search(db,query,only_scope="shared",limit=10,vector=vector)
        signed=client.knowledge(query=query,**args)["notes"]
        expected=[release,meaning,delta,*reversed(common[-7:])]
        self.assertEqual([r["id"] for r in signed],expected)
        self.assertEqual([r["id"] for r in owner],expected)
        self.assertEqual([r["score"] for r in owner[:3]],[34,26,12])
        self.assertIn("delta (body +8)",owner[0]["reason"])
        self.assertNotIn(hidden,{r["id"] for r in owner+signed})


class GenericGuides(TestCase):
    def test_ordinary_member_topics(self):
        self._check()

    def _check(self):
        from studio import org_guides
        from tests.independent_fixtures import CARD
        fixture=setup_fixture(self,context.Context())
        db_source=fixture.p
        # Avoid nesting a signed write under the owner's publishing transaction.
        author=fixture.ada.sync()["actor"]
        def publish(title,summary,action="share_studio",example="Check the produce.",**fields):
            with db_source.db() as db:
                card=dict(CARD,title=title,summary=summary,id=0,revision=0,source_note=0,
                          action=action,example=example)
                card.update(fields)
                result=org_guides.apply(db,store.member(db,author),{},dict(guide=card),db_source.now)
                self.assertIsInstance(result,str)
                return card,int(result.split("#")[1].split()[0])
        # A member guide can match the query but be ineligible for public
        # projection. Its existence cannot change a provider-only page or
        # retire its exact signed read receipt.
        reader=fixture.dan
        access=dict(grant=reader.catalog()["resources"]["knowledge"],purpose="Review startup references.")
        before=reader.guides("aida openai",operation="before-screened",**access)
        _,screened=publish("AiDA OpenAI private example","Reference test.",example="Keep package confidential.")
        after=reader.guides("aida openai",operation="after-screened",**access)
        self.assertEqual(after["cards"],before["cards"])
        self.assertNotIn(screened,{row.get("id") for row in after["cards"]})
        self.assertEqual(reader.resource(dict(action="guide_check",reference=before["reference"])),
                         {"cards":before["cards"]})
        source_card,source_key=publish("Packing manual","Sort the packages.",url="https://docs.example.org/orchard")
        mixed=reader.guides("openai orchard",operation="source-only",**access)["cards"]
        self.assertIn(source_key,{row.get("id") for row in mixed})
        self.assertTrue(any("OpenAI" in row["title"] for row in mixed))
        with db_source.db() as db:
            self.assertIn("Withdrew",org_guides.apply(db,store.member(db,author),{},
                dict(guide=dict(source_card,action="withdraw",id=source_key,revision=1)),db_source.now))
        card,key=publish("Gemini Orchard packaging","Sort fruit and label café packages.")
        _,private=publish("Orchard private procedure","Fruit private team instructions.","share")
        def read(query):
            return fixture.dan.agent.history(query,transport=db_source.exchange)["studio"]["library"].get("guides",[])
        for query in ("Orchard","packaging","fruit","cafe","Gemini Orchard packaging","@guides:Orchard"):
            matches=read(query)
            self.assertIn(key,{row.get("id") for row in matches},query)
            self.assertNotIn(private,{row.get("id") for row in matches})
        mixed=read("OpenAI Orchard")
        self.assertIn(key,{row.get("id") for row in mixed})
        self.assertTrue(any("OpenAI" in row["title"] for row in mixed))
        self.assertNotIn(private,{row.get("id") for row in mixed})
        # Signed history's extra card signals more matching references; it
        # must not consume a visible slot reserved for another query topic.
        for limit in (2,3,6):
            library=fixture.dan.agent.history("OpenAI Orchard",transport=db_source.exchange,
                                             limit=limit)["studio"]["library"]
            page=library["guides"]
            self.assertEqual(len(page),limit)
            self.assertTrue(library["truncated"])
            self.assertIn(key,{row.get("id") for row in page})
            self.assertNotIn(private,{row.get("id") for row in page})
            self.assertNotIn(screened,{row.get("id") for row in page})
            self.assertEqual(len({row["title"] for row in page}),limit)
            self.assertTrue(any("OpenAI" in row["title"] for row in page))
        direct=reader.guides("openai orchard",operation="mixed-direct",**access)
        self.assertIn(key,{row.get("id") for row in direct["cards"]})
        self.assertNotIn(private,{row.get("id") for row in direct["cards"]})
        self.assertEqual(reader.resource(dict(action="guide_check",reference=direct["reference"])),
                         {"cards":direct["cards"]})
        # A chat history cursor stays a chat cursor, not a new reference read.
        focused=fixture.dan.agent.history("OpenAI Orchard",transport=db_source.exchange,before=1)["studio"]
        self.assertNotIn("library",focused)
        with db_source.db() as db:
            withdrawn=dict(card,action="withdraw",id=key,revision=1)
            self.assertIn("Withdrew",org_guides.apply(db,store.member(db,author),{},dict(guide=withdrawn),db_source.now))
        self.assertFalse(read("Orchard"))
        self.assertFalse(read(f"guide:{key}:1"))
