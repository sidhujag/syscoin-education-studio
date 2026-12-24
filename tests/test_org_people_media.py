"""Channel grants and actual read handlers, with synthetic preview rows only."""
from base64 import b64encode
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_media, cloud_people, cloud_understand, org_channel_media, org_store as store
from studio.cloud_identity import Principal
from tests.test_org_people_view import NOW, add, create, post, remove
from tests import seeded_roster


JPEG = b"\xff\xd8\xffsynthetic\xff\xd9"
STILL = b"\xff\xd8\xffposter\xff\xd9"


class Preview(TestCase):
    def setUp(self):
        self.now = NOW
        self.enterContext(patch.object(cloud_people, "time", SimpleNamespace(time=lambda: self.now)))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workspace"
        seeded_roster.init(self.path, NOW)
        self.files, self.reads = {}, []
        self.db = None
        path = SimpleNamespace(org_database=self.database, pool=SimpleNamespace(connection=lambda: nullcontext(self)))
        self.service = SimpleNamespace(swarm=SimpleNamespace(db_path=path))
        with store.database(self.path, write=True) as db:
            self.group = create(db, "Review")
            self.old = self.share(db, "Before admission.")
            self.actor = add(db, self.group)
            self.plain = post(db, self.group, "Legacy upload.")
            self.files[self.plain, 0] = ("image/png", 120, JPEG)
            self.root = self.share(db, "New image.")
        self.user = Principal(self.actor, "participant", NOW+60, 0)

    @contextmanager
    def database(self, write):
        self.assertFalse(write)
        with store.database(self.path) as db:
            self.db = db
            db.execute("PRAGMA query_only=ON")
            yield db
            self.db = None

    def execute(self, sql, args):
        # Exercise the real attachment reader inside the same grant transaction.
        self.assertTrue(self.db.in_transaction)
        self.assertIn("SELECT event_id,position,mime,size,preview FROM studio_media", sql)
        self.assertIn("FOR SHARE", sql)
        ids, = args
        self.reads.append(ids)
        return [(event, slot, *row) for (event, slot), row in sorted(self.files.items()) if event in ids]

    def share(self, db, body, **kw):
        event = post(db, self.group, body, **kw)
        org_channel_media.share(db, event)
        self.files[event, 0] = ("image/png", 120, JPEG)
        return event

    def read(self, **query):
        return cloud_people.route(self.service, self.user, "channel-read",
                                  {k: str(v) for k, v in query.items()}, "group:" + str(self.group))

    def fetch(self, **kw):
        data = dict(group_id=self.group, event=self.root, slot=0, preview=sha256(JPEG).hexdigest())
        return cloud_people.route(self.service, self.user, "channel-preview", {**data, **kw}, "")

    def test_visible_roots_and_replies_include_only_sparse_preview_references(self):
        with store.database(self.path, write=True) as db:
            reply = self.share(db, "Video still.", parent=self.root)
        del self.files[reply, 0]
        self.files[reply, 3] = ("video/webm", 2100, memoryview(STILL))
        root = [dict(slot=0, mime="image/png", preview=sha256(JPEG).hexdigest())]
        video = [dict(slot=3, mime="video/webm", preview=sha256(STILL).hexdigest())]
        page = self.read()
        plain, image, clip = page["items"]
        self.assertNotIn("previews", plain)
        self.assertEqual(image["previews"], root)
        self.assertEqual(clip["previews"], video)
        self.assertNotIn("previews", clip["reply"])
        self.assertNotIn("previews", clip["discussion"])
        self.assertNotIn(b64encode(JPEG).decode(), json.dumps(page))
        branch = self.read(root=reply)
        self.assertEqual(branch["root"]["previews"], root)
        self.assertEqual(branch["items"][0]["previews"], video)
        self.assertEqual(self.reads, [[self.root, reply]] * 2)
        self.assertEqual(self.fetch(), {"data": b64encode(JPEG).decode()})
        self.assertEqual(self.fetch(event=reply, slot=3, preview=video[0]["preview"]),
                         {"data": b64encode(STILL).decode()})
        self.assertRaises(store.Conflict, self.fetch, event=reply, slot=3)
        self.assertRaises(store.Conflict, self.fetch, slot=1)

    def test_private_unmarked_nonowner_and_analysis_are_ineligible_even_with_known_bytes(self):
        with store.database(self.path, write=True) as db:
            agent = self.share(db, "Agent note.", author="engineering")
            dm = store.event(db, NOW, "owner", "message", "Test", "Private.", peer="engineering")
            org_channel_media.share(db, dm)
            self.files[dm, 0] = ("image/jpeg", 500, JPEG)
            # Explicit retained recording-analysis receipt, not a new analysis capability.
            db.execute("""CREATE TABLE org_clip_access(event INTEGER REFERENCES org_events(id),
                actor TEXT REFERENCES org_members(id),attachment TEXT NOT NULL,model TEXT NOT NULL,
                route INTEGER NOT NULL,expires INTEGER NOT NULL,turn INTEGER,receipt TEXT,route_pin TEXT,
                PRIMARY KEY(event,actor)) WITHOUT ROWID""")
            db.execute("""INSERT INTO org_clip_access(event,actor,attachment,model,route,expires)
                VALUES(?,'engineering','original','test',1,?)""", (self.root, NOW-1))
        for event in (self.old, self.plain, agent, self.root, dm):
            self.assertRaises(store.Conflict, self.fetch, event=event)
        self.assertNotIn("previews", json.dumps(self.read()))
        self.assertEqual(self.reads, [])

    def test_ineligible_ancestor_blocks_every_descendant(self):
        with store.database(self.path, write=True) as db:
            hidden = self.share(db, "New reply to an older conversation.", parent=self.old)
            child = self.share(db, "Another reply.", parent=hidden)
            fresh = self.share(db, "New discussion.", parent=self.root)
        self.assertIn("data", self.fetch(event=fresh))
        self.reads.clear()
        with store.database(self.path, write=True) as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)", (self.root, NOW+5))
        self.assertNotIn("previews", json.dumps(self.read()))
        for event in (hidden, child, self.root, fresh):
            self.assertRaises(store.Conflict, self.fetch, event=event)
        self.assertEqual(self.reads, [])

    def test_rejoin_and_wrong_channel_do_not_recover_earlier_previews(self):
        with store.database(self.path, write=True) as db:
            other = create(db, "Other")
            # Keep one grant so the same identity survives leaving this room.
            self.assertEqual(add(db, other), self.actor)
            remove(db, self.group, self.actor)
        self.assertRaises(PermissionError, self.fetch)
        self.assertRaises(PermissionError, self.fetch, group_id=other+1)
        with store.database(self.path, write=True) as db:
            self.assertEqual(add(db, self.group), self.actor)
            later = self.share(db, "Current.")
        self.assertRaises(store.Conflict, self.fetch, group_id=other, event=later)
        self.assertRaises(store.Conflict, self.fetch)
        self.assertIn("data", self.fetch(event=later))
        self.assertEqual(self.reads, [[later]])

    def test_changed_digest_removal_and_withdrawal(self):
        self.assertIn("data", self.fetch())
        self.files[self.root, 0] = ("image/jpeg", 300, STILL)
        self.assertRaises(store.Conflict, self.fetch)
        self.assertIn("data", self.fetch(preview=sha256(STILL).hexdigest()))
        del self.files[self.root, 0]
        self.assertNotIn("previews", json.dumps(self.read()))
        self.assertRaises(store.Conflict, self.fetch, preview=sha256(STILL).hexdigest())
        self.files[self.root, 0] = ("image/jpeg", 300, JPEG)
        with store.database(self.path, write=True) as db:
            db.execute("DELETE FROM org_channel_previews WHERE event=?", (self.root,))
        self.reads.clear()
        self.assertRaises(store.Conflict, self.fetch)
        self.assertEqual(self.reads, [])

    def test_invalid_attachments_and_size_bound(self):
        maximum = JPEG[:-2] + bytes(cloud_media.MAX_PREVIEW-len(JPEG)) + JPEG[-2:]
        self.files[self.root, 0] = ("image/jpeg", cloud_media.MAX_MESSAGE, maximum)
        self.assertIn("data", self.fetch(preview=sha256(maximum).hexdigest()))
        for mime, size, raw in (("audio/ogg", 50, JPEG), ("image/png", 0, JPEG),
                                ("image/webp", cloud_media.MAX_MESSAGE+1, JPEG),
                                ("image/jpeg", 20, b"invalid\xff\xd9"), ("image/jpeg", 20, JPEG[:-2]),
                                ("image/jpeg", 20, maximum[:-2]+b"!\xff\xd9")):
            self.files[self.root, 0] = (mime, size, raw)
            self.assertNotIn("previews", json.dumps(self.read()))
            self.assertRaises(store.Conflict, self.fetch, preview=sha256(raw).hexdigest())

    def test_exact_request_shape_and_session_expiry(self):
        for invalid in (dict(group_id=True), dict(event=str(self.root)), dict(slot=-1), dict(slot=4),
                        dict(slot=False), dict(preview=0), dict(preview="A"*64), dict(file="original")):
            self.assertRaises(ValueError, self.fetch, **invalid)
        self.now = self.user.expires_at
        self.assertRaises(PermissionError, self.fetch)
        self.assertEqual(self.reads, [])
        for request in (self.fetch, self.read):
            with patch.object(cloud_people, "time", SimpleNamespace(time=iter([NOW, self.now]).__next__)):
                self.assertRaises(PermissionError, request)
        self.assertEqual(self.reads, [[self.root]] * 2)

    def test_socket_sends_references_only_and_post_rechecks_the_grant(self):
        from tests.test_cloud_portal_stream import Stream, cloud_updates
        portal = Stream()
        self.addCleanup(portal.doCleanups)
        portal.setUp()
        portal.user = self.user
        portal.service.swarm.db_path = self.service.swarm.db_path

        def listen(service, actor):
            self.assertEqual(actor, self.actor)
            return portal.listen(service, None)

        url = "/api/studio?op=channel-preview"
        with patch.object(cloud_updates, "listen", listen), portal.ready() as ws:
            page = portal.request(ws, 1, "channel-read", member="group:" + str(self.group))
            ref, = page["items"][-1]["previews"]
            self.assertEqual(set(ref), {"slot", "mime", "preview"})
            body = dict(group_id=self.group, event=self.root, slot=ref["slot"], preview=ref["preview"])
            portal.request(ws, 2, "channel-preview", 404, body=body)
            reply = portal.client.post(url, json=body, headers=portal.http)
            self.assertEqual(reply.json(), {"data": b64encode(JPEG).decode()})
            self.assertIn("no-store", reply.headers["cache-control"])
            with store.database(self.path, write=True) as db:
                remove(db, self.group, self.actor)
            self.assertEqual(portal.client.post(url, json=body, headers=portal.http).status_code, 403)
            portal.request(ws, 3, "channel-read", 403, member="group:" + str(self.group))
        self.assertEqual(self.reads, [[self.root]] * 2)
