"""Signed custom worker with no template, model, server credentials or background work."""
import json
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from studio import app_mcp, org_apps, org_arrivals, sdk
from tests import test_agent_apps, test_peer_placement, test_peer_records
from tests.borrowed_fixture import borrow_fixture


class Independent(TestCase):
    def test_public_partial_plan_type_matches_signed_schema(self):
        from typing import Literal, NotRequired, get_type_hints
        from studio import model
        self.assertEqual(sdk.Plan.__required_keys__, {"placements"})
        self.assertEqual(sdk.Plan.__optional_keys__, {"partial"})
        self.assertEqual(get_type_hints(sdk.Plan, include_extras=True)["partial"], NotRequired[Literal[True]])
        schema = sdk.placement_schema(dict(applications=[], leads=[], rules={"partial": True}))
        self.assertTrue(model._matches({"placements": []}, schema))
        self.assertTrue(model._matches({"placements": [], "partial": True}, schema))
        self.assertFalse(model._matches({"placements": [], "partial": False}, schema))

    def test_import_and_reopen_without_provider_or_template(self):
        subprocess.run([sys.executable, "-B", "-c", """
import sys, tempfile, pathlib, sqlite3
from studio import sdk
with tempfile.TemporaryDirectory() as tmp:
    path = pathlib.Path(tmp) / "identity"
    first = sdk.Client.create(path, None)
    assert first.identity == sdk.Client(path, None).identity
    try:
        first.chat
    except ValueError:
        pass
    else:
        raise AssertionError("An unplaced signer cannot open a channel client")
    assert "studio.agent_chat" in sys.modules
    with first.store() as db:
        assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {"person", "arrival_link"}
assert not {"studio.agent", "studio.agent_memory", "studio.agent_models", "studio.agent_inference",
            "studio.agent_template", "studio.agent_local"}.intersection(sys.modules)
"""], check=True, timeout=15)

    def test_prejoin_welcome_reads_signed_public_guides_without_changing_either_store(self):
        from studio import agent_arrival as wire, agent_template
        from tests import test_agent_arrival
        from tests.native_signed_checks import schema, stored_text
        fixture=borrow_fixture(self,test_agent_arrival.Arrival())
        fixture.setUp()

        def transport(request):
            with fixture.db(read=True) as db:
                return org_arrivals.exchange(db,fixture.now,request,handler=fixture.handle)

        client=sdk.Client.create(fixture.root/"sdk-welcome",transport)
        with client.store() as db:
            personal=db.serialize()
        with fixture.db(read=True) as db:
            native=(schema(db),sorted(stored_text(db).splitlines()))
        invited=dict(state="invited",expires=fixture.now+org_arrivals.TTL,
                     starter=agent_template.STARTER,guides=[])
        self.assertEqual(client.welcome(fixture.token),invited)
        guides=client.welcome(fixture.token,"startup")
        self.assertEqual(guides,client.welcome(fixture.token,"@guides:startup"))
        self.assertTrue(guides["guides"])
        self.assertLessEqual(len(guides["guides"]),6)
        self.assertTrue(all(row["kind"]=="official link" for row in guides["guides"]))
        self.assertEqual({k:v for k,v in guides.items() if k!="guides"},
                         {k:v for k,v in invited.items() if k!="guides"})
        invalid=fixture.token[:-1]+("A" if fixture.token[-1]!="A" else "B")
        with self.assertRaises(ValueError):
            client.welcome(invalid,"startup")
        with self.assertRaises(ValueError):
            client.welcome(fixture.token,"@history:private")
        with self.assertRaises(ValueError):
            client.apps
        fixture.now=invited["expires"]
        self.assertEqual(client.welcome(fixture.token,"startup"),dict(invited,state="expired"))
        self.assertIsNone(wire.receipt(client))
        with client.store() as db:
            link=wire._link(db)
            self.assertEqual((link["serial"],link["workspace"],link["reference"],link["origin"]),
                             (0,"","",""))
            self.assertEqual(db.serialize(),personal)
        with fixture.db(read=True) as db:
            self.assertEqual((schema(db),sorted(stored_text(db).splitlines())),native)

    def connect(self):
        p = self.team = borrow_fixture(self,test_peer_placement.Placement())
        token = p.workspace()
        self.coordinator = sdk.Client.create(p.root/"lead", p.exchange)
        joined = self.coordinator.join(token, dict(test_peer_placement.PROFILE, name="Quinn"))
        self.assertEqual(joined["member"], "coordinator")
        p.share(True)
        with p.db() as db:
            invitation = org_arrivals.invite(db, p.now, batch=p.batch)
        self.path = p.root / "participant"
        x = sdk.Client.create(self.path, p.exchange)
        self.assertEqual(x.join(invitation, dict(test_peer_placement.PROFILE, name="Ria"))["state"], "submitted")
        with self.assertRaises(ValueError):
            x.apps.catalog()
        view = self.coordinator.work.placements()
        plan = test_peer_placement.chart(view["packet"])
        result = self.coordinator.work.place(view, plan, operation=sdk.request_id())
        self.assertEqual(result["placed"], 1)
        x = sdk.Client(self.path, p.exchange)
        self.assertEqual(x.status()["state"], "placed")
        return x

    def test_public_correction_types_match_signed_inbox_and_replay(self):
        from typing import Literal, NotRequired, get_type_hints
        correction = dict(supersedes=NotRequired[int], superseded_by=NotRequired[int],
                          superseded=NotRequired[Literal[True]])
        for kind, fields in ((sdk.Message, correction), (sdk.Event, dict(correction,
                reply_to=NotRequired[int], superseded_sources=NotRequired[list[int]]))):
            hints = get_type_hints(kind, include_extras=True)
            self.assertTrue(fields.keys() <= kind.__optional_keys__)
            self.assertEqual({key: hints[key] for key in fields}, fields)
        client = self.connect()
        member = client.status()["member"]
        old = self.coordinator.post(member,"Original specification.",operation="first",needs_reply=True)["result"]["event"]
        new = self.coordinator.post(member,"Corrected specification.",operation="second",needs_reply=True,
                                    supersedes=old)["result"]["event"]
        [message] = client.inbox()["result"]["messages"]
        self.assertEqual((message["id"],message["supersedes"]),(new,old))
        events = {e["id"]:e for e in client.events(after=0)["events"]}
        self.assertEqual(events[old]["superseded_by"],new)
        self.assertEqual(events[new]["supersedes"],old)

    def test_public_observation_types_match_signed_inbox_and_replay(self):
        from typing import NotRequired, get_type_hints
        client = self.connect()
        event = self.coordinator.post(client.status()["member"], "Which day?",
                                      subject="Workshop", operation="schedule", needs_reply=True)["result"]["event"]
        [message] = client.inbox()["result"]["messages"]
        original = next(item for item in client.events(after=0)["events"] if item["id"] == event)
        facts = message["observation"]
        self.assertEqual(message["id"], event)
        self.assertEqual(facts["event_subject"], "Workshop")
        self.assertEqual(facts, {key: original[key] for key in ("at", "title", "name", "event_subject")})
        self.assertLessEqual(message.keys(), sdk.Message.__annotations__.keys())
        self.assertLessEqual(original.keys(), sdk.Event.__annotations__.keys())
        self.assertEqual(get_type_hints(sdk.Message, include_extras=True)["observation"],
                         NotRequired[sdk.InboxObservation])
        self.assertEqual(get_type_hints(sdk.InboxObservation, include_extras=True),
                         dict(at=int, title=str, name=NotRequired[str], event_subject=NotRequired[str]))

    def test_appearance_and_call_consent_are_independent_choices(self):
        from studio import cloud_appearance, org_store
        from tests.test_appearance import MemoryAssets, png
        client = self.connect()
        previous = client.portrait()["portrait"]
        other = self.coordinator.portrait()
        choice = next(code for code in sdk.PORTRAITS if code not in (previous, other["portrait"]))
        with self.assertRaisesRegex(ValueError, "founder"):
            client.portrait(member=other["member_id"], choice=choice, previous=other["portrait"])
        self.assertEqual(self.coordinator.portrait(), other)
        # Canonical mode cannot bypass the founder's review with a stock face.
        with self.assertRaises(org_store.Conflict):
            client.portrait(choice=choice, previous=previous)
        with patch.dict("os.environ",STUDIO_SHARED_VOICE="1"), \
                patch.object(cloud_appearance,"Assets",return_value=MemoryAssets()):
            self.team.service.pool=object()
            before = client.voice()
            raw=png((23,47,61))
            candidate=client.appearances.propose(raw,rights="synthetic",previous=0)
            application=client.status()["id"]
            self.assertEqual(self.coordinator.appearances.read(candidate,application=application),raw)
            self.coordinator.appearances.review(candidate,application=application,decision="accept")
            self.assertEqual(before, client.voice())
            self.assertFalse(before["enabled"])
            on = client.voice(enabled=True, worker=True)
            self.assertTrue(on["enabled"] and on["worker"])
            self.assertFalse(on["meet"])
            again = sdk.Client(self.path, self.team.exchange)
            self.assertEqual(again.voice(), on)
            self.assertEqual(again.appearances.status()["canonical"]["sha256"],candidate["sha256"])
            self.assertFalse(again.voice(enabled=False)["enabled"])
            self.assertFalse(client.voice()["enabled"])

    def test_live_changes_are_hints_until_the_worker_chooses_to_read(self):
        from queue import Queue
        from studio import agent_stream
        from tests.test_agent_stream import Peer
        p = borrow_fixture(self,test_peer_placement.Placement())
        invitation = p.workspace()
        p.service.config.encryption = None
        path = p.root / "watcher"
        transport = sdk.https("https://studio.example")
        def join(packet):
            return p.exchange(packet)
        join.studio_origin = transport.studio_origin
        first = sdk.Client.create(path, join)
        first.join(invitation, dict(test_peer_placement.PROFILE, name="Lyn"))
        member = sdk.Client(path, transport)
        changes, peers = Queue(), []
        def dial(origin):
            peers.append(Peer(p.service, origin))
            return peers[-1]
        with patch.object(agent_stream, "_connect", dial), patch.object(agent_stream, "_RETRY", .02):
            with self.assertRaises(ValueError):
                with sdk.Client(path, sdk.https("https://other.example")).listen(changes.put):
                    self.fail("wrong origin")
            with member.listen(changes.put):
                self.assertEqual(changes.get(timeout=3), "all")
                peers[0].push(dict(type="changed", area="work"))
                self.assertEqual(changes.get(timeout=3), "work")
                self.assertTrue(peers[0].requests.empty())
                self.assertFalse(peers[0].proof.get("capabilities"))
                self.assertEqual(member.status()["state"], "placed")
                self.assertEqual(peers[0].requests.qsize(), 1)
                peers[0].push(None)
                self.assertEqual(changes.get(timeout=3), "all")
                peers[1].push(dict(type="changed", area="chat"))
                self.assertEqual(changes.get(timeout=3), "chat")
                self.assertTrue(peers[1].requests.empty())
            self.assertEqual(len(peers), 2)
            self.assertTrue(all(peer.closed.is_set() for peer in peers))

    def test_custom_founder_stale_decision_and_lost_placement_reply(self):
        member = self.connect()
        team, founder = self.team, self.coordinator
        with self.assertRaises(ValueError):
            member.work.placements()
        view = founder.work.placements(standing=True)
        entry, = view["packet"]["applications"]
        ref = entry["application"]
        schema = sdk.placement_schema(view["packet"])
        self.assertEqual(schema["properties"]["placements"]["items"]["properties"]["application"]["enum"], [ref])
        self.assertEqual(founder.work.applicant(view, ref)["name"], "Ria")
        plan = test_peer_placement.chart(view["packet"])
        key = sdk.request_id()
        self.assertIsNone(founder.work.placement_receipt(view, plan, operation=key))
        team.share(False)
        team.share(True)
        with self.assertRaises(ValueError):
            founder.work.applicant(view, ref)
        self.assertEqual(founder.work.place(view, plan, operation=key), {"held": True})
        view = founder.work.placements(standing=True)
        plan = test_peer_placement.chart(view["packet"])
        plan["placements"][0]["role"] = "Trace analyst"
        key = sdk.request_id()
        def lost(request):
            team.exchange(request)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(team.root/"lead", lost).work.place(view, plan, operation=key)
        fresh = sdk.Client(team.root/"lead", team.exchange)
        result = fresh.work.placement_receipt(view, plan, operation=key)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(fresh.work.place(view, plan, operation=key), result)
        self.assertEqual(member.work.sync()["role"], "Trace analyst")
        with self.assertRaises(ValueError):
            fresh.work.place(view, {"placements": []}, operation=key)
        with team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_placement_receipts WHERE operation=%s", (key,)).fetchone()[0], 1)

    def test_unfinished_reply_survives_a_retry_but_does_not_adopt_a_changed_context(self):
        from studio import organization, org_role_briefs, org_store
        client=self.connect()
        person=client.status()["member"]
        team=self.team
        team.service.swarm.model_provider="local"
        with team.db() as db:
            version=org_store.settings(db)["version"]
        team.now+=1
        key=organization.act(team.service.swarm,dict(action="message",version=version,member_id=person,
                    request_id=sdk.request_id(),body="Can you take this on?"),now=team.now)["event_id"]
        first,=client.inbox()["result"]["messages"]
        self.assertEqual(first["id"],key)
        with team.db() as db:
            org_role_briefs.save(db,dict(org_role_briefs.profile(db,person),text="Review the revised plan."))
        current,=client.inbox()["result"]["messages"]
        self.assertNotEqual(first["source"],current["source"])
        self.assertNotIn("role_brief", first)
        self.assertEqual(current["role_brief"], "Review the revised plan.")
        self.assertLessEqual(current.keys(), sdk.Message.__annotations__.keys())
        reopened=sdk.Client(self.path,team.exchange)
        for previous in (None,first["source"]):
            with self.assertRaises(ValueError):
                reopened.reply(key,"Old decision",source=previous)
        self.assertEqual(reopened.inbox()["result"]["messages"],[current])
        receipt=reopened.reply(key,"Reviewed the new plan",source=current["source"])
        self.assertEqual(receipt["result"]["state"],"delivered")
        self.assertEqual(reopened.reply(key,"Reviewed the new plan",source=current["source"])["result"],receipt["result"])

    def test_defer_private_request_with_an_opaque_group_cursor(self):
        from studio import organization, org_store
        member = self.connect()
        team = self.team
        team.service.swarm.model_provider = "local"
        def act(action, **fields):
            team.now += 1
            with team.db() as db:
                version = org_store.settings(db)["version"]
            return organization.act(team.service.swarm, dict(action=action, version=version,
                                    request_id=sdk.request_id(), **fields), now=team.now)

        room = act("create_group", title="Workshop", members=["coordinator", member.status()["member"]])["group_id"]
        question = act("group_message", group_id=room, revision=1, body="@Quinn Which time?")["event_id"]
        private = act("message", member_id="coordinator", body="Can you check the draft?")["event_id"]
        page = self.coordinator.inbox()
        self.assertEqual([m["id"] for m in page["result"]["messages"]], [private])
        cursor = page["groups_after"]
        self.assertIsInstance(cursor, str)
        client = sdk.Client(team.root/"lead", team.exchange)
        group = client.inbox(groups_after=cursor)
        self.assertIsNone(group["groups_after"])
        self.assertEqual([(m["id"], m["kind"]) for m in group["result"]["messages"]], [(question, "group")])
        self.assertEqual(client.inbox()["groups_after"], cursor)
        act("message", member_id="coordinator", body="Can you check one more?")
        self.assertFalse(client.inbox(groups_after=cursor)["result"]["messages"])
        new_cursor = client.inbox()["groups_after"]
        self.assertNotEqual(new_cursor, cursor)
        post, = client.inbox(groups_after=new_cursor)["result"]["messages"]
        self.assertTrue(post["can_acknowledge"])
        self.assertEqual(post["as_member"]["name"], "Quinn")
        def lost(packet):
            team.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(team.root/"lead", lost).acknowledge(question)
        again = sdk.Client(team.root/"lead", team.exchange)
        self.assertEqual(again.acknowledge(question)["result"], {"state":"read", "event":question})
        self.assertEqual(again.inbox()["groups_after"], new_cursor)
        self.assertFalse(again.inbox(groups_after=new_cursor)["result"]["messages"])
        follow = act("group_message", group_id=room, revision=1, body="@Quinn Any change?", reply_to=question)
        post, = again.inbox(groups_after=new_cursor)["result"]["messages"]
        self.assertEqual((post["id"], post["reply_to"]), (follow["event_id"], question))
        self.assertEqual(post["quote"], {"sender": "owner", "text": "@Quinn Which time?"})

    def test_current_role_messaging_recovery_and_departure(self):
        x = self.connect()
        work = x.work
        page = work.sync()
        self.assertTrue(page["role"])
        self.assertIn("resources", work.catalog())
        operation = sdk.request_id()
        post = dict(operation=operation, subject="Work")
        sent = x.post("coordinator", "Are you ready?", **post)
        again = sdk.Client(self.path, self.team.exchange)
        self.assertEqual(again.post("coordinator", "Are you ready?", **post), sent)
        self.assertIn("messages", again.inbox()["result"])
        self.assertIn("items", again.history("Work"))
        item = test_peer_records.need()
        publish = dict(grant=page["grant"], operation=sdk.request_id())
        def interrupted(packet):
            self.team.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(self.path, interrupted).work.publish(item, **publish)
        result = again.work.resume(publish["operation"])
        self.assertEqual(again.work.publish(item, **publish), result)
        self.assertEqual(len([r for r in work.sync()["records"] if r["id"] == result["id"]]), 1)
        self.assertEqual(x.leave()["state"], "left")
        with self.assertRaises(ValueError):
            work.sync()

    def test_dynamic_grant_and_schema_then_recover_without_a_second_call(self):
        x = self.connect()
        p = self.team
        p.config = p.root / "apps.json"
        p.config.write_text(json.dumps(dict(installations=[])))
        p.service.apps = org_apps.Hub(str(p.config))
        p.service.swarm.model_provider = "local"
        self.assertFalse(x.apps.catalog("forge")["items"])
        p.access = "agent:" + x.public_key
        test_agent_apps.SignedApps.install(p)
        tool = dict(name="build_status", title="Check build status", description="Read test results.",
                    inputSchema=dict(type="object", properties={"build": dict(type="string")}), version="b"*64)
        self.enterContext(patch.object(app_mcp, "discovery", return_value=[tool]))
        def answer(server, name, version, arguments, *, before_call):
            self.assertIsNot(before_call(), False)
            return dict(summary="Passed", data=arguments)
        invoke = self.enterContext(patch.object(app_mcp, "invoke", side_effect=answer))
        app, = x.apps.catalog("forge")["items"]
        self.assertFalse(app["enabled"])
        x.apps.preferences(app, enabled=True)
        operation, = [r for r in x.apps.discover("build_status")["items"] if r["kind"]=="operation" and r["app"]=="forge"]
        app, detail = x.apps.resolve(operation)
        self.assertEqual(detail["inputSchema"], tool["inputSchema"])
        invoke.assert_not_called()
        token = sdk.request_id()
        def interrupted(message):
            p.exchange(message)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(self.path, interrupted).apps.call(app,detail,{"build":"735"},request_id=token)
        result = sdk.Client(self.path,p.exchange).apps.receipt(app,token)
        self.assertEqual((result["state"],result["data"]["build"]), ("succeeded","735"))
        invoke.assert_called_once()
        x.apps.preferences(app,enabled=False)
        with self.assertRaises(ValueError):
            x.apps.resolve(operation)
        invoke.assert_called_once()
