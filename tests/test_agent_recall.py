"""Private recall on real personal stores. No external models or services."""
from importlib.util import find_spec
from pathlib import Path
import os
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival_mail, agent_local, agent_recall, agent_store, agent_tools, source_ref
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_agent_decisions


NOW = 1_800_000_000
EXAMPLES = [dict(input="a crate[zip] @first", output="zip"), dict(input="b crate[second]!next", output="second")]


class Recall(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("No network")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root / "worker", "Dan")
        self.clock = self.enterContext(patch.object(agent_local, "now", return_value=NOW))

    def lookup(self, query="", *, agent=None, **options):
        with Agent((agent or self.agent).path).store() as db:
            return agent_recall.page(db, query, **options)

    def complete(self, text, *, agent=None, **options):
        agent = agent or self.agent
        goal = agent.goal("Which package failed?", text=text, **options)
        self.assertEqual(agent.run(goal=goal, steps=5, route="local:extractive")["state"], "completed")
        return goal

    def test_literal_whole_words_and_no_domain_aliases(self):
        a = self.agent
        core = a.remember("Syscoin Core release checklist.")
        aux = a.remember("Explica la prueba de trabajo auxiliar.")
        ordinary=a.remember("Separate the proof from unrelated work.")
        a.remember("Merge mining.")
        for value, expected in (("Syscoin", core), ("release", core), ("TRABAJO", aux)):
            self.assertEqual([i["id"] for i in self.lookup(value)["items"]], [expected])
        self.assertFalse(self.lookup("lanzamiento")["items"])
        self.assertEqual(self.lookup("minin"), {"items": [], "truncated": False})
        self.assertEqual([r["id"] for r in self.lookup("the")["items"]],[ordinary])

    def test_explicit_note_recall_keeps_literal_terms_alongside_soft_words(self):
        a=self.agent
        key=a.remember("IT budget")
        newer=[a.remember(f"Budget update {i}") for i in range(6)]
        cold=Agent(a.path)
        self.assertEqual([row["id"] for row in cold.recall("IT")],[key])
        self.assertEqual([row["id"] for row in cold.recall("IT budget")],[key,*newer[::-1][:5]])
        self.assertEqual([row["id"] for row in cold.recall("it_budget")],[key,*newer[::-1][:5]])
        self.assertEqual([row["id"] for row in cold.recall("it budget")],[key,*newer[::-1][:5]])
        self.assertEqual([row["id"] for row in cold.recall("budget")],newer[::-1])
        self.assertEqual(cold.recall("budgetary"),[])
        for query,expected in (("IT",[key]),("IT budget",[key,*newer[::-1][:5]]),
                ("it_budget",[key,*newer[::-1][:5]]),("it budget",[key,*newer[::-1][:5]]),("it",[key]),
                ("budget",newer[::-1]),("budgetary",[]),("the",[])):
            self.assertEqual([r["id"] for r in cold.recall(query)],expected)
            self.assertEqual([r["id"] for r in self.lookup(query,agent=cold)["items"]],expected)
        selector=dict(query="IT budget",cursor="",open=[])
        with cold.store() as db:
            first,pin=agent_recall.capture_page(db,cold,selector)
            self.assertEqual([r["id"] for r in first["items"]],[key,*newer[::-1][:5]])
            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),first)
            self.assertTrue(first["cursor"].startswith("mem7_"))
            selector["cursor"]=first["cursor"]
            second,pin=agent_recall.capture_page(db,cold,selector)
            self.assertEqual([r["id"] for r in second["items"]],[newer[0]])
            self.assertEqual(agent_recall.restore_page(db,cold,selector,pin),second)
            for prefix in ("mem3_","mem4_","mem5_","mem6_"):
                with self.assertRaisesRegex(ValueError,"Reopen the current memory search"):
                    agent_recall.page(db,"IT budget",agent=cold,cursor=prefix+first["cursor"][5:])

    def test_explicit_identifier_excerpt_pins_same_source(self):
        a=self.agent
        key=a.remember("IT budget line. "+"Neutral background sentence. "*70+"Budget later line.")
        with a.store() as db:
            selector=dict(query="IT budget",cursor="",open=[])
            found,pin=agent_recall.capture_page(db,a,selector)
            item,=found["items"]
            self.assertEqual(item["id"],key)
            self.assertTrue(item["excerpt"])
            self.assertIn("IT budget line.",item["text"])
            self.assertNotIn("Budget later line.",item["text"])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),found)
            ordinary=agent_recall.page(db,"it budget",agent=a)
            self.assertEqual(ordinary,found)

    def test_identifiers_beat_equally_relevant_prose_and_preserve_direct_tokens(self):
        a=self.agent
        key=a.remember("IT budget approved through HTTP.")
        newer=[a.remember(f"It was a budget update {i}.") for i in range(10)]
        for query in ("IT", "IT budget", "it_budget"):
            self.assertEqual(a.recall(query)[0]["id"],key)
            self.assertEqual(self.lookup(query)["items"][0]["id"],key)
        self.assertEqual(a.recall("it budget")[0]["id"],newer[-1])
        self.assertEqual(a.recall("it")[0]["id"],newer[-1])
        self.assertEqual(a.recall("http")[0]["id"],key)
        self.assertEqual([r["id"] for r in self.lookup("it")["items"]],newer[::-1][:6])
        self.assertEqual([r["id"] for r in self.lookup("http")["items"]],[key])

    def test_single_page_excerpt_restores_current_choice_and_rechecks_the_whole_source(self):
        a=self.agent
        key=a.remember("IT budget approved. "+"A separate update. "*60+"Budget closed.")
        selector=dict(query="IT budget",cursor="",open=[])
        with a.store() as db:
            fresh,pin=agent_recall.capture_page(db,a,selector)
            lower=dict(selector,query="it budget")
            current,current_pin=agent_recall.capture_page(db,a,lower)
            self.assertEqual(current,fresh)
            self.assertEqual(agent_recall.restore_page(db,a,lower,current_pin),current)
            self.assertIn("IT budget approved.",fresh["items"][0]["text"])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),fresh)
            # The same source is not enough: an altered excerpt can't replay
            # the original current-page selection.
            with patch.object(agent_recall.client_terms,"_literal_query",return_value=({"budget"},set(),set())):
                old,prior=agent_recall.capture_page(db,a,lower)
            self.assertFalse(prior["cursor"])
            self.assertEqual(prior["rows"],pin["rows"])
            self.assertIn("Budget closed.",old["items"][0]["text"])
            self.assertNotEqual(pin["view"],prior["view"])
            prior["binding"]=pin["binding"]
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,prior)
            for field in ("view","linked","ranking"):
                malformed=dict(pin)
                malformed.pop(field)
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,a,selector,malformed)
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(key,))
        with a.store() as db:
            for receipt in (prior,pin,current_pin):
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,a,selector,receipt)

    def test_an_oversized_identifier_sentence_does_not_hide_a_readable_match(self):
        a=self.agent
        key=a.remember("IT budget "+"review "*145+". Budget approved.")
        row,=self.lookup("IT budget")["items"]
        self.assertEqual((row["id"],row["text"],row["excerpt"]),(key,"Budget approved.",True))

    def test_legacy_rank_cursor_requires_restart_but_exact_page_receipt_reopens(self):
        import base64,json
        a=self.agent
        for i in range(8):
            a.remember(f"Syscoin Core build check {i}")
        selector=dict(query="Syscoin Core",cursor="",open=[])
        with a.store() as db:
            old,pin=agent_recall.capture_page(db,a,selector)
            raw=old["cursor"][5:]
            binding,rank=json.loads(base64.urlsafe_b64decode(raw+"="*(-len(raw)%4)))
            # Earlier concept-token ranking counted this phrase as one.
            rank[0]=1
            legacy="mem1_"+base64.urlsafe_b64encode(agent_store.encode([binding,rank]).encode()).decode().rstrip("=")
            with self.assertRaisesRegex(ValueError,"Reopen the current memory search"):
                agent_recall.page(db,"Syscoin Core",agent=a,cursor=legacy,limit=6)
            for previous in (legacy,*(f"mem{version}_"+old["cursor"][5:] for version in range(2,6))):
                with self.assertRaisesRegex(ValueError,"Reopen the current memory search"):
                    agent_recall.page(db,"Syscoin Core",agent=a,cursor=previous,limit=6)
                with self.assertRaisesRegex(ValueError,"Reopen the current memory search"):
                    agent_recall.restore_page(db,a,selector,dict(pin,cursor=previous))
            self.assertTrue(old["cursor"].startswith("mem7_"))
            more=agent_recall.page(db,"Syscoin Core",agent=a,cursor=old["cursor"],limit=6)
            self.assertEqual(len(more["items"]),2)
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),old)
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(pin["rows"][0][0],))
        with a.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,a,selector,dict(pin,cursor=legacy))

    def test_exact_legacy_selection_does_not_repeat_live_alias_search(self):
        self.agent.remember("Bitcoin transfer requires explicit approval.")
        query=dict(query="Bitcoin",cursor="",open=[])
        old=dict(query="BTC",cursor="",open=[])
        with self.agent.store() as db:
            selected,pin=agent_recall.capture_page(db,self.agent,query)
            # An absent view digest cannot authorize an alias-based replay.
            self.assertEqual(agent_recall.restore_page(db,self.agent,query,pin),selected)
            pin.pop("view")
            pin["binding"]=agent_recall._history_binding(db,old["query"],"")
            self.assertFalse(agent_recall.model_page(db,self.agent,old)["items"])
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,self.agent,old,pin)
        with self.agent.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(pin["rows"][0][0],))
        with self.agent.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,self.agent,old,pin)

    def test_new_exact_excerpt_pin_and_old_unreconstructable_excerpt(self):
        self.agent.remember("Bitcoin. "+"Other material. "*150+"Transfer balance must be bounded.")
        query=dict(query="Bitcoin",cursor="",open=[])
        old=dict(query="BTC",cursor="",open=[])
        with self.agent.store() as db:
            selected,pin=agent_recall.capture_page(db,self.agent,query)
            self.assertTrue(selected["items"][0]["excerpt"])
            self.assertEqual(agent_recall.restore_page(db,self.agent,query,pin),selected)
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,self.agent,query,dict(pin,view="0"*64))
            pin.pop("view")
            with self.assertRaisesRegex(ValueError,"Check the original local history selection"):
                agent_recall.restore_page(db,self.agent,query,pin)
            pin.pop("ranking")
            pin["binding"]=agent_recall._history_binding(db,old["query"],"")
            with self.assertRaisesRegex(ValueError,"Check the original local history selection"):
                agent_recall.restore_page(db,self.agent,old,pin)

    def test_batched_exact_open_keeps_first_typed_record_and_prior_pin(self):
        a=self.agent
        work=self.complete("The earlier private work result.")
        note=a.remember("A distinct note with no work ancestry.")
        sibling=a.remember("A second independent note.")
        with a.store(write=True) as db:
            db.execute("UPDATE memories SET id=? WHERE id=?",(work,note))
        single=dict(query="",cursor="",open=[work])
        selected=dict(query="",cursor="",open=[sibling,work])
        with a.store() as db:
            db.execute("PRAGMA query_only=ON")
            record=agent_recall.exact_record(db,work,a)
            self.assertEqual((record["source"],record["text"]),("note","A distinct note with no work ancestry."))
            self.assertEqual(agent_recall.model_page(db,a,single)["items"],[record])
            # Recreate the original scalar reader's exact, saved offer.
            def separate(db,agent,ids):
                return lambda key:agent_recall.exact_record(db,key,agent)
            with patch.object(agent_recall,"_exact_reader",side_effect=separate):
                expected,pin=agent_recall.capture_page(db,a,selected)
            self.assertEqual([item["id"] for item in expected["items"]],[sibling,work])
            self.assertEqual(expected["items"][1],record)
            self.assertEqual(pin["rows"][1],[work,agent_recall.record_pin(db,work,a)])
            self.assertEqual(agent_recall.capture_page(db,a,selected),(expected,pin))
            self.assertEqual(agent_recall.restore_page(db,a,selected,pin),expected)

    def test_batched_partial_note_cannot_resume_as_same_id_work(self):
        a=self.agent
        work=self.complete("An independent work result.")
        note=a.remember("界"*3500)
        sibling=a.remember("A complete first note.")
        with a.store(write=True) as db:
            db.execute("UPDATE memories SET id=? WHERE id=?",(work,note))
        selector=dict(query="",cursor="",open=[sibling,work])
        with a.store() as db:
            page,pin=agent_recall.capture_page(db,a,selector)
            first,partial=page["items"]
            self.assertEqual((first["id"],partial["id"],partial["source"]),(sibling,work,"note"))
            self.assertIn("range",partial)
            self.assertEqual(pin["rows"][-1],[work,agent_recall.record_pin(db,work,a)])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
            continuation=dict(selector,cursor=page["cursor"])
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(work,))
        with a.store() as db:
            fresh=agent_recall.model_page(db,a,selector)
            self.assertEqual(fresh["items"][-1]["source"],"work")
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,pin)
            with self.assertRaises(ValueError):
                agent_recall.model_page(db,a,continuation)

    def test_exact_selected_practice_pages_share_one_ancestry_read(self):
        from tests.test_event_replay_scale import instruction_count
        a=self.agent
        plain=a.remember("Current private note.")
        work=self.complete("The package failed.",memories=[plain])
        with a.store(write=True) as db:
            agent_tools.install(db)
            notes=[]
            def goal(key,phase,value):
                db.execute("""INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,
                    step,phase,state,reason,result,created) VALUES(?,'Unrelated','Evidence','[]',
                    'private','','{}',1,'done','completed','','',?)""",(key,NOW))
                db.execute("INSERT INTO originated VALUES(?)",(key,))
                db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,0,?,?,'{}',?)",(key,phase,agent_store.encode(value),NOW))
            for i in range(6):
                tool=f"{i+1:032x}"
                digest=agent_store.digest(["tool",i])
                key=agent_store.digest([tool,1])
                notes.append(key)
                db.execute("INSERT INTO agent_tools(id,author,name,personal,shared) VALUES(?,?,?,1,0)",
                           (tool,a.actor,f"Compiler fixture {i}"))
                db.execute("""INSERT INTO agent_tool_versions(tool,version,parent,manifest,digest,origin,
                    created,validation,state) VALUES(?,1,0,'{}',?,'authored',?,'{}','private')""",(tool,digest,NOW))
                db.execute("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,'local practice',?)",
                           (key,f"Compiler practice note {i}.",NOW))
                goal(f"practice-learn-{i}","learn",dict(action="author",id=tool,version=1,digest=digest))
            for i in range(6000):
                goal(f"unrelated-plan-{i}","plan",dict(action="apply",tool=dict(id="other",version=1,digest="other")))

        def separate(db,agent,ids):
            return lambda key:agent_recall.exact_record(db,key,agent)

        exact=dict(query="",cursor="",open=notes[:4][::-1])
        ranked=dict(query="Compiler",cursor="",open=[])
        mixed=dict(query="",cursor="",open=[plain,notes[0],work,"missing"])
        with a.store() as db:
            db.execute("PRAGMA query_only=ON")
            before=db.total_changes
            for selector,keys in ((exact,exact["open"]),(ranked,notes[::-1]),(mixed,mixed["open"][:-1])):
                with self.subTest(selector=selector):
                    def offer():
                        page,pin=agent_recall.capture_page(db,a,selector)
                        return page,pin,agent_recall.restore_page(db,a,selector,pin)
                    with patch.object(agent_recall,"_exact_reader",side_effect=separate):
                        expected,old_work=instruction_count(db,offer)
                    actual,new_work=instruction_count(db,offer)
                    self.assertEqual(actual,expected)
                    self.assertEqual([item["id"] for item in actual[0]["items"]],keys)
                    self.assertEqual(actual[0],actual[2])
                    if selector is not mixed:
                        self.assertLess(new_work,old_work//2)
            self.assertEqual(db.total_changes,before)
            mixed_page,mixed_pin=agent_recall.capture_page(db,a,mixed)
            exact_page,exact_pin=agent_recall.capture_page(db,a,exact)
            ranked_page,ranked_pin=agent_recall.capture_page(db,a,ranked)

        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(plain,))
            # Practice ancestry follows the exact local tool version.
            changed=db.execute("""UPDATE agent_tool_versions SET state='withdrawn'
                WHERE tool=? AND version=1 AND digest=?""",(f"{1:032x}",agent_store.digest(["tool",0])))
            self.assertEqual(changed.rowcount,1)
        with a.store() as db:
            for selector,pin in ((mixed,mixed_pin),(exact,exact_pin),(ranked,ranked_pin)):
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,a,selector,pin)
            self.assertEqual(agent_recall.model_page(db,a,mixed)["items"],[])
            self.assertEqual([row["id"] for row in agent_recall.model_page(db,a,exact)["items"]],
                             exact["open"][:-1])

    def test_explicit_memory_open_reuses_each_current_source(self):
        from collections import Counter
        from studio import agent_memory
        a = self.agent
        a.memory(enabled=True)
        notes = [a.remember(f"Review source Café {i}.") for i in range(96)]
        refs = []
        with a.store(write=True) as db:
            for n in range(4):
                origins = {key: agent_recall.record_pin(db, key, a) for key in notes[n*24:n*24+24]}
                self.assertTrue(all(origins.values()))
                key = agent_store.digest(["source review",n])
                agent_memory._remember(db,key,"personal",dict(topic=f"Review {n}",insight="Verify the dated source.",
                    summary="",importance=1,parents=[],origins={"local_records":origins}),agent_local.now())
                refs.append("reflection:"+key)
        selector = dict(query="",cursor="",open=refs)
        with a.store() as db:
            db.execute("PRAGMA query_only=ON")
            original,pin = agent_recall.capture_page(db,a,selector)
            self.assertEqual([row["id"] for row in original["items"]],refs)
            self.assertEqual(len(pin["rows"]),4)
            old = dict(pin)
            old.pop("view")
            before = db.total_changes
            for label, action, expected in (
                ("capture",lambda:agent_recall.capture_page(db,a,selector),(original,pin)),
                ("restore",lambda:agent_recall.restore_page(db,a,selector,pin),original),
            ):
                with self.subTest(label=label), patch.object(agent_recall,"exact_record",
                                                            wraps=agent_recall.exact_record) as read:
                    self.assertEqual(action(),expected)
                    # Every selected reflection AND its original dependent
                    # source must still be checked, exactly once in this read.
                    self.assertEqual(Counter(call.args[1] for call in read.call_args_list),
                                     Counter([*notes,*refs]))
            with self.assertRaises(ValueError),patch.object(agent_recall,"exact_record",side_effect=AssertionError("Invalid pin must not read sources.")):
                agent_recall.restore_page(db,a,selector,old)
            self.assertEqual(db.total_changes,before)
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(notes[0],))
        with a.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,pin)
            self.assertEqual([row["id"] for row in agent_recall.capture_page(db,a,selector)[0]["items"]],refs[1:])

    def test_explicit_memory_open_keeps_exact_utf8_page_bound(self):
        a = self.agent
        sample = a.remember("x")
        with a.store() as db:
            row = agent_recall.exact_record(db,sample,a)
            overhead = len(agent_store.encode(dict(items=[row],truncated=False)).encode())-1
        size = agent_recall._BUDGET-overhead
        content = "界"*(size//3)+"x"*(size%3)
        exact,too_big = a.remember(content),a.remember(content+"x")
        for key,expected in ((exact,content),(too_big,content+"x")):
            selector=dict(query="",cursor="",open=[key,sample])
            recovered=[]
            for _ in range(3):
                with a.store() as db:
                    page,pin=agent_recall.capture_page(db,a,selector)
                    self.assertLessEqual(len(agent_store.encode(page).encode()),agent_recall._BUDGET)
                    self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
                recovered.extend(page["items"])
                if not page.get("cursor"):
                    break
                self.assertTrue(page["truncated"])
                selector["cursor"]=page["cursor"]
            self.assertFalse(page.get("cursor"))
            self.assertEqual("".join(row["text"] for row in recovered if row["id"]==key),expected)
            self.assertEqual([row["text"] for row in recovered if row["id"]==sample],["x"])

    def test_old_relevant_evidence_then_newer_correction_same_second(self):
        a = self.agent
        note = a.remember("Cypress budget is 12 seats.")
        for i in range(35):
            a.remember(f"Cypress build {i} ran.")
        new = a.remember("Correction. Cypress budget is 15 seats.")
        a.preferences(recall=3)
        page = self.lookup("Cypress budget")
        self.assertEqual([item["id"] for item in page["items"][:2]], [new, note])
        self.assertEqual(len(page["items"]), 3)
        self.assertTrue(page["truncated"])
        self.assertEqual(self.lookup("budget", limit=1)["items"],
                         [dict(id=new, source="note", at=NOW, text="Correction. Cypress budget is 15 seats.", audience="agent_private")])
        self.assertEqual(self.lookup("budget", exclude=new)["items"][0]["id"], note)

    def test_completed_work_uses_completion_time_and_finds_evidence_outside_answer(self):
        goal = self.agent.goal("Which package failed?", text="Archived amber ticket.\nPackage maple failed.",
                               operation="operator-retry")
        self.agent.goal("Another amber question", text="Unfinished amber document.")
        self.assertFalse(self.lookup("amber")["items"])
        self.clock.return_value += 120
        outcome = Agent(self.agent.path).run(goal=goal)
        self.assertEqual(outcome["text"], "Package maple failed.")
        row, = self.lookup("amber")["items"]
        self.assertEqual((row["source"], row["id"], row["at"]), ("work", goal, NOW + 120))
        self.assertIn("Which package failed?", row["text"])
        self.assertIn("Archived amber ticket.", row["text"])
        self.assertIn("Answer\nPackage maple failed.", row["text"])
        self.assertEqual(self.lookup("maple")["items"], [row])
        self.assertFalse(self.lookup("amber", exclude=goal)["items"])
        self.assertFalse(self.agent.recall("amber"))

    def test_selected_work_exact_restore_checks_unselected_note_dependencies(self):
        note=self.agent.remember("Earlier private reference about Cedar.")
        goal=self.complete("The Amber package failed.",memories=[note])
        selector=dict(query="Amber",cursor="",open=[])
        with self.agent.store() as db:
            page,pin=agent_recall.capture_page(db,self.agent,selector)
            self.assertEqual([r["id"] for r in page["items"]],[goal])
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),page)
        # The selected work needs its original eligible note even when the
        # note was not a result of the original query.
        with self.agent.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(note,))
        with self.agent.store() as db, self.assertRaises(ValueError):
            agent_recall.restore_page(db,self.agent,selector,pin)

    def test_long_correction_and_timezone_keep_context_and_page_byte_limit(self):
        for i in range(20):
            self.agent.remember("Présentation. " * 110 +
                                f"Juniper {i} cap is 0.200 SYS. Correction: 0.020 SYS. Due Dec. 17 at 10 a.m. PST.")
        found = self.lookup("Juniper", limit=50)
        self.assertLessEqual(len(agent_store.encode(found).encode()), 9000)
        self.assertTrue(found["truncated"])
        self.assertGreater(len(found["items"]), 1)
        for row in found["items"]:
            self.assertIn("0.200 SYS. Correction: 0.020 SYS. Due Dec. 17 at 10 a.m. PST.", row["text"])
            self.assertTrue(row["excerpt"])
        ident=self.agent.remember("Evergreen " + "界"*1000 + " not approved")
        found=self.lookup("Evergreen")
        self.assertEqual([r["id"] for r in found["items"]],[ident])
        self.assertTrue(found["truncated"] and found["items"][0]["excerpt"])
        self.assertIn("Evergreen",found["items"][0]["text"])

    def test_oversized_new_lines_cannot_hide_earlier_complete_work(self):
        key = self.complete("The pine package failed.")
        for _ in range(3):
            self.agent.remember("Pine " + "界"*1000 + " not approved")
        result = self.lookup("pine", limit=1)
        self.assertTrue(result["truncated"])
        self.assertEqual([i["id"] for i in result["items"]], [key])

    def test_portable_history_does_not_supply_local_work_authority(self):
        archive = self.root / "archive"
        self.agent.remember("Fir local note.")
        self.complete("Fir case from before transfer.")
        self.agent.export(archive)
        copy = Agent.restore(self.root / "restored", archive)
        self.assertTrue(copy.inspect()["goals"])
        self.assertEqual([i["source"] for i in self.lookup("fir", agent=copy)["items"]], ["note"])
        fresh = self.complete("New fir outcome.", agent=copy)
        self.assertEqual(self.lookup("outcome", agent=copy)["items"][0]["id"], fresh)

    def test_only_named_personal_sources_no_credential_or_inference_table_reads(self):
        self.complete("Package alder failed.")
        self.agent.remember("Alder is a private build.")
        self.agent.remember("Alder password: sample")
        self.complete("Alder api_key=short.")
        with self.agent.store(write=True) as db:
            db.execute("CREATE TABLE personal_connections(label,provider,value)")
            db.execute("INSERT INTO personal_connections VALUES('alder','test','Not a memory')")
            db.executemany("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,?,?)", (
                ("incoming", "Alder peer material", "peer", NOW),
                ("copied", "Alder claim", "personal-note:3:unverified", NOW),
                ("reserved", "Alder join1_" + "x"*107, "personal", NOW),
                ("sensitive", "Alder api_key=" + "x"*30, "personal", NOW)))
        with self.agent.store() as db:
            reads = set()
            def authorize(action, table, column, *_):
                if action == sqlite3.SQLITE_READ:
                    reads.add((table, column))
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            page = agent_recall.page(db, "alder")
            db.set_authorizer(None)
        self.assertEqual({i["source"] for i in page["items"]}, {"note","work"})
        self.assertEqual(len(page["items"]), 2)
        self.assertFalse({table for table, _ in reads} - {
            "person","memories","goals","originated","selected","checkpoints","agent_tools",
            "agent_tool_versions","sqlite_master","agent_model_runs","json_each","agent_observation_clock"})
        self.assertEqual({column for table,column in reads if table=="agent_observation_clock"}, {"generation"})
        # The only virtual-table fields used to expand actual committed local
        # effects from the already permitted own-context JSON.
        self.assertEqual({column.lower() for table,column in reads if table=="json_each"},{"key","value"})
        # The original committed model text is a named personal source too.
        # Only its identity, ownership/eligibility, text and own-context JSON
        # projection may be read, never grants, cost, diagnostics or receipt data.
        self.assertEqual({column.lower() for table,column in reads if table=="agent_model_runs"}, {
            "position","actor","state","kind","scope","delegate","check_id","plan_digest",
            "request_id","objective","started","text","proposed"})
        self.assertNotIn(("checkpoints","receipt"), reads)
        self.assertNotIn(("goals","arguments"), reads)

    def test_signed_mail_and_coordinator_work_do_not_create_shadow_history(self):
        from tests import test_arrival_mail
        mailbox = test_arrival_mail.Mail()
        self.addCleanup(mailbox.doCleanups)
        mailbox.setUp()
        mailbox.owner("Which azalea package failed?\nThe azalea package failed.")
        self.assertEqual(agent_arrival_mail.run_one(mailbox.agent, mailbox.exchange)["state"], "delivered")
        mailbox.reopen()
        reply=mailbox.history()[-1]
        self.assertIn("azalea",reply["body"])
        self.complete("Azalea task failed.", agent=mailbox.agent, operation="study", require_route=True)
        self.complete("Azalea old mail.", agent=mailbox.agent, operation="mail:legacy")
        # The actual signed authored reply is the local experience, not a
        # duplicate model draft or a coordinator task promoted into history.
        authored,=self.lookup("azalea",agent=mailbox.agent)["items"]
        self.assertEqual((authored["source"],authored["direction"],authored["audience"],authored["pending"]),
                         ("studio_chat","outgoing","direct",False))
        self.assertTrue(authored["id"].startswith(f"studio_chat:{reply['id']}:"))
        original,=mailbox.agent.open_observations([authored["id"]])["items"]
        self.assertEqual(original["text"],reply["body"])
        own = self.complete("Azalea personal test.", agent=mailbox.agent)
        items=self.lookup("azalea",agent=mailbox.agent)["items"]
        self.assertEqual({x["id"]:x["source"] for x in items},{own:"work",authored["id"]:"studio_chat"})
        self.assertEqual(len(items),2)

    def test_structured_answer_and_fresh_correction_beat_prior_matching_work(self):
        fixture = test_agent_decisions.Decisions()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        a = fixture.a
        self.complete("Unrelated package failed.", agent=a)
        objective = "How many bids for the Iris release?"
        goal = a.goal(objective, text="The invitation list has nine suppliers.")
        fixture.reply("answer", body="Iris needs nine bids.")
        self.assertEqual(fixture.decide(goal)["state"], "completed")
        work, = self.lookup("Iris", agent=a)["items"]
        self.assertEqual(work["id"], goal)
        self.assertIn("nine suppliers", work["text"])
        self.assertIn("Iris needs nine bids.", work["text"])
        newer = a.remember("Correction. Iris needs only seven bids.")
        self.assertEqual(self.lookup("Iris bids", agent=a, limit=1)["items"][0]["id"], newer)
        fixture.llama.request.assert_called_once()

    def test_connected_personal_work_survives_but_peer_scoped_work_does_not(self):
        from tests import test_agent_connector
        f = test_agent_connector.Connector()
        self.addCleanup(f.doCleanups)
        f.setUp()
        from studio.agent_connector import Studio
        peer=Agent.create(f.root/"relay-protocol","Protocol")
        Studio(f.workspace,"protocol",clock=lambda:f.now).authorize(
            peer,kinds=["relay"],peers=["auxpow"],expires=f.now+3600)
        f.host.authorize(f.a, kinds=["relay"], peers=["protocol"], expires=f.now + 3600)
        f.a.connect(f.host)
        self.complete("Saffron connected task.", agent=f.a, contacts={"protocol":"Any update?"})
        own = self.complete("Saffron private task.", agent=f.a, operation="operator-case")
        self.assertEqual([i["id"] for i in self.lookup("Saffron", agent=f.a)["items"]], [own])

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_private_authored_lesson_never_copies_hidden_input_or_tool_source(self):
        from tests.test_agent_authoring import PrivateImplementation
        fixture = PrivateImplementation()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        goal, start = fixture.first()
        self.assertEqual(start["state"], "ready")
        lesson, = self.lookup("seats", agent=fixture.agent)["items"]
        self.assertEqual(lesson["source"], "practice")
        self.assertEqual(fixture.agent.run(goal=goal, steps=2)["state"], "completed")
        items = self.lookup(agent=fixture.agent)["items"]
        self.assertEqual({i["source"] for i in items}, {"work", "practice"})
        self.assertNotIn("i32.store", str(items))
        self.assertNotIn("input", str(items))

    def test_studio_selection_revocation_and_its_derived_answer_disappear(self):
        from tests import test_agent_connector
        f = test_agent_connector.Connector()
        self.addCleanup(f.doCleanups)
        f.setUp()
        note = f.a.remember("The sycamore package failed.")
        goal = f.a.goal("Which package failed?", memories=[note])
        self.assertEqual(f.a.run(goal=goal)["state"], "completed")
        share = f.a.share("memory", note)
        f.a.disconnect()
        self.assertEqual(len(self.lookup("sycamore", agent=f.a)["items"]), 2)
        self.assertFalse(f.a.withdraw(share))
        self.assertFalse(self.lookup("sycamore", agent=f.a)["items"])
        self.assertEqual(f.a.connect(f.host)[0]["state"], "withdrawn")
        self.assertFalse(self.lookup("sycamore", agent=f.a)["items"])

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_actual_practice_and_exact_work_until_tool_withdrawal(self):
        record = "Failed package crate[stdio]."
        self.complete(record, selection=source_ref.records(record, by_format=True), examples=EXAMPLES, exact=True)
        entries = self.lookup("package")["items"]
        self.assertEqual({i["source"] for i in entries}, {"practice", "work"})
        self.assertNotIn("crate[zip]", str(entries))
        tool, = self.agent.inspect()["tools"]
        observed,=[r for r in entries if r.get("source_kind")=="tool_result"]
        with self.agent.store(write=True) as db:
            agent_tools.withdraw(db, self.agent.actor, tool["id"], tool["version"], now=NOW+1, reason="Retired")
        # Practice and old raw work visibility remain tied to execution
        # authority. An already observed, exact tool result is a separate fact.
        self.assertEqual(self.lookup("package")["items"],[observed])

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_exact_practice_result_seeks_only_selected_plan_checkpoints(self):
        from tests.test_event_replay_scale import instruction_count
        a = self.agent
        def complete(value, **options):
            text=f"Failed package crate[{value}]."
            key=a.goal("Which package failed?",text=text,selection=source_ref.records(text,by_format=True),
                       examples=EXAMPLES,exact=True,**options)
            self.assertEqual(a.run(goal=key,steps=5,route="local:extractive")["state"],"completed")
            return key
        goal, reused = complete("current"), complete("archive")
        with a.store() as db:
            lesson,=db.execute("SELECT id FROM memories WHERE provenance='local practice'").fetchone()
            self.assertTrue(agent_recall.exact_record(db,goal,a))
        dependent=complete("dependent",memories=[lesson])
        reserved=complete("reserved",operation="coordinator-task",require_route=True)
        tool,=a.inspect()["tools"]
        query=dict(query="current",cursor="",open=[])
        with a.store() as db:
            raw=agent_recall.exact_record(db,goal,a)
            step=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='tool'",(goal,)).fetchone()[0]
            observed=agent_recall.work_observation_id(goal,step)
            selector=dict(query="",cursor="",open=[observed])
            self.assertEqual(agent_recall.model_page(db,a,dict(query="",cursor="",open=[goal]))["items"],[])
            page,pin=agent_recall.capture_page(db,a,selector)
            ranked,ranked_pin=agent_recall.capture_page(db,a,query)
            malformed=dict(ranked_pin)
            malformed.pop("view")
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,query,malformed)
            self.assertEqual([item["id"] for item in ranked["items"]],[observed])
            self.assertEqual(page["items"][0]["source_kind"],"tool_result")
            self.assertIsNone(agent_recall.exact_record(db,reserved,a))
            source=agent_recall.exact_record(db,lesson,a)
            related=agent_recall.exact_record(db,dependent,a)
            self.assertTrue(source and related)

        def read(db):
            db.execute("PRAGMA query_only=ON")
            def selected():
                return (agent_recall.capture_page(db,a,selector),agent_recall.restore_page(db,a,selector,pin),
                        agent_recall.restore_page(db,a,query,ranked_pin),
                        agent_recall.page(db,"package",agent=a,only={goal,reused}))
            before=db.total_changes
            result,work=instruction_count(db,selected)
            self.assertEqual(db.total_changes,before)
            self.assertEqual(result[:3],((page,pin),page,ranked))
            self.assertEqual({item["id"] for item in result[3]["items"]},{goal,reused})
            return result,work

        with a.store() as db:
            initial,small=read(db)
        with a.store(write=True) as db:
            # Retain the shapes of real completed, reused practice work. The
            # original authored lesson may still justify other goals globally.
            sample=dict(db.execute("SELECT * FROM goals WHERE id=?",(reused,)).fetchone())
            fields=list(sample)
            checkpoints=list(db.execute("SELECT step,phase,value,receipt,recorded FROM checkpoints WHERE goal=? ORDER BY step",(reused,)))
            keys=[f"practice-archive-{i}" for i in range(12000)]
            db.executemany(f"INSERT INTO goals({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                           (tuple(key if field=="id" else sample[field] for field in fields) for key in keys))
            db.executemany("INSERT INTO originated VALUES(?)",((key,) for key in keys))
            db.executemany("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,?,?,?,?,?)",((key,*row) for key in keys for row in checkpoints))
        with a.store() as db:
            actual,large=read(db)
            self.assertEqual(actual,initial)
            self.assertLess(large,small+20)
            self.assertEqual(agent_recall.exact_record(db,lesson,a),source)
            self.assertEqual(agent_recall.exact_record(db,dependent,a),related)
        with a.store(write=True) as db:
            db.execute("SAVEPOINT missing_lesson")
            db.execute("DELETE FROM memories WHERE id=?",(lesson,))
            self.assertIsNone(agent_recall.exact_record(db,dependent,a))
            self.assertEqual(agent_recall.exact_record(db,goal,a),raw)
            self.assertEqual(agent_recall.exact_record(db,observed,a),page["items"][0])
            db.execute("ROLLBACK TO missing_lesson")
            db.execute("RELEASE missing_lesson")
            agent_tools.withdraw(db,a.actor,tool["id"],tool["version"],now=NOW+1,reason="Retired")
        with a.store() as db:
            for key in (goal,reused,lesson,dependent):
                self.assertIsNone(agent_recall.exact_record(db,key,a))
            self.assertEqual(agent_recall.exact_record(db,observed,a),page["items"][0])

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_reserved_practice_cannot_copy_an_assigned_objective(self):
        record = "Failed package crate[stdio]."
        self.complete(record, selection=source_ref.records(record, by_format=True), examples=EXAMPLES, exact=True,
                      operation="coordinator-task", require_route=True)
        self.assertTrue(self.agent.recall("package"))
        self.assertFalse(self.lookup("package")["items"])


if __name__ == "__main__":
    import unittest
    unittest.main()


class HostedRecallUpgrade(TestCase):
    def setUp(self):
        from studio import agent_cloud
        self.agent=Agent.create(agent_cloud.Fleet(operator_directory(self),os.urandom(32)).slot("worker"),"Dan")

    test_legacy_rank_cursor_requires_restart_but_exact_page_receipt_reopens=Recall.test_legacy_rank_cursor_requires_restart_but_exact_page_receipt_reopens
    test_exact_legacy_selection_does_not_repeat_live_alias_search=Recall.test_exact_legacy_selection_does_not_repeat_live_alias_search
    test_explicit_memory_open_reuses_each_current_source=Recall.test_explicit_memory_open_reuses_each_current_source
    test_explicit_memory_open_keeps_exact_utf8_page_bound=Recall.test_explicit_memory_open_keeps_exact_utf8_page_bound
    test_new_exact_excerpt_pin_and_old_unreconstructable_excerpt=Recall.test_new_exact_excerpt_pin_and_old_unreconstructable_excerpt
    test_exact_practice_result_seeks_only_selected_plan_checkpoints=Recall.test_exact_practice_result_seeks_only_selected_plan_checkpoints
