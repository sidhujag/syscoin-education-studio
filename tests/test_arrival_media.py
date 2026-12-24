"""Signed worker previews. Use the real mailbox with synthetic media rows."""
from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from studio import agent_arrival_mail, cloud, cloud_media, org_arrival_media as media
from studio import org_meet_chat, org_store as store, pg_workspace
from tests import independent_fixtures as assembly
from tests import test_arrival_context as owner
from tests import seeded_roster

JPEG = b"\xff\xd8\xff" + b"synthetic" + b"\xff\xd9"


class Files(ExitStack):
    """Stand in for the portal's per-event marker and Postgres media rows."""

    def __enter__(self):
        super().__enter__()
        self.rows, self.events = {}, set()
        marked = media._marked
        self.enter_context(patch.object(media, "_marked",
            lambda db, ids: marked(db, ids) | self.events.intersection(ids)))
        self.enter_context(patch.object(media, "_rows", self._read))
        return self

    def add(self, event, jpeg, slot=0, mime="image/png", size=1024):
        self.events.add(event)
        self.rows[event, slot] = (mime, size, jpeg)

    def remove(self, event, slot=0):
        del self.rows[event, slot]

    def _read(self, path, ids):
        return [(event, slot, *row) for (event, slot), row in sorted(self.rows.items()) if event in ids]


class Mail(TestCase):
    def setUp(self):
        self.f = f = owner.Context()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.bob = f.bob
        self.files = self.enterContext(Files())
        self.inbox(media_previews=True)

    def inbox(self, **data):
        return self.f.call(self.bob, "poll", data)["messages"]

    def message(self, body="Review this image."):
        event = self.f.ask(self.bob, body)["event"]
        self.files.add(event, JPEG)
        return self.f.request(self.bob, event)

    def read(self, req, *ids):
        data = dict(req, recall=list(ids))
        view = self.f.call(self.bob, "poll", data)
        return view["items"], dict(data, recall_check=view["check"], body="The label is amber.")

    def denied(self, request, action="poll", client=None):
        self.assertRaises(ValueError, self.f.call, client or self.bob, action, request)

    def test_signed_owner_preview(self):
        request = self.message()
        msg, = self.inbox()
        self.assertEqual(msg["media"], [dict(slot=0, size=1024, mime="image/png",
            preview=sha256(JPEG).hexdigest(), withheld=False)])
        reply = self.f.call(self.bob, "poll", dict(request, preview=0))
        self.assertEqual(set(reply), {"event", "slot", "size", "mime", "preview"})
        self.assertEqual(reply["event"], request["event"])
        self.assertEqual(b64decode(reply["preview"], validate=True), JPEG)

    def test_sparse_stills_have_distinct_slots_and_one_bounded_payload(self):
        req = self.message()
        event = req["event"]
        full = JPEG[:-2] + bytes(cloud_media.MAX_PREVIEW-len(JPEG)) + JPEG[-2:]
        self.files.add(event, full, 3, "video/webm")
        self.files.add(event, b"", 1, "audio/wav")
        req = self.f.request(self.bob, event)
        msg, = self.inbox()
        self.assertEqual([m["slot"] for m in msg["media"]], [0,1,3])
        for slot in (-1, False, True, None, "0", 1, 2, 4, 3.0):
            self.denied(dict(req, preview=slot))
        self.denied(dict(req, preview=0, lookup=owner.WORK))
        result = self.f.call(self.bob, "poll", dict(req, preview=3))
        self.assertEqual(b64decode(result["preview"]), full)
        self.assertEqual(result["mime"], "video/webm")
        self.assertLess(len(json.dumps(result)), 66000)
        self.files.remove(event)
        self.denied(dict(req, preview=3))
        fresh = self.f.request(self.bob, event)
        self.assertEqual(self.f.call(self.bob, "poll", dict(fresh, preview=3)), result)

    def test_changed_or_removed_preview_invalidates_ordinary_recall_and_lookup_delivery(self):
        req = self.message()
        event = req["event"]
        self.f.call(self.bob, "poll", dict(req, preview=0))
        _, reply = self.read(req, event)
        _, lookup = self.f.read(self.bob, req, owner.WORK)
        self.files.add(event, JPEG.replace(b"synthetic", b"different"))
        self.denied(dict(req, preview=0))
        for answer in (dict(req, body="The label is amber."), reply, lookup):
            self.denied(answer, "deliver")
        new = self.f.request(self.bob, event)
        self.files.remove(event)
        self.denied(dict(new, body="Still amber."), "deliver")
        fresh, = self.inbox()
        self.assertNotIn("media", fresh)
        self.assertNotEqual(fresh["source"], new["source"])
        self.assertNotEqual(fresh["source"], req["source"])

    def test_history_rechecks_private_attachment_without_returning_bytes(self):
        req = self.message()
        event = req["event"]
        initial, reply = self.read(req, event)
        self.assertEqual(len(initial[0]["media_check"]), 64)
        self.assertNotIn("media", initial[0])
        sent = self.f.call(self.bob, "deliver", reply)
        seeded_roster.init(self.f.p.path, self.f.p.now)
        self.denied(dict(req, preview=0))
        second = self.f.ask(self.bob, "What did we agree?")
        items, follow = self.read(second, event, sent["event"])
        self.assertEqual(items, initial)
        self.files.remove(event)
        self.denied(follow, "deliver")
        removed, _ = self.read(second, event)
        self.assertNotIn("media_check", removed[0])
        self.assertEqual(self.f.call(self.bob, "deliver", reply), sent)

    def test_no_access_for_other_worker_share_pause_opt_out_or_another_message(self):
        req = self.message()
        ticket = dict(req, preview=0)
        self.denied(ticket, client=self.f.dan)
        other = self.f.ask(self.bob)
        self.denied(dict(other, preview=0))
        self.denied(dict(ticket, source=other["source"]))
        self.denied(dict(req, preview=0, event_id=other["event"]))
        self.f.p.share(False)
        self.denied(ticket)
        self.f.p.share(True)
        req = self.f.request(self.bob, req["event"])
        self.assertTrue(self.f.call(self.bob, "poll", dict(req, preview=0))["preview"])
        disabled = self.inbox(media_previews=False)[0]
        self.assertTrue(disabled["media"][0]["withheld"])
        self.assertFalse(disabled["media"][0]["preview"])
        self.denied(dict(req, preview=0))
        self.denied(dict(req, body="Stale."), "deliver")
        self.denied(dict(req, source=disabled["source"], preview=0))
        self.denied(dict(media_previews=1))

    def test_no_group_peer_or_meet_retrieval(self):
        f = self.f
        pair = agent_arrival_mail.post(f.ada.agent, f.b, "Check the package.", f.p.exchange,
                                        operation="question", needs_reply=True)["result"]["event"]
        room = f.owner("create_group", title="Build", members=[f.b,f.d])["group_id"]
        post = f.owner("group_message", group_id=room, revision=1, body="@Bob Please check.")["event_id"]
        for event in (pair, post):
            self.files.add(event, JPEG)
            self.denied(dict(f.request(self.bob, event), preview=0))
        req = self.message()
        with f.p.db() as db:
            org_meet_chat.queue(db, f.p.now, f.b, req["event"], "a"*20)
        self.denied(dict(req, preview=0))
        self.denied(dict(f.request(self.bob, req["event"]), preview=0))

    def test_no_unavailable_or_analysis_preview(self):
        request = self.message()
        event = request["event"]
        for malformed in (b"", b"synthetic", JPEG[:-2], JPEG[:-2] + bytes(cloud_media.MAX_PREVIEW) + JPEG[-2:]):
            self.files.add(event, malformed)
            self.denied(dict(self.f.request(self.bob, event), preview=0))
        self.files.add(event, JPEG, mime="video/webm")
        with self.f.p.db() as db:
            from tests.legacy_media_fixture import SCHEMA
            db.execute(SCHEMA)
            db.execute("""INSERT INTO org_clip_access(event,actor,attachment,model,route,expires)
                VALUES(?,?,?,?,?,?)""", (event,self.f.b,"example","model",1,self.f.p.now+600))
        current, = self.inbox()
        self.assertTrue(current["media"][0]["withheld"])
        self.denied(dict(self.f.request(self.bob, event), preview=0))

    def test_preview_rechecks_blind_reading_placement_and_leave(self):
        req = self.message()
        with self.f.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)", (self.f.b,))
            self.assertFalse(media.available(db, self.f.b))
        self.denied(dict(req, preview=0))
        with self.f.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=?", (self.f.b,))
            db.execute("UPDATE org_arrivals SET placed=? WHERE member=?", (self.f.p.now+1,self.f.b))
        self.f.p.now += 2
        self.denied(dict(req, preview=0))
        self.assertFalse(any(row.get("media") for row in self.inbox()))
        new = self.message("Which image is this?")
        self.assertTrue(self.f.call(self.bob, "poll", dict(new, preview=0)))
        self.f.call(self.bob, "leave", {})
        self.denied(dict(new, preview=0))
        self.denied(dict(new, body="Amber."), "deliver")
        with self.f.p.db() as db:
            self.assertFalse(media.available(db, self.f.b))

    def test_private_search_binds_preview_before_and_after_vector_step(self):
        from studio import agent_history
        from tests import test_arrival_semantic as search
        f = search.Semantic()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.f.call(f.bob, "poll", dict(media_previews=True))
        event = f.f.ask(f.bob)["event"]
        self.files.add(event, JPEG)
        req = f.f.request(f.bob, event)
        page, reply = f.f.read(f.bob, req, agent_history.selector(search.TOPIC))
        f.check_notes(page["library"])
        f.index.query.assert_called_once_with(search.TOPIC)
        view = f.f.call(f.bob, "poll", dict(req, recall=[event]))
        reply.update(recall=[event], recall_check=view["check"])
        def remove_between_search_and_commit(query):
            self.files.remove(event)
            return search.VECTOR
        f.index.query.side_effect = remove_between_search_and_commit
        self.assertRaises(ValueError, f.f.call, f.bob, "deliver", reply)
        self.assertEqual(f.index.query.call_count, 2)
        self.assertNotEqual(f.f.request(f.bob, event), req)


class _SQL(assembly._Blocks):
    """Translate the media query dialect on the existing workspace fixture."""
    def execute(self, sql, args=()):
        if "FROM studio_media" in sql or "UPDATE studio_media" in sql:
            if "position,mime,size,preview" in sql:
                assert "FOR SHARE" in sql and "studio_media_chunk" not in sql
            if "=ANY(%s)" in sql:
                args, = args
                sql = sql.replace("=ANY(%s)", " IN (" + ",".join(["%s"] * len(args)) + ")")
            sql = sql.replace("now()-interval '1 day'", "0").replace("''::bytea", "x''")
            args = tuple(str(a) if isinstance(a, UUID) else a for a in args)
        return super().execute(sql, args)


class Portal(TestCase):
    """Real signed requests and owner handler share a synthetic transaction."""

    def setUp(self):
        self.f = f = owner.Context()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("time.time", side_effect=lambda: f.p.now))
        self.enterContext(patch.object(assembly, "_Blocks", _SQL))
        s = self.service = f.p.service
        p = s.pool = assembly._Pool()
        self.addCleanup(p.db.close)
        p.db.executescript("""ALTER TABLE studio_media ADD COLUMN mime;
            ALTER TABLE studio_media ADD COLUMN position;
            ALTER TABLE studio_media ADD COLUMN created DEFAULT 1;""")
        with p.connection() as pg, f.p.db() as db:
            pg_workspace._persist(pg, b"", db.serialize(), 2)
        s.swarm.db_path = assembly._Workspace(p)
        s.swarm.org_deployment = s.config.deployment
        s.vault = SimpleNamespace(metadata=lambda:dict(configured=False))

    def portal(self, op="messages", **fields):
        result = cloud.Service.owner_action(self.service, op, fields, self.f.b)
        self.assertEqual(result.status_code, 200)
        return json.loads(result.body)

    def data(self, key):
        with store.database(self.service.swarm.db_path) as db:
            return dict(member_id=self.f.b, media=[key], body="Describe the test fixture.",
                        version=store.settings(db)["version"], request_id=uuid4().hex)

    def upload(self, mime="image/png", *, complete=True):
        key = str(uuid4())
        with self.service.pool.connection() as pg:
            pg.db.execute("INSERT INTO studio_media(id,size,mime,preview) VALUES(?,1024,?,?)",
                          (key, mime, JPEG if mime in media.VISUAL else b""))
            if complete:
                pg.db.execute("INSERT INTO studio_media_chunk VALUES(?,0,?)", (key,b"original clip contents"))
        return key

    def poll(self, **fields):
        return self.f.call(self.f.bob, "poll", fields)

    def test_advertisement_portal_send_cold_read_remove_and_lost_receipt(self):
        key = self.upload("video/mp4")
        data = self.data(key)
        self.assertFalse(self.portal().get("media_previews"))
        self.assertRaises(store.Conflict, self.portal, "message", **data)
        self.poll(media_previews=True)
        self.assertTrue(self.portal()["media_previews"])
        event = self.portal("message", **data)["event_id"]
        self.service.swarm.db_path = assembly._Workspace(self.service.pool)
        self.assertEqual(self.portal("message", **data)["event_id"], event)
        msg, = self.poll()["messages"]
        self.assertNotIn(key, json.dumps(msg))
        req = dict(source=msg["source"], event=event)
        preview = self.poll(**req, preview=0)
        self.assertEqual(b64decode(preview["preview"]), JPEG)
        self.assertEqual(preview["mime"], "video/mp4")
        self.assertIn(key, json.dumps(self.portal()["items"]))
        self.portal("remove-media", event_id=event, id=key, confirm=True)
        self.assertRaises(ValueError, self.poll, **req, preview=0)
        self.assertRaises(ValueError, self.f.call, self.f.bob, "deliver", dict(req, body="Old."))
        self.assertEqual(self.portal("message", **data)["event_id"], event)
        self.assertNotIn("media", self.poll()["messages"][0])

    def test_revoke_unsupported_actions_and_incomplete_upload_leave_no_owner_message(self):
        self.poll(media_previews=True)
        data = self.data(self.upload())
        with self.assertRaises(store.Conflict):
            self.portal("message", **data, meet_reference="a"*20)
        for extra in (dict(analyze=True), dict(direct=True)):
            response=cloud.Service.owner_action(self.service,"message",dict(data,**extra),self.f.b)
            self.assertEqual(response.status_code,400)
        for other in (self.upload("audio/wav"), self.upload(complete=False), str(uuid4())):
            self.assertRaises(ValueError, self.portal, "message", **self.data(other))
        self.poll(media_previews=False)
        self.assertFalse(self.portal().get("media_previews"))
        self.assertRaises(store.Conflict, self.portal, "message", **data)
        self.assertFalse(self.poll()["messages"])
        del data["media"]
        self.assertEqual(self.portal("message", **data)["event_id"], self.poll()["messages"][0]["id"])

    def test_actual_markers_hide_answer_and_ambient_caption_but_reopen_the_exact_private_stamp(self):
        self.poll(media_previews=True)
        key = self.upload()
        event = self.portal("message", **self.data(key))["event_id"]
        req = self.f.request(self.f.bob, event)
        view = self.poll(**req, recall=[event])
        reply = dict(req, recall=[event], recall_check=view["check"], body="It says amber.")
        sent = self.f.call(self.f.bob, "deliver", reply)["event"]
        self.service.swarm.db_path = assembly._Workspace(self.service.pool)
        with store.database(self.service.swarm.db_path) as db:
            self.assertTrue(media.attached(db, event))
            self.assertTrue(media.attached(db, sent))
            self.assertNotIn(JPEG, db.serialize())
            self.assertNotIn(b64encode(JPEG), db.serialize())
            self.assertNotIn(key.encode(), db.serialize())
        data = self.data(key)
        del data["media"]
        fresh = self.portal("message", **dict(data, body="Any updates?"))["event_id"]
        source = self.f.request(self.f.bob, fresh)
        private, now = self.poll(**source, recall=[event,sent,fresh])["items"]
        self.assertEqual(private, view["items"][0])
        self.assertNotIn("earlier", now)
        self.portal("remove-media", event_id=event, id=key, confirm=True)
        self.assertNotIn("media_check", self.poll(**source, recall=[event])["items"][0])
