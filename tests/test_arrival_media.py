"""Signed worker previews. Use the real mailbox with synthetic media rows."""
from base64 import b64decode, b64encode
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from studio import agent_arrival_mail, cloud, cloud_media, org_arrival_media as media
from studio import org_meet_chat, org_store as store, pg_org
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as owner
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import relations

JPEG = b"\xff\xd8\xff" + b"synthetic" + b"\xff\xd9"


class Files:
    """Synthetic bytes in the actual disposable native attachment table."""
    def __init__(self, workspace):
        self.workspace = workspace

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def add(self, event, jpeg, slot=0, mime="image/png", size=1024, *, mark=True):
        path=self.workspace()
        if mark:
            # Only a real owner DM carries the private source marker;
            # group uploads use their existing explicit share marker.
            with store.database(path,write=True) as db:
                row=db.execute("SELECT member_id,kind FROM org_events WHERE id=%s",(event,)).fetchone()
                if row and tuple(row)==("owner","message"):
                    media.mark(db,event)
        with path.pool.connection() as pg:
            pg_org.fence(pg,"media",event)
            pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(event_id,position) DO UPDATE SET
                mime=excluded.mime,size=excluded.size,preview=excluded.preview""",
                (uuid4(),mime,size,bytes(jpeg),event,slot))

    def remove(self,event,slot=0):
        with self.workspace().pool.connection() as pg:
            key=pg.execute("SELECT id FROM studio_media WHERE event_id=%s AND position=%s",(event,slot)).fetchone()[0]
            cloud_media.remove(pg,dict(id=str(key),event_id=event,confirm=True))

    def __setitem__(self,key,row):
        event,slot=key;mime,size,jpeg=row
        self.add(event,jpeg,slot,mime,size,mark=False)

    def __delitem__(self,key):
        self.remove(*key)


class Mail(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,owner.Context())
        self.bob = f.bob
        self.files = self.enterContext(Files(lambda:f.p.path))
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

    def test_declined_preview_transfers_only_current_attachment_metadata(self):
        from studio.agent_store import digest
        req=self.message()
        event=req["event"]
        images=[JPEG[:-2]+bytes([slot+1])*(cloud_media.MAX_PREVIEW-len(JPEG))+JPEG[-2:]
                for slot in range(cloud_media.MAX_FILES)]
        for slot,raw in enumerate(images):
            self.files.add(event,raw,slot,size=cloud_media.MAX_PREVIEW)
        measured=[]
        original=media._rows
        def rows(path,ids,**options):
            result=original(path,ids,**options)
            selected=[row for row in result if row[0]==event]
            if selected:
                measured.append(sum(len(row[4]) for row in selected))
            return result
        def transfer(expected):
            self.assertTrue(measured)
            self.assertTrue(all(size==expected for size in measured),measured)
            measured.clear()
        withheld=[dict(slot=slot,size=cloud_media.MAX_PREVIEW,mime="image/png",preview="",withheld=True)
                  for slot in range(cloud_media.MAX_FILES)]
        visible=[dict(item,preview=sha256(raw).hexdigest(),withheld=False)
                 for item,raw in zip(withheld,images)]
        with patch.object(media,"_rows",side_effect=rows):
            disabled,=self.inbox(media_previews=False)
            self.assertEqual(disabled["media"],withheld)
            req=dict(event=event,source=disabled["source"])
            self.denied(dict(req,preview=0))
            recalled,_=self.read(req,event)
            self.assertEqual(recalled[0]["media_check"],digest(withheld))
            self.assertNotIn("media",recalled[0])
            with self.subTest(consent="declined"):
                transfer(0)
            measured.clear()
            enabled,=self.inbox(media_previews=True)
            self.assertEqual(enabled["media"],visible)
            req=dict(event=event,source=enabled["source"])
            reply=self.f.call(self.bob,"poll",dict(req,preview=3))
            self.assertEqual(b64decode(reply["preview"],validate=True),images[3])
            recalled,_=self.read(req,event)
            self.assertEqual(recalled[0]["media_check"],digest(visible))
            transfer(sum(map(len,images)))
            self.files.remove(event,1)
            disabled,=self.inbox(media_previews=False)
            remaining=[item for item in withheld if item["slot"]!=1]
            self.assertEqual(disabled["media"],remaining)
            req=dict(event=event,source=disabled["source"])
            recalled,_=self.read(req,event)
            self.assertEqual(recalled[0]["media_check"],digest(remaining))
            self.assertEqual(recalled[0]["media_revision"],digest([1]))
            with self.subTest(consent="declined after removal"):
                transfer(0)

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
        self.f.p.path = self.f.p.service.swarm.db_path = reopen_workspace(self,self.f.p.path)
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
        # A current marked private media message cannot enter Meet's queue
        # at all. Its own exact private preview remains available, not shared.
        private = self.message()
        with f.p.db() as db:
            org_meet_chat.queue(db, f.p.now, f.b, private["event"], "a"*20)
            self.assertFalse(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",
                                        (private["event"],)).fetchone())
        self.assertEqual(b64decode(self.f.call(self.bob,"poll",dict(private,preview=0))["preview"]),JPEG)
        # Prove refusal for a genuinely bound Meet queue record rather than
        # a queue attempt which correctly did nothing due to private media.
        req=f.ask(self.bob,"Check this Meet follow-up.")
        with f.p.db() as db:
            org_meet_chat.queue(db, f.p.now, f.b, req["event"], "a"*20)
            self.assertTrue(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",
                                       (req["event"],)).fetchone())
        self.files.add(req["event"],JPEG)
        self.denied(dict(req, preview=0))
        self.denied(dict(f.request(self.bob, req["event"]), preview=0))

    def test_no_unavailable_or_oversized_preview(self):
        request = self.message()
        event = request["event"]
        for malformed in (b"", b"synthetic", JPEG[:-2], JPEG[:-2] + bytes(cloud_media.MAX_PREVIEW) + JPEG[-2:]):
            self.files.add(event, malformed)
            self.denied(dict(self.f.request(self.bob, event), preview=0))
        self.files.add(event, JPEG, mime="video/webm")
        current, = self.inbox()
        self.assertFalse(current["media"][0]["withheld"])
        fresh=self.f.request(self.bob,event)
        self.assertEqual(b64decode(self.f.call(self.bob,"poll",dict(fresh,preview=0))["preview"]),JPEG)

    def test_preview_rechecks_blind_reading_placement_and_leave(self):
        req = self.message()
        with self.f.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.f.b,))
            self.assertFalse(media.available(db, self.f.b))
        self.denied(dict(req, preview=0))
        with self.f.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (self.f.b,))
            db.execute("UPDATE org_arrivals SET placed=%s WHERE member=%s", (self.f.p.now+1,self.f.b))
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
        f = setup_fixture(self,search.Semantic())
        f.f.call(f.bob, "poll", dict(media_previews=True))
        event = f.f.ask(f.bob)["event"]
        files=self.enterContext(Files(lambda:f.f.p.path))
        files.add(event, JPEG)
        req = f.f.request(f.bob, event)
        page, reply = f.f.read(f.bob, req, agent_history.selector(search.TOPIC))
        f.check_notes(page["library"])
        f.index.query.assert_called_once_with(search.TOPIC)
        view = f.f.call(f.bob, "poll", dict(req, recall=[event]))
        reply.update(recall=[event], recall_check=view["check"])
        def remove_between_search_and_commit(query):
            files.remove(event)
            return search.VECTOR
        f.index.query.side_effect = remove_between_search_and_commit
        self.assertRaises(ValueError, f.f.call, f.bob, "deliver", reply)
        self.assertEqual(f.index.query.call_count, 2)
        self.assertNotEqual(f.f.request(f.bob, event), req)


class Portal(TestCase):
    """Real signed requests and owner handler share a native transaction."""

    def setUp(self):
        self.f = f = setup_fixture(self,owner.Context())
        self.enterContext(patch("time.time", side_effect=lambda: f.p.now))
        s = self.service = f.p.service
        s.pool = f.p.path.pool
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
            pg.execute("INSERT INTO studio_media(id,size,mime,preview) VALUES(%s,1024,%s,%s)",
                          (UUID(key), mime, JPEG if mime in media.VISUAL else b""))
            if complete:
                pg.execute("INSERT INTO studio_media_chunk VALUES(%s,0,%s)", (UUID(key),b"original clip contents"))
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
        self.f.p.path = self.service.swarm.db_path = reopen_workspace(self,self.f.p.path)
        self.service.pool=self.f.p.path.pool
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
        self.f.p.path = self.service.swarm.db_path = reopen_workspace(self,self.f.p.path)
        self.service.pool=self.f.p.path.pool
        with store.database(self.service.swarm.db_path) as db:
            self.assertTrue(media.attached(db, event))
            self.assertTrue(media.attached(db, sent))
            # Actual normalized organization records only, not the isolated
            # studio_media bytes which have their separate exact grant.
            from psycopg import sql
            rows="\n".join(row[0] for name in relations(db,"r") if name.startswith("org_")
                for row in db.execute(sql.SQL("SELECT row_to_json(t)::text FROM {} t").format(sql.Identifier(name))))
            self.assertNotIn(JPEG.hex(),rows)
            self.assertNotIn(b64encode(JPEG).decode(),rows)
            self.assertNotIn(key,rows)
        data = self.data(key)
        del data["media"]
        fresh = self.portal("message", **dict(data, body="Any updates?"))["event_id"]
        source = self.f.request(self.f.bob, fresh)
        private, now = self.poll(**source, recall=[event,sent,fresh])["items"]
        self.assertEqual(private, view["items"][0])
        self.assertNotIn("earlier", now)
        self.portal("remove-media", event_id=event, id=key, confirm=True)
        self.assertNotIn("media_check", self.poll(**source, recall=[event])["items"][0])


class ReservationScale(TestCase):
    def test_removed_history_does_not_expand_current_reservations(self):
        from tests.native_pg_fixture import native_workspace
        from tests.native_pg_metrics import plan_blocks
        query="""SELECT coalesce(sum(size+octet_length(preview)),0) FROM studio_media
                WHERE size>0 AND (event_id IS NOT NULL OR created>=now()-interval '1 day')"""
        w=self.enterContext(native_workspace())
        def blocks(pg):
            report=pg.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+query).fetchone()[0][0]
            return plan_blocks(report['Plan'])
        def work(pg):
            return max(blocks(pg) for _ in range(3))
        def catalog(pg):
            return pg.execute("""SELECT c.oid,pg_get_expr(i.indpred,i.indrelid) FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_index i ON i.indexrelid=c.oid JOIN pg_catalog.pg_class t ON t.oid=i.indrelid
                WHERE c.relnamespace=to_regnamespace(quote_ident(current_schema()))
                AND c.relname='studio_media_live_reservations' AND c.relkind='i'
                AND t.relnamespace=c.relnamespace AND t.relname='studio_media'""").fetchone()
        with w.pool.connection() as pg:
            for event,age in [(100,'2 days'),(None,'0 days'),(None,'2 days')]:
                pg.execute("INSERT INTO studio_media(id,mime,size,preview,event_id,position,created) VALUES(%s,'image/png',1024,%s,%s,0,now()-%s::interval)",(uuid4(),JPEG,event,age))
            expected=2*(1024+len(JPEG))
            self.assertEqual(cloud_media.usage(pg)['bytes'],expected)
            pg.execute('ANALYZE studio_media'); baseline=work(pg)
            for lo,hi in [(1,1000),(1001,12000)]:
                pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                    SELECT md5('tombstone:'||i)::uuid,'image/png',0,''::bytea,1000000+i,0
                    FROM generate_series(%s::bigint,%s::bigint) i""",(lo,hi))
                pg.execute('ANALYZE studio_media'); indexed=work(pg)
                self.assertEqual(cloud_media.usage(pg)['bytes'],expected)
                self.assertLessEqual(indexed,baseline+20)
            self.assertIsNotNone(catalog(pg))
            with pg.transaction(force_rollback=True):
                pg.execute('DROP INDEX studio_media_live_reservations')
                pg.execute('ANALYZE studio_media'); unindexed=work(pg)
                self.assertGreater(unindexed,indexed*10)
                self.assertEqual(cloud_media.usage(pg)['bytes'],expected)
        reopened=reopen_workspace(self,w)
        self.assertEqual(reopened.record_namespace,w.record_namespace)
        with reopened.pool.connection() as pg:
            oid,predicate=catalog(pg)
            self.assertEqual(predicate.replace(" ",""),"(size>0)")
            self.assertEqual(cloud_media.usage(pg)['bytes'],expected)
            self.assertEqual(pg.execute('SELECT count(*) FROM studio_media WHERE size=0').fetchone()[0],12000)
            self.assertLessEqual(work(pg),baseline+20)
        again=reopen_workspace(self,reopened)
        self.assertEqual(again.record_namespace,w.record_namespace)
        with again.pool.connection() as pg:
            self.assertEqual(catalog(pg)[0],oid)
            payload=b'\x89PNG\r\n\x1a\n'+b'fixture';key=str(uuid4())
            data=dict(id=key,part=0,mime='image/png',size=len(payload),data=b64encode(payload).decode(),preview=b64encode(JPEG).decode())
            for _ in range(2):
                self.assertEqual(cloud_media.transfer(None,pg,data,upload=True),{'ok':True})
                self.assertEqual(cloud_media.usage(pg)['bytes'],expected+len(payload)+len(JPEG))
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_media WHERE event_id IS NULL AND created<now()-interval '1 day'").fetchone()[0],0)
            cloud_media.bind(pg,[key],200)
            cloud_media.remove(pg,dict(id=key,event_id=200,confirm=True))
            self.assertEqual(cloud_media.usage(pg)['bytes'],expected)
            self.assertEqual(pg.execute('SELECT size,event_id,position FROM studio_media WHERE id=%s',(key,)).fetchone(),(0,200,0))
