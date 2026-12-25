"""Storyboard caption validation and vector export, without any providers."""
from unittest import TestCase
from xml.etree import ElementTree as ET

from studio import org_storyboard, story_render


def sample(text):
    return dict(language="en", frames=[dict(scene="studio", caption=text),
                                        dict(scene="outdoors", caption="Next.")])


class CaptionText(TestCase):
    def test_invalid_xml_noncharacters_are_rejected_in_every_track(self):
        for character in ("\ufffe", "\uffff"):
            for field in ("caption", "subtitle"):
                with self.subTest(character=repr(character), field=field):
                    story = sample("An example" + character if field == "caption" else "An example")
                    if field == "subtitle":
                        story["subtitles"] = {"es": ["Ejemplo" + character, "Después."]}
                    with self.assertRaisesRegex(ValueError, "valid text"):
                        org_storyboard.normalize(story)

    def test_valid_multilingual_text_exports_as_parseable_xml(self):
        story = sample("A < B & José — 中文 👩‍💻")
        story["subtitles"] = {"es": ["Ejemplo: a & b", "Después."]}
        normalized = org_storyboard.normalize(story)
        for language in ("en", "es"):
            packet = story_render._render(normalized, language)
            ET.fromstring(packet["svg"])
            for frame in packet["frames"]:
                ET.fromstring(frame["svg"])
