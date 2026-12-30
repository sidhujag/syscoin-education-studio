"""Exact pure storyboard renderer: no database module, reads or writes."""
import ast
from functools import cache
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import re
import unicodedata
from unittest import TestCase

# Execute the exact pure vector renderer definitions, without importing its
# persistence module or any other operational package.
source = Path(__file__).resolve().parents[1] / "studio" / "story_render.py"
constants = {"_ART", "_ADVANCE", "_CAPTION_WIDTH"}
functions = {"_advance", "_layout", "_caption", "_panel", "_svg", "_cue", "_render"}
nodes = []
for item in ast.parse(source.read_text(encoding="utf-8")).body:
    if (isinstance(item, ast.Assign) and
            any(isinstance(target, ast.Name) and target.id in constants for target in item.targets)):
        nodes.append(item)
    elif isinstance(item, ast.FunctionDef) and item.name in functions:
        nodes.append(item)
renderer = dict(escape=escape, math=math, re=re, unicodedata=unicodedata)
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), renderer)
layout, caption, render = (renderer[key] for key in ("_layout", "_caption", "_render"))

LANGS = ["en", "es", "fr", "ar", "zh"]
NORMAL = [
    "Read this fictional example carefully, then discuss the steps in small groups and compare your observations with another short practice exercise. ",
    "École de pratique: lisez cette idée, discutez des exemples puis comparez les résultats avec une nouvelle question. ",
    "هذه قصة خيالية عن العمل والتعلم. اقرأ الفكرة ثم ناقش الخطوات مع مجموعتك. ",
    "这是一段虚构的学习说明。阅读文字，然后比较示例并讨论不同的方法。 ",
]


def storyboard(kind):
    captions = [
        NORMAL[i % len(NORMAL)] + f"Sample {i}" if kind == "normal"
        else "SampleX" * 17 + str(i) if kind == "long"
        else "SampleX" * 33 + str(i) if i % 2 == 0 else "Short " + str(i)
        for i in range(30)
    ]
    return dict(language="en", frames=[
        dict(scene=["studio", "workshop", "conversation", "outdoors"][i % 4],
             caption=captions[i], stage="educational") for i in range(6)
    ], subtitles={lang: captions[k * 6:k * 6 + 6] for k, lang in enumerate(LANGS) if k})


class StoryboardLayoutStatic(TestCase):
    def test_layout_ties_widths_and_script_boundaries(self):
        cases = [
            ("Alice Bob reviewed 42 ms samples, then compared the measured output with a second example.",
             47, [("Alice Bob reviewed 42 ms samples,", 794.77),
                  ("then compared the measured", 657.06),
                  ("output with a second example.", 685.73)]),
            ("A < B & José — 中文 👩‍💻, École and E\u0301cole — compare the next lesson.",
             52, [("A < B & José — 中文 👩‍💻, École and", 880.88),
                  ("E\u0301cole — compare the next lesson.", 828.36)]),
            ("عَرَ مثال للتعلم والعمل الجماعي. اقرأ الفكرة ثم ناقش الخطوات مع مجموعتك. هذا مثال خيالي.",
             47, [("عَرَ مثال للتعلم والعمل الجماعي.", 829.55),
                  ("اقرأ الفكرة ثم ناقش الخطوات", 755.29),
                  ("مع مجموعتك. هذا مثال خيالي.", 720.51)]),
            ("漢字" * 120, 24, [("漢字" * 20, 960.0)] * 6),
            ("👩‍🔬" * 60, 32, [("👩‍🔬" * 15, 960.0)] * 4),
            ("SampleX" * 19 + "Z", 37,
             [("SampleXSampleXSampleXSampleXSampleXSampleXSa", 986.79),
              ("mpleXSampleXSampleXSampleXSampleXSampleXSampl", 1007.14),
              ("eXSampleXSampleXSampleXSampleXSampleXSampleXZ", 1009.36)]),
        ]
        for text, size, lines in cases:
            with self.subTest(text=text[:30]):
                self.assertEqual(layout(text), (size, lines))
                self.assertTrue(all(0 < length <= 1100 for _, length in lines))

    def test_maximum_frame_and_caption_track_packets_remain_byte_exact(self):
        # Golden packet digests from the preceding renderer implementation's exact
        # output, including SVG, frame timings and VTT, not a pixel tolerance.
        expected = {
            "normal": "edd3196ae53413bf21be1fc0c307a260a84d640cfb3b3857c95e2bd8151a8d23",
            "long": "49f5a82dfd224562b0df6aab246a6aee596c7926688fb547e304525a11681ff1",
            "concentrated": "d9b8564e172d9deaa4368a34cbfc1cd8ba0ff9891f594688d348427448a1d989",
        }
        for kind, digest in expected.items():
            with self.subTest(kind=kind):
                story = storyboard(kind)
                self.assertLessEqual(len(json.dumps(story, ensure_ascii=False)), 4800)
                captions = [frame["caption"] for frame in story["frames"]]
                captions += [text for track in story["subtitles"].values() for text in track]
                self.assertEqual(len(set(captions)), 30)
                self.assertTrue(all(0 < len(text) <= 240 for text in captions))
                render_caption = cache(caption)
                packets = [render(story, lang, render_caption=render_caption) for lang in LANGS]
                for packet in packets:
                    self.assertEqual(len(packet["frames"]), 6)
                    previous = 0
                    for frame in packet["frames"]:
                        self.assertEqual(frame["start_ms"], previous)
                        previous = frame["end_ms"]
                    self.assertEqual(previous, packet["duration_ms"])
                encoded = json.dumps(packets, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                self.assertEqual(sha256(encoded).hexdigest(), digest)

    def test_duration_and_unfittable_caption_boundaries(self):
        story = dict(language="en", frames=[
            dict(scene="studio", caption="First.", seconds=3),
            dict(scene="outdoors", caption="Next.", seconds=20),
        ])
        packet = render(story, "en")
        self.assertEqual(packet["duration_ms"], 23000)
        self.assertIn("00:00:00.000 --> 00:00:03.000", packet["vtt"])
        self.assertIn("00:00:03.000 --> 00:00:23.000", packet["vtt"])
        for text in ("", " ", "W" * 1000):
            with self.subTest(text=text[:12]):
                with self.assertRaisesRegex(ValueError, "Shorten the storyboard caption"):
                    layout(text)
