"""Portal file links select one original slot through signed document reads."""
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_shared_files, agent_store, sdk


ORIGIN = "https://studio.example:443"
LINK = "https://studio.example/#chat=group%3A4&message=42&file=0"


class FileLinks(TestCase):
    def setUp(self):
        self.raw = b"Notes in confidence."
        self.file = dict(slot=0, filename="Private.txt", mime="text/plain", size=len(self.raw),
                         sha256=sha256(self.raw).hexdigest())
        self.event = dict(id=42, at=200, thread="group:4", kind="group", sender="ana",
                          name="Ana", title="Private title", text="Private body", files=[self.file])
        self.requests = []
        self.withdraw = False
        signer = wire.Ed25519PrivateKey.generate()

        def exchange(request):
            signed = wire._verify(self.client.public_key, b"request", request)
            self.assertEqual(signed["action"], "files")
            data = signed["data"]
            self.requests.append(data)
            if data["action"] == "read":
                result = dict(event=42, part=0, file=self.file, data=b64encode(self.raw).decode())
                if self.withdraw:
                    self.event["files"] = []
            else:
                self.assertEqual(data["action"], "list")
                result = dict(event=42, files=self.event["files"])
            return wire._signed(signer, b"reply", dict(request=agent_store.digest(request),
                                id=1, state="placed", member="mia", result=result))

        exchange.studio_origin = ORIGIN
        path = Path(self.enterContext(TemporaryDirectory())) / "agent"
        self.client = sdk.Client.create(path, exchange)
        with self.client.store(write=True) as db:
            db.execute("""UPDATE arrival_link SET workspace=?, reference=?, origin=?,
                       id=1, state='placed', member='mia'""", (wire._public(signer), "b"*32, ORIGIN))

    def test_exact_visible_file_and_canonical_address_only(self):
        for kind, thread, encoded in (("group", "group:4", "group%3A4"), ("message", "dm:mia", "dm%3Amia"),
                                      ("handoff", "pair:ana:mia", "pair%3Aana%3Amia")):
            event = dict(self.event, kind=kind, thread=thread)
            url = self.client.message_link(event, file=dict(self.file))
            self.assertEqual(url, LINK.replace("group%3A4", encoded))
            self.assertEqual(agent_shared_files.parse_link(url, origin=ORIGIN, member="mia"), (thread, 42, 0))
        for file in (dict(self.file, slot=False), dict(self.file, slot=1), dict(self.file, sha256="0"*64),
                     dict(self.file, filename="Other.txt")):
            self.assertRaises(ValueError, self.client.message_link, self.event, file)
        for changes in (dict(files=[]), dict(superseded=True), dict(kind="message")):
            self.assertRaises(ValueError, self.client.message_link, dict(self.event, **changes), self.file)
        self.assertEqual(self.requests, [])

    def test_foreign_or_ambiguous_link_does_not_dispatch(self):
        for old, new in (("https:", "http:"), ("studio.", "other."), ("example/", "example:443/"),
                         ("example/", "example:8443/"), ("/#", "/?extra#"), ("/#", "/dir/#"),
                         ("%3A", "%3a"), ("%3A", ":"), ("group%3A4", "dm%3Aana"),
                         ("group%3A4", "pair%3Amia%3Aana"), ("group%3A4", "pair%3Aana%3Abob"),
                         ("42", "042"), ("42", "9007199254740991"), ("&message=42", ""),
                         ("&file=0", ""), ("file=0", "file=4"), ("file=0", "file=00"),
                         ("file=0", "file=0&file=1"), ("file=0", "file=0&name=notes")):
            with self.subTest(new=new):
                self.assertRaises(ValueError, self.client.files.download_link, LINK.replace(old, new))
        self.assertEqual(self.requests, [])

    def test_original_slot_after_withdrawal_and_verified_download(self):
        self.file["slot"] = 3
        url = self.client.message_link(self.event, self.file)
        self.assertEqual(url, LINK[:-1]+"3")
        self.assertRaises(ValueError, self.client.files.resolve_link, LINK)
        self.assertEqual(self.client.files.resolve_link(url), (42, self.file))
        lookup = dict(action="list", event=42, thread="group:4")
        self.assertEqual(self.requests, [lookup, lookup])
        self.withdraw = True
        self.assertRaises(ValueError, self.client.files.download_link, url)
        self.assertEqual(self.requests[2:], [lookup, dict(action="read", event=42, slot=3,
                         sha256=self.file["sha256"], part=0), dict(action="list", event=42)])
        self.withdraw = False
        self.event["files"] = [self.file]
        self.assertEqual(self.client.files.download_link(url), self.raw)


class SignedFileLinks(TestCase):
    def setUp(self):
        from tests import test_peer_placement
        from tests.borrowed_fixture import setup_fixture
        from tests.test_agent_shared_documents import Documents
        # The in-process signed transport has the same fixed origin at join and read.
        self.enterContext(patch.object(test_peer_placement.Placement.exchange, "studio_origin", ORIGIN, create=True))
        self.docs = setup_fixture(self, Documents())

    def test_pair_link_requires_current_source_and_matching_thread(self):
        from studio import cloud_media
        d = self.docs
        keys = [d.ada.files.upload("Plan.txt", "text/plain", raw) for raw in (b"first", b"second")]
        event = d.ada.post(d.ids["Bob"], "Plans.", operation="share", files=keys)["result"]["event"]
        item = next(e for e in d.bob.events(after=0)["events"] if e["id"] == event)
        first, second = [d.bob.message_link(item, file) for file in item["files"]]
        self.assertEqual(d.ada.files.download_link(first), b"first")
        self.assertRaises(ValueError, d.bob.files.resolve_link, LINK.replace("42", str(event)))
        with d.team.path.pool.connection() as pg:
            cloud_media.remove(pg, dict(id=keys[0], event_id=event, confirm=True))
        self.assertRaises(ValueError, d.bob.files.resolve_link, first)
        self.assertEqual(d.bob.files.download_link(second), b"second")

    def test_group_link_is_not_an_invitation_or_a_membership_snapshot(self):
        d = self.docs
        room = d.create()
        d.join(room, d.ada, d.bob)
        key = d.ada.files.upload("Guide.txt", "text/plain", b"current stay")
        event = d.ada.chat.post(d.ada.chat.get(room), "Guide.", operation="share",
                                files=[key], mentions=[d.ids["Bob"]])["event_id"]
        item = next(e for e in d.bob.events(after=0)["events"] if e["id"] == event)
        url = d.bob.message_link(item, item["files"][0])
        self.assertEqual(d.bob.files.download_link(url), b"current stay")
        self.assertRaises(ValueError, d.cam.files.resolve_link, url)
        d.join(room, d.ada, d.cam, "later")
        self.assertRaises(ValueError, d.cam.files.resolve_link, url)
        d.bob.chat.leave(d.bob.chat.get(room), operation="leave")
        self.assertRaises(ValueError, d.bob.files.resolve_link, url)

    def test_pending_owner_message_still_checks_its_exact_dm(self):
        from studio import org_agent_history, org_store
        d = self.docs
        d._owner()
        staged = d._body(b"private")
        d._send_owner("upload", staged)
        with d.team.db() as db:
            version = org_store.settings(db)["version"]
        event = d._send_owner("message", dict(member_id=d.ids["Bob"], body="Read the plan.",
                              version=version, request_id="owner-plan", media=[staged["id"]]))["event_id"]
        wrong = LINK.replace("42", str(event))
        url = wrong.replace("group%3A4", "dm%3A" + d.ids["Bob"])
        # A pending delivery can be excluded from ambient replay.
        with patch.object(org_agent_history, "_event_view", return_value={}):
            self.assertRaises(ValueError, d.bob.files.resolve_link, wrong)
            self.assertEqual(d.bob.files.download_link(url), b"private")
