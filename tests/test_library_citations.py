"""Only composer-attached citations are rechecked on an owner send."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient

from studio import cloud, cloud_identity, cloud_updates, guide_sources, org_chat
from studio import org_library_view as library, org_meet_chat
from studio import org_steering, org_store as store, organization
from tests import test_org_agent_library as signed
from tests.native_pg_fixture import reopen_workspace
from tests.test_peer_records import evidence, need, recipe



def cited(*rows):
    return dict(citations=[dict(key=r["key"], status=r["status"]) for r in rows],
                body="Please review.\n" + "\n".join(r["citation"] for r in rows))


class Composer(TestCase):
    def setUp(self):
        self.f = f = signed.Library()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("time.time", side_effect=lambda:f.p.now))
        self.origin = "https://studio.example.invalid"
        self.token = "a"*43
        self.cookie = cloud.SESSION+"="+self.token
        self.user = cloud_identity.Principal("owner@example.invalid","owner",f.p.now+900,0)
        self.service = cloud.Service.__new__(cloud.Service)
        self.service.pool = f.p.path.pool
        self.service.config = SimpleNamespace(origin=self.origin,alias="",model="",workers=2,
                                              deployment="fixture")
        self.service.swarm = f.p.service.swarm
        self.service.identity = Mock()
        self.service.identity.validate.side_effect = lambda token:self.user if token == self.token else None
        self.enterContext(patch.object(cloud_updates,"listen",self.listen))
        self.client = self.enterContext(TestClient(cloud.routes(self.service),base_url=self.origin))
        self.http = {"Origin":self.origin,"Cookie":self.cookie,"X-Studio-Request":"1"}
        with f.p.db() as db:
            self.dm = dict(version=store.settings(db)["version"],request_id="citation",member_id=f.actor)

    @asynccontextmanager
    async def listen(self, service, member):
        self.assertIs(service,self.service)
        self.assertIsNone(member)
        yield asyncio.Queue(maxsize=64)

    @contextmanager
    def ready(self):
        with self.client.websocket_connect(self.origin.replace("https:","wss:")+"/api/studio?op=stream",
                            headers={"origin":self.origin,"cookie":self.cookie}) as ws:
            self.assertEqual(ws.receive_json(),{"type":"ready"})
            yield ws

    def request(self, ws, number, op, status=200, **fields):
        ws.send_json(dict(type="request",id=number,op=op,**fields))
        reply = ws.receive_json()
        self.assertEqual((reply["type"],reply["id"],reply["status"]),("reply",number,status),reply)
        return reply["data"]

    def post(self, op, payload, status=200):
        result = self.client.post("/api/studio?op="+op, headers=self.http, json=payload)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def detail(self, key):
        reply = self.client.get("/api/studio", params=dict(op="knowledge",item=key), headers=self.http)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()["item"]

    def starter(self):
        reply = self.client.get("/api/studio?op=knowledge&search=Managed+agent+sessions",headers=self.http)
        return self.detail(reply.json()["items"][0]["key"])

    def peer(self, title="Compiler checks"):
        f = self.f
        self.ref = f.t.post(f.t.ada, dict(recipe(f.t.key), title=title))
        return self.detail(f"method:{self.ref}")

    def changed(self, result):
        self.assertEqual(result, dict(code="citation_changed",error=organization.CitationChanged.message))

    def test_disputed_after_draft_blocked_but_committed_retry_returns_original_after_reopen(self):
        entry = self.peer()
        payload = dict(self.dm, **cited(entry))
        with self.ready() as ws:
            sent = self.request(ws, 1, "message", body=payload)
            self.f.t.post(self.f.t.cam, evidence(self.ref,"fail","broken"))
            self.f.p.path=reopen_workspace(self,self.f.p.path)
            self.f.p.service.swarm.db_path=self.f.p.path
            self.service.pool=self.f.p.path.pool
            with patch.object(library,"check_citations",side_effect=AssertionError("Already committed")):
                self.assertEqual(self.post("message",payload),sent)
            fresh = dict(payload, request_id="fresh")
            self.changed(self.request(ws,2,"message",409,body=fresh))
            with self.f.p.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id='fresh'").fetchone())
                self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s", (payload["body"],)).fetchone()[0],1)
        updated = self.detail(entry["key"])
        self.assertEqual(updated["status"], "contested")
        self.assertNotEqual(self.post("message",dict(fresh,**cited(updated)))["event_id"],sent["event_id"])
        self.post("message",dict(payload, **cited(updated)),409)

    def test_mixed_citations_update_and_pasted_text_remain_distinct(self):
        guide = self.starter()
        self.assertEqual(guide["citation"], f"{guide['key']} · {guide['title']} · {guide['version']}")
        entry = self.peer()
        payload = dict(self.dm, **cited(guide,entry))
        saved = self.post("message", payload)
        self.f.t.ada.withdraw(self.ref, grant=self.f.t.ada.sync()["grant"], operation="remove")
        self.assertEqual(self.post("message", payload), saved)
        self.changed(self.post("message",dict(payload,request_id="stale"),409))
        with patch.object(library,"check_citations",side_effect=AssertionError("No automatic lookup")):
            self.post("message",dict(self.dm,request_id="paste",body=payload["body"]))

    def test_exact_label_and_revision_required_on_separate_line(self):
        entry = self.peer()
        payload = dict(self.dm, **cited(entry))
        line = entry["citation"]
        self.assertEqual(line, f"{entry['key']} · Compiler checks · Revision 1")
        for wrong in (entry["key"], line+"0", "Prefix "+line, line.replace("checks","changes"),
                      line.replace("Revision 1", "Revision 2")):
            self.changed(self.post("message",dict(payload,body=wrong),409))
        payload["body"] = "Before\r\n  " + line + "  \r\nAfter"
        sent = self.post("message",payload)
        with self.f.p.db() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s", (sent["event_id"],)).fetchone()[0],
                             payload["body"])

    def test_invalid_shape_never_admits_extra_fields_or_other_actions(self):
        entry = self.starter()
        receipt, = cited(entry)["citations"]
        for wrong in (None,[],receipt,[None],[dict(receipt, body="hidden")],[dict(key=receipt["key"])],
                      [dict(receipt,status=[])],[receipt,receipt],[dict(receipt,key="peer:1")],
                      [dict(receipt,key=f"method:{i}") for i in range(1,10)]):
            with self.subTest(wrong=wrong):
                self.post("message",dict(self.dm,citations=wrong,body=entry["citation"]),400)
        self.post("control",dict(version=1,request_id="bad",action="stop",citations=[receipt]),404)
        self.user = replace(self.user,role="viewer")
        self.post("message",dict(self.dm,**cited(entry)),403)

    def test_channel_title_cannot_tag_a_member_or_choose_the_fallback_recipient(self):
        entry = self.peer(title="@Dan\nrelease notes")
        self.assertIn(" · ＠Dan release notes · ",entry["citation"])
        self.assertEqual(entry["title"],"@Dan\nrelease notes")
        f = self.f
        with f.p.db() as db:
            room = org_chat.change(db,f.p.now,dict(action="create_group",title="Review",
                                   members=[f.ada,f.f.d]))["group_id"]
        payload = dict(version=self.dm["version"],request_id="room",group_id=room,revision=1,**cited(entry))
        with self.ready() as ws:
            got = self.request(ws,1,"group-message",body=payload)
            self.assertEqual(got["responders"], [f.ada])
            explicit = dict(payload, request_id="explicit", body="@Ada\n"+entry["citation"])
            self.assertEqual(self.post("group-message",explicit)["responders"], [f.ada])
            f.t.post(f.t.bob,evidence(self.ref,"rejected","new"))
            self.changed(self.request(ws,2,"group-message",409,body=dict(payload,request_id="fresh")))
            self.assertEqual(self.post("group-message",payload),got)
            plain = dict(payload,request_id="to-dan",body="@Dan Please check.",citations=[])
            self.assertEqual(self.post("group-message",plain,400)["error"],"Invalid request.")
            del plain["citations"]
            self.assertEqual(self.post("group-message",plain)["responders"], [f.f.d])

    def test_hidden_or_team_only_never_honored_even_if_the_key_is_known(self):
        entry = self.peer()
        f = self.f
        hidden = f.t.post(f.t.ada, recipe(f.t.post(f.t.ada, need(audience="team"))))
        key = f"method:{hidden}"
        self.changed(self.post("message",dict(self.dm, body=f"{key} · Find first error · Revision 1",
                                          citations=[dict(key=key,status="untested")]),409))
        f.p.share(False)
        self.changed(self.post("message",dict(self.dm, **cited(entry)),409))

    def test_catalog_change_precedes_meet_queue_and_direct_is_unsupported(self):
        payload = dict(self.dm, **cited(self.starter()))
        with (patch.object(guide_sources, "OFFICIAL", ()),
              patch.object(org_meet_chat, "queue") as queue):
            self.changed(self.post("message",dict(payload,meet_reference="example"),409))
            queue.assert_not_called()
            with self.f.p.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id='citation'").fetchone())
        self.post("message",dict(payload,direct=True),400)
        self.post("message",payload)

    def test_removed_hosted_steer_never_enqueues_direction(self):
        payload = dict(self.dm,task_id=1,**cited(self.starter()))
        self.assertFalse(hasattr(org_steering,"queue"))
        self.post("steer",payload,404)
        with self.f.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_steers'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id='citation'").fetchone())
