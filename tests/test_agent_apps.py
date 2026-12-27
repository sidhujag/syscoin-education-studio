"""Headless Studio Apps. Disposable stores, signed messages and no network or inference."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_models, agent_stream, app_mcp
from studio import cloud_assembly, org_arrivals, org_founder, org_shared_work, org_store, organization
from studio.agent import Agent
from tests import test_agent_arrival as fixture


class Delivery(TestCase):
    """Vary page boundaries and transport timing independently of the server's page size."""

    def setUp(self):
        self.f = fixture.Arrival()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.apply()
        self.f.place()
        self.f.invoke("status")
        self.sent = []
        self.page = dict(after=5, more=True, items=[dict(event=3)])

    def signed(self, request):
        with self.f.db() as db:
            fields, ref, signer = org_arrivals._verified(db, request)
            seat = db.execute("SELECT * FROM org_arrivals WHERE reference=%s", (fields["reference"],)).fetchone()
        self.assertEqual(fields["action"], "apps")
        self.assertEqual((fields["public_key"], fields["identity"]), (seat["public_key"], seat["identity"]))
        self.sent.append(fields["data"])
        result = dict(request=ref, id=seat["id"], member=seat["member"], state=seat["state"], result=self.page)
        return agent_arrival._signed(signer, b"reply", result)

    def open(self, transport=None):
        return agent_apps.Client(Agent(self.f.agent.path), transport or self.signed)

    def test_only_acknowledged_pages_advance_and_no_private_payload_is_stored(self):
        first = self.open()
        self.assertFalse(self.sent)
        lost = first.updates()
        self.assertTrue(lost["more"])
        again = self.open()
        page = again.updates()
        self.assertEqual(lost, page)
        self.assertRaises(ValueError, again.ack, dict(page, after=500))
        again.ack(page)
        again.ack(page)
        self.page = dict(after=12, more=False, items=[])
        restarted = self.open()
        restarted.ack(restarted.updates())
        self.assertRaises(ValueError, first.ack, lost)
        self.open().updates()
        self.assertEqual([m["after"] for m in self.sent], [0, 0, 5, 12])
        with self.f.agent.store() as db:
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(app_updates)")],
                             ["workspace", "reference", "position"])

    def test_arbitrary_page_offsets_and_invalid_replies_cannot_skip_changes(self):
        reader = self.open()
        self.page = dict(after=50, more=False, items=[])
        self.assertRaises(ValueError, reader.ack, reader.updates(after=45))
        for invalid in (dict(after=True), dict(after=-1), dict(after=2**63),
                        dict(after=0, more=True), dict(items="text"), dict(more=1)):
            self.page = dict(dict(after=5, more=False, items=[]), **invalid)
            self.assertRaises(ValueError, reader.updates)
        self.assertEqual([m["after"] for m in self.sent], [45] + [0] * 6)

    def test_read_during_ack_cannot_commit_the_later_page(self):
        reader = self.open()
        page = reader.updates()
        self.page = dict(after=8, more=False, items=[dict(event=6)])
        digest = agent_apps.digest

        def overlap(value):
            if value is page:
                reader.updates()
            return digest(value)

        with patch.object(agent_apps, "digest", overlap):
            reader.ack(page)
        self.open().updates()
        self.assertEqual([m["after"] for m in self.sent], [0, 0, 5])

    def test_replayed_or_changed_response_is_rejected(self):
        saved = []

        def once(request):
            if not saved:
                saved.append(self.signed(request))
            return saved[0]

        reader = self.open(once)
        reader.updates()
        self.assertRaises(ValueError, reader.updates)
        saved[0]["result"]["after"] = 11
        self.assertRaises(ValueError, reader.updates)

    def test_pause_fences_receipt_reads_delayed_pages_and_old_acknowledgements(self):
        old = self.open()
        pending = old.updates()

        def pause(request):
            reply = self.signed(request)
            self.f.agent.pause()
            return reply

        self.assertRaises(ValueError, self.open(pause).updates)
        self.assertRaises(ValueError, old.receipt, dict(id="test", revision="v1"), agent_apps.request_id())
        self.f.agent.resume()
        self.assertRaises(ValueError, old.ack, pending)
        self.assertRaises(ValueError, old.updates)
        self.open().updates()
        self.assertEqual([m["after"] for m in self.sent], [0, 0, 0])

    def test_private_receipt_rechecks_approval_after_signing_even_on_retry(self):
        app = dict(id="lab", revision="current")
        key = agent_apps.request_id()
        serials = []

        def approval(db):
            serials.append(agent_arrival._link(db)["serial"])
            return len(serials) > 1

        client = agent_apps.Client(self.f.agent, self.signed, before_dispatch=approval)
        self.page = dict(item=dict(state="succeeded", data="private result"))
        self.assertRaisesRegex(ValueError, "approval", client.receipt, app, key)
        self.assertFalse(self.sent)
        self.assertEqual(client.receipt(app, key), self.page["item"])
        self.assertEqual(len(serials), 2)
        self.assertEqual(serials[1], serials[0] + 1)
        self.assertEqual(self.sent, [dict(action="receipt", app="lab", revision="current", request_id=key)])

    def test_new_reference_for_same_agent_cannot_inherit_a_connection_or_position(self):
        old = self.open()
        old.ack(old.updates())
        self.f.invoke("leave")
        with self.f.db() as db:
            self.f.token = org_arrivals.invite(db, self.f.now)
        self.f.apply()
        self.assertRaises(ValueError, self.open)
        self.f.place()
        self.f.invoke("status")
        self.assertRaises(ValueError, old.updates)
        self.open().updates()
        self.assertEqual([m["after"] for m in self.sent], [0, 0])

    def test_https_placement_requires_its_exact_origin_before_any_dispatch(self):
        with self.f.db() as db:
            token = org_arrivals.invite(db, self.f.now)
        agent = Agent.create(self.f.root / "other", "Tala")
        original = agent_arrival.https("https://first.example.invalid")
        with patch.object(agent_stream, "request", side_effect=lambda origin, msg: self.f.send(msg)) as send:
            agent_arrival.join(agent, token, fixture.PROFILE, original)
            with self.f.db() as db:
                # This protocol-only fixture contains the original synthetic
                # seat. A separate active seat is required for this signer.
                db.execute("INSERT INTO org_members VALUES('second',1)")
                db.execute("UPDATE org_arrivals SET state='placed', member='second' WHERE state='submitted'")
            agent_arrival.call(agent, "status", {}, original)
            client = agent_apps.Client(agent, original)
            for other in (self.f.send, agent_arrival.https("https://other.example.invalid")):
                self.assertRaises(ValueError, agent_apps.Client, agent, other)
            original.studio_origin = ""
            self.assertRaises(ValueError, client.catalog)
            self.assertEqual(send.call_count, 2)

    def test_filters_and_destinations_stay_on_the_apps_channel(self):
        client = self.open()
        app = dict(id="lab", revision="current", notes="never send")
        target = dict(thread="group:1", root=2, reply_to=3, draft="never send")
        client.catalog("lab", filter="subscribed", cursor=1)
        client.tools(app, "portable", cursor=12)
        client.results(app, "status", cursor=24)
        client.shared(target, "window", cursor=300, events=[41, 52])
        client.preview(dict(app="lab", revision="current", request_id="1"*32, data="never send"), target)
        self.assertEqual(self.sent, [
            dict(action="catalog", query="lab", filter="subscribed", cursor=1),
            dict(action="tools", app="lab", revision="current", query="portable", cursor=12),
            dict(action="results", app="lab", revision="current", query="status", cursor=24),
            dict(action="shared", query="window", cursor=300, events=[41, 52],
                 destination=dict(thread="group:1", root=2)),
            dict(action="preview", app="lab", revision="current", source="1"*32,
                 destination=dict(thread="group:1", root=2, reply_to=3)),
        ])

    def test_input_name_hints_exclude_argument_values_and_are_optional(self):
        client = self.open()
        app = dict(id="lab", revision="current")
        client.tools(app, "report", inputs=("build", "days"))
        for invalid in ("build", {"build": "735"}, ["days", 30], [{"build": "735"}], ["days", "days"],
                        [""], ["   "], ["field\n"], ["a" * 97], [str(n) for n in range(33)]):
            self.assertRaises(ValueError, client.tools, app, inputs=invalid)
        self.assertEqual(self.sent, [dict(action="tools", app="lab", revision="current", query="report",
                                          cursor=0, inputs=["build", "days"])])
        names = ["é" * 96] + [str(n) for n in range(31)]
        client.tools(app, inputs=names)
        self.assertEqual(self.sent[-1]["inputs"], names)
        client.tools(app, inputs=[])
        self.assertNotIn("inputs", self.sent[-1])


class SignedApps(TestCase):
    """Real founder placement, signed host dispatch and chat. Only the MCP provider is simulated."""

    def setUp(self):
        from studio import org_apps
        from tests.native_pg_fixture import native_workspace
        for path in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(path, side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(agent_models, "complete", side_effect=AssertionError("No inference")))
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.enterContext(native_workspace("independent"))
        self.agent = Agent.create(self.home / "agent", "Tala")
        self.agent.remember("Personal notebook only.")
        self.access = "agent:" + agent_arrival.public_key(self.agent)
        self.config = self.home / "apps.json"
        self.install()
        hub=org_apps.Hub(str(self.config))
        self.service = SimpleNamespace(pool=self.path.pool,
                                       swarm=SimpleNamespace(db_path=self.path, model_provider="local", org_apps=hub),
                                       config=SimpleNamespace(deployment="offline"), apps=hub)
        self.sent, self.calls = [], []
        now = int(time.time())
        with org_store.database(self.path, write=True) as db:
            batch, revision = db.execute("SELECT batch,revision FROM org_founder").fetchone()
            data = dict(action="invite", batch=batch, founder=True, founder_revision=revision)
            token = org_founder.change(None, db, now, dict(batch=batch, invite=True), data)["invitation"]
        agent_arrival.join(self.agent, token, fixture.PROFILE, self.exchange)
        with org_store.database(self.path, write=True) as db:
            org_shared_work.change(db, now, "Check releases", True)
        self.sent.clear()
        self.tool = dict(name="build_status", title="Check build status", description="Read the test status.",
                         inputSchema=dict(type="object", properties={"build": dict(type="string")}), version="b"*64)
        self.enterContext(patch.object(app_mcp, "discovery", return_value=[self.tool]))
        self.enterContext(patch.object(app_mcp, "invoke", self.invoke))
        self.client = self.reopen()
        from tests.activity_fixture import track_activity_reporters
        self.activity = track_activity_reporters(self, owns=lambda agent:
            (agent.identity, agent.actor) == (self.agent.identity, self.agent.actor))

    def install(self, *, revision="1"):
        grant = dict(invoke=["build_status"], present=["build_status"], subscribe=True)
        sample = Path(__file__).resolve().parents[1] / "ops/apps/build-status/server.py"
        app = dict(id="forge", name="Build status", provider="QA lab", description="Check a release.",
                   revision=revision, server=dict(command=[sys.executable, "-I", str(sample)]),
                   access={self.access: grant})
        self.config.write_text(json.dumps(dict(installations=[app])))

    def exchange(self, request):
        self.sent.append(request)
        return cloud_assembly.exchange(self.service, request)

    def lose_reply(self, request):
        self.exchange(request)
        raise TimeoutError("Lost after commit")

    def invoke(self, server, name, version, arguments, *, before_call):
        self.assertIsNot(before_call(), False)
        self.calls.append((name, version, arguments))
        return dict(summary="Passed build 735", data=dict(build="735", windows=["Tuesday", "Wednesday"]))

    def reopen(self, transport=None):
        return agent_apps.Client(Agent(self.agent.path), transport or self.exchange)

    def choose(self):
        app, = self.client.catalog("forge")["items"]
        app = self.client.preferences(app, enabled=True)
        tool, = self.client.tools(app, "build_status")["items"]
        return app, tool

    def question(self):
        with org_store.database(self.path) as db:
            version = org_store.settings(db)["version"]
        asked = organization.act(self.service.swarm, dict(action="message", member_id=self.client.member,
            version=version, body="What does the build checker say?", request_id=agent_apps.request_id()),
            now=int(time.time()))
        return dict(thread=f"owner:{self.client.member}", root=0, reply_to=asked["event_id"])

    def test_opt_in_exact_contract_and_private_recovery_after_an_accepted_invocation(self):
        self.assertFalse(self.sent)
        app, = self.client.catalog("Build status")["items"]
        for name in ("enabled", "pinned", "subscribed"):
            self.assertFalse(app[name])
            self.assertFalse(self.client.catalog(filter=name)["items"])
        self.assertRaises(ValueError, self.client.call, app, self.tool, {"build": "735"},
                          request_id=agent_apps.request_id())
        self.assertFalse(self.calls)
        app, tool = self.choose()
        detail = self.client.describe(app, tool)
        self.assertEqual(detail["inputSchema"], self.tool["inputSchema"])
        self.client.preferences(app, pinned=True)
        self.assertEqual(self.client.catalog()["pins"][0]["id"], app["id"])
        request = agent_apps.request_id()
        self.assertRaises(TimeoutError, self.reopen(self.lose_reply).call, app, detail, {"build": "735"},
                          request_id=request)
        worker = self.reopen()
        result = worker.receipt(app, request)
        self.assertEqual((result["state"], result["data"]["build"]), ("succeeded", "735"))
        self.assertEqual(worker.results(app, "735")["items"][0]["request_id"], request)
        self.assertNotIn("arguments", result)
        self.assertEqual(self.calls, [("build_status", self.tool["version"], {"build": "735"})])
        self.assertTrue(all(r["action"] == "apps" for r in self.sent))
        self.assertNotIn("Personal notebook", json.dumps(self.sent))
        self.assertEqual(self.agent.recall("notebook")[0]["text"], "Personal notebook only.")
        self.assertFalse(worker.updates()["items"])
        disabled = worker.preferences(app, enabled=False)
        self.assertFalse(any(disabled[k] for k in ("enabled", "pinned", "subscribed")))
        self.assertFalse(worker.catalog()["pins"])
        hidden = self.reopen().receipt(app, request)
        self.assertEqual(hidden["state"], "withheld")
        self.assertNotIn("data", hidden)

    def test_unknown_provider_outcome_is_looked_up_without_redispatch(self):
        app, tool = self.choose()
        key = agent_apps.request_id()

        def timeout(server, name, version, arguments, *, before_call):
            self.invoke(server, name, version, arguments, before_call=before_call)
            raise TimeoutError("Missing provider result")

        with patch.object(app_mcp, "invoke", timeout):
            original = self.client.call(app, tool, {"build": "735"}, request_id=key)
        self.assertEqual(original["state"], "unconfirmed")
        self.assertEqual(self.reopen().receipt(app, key), original)
        self.assertEqual(self.reopen().call(app, tool, {"build": "735"}, request_id=key), original)
        self.assertRaises(ValueError, self.client.call, app, tool, {"build": "736"}, request_id=key)
        self.assertEqual(len(self.calls), 1)

    def test_input_names_rank_authorized_operations_without_leaking_the_schema(self):
        settings = json.loads(self.config.read_text())
        settings["installations"][0]["access"][self.access]["invoke"].append("check_days")
        self.config.write_text(json.dumps(settings))
        app, _ = self.choose()
        other = dict(self.tool, name="check_days", version="d"*64,
                     inputSchema=dict(type="object", properties={"days": dict(type="integer", examples=[30])}))
        hidden = dict(self.tool, name="unlisted")
        with patch.object(app_mcp, "discovery", return_value=[other, hidden, self.tool]):
            self.assertEqual(self.client.tools(app)["items"][0]["name"], "check_days")
            page = self.client.tools(app, inputs=["build"])
        self.assertEqual([t["name"] for t in page["items"]], ["build_status", "check_days"])
        self.assertFalse(any("inputSchema" in t or "examples" in t for t in page["items"]))
        self.assertFalse(self.calls)

    def test_private_pages_and_shared_operation_names_keep_the_original_installation(self):
        settings = json.loads(self.config.read_text())
        settings["installations"].append(dict(settings["installations"][0], id="spare", provider="Other lab"))
        self.config.write_text(json.dumps(settings))
        app, tool = self.choose()
        other, = self.client.catalog("spare")["items"]
        other = self.client.preferences(other, enabled=True)
        other_tool, = self.client.tools(other)["items"]
        self.assertNotEqual(other_tool["form_source"], tool["form_source"])
        self.assertEqual(other_tool, dict(tool, form_source=other_tool["form_source"]))
        ids = [agent_apps.request_id() for _ in range(8)]
        for key in ids:
            self.client.call(app, tool, {"build": "735"}, request_id=key)
        self.assertRaises(ValueError, self.client.receipt, other, ids[0])
        self.assertFalse(self.client.results(other)["items"])
        first = self.client.results(app, "735")
        self.assertIsNotNone(first["next"])
        second = self.reopen().results(app, "735", cursor=first["next"])
        self.assertIsNone(second["next"])
        self.assertEqual([r["request_id"] for r in first["items"] + second["items"]], ids[::-1])

    def test_changed_installation_or_version_does_not_redirect_the_action(self):
        from studio import org_apps
        app, tool = self.choose()
        self.assertRaises(ValueError, self.client.call, app, tool, {}, request_id="short")
        self.assertRaises(ValueError, self.client.describe, app, dict(tool, version="a"*64))
        self.install(revision="2")
        self.service.apps = org_apps.Hub(str(self.config))
        current, = self.client.catalog("forge")["items"]
        self.assertNotEqual(current["revision"], app["revision"])
        self.assertRaises(ValueError, self.client.call, app, tool, {"build": "735"},
                          request_id=agent_apps.request_id())
        self.assertFalse(self.calls)

    def test_lost_receipt_stays_on_the_original_version_and_installation(self):
        app, tool = self.choose()
        key = agent_apps.request_id()
        self.assertRaises(TimeoutError, self.reopen(self.lose_reply).call, app, tool, {"build": "735"},
                          request_id=key)
        self.tool["version"] = "c"*64
        current, = self.reopen().tools(app)["items"]
        self.assertNotEqual(tool["version"], current["version"])
        self.assertEqual(self.reopen().receipt(app, key)["version"], tool["version"])
        self.assertRaises(ValueError, self.client.call, app, current, {"build": "735"}, request_id=key)
        self.install(revision="2")
        worker = self.reopen()
        replacement, = worker.catalog("forge")["items"]
        self.assertFalse(replacement["enabled"])
        self.assertRaises(ValueError, worker.receipt, app, key)
        worker.preferences(replacement, enabled=True)
        self.assertRaises(ValueError, worker.receipt, replacement, key)
        self.assertRaises(ValueError, worker.call, replacement, current, {"build": "735"}, request_id=key)
        self.assertFalse(worker.results(replacement)["items"])
        self.assertEqual(len(self.calls), 1)
        fresh = worker.call(replacement, current, {"build": "735"}, request_id=agent_apps.request_id())
        self.assertEqual((fresh["state"], fresh["revision"]), ("succeeded", replacement["revision"]))
        self.assertEqual(len(self.calls), 2)

    def test_following_starts_at_consent_and_resumes_without_backfilling_a_gap(self):
        app, tool = self.choose()
        result = self.client.call(app, tool, {"build": "735"}, request_id=agent_apps.request_id())
        preview = self.client.preview(result, self.question())
        card = self.client.share(preview, mode="live", request_id=agent_apps.request_id())
        self.client.preferences(app, subscribed=True)
        self.assertFalse(self.reopen().updates(after=0)["items"])
        card = self.client.vote(card, 0, request_id=agent_apps.request_id())
        self.client.preferences(app, subscribed=True, pinned=True)
        reader = self.reopen()
        page = reader.updates()
        self.assertEqual(page["items"], [card])
        reader.ack(page)
        reader.preferences(app, subscribed=False)
        card = reader.vote(card, 1, request_id=agent_apps.request_id())
        self.assertFalse(self.reopen().updates()["items"])
        reader.preferences(app, subscribed=True)
        self.assertFalse(self.reopen().updates(after=0)["items"])
        self.assertEqual(reader.shared(card["destination"])["items"], [card])
        latest = reader.vote(card, None, request_id=agent_apps.request_id())
        self.assertEqual(self.reopen().updates()["items"], [latest])

    def test_private_result_needs_an_addressed_question_then_a_separate_share_and_vote(self):
        app, tool = self.choose()
        self.client.preferences(app, subscribed=True)
        result = self.client.call(app, tool, {"build": "735"}, request_id=agent_apps.request_id())
        target = dict(thread=f"owner:{self.client.member}", root=0)
        self.assertFalse(self.client.updates()["items"])
        self.assertRaises(ValueError, self.client.preview, result, target)
        target = self.question()
        preview = self.client.preview(result, target)
        self.assertIn("Owner", preview["audience"])
        self.assertEqual(preview["choices"], ["Tuesday", "Wednesday"])
        share = agent_apps.request_id()
        self.assertRaises(TimeoutError, self.reopen(self.lose_reply).share, preview, mode="live", request_id=share)
        worker = self.reopen()
        card = worker.share(preview, mode="live", request_id=share)
        current, = worker.shared(target, "735", events=[card["event"]])["items"]
        self.assertEqual(current["event"], card["event"])
        update = worker.updates()
        self.assertEqual([c["event"] for c in update["items"]], [card["event"]])
        worker.ack(update)
        self.assertFalse(self.reopen().updates()["items"])
        vote = agent_apps.request_id()
        first = worker.vote(card, 0, request_id=vote)
        self.assertEqual(first["counts"], [1, 0])
        self.assertEqual(self.reopen().vote(card, 0, request_id=vote)["counts"], [1, 0])
        self.assertEqual(worker.vote(first, None, request_id=agent_apps.request_id())["counts"], [0, 0])
        self.assertEqual(len(worker.shared(target)["items"]), 1)
        self.assertEqual(len(self.calls), 1)
