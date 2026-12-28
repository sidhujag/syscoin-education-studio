"""Explicit renderer reads through the owner, participant and signed Apps transports."""
from contextlib import contextmanager
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import app_mcp, app_native, cloud_people, org_apps, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps as setup


_HTML = "<p>Private provider view</p>"
_TOOL = setup.TOOL["name"]
_PIN = dict(uri="ui://rooms/results", sha256=sha256(_HTML.encode()).hexdigest())
_DENIED = (ValueError, PermissionError)


class Views(TestCase):
    def setUp(self):
        self.t = t = setup_fixture(self,setup.Apps())
        t.entry["server"]["views"] = {_TOOL: dict(_PIN)}
        t.install()
        t.discovery.return_value = [dict(setup.TOOL, interactive=True)]
        self.api = t.api
        self.app = t.open()
        self.tool = dict(**self.app, tool=_TOOL, version=setup.TOOL["version"])
        self.read = self.enterContext(patch.object(app_mcp, "read_view", side_effect=self.render))
        self.reads = 0
        self.before = self.after = lambda: None

    def render(self, server, name, version, *, before_read, form=False):
        self.before()
        before_read()
        self.reads += 1
        self.after()
        return _HTML

    def saved(self, actor="owner", request=setup.REQ):
        result = self.api(dict(setup.CALL, **self.app, request_id=request), actor)["item"]
        self.assertTrue(result["provider_view"])
        return dict(**self.app, source=request, provider_stamp=result["provider_stamp"])

    def form(self):
        item = self.api(dict(action="describe", **self.tool))["item"]
        self.assertTrue(item["provider_view"])
        self.assertNotIn("interactive", item)
        return dict(**self.tool, provider_stamp=item["provider_stamp"])

    def publish(self, mode="snapshot"):
        self.saved()
        fields = dict(source=setup.REQ, destination=self.t.dest, **self.app)
        preview = self.api(dict(action="preview", **fields))
        return self.api(dict(action="share", mode=mode, request_id=preview["post_id"],
                             stamp=preview["stamp"], **fields))["item"]

    def card(self, actor="guest"):
        item, = self.api(dict(action="shared", destination=self.t.dest), actor)["items"]
        return item

    def target(self, card):
        self.assertTrue(card["provider_view"])
        return {k: card[k] for k in ("app", "revision", "event", "stamp", "provider_stamp")}

    def denied(self, target, actor="owner"):
        count = self.read.call_count
        for action in ("view", "view_check"):
            self.assertRaises(_DENIED, self.api, dict(target, action=action), actor)
        self.assertEqual(self.read.call_count, count)

    def test_private_invoke_without_sharing_exact_receipt_and_no_ambient_read(self):
        self.t.entry["access"]["owner"] = dict(invoke=[_TOOL])
        self.t.install()
        self.app = self.t.open()
        request = self.saved()
        self.t.open("guest")
        other = self.saved("guest")
        self.denied(request, "guest")
        self.denied(other)
        receipt = self.api(dict(action="receipt", **self.app, request_id=setup.REQ))["item"]
        self.assertFalse(receipt["present"])
        self.assertEqual(self.api(dict(action="results", **self.app))["items"], [receipt])
        self.assertEqual(self.api(dict(action="view_check", **request)), {"current": True})
        self.read.assert_not_called()
        self.t.discovery.assert_not_called()
        self.assertEqual(self.api(dict(action="view", **request)), dict(self.tool, **setup.ANSWER, html=_HTML))
        self.read.assert_called_once()
        self.assertNotIn("form", self.read.call_args.kwargs)
        self.assertEqual(len(self.t.calls), 2)
        with self.t.p.db() as db:
            from tests.native_signed_checks import stored_text
            shared=stored_text(db)
            self.assertNotIn(_HTML,shared)
            self.assertNotIn(_HTML.encode().hex(),shared)

    def test_guest_shared_view_uses_published_source_not_a_private_lookup(self):
        self.t.entry["access"][self.t.room.actor] = dict(invoke=[_TOOL])
        self.t.install()
        post = self.publish()
        self.assertNotIn("provider_view", self.card())
        self.t.open("guest")
        card = self.target(self.card())
        self.assertNotEqual(post["provider_stamp"], card["provider_stamp"])
        channel = cloud_people.route(self.t.service, self.t.guest, "channel-read", {}, self.t.room.thread)
        self.assertEqual(self.target(channel["items"][-1]["app_card"]), card)
        self.assertEqual(self.api(dict(action="view_check", **card), "guest"), {"current": True})
        self.read.assert_not_called()
        self.assertEqual(self.api(dict(action="view", **card), "guest"), dict(self.tool, **setup.ANSWER, html=_HTML))
        self.assertEqual(len(self.t.calls), 1)
        self.denied(dict(card, stamp="old"), "guest")
        self.denied(dict(card, source=setup.REQ), "guest")
        self.denied(dict(card, event=True), "guest")
        self.denied(self.target(post), "guest")

    def test_no_implicit_or_cross_kind_reuse(self):
        saved, form = self.saved(), self.form()
        other = self.saved(request=setup.REQ+"2")
        self.assertNotEqual(saved["provider_stamp"], other["provider_stamp"])
        for fields in (dict(saved, source=other["source"]), dict(saved, provider_stamp=form["provider_stamp"]),
                       dict(form, provider_stamp=saved["provider_stamp"]), dict(form, version="future"),
                       dict(saved, url="ui://other"), dict(saved, tool=_TOOL), dict(form, arguments={}),
                       dict(self.app, source=setup.REQ), dict(self.app, provider_stamp=saved["provider_stamp"])):
            self.denied(fields)

    def test_pin_and_follow_preserve_view_but_off_on_retires_it(self):
        saved, form = self.saved(), self.form()
        self.api(setup.reviewed_preference(self.api,self.app,pinned=True,subscribed=True))
        self.assertTrue(self.api(dict(action="view_check", **saved))["current"])
        for enabled in (False, True):
            self.api(setup.reviewed_preference(self.api,self.app,enabled=enabled))
            self.denied(saved)
            self.denied(form)
        fresh = self.saved()
        self.assertNotEqual(saved["provider_stamp"], fresh["provider_stamp"])
        self.assertEqual(self.api(dict(action="view", **fresh))["data"], setup.ANSWER["data"])
        self.assertEqual(len(self.t.calls), 1)

    def test_viewer_and_author_epoch_do_not_rewrite_publication(self):
        self.publish()
        self.t.open("guest")
        for actor in ("owner", "guest"):
            previous = self.target(self.card())
            self.api(setup.reviewed_preference(self.api,self.app,actor,enabled=False), actor)
            self.denied(previous, "guest")
            self.assertNotIn("provider_view", self.card())
            self.api(setup.reviewed_preference(self.api,self.app,actor,enabled=True), actor)
            self.denied(previous, "guest")
            fresh = self.target(self.card())
            self.assertEqual(fresh["stamp"], previous["stamp"])
            self.assertNotEqual(fresh["provider_stamp"], previous["provider_stamp"])

    def test_same_participant_after_departure_cannot_reopen_old_card(self):
        room = self.t.room
        room.add(room.create("Second room"), 1)
        self.publish()
        self.t.open("guest")
        card = self.target(self.card())
        room.change(room.room, 2, action="remove", id=room.actor)
        self.denied(card, "guest")
        self.assertEqual(room.add(room.room, 3), room.actor)
        self.denied(card, "guest")

    def test_partial_grant_and_removed_source_hide_renderer(self):
        self.publish()
        self.t.open("guest")
        card = self.target(self.card())
        self.t.entry["access"][self.t.room.actor] = dict(invoke=["other"])
        self.t.install()
        self.assertNotIn("provider_view", self.card())
        self.denied(card, "guest")
        self.t.entry["access"][self.t.room.actor] = setup.GRANT
        self.t.entry["access"]["owner"] = dict(setup.GRANT, present=[])
        self.t.install()
        self.denied(card, "guest")

    def test_revoke_before_resource_read_and_after_response(self):
        request = self.saved()
        self.before = lambda: self.t.show.pop("owner")
        self.assertRaises(_DENIED, self.api, dict(action="view", **request))
        self.assertEqual(self.reads, 0)
        self.t.show["owner"] = self.t.owner
        self.before = lambda: None
        self.after = lambda: self.api(setup.reviewed_preference(self.api,self.app,enabled=False))
        self.assertRaises(_DENIED, self.api, dict(action="view", **request))
        self.assertEqual(self.reads, 1)

    def test_retracted_card_during_read_withholds_html(self):
        self.publish()
        self.t.open("guest")
        card = self.target(self.card())
        def remove():
            with self.t.p.db() as db:
                db.execute("UPDATE org_chat_log SET thread='removed' WHERE event_id=%s", (card["event"],))
        self.after = remove
        self.assertRaises(_DENIED, self.api, dict(action="view", **card), "guest")
        self.assertEqual(self.reads, 1)
        self.denied(card, "guest")

    def test_provider_has_no_workspace_lock_and_view_never_writes(self):
        request = self.saved()
        inside, database = [], store.database
        @contextmanager
        def tracked(path, write=False):
            self.assertFalse(write)
            with database(path, write=write) as db:
                inside.append(True)
                try:
                    yield db
                finally:
                    inside.pop()
        self.before = self.after = lambda: self.assertFalse(inside)
        with patch.object(store, "database", tracked):
            self.api(dict(action="view", **request))
            self.api(dict(action="view_check", **request))
        self.assertEqual(self.reads, 1)

    def test_provider_error_is_bounded_and_original_receipt_survives(self):
        request = self.saved()
        self.read.side_effect = RuntimeError("private provider details")
        with self.assertRaises(store.Conflict) as error:
            self.api(dict(action="view", **request))
        self.assertNotIn("private provider", str(error.exception))
        self.assertEqual(self.saved(), request)
        self.assertEqual(len(self.t.calls), 1)

    def test_changed_or_malformed_installation_refuses_old_target(self):
        request = self.saved()
        self.t.entry["server"]["views"][_TOOL]["sha256"] = "e"*64
        self.t.install()
        self.denied(request)
        self.t.entry["server"]["views"][_TOOL]["uri"] = "https://other.invalid/"
        self.t.install()
        self.assertTrue(self.t.service.apps.read().unavailable)
        self.denied(request)

    def test_summary_only_and_unconfigured_keep_standard_shape(self):
        self.t.transport.side_effect = lambda *a, **kw: dict(self.t.invoke(*a, **kw), data=None)
        item = self.api(dict(setup.CALL, **self.app))["item"]
        self.assertNotIn("provider_view", item)
        self.denied(dict(self.app, source=setup.REQ, provider_stamp="invented"))
        self.t.entry["server"].pop("views")
        self.t.install()
        self.app = self.t.open()
        self.t.transport.side_effect = self.t.invoke
        item = self.api(dict(setup.CALL, **self.app, request_id=setup.REQ+"2"))["item"]
        self.assertNotIn("provider_stamp", item)
        self.assertNotIn("provider_view", item)

    def test_signed_agent_gets_tools_and_results_without_rendering(self):
        self.publish()
        client = self.t.client
        app, = client.catalog()["items"]
        client.preferences(app, enabled=True)
        tool, = client.tools(app)["items"]
        item = client.describe(app, tool)
        result = client.call(app, tool, setup.CALL["arguments"], request_id=setup.REQ)
        card, = client.shared(self.t.dest)["items"]
        for record in (tool, item, result, card):
            self.assertNotIn("interactive", record)
            self.assertNotIn("provider_view", record)
            self.assertNotIn("provider_stamp", record)
        for action in ("view", "view_check"):
            self.assertRaises(_DENIED, client._send, action, **self.form())
        self.assertRaises(_DENIED, client._send, "call", **dict(self.form(), request_id=setup.REQ+"2", arguments={}))
        self.assertEqual(len(self.t.calls), 2)
        self.read.assert_not_called()

    def test_blank_view_on_describe_and_resolve_only_for_interactive_tools(self):
        request = self.form()
        resolved = self.api(dict(self.app, action="resolve", tool=_TOOL, reference="resources:"+_TOOL))
        self.assertEqual(resolved["item"]["provider_stamp"], request["provider_stamp"])
        self.assertTrue(self.api(dict(action="view_check", **request))["current"])
        self.read.assert_not_called()
        self.assertEqual(self.api(dict(action="view", **request)), dict(self.tool, html=_HTML))
        self.assertTrue(self.read.call_args.kwargs["form"])
        self.t.transport.assert_not_called()
        self.t.discovery.return_value = [setup.TOOL]
        self.assertNotIn("provider_view", self.api(dict(action="describe", **self.tool))["item"])
        self.saved()  # Rendering saved data never grants a form permission.

    def test_form_stamp_rechecked_before_call_and_exact_replay(self):
        request = self.form()
        data = dict(setup.CALL, **request)
        def submit(*args, before_call, from_view):
            self.assertTrue(from_view)
            return self.t.invoke(*args, before_call=before_call)
        self.t.transport.side_effect = submit
        self.assertRaises(_DENIED, self.api, dict(data, provider_stamp="changed"))
        self.t.transport.assert_not_called()
        result = self.api(data)
        self.assertEqual(result, self.api(data))
        self.assertEqual(len(self.t.calls), 1)
        def stale(*args, **options):
            self.api(setup.reviewed_preference(self.api,self.app,enabled=False))
            self.api(setup.reviewed_preference(self.api,self.app,enabled=True))
            return submit(*args, **options)
        self.t.transport.side_effect = stale
        self.assertRaises(_DENIED, self.api, dict(data, request_id=setup.REQ+"2"))
        self.assertEqual(len(self.t.calls), 1)
        self.assertEqual(len(self.api(dict(self.app, action="results"))["items"]), 1)

    def test_unconfirmed_failed_and_native_never_render(self):
        def interrupted(*args, before_call):
            before_call()
            raise TimeoutError
        for state, outcome in (("failed", app_mcp.Rejected()), ("unconfirmed", interrupted)):
            self.t.transport.side_effect = outcome
            result = self.api(dict(setup.CALL, **self.app, request_id=setup.REQ+state))["item"]
            self.assertEqual(result["state"], state)
            self.assertNotIn("provider_view", result)
            self.denied(dict(self.app, source=result["request_id"], provider_stamp="a"*32))
        local = app_native.App("studio.local", "Local", "Local check", lambda ctx: (
            app_native.Tool(_TOOL, "Inspect", "Review this", lambda c, a: app_native.Reply("Ready", {"ok": True})),))
        self.t.service.apps = org_apps.Hub(native=(local,))
        target = self.t.open()
        tool, = self.api(dict(target, action="tools"))["items"]
        args = dict(action="call", request_id=setup.REQ, arguments={}, tool=_TOOL, version=tool["version"], **target)
        receipt = self.api(args)["item"]
        self.assertNotIn("provider_view", receipt)
        self.denied(dict(target, source=setup.REQ, provider_stamp="b"*32))
        self.assertRaises(_DENIED, self.api, dict(args, provider_stamp="c"*32))

    def test_expiring_session_disallows_an_inflight_view(self):
        request = self.saved()
        self.after = lambda: setattr(self.t.p, "now", self.t.owner.expires_at)
        self.assertRaises(_DENIED, self.api, dict(action="view", **request))
        self.assertEqual(self.reads, 1)

    def test_missing_resource_fence_cannot_disclose_a_response(self):
        request = self.saved()
        self.read.side_effect = None
        self.read.return_value = _HTML
        self.assertRaises(_DENIED, self.api, dict(action="view", **request))
