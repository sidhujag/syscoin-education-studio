"""Rendered caption layout and saved storyboard compatibility, entirely offline."""
import unicodedata
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from studio import org_store, story_render
from tests import test_storyboard


class Captions(unittest.TestCase):
    def lines(self,svg):
        nodes=ET.fromstring(svg).findall(".//{*}text[@font-weight='600']")
        self.assertTrue(nodes)
        for line in nodes:
            self.assertEqual(line.get("text-anchor"),"middle")
            self.assertEqual(line.get("lengthAdjust"),"spacingAndGlyphs")
            width=float(line.get("textLength"))
            self.assertGreater(width,0)
            self.assertGreaterEqual(float(line.get("x"))-width/2,90)
            self.assertLessEqual(float(line.get("x"))+width/2,1190)
            size=int(line.get("font-size"))
            self.assertGreaterEqual(size,18)
            self.assertGreaterEqual(float(line.get("y"))-size,500)
            self.assertLessEqual(float(line.get("y"))+size*.3,705)
        return nodes

    def test_widest_runs_survive_in_frames_animation_and_subtitles(self):
        samples=("W"*34,"m"*75,"WWWW "+" ".join(["WWWWWW"]*8),
                 "W"*240,"m"*240,"@Wm%"*60,"字"*240,"n\u0303"*120,"👩‍💻"*80)
        for text in samples:
            with self.subTest(sample=text[:6],length=len(text)):
                out=story_render._render(dict(frames=[dict(scene="studio",caption=text)]),"en")
                self.assertIn(text,out["vtt"])
                for packet in [out,*out["frames"]]:
                    lines=self.lines(packet["svg"])
                    joined="".join(line.text for line in lines)
                    self.assertEqual(joined.replace(" ",""),text.replace(" ",""))
                    for line in lines:
                        self.assertFalse(unicodedata.combining(line.text[0]))
                        self.assertFalse(line.text.endswith("\u200d"))

    def test_bilingual_names_amounts_and_whole_words(self):
        english=["Double-check minimum recommended memory with your community manager.",
                 "With Mika Soren and Suki Verne, Ana María sets a limit of 0.005 SYS for this example."]
        spanish=["Mínimo recomendado de memoria en el momento de la muestra.",
                 "María Esperanza confirmó que Mika Soren recibe 0,000025 SYS, con un valor de 2.345,67 EUR."]
        story=dict(frames=[dict(scene="workshop",caption=text) for text in english],
                   subtitles={"es":spanish})
        for language,captions,phrases in (
                ("en",english,["Mika Soren","Suki Verne","Ana María","0.005 SYS"]),
                ("es",spanish,["María Esperanza","Mika Soren","0,000025 SYS","2.345,67 EUR"])):
            out=story_render._render(story,language)
            for i,frame in enumerate(out["frames"]):
                lines=self.lines(frame["svg"])
                self.assertEqual(" ".join(line.text for line in lines),captions[i])
                self.assertIn(captions[i],out["vtt"])
                self.assertTrue(all(int(line.get("font-size"))>=47 for line in lines))
                if i==0:
                    self.assertEqual(len(lines),2)
                    self.assertEqual(lines[0].get("font-size"),"52")
                    widths=[float(line.get("textLength")) for line in lines]
                    self.assertGreater(min(widths)/max(widths),.75)
                else:
                    for phrase in phrases:
                        self.assertTrue(any(phrase in line.text for line in lines),phrase)

    def test_old_render_and_its_approval_are_never_reused(self):
        board=test_storyboard.Board()
        self.addCleanup(board.doCleanups)
        board.setUp()
        story=test_storyboard.lesson()
        story["frames"][0]["caption"]="m"*75
        with patch.object(story_render,"VERSION",1),patch.object(
                story_render,"_caption",return_value='<text x="0">Old renderer</text>'):
            board.save(story)
            board.approve(board.args())
            old=board.args()
            self.assertIn("Old renderer",board.publish(old)["svg"])
        current=board.args()
        self.assertNotEqual(current["pin"],old["pin"])
        self.assertEqual(board.details()["work"]["media"]["review"],"pending")
        self.assertRaises(org_store.Conflict,board.publish,old)
        self.assertRaises(org_store.Conflict,board.publish,current)
        packet=board.action(current,language="en")
        self.assertNotIn("Old renderer",packet["svg"])
        self.assertEqual(packet["source"]["frames"][0]["caption"],"m"*75)
        self.lines(packet["frames"][0]["svg"])
        board.approve(current)
        self.assertEqual(board.publish(current),packet)
