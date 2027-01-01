"""Explicit actor-local search, executed without shared databases or providers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_recall,client_terms
from studio.agent import Agent


class LiteralRecall(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")

    def test_revised_note_orders_tied_matches_without_exposing_local_positions(self):
        from studio import agent_local,agent_notepad
        a=self.agent
        a.memory(enabled=True)
        with patch.object(agent_local,"now",return_value=1800000000):
            def write(body):
                with a.store(write=True) as db:
                    agent_notepad.write(db,a.actor,dict(text=body),now=agent_local.now())
            write("Fern draft.")
            notes=[a.remember(f"Fern amber {n}.") for n in range(6)]
            write("Fern correction.")
            self.assertEqual([r["id"] for r in a.recall("Fern")],[agent_notepad.ID,*notes[:0:-1]])
            self.assertEqual([r["id"] for r in a.recall("Fern amber")],notes[::-1])
            self.assertEqual(set(a.recall("Fern")[0]),{"id","text","provenance","created"})
            self.assertEqual([r["id"] for r in a.inspect()["memories"]],[*notes,agent_notepad.ID])

    def test_explicit_words_and_rank_hints_do_not_create_unrelated_matches(self):
        a=self.agent
        key=a.remember("The IT budget uses HTTP.")
        others=[a.remember(f"Budget update {i}.") for i in range(7)]
        unrelated=a.remember("It was a different topic.")
        for q,expected in (("the",[key]),("IT",[key,unrelated]),("it",[unrelated,key]),
                           ("HTTP",[key]),("http",[key]),("HTTPS",[]),
                           ("it budget",[key,*others[::-1][:5]]),
                           ("IT budget",[key,*others[::-1][:5]]),
                           ("it_budget",[key,*others[::-1][:5]]),
                           ("budget",others[::-1][:6]),("budgetary",[])):
            with self.subTest(query=q):
                self.assertEqual([r["id"] for r in a.recall(q)],expected)
                self.assertEqual([r["id"] for r in a.history(q,limit=6)["personal"]["items"]],expected)
        # Ambient query rules ignore standalone lowercase filler as before.
        self.assertEqual(client_terms._query_words("it"),(set(),set()))
        self.assertEqual(client_terms._query_words("it budget"),({"budget"},set()))

    def test_identifier_spelling_then_case_insensitive_literal_overlap(self):
        a=self.agent
        lower=a.remember("it budget")
        exact=a.remember("IT budget")
        budget=a.remember("budget")
        unrelated=a.remember("it planning")
        for query in ("IT budget","it_budget"):
            self.assertEqual([row["id"] for row in a.recall(query)],[exact,lower,budget])
            self.assertEqual([row["id"] for row in a.history(query,limit=6)["personal"]["items"]],
                             [exact,lower,budget])
        self.assertNotIn(unrelated,[row["id"] for row in a.recall("it budget")])

    def test_oversized_note_preserves_a_readable_literal_match(self):
        a=self.agent
        short="IT budget approved."
        long="IT budget details "+("review material "*95).strip()+"."
        key=a.remember(short+" "+long)
        a.remember("An unrelated topic.")
        for query in ("budget", "it budget", "IT budget", "it_budget"):
            with self.subTest(query=query), a.store() as db:
                selector=dict(query=query,cursor="",open=[])
                page,pin=agent_recall.capture_page(db,a,selector)
                self.assertEqual([r["id"] for r in page["items"]],[key])
                self.assertEqual(page["items"][0]["text"],short)
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)

    def test_long_excerpt_uses_the_first_whole_match_across_accent_spellings(self):
        a=self.agent
        query=dict(query="décision forecast",cursor="",open=[])
        for spelling in ("décision","de\u0301cision"):
            body=spelling+" approved in April "+("background detail "*90)+"forecast for May"
            key=a.remember(body)
            with self.subTest(spelling=spelling),a.store() as db:
                page,pin=agent_recall.capture_page(db,a,query)
                row=next(item for item in page["items"] if item["id"]==key)
                self.assertTrue(row["excerpt"])
                self.assertTrue(row["text"].startswith(spelling+" approved in April"))
                self.assertIn(row["text"],body)
                self.assertLessEqual(len(row["text"].encode()),agent_recall._FIELD)
                self.assertEqual(agent_recall.restore_page(db,a,query,pin),page)
        self.assertFalse(a.history("cision")["personal"]["items"])

    def test_literal_window_reserves_a_whole_word_or_uses_the_next_match(self):
        a=self.agent
        query=dict(query="resume forecast",cursor="",open=[])
        for size,tail in ((330,""),(331,""),(497,""),(498,""),(600,""),
                          (495,"\u0301"),(496,"\u0301"),(497,"\u0301")):
            token="re"+"\u0301"*size+"sume"+tail
            body="Straße "*80+token+" extra context "*90+"forecast confirmed"
            key=a.remember(body)
            with self.subTest(size=size,tail=tail),a.store() as db:
                page,pin=agent_recall.capture_page(db,a,query)
                rows={item["id"]:item for item in page["items"]}
                self.assertIn(key,rows)
                row=rows[key]
                expected=token if len(token.encode())<=agent_recall._FIELD else "forecast confirmed"
                self.assertIn(expected,row["text"])
                self.assertIn(row["text"],body)
                self.assertLessEqual(len(row["text"].encode()),agent_recall._FIELD)
                self.assertEqual(agent_recall.restore_page(db,a,query,pin),page)

    def test_pagination_and_exact_current_source_receipts(self):
        a=self.agent
        key=a.remember("IT budget line. "+"Neutral background sentence. "*70+"Budget later line.")
        others=[a.remember(f"Budget update {i}.") for i in range(7)]
        selector=dict(query="it budget",cursor="",open=[])
        with a.store() as db:
            page,pin=agent_recall.capture_page(db,a,selector)
            self.assertEqual([r["id"] for r in page["items"]],[key,*others[::-1][:5]])
            self.assertTrue(page["items"][0]["excerpt"])
            self.assertIn("IT budget line.",page["items"][0]["text"])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
            self.assertTrue(page["cursor"].startswith("mem7_"))
            next_selector=dict(selector,cursor=page["cursor"])
            second,second_pin=agent_recall.capture_page(db,a,next_selector)
            self.assertEqual([r["id"] for r in second["items"]],others[:2][::-1])
            self.assertEqual(agent_recall.restore_page(db,a,next_selector,second_pin),second)
            with self.assertRaises(ValueError):
                agent_recall.page(db,selector["query"],agent=a,cursor="mem5_"+page["cursor"][5:])
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,dict(pin,view="altered"))
        a.remember("IT budget newer note.")
        with a.store() as db:
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
            opened=agent_recall.model_page(db,a,dict(query="",cursor="",open=[key]))
            self.assertEqual(opened["items"][0]["id"],key)
            self.assertIn("Budget later line.",opened["items"][0]["text"])
        with a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(key,))
        with a.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,a,selector,pin)

    def test_long_source_cursor_is_lossless_and_current(self):
        from studio import agent_store
        a=self.agent
        long="Pine target is recorded here. "+"Neutral background sentence. "*330+"Exact trailing reference is cedar."
        indivisible="Acorn root "+"ordinary detail "*620+" end marker"
        unicode="雪✨"*1500+' anchor '+ '\\"'*1000
        notes=[(a.remember(body),body) for body in (long,indivisible,unicode)]
        short=a.remember("Pine short context.")
        work="long-work"
        answer="A result from work. "+"雪🍎"*6000
        with a.store(write=True) as db:
            db.execute("""INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,
                step,phase,state,reason,result,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (work,"Long objective","Evidence","[]","minimal","","{}",1,"done","completed","",answer,1))
            db.execute("INSERT INTO originated VALUES(?)",(work,))
            db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,?,?,?,?,?)",(work,0,"answer","{}","{}",1))
            full=agent_recall.exact_record(db,work,a)["text"]
        self.assertGreater(len(full.encode()),12000)
        for ident,body in [*notes,(work,full)]:
            for ids in ([ident],[ident,short],[short,ident]):
                with self.subTest(size=len(body.encode()),ids=ids):
                    selector=dict(query="",cursor="",open=ids)
                    chunks={key:[] for key in ids}
                    for _ in range(12):
                        with a.store() as db:
                            found,pin=agent_recall.capture_page(db,a,selector)
                            self.assertLessEqual(len(agent_store.encode(found).encode()),9000)
                            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),found)
                            self.assertTrue(found["items"])
                        for row in found["items"]:
                            chunks[row["id"]].append(row["text"])
                        if not found.get("cursor"):
                            break
                        selector["cursor"]=found["cursor"]
                    self.assertFalse(found.get("cursor"))
                    self.assertEqual("".join(chunks[ident]),body)
                    if short in chunks:
                        self.assertEqual("".join(chunks[short]),"Pine short context.")
        for query,ident in (("Acorn",notes[1][0]),("marker",notes[1][0]),("anchor",notes[2][0])):
            selector=dict(query=query,cursor="",open=[])
            with a.store() as db:
                found,pin=agent_recall.capture_page(db,a,selector)
                self.assertIn(ident,[r["id"] for r in found["items"]])
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),found)
        ident=notes[0][0]
        selector=dict(query="",cursor="",open=[ident])
        with a.store() as db:
            first,pin=agent_recall.capture_page(db,a,selector)
            with self.assertRaises(ValueError):
                agent_recall.model_page(db,a,dict(query="",cursor=first["cursor"],open=[short]))
        with a.store(write=True) as db:
            db.execute("UPDATE memories SET text=text||' amended' WHERE id=?",(ident,))
        with a.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.model_page(db,a,dict(selector,cursor=first["cursor"]))
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,pin)
