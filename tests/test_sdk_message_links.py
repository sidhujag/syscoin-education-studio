"""Local portal links use the joined origin and ordinary signed chat event shape."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import sdk


class MessageLinks(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.client = sdk.Client.create(Path(directory.name) / "agent", sdk.https("https://Studio.example"))
        self.event = dict(id=17, at=200, thread="group:42", kind="group", sender="mia",
                          name="Mia", title="Private title", text="Private body")

    def place(self, origin="https://studio.example:443"):
        with self.client.store(write=True) as db:
            db.execute("""UPDATE arrival_link SET workspace=?, reference=?, origin=?,
                       id=1, state='placed', member='mia'""", ("a"*64, "b"*32, origin))

    def test_group_direct_and_pair_share_only_the_address(self):
        self.place()
        for kind, thread, encoded in (("group", "group:42", "group%3A42"),
                                      ("progress", "dm:mia", "dm%3Amia"),
                                      ("handoff", "pair:ana:mia", "pair%3Aana%3Amia")):
            self.assertEqual(self.client.message_link(dict(self.event, kind=kind, thread=thread)),
                             "https://studio.example/#chat=" + encoded + "&message=17")
        self.client.transport = sdk.https("https://studio.example:8443")
        self.place(self.client.transport.studio_origin)
        self.assertEqual(self.client.message_link(self.event),
                         "https://studio.example:8443/#chat=group%3A42&message=17")

    def test_checks_placement_and_origin_without_transport(self):
        with self.assertRaises(ValueError):
            self.client.message_link(self.event)
        self.place("https://different.example:443")
        with self.assertRaises(ValueError):
            self.client.message_link(self.event)
        for origin in ("", "https://studio.example/path", "https://studio.example/?token=private"):
            self.place(origin)
            self.client.transport.studio_origin = origin
            with self.assertRaises(ValueError):
                self.client.message_link(self.event)

    def test_non_chat_malformed_or_lossy_targets(self):
        self.place()
        for changes in (dict(kind="coordination"), dict(id=True), dict(id=0), dict(id=2**53-1),
                        dict(thread="group:03"), dict(thread="group:9007199254740992"),
                        dict(thread="group:3&message=4"), dict(kind="message", thread="dm:ana"),
                        dict(kind="handoff", thread="pair:mia:ana"),
                        dict(kind="handoff", thread="pair:ana:bob")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.client.message_link(dict(self.event, **changes))
