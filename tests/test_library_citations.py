"""Only composer-attached citations are rechecked on an owner send."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_direct, guide_sources, org_chat, org_library_view as library, org_meet_chat
from studio import org_steering, org_store as store, organization
from tests import test_cloud_portal_stream as portal, test_org_agent_library as signed
from tests import test_session_budgets as sessions
from tests.test_peer_records import evidence, need, recipe


def cited(*rows):
    return dict(citations=[dict(key=r["key"], status=r["status"]) for r in rows],
                body="Please review.\n" + "\n".join(r["citation"] for r in rows))


class Composer(TestCase):
    def setUp(self):
        self.s = s = portal.Stream()
        self.addCleanup(s.doCleanups)
        s.setUp()
        self.client = s.client
        self.dm = dict(version=1, request_id="citation", member_id="coordinator")

    def post(self, op, payload, status=200):
        result = self.client.post("/api/studio?op="+op, headers=self.s.http, json=payload)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def detail(self, key):
        reply = self.client.get("/api/studio", params=dict(op="knowledge",item=key), headers=self.s.http)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()["item"]

    def starter(self):
        reply = self.client.get("/api/studio?op=knowledge&search=Managed+agent+sessions",headers=self.s.http)
        return self.detail(reply.json()["items"][0]["key"])

    def peer(self, title="Compiler checks"):
        self.f = f = signed.Library()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.s.service.swarm.db_path = f.p.path
        self.dm.update(member_id=f.actor)
        with f.p.db() as db:
            self.dm["version"] = store.settings(db)["version"]
        self.ref = f.t.post(f.t.ada, dict(recipe(f.t.key), title=title))
        return self.detail(f"method:{self.ref}")

    def changed(self, result):
        self.assertEqual(result, dict(code="citation_changed",error=organization.CitationChanged.message))

    def test_disputed_after_draft_blocked_but_committed_retry_returns_original_after_reopen(self):
        entry = self.peer()
        payload = dict(self.dm, **cited(entry))
        with self.s.ready() as ws:
            sent = self.s.request(ws, 1, "message", body=payload)
            self.f.t.post(self.f.t.cam, evidence(self.ref,"fail","broken"))
            store.init(self.f.p.path, self.f.p.now)
            with patch.object(library,"check_citations",side_effect=AssertionError("Already committed")):
                self.assertEqual(self.post("message",payload),sent)
            fresh = dict(payload, request_id="fresh")
            self.changed(self.s.request(ws,2,"message",409,body=fresh))
            with self.f.p.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id='fresh'").fetchone())
                self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=?", (payload["body"],)).fetchone()[0],1)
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
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?", (sent["event_id"],)).fetchone()[0],
                             payload["body"])

    def test_invalid_shape_never_admits_extra_fields_or_other_actions(self):
        entry = self.starter()
        receipt, = cited(entry)["citations"]
        for wrong in (None,[],receipt,[None],[dict(receipt, body="hidden")],[dict(key=receipt["key"])],
                      [dict(receipt,status=[])],[receipt,receipt],[dict(receipt,key="peer:1")],
                      [dict(receipt,key=f"method:{i}") for i in range(1,10)]):
            with self.subTest(wrong=wrong):
                self.post("message",dict(self.dm,citations=wrong,body=entry["citation"]),400)
        self.post("control",dict(version=1,request_id="bad",action="stop",citations=[receipt]),400)
        self.s.user = replace(self.s.user,role="viewer")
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
        with self.s.ready() as ws:
            got = self.s.request(ws,1,"group-message",body=payload)
            self.assertEqual(got["responders"], [f.ada])
            explicit = dict(payload, request_id="explicit", body="@Ada\n"+entry["citation"])
            self.assertEqual(self.post("group-message",explicit)["responders"], [f.ada])
            f.t.post(f.t.bob,evidence(self.ref,"rejected","new"))
            self.changed(self.s.request(ws,2,"group-message",409,body=dict(payload,request_id="fresh")))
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

    def test_catalog_change_precedes_direct_registration_and_meet_queue(self):
        payload = dict(self.dm, **cited(self.starter()))
        with (patch.object(guide_sources, "OFFICIAL", ()),
              patch.object(cloud_direct, "register") as direct,
              patch.object(org_meet_chat, "queue") as queue):
            self.changed(self.post("message",dict(payload,direct=True),409))
            self.changed(self.post("message",dict(payload,meet_reference="example"),409))
            direct.assert_not_called()
            queue.assert_not_called()
        self.post("message",dict(payload,direct=True))

    def test_supported_steer_rechecks_before_enqueuing_then_deduplicates(self):
        team = sessions.TeamLimits()
        self.addCleanup(team.doCleanups)
        team.setUp()
        team.configure()
        job = team.stage()
        team.tick()
        self.s.service.swarm = team.f.swarm
        with patch("time.time", return_value=team.f.now):
            with team.db() as db:
                version = store.settings(db)["version"]
            payload = dict(member_id="rpc",task_id=job,request_id="active",version=version,**cited(self.starter()))
            with patch.object(guide_sources,"OFFICIAL",()), patch.object(org_steering,"queue") as queue:
                self.changed(self.post("steer",payload,409))
                queue.assert_not_called()
            sent = self.post("steer",payload)
            self.assertEqual(sent["delivery"],"queued")
            with patch.object(guide_sources,"OFFICIAL",()):
                self.assertEqual(self.post("steer",payload),sent)
                self.changed(self.post("steer",dict(payload,request_id="next"),409))
            with team.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_steers").fetchone()[0],1)
