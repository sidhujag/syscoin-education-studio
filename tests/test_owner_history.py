"""Owner and invited channel histories recheck only app cards on this page."""
import json
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from studio import app_native, cloud, cloud_view, org_apps, org_store
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps as apps


class OwnerHistory(TestCase):
    def setUp(self):
        fixture = self.fixture = setup_fixture(self,apps.Apps())
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: fixture.p.now)))
        self.service = cloud.Service.__new__(cloud.Service)
        self.service.__dict__.update(vars(fixture.service))
        self.service.pool = self.service.swarm.db_path.pool
        self.member = fixture.room.t.member

    def read(self, op, thread, token="owner", **query):
        response = self.service.handle(op, query, token, None, thread)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.body)

    def test_no_external_apps_keeps_the_worker_registry_and_skips_chat_polls(self):
        hub = self.service.apps = self.service.swarm.org_apps = org_apps.Hub(native=app_native.registry())
        with patch.object(hub, "read", side_effect=AssertionError("No external catalog")):
            for owner in (False, True):
                view = cloud_view.snapshot(self.service.swarm, owner=owner)
                self.assertNotIn("app_revision", view)
        self.assertIn("studio.meet", hub.native)
        self.assertNotIn("studio.mail", hub.native)

    def test_owner_reply_comes_from_the_conversation_on_a_fresh_workspace(self):
        with self.fixture.p.db() as db:
            key = org_store.event(db, self.fixture.p.now, self.member, "owner", "Report",
                                  "The draft is ready.", peer="owner")
            with self.subTest(schema="owner history"):
                self.assertFalse(db.table_exists("org_chat_suggestions"))
        for op, thread in (("messages", self.member), ("conversation", "dm:"+self.member)):
            with self.subTest(op=op):
                page = self.read(op, thread)
                item = page["items"][-1]
                self.assertEqual((item["id"], item["body"]), (key, "The draft is ready."))
                self.assertNotIn("follow_up", page)

    def test_caption_alone_does_not_load_an_installation(self):
        with self.fixture.p.db() as db:
            key = org_store.event(db, self.fixture.p.now, "owner", "message", "Question",
                                  "Shared an app result.", peer=self.member)
        hub = self.service.apps
        with patch.object(hub, "read", wraps=hub.read) as read:
            for op, thread in (("messages", self.member), ("conversation", "dm:"+self.member)):
                item = self.read(op, thread)["items"][-1]
                self.assertEqual(item["id"], key)
                self.assertNotIn("app_card", item)
                self.assertEqual("unread" in item, op == "messages")
            read.assert_not_called()

    def test_visible_and_withdrawn_card_on_both_owner_routes_and_invited_branch(self):
        fixture = self.fixture
        target = fixture.open()
        fixture.api(dict(apps.CALL, **target))
        room = fixture.room
        root = room.post("Opening discussion")["event_id"]
        for i, (thread, head) in enumerate((("owner:"+self.member, 0), (room.thread, root))):
            fields = dict(source=apps.REQ, destination=dict(thread=thread, root=head), **target)
            preview = fixture.api(dict(action="preview", **fields))
            fixture.api(dict(action="share", mode="live", request_id=apps.REQ+str(i),
                             stamp=preview["stamp"], **fields))
        for active in (True, False):
            if not active:
                fixture.entry["access"]["owner"] = dict(apps.GRANT, present=[])
                fixture.install()
            for page in (self.read("messages", self.member),
                         self.read("conversation", "dm:"+self.member),
                         self.read("conversation", room.thread, root=str(root))):
                item = page["items"][-1]
                self.assertEqual("app_card" in item, active)
                if active:
                    self.assertEqual(item["app_card"]["data"], apps.ANSWER["data"])
            guest = self.read("channel-read", room.thread, "guest", root=str(root))["items"][-1]
            self.assertEqual("app_card" in guest, active)
            if active:
                self.assertEqual(guest["app_card"]["summary"], apps.ANSWER["summary"])
                self.assertNotIn("data", guest["app_card"])
        self.assertEqual(len(fixture.calls), 1)


if __name__ == "__main__":
    main()
