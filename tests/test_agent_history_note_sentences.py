from contextlib import nullcontext,redirect_stdout,redirect_stderr
import io,json,os
from unittest import TestCase,skipUnless
from unittest.mock import patch
from studio import agent_cli,agent_cloud,agent_recall
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks

class NoteLocale:
    setUp = PersonChecks.setUp
    location = PersonChecks.location

    def command(self,slot,*args,code=0):
        out,err=io.StringIO(),io.StringIO()
        backend=["--db",str(self.location(slot))] if self.fleet is None else ["--cloud",slot]
        deployment=nullcontext() if self.fleet is None else patch.object(
            agent_cloud,"deployment",side_effect=lambda:nullcontext(self.fleet))
        with deployment,redirect_stdout(out),redirect_stderr(err):
            self.assertEqual(agent_cli.main(Agent,[*backend,*args]),code,(out.getvalue(),err.getvalue()))
        self.assertEqual((out if code else err).getvalue(),"")
        return json.loads((err if code else out).getvalue())
    def test_unicode_complete_sentences_are_readable_local_history(self):
        a=Agent.create(self.location("local"),"Reader")
        cases=[
            ("ja","機材の確認は終了しました。","CopperTrail の検証は完了しました。","結果は暫定です。", "。",". "),
            ("hi","यह एक काल्पनिक परीक्षण विवरण है। ","CopperTrail परीक्षण पूरा हुआ। ","परिणाम अस्थायी है। ", "।","."),
            ("ar","هذا وصف تجربة افتراضية؟ ","CopperTrail هل اكتمل الاختبار؟ ","النتيجة أولية؟ ", "؟","?"),
            ("ja-question","機材の確認は終了しました？","CopperTrail の検証は完了しました？","結果は暫定です？", "？","? "),
            ("ja-exclamation","機材の確認は終了しました！","CopperTrail の検証は完了しました！","結果は暫定です！", "！","! "),
            ("hi-double","एक काल्पनिक विवरण है॥ ","CopperTrail परीक्षण पूरा हुआ॥ ","परिणाम अस्थायी है॥ ", "॥","."),
        ]
        for index,(lang,normal,chosen,amend,stop,ascii_stop) in enumerate(cases):
            with self.subTest(language=lang):
                query=f"CopperTrail{index}"
                chosen=chosen.replace("CopperTrail",query)
                note=normal*65+chosen+amend+normal*65
                self.assertGreater(len(note.encode()),1000)
                self.assertLess(len(note.encode()),12000)
                control=note.replace(stop,ascii_stop)
                note_id=self.command("local","remember",note)["memory"]
                control_id=self.command("local","remember",control)["memory"]
                recall=self.command("local","recall",query)["memories"]
                self.assertEqual({x["id"]:x["text"] for x in recall},{note_id:note,control_id:control})
                page=self.command("local","history",query,"--limit","2")["personal"]
                self.assertTrue(page["truncated"])
                excerpts={r["id"]:r for r in page["items"]}
                self.assertIn(control_id,excerpts,page)
                self.assertIn(chosen.replace(stop,ascii_stop).strip(),excerpts[control_id]["text"])
                self.assertIn(note_id,excerpts,page)
                self.assertIn(chosen.strip(),excerpts[note_id]["text"])
                self.assertIn(amend.strip(),excerpts[note_id]["text"])
                self.assertTrue(excerpts[note_id]["excerpt"])
                self.assertLessEqual(len(excerpts[note_id]["text"].encode()),1000)
                # The same local exact page is recoverable without changing the source.
                first=self.command("local","history",query,"--limit","1")["personal"]
                second=self.command("local","history",query,"--limit","1","--cursor",first["cursor"])["personal"]
                self.assertEqual({first["items"][0]["id"],second["items"][0]["id"]},{note_id,control_id})
                selector=dict(query=query,cursor="",open=[])
                with a.store() as db:
                    selected,pin=agent_recall.capture_page(db,a,selector)
                    self.assertEqual(agent_recall.restore_page(db,a,selector,pin),selected)
        archive=self.root/"notes.json"
        a.export(archive)
        clone=Agent.restore(self.location("clone"),archive)
        self.assertEqual(clone.history("CopperTrail0"),a.history("CopperTrail0"))
    def test_identifier_search_finds_complete_note_sentences_across_paragraphs(self):
        a=Agent.create(self.location("notes"),"Reader")
        start="IT budget approved。"
        text=start+"Neutral background。"*70+"\nUnrelated small sentence."
        key=a.remember(text)
        for query in ("IT budget","it budget","it_budget"):
            with self.subTest(query=query):
                page=a.history(query)["personal"]
                self.assertEqual([r["id"] for r in page["items"]],[key])
                row=page["items"][0]
                self.assertTrue(page["truncated"] and row["excerpt"])
                self.assertTrue(row["text"].startswith(start))
                self.assertLessEqual(len(row["text"].encode()),1000)
        self.assertEqual(a.recall("IT budget")[0]["text"],text)

    def test_stronger_note_excerpt_preserves_the_previous_selected_view(self):
        a=Agent.create(self.location("notes"),"Reader")
        strong="『US cargo 確認済み！？』"
        weak="Cargo update."
        key=a.remember(strong+"別の話題。"*90+"\n"+weak)
        selector=dict(query="US cargo",cursor="",open=[])
        with a.store() as db:
            found,pin=agent_recall.capture_page(db,a,selector)
            row,=found["items"]
            self.assertEqual(row["id"],key)
            self.assertIn(strong,row["text"])
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),found)
            # The previous identifier rule chose the only short line.
            with patch.object(agent_recall.client_terms,"_literal_query",return_value=({"cargo"},set(),set())):
                old,prior=agent_recall.capture_page(db,a,dict(selector,query="us cargo"))
            self.assertEqual(old["items"][0]["text"],weak)
            prior.update(binding=pin["binding"],ranking=4)
            self.assertEqual(agent_recall.restore_page(db,a,selector,prior),old)
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,a,selector,dict(pin,view=prior["view"]))

    def test_prior_visible_and_unpunctuated_whole_sentence_behavior_stays(self):
        a=Agent.create(self.location("notes"),"Reader")
        # Existing visible ASCII matched sentence followed by an indivisible
        # Unicode block: never replace or enlarge this prior excerpt.
        text="CopperTrail visible. "+"確認は終わりました。"*100
        key=self.command("notes","remember",text)["memory"]
        page=self.command("notes","history","CopperTrail")["personal"]
        self.assertEqual([(r["id"],r["text"],r["excerpt"]) for r in page["items"]],
                         [(key,"CopperTrail visible.",True)])
        # An over-cap sentence cannot be represented as a fact fragment.
        for i,line in enumerate(("x "*700+"LimeGate", "x "*700+" LimeGate。")):
            self.command("notes","remember",line)
        page=self.command("notes","history","LimeGate")["personal"]
        self.assertEqual(page,dict(items=[],truncated=True))
        # Consecutive punctuation and closing quotes stay with the sentence.
        quote='「CopperTrail1 は完了しました！？」'
        text='確認が終わりました。'*100+quote+'結果は暫定です。'+'確認が終わりました。'*100
        self.assertEqual(agent_recall._snippet(text,{"coppertrail1"}),"")
        visible=agent_recall._snippet(text,{"coppertrail1"},direct_note=True)
        self.assertIn(quote,visible)
        self.assertIn('結果は暫定です。',visible)
        self.assertLessEqual(len(visible.encode()),1000)
        # Exact note/source still contains all stored text.
        recall=self.command("notes","recall","LimeGate")["memories"]
        self.assertEqual(len(recall),2)
        self.assertTrue(all(len(r["text"].encode())>1000 for r in recall))

    def test_adjacent_unicode_closing_punctuation_stays_with_the_complete_note_excerpt(self):
        a=Agent.create(self.location("quotes"),"Reader")
        cases=(("‹","›","؟"),("《","》","？"),("【","】","？"),
               ("«","»","؟"),("「","」","？"),("（","）","？"))
        for i,(opening,closing,stop) in enumerate(cases):
            with self.subTest(closer=closing):
                query=f"CopperTrail{i}"
                quote=f"{opening}{query} هل اكتمل الاختبار{stop}{closing}"
                note="هذا وصف تجربة افتراضية؟ "*45+quote+"متن "*400+"؟"
                key=self.command("quotes","remember",note)["memory"]
                page=self.command("quotes","history",query)["personal"]
                self.assertEqual([r["id"] for r in page["items"]],[key])
                row=page["items"][0]
                self.assertTrue(row["excerpt"])
                self.assertIn(quote,row["text"])
                self.assertNotIn("متن",row["text"])
                self.assertLessEqual(len(row["text"].encode()),1000)
                raw=self.command("quotes","recall",query)["memories"]
                self.assertEqual({item["id"]:item["text"] for item in raw},{key:note})
                selector=dict(query=query,cursor="",open=[])
                with a.store() as db:
                    selected,pin=agent_recall.capture_page(db,a,selector)
                    self.assertEqual(agent_recall.restore_page(db,a,selector,pin),selected)


class SQLiteLocale(NoteLocale,TestCase): postgres=False
@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Disposable PostgreSQL")
class PostgresLocale(NoteLocale,TestCase): postgres=True
