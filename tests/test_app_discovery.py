"""Local search over the current visibility projection, with no application I/O."""
from copy import deepcopy
from unittest import TestCase

from studio.app_discovery import search


def names(rows, query):
    return [item["name"] for item in search(rows, query)["items"]]


class Directory(TestCase):
    def test_browse_consumes_one_lookahead_and_paginates_without_losing_ties(self):
        rows = [dict(id=f"site-{i}", name="Workshop", provider=f"Team {i}") for i in range(36)]
        stream = iter(rows)
        self.assertEqual(search(stream), dict(items=rows[:12], next=12))
        self.assertEqual(next(stream), rows[13])
        for query in ("", " \t", "workshop", "work"):
            with self.subTest(query=query):
                self.assertEqual(search(rows, query, 12), dict(items=rows[12:24], next=24))
                self.assertEqual(search(rows, query, 24), dict(items=rows[24:], next=None))
                self.assertEqual(search(rows, query, 36), dict(items=[], next=None))
        self.assertEqual(search(rows, limit=24)["next"], 24)
        self.assertEqual(search([], "work"), dict(items=[], next=None))

    def test_early_continuations_bound_large_rankings_and_keep_exact_pages(self):
        from studio import app_discovery, app_semantics
        from unittest.mock import patch
        query="review report"
        rows=[dict(id=f"visible-{i}",name=("Release review","Review report","Review_Report","Report finder")[i%4],
                   provider="Studio",description="Review the report.",
                   inputSchema=dict(properties={"ticket":{},"note":{}},required=["ticket"] if i%2 else []))
              for i in range(600)]
        # Mixed scores, many exact ties, an actual optional semantic score,
        # and a typed input hint all keep the full stable ordering.
        scores={app_semantics.key(rows[-1],query):.95}
        for semantic,base in ((None,0),(scores,app_discovery._HYBRID)):
            ranked=list(app_discovery._rank(rows,query,semantic,{"ticket"}))
            self.assertEqual(len(ranked),len(rows))
            for cursor,wanted in ((12,25),(24,37),(243,256),(244,None),(500,None),(600,None)):
                with self.subTest(hybrid=bool(base),cursor=cursor):
                    consumed=[]
                    def once():
                        for row in rows:
                            consumed.append(row["id"])
                            yield row
                    with patch.object(app_discovery,"nlargest",wraps=app_discovery.nlargest) as heap:
                        page=search(once(),query,base+cursor,semantic=semantic,inputs=["ticket"])
                    if wanted is None:
                        heap.assert_not_called()
                    else:
                        heap.assert_called_once()
                        self.assertEqual(heap.call_args.args[0],wanted)
                    self.assertEqual(consumed,[r["id"] for r in rows])
                    self.assertEqual(page,dict(items=[app_discovery._public(row) for row in ranked[cursor:cursor+12]],
                        next=base+cursor+12 if cursor+12<len(ranked) else None))
        # Small result sets (even with many irrelevant inputs) use the
        # original stable sort and do not lose or replay a candidate.
        small=rows[:72]
        sparse=[dict(id=f"unrelated-{i}",name="Archive",description="Unmatched") for i in range(1000)]+small
        for source in (small,sparse):
            expected=list(app_discovery._rank(source,query,None,()))
            with patch.object(app_discovery,"nlargest",wraps=app_discovery.nlargest) as heap:
                page=search(iter(source),query,24)
            heap.assert_not_called()
            self.assertEqual(page,dict(items=[app_discovery._public(row) for row in expected[24:36]],next=36))

    def test_visible_search_labels_preserve_display_and_semantic_identity(self):
        from studio import app_discovery, app_semantics
        plain = dict(kind="person", id="p1", title="Cam", description="Reviewer")
        person = dict(plain, _search_terms="staff engineering direct report")
        other = dict(kind="person", id="p2", title="Dan", description="Editor",
                     _search_terms="staff community colleague")
        for query in ("direct report", "engineering", "Cam", "p1"):
            with self.subTest(query=query):
                self.assertEqual(list(app_discovery._rank([other,person],query,{},())),
                                 [person])
        query="release work"
        self.assertEqual(app_semantics.key(person,query),app_semantics.key(plain,query))
        scores={app_semantics.key(plain,query):.9}
        self.assertEqual(list(app_discovery._rank([other,person],query,scores,())),[person])
        self.assertEqual(search([person,other],"engineering")["items"],
                         [dict(id="p1", title="Cam", description="Reviewer")])

    def test_input_bounds_and_unicode_length(self):
        rows = [dict(name="é" * 160)]
        self.assertEqual(search(rows, rows[0]["name"], limit=1), dict(items=rows, next=None))
        for opts in (dict(query="é" * 161), dict(query=None), dict(query=["one"]),
                     dict(cursor=True), dict(cursor=-1), dict(cursor=2.0), dict(cursor="0"),
                     dict(limit=True), dict(limit=0), dict(limit=25), dict(limit=1.5)):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                search(rows, **opts)
        self.assertEqual(search(rows, cursor=2**63 - 1), dict(items=[], next=None))

    def test_exact_id_name_and_title_outrank_an_entire_page_of_prefixes(self):
        for field, query in (("id", "x.21"), ("name", "fetch_archive"), ("title", "Branch history")):
            with self.subTest(field=field):
                target = {field: query}
                newer = [{field: query + "-copy-" + str(i)} for i in range(35)]
                rows = newer + [target]
                self.assertEqual(search(rows, "  " + query.upper() + "  ", limit=1),
                                 dict(items=[target], next=1))
                self.assertEqual(search(rows, query, 1, limit=24)["items"], newer[:24])

    def test_exact_spelling_and_punctuation_survive_alias_and_case_folding(self):
        rows = [dict(name=name) for name in ("lane_status", "Lane.Status", "lane-state", "lane.status")]
        self.assertEqual(names(rows, "lane.status")[:2], ["lane.status", "Lane.Status"])
        self.assertEqual(names(rows, "lane-state")[0], "lane-state")
        self.assertEqual(names(rows, "LANE_STA")[0], "lane_status")

    def test_literal_identifier_precedes_a_competing_display_label(self):
        primary = dict(id="river", name="Flow")
        other = dict(id="rapids", name="river")
        self.assertEqual(search([other, primary], "river")["items"], [primary, other])
        self.assertEqual(names([dict(name="slow", title="inspect"), dict(name="inspect")], "inspect"),
                         ["inspect", "slow"])

    def test_literal_words_break_alias_ties_without_discarding_alternatives(self):
        rows = [dict(name="health_tax"),dict(name="state_tax")]
        for ordered in (rows,rows[::-1]):
            for query,expected in (("state tax","state_tax"),("health tax","health_tax"),
                                   ("state_tax","state_tax"),("STATE TAX","state_tax")):
                with self.subTest(query=query,ordered=ordered):
                    page=search(ordered,query,limit=1)
                    self.assertEqual(page["items"][0]["name"],expected)
                    self.assertEqual(page["next"],1)
                    self.assertNotEqual(search(ordered,query,page["next"])["items"][0]["name"],expected)
        self.assertEqual(names(rows[:1],"state tax"),["health_tax"])
        distinct=[dict(name="A",description="Annual health records. "*40+"tax"),
                  dict(name="B",description="Annual state records. "*40+"tax")]
        self.assertEqual(names(distinct,"state tax"),["B","A"])
        operations=[dict(name="A",_operations=["health_tax"]),dict(name="B",_operations=["state_tax"])]
        self.assertEqual(names(operations,"state tax"),["B","A"])
        self.assertEqual(names(operations,"health tax"),["A","B"])

    def test_literal_identifier_terms_survive_soft_stopword_filter(self):
        for query,good,bad in (("HTTP logs","http_logs","server_logs"),
                              ("IT contacts","it_contacts","sales_contacts"),
                              ("US states","us_states","canada_states"),
                              ("branch IN","branch_in","branch_out"),
                              ("C++ build","c++_build","c#_build")):
            rows=[dict(name=bad),dict(name=good)]
            for ordered in (rows,rows[::-1]):
                with self.subTest(query=query,ordered=ordered):
                    first=search(ordered,query,limit=1)
                    self.assertEqual(first["items"],[dict(name=good)])
                    self.assertEqual(first["next"],1)
                    self.assertEqual(search(ordered,query,1,limit=1)["items"],[dict(name=bad)])
                    self.assertEqual(search(ordered,good,limit=1)["items"],[dict(name=good)])
        self.assertEqual(names([dict(name="read_http_history"),dict(name="server_history")],"HTTP"),
                         ["read_http_history"])
        self.assertEqual(names([dict(name="provider",_operations=["read_it_contacts"]),
                                dict(name="other",_operations=["read_sales_contacts"])],"IT contacts")[0],"provider")

    def test_explicit_literal_lookup_is_case_independent_without_filler_hits(self):
        from studio.app_search import _matches
        for token,compound,other,query in (("http","read_http_history","server_logs","logs"),
                                           ("it","read_it_contacts","sales_contacts","contacts")):
            # A named provider is discoverable by its authorized operation,
            # not by an identifier occurring only in unrelated description.
            provider=dict(name="target",_operations=[compound])
            decoy=dict(name="unrelated",description="It is the HTTP policy.")
            for word in (token,token.upper(),token.title()):
                with self.subTest(word=word):
                    self.assertEqual(names([decoy,provider],word),["target"])
                    rows=[dict(name=other),dict(name=token+"_"+query)]
                    for order in (rows,rows[::-1]):
                        first=search(order,word+" "+query,limit=1)
                        self.assertEqual(first["items"],[rows[1]])
                        self.assertEqual(first["next"],1)
                        self.assertEqual(search(order,word+" "+query,1,limit=1)["items"],[rows[0]])
                    cards=[dict(decoy,kind="app",id="unrelated",title="Unrelated"),
                           dict(provider,kind="app",id="target",title="Target")]
                    self.assertEqual(list(_matches(cards,word,{},[])),[("app","target")])
        rows=[dict(name="body-only",description="Please find the logs. It is the HTTP policy."),
              dict(name="actual_logs",description="Public records."),dict(name="other",description="Help desk.")]
        self.assertEqual(names(rows,"the"),[])
        self.assertEqual(names(rows,"it"),[])
        self.assertEqual(names(rows,"please find the unknown subject"),[])
        self.assertEqual(set(names(rows,"please find the logs")),{"body-only","actual_logs"})

    def test_qualified_omitted_identifiers_do_not_require_surrounding_filler(self):
        from studio.app_discovery import _scores
        target=dict(name="target",_operations=["read_http_history","read_it_contacts"])
        plain=dict(name="Show",title="What is",description="HTTP please show it.")
        for query in ("show HTTP","show http","Show Http","SHOW HTTP","what is HTTP","what is http",
                      "What is Http","WHAT IS HTTP","HTTP please","http please","Http Please","HTTP PLEASE",
                      "show IT","show it","Show It","SHOW IT"):
            with self.subTest(query=query):
                self.assertEqual(names([plain,target],query),["target"])
                self.assertEqual(names([target,plain],query),["target"])
        for query in ("please show","Please Show","PLEASE SHOW"):
            self.assertEqual(names([plain,target],query),[])
        self.assertEqual(names([plain,target],"show unknown subject"),[])
        self.assertEqual(names([plain,target],"read_http_history"),["target"])
        # If two actual identifiers contain possible literal subjects, keep
        # the alternatives. Generic filler in a description creates no rank.
        generic=dict(name="other",_operations=["show_status"],description="HTTP policy.")
        for query in ("show http","Show Http","show HTTP","SHOW HTTP","show it","Show It","show IT","SHOW IT"):
            with self.subTest(ambiguous=query):
                scores={item["name"]:score for score,item in _scores([plain,generic,target],query,{},())}
                self.assertEqual(set(scores),{"other","target"})
                self.assertEqual(scores["other"],scores["target"])
        separate=dict(name="one",_operations=["read_http_history"])
        for query in ("HTTP IT please","http it please","Http It Please","HTTP IT PLEASE","HTTP IT"):
            with self.subTest(multiple=query):
                self.assertEqual(names([separate,target],query),["target","one"])
                self.assertEqual(names([target,separate],query),["target","one"])
        self.assertEqual(names([dict(name="readHttpHistory"),plain],"show http"),["readHttpHistory"])

    def test_every_internal_casing_preserves_literal_operation_and_phrase_evidence(self):
        from itertools import product
        from studio.app_search import _matches
        for token in ("HTTP","IT","HTTPS","PDF"):
            operation="read_"+token.lower()+"_history"
            target=dict(name="target",_operations=[operation])
            body=dict(name="unrelated",description="It is the HTTP HTTPS policy.")
            cards=[dict(body,kind="app",id="unrelated",title="Unrelated"),
                   dict(target,kind="app",id="target",title="Target")]
            for case in product((0,1),repeat=len(token)):
                query="".join(c.upper() if bit else c.lower() for c,bit in zip(token,case))
                with self.subTest(query=query):
                    for phrase in (query,"show "+query,query+" please"):
                        self.assertEqual(names([body,target],phrase),["target"])
                        self.assertEqual(list(_matches(cards,phrase,{},[])),[("app","target")])
                    rows=[dict(name="history_"+token.lower()),dict(name=token.lower()+"_history")]
                    expected=names(rows,token.lower()+" history")
                    self.assertCountEqual(expected,[r["name"] for r in rows])
                    self.assertEqual(names(rows,query+" history"),expected)
        # Actual camelCase identifiers retain whole-name and split-word
        # evidence, without treating spelling changes as new operation IDs.
        provider=dict(name="target",_operations=["getUserProfile"],description="Release notes.")
        decoy=dict(name="other",description="Release notes.")
        for identifier in ("getUserProfile","GETUSERPROFILE","getuserprofile","gEtUsErPrOfIlE"):
            with self.subTest(identifier=identifier):
                self.assertEqual(names([provider,decoy],identifier),["target"])
                self.assertEqual(names([decoy,provider],identifier+" release"),["target","other"])
        self.assertEqual(names([decoy,provider],"get user profile"),["target"])

    def test_qualified_alternate_spelling_keeps_compound_candidates_not_aliases(self):
        from studio.app_search import _matches
        rows=[dict(name="snake",_operations=["lookup_delivery"],description="Release checks."),
              dict(name="kebab",_operations=["lookup-delivery"],description="Release checks."),
              dict(name="camel",_operations=["lookupDelivery"],description="Release checks.")]
        plain=dict(name="unrelated",title="Lookup delivery",description="Lookup delivery. Release checks.")
        for query in ("lookupDelivery","lookupdelivery","LOOKUPDELIVERY","lOoKuPdElIvErY"):
            with self.subTest(query=query):
                self.assertEqual(names([plain,*rows],query),["camel","snake","kebab"])
                self.assertEqual(names([plain,*rows],query+" release")[-1],"unrelated")
                self.assertCountEqual(names([plain,*rows],query+" release")[:3],["snake","kebab","camel"])
        self.assertEqual(names(rows,"lookup_delivery")[0],"snake")
        self.assertEqual(names(rows,"lookup-delivery")[0],"kebab")
        actual=dict(kind="operation",id="opaque@123",app="provider",name="Provider",title="Delivery",operation="lookup_delivery")
        unrelated=dict(kind="operation",id="opaque@456",app="other",name="Other",title="Lookup delivery",operation="other")
        self.assertEqual(list(_matches([unrelated,actual],"lOoKuPdElIvErY",{},[])),[("operation","opaque@123")])
        self.assertEqual(names([dict(name="lookup delivery")],"lookupdelivery"),[])

    def test_explicit_identifier_phrase_order_beats_equal_literal_word_coverage(self):
        rows=[dict(name="logs_http"),dict(name="http_logs")]
        operations=[dict(name="A",_operations=["logs_http"]),dict(name="B",_operations=["http_logs"])]
        for ordered in (rows,rows[::-1]):
            with self.subTest(ordered=ordered):
                self.assertEqual(names(ordered,"HTTP logs"),["http_logs","logs_http"])
                self.assertEqual(names(ordered,"http_logs"),["http_logs","logs_http"])
                self.assertEqual(names(ordered,"find the logs"),[row["name"] for row in ordered])
        for ordered in (operations,operations[::-1]):
            with self.subTest(ordered=ordered):
                self.assertEqual(names(ordered,"HTTP logs"),["B","A"])

    def test_same_tool_different_providers_remains_a_choice(self):
        first = dict(app="river", name="report", title="Service report", provider="West", version="r1")
        second = dict(first, app="peak", provider="East", version="e1")
        rows = [first, second]
        self.assertEqual(search(rows, "report"), dict(items=rows, next=None))
        self.assertEqual(search(rows, "report", 1, limit=1), dict(items=[second], next=None))
        self.assertEqual(search(rows, "report by East")["items"][0], second)
        self.assertEqual(search(rows, "West report")["items"][0], first)

    def test_camel_case_prefixes_and_accented_words(self):
        rows = [dict(name="queueHistory", title="São Paulo"), dict(name="network_fees"),
                dict(name="rack_ids", title="Racks"), dict(name="archive", title=None)]
        for query, answer in (("queue his", "queueHistory"), ("sao pau", "queueHistory"),
                              ("fees", "network_fees"), ("identifiers", "rack_ids"),
                              ("IDs", "rack_ids"), ("archive", "archive")):
            with self.subTest(query=query):
                self.assertEqual(names(rows, query), [answer])

    def test_subject_coverage_outranks_repeated_words_and_verb_only_matches(self):
        rows = [dict(name="view_lane", description="View a lane. " * 60),
                dict(name="locate", description="Find these quantities."),
                dict(name="lane_status", description="Read the condition for a lane."),
                dict(name="logs", description="Review the old lanes and status reports.")]
        self.assertEqual(names(rows, "Find the health of my lanes")[0], "lane_status")
        self.assertEqual(names(rows, "Find sandboxes"), [])
        self.assertEqual(names(rows, "%%???"), [])
        self.assertEqual(names(rows, "Review status logs")[0], "logs")

    def test_only_authorized_metadata_is_searchable_or_returned(self):
        private = "UnlistedMandarin"
        public = dict(name="port_state", title="Port condition", description="Read current output.", version="2")
        tool = dict(public, inputSchema={"private": private}, outputSchema={"example": private},
                    server={"command": [private]}, preferences=private, data=private, instructions=private)
        before = deepcopy(tool)
        self.assertEqual(search([tool], "")["items"], [public])
        self.assertEqual(search([tool], "port")["items"], [public])
        self.assertEqual(search([tool], private), dict(items=[], next=None))
        self.assertEqual(tool, before)

    def test_visibility_and_permissions_are_supplied_afresh_even_for_the_same_text(self):
        app = dict(id="clock", name="Time", provider="Lab", revision="first", description="Pending dates",
                   enabled=True, pinned=True, subscribed=True,
                   permissions=dict(invoke=True, present=True, subscribe=True))
        self.assertEqual(search([app], "dates")["items"], [app])
        self.assertEqual(search([], "dates")["items"], [])
        replacement = dict(app, revision="second", enabled=False, pinned=False, subscribed=False,
                           permissions=dict(invoke=False, present=False, subscribe=False))
        self.assertEqual(search([replacement], "dates")["items"], [replacement])
        renamed = dict(replacement, description="Clock face")
        self.assertEqual(search([renamed], "dates")["items"], [])
        self.assertEqual(search([renamed], "face")["items"], [renamed])

    def test_builtin_summary_and_permission_flags_do_not_expand_into_grant_lists(self):
        card = dict(id="records", name="Ledger", summary="Inspect account history", present=True, builtin=True,
                    permissions=dict(invoke=True, present=False, subscribe=False))
        raw = dict(card, permissions=dict(card["permissions"], labels=["hidden"]))
        self.assertEqual(search([raw], "history")["items"], [card])
        self.assertEqual(search([raw], "hidden")["items"], [])

    def test_longer_descriptions_retain_their_last_public_terms(self):
        long = dict(name="stations", description="Read current output. " * 40 + "Coastal rainfall.")
        self.assertEqual(names([long], "rainfall"), ["stations"])
        self.assertEqual(names([dict(long, description="Weather alerts.")], "rainfall"), [])


class PublicText(TestCase):
    def setUp(self):
        from studio import app_discovery
        self.index = app_discovery._index
        self.index.cache_clear()
        self.addCleanup(self.index.cache_clear)

    def test_long_body_is_tokenized_once_across_labels_queries_and_pages(self):
        from unittest.mock import patch
        from studio import client_terms

        body = ("Available build reports. " * 24)[:592] + " fees"
        rows = [dict(id=f"r{i}", name=f"Archive {i}", description=body) for i in range(15)]
        with patch.object(client_terms, "_terms", wraps=client_terms._terms) as terms:
            first = search(rows, "fees")
            self.assertEqual(first, dict(items=rows[:12], next=12))
            self.assertEqual(search(rows, "fees", first["next"]), dict(items=rows[12:], next=None))
            self.assertEqual(search(rows, "r14")["items"], rows[-1:])
            self.assertEqual(sum(call.args[0] == body for call in terms.call_args_list), 1)
        changed = dict(rows[0], description=body[:-4] + "coastal")
        self.assertFalse(search([changed], "fees")["items"])
        self.assertEqual(search([changed], "coastal")["items"], [changed])

    def test_warm_literal_and_ordinary_queries_do_not_retokenize_public_bodies(self):
        from unittest.mock import patch
        from studio import client_terms
        body=("Build reports and logs for current status. "*30)[:595]
        rows=[dict(id=f"server_logs_{i}",description=body) for i in range(199)]
        rows.append(dict(id="http_logs",description=body))
        for query in ("HTTP logs","find the build reports","build reports"):
            with self.subTest(query=query):
                expected=search(rows,query)
                with patch.object(client_terms,"_words",wraps=client_terms._words) as words:
                    self.assertEqual(search(rows,query),expected)
                    self.assertEqual(sum(call.args[0]==body for call in words.call_args_list),0)

    def test_literal_id_skips_unrelated_bodies_but_keeps_secondary_hits_and_pages(self):
        from studio import app_discovery
        rows = [dict(id=f"shop{i}", description=f"District {i}. " + "Service " * 68,
                     _operations=[f"find_{i}", f"edit_{i}"]) for i in range(200)]
        rows.extend([dict(id="mention", description="Ask shóp199 for hours"),
                     dict(id="provider", _operations=["shop199"]),
                     dict(id="prefix", name="Shop199Express")])
        first = search(rows, "shop199", limit=2)
        self.assertEqual([x["id"] for x in first["items"]], ["shop199", "provider"])
        self.assertEqual(first["next"], 2)
        self.assertLessEqual(self.index.cache_info().misses, 8)
        second = search(rows, "shop199", first["next"], limit=2)
        self.assertCountEqual([x["id"] for x in second["items"]], ["prefix", "mention"])
        self.assertIsNone(second["next"])
        rows[-2]["_operations"] = []
        self.assertNotIn("provider", [x["id"] for x in search(rows, "shop199")["items"]])
        self.assertTrue(app_discovery._operation_terms.cache_info().hits)

    def test_literal_filter_matches_full_ranking_with_aliases_stems_and_punctuation(self):
        from unittest.mock import patch
        from studio import app_discovery
        rows = [dict(id="valley", name="Cities", description="Weather in São Paulo"),
                dict(id="reports", name="Health", description="Bitcoin, miners, tarifas"),
                dict(id="cards", _operations=["lookupDelivery", "readID", "state"]),
                dict(id="qualified",_operations=["lookup_delivery","read-id","über_laden","parcel-cities"]),
                dict(id="opaque@123",kind="operation",name="Provider",title="Delivery",operation="lookup_delivery"),
                dict(id="only-prose",name="Public",title="Lookup delivery",description="Lookup delivery."),
                dict(id="repeated",_operations=["a_"*64,"a_"*63+"b"])]
        for query in ("city", "cit", "health", "status", "network", "fee", "minin", "sao", "ID",
                      "bitco", "lookup", "delivery", "weather", "reports", "read_ID", "latest reports",
                      "lookupdelivery","LOOKUPDELIVERY","lookupdeliv","readid","uberladen","überladen",
                      "parcelcities","lookupDelivery release","missingtoken","a"*63+"b","a"*63+"c","a"*159+"b"):
            with self.subTest(query=query):
                with patch.object(app_discovery, "_literal", return_value=""):
                    expected = search(rows, query)
                self.assertEqual(search(rows, query), expected)

    def test_public_text_survives_only_with_fresh_authority_and_current_flags(self):
        public = dict(name="Tides", description="Reports. " * 60 + "Coastal forecast.")
        raw = dict(public, revision="r1", enabled=True, permissions={"invoke": True},
                   _operations=["harbor"], inputSchema={"properties": {"private": {}}})
        self.assertEqual(names([raw], "harbor"), ["Tides"])
        count = self.index.cache_info().currsize
        self.assertFalse(search([], "forecast")["items"])
        current = dict(public, revision="r2", enabled=False, permissions={"invoke": False})
        self.assertFalse(search([current], "harbor")["items"])
        self.assertEqual(search([current], "forecast", inputs=["private"])["items"], [current])
        self.assertFalse(search([raw], "private")["items"])
        self.assertEqual(self.index.cache_info().currsize, count)

    def test_private_rows_and_oversized_bodies_never_enter_public_cache(self):
        for kind in ("person", "note", "guide", "method", "tool", "solution"):
            for length in (1, 76):
                row = dict(kind=kind, name="Local", title="Orchid", description="Review " * length + "weather")
                self.assertEqual(names([row], "weather"), ["Local"])
        self.assertEqual(self.index.cache_info().currsize, 0)
        for i in range(10):
            row = dict(name="Archive", description="x" * 601 + f" tail{i}")
            self.assertEqual(names([row], f"tail{i}"), ["Archive"])
        self.assertLessEqual(self.index.cache_info().currsize, 1)
        self.assertLessEqual(self.index.cache_info().maxsize, 32768)


class Hybrid(TestCase):
    def setUp(self):
        from struct import pack
        from unittest.mock import patch
        from studio import app_semantics, org_multilingual, org_semantic

        self.semantics = app_semantics
        self.enterContext(patch.dict(app_semantics._VECTORS, clear=True))
        self.encoded = []
        observed = self.encoded

        class Local(org_multilingual.Multilingual):
            def __init__(self):
                pass

            def encode(self, texts, *, query=False):
                observed.append((query, texts))
                return [(self.tag, pack("<384f", *([(.5 if query or "Parcel" in t else -.5) / 96**.5] * 384)))
                        for t in texts]

        self.index = org_semantic.Index(Local())
        self.item = dict(name="delivery", provider="West", title="Parcel location",
                         description="Check the distribution center.", version="1")
        self.query = "Track a shipment"

    def prepare(self, items, query=None):
        return self.semantics.prepare(items, self.query if query is None else query, self.index)

    def test_no_overlapping_terms_and_a_weak_distractor(self):
        other = dict(name="track_meet", title="Athletics")
        items = [other, self.item]
        self.assertEqual(search(items, self.query)["items"], [other])
        scores = self.prepare(items)
        self.assertEqual(search(items, self.query, semantic=scores)["items"], [self.item, other])
        literal = dict(name=self.query)
        self.assertEqual(search([self.item, literal], self.query, semantic=scores)["items"][0], literal)
        self.assertEqual(self.prepare([other], self.query), {})

    def test_rejoin_requires_the_current_query_and_public_version(self):
        scores = self.prepare([self.item])
        self.assertEqual(search([self.item], self.query, semantic=scores)["items"], [self.item])
        self.assertEqual(search([], self.query, semantic=scores)["items"], [])
        self.assertEqual(search([self.item], "different", semantic=scores)["items"], [])
        for field in ("id", "app", "title", "description", "name", "version", "revision", "provider"):
            with self.subTest(field=field):
                current = dict(self.item, **{field: "changed"})
                self.assertEqual(search([current], self.query, semantic=scores)["items"], [])
        # The same text under a different identity can be ranked only if it
        # appears on a new authorized pass. No membership or query is cached.
        replacement = dict(self.item, provider="East")
        new = self.prepare([replacement])
        self.assertEqual(search([replacement], self.query, semantic=new)["items"], [replacement])
        self.assertEqual(sum(not query for query, _ in self.encoded), 1)
        self.assertEqual(sum(query for query, _ in self.encoded), 2)

    def test_no_unauthorized_rows_can_compete_with_the_current_shortlist(self):
        from unittest.mock import patch
        with patch.object(self.semantics, "_CANDIDATES", 1):
            self.prepare([dict(self.item, title=f"Parcel {i}") for i in range(15)])
            self.assertEqual(self.semantics.prepare([], self.query, self.index), {})
            scores = self.prepare([self.item])
            self.assertEqual(search([self.item], self.query, semantic=scores)["items"], [self.item])

    def test_only_public_titles_and_descriptions_go_to_the_encoder(self):
        raw = dict(self.item, _operations=["unlisted_name"], arguments={"unused": "private"},
                   inputSchema={"properties": {"unused": {}}}, notes="private")
        scores = self.prepare([raw])
        self.assertEqual(self.encoded, [(False, ["Parcel location. Check the distribution center."]),
                                        (True, [self.query])])
        page = search([raw], self.query, semantic=scores, inputs=["unused"])
        self.assertEqual(page, dict(items=[self.item], next=None))

    def test_blank_or_literal_queries_skip_model_work_and_use_authorized_operations(self):
        from studio.app_discovery import exact
        raw = dict(self.item, id="lane", _operations=["see_package"])
        for word in ("see_package", "delivery", "lane", "  Parcel location "):
            self.assertTrue(exact([raw], word))
            self.assertEqual(self.prepare([raw], word), {})
            self.assertEqual(search([raw], word)["items"][0], dict(self.item, id="lane"))
        for word in ("", "  ", "????", "word" * 41, None):
            self.assertFalse(exact([raw], word))
            self.assertEqual(self.semantics.prepare([raw], word, self.index), {})
        self.assertFalse(exact([raw], "SEE_PACKAGE"))
        self.assertFalse(exact([self.item], "see_package"))
        self.assertEqual(search([self.item], "see_package")["items"], [])
        self.assertEqual(self.encoded, [])

    def test_shape_only_breaks_ties_and_never_adds_properties_as_search_terms(self):
        def tool(provider, fields, required):
            return dict(name="summary", provider=provider, inputSchema=dict(
                type="object", properties={k: {"type": "string"} for k in fields}, required=required))
        tools = [tool("North", ["subject", "code"], ["subject", "code"]),
                 tool("South", ["subject", "language"], ["subject"]),
                 tool("West", ["district"], ["district"])]
        self.assertEqual(search(tools, "summary", inputs=["subject"], limit=1),
                         dict(items=[dict(name="summary", provider="South")], next=1))
        self.assertEqual(search(tools, "summary", inputs=["subject"], cursor=1, limit=1)["items"][0]["provider"],
                         "North")
        self.assertEqual(search(tools, inputs=["district"])["items"][0]["provider"], "West")
        self.assertEqual(search(tools, "district", inputs=["district"])["items"], [])
        literal = dict(name="overview")
        self.assertEqual(search([*tools, literal], "overview", inputs=["subject"])["items"][0], literal)

    def test_unavailable_or_nonlocal_encoder_falls_back_without_external_calls(self):
        from studio import org_semantic
        from unittest.mock import Mock
        foreign = Mock()
        for index in (None, object(), foreign, org_semantic.Index(foreign)):
            self.assertEqual(self.semantics.prepare([self.item], self.query, index), {})
            self.assertEqual(self.semantics.warm([self.item], index), 0)
        self.assertEqual(foreign.mock_calls, [])

    def test_bad_or_missing_vectors_and_runtime_errors_leave_lexical_results(self):
        from unittest.mock import patch
        from struct import pack
        tag = self.index.encoder.tag
        for bad in ([], [None], [("different", b"")], [(tag, b"")], [(tag, bytes(1536))],
                    [(tag, pack("<f", float("nan")) * 384)]):
            with patch.object(self.index.encoder, "encode", return_value=bad):
                self.assertEqual(self.prepare([self.item]), {})
        with patch.object(self.index.encoder, "encode", side_effect=OSError("unavailable")):
            scores = self.prepare([self.item])
            self.assertEqual(search([self.item], "Parcel", semantic=scores)["items"], [self.item])
        self.assertFalse(self.semantics._VECTORS)

    def test_bounded_warmup_and_full_precision_candidate_limit(self):
        from studio import org_semantic
        from unittest.mock import patch
        rows = [dict(name=f"Tide {i}") for i in range(500)] + [self.item]
        self.assertEqual(self.prepare(rows), {})
        self.assertEqual(len(self.encoded[0][1]), self.semantics._BATCH)
        for i in range(0, len(rows), 64):
            self.semantics.warm(rows[i:i+64], self.index)
        self.encoded.clear()
        with patch.object(org_semantic, "_similarity", wraps=org_semantic._similarity) as score:
            scores = self.prepare(rows)
            self.assertLessEqual(score.call_count, self.semantics._CANDIDATES + 1)
        self.assertEqual(search(rows, self.query, semantic=scores)["items"], [self.item])
        self.assertEqual(self.encoded, [(True, [self.query])])

    def test_word_pages_keep_their_order_when_the_index_warms(self):
        rows = [dict(name=f"track_{i}") for i in range(26)]
        items = rows + [self.item]
        first = search(items, self.query, semantic=self.prepare(items))
        self.assertEqual(first["next"], 12)
        scores = self.prepare(items)
        self.assertTrue(scores)
        second = search(items, self.query, first["next"], semantic=scores)
        self.assertEqual(second["next"], 24)
        last = search(items, self.query, second["next"], semantic=scores)
        self.assertIsNone(last["next"])
        self.assertEqual(first["items"] + second["items"] + last["items"], rows)
        self.assertEqual(search(items, self.query, semantic=scores)["items"][0], self.item)

    def test_hybrid_pages_require_their_ranking_and_can_restart_or_retry(self):
        rows = [dict(name=f"track_{i}") for i in range(26)]
        items = rows + [self.item]
        self.semantics.warm(items, self.index)
        scores = self.prepare(items)
        first = search(items, self.query, semantic=scores)
        cursor = first["next"]
        self.assertEqual(cursor, int(float(cursor)))
        self.assertLess(cursor, 2**53)
        for offline in (None, {}):
            stale = search(items, self.query, cursor, semantic=offline)
            self.assertFalse(stale["items"])
            self.assertIsNone(stale["next"])
            self.assertIn("first page", stale["restart"])
            self.assertEqual(search(items, self.query, semantic=offline)["items"], rows[:12])
        second = search(items, self.query, cursor, semantic=scores)
        last = search(items, self.query, second["next"], semantic=scores)
        self.assertIsNone(last["next"])
        self.assertEqual(first["items"] + second["items"] + last["items"], [self.item] + rows)
