"""Exact per-record caption rendering on both disposable workspace stores."""
from hashlib import sha256
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
import zlib

from studio import org_storyboard, org_store, story_render
from tests import test_storyboard as fixture, test_storyboard_preview_projection as projection


def storyboard(*, regional=False):
    # Regional Simplified Chinese tracks can legitimately share captions.
    # Keep the actual authoring fixture within the 4,800-character limit.
    prefix = [
        "在这个教学示例中，我们先检查软件版本，然后记录当前配置和测试结果。",
        "开始比较之前，请保留原始输入和预期结果。每次修改之后都检查实际输出。",
        "阅读文档时，先找到与当前软件版本对应的资料。若发现说明存在差异，请记录检查过程。",
        "最后整理各项检查记录，说明哪些测试已经完成，哪些细节还需要后续确认。",
    ]
    tail = ("这个示例只说明如何记录与复核技术资料。请根据自己的环境检查每一个步骤。"
            "保留测试条件、观察结果和需要确认的问题，以便再次比较。")
    captions = [(head + tail * 3)[:195] for head in prefix]
    frames = [dict(scene=scene, caption=caption, stage="educational", source=1)
              for scene, caption in zip(("studio", "workshop", "outdoors", "conversation"), captions, strict=True)]
    tracks = {"zh-CN": captions, "zh-Hans": captions}
    if regional:
        tracks.update({"zh-SG": captions, "zh-MY": captions})
    else:
        tracks.update(en=[f"Example {i+1}. Check the source, preserve the original result and record the test conditions."
                          for i in range(4)],
                      es=[f"Ejemplo {i+1}. Comprueba la fuente, conserva el resultado original y anota las condiciones de la prueba."
                          for i in range(4)])
    story = dict(language="zh", rights="original", frames=frames, subtitles=tracks)
    assert len(json.dumps(story, ensure_ascii=False)) <= 4800
    return story


class CaptionReuse:
    setUp = projection.Projection.setUp

    def test_exact_record_packets_and_scope(self):
        b = self.board
        for kind, story, distinct in (("ordinary", fixture.lesson(), 6), ("mixed", storyboard(), 12),
                                      ("regional", storyboard(regional=True), 4),
                                      ("new record", storyboard(regional=True), 4)):
            with self.subTest(kind=kind):
                normalized = org_storyboard.normalize(story)
                expected = []
                for language in sorted([normalized["language"], *normalized.get("subtitles", {})]):
                    # An independent render does not use the record's cache.
                    packet = zlib.compress(org_store.compact(story_render._render(normalized, language)).encode())
                    expected.append((language, story_render.VERSION, story_render._digest(normalized),
                                     sha256(packet).hexdigest(), packet))
                with patch.object(story_render, "_caption", wraps=story_render._caption) as layout:
                    b.save(story)
                with b.db() as db:
                    rows = list(map(tuple, db.execute("""SELECT language,renderer,input_digest,output_digest,packet
                        FROM org_story_renders WHERE work=? ORDER BY language""", (b.work,))))
                self.assertEqual(rows, expected)
                print("STORYBOARD_CAPTION_RECORD", self.postgres, kind, layout.call_count,
                      [row[3] for row in rows], flush=True)
                self.assertEqual(layout.call_count, distinct)

    def test_exact_preview_and_review_after_regional_render(self):
        b = self.board
        story = storyboard(regional=True)
        b.save(story)
        original = b.args()
        packet = b.action(original, language="zh-Hans")
        self.assertEqual(packet["source"]["subtitles"]["zh-Hans"], story["subtitles"]["zh-Hans"])
        b.approve(original)
        current = b.args()
        self.assertEqual(b.publish(current), b.action(current, language="zh"))
        self.assertEqual(b.action(current, language="zh-Hans"), packet)
        # A failure on a later track must roll back the whole replacement,
        # not leave a partial set of packets or retire the approved revision.
        failed = dict(story, subtitles=dict(story["subtitles"]))
        changed = list(failed["subtitles"]["zh-MY"])
        changed[-1] = "新的检查说明。"
        failed["subtitles"]["zh-MY"] = changed
        render = story_render._caption
        def reject_one(text):
            if text == changed[-1]:
                raise ValueError("Synthetic render failure.")
            return render(text)
        with b.db() as db:
            before = list(map(tuple, db.execute("SELECT * FROM org_story_renders ORDER BY work,language")))
        with patch.object(story_render, "_caption", side_effect=reject_one):
            with self.assertRaisesRegex(ValueError, "Synthetic render failure"):
                b.save(failed)
        with b.db() as db:
            self.assertEqual(list(map(tuple, db.execute("SELECT * FROM org_story_renders ORDER BY work,language"))), before)
        self.assertEqual(b.args(), current)
        self.assertEqual(b.publish(current), b.action(current, language="zh"))
        # Retry the valid replacement as a fresh current record.
        b.save(story)
        self.assertEqual(b.details()["work"]["media"]["review"], "pending")
        with self.assertRaises(org_store.Conflict):
            b.action(current, language="zh-Hans")
        with self.assertRaises(org_store.Conflict):
            b.publish(b.args())


class SQLiteCaptions(CaptionReuse, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL workspace")
class PostgresCaptions(CaptionReuse, TestCase):
    postgres = True
