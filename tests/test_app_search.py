"""Unified search on real in-memory signed placements, owner and participant views."""
from dataclasses import dataclass
from struct import pack
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_chat, agent_history, agent_store, app_mcp, app_search, app_semantics
from studio import org_arrivals, org_arrival_context
from studio import org_knowledge, org_multilingual, org_semantic
from studio import org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_org_agent_library, test_org_people_chat
from tests import test_peer_records as peers
from tests.test_peer_records import evidence, need, recipe


@dataclass
class Context:
    db: object
    now: int
    actor: str
    row: object = None

    @property
    def owner(self):
        return self.actor == "owner"

    @property
    def human(self):
        return self.actor.startswith("human-")

    @property
    def agent(self):
        return not (self.owner or self.human)


EXTERNAL = dict(id="provider", name="Transit", revision="4", enabled=True, provider="Orbit",
                description="Parcel shipping", _operations=["locate_box", "locate_box"],
                permissions={"invoke":True}, server={"location":"Never exposed"})
NATIVE = dict(id="studio.parcel", name="Dispatch", revision="1", enabled=True, native=True,
              description="Service schedules", _tools=[
                  dict(name="inspect", title="Parcel arrival", description="Delivery estimates",
                       version="abc", inputSchema={"hidden":"Never exposed"})])


class Encoder(org_multilingual.Multilingual):
    def __init__(self):
        self.inputs = []

    def encode(self, texts, *, query=False):
        self.inputs.extend(texts)
        def vector(text):
            sign = 1 if query or "Parcel" in text else -1
            return self.tag, pack("<384f", *([sign/384**.5]*384))
        return [vector(text) for text in texts]


class Search(TestCase):
    def setUp(self):
        self.f = f = test_org_agent_library.Library()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p = f.p
        self.enterContext(patch.dict(app_semantics._VECTORS, clear=True))
        for module, name in ((app_mcp, "discovery"), (app_mcp, "invoke"), (org_arrival_context, "history")):
            self.enterContext(patch.object(module, name, side_effect=AssertionError(name)))

    def signed(self, data):
        # Exercise the worker's signing hook independently of the SDK/ingress.
        # The frozen transport does not yet invoke that hook for discovery.
        original = agent_arrival._signed
        def sign(key, domain, fields, **options):
            if fields.get("action") == "apps" and "intent" not in fields["data"]:
                agent_history.sign_intent(key, fields)
            return original(key, domain, fields, **options)
        with patch.object(agent_arrival, "_signed", sign):
            return agent_arrival._request(self.f.f.bob.agent, "apps", dict(data), "")

    def search(self, query, *, agent=False, apps=(), index=None, change=None, **options):
        data = dict(action="discover", query=query, **options)
        packet = self.signed(data) if agent else None
        with store.database(self.p.path, write=agent) as db:
            intent = row = None
            actor = "owner"
            if agent:
                row, fields, _, _ = org_arrivals.application(db, packet)
                actor = row["member"]
                data, intent = agent_history.verify_intent(packet)
                db.execute("UPDATE org_arrivals SET serial=%s WHERE id=%s", (fields["serial"], row["id"]))
            plan = app_search.prepare(Context(db, self.p.now, actor, row), data, iter(apps), intent)
        scores = plan.score(index)
        if change:
            change()
        with store.database(self.p.path, write=agent) as db:
            return plan.finish(Context(db, self.p.now, actor, row), iter(apps), scores)

    def test_owner_and_signed_find_prefer_literal_alias_words(self):
        health,state=(dict(EXTERNAL,id=key,name=key,_operations=[]) for key in ("health_tax","state_tax"))
        for agent in (True,False):
            for apps in ([health,state],[state,health]):
                for query,expected in (("state tax","state_tax"),("health tax","health_tax"),
                                       ("state_tax","state_tax")):
                    with self.subTest(agent=agent,query=query,apps=apps):
                        result=self.search(query,agent=agent,apps=apps,kinds=["app"])
                        self.assertEqual(result["items"][0]["id"],expected)
                        self.assertEqual(len(result["items"]),2)
            self.assertEqual([r["id"] for r in self.search("state tax",agent=agent,
                apps=[health],kinds=["app"])["items"]],["health_tax"])

    def test_owner_and_signed_find_keep_literal_identifier_terms(self):
        for query,good,bad in (("HTTP logs","http_logs","server_logs"),
                              ("HTTP logs","http_logs","logs_http"),
                              ("IT contacts","it_contacts","sales_contacts"),
                              ("US states","us_states","canada_states"),
                              ("branch IN","branch_in","branch_out")):
            apps=[dict(EXTERNAL,id=key,name=key,_operations=[]) for key in (bad,good)]
            for agent in (True,False):
                for ordered in (apps,apps[::-1]):
                    with self.subTest(query=query,agent=agent,ordered=ordered):
                        result=self.search(query,agent=agent,apps=ordered,kinds=["app"])
                        self.assertEqual([r["id"] for r in result["items"]],[good,bad])

    def test_owner_and_signed_find_literal_lookup_is_case_independent(self):
        from itertools import product
        for token in ("http","it","https","pdf"):
            operation="read_"+token+"_history"
            target=dict(EXTERNAL,id="exact-provider",name="Target",_operations=[operation])
            decoy=dict(EXTERNAL,id="other-provider",name="Other",description="It is the HTTP policy.",
                       _operations=["server_history"])
            forms=["".join(c.upper() if bit else c.lower() for c,bit in zip(token,case))
                   for case in product((0,1),repeat=len(token))]
            mixed="".join(c.upper() if i%2 else c.lower() for i,c in enumerate(token))
            inverse="".join(c.lower() if i%2 else c.upper() for i,c in enumerate(token))
            for agent in (True,False):
                for query in dict.fromkeys((*forms,"show "+token,"show "+token.upper(),"show "+mixed,
                              "SHOW "+token.upper(),"What is "+token.title(),"WHAT IS "+token.upper(),
                              token+" please",token.upper()+" PLEASE",inverse+" please")):
                    with self.subTest(query=query,agent=agent):
                        result=self.search(query,agent=agent,apps=[decoy,target],kinds=["app","operation"])
                        self.assertEqual({(r["kind"],r["app"]) for r in result["items"]},
                                         {("app","exact-provider"),("operation","exact-provider")})
        target=dict(EXTERNAL,id="exact-provider",name="Target",description="Release notes.",
                    _operations=["getUserProfile"])
        for agent in (True,False):
            for query in ("getUserProfile","gEtUsErPrOfIlE","get user profile","gEtUsErPrOfIlE release"):
                with self.subTest(query=query,agent=agent):
                    result=self.search(query,agent=agent,apps=[decoy,target],kinds=["app","operation"])
                    self.assertEqual({(r["kind"],r["app"]) for r in result["items"]},
                                     {("app","exact-provider"),("operation","exact-provider")})

    def test_owner_and_signed_find_qualified_spelling_alternatives(self):
        apps=[dict(EXTERNAL,id=key,name=key,_operations=[name],description="Release checks.")
              for key,name in (("snake","lookup_delivery"),("kebab","lookup-delivery"),("camel","lookupDelivery"))]
        decoy=dict(EXTERNAL,id="other",name="Other",description="Lookup delivery release checks.",_operations=["other"])
        expected={(kind,app["id"]) for app in apps for kind in ("app","operation")}
        for agent in (True,False):
            for query in ("lookupDelivery","lookupdelivery","LOOKUPDELIVERY","lOoKuPdElIvErY"):
                with self.subTest(query=query,agent=agent):
                    result=self.search(query,agent=agent,apps=[decoy,*apps],kinds=["app","operation"])
                    self.assertEqual({(r["kind"],r["app"]) for r in result["items"]},expected)
                    self.assertIn(result["items"][0]["app"],("camel",))

    def test_both_readers_one_query_and_exact_detail(self):
        f, t = self.f, self.f.t
        with self.p.db() as db:
            note = f.note(db,"Install the archive.")
            f.note(db, "Never exposed", shared=False)
        method = t.post(f.f.ada, dict(recipe(t.key), title="Compiler method"))
        tool = f.tool()
        writer = f.f.ada
        auth = writer.catalog()
        report = writer.lesson("Compiler lesson", "Build one archive.", operation="lesson-test",
                               grant=auth["grant"], knowledge=auth["resources"]["knowledge"])["id"]
        expected = {f"method:{method}", f"tool:{tool}", f"report:{report}", f"knowledge:{note}"}
        for agent in (True, False):
            cards = self.search("Compiler", agent=agent, apps=[dict(EXTERNAL, name="Compiler transit")])
            self.assertTrue(expected <= {i["id"] for i in cards["items"]})
            self.assertNotIn("Never exposed", str(cards))
            self.assertNotIn("memory.copy", str(cards))
            for key in expected:
                card, = self.search(key, agent=agent)["items"]
                self.assertEqual((card["reference"], card["id"]), (key, key))
                if key.startswith("report:"):
                    self.assertEqual((card["kind"],card["status"]),("solution","unverified"))
            self.assertEqual(self.search("knowledge:999", agent=agent, apps=[EXTERNAL])["items"], [])

    def test_find_requested_categories_preserve_projection_and_seek_only_selected_formats(self):
        self._find_categories()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_find_requested_categories_postgres(self):
        self._find_categories(postgres=True)

    def _find_categories(self, *, postgres=False):
        from contextlib import ExitStack
        import json
        from studio import org_agent_library as library, org_library_view as owner, org_peers, org_peer_resources
        from tests.native_pg_fixture import reopen_workspace
        from tests.native_pg_metrics import measure_reads, index_exists, advance_fixture_identity
        if postgres:
            previous=self.p.path
            self.p.path=self.p.service.swarm.db_path=reopen_workspace(self,previous)
            if hasattr(self.p.service,"pool"):
                self.p.service.pool=self.p.path.pool
            previous.pool.close()
        f,t,p=self.f,self.f.t,self.p
        writer=f.f.ada
        with p.db() as db:
            note=f.note(db,"Compiler public release instructions.")
            f.note(db,"Compiler private.",shared=False)
        method=t.post(writer,dict(recipe(t.key),title="Compiler method"))
        peer_note=t.post(writer,dict(recipe(t.key),title="Compiler peer note",format="note"))
        t.post(t.cam,evidence(method,"pass","checked-method"))
        tool=f.tool(title="Compiler dedicated tool")
        auth=writer.catalog()
        report=writer.lesson("Compiler lesson","Build one archive.",operation="category-report",
                             grant=auth["grant"],knowledge=auth["resources"]["knowledge"])["id"]

        # The previous readers projected all permitted formats and only then
        # filtered result cards. Compare that actual path, including signed
        # reference receipts/rank/cursor, to the new conservative prefilter.
        entries,contributions,board=owner._entries,owner._contributions,library._board
        def all_entries(*args,**kw):
            kw.pop("categories",None)
            return entries(*args,**kw)
        def all_contributions(*args,**kw):
            kw.pop("categories",None)
            return contributions(*args,**kw)
        def all_board(*args,**kw):
            kw.pop("kinds",None)
            return board(*args,**kw)
        signals=org_peers.Board._signals
        def read(query,kinds,agent,*,unfiltered=False,**options):
            projected=[]
            def seen(board,row):
                projected.append(row["id"])
                return signals(board,row)
            with ExitStack() as stack:
                work=stack.enter_context(measure_reads())
                stack.enter_context(patch.object(org_peers.Board,"_signals",seen))
                if unfiltered:
                    stack.enter_context(patch.object(owner,"_entries",all_entries))
                    stack.enter_context(patch.object(owner,"_contributions",all_contributions))
                    stack.enter_context(patch.object(library,"_board",all_board))
                out=self.search(query,agent=agent,kinds=kinds,**options)
            return out,work.blocks,len(projected)
        def compare(query,kinds,agent,**options):
            old,old_ticks,old_records=read(query,kinds,agent,unfiltered=True,**options)
            new,new_ticks,new_records=read(query,kinds,agent,**options)
            self.assertEqual(new,old)
            return new,(old_ticks,new_ticks),(old_records,new_records)
        ordinary={}
        for agent in (False,True):
            for kinds,expected in ((["tool"],{f"tool:{tool}"}),(["method"],{f"method:{method}"}),
                                  (["note"],{f"note:{peer_note}",f"knowledge:{note}"}),
                                  (["solution"],{f"report:{report}"}),
                                  (["tool","method","solution"],{f"tool:{tool}",f"method:{method}",f"report:{report}"})):
                page,ticks,seen=compare("Compiler",kinds,agent)
                self.assertEqual({r["id"] for r in page["items"]},expected)
                if kinds==["tool"]:
                    ordinary[agent]=(page,ticks[1])
                self.assertLessEqual(seen[1],seen[0])
            page,_,_=compare("Managed agent sessions",["guide"],agent)
            self.assertTrue(page["items"])
            compare("Compiler",["person","tool"],agent)
            compare("Compiler",["method","tool"],agent,author=f.ada)
            compare(f"tool:{tool}",["tool"],agent)
            compare(f"tool:{tool}",["note"],agent)
            compare("Compiler",["tool"],agent,index=org_semantic.Index(Encoder()))

        # Large active neighboring category, not a retired/withdrawn fixture.
        # Each row retains the real public branch/author/seat receipt shape.
        with p.db() as db:
            row=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(method,)).fetchone())
            start=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            fields=",".join(row);values=",".join("%("+k+")s" for k in row)
            db.executemany(f"INSERT INTO org_peer_entries({fields}) VALUES({values})",(
                dict(row,id=start+i,details=store.compact(dict(json.loads(row["details"]),title=f"Compiler retained recipe {i}")))
                for i in range(1,12001)))
            advance_fixture_identity(db,"org_peer_entries")
            db.execute("ANALYZE org_peer_entries")
        for agent in (False,True):
            page,ticks,seen=compare("Compiler",["tool"],agent)
            self.assertEqual(page,ordinary[agent][0])
            self.assertGreaterEqual(seen[0]-seen[1],12000)
            self.assertLess(ticks[1],ticks[0])
            dense,_,_=compare("Compiler",["method"],agent)
            self.assertTrue(dense["next"])
            compare("Compiler",["method"],agent,cursor=dense["next"])
        # Missing optional reference index: exact category reads remain
        # query-only projections; no opportunistic schema migration.
        with p.db() as db:
            db.execute("DROP INDEX org_peer_references")
        for agent in (False,True):
            page,_,_=compare("Compiler",["tool"],agent)
            self.assertEqual(page,ordinary[agent][0])
        with p.db() as db:
            self.assertFalse(index_exists(db,"org_peer_references"))
            event=db.execute("SELECT max(id) FROM org_peer_use WHERE actor=%s AND resource='tools'",(f.actor,)).fetchone()[0]
            org_peer_resources.restrict(db,None,p.now,event,"hold-find-tools","Review")
        unavailable,_,_=compare("Compiler",["tool"],True)
        self.assertFalse(unavailable["items"])
        with p.db() as db:
            org_peer_resources.restrict(db,None,p.now,event,"restore-find-tools","Reviewed",restore=True)
        restored,_,_=compare("Compiler",["tool"],True)
        self.assertEqual(restored,ordinary[True][0])

    def test_reference_discovery_only_hydrates_selected_roster(self):
        from studio import org_peer_access, org_guides
        from tests.independent_fixtures import CARD
        f,p=self.f,self.p
        with p.db() as db:
            note=f.note(db,"Compiler public release instructions.",title="Compiler instructions")
            private=f.note(db,"Compiler private source.",title="Compiler hidden",shared=False)
            who=store.member(db,"coordinator")
            fields=dict(CARD,title="Compiler local guide",id=0,revision=0,source_note=0,
                        action="share_studio",example="Check both sizes.")
            self.assertIn("Shared",org_guides.apply(db,who,{},dict(guide=fields),p.now))
        method=f.t.post(f.f.ada,dict(recipe(f.t.key),title="Compiler method"))
        f.t.post(f.t.cam,evidence(method,"pass","find-scope-check"))
        tool=f.tool(title="Compiler helper")
        writer=f.f.ada
        auth=writer.catalog()
        report=writer.lesson("Compiler field report","Build one archive.",operation="find-scope-report",
            grant=auth["grant"],knowledge=auth["resources"]["knowledge"])["id"]
        def add(start,end):
            with p.db() as db:
                batch=db.execute("SELECT batch FROM org_arrivals WHERE member=%s AND state='placed' ORDER BY id DESC LIMIT 1",(f.actor,)).fetchone()[0]
                root=db.execute("SELECT id FROM org_members WHERE active=1 AND rank='coordinator'").fetchone()[0]
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                    SELECT 'find-scope-'||i,%s,'studio','staff','Unrelated '||i,
                        'Unrelated','Global','','',1,1 FROM generate_series(%s::integer,%s::integer) i""",(root,start,end))
                db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                    SELECT %s,'placed','find-scope-'||i,'find-scope-'||i,'old',1,
                        'find-scope-'||i,'key-'||i FROM generate_series(%s::integer,%s::integer) i""",(batch,start,end))
                db.execute("ANALYZE org_members,org_arrivals")
        def sample():
            full=[]; scoped=[]
            projection=org_peer_access._roster_projection
            def observed(db,actors=None):
                result=projection(db,actors)
                if actors is None: full.append(len(result[0]))
                else: scoped.append(len(result[0]))
                return result
            with patch.object(org_peer_access,"_roster_projection",side_effect=observed):
                out={}
                for name,query,kinds,opts in (
                    ("note",f"knowledge:{note}",["note"],{}),
                    ("method",f"method:{method}",["method"],{}),
                    ("tool",f"tool:{tool}",["tool"],{}),
                    ("field",f"report:{report}",["solution"],{}),
                    ("guide","Compiler local guide",["guide"],{}),
                    ("mixed","Compiler",["note","method","tool","guide","solution"],{}),
                    ("author","Compiler",["method","tool"],{"author":f.ada}),
                    ("semantic","Parcel",["note","method","tool","guide","solution"],{"index":org_semantic.Index(Encoder())}),
                    ("citation_default",f"method:{method}",["person","note","method","tool","guide","solution"],{}),
                ):
                    out[name]=self.search(query,agent=True,kinds=kinds,**opts)
            with p.db() as db:
                receipts=sorted(tuple(r) for r in db.execute("SELECT resource,result_digest FROM org_peer_use WHERE actor=%s ORDER BY id",(f.actor,)))
            self.assertEqual(full,[])
            return out,receipts,sum(scoped)
        sparse,receipts0,selected0=sample()
        for name,ident in (("note",f"knowledge:{note}"),("method",f"method:{method}"),
                           ("tool",f"tool:{tool}"),("field",f"report:{report}"),
                           ("citation_default",f"method:{method}")):
            self.assertEqual([r["id"] for r in sparse[name]["items"]],[ident],name)
        self.assertEqual(sparse["guide"]["items"][0]["title"],"Compiler local guide")
        self.assertNotIn(f"knowledge:{private}",{r["id"] for page in sparse.values() for r in page["items"]})
        self.assertTrue(receipts0)
        add(1,1000)
        medium,receipts1,selected1=sample()
        add(1001,4096)
        dense,receipts2,selected2=sample()
        self.assertEqual(medium,sparse)
        self.assertEqual(dense,sparse)
        self.assertEqual(receipts1,receipts0)
        self.assertEqual(receipts2,receipts0)
        self.assertGreater(selected0,0)
        self.assertEqual((selected1,selected2),(selected0,selected0))
        # Source withdrawal remains current even for an exact saved citation.
        with p.db() as db:
            org_knowledge.withdraw(db,note,now=p.now)
        self.assertFalse(self.search(f"knowledge:{note}",agent=True,kinds=["note"])["items"])


    def test_eligible_roles_only_and_identifiers_before_titles(self):
        for agent in (True, False):
            page = self.search("coordinator", agent=agent, kinds=["person"])
            self.assertEqual(page["items"][0]["id"], "coordinator")
            row = page["items"][0]
            self.assertEqual(set(row), {"kind", "id", "title", "description"}|({"joined_at", "rank", "sector", "relation"} if agent else set()))
            self.assertIn(row, self.search(row["description"], agent=agent, kinds=["person"])["items"])

    def test_native_metadata_and_enabled_external_names_without_any_provider_read(self):
        cards = self.search("locate_box", apps=[EXTERNAL, dict(EXTERNAL, id="second"), NATIVE])
        actions = [r for r in cards["items"] if r["kind"] == "operation"]
        self.assertEqual([r["id"] for r in actions], ["provider:locate_box", "second:locate_box"])
        self.assertTrue(all(not a["native"] and "version" not in a for a in actions))
        self.assertNotIn("Never exposed", str(cards))
        self.assertNotIn("_operations", str(cards))
        app, = self.search("locate_box", apps=[dict(EXTERNAL, enabled=False)])["items"]
        self.assertEqual((app["kind"], app["enabled"]), ("app",False))
        self.assertNotIn("locate_box", str(app))
        item, = self.search("Delivery estimates", apps=[NATIVE], kinds=["operation"])["items"]
        self.assertEqual((item["operation"], item["version"], item["native"]), ("inspect","abc",True))
        self.assertNotIn("Never exposed", str(item))

    def test_stable_operation_keys_keep_case_colons_and_long_names(self):
        long = "x" * 128
        apps = [dict(EXTERNAL, id="s"*96, _operations=[long, "a:B", "a:b"]),
                dict(EXTERNAL, id="method", _operations=["17", "a:b"])]
        rows = self.search("a:b", apps=apps, kinds=["operation"])["items"]
        self.assertEqual([r["operation"] for r in rows[:2]], ["a:b", "a:b"])
        for name in (long, "a:B", "17"):
            result = self.search(name, apps=apps, kinds=["operation"])["items"][0]
            self.assertEqual(result["operation"], name)
            self.assertLessEqual(len(result["id"]), 160)
            self.assertNotEqual(result["id"], "method:17")
            self.assertEqual(self.search(result["id"], apps=apps, kinds=["operation"])["items"][0], result)

    def test_one_large_provider_does_not_hide_others_and_siblings_page_once(self):
        apps = [dict(EXTERNAL, id=f"transit{i}", name=f"Transit {i}",
                     _operations=[f"transit_run_{j}" for j in range(16 if i==0 else 1)]) for i in range(6)]
        for kinds in (["operation"], ["app","operation"]):
            def page(cursor):
                return self.search("transit", apps=apps, kinds=kinds, cursor=cursor)
            first = page(0)
            self.assertEqual({row["app"] for row in first["items"]}, {a["id"] for a in apps})
            result, ids = first, []
            while True:
                ids.extend(row["id"] for row in result["items"])
                if result["next"] is None:
                    break
                result = page(result["next"])
            self.assertEqual(len(ids), 21 + (6 if "app" in kinds else 0))
            self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(self.search("transit_run_15", apps=apps)["items"][0]["id"],
                         "transit0:transit_run_15")

    def test_many_operation_names_keep_provider_meaning_and_lexical_actions(self):
        index = org_semantic.Index(Encoder())
        many = dict(EXTERNAL, id="long", description="Another app",
                    _operations=[f"run_{j}" for j in range(10)])
        with patch.object(app_semantics, "_CAPACITY", 2):
            for apps in ([many,EXTERNAL], [EXTERNAL,many]):
                results = self.search("freight", apps=apps, kinds=["app","operation"], index=index)
                self.assertEqual([row["id"] for row in results["items"]], ["provider"])
                exact = self.search("run_9", apps=apps, index=index)
                self.assertEqual(exact["items"][0]["id"], "long:run_9")
        self.assertFalse(any("run_" in text for text in index.encoder.inputs))

    def test_signed_mixed_find_encodes_its_query_once(self):
        index = org_semantic.Index(Encoder())
        page = self.search("freight", agent=True, apps=[EXTERNAL], kinds=["app","note"], index=index)
        self.assertIn("provider", {row["id"] for row in page["items"]})
        self.assertEqual(index.encoder.inputs.count("freight"), 1)

    def test_closed_shared_work_is_independent_from_app_authorization(self):
        with self.p.db() as db:
            self.f.note(db, "Compiler release")
        self.p.share(False)
        app, = self.search("Compiler", agent=True, apps=[dict(EXTERNAL,name="Compiler",enabled=False)])["items"]
        self.assertEqual(app["id"], "provider")
        self.assertFalse(self.search("Compiler", agent=True, kinds=["note"])["items"])

    def test_exact_titles_precede_newer_partials_across_sources_without_encoding(self):
        f = self.f
        with self.p.db() as db:
            note = f.note(db,"Exact release",title="Falcon compiler")
            for i in range(19):
                f.note(db,f"Later build {i}",title=f"Falcon compiler {i}")
        method = f.t.post(f.f.ada,dict(recipe(f.t.key),title="Falcon compiler"))
        index = org_semantic.Index(Encoder())
        for agent in (True,False):
            page = self.search('“FALCON    compiler”', agent=agent,index=index)
            self.assertEqual({r["id"] for r in page["items"][:2]}, {f"knowledge:{note}",f"method:{method}"})
            self.assertTrue(page["next"])
        self.assertEqual(index.encoder.inputs, [])

    def test_reference_fallback_prepares_one_canonical_query_per_page(self):
        from studio import org_agent_library
        query = "“CAFE\u0301    compiler”"
        normalized = org_agent_library.title_key(query)
        notes, methods = [], []
        for i in range(14):
            # Some publications match only after their short preview.
            title = "Café compiler" if i == 0 else f"Build record {i}"
            body = ("Ordinary build details. " * 14) + "Café compiler."
            with self.p.db() as db:
                notes.append(self.f.note(db, body, title=title))
            methods.append(self.f.t.post(self.f.f.ada, dict(recipe(self.f.t.key),
                title=title, body=body)))
        with self.p.db() as db:
            hidden = self.f.note(db,"Café compiler",title="Hidden result",shared=False)
        terms = org_knowledge._terms
        counts = []
        for agent, kind, expected in ((False,"note",notes), (True,"method",methods)):
            keys = [f"{'method' if agent else 'knowledge'}:{ref}" for ref in expected]
            cursor, seen = 0, []
            while cursor is not None:
                calls = []
                def tokenize(text, *args, **kwargs):
                    if text == normalized and not args and not kwargs:
                        calls.append(text)
                    return terms(text, *args, **kwargs)
                with patch.object(org_knowledge, "_terms", side_effect=tokenize):
                    page = self.search(query, agent=agent, kinds=[kind], cursor=cursor)
                counts.append(len(calls))
                seen.extend(row["id"] for row in page["items"])
                cursor = page["next"]
            self.assertEqual(seen[0], keys[0])
            self.assertEqual(set(seen), set(keys))
            self.assertEqual(len(seen), len(keys))
            self.assertNotIn(f"knowledge:{hidden}", seen)
        self.assertEqual(counts, [1]*len(counts))

    def test_semantic_only_signed_note_against_unshared_decoy(self):
        index = org_semantic.Index(Encoder())
        with self.p.db() as db:
            note = self.f.note(db,"Parcel location",title="Order arrivals")
            self.f.note(db,"Parcel never exposed",title="Hidden",shared=False)
        index.update(self.p.path,limit=500)
        self.assertFalse(self.search("freight",agent=True,kinds=["note"])["items"])
        rows = self.search("freight",agent=True,kinds=["note"],index=index)["items"]
        self.assertEqual([r["id"] for r in rows],[f"knowledge:{note}"])

    def test_both_rankings_restart_when_one_source_moves(self):
        for index in (None,org_semantic.Index(Encoder())):
            for agent in (False,True):
                rows = [dict(EXTERNAL,id=f"p{i}",name=f"Freight {i}") for i in range(14)]
                first = self.search("Freight",apps=rows,kinds=["app"],index=index,agent=agent)
                rows.reverse()
                second = self.search("Freight",apps=rows,kinds=["app"],index=index,
                                     agent=agent,cursor=first["next"])
                self.assertIn("first page",second["restart"])
                self.assertFalse(second["items"])

    def test_selectors_bound_to_the_entire_signed_request(self):
        packet = self.signed(dict(action="discover", query="compile", kinds=["note"]))
        with self.p.db() as db:
            row, fields, _, _ = org_arrivals.application(db, packet)
            data, intent = agent_history.verify_intent(packet)
            self.assertNotIn("compile", str(intent))
            ctx = Context(db, self.p.now, self.f.actor, row)
            self.assertRaises(ValueError, app_search.prepare, ctx, data, [])
            self.assertRaises(ValueError, app_search.prepare, ctx, dict(data, kinds=["tool"]), [], intent)
            db.execute("UPDATE org_arrivals SET serial=%s WHERE id=%s", (fields["serial"], row["id"]))
            self.assertRaises(ValueError, org_arrivals.application, db, packet)
        packet["data"]["cursor"] = 1
        self.assertRaises(ValueError, agent_history.verify_intent, packet)

    def test_only_returned_library_material_enters_the_signed_audit_after_reopen(self):
        from tests.native_pg_fixture import reopen_workspace
        with self.p.db() as db:
            note = self.f.note(db, "Compiler source material")
        page = self.search("Compiler", agent=True, kinds=["note"])
        self.assertEqual(page["items"][0]["id"], f"knowledge:{note}")
        previous=self.p.path
        self.p.path=self.p.service.swarm.db_path=reopen_workspace(self,previous)
        if hasattr(self.p.service,"pool"):
            self.p.service.pool=self.p.path.pool
        previous.pool.close()
        self.assertEqual(self.search("Compiler", agent=True, kinds=["note"]),page)
        with self.p.db() as db:
            events = db.execute("SELECT request,result_digest FROM org_peer_use WHERE actor=%s AND resource='knowledge'",
                                (self.f.actor,)).fetchall()
            self.assertEqual(len(events), 1)
            self.assertNotIn("Compiler", str(events[0]["request"]))
            self.assertIn("reference-search", events[0]["request"])
            material = self.f.page()["notes"]
            self.assertEqual(events[0]["result_digest"], agent_store.digest(dict(notes=material,contributions=[])))

    def test_revoke_knowledge_during_cpu_read_preserves_tools_on_a_fresh_search(self):
        with self.p.db() as db:
            self.f.note(db, "Compiler source")
        tool = self.f.tool()
        self.search("Compiler", agent=True)
        with self.p.db() as db:
            event = db.execute("SELECT id FROM org_peer_use WHERE actor=%s AND resource='knowledge'",
                               (self.f.actor,)).fetchone()[0]
        def revoke():
            self.f.f.ada.restrict(event, operation="block", reason="Check source.")
        self.assertRaises(store.Conflict,self.search,"Compiler",agent=True,change=revoke)
        rows = self.search("Compiler", agent=True)["items"]
        self.assertFalse(any(r["kind"]=="note" for r in rows))
        self.assertIn(f"tool:{tool}",[r["id"] for r in rows])

    def test_withdrawal_during_search_removes_card_without_a_private_fallback(self):
        with self.p.db() as db:
            note = self.f.note(db, "Release source")
        def withdraw():
            with self.p.db() as db:
                org_knowledge.withdraw(db, note, now=self.p.now)
        self.assertFalse(self.search(f"knowledge:{note}",agent=True,change=withdraw)["items"])

    def test_both_library_paths_search_beyond_the_preview(self):
        f = self.f
        key = f.t.post(f.f.ada, dict(recipe(f.t.key), body="Read the text. " * 20 + "Rebuild zirconium."))
        for agent in (True, False):
            card, = self.search("zirconium", agent=agent, kinds=["method"])["items"]
            self.assertEqual(card["reference"], f"method:{key}")
            self.assertLessEqual(len(card["description"]), 180)

    def test_app_only_does_not_touch_the_library_or_contacts(self):
        with patch("studio.org_agent_library.binding", side_effect=AssertionError("Apps only")), \
                patch("studio.org_arrival_mail._contacts", side_effect=AssertionError("Apps only")):
            row, = self.search("Transit",agent=True,apps=[EXTERNAL],kinds=["app"])["items"]
            self.assertEqual(row["id"], "provider")

    def test_guide_result_reopens_on_its_current_citation(self):
        for agent in (True, False):
            row = self.search("Managed agent sessions",agent=agent,kinds=["guide"])["items"][0]
            self.assertTrue(row["reference"].startswith("starter:"))
            self.assertEqual(self.search(row["reference"],agent=agent)["items"], [row])

    def test_signed_discovery_keeps_the_first_eligible_guide_after_screening(self):
        from studio import org_guides
        from tests.independent_fixtures import CARD
        with self.p.db() as db:
            who = store.member(db, "coordinator")
            for i in range(101):
                fields = dict(CARD, title=f"Orchard packaging {i}", id=0, revision=0, source_note=0,
                              action="share_studio", example="Keep the report confidential." if i else "Check both sizes.")
                self.assertIn("Shared", org_guides.apply(db, who, {}, dict(guide=fields), self.p.now))
        items = self.search("Orchard packaging", agent=True, kinds=["guide"])["items"]
        self.assertEqual([r["title"] for r in items], ["Orchard packaging 0"])
        self.assertEqual(self.search(items[0]["reference"], agent=True)["items"], items)

    def test_query_and_filter_bounds(self):
        for bad in ["", 0, None, "x"*161]:
            self.assertRaises(ValueError,self.search,bad)
        for bad in ([], ["person","person"], ["unknown"], ["app",{}], "person"):
            self.assertRaises(ValueError,self.search,"search",kinds=bad)
        self.assertRaises(ValueError,self.search,"search",cursor=True)

    def test_semantic_scores_only_match_current_authorized_sources(self):
        index = org_semantic.Index(Encoder())
        rows = [EXTERNAL]
        page = self.search("freight",apps=rows,index=index,kinds=["app"])
        self.assertEqual(page["items"][0]["id"], "provider")
        self.assertNotIn("Never exposed", str(index.encoder.inputs))
        changed = self.search("freight",apps=rows,index=index,kinds=["app"],change=rows.clear)
        self.assertFalse(changed["items"])

    def test_lexical_cursor_survives_warmup_hybrid_pages_restart_on_index_loss(self):
        rows = [dict(EXTERNAL, id=f"p{i}", name=f"Freight {i}",description="Delivery") for i in range(14)]
        rows.append(EXTERNAL)
        first = self.search("Freight",apps=rows,kinds=["app"])
        self.assertTrue(0 < first["next"] < 1 << 52)
        index = org_semantic.Index(Encoder())
        second = self.search("Freight",apps=rows,kinds=["app"],index=index,cursor=first["next"])
        self.assertEqual(len(second["items"]),2)
        hybrid = self.search("Freight",apps=rows,kinds=["app"],index=index)
        self.assertGreater(hybrid["next"],1 << 52)
        self.assertIn("first page", self.search("Freight",apps=rows,kinds=["app"],cursor=hybrid["next"])["restart"])


class PublishedExpertise(TestCase):
    def test_cold_sdk_self_find_waits_for_current_signed_placement(self):
        from studio import app_native,org_apps,sdk
        from tests.independent_fixtures import place
        from tests.test_agent_arrival import PROFILE
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx:iter(())),))
        with w.db(write=True) as db:
            invitation=org_arrivals.invite(db,w.now,batch=w.batch)
        client=sdk.Client.create(w.root/"self-find-cold",w.transport)
        self.assertEqual(client.join(invitation,dict(PROFILE,name="Cold self lookup"))["state"],"submitted")
        chart=w.founder.work.placements()
        candidate=next(p["application"] for p in chart["packet"]["applications"]
                       if p["name"]=="Cold self lookup" and not p["current"])
        lead=next(p["application"] for p in chart["packet"]["applications"] if p["name"]=="Engineering lead")
        placed=w.founder.work.place(chart,dict(partial=True,placements=[place(candidate,lead,"engineering",role="Reviewer")]),
                                    operation="place-cold-self")
        self.assertEqual(placed["placed"],1)
        # The exact read must follow status: a locally submitted application
        # cannot construct a placement-bound Apps client before this read.
        with self.assertRaises(ValueError):
            client.apps
        status=client.status()
        self.assertEqual(status["state"],"placed")
        row=next(r for r in client.apps.discover(status["member"],kinds=["person"])["items"]
                 if r["id"]==status["member"])
        self.assertEqual(row["description"],"Reviewer")
        self.assertEqual(row["standing"],dict(publications=0,checked=0,used=0,contested=0,adopters=0))
        self.assertNotIn("relation",row)

    def test_independent_checked_and_used_author_search_and_receipt(self):
        self._checked_and_used()

    def test_owner_knowledge_local_counts_are_only_nonindependent_members(self):
        self._mixed_evidence()

    def _mixed_evidence(self):
        from studio import app_knowledge
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        a,b=f.a,f.b
        ref=a.publish(recipe(f.offer()),grant=f.grant_a,operation="shared-output")["id"]
        # A second independently operated slot and a bare SDK signer supply
        # identical types of reports, but the latter has no host attribution.
        unknown=f.w.leads["marketing"].work
        for i,user in enumerate((b,unknown)):
            check=evidence(ref,"pass",f"check-{i}")
            grant=user.sync()["grant"]
            user.publish(check,grant=grant,operation=f"check-{i}")
            user.publish(evidence(ref,"used",f"use-{i}",validation=check["receipt"]),
                         grant=grant,operation=f"use-{i}")
        peer=a.fetch(ref,grant=f.grant_a)["record"]
        self.assertEqual((peer["checks"],peer["uses"],peer["local_checks"],peer["local_uses"]),(1,1,2,2))
        with f.w.db() as db:
            row=app_knowledge._detail(Context(db,f.w.now,"owner"),dict(query=f"method:{ref}")).data
        self.assertEqual((row["checks"], row["uses"], row["local_checks"],row["local_uses"]),(1,1,1,1))
        self.assertEqual(sum(bool(e["independent"]) for e in row["evidence"]),2)
        self.assertEqual(row["status"],"proven")

    def test_rendered_omission_is_not_search_text(self):
        self._omission()

    def _omission(self):
        from studio import app_native, org_apps, org_library_view
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        a=f.a.sync()
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx: iter(())),))
        w.service.swarm.org_index=object()
        client=agent_apps.Client(f.b.agent,w.transport)
        target=f.a.publish(need(),grant=a["grant"],operation="omission-topic")["id"]
        def publish(op, **fields):
            return f.a.publish(dict(recipe(target),**fields),grant=a["grant"],operation=op)["id"]
        masked=publish("masked",title="Ordinary build",body="Read the instructions.",
                       source="https://docs.example.org/input?code=opaqueMarker")
        body=publish("masked-body",title="Other build",body="Check https://docs.example.org/input?code=opaqueMarker")
        actual=publish("authored",title="Omitted package",body="An omitted package requires review.")
        with w.db(write=True) as db:
            note=org_knowledge.remember(db,sector="engineering",kind="note",title="Ordinary note",
                    body="Review https://docs.example.org/input?code=opaqueMarker",source="Build notes",now=w.now,shared=True)
        expected=f"method:{actual}"
        def owner_search(query,index=None):
            with w.db() as db:
                ctx=Context(db,w.now,"owner")
                plan=app_search.prepare(ctx,dict(action="discover",query=query,kinds=["method","note"]),[])
                return plan.finish(ctx,[],plan.score(index))
        def signed_search(query):
            return client.discover(query,kinds=["method","note"])
        for search in (owner_search,signed_search):
            self.assertEqual([item["id"] for item in search("omitted")["items"]],[expected])
            self.assertFalse(search("opaqueMarker")["items"])
            card,=search(f"method:{masked}")["items"]
            self.assertEqual(card["source"],"[link omitted]")
            self.assertFalse(any(k.startswith("_") for k in card))
            card,=search(f"method:{body}")["items"]
            self.assertIn("[link omitted]",card["description"])
            card,=search(f"knowledge:{note}")["items"]
            self.assertIn("[link omitted]",card["description"])
        with w.db() as db:
            result=org_library_view.page(db,w.now,search="omitted")
            self.assertEqual([row["key"] for row in result["items"]],[expected])
            detail=org_library_view.page(db,w.now,item=f"method:{masked}")["item"]
            self.assertEqual(detail["source"],"[link omitted]")
            self.assertNotIn("_search",detail)
        library=f.b.agent.history("omitted",transport=w.transport)["studio"]["library"]
        self.assertEqual([row["id"] for row in library["contributions"]],[actual])
        self.assertFalse(library["notes"])
        encoder=Encoder()
        self.assertEqual([row["id"] for row in owner_search("omitted",org_semantic.Index(encoder))["items"]], [expected])
        self.assertTrue(encoder.inputs)
        self.assertNotIn("[link omitted]", " ".join(encoder.inputs))
        self.assertNotIn("opaqueMarker", " ".join(encoder.inputs))
        # The same screened rank projection reaches the signed semantic
        # path; the actual authorized card and read receipt remain intact.
        encoder=Encoder()
        w.service.swarm.org_index=org_semantic.Index(encoder)
        with patch.dict(app_semantics._VECTORS,clear=True):
            self.assertEqual([row["id"] for row in signed_search("omitted")["items"]],[expected])
        self.assertTrue(any("Other build" in text for text in encoder.inputs))
        self.assertNotIn("[link omitted]", " ".join(encoder.inputs))
        self.assertNotIn("opaqueMarker", " ".join(encoder.inputs))

    def test_signed_lexical_page_restarts_only_on_visible_order_change(self):
        self._lexical_pages()

    def _lexical_pages(self):
        from studio import app_native, org_apps
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        a,b=f.a.sync(),f.b.sync()
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx: iter(())),))
        w.service.swarm.org_index=object()
        client=agent_apps.Client(f.b.agent,w.transport)

        # Read every unchanged authorized result using the same opaque cursor.
        with w.db(write=True) as db:
            ids=[org_knowledge.remember(db,sector="engineering",kind="note",
                    title=f"Orchard report {i}",body="A packaging observation.",
                    source="Public report",now=w.now,shared=True) for i in range(101)]
        cursor=0
        seen=[]
        while cursor is not None:
            page=client.discover("Orchard",kinds=["note"],cursor=cursor)
            seen.extend(r["id"] for r in page["items"])
            cursor=page["next"]
        self.assertEqual(len(seen),101)
        self.assertEqual(set(seen),{f"knowledge:{i}" for i in ids})

        target=f.a.publish(need(),grant=a["grant"],operation="public-topic")["id"]
        def publish(i):
            return f.a.publish(dict(recipe(target),title=f"Compiler method {i}"),
                               grant=a["grant"],operation=f"publish-{i}")["id"]
        for i in range(15):
            publish(i)

        def first():
            page=client.discover("Compiler",kinds=["method"])
            self.assertEqual(len(page["items"]),12)
            self.assertIsNotNone(page["next"])
            return page
        def more(page):
            return client.discover("Compiler",kinds=["method"],cursor=page["next"])
        def owner_page(cursor=0):
            with w.db() as db:
                ctx=Context(db,w.now,"owner")
                request=dict(action="discover",query="Compiler",kinds=["method"],cursor=cursor)
                return app_search.prepare(ctx,request,[]).finish(ctx,[],None)

        page=first()
        expected=more(page)
        hidden=f.a.publish(need(audience="team"),grant=a["grant"],operation="team-topic")["id"]
        f.a.publish(dict(recipe(hidden),title="Compiler private method"),grant=a["grant"],
                    operation="private-method")
        self.assertEqual(more(page),expected)  # A private team source cannot alter the pin.
        owner=owner_page()
        extra=publish(15)
        self.assertRaises(agent_apps.RestartSearch,more,page)
        self.assertIn("restart",owner_page(owner["next"]))
        restarted=first()
        combined=restarted["items"]+more(restarted)["items"]
        self.assertEqual(len({r["id"] for r in combined}),16)
        self.assertIn(f"method:{extra}",{r["id"] for r in combined})
        f.a.withdraw(extra,grant=a["grant"],operation="withdraw")
        self.assertRaises(agent_apps.RestartSearch,more,restarted)
        self.assertEqual(first(),page)

    def test_signed_person_discovery_reuses_current_reporting_context(self):
        self._reporting_context()

    def _reporting_context(self):
        from studio import app_native, org_apps
        from tests.independent_fixtures import place
        from tests.test_agent_arrival import PROFILE
        f=peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        w.service.apps=w.service.swarm.org_apps=org_apps.Hub(native=(
            app_native.App("studio.fixture","Fixture","Test",lambda ctx:iter(())),))
        w.service.swarm.org_index=object()
        client=agent_apps.Client(f.a.agent,w.transport)
        chat=agent_chat.Client(f.a.agent,w.transport)
        fields={"rank","sector","relation","manager","joined_at"}

        def find(actor):
            return next((row for row in client.discover(actor,kinds=["person"])["items"]
                         if row["id"]==actor),None)

        def current(actor):
            contact=next(row for row in chat.contacts()["items"] if row["id"]==actor)
            row=find(actor)
            self.assertEqual({k:row[k] for k in fields if k in row},
                             {k:contact[k] for k in fields if k in contact})
            self.assertFalse({"seat","grant","preference"}&row.keys())
            return row

        def find_ids(query, selected=client):
            return {row["id"] for row in selected.discover(query,kinds=["person"])["items"]}

        colleague=w.members[1]
        original=current(colleague)
        self.assertIn(colleague,find_ids("team peer"))
        lead=w.leads["engineering"]
        # Like any newly placed independent worker, the lead must read its
        # signed placement before opening a placement-bound client.
        placement=lead.status()
        self.assertEqual((placement["state"],placement["member"]),("placed",original["manager"]))
        reports={row["id"] for row in lead.chat.contacts(query="direct report")["items"]}
        self.assertEqual(reports,set(w.members))
        self.assertEqual(find_ids("direct report",lead.apps),reports)
        self.assertEqual(original["relation"],"team peer")
        manager=current(original["manager"])
        self.assertEqual(manager["relation"],"manager")
        # The same role/display names do not tell a requester how to report.
        other=current(w.leads["marketing"].status()["member"])
        self.assertEqual(other["description"],manager["description"])
        self.assertNotEqual(other["sector"],manager["sector"])
        self.assertEqual(other["relation"],"colleague")
        self.assertNotIn(other["id"],find_ids("team peer"))
        # Retained incomplete applications remain in the old Find name/role
        # projection, but Chat excludes them from the exact signed directory.
        # A missing manager key must also mask that manager on valid reports.
        manager_id=original["manager"]
        def key_for(actor, value=None):
            with w.db(write=value is not None) as db:
                row=db.execute("SELECT id,public_key FROM org_arrivals WHERE member=%s ORDER BY id DESC LIMIT 1",
                               (actor,)).fetchone()
                if value is not None:
                    db.execute("UPDATE org_arrivals SET public_key=%s WHERE id=%s",(value,row["id"]))
                return row["public_key"]
        for incomplete in (manager_id,colleague):
            old_key=key_for(incomplete,"")
            try:
                visible={row["id"]:row for row in chat.contacts()["items"]}
                self.assertNotIn(incomplete,visible)
                legacy=find(incomplete)
                self.assertEqual(set(legacy),{"kind","id","title","description","joined_at"})
                if incomplete==colleague:
                    self.assertNotIn(colleague,find_ids("team peer"))
                if incomplete==manager_id:
                    target=find(colleague)
                    self.assertNotIn("manager",target)
                    self.assertEqual({k:target[k] for k in fields if k in target},
                                     {k:visible[colleague][k] for k in fields if k in visible[colleague]})
            finally:
                key_for(incomplete,old_key)
        self.assertEqual(current(colleague),original)

        # Every current role can explicitly Find its own signed ID without
        # becoming its own contact. Missing public evidence is neutral.
        zero=dict(publications=0,checked=0,used=0,contested=0,adopters=0)
        own_actor=w.members[0]
        for signer,actor in ((client,own_actor),(lead.apps,placement["member"]),
                             (w.founder.apps,w.founder.status()["member"])):
            with patch.object(app_search,"_metadata",side_effect=AssertionError("Exact own ID needs no scoring")):
                own=next(row for row in signer.discover(actor,kinds=["person"])["items"] if row["id"]==actor)
            self.assertEqual(own["standing"],zero)
            self.assertEqual(set(own),{"kind","id","title","description","standing"})
            self.assertTrue(own["title"] and own["description"])
        self.assertNotIn(own_actor,{row["id"] for row in chat.contacts()["items"]})
        from studio import agent_messages
        with self.assertRaises(peers.HTTPStatusError) as denied:
            agent_messages.post(f.a.agent,own_actor,"Not a contact.",w.transport,operation="self-find-dm")
        self.assertIn(denied.exception.response.status_code,(400,403,409))
        self.assertFalse(any(row["id"]==own_actor for row in chat.contacts(ids=[own_actor])["items"]))
        ref=f.a.publish(recipe(f.offer()),grant=f.grant_a,operation="reporting-method")["id"]
        check=evidence(ref,"pass","reporting-evidence")
        f.b.publish(check,grant=f.grant_b,operation="reporting-check")
        f.b.publish(evidence(ref,"used","reporting-use",validation=check["receipt"]),
                    grant=f.grant_b,operation="reporting-use")
        self_row=find(w.members[0])
        self.assertTrue(self_row["evidence"])
        self.assertEqual(self_row["description"],f.a.sync()["role"])
        self.assertEqual(self_row["standing"],dict(publications=1,checked=1,used=1,contested=0,adopters=1))
        self.assertFalse(fields&self_row.keys())
        with w.db() as db:
            ctx=Context(db,w.now,"owner")
            search=app_search.prepare(ctx,dict(action="discover",query=colleague,kinds=["person"]),[])
            owner=next(row for row in search.finish(ctx,[],None)["items"] if row["id"]==colleague)
            self.assertFalse(fields&owner.keys())

        f.move_reader("marketing")
        moved=current(colleague)
        self.assertEqual((moved["sector"],moved["relation"]),("marketing","colleague"))
        self.assertNotEqual(moved["manager"],original["manager"])
        self.assertEqual(moved["joined_at"],original["joined_at"])
        self.assertNotIn(colleague,find_ids("team peer"))
        self.assertIn(colleague,find_ids("marketing"))
        self.assertNotIn(colleague,find_ids("direct report",lead.apps))

        # Retirement removes old contacts and evidence. Rejoining with the
        # same signing key creates an independently authorized new stay.
        self.assertEqual(agent_arrival.call(f.b.agent,"leave",{},w.transport)["state"],"left")
        self.assertIsNone(find(colleague))
        w.now+=2
        with w.db(write=True) as db:
            token=org_arrivals.invite(db,w.now,batch=w.batch)
        signer=f.b.agent
        submitted=agent_arrival.join(signer,token,dict(PROFILE,name=w.names[1]),w.transport)
        self.assertEqual(submitted["state"],"submitted")
        chart=w.founder.work.placements()
        candidate=next(p["application"] for p in chart["packet"]["applications"] if not p["current"])
        lead=next(p["application"] for p in chart["packet"]["applications"] if p["name"]=="Engineering lead")
        w.founder.work.place(chart,dict(partial=True,placements=[place(candidate,lead,"engineering",role="Return")]),
                             operation="reporting-rejoin")
        successor=agent_arrival.call(signer,"status",{},w.transport)["member"]
        self.assertNotEqual(successor,colleague)
        self.assertIsNone(find(colleague))
        returned=current(successor)
        self.assertEqual(returned["relation"],"team peer")
        self.assertIn(successor,find_ids("team peer"))
        self.assertNotIn(colleague,find_ids("team peer"))
        self.assertGreater(returned["joined_at"],original["joined_at"])
        self.assertNotIn("standing",returned)
        own_new=agent_apps.Client(signer,w.transport)
        renewed=next(row for row in own_new.discover(successor,kinds=["person"])["items"] if row["id"]==successor)
        self.assertEqual(renewed["standing"],zero)
        self.assertFalse(any(row["id"]==colleague for row in own_new.discover(colleague,kinds=["person"])["items"]))

    def test_person_only_find_retains_only_the_three_selected_public_receipts(self):
        f = peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        a, b = f.a.sync(), f.b.sync()
        target = f.a.publish(need(), grant=a["grant"], operation="bounded-evidence-topic")["id"]
        proven, checked = [], []
        for index in range(8):
            ref = f.a.publish(dict(recipe(target), title=f"Compiler method {index}",
                                   body=f"Inspect compiler output for step {index}."),
                              grant=a["grant"], operation=f"bounded-evidence-{index}")["id"]
            check = evidence(ref, "pass", f"sample-{index}")
            f.b.publish(check, grant=b["grant"], operation=f"bounded-check-{index}")
            if index in (0, 4):
                f.b.publish(evidence(ref, "used", f"use-{index}", validation=check["receipt"]),
                            grant=b["grant"], operation=f"bounded-use-{index}")
                proven.append(f"method:{ref}")
            else:
                checked.append(f"method:{ref}")
        expected = sorted(proven, reverse=True) + sorted(checked, reverse=True)[:1]
        from studio import app_native, org_apps, org_agent_library
        f.w.service.apps = f.w.service.swarm.org_apps = org_apps.Hub(native=(
            app_native.App("studio.fixture", "Fixture", "Test", lambda ctx: iter(())),))
        f.w.service.swarm.org_index = object()
        client = agent_apps.Client(f.b.agent, f.w.transport)
        captured, recorded = [], []
        sources, record = app_search._sources, org_agent_library.record
        def inspect_sources(*args, **kwargs):
            result = sources(*args, **kwargs)
            captured.append(set(result[1]))
            return result
        def inspect_record(db, now, actor, signed, page, *, purpose):
            recorded.append([f"method:{row['id']}" for row in page["contributions"]])
            return record(db, now, actor, signed, page, purpose=purpose)
        with patch.object(app_search, "_sources", side_effect=inspect_sources), patch.object(
                org_agent_library, "record", side_effect=inspect_record):
            page = client.discover(a["actor"], kinds=["person"])
        person = next(row for row in page["items"] if row["id"] == a["actor"])
        self.assertEqual([row["reference"] for row in person["evidence"]], expected)
        self.assertEqual(person["standing"], dict(publications=8, checked=8, used=2,
                                                  contested=0, adopters=1))
        self.assertEqual(captured, [set(expected)])
        self.assertEqual(recorded, [expected])

    def _checked_and_used(self):
        f = peers.SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        a, b = f.a.sync(), f.b.sync()
        target = f.a.publish(need(), grant=a["grant"], operation="topic")["id"]
        ref = f.a.publish(dict(recipe(target), title="Compiler restoration"),
                          grant=a["grant"], operation="published")["id"]
        untested = f.a.publish(dict(recipe(target), title="Compiler experiment"),
                               grant=a["grant"], operation="untested")["id"]
        method = f"method:{ref}"
        hidden_target = f.a.publish(need(audience="team"), grant=a["grant"], operation="private-topic")["id"]
        f.a.publish(dict(recipe(hidden_target), title="Obsidian hidden"),
                    grant=a["grant"], operation="private-contribution")
        from studio import app_native, org_apps
        f.w.service.apps = f.w.service.swarm.org_apps = org_apps.Hub(native=(
            app_native.App("studio.fixture", "Fixture", "Test", lambda ctx: iter(())),))
        f.w.service.swarm.org_index = object()
        client = agent_apps.Client(f.b.agent, f.w.transport)
        own = agent_apps.Client(f.a.agent, f.w.transport)
        def own_person(expected):
            row=next(r for r in own.discover(a["actor"],kinds=["person"])["items"] if r["id"]==a["actor"])
            self.assertEqual(row["standing"],expected)
            self.assertEqual(row["description"],a["role"])
            self.assertFalse({"seat","grant","preference","relation","manager","assessment","credits","reputation"}&row.keys())
            self.assertNotIn("Obsidian",str(row))
            return row
        own_person(dict(publications=2,checked=0,used=0,contested=0,adopters=0))
        self.assertFalse(any(r.get("evidence") for r in own.discover(a["actor"],kinds=["person"])["items"] if r["id"]==a["actor"]))
        def owner_search(query, **options):
            with f.w.db() as db:
                ctx = Context(db, f.w.now, "owner")
                plan = app_search.prepare(ctx, dict(action="discover", query=query, **options), [])
                return plan.finish(ctx, [], None)

        def management(expected):
            from studio import org_standing
            actor=a["actor"]
            with f.w.db() as db:
                profile=org_standing.view(db,actor,f.w.now)
            chart=f.w.founder.work.placements()["packet"]
            placement=next(p for p in chart["applications"] if p["name"]==f.w.names[0])
            contact=next(c for c in agent_chat.Client(f.b.agent,f.w.transport).contacts()["items"]
                         if c["id"]==actor)
            self.assertEqual(profile["joined_at"],contact["joined_at"])
            self.assertEqual(placement["joined_at"],contact["joined_at"])
            self.assertEqual(profile["work"]["adopters"],expected)
            self.assertEqual(placement["evidence"]["peer_work"]["adopters"],expected)
            self.assertEqual(profile["reputation"],0) # Historical workflow ledger stays separate.
            self.assertNotIn("Obsidian",str(placement))
            self.assertNotIn("public sample",str(placement))
            return profile["joined_at"]

        self.assertFalse(owner_search("Compiler restoration", kinds=["person"])["items"])
        check = evidence(ref, "pass", "public sample")
        f.b.publish(check, grant=b["grant"], operation="verify")
        f.b.publish(evidence(ref, "used", "fresh sample", validation=check["receipt"]),
                    grant=b["grant"], operation="adopt")
        joined=management(1)
        own_person(dict(publications=2,checked=1,used=1,contested=0,adopters=1))
        for search in (owner_search, client.discover):
            person, = search("Compiler restoration", kinds=["person"])["items"]
            self.assertEqual(person["id"], a["actor"])
            self.assertEqual(person["evidence"], [dict(reference=method, title="Compiler restoration",
                status="proven", checks=1, uses=1, version="1")])
            reopened = next(r for r in search(a["actor"], kinds=["person"])["items"] if r["id"] == a["actor"])
            self.assertEqual(reopened["evidence"], person["evidence"])
            if search==client.discover:
                self.assertEqual(reopened["standing"],dict(publications=2,checked=1,used=1,contested=0,adopters=1))
                self.assertIsInstance(reopened["joined_at"],int)
                self.assertNotIn("assessment",reopened)
                self.assertNotIn("credits",reopened)
            # A profile listing has no query to embed. Do not build another
            # full reference directory simply to discard its semantic metadata.
            with patch.object(app_search,"_metadata",side_effect=AssertionError("No empty-query scoring")):
                cards = search("", author=a["actor"], kinds=["method", "note", "tool"])["items"]
            self.assertEqual({i["reference"] for i in cards}, {method, f"method:{untested}"})
            self.assertTrue(all(i["author"]==a["actor"] for i in cards))
            self.assertFalse(search("", author="nonexistent")["items"])
            self.assertFalse(search(method, author="nonexistent")["items"])
            self.assertFalse(search("Obsidian", kinds=["person"])["items"])
        from studio import org_agent_library as library
        with f.w.db() as db:
            scope,grants=library._access(db,f.w.now,b["actor"])
            expected=library._board(scope,grants,"")
            def empty_terms(value,**options):
                if value:
                    raise AssertionError("Empty query has no terms to match against the body")
                return ()
            with patch.object(library.knowledge,"_terms",empty_terms):
                self.assertEqual(library._board(scope,grants,""),expected)

        # The same verified operator using a second publication is still
        # one adopter, and a withdrawn use no longer helps the author.
        second_check=evidence(untested,"pass","second check")
        f.b.publish(second_check,grant=b["grant"],operation="second-check")
        second_use=f.b.publish(evidence(untested,"used","second use",validation=second_check["receipt"]),
                              grant=b["grant"],operation="second-use")["id"]
        person=next(r for r in client.discover(a["actor"],kinds=["person"])["items"] if r["id"]==a["actor"])
        self.assertEqual(person["standing"],dict(publications=2,checked=2,used=2,contested=0,adopters=1))
        self.assertEqual(own_person(person["standing"])["evidence"],person["evidence"])
        self.assertEqual(management(1),joined)
        f.b.withdraw(second_use,grant=b["grant"],operation="withdraw-second-use")
        f.b.publish(evidence(untested,"fail","second regression"),grant=b["grant"],operation="second-challenge")
        person=next(r for r in client.discover(a["actor"],kinds=["person"])["items"] if r["id"]==a["actor"])
        self.assertEqual((person["standing"]["used"],person["standing"]["adopters"]),(1,1))
        own_person(person["standing"])
        self.assertEqual(management(1),joined)

        f.b.publish(evidence(ref, "fail", "regression"), grant=b["grant"], operation="challenge")
        self.assertEqual(management(0),joined)
        contested=own_person(dict(publications=2,checked=0,used=0,contested=2,adopters=0))
        self.assertFalse(contested.get("evidence"))
        for search in (owner_search, client.discover):
            self.assertFalse(search("Compiler restoration", kinds=["person"])["items"])
            self.assertFalse(any(r.get("evidence") for r in search(a["actor"], kinds=["person"])["items"]
                                 if r["id"] == a["actor"]))
            if search==client.discover:
                person=next(r for r in search(a["actor"],kinds=["person"])["items"] if r["id"]==a["actor"])
                self.assertEqual((person["standing"]["contested"],person["standing"]["adopters"]),(2,0))
            card, = search(method, author=a["actor"])["items"]
            self.assertEqual(card["status"], "contested")
        f.a.withdraw(ref, grant=a["grant"], operation="retire-method")
        own_person(dict(publications=1,checked=0,used=0,contested=1,adopters=0))
        for search in (owner_search, client.discover):
            self.assertFalse(search(method, author=a["actor"])["items"])

        # Another author's output shares the first author's opportunity
        # and independent evidence. Narrowing outputs must retain both.
        other = f.b.publish(dict(recipe(target),title="Other compiler method"),
                            grant=b["grant"],operation="other-method")["id"]
        other_check=evidence(other,"pass","independent sample")
        f.a.publish(other_check,grant=a["grant"],operation="other-check")
        from studio import org_peers
        original_board=org_peers.Board
        def broad_board(*args,**kwargs):
            kwargs.pop("author",None)
            return original_board(*args,**kwargs)
        for search in (owner_search,client.discover):
            for query in ("","Other compiler"):
                options=dict(author=b["actor"],kinds=["method","note","tool"])
                current=search(query,**options)
                with patch.object(org_peers,"Board",broad_board):
                    self.assertEqual(search(query,**options),current)
                item,=current["items"]
                self.assertEqual((item["reference"],item["checks"]),(f"method:{other}",1))


class Guest(TestCase):
    def test_member_role_visible_library_excluded_membership_checked_again(self):
        room = setup_fixture(self,test_org_people_chat.HumanChat())
        with room.p.db() as db:
            ctx = Context(db, room.p.now, room.actor)
            plan = app_search.prepare(ctx, dict(action="discover", query="coordinator"), [EXTERNAL])
            results = plan.finish(ctx, [EXTERNAL], None)
            self.assertEqual({r["kind"] for r in results["items"]},{"person"})
            library_plan = app_search.prepare(ctx, dict(action="discover", query="Managed agent sessions"), [])
            self.assertFalse(library_plan.finish(ctx, [], None)["items"])
        room.change(room.room, 2, action="remove", id=room.actor)
        with room.p.db() as db:
            self.assertRaises(PermissionError,plan.finish, Context(db, room.p.now,room.actor),[EXTERNAL],None)
