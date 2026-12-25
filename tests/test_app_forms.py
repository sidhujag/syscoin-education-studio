"""Blank forms on the owner, guest and two independent signed Apps paths."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_models, cloud_people, org_replies
from studio.agent import Agent
from tests import test_studio_apps as fixture
from tests import seeded_roster


_NAME = fixture.TOOL["name"]
_VERSION = "b"*64
_SOURCE = "form:" + _VERSION + ":" + _NAME


class Forms(TestCase):
    def setUp(self):
        self.f = f = fixture.Apps()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.turn = self.enterContext(patch.object(agent_models, "complete", side_effect=AssertionError))
        self.addCleanup(self.turn.assert_not_called)
        f.discovery.return_value = [dict(fixture.TOOL, version=_VERSION)]
        self.reader = f.p.agent
        self.reader_key = "agent:" + agent_arrival.public_key(self.reader)
        f.entry["access"][self.reader_key] = dict(invoke=[_NAME], subscribe=True)
        f.install()
        self.app = f.open()
        self.preview = dict(action="preview", source=_SOURCE, destination=f.dest, **self.app)

    def worker(self, *, reader=False, transport=None):
        f = self.f
        return agent_apps.Client(Agent((self.reader if reader else f.agent).path), transport or f.p.exchange)

    def publish(self, **fields):
        request = dict(self.preview, **fields)
        view = self.f.api(request)
        self.assertTrue(view["form"])
        self.assertEqual(view["choices"], [])
        self.assertIn(_NAME, view["title"])
        return dict(request, action="share", mode="form", stamp=view["stamp"], request_id=view["post_id"])

    def test_private_human_fill_after_enable_from_passive_reference(self):
        f = self.f
        post = self.publish()
        card = f.api(post)["item"]
        self.assertEqual(card["mode"], "form")
        self.assertTrue(card["can_fill"])
        self.assertNotIn("data", card)
        self.assertEqual(f.api(dict(post, check_only=True))["item"], card)
        self.assertEqual(f.api(self.preview)["previous"], dict(mode="form", request_id=post["request_id"]))
        page = cloud_people.route(f.service, f.guest, "channel-read", {}, f.room.thread)
        invitation = page["items"][-1]
        self.assertEqual(invitation["body"], "Shared an app form.")
        self.assertTrue(invitation["app_card"]["can_enable"])
        self.assertNotIn("can_fill", invitation["app_card"])
        self.assertNotIn("inputSchema", str(invitation))
        self.assertFalse(f.room.poll())
        with f.p.db() as db:
            self.assertFalse(org_replies.pending(db, f.p.now))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("PRAGMA table_info(org_app_results)").fetchone())
        f.api(dict(action="preferences", enabled=True, from_event=card["event"], **self.app), "guest")
        current, = f.api(dict(action="shared", destination=f.dest), "guest")["items"]
        self.assertTrue(current["can_fill"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()
        tool = dict(self.app, tool=current["tool"], version=current["version"])
        self.assertIn("inputSchema", f.api(dict(action="describe", **tool), "guest")["item"])
        call = dict(fixture.CALL, **tool)
        answer = f.api(call, "guest")
        self.assertEqual(f.api(call, "guest"), answer)
        self.assertEqual(len(f.calls), 1)
        self.assertFalse(f.api(dict(action="results", **self.app))["items"])
        self.assertEqual(f.api(dict(action="shared", destination=f.dest))["items"], [card])

    def test_agent_reply_lost_ack_and_other_agent_private_fill(self):
        f = self.f
        author, reader = self.worker(), self.worker(reader=True)
        a, = author.catalog()["items"]
        b, = reader.catalog()["items"]
        a = author.preferences(a, enabled=True)
        reader.preferences(b, enabled=True, subscribed=True)
        tool, = author.tools(a)["items"]
        self.assertTrue(tool["present"])
        f.discovery.reset_mock()
        self.assertRaises(ValueError, author.preview_form, a, tool, f.dest)
        event = f.room.post("@Leo Grey Can you send the room finder?")["event_id"]
        target = dict(f.dest, root=event, reply_to=event)
        view = author.preview_form(a, dict(tool, arguments={"floor":777}, private="never post"), target)
        self.assertEqual(view["source"], _SOURCE)
        self.assertNotIn("never post", str(view))
        self.assertNotIn("never post", str(f.p.sent[-1]))
        key = agent_apps.request_id()
        def lost(packet):
            f.p.exchange(packet)
            raise TimeoutError
        self.assertRaises(TimeoutError, self.worker(transport=lost).share, view, mode="form", request_id=key)
        card = self.worker().share(view, mode="form", request_id=key)
        self.assertFalse(f.room.poll())
        self.assertEqual(len(f.room.t.history(f.room.thread)), 2)
        self.assertEqual(card["destination"], dict(f.dest, root=event))
        f.api(dict(action="preferences", enabled=True, from_event=card["event"], **self.app), "guest")
        guest, = f.api(dict(action="shared", destination=card["destination"]), "guest")["items"]
        self.assertEqual((guest["event"], guest["version"], guest["can_fill"]), (card["event"], _VERSION, True))
        update = reader.updates()
        item, = update["items"]
        self.assertEqual(item["event"], card["event"])
        self.assertTrue(item["can_fill"])
        self.assertNotIn("data", item)
        self.assertEqual(reader.current_form(item), item)
        reader.ack(update)
        reader = self.worker(reader=True)
        self.assertFalse(reader.updates()["items"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()
        selected, operation = reader.form(item)
        self.assertEqual(operation["inputSchema"], fixture.TOOL["inputSchema"])
        self.assertFalse(operation["present"])
        f.discovery.assert_called_once()
        f.transport.assert_not_called()
        key = agent_apps.request_id()
        result = reader.call(selected, operation, {"floor": 4}, request_id=key)
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(self.worker(reader=True).receipt(selected, key), result)
        self.assertRaises(ValueError, author.receipt, a, key)
        self.assertFalse(author.results(a)["items"])
        self.assertEqual(reader.current_form(item), item)
        self.assertEqual(len(f.calls), 1)

    def test_viewer_stamp_and_presentation_are_personal(self):
        f = self.f
        publisher = f.api(self.publish())["item"]
        self.assertTrue(publisher["present"])
        reader = self.worker(reader=True)
        app, = reader.catalog()["items"]
        def read():
            return reader.shared(f.dest, events=[publisher["event"]])["items"][0]
        disabled = read()
        self.assertTrue(disabled["can_enable"])
        self.assertNotIn("present", disabled)
        reader.preferences(app, enabled=True, from_event=publisher["event"])
        first = read()
        self.assertTrue(first["can_fill"])
        self.assertFalse(first["present"])
        reader.preferences(app, enabled=False)
        self.assertRaises(ValueError, reader.form, first)
        reader.preferences(app, enabled=True, from_event=publisher["event"])
        self.assertNotEqual(first["stamp"], read()["stamp"])
        self.assertRaises(ValueError, reader.form, first)
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_search_caption_comes_from_the_exact_operation_and_current_publisher(self):
        f = self.f
        title = "Which rooms are free?"
        f.discovery.return_value = [dict(fixture.TOOL, title=title, version=_VERSION)]
        listing, = f.api(dict(self.app, action="tools"))["items"]
        source = listing["form_source"]
        full = f.api(dict(self.app, action="describe", tool=_NAME, version=_VERSION))["item"]
        self.assertEqual(source, full["form_source"])
        f.discovery.reset_mock()
        self.assertRaises(ValueError, f.api, dict(self.preview, source=source.replace(title, "Another title")))
        self.assertRaises(ValueError, f.api, dict(self.preview, source=source.replace(_VERSION, "d"*64)))
        f.api(dict(self.app, action="preferences", enabled=True), "guest")
        self.assertRaises(ValueError, f.api, dict(self.preview, source=source), "guest")
        review = dict(self.preview, source=source)
        view = f.api(review)
        self.assertEqual(view["title"], title)
        post = dict(review, action="share", mode="form", stamp=view["stamp"], request_id=view["post_id"])
        card = f.api(post)["item"]
        for query in (title, "free", _NAME):
            self.assertEqual(self.worker(reader=True).shared(f.dest, query)["items"][0]["event"], card["event"])
        self.assertNotIn("form_source", card)
        self.assertEqual(card["tool"], _NAME)
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_open_rechecks_source_and_completed_calls_recover_independently(self):
        f = self.f
        event = f.api(self.publish())["item"]["event"]
        reader = self.worker(reader=True)
        profile, = reader.catalog()["items"]
        reader.preferences(profile, enabled=True, from_event=event)
        card, = reader.shared(f.dest)["items"]
        app, tool = reader.form(card)
        key = agent_apps.request_id()
        result = reader.call(app, tool, {"floor": 3}, request_id=key)

        def withdraw(server):
            f.api(dict(self.app, action="preferences", enabled=False))
            return [dict(fixture.TOOL, version=_VERSION)]

        f.discovery.side_effect = withdraw
        self.assertRaises(ValueError, reader.form, card)
        self.assertEqual(reader.call(app, tool, {"floor": 3}, request_id=key), result)
        self.assertRaises(ValueError, reader.call, app, tool, {"floor": 3}, request_id=agent_apps.request_id())
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(reader.receipt(app, key), result)

    def test_pending_request_must_also_allow_its_history(self):
        f = self.f
        author = self.worker()
        app, = author.catalog()["items"]
        author.preferences(app, enabled=True)
        operation = dict(name=_NAME, version=_VERSION)
        pending = f.room.post("@Leo Grey Please send the stock form. Private Canary-928.")["event_id"]
        target = dict(f.dest, root=pending, reply_to=pending)
        self.assertRaises(ValueError, author.preview_form, app, operation, target)
        self.assertEqual(f.room.poll()[0]["id"], pending)
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_presenter_disable_withdraws_even_after_reenable(self):
        f = self.f
        post = self.publish()
        event = f.api(post)["item"]["event"]
        reader = self.worker()
        app, = reader.catalog()["items"]
        reader.preferences(app, enabled=True, from_event=event)
        item, = reader.shared(f.dest)["items"]
        from studio import org_app_chat as chat, org_store as store
        def visible():
            with f.p.db() as db:
                hub=f.service.apps.read()
                rows=chat._stamp_rows(db,store.compact(hub.card_revisions(db)))
                view=chat._View(db,f.p.now,hub,"owner")
                return [row["event"] for row in rows if view.card(row)]
        self.assertEqual(visible(),[event])
        for enabled in (False, True):
            f.api(dict(action="preferences", enabled=enabled, **self.app))
            self.assertEqual(visible(),[])
            self.assertFalse(reader.shared(f.dest)["items"])
            self.assertRaises(ValueError, reader.form, item)
            self.assertRaises(ValueError, f.api, post)
            self.assertRaises(ValueError, f.api, dict(action="preferences", enabled=True,
                                                      from_event=event, **self.app), "guest")
            message = cloud_people.route(f.service, f.guest, "channel-read", {}, f.room.thread)["items"][-1]
            self.assertEqual(message["body"], "Shared an app form.")
            self.assertNotIn("app_card", message)
        view = f.api(self.preview)
        self.assertNotIn("previous", view)
        self.assertNotEqual(view["post_id"], post["request_id"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_refresh_witness_keeps_older_current_form_amid_obsolete_revisions(self):
        from studio import org_app_chat as chat
        from studio.agent_store import digest
        from tests.test_event_replay_scale import instruction_count
        f = self.f
        card = f.api(self.publish())["item"]
        actors = ("owner", f.room.actor)
        with f.p.db() as db:
            sample = db.execute("SELECT * FROM org_app_cards WHERE event=?", (card["event"],)).fetchone()
            def stamps():
                hub = f.service.apps.read()
                return (chat.stamp(db, f.p.now, hub, "owner", None),
                        chat.channel_stamps(db, f.p.now, hub, f.room.actor,
                            [dict(id=f.room.room, joined_after=chat._stay(db, f.room.actor, f.room.room))])[f.room.room])
            def expect(seq, witnesses):
                return tuple(digest([f.service.apps.read().policy(db, f.p.now, actor), seq] + witnesses)
                             for actor in actors)
            expected, small = instruction_count(db, stamps)
            self.assertEqual(expected, expect(sample["seq"], [[[sample["actor"], sample["app"]]]]))
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count = 12000
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(?,'owner','group','Chat',?,?)""", ((base+i+1, chat._FORM_BODY, f.p.now) for i in range(count)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",
                ((base+i+1,sample["thread"]) for i in range(count)))
            db.executemany("INSERT INTO org_app_cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ((base+i+1,sample["actor"],sample["thread"],sample["root"],sample["parent"],sample["app"],
                  "obsolete",sample["source"],sample["checksum"],sample["mode"],sample["updated"],sample["seq"]+i+1)
                 for i in range(count)))
            actual, large = instruction_count(db, stamps)
            self.assertEqual(actual, expected)
            self.assertLess(large, small+6000) # Never project obsolete form witnesses.
            f.entry["revision"] = "replacement"
            f.install()
            self.assertEqual(stamps(), expect(0, []))
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_no_blanket_grant_to_viewer_or_publisher(self):
        f = self.f
        f.entry["access"][f.room.actor] = dict(invoke=["something_else"])
        f.install()
        item = f.api(self.publish())["item"]
        passive, = f.api(dict(action="shared", destination=f.dest), "guest")["items"]
        self.assertEqual(passive["summary"], item["summary"])
        self.assertFalse({"can_enable", "can_fill", "present", "data"} & passive.keys())
        self.assertRaises(ValueError, f.api, dict(action="preferences", enabled=True,
                                                  from_event=item["event"], **self.app), "guest")
        f.entry["access"]["owner"] = dict(invoke=[_NAME])
        f.install()
        f.open()
        self.assertRaises(ValueError, f.api, self.preview)
        self.assertFalse(f.api(dict(action="shared", destination=f.dest))["items"])
        f.entry["access"]["owner"] = dict(fixture.GRANT, revision="new")
        f.install()
        f.open()
        self.assertFalse(f.api(dict(action="shared", destination=f.dest))["items"])
        self.assertTrue(f.api(self.preview)["form"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_exact_card_and_current_operation_required_before_fill(self):
        f = self.f
        owner = f.api(self.publish())["item"]
        reader = self.worker()
        app, = reader.catalog()["items"]
        reader.preferences(app, enabled=True)
        item, = reader.shared(f.dest)["items"]
        for delta in (dict(event=item["event"]+1), dict(version="a"*64), dict(stamp=owner["stamp"]),
                      dict(tool="other"), dict(app="other"), dict(revision="next"), dict(mode="snapshot")):
            self.assertRaises(ValueError, reader.form, dict(item, **delta))
        f.discovery.assert_not_called()
        f.discovery.return_value = [dict(fixture.TOOL, version="a"*64)]
        self.assertRaises(ValueError, reader.form, item)
        f.discovery.assert_called_once()
        f.transport.assert_not_called()

    def test_recheck_audience_and_removed_sender(self):
        f = self.f
        old = self.publish()
        f.room.add(f.room.room, 2, "Jo Green", "jo@example.org")
        self.assertRaises(ValueError, f.api, old)
        f.open("guest")
        view = f.api(self.preview, "guest")
        post = dict(old, stamp=view["stamp"], request_id=view["post_id"])
        item = f.api(post, "guest")["item"]
        self.assertEqual(f.api(dict(action="shared", destination=f.dest))["items"][0]["event"], item["event"])
        f.room.change(f.room.room, 3, action="remove", id=f.room.actor)
        self.assertFalse(f.api(dict(action="shared", destination=f.dest))["items"])
        self.assertRaises((ValueError, PermissionError), f.api, post, "guest")
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_owner_dm_excludes_other_seats_and_does_not_ask_for_work(self):
        f = self.f
        destination = dict(thread="owner:" + f.client.member, root=0)
        card = f.api(self.publish(destination=destination))["item"]
        self.assertEqual(f.client.shared(destination)["items"][0]["event"], card["event"])
        self.assertRaises(ValueError, self.worker(reader=True).shared, destination)
        self.assertFalse(f.room.poll())
        with f.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(org_replies.pending(db, f.p.now))
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_no_receipt_or_poll_confusion(self):
        f = self.f
        post = self.publish()
        for data in (dict(self.preview, arguments={"floor": 4}), dict(post, mode="live"),
                     dict(post, mode="snapshot"), dict(post, request_id=_SOURCE)):
            self.assertRaises(ValueError, f.api, data)
        card = f.api(post)["item"]
        self.assertRaises(ValueError, f.api, dict(action="vote", event=card["event"], stamp=card["stamp"],
                                                  choice=0, request_id=agent_apps.request_id()))
        f.transport.assert_not_called()
        f.api(dict(fixture.CALL, version=_VERSION, **self.app))
        source = dict(self.preview, source=fixture.REQ)
        view = f.api(source)
        self.assertNotIn("form", view)
        self.assertRaises(ValueError, f.api, dict(source, action="share", mode="form", stamp=view["stamp"],
                                                  request_id=view["post_id"]))
        self.assertEqual(len(f.calls), 1)

    def test_printable_granted_reference_only(self):
        f = self.f
        long_name = "a:" + "計"*126
        prefix = "form:" + _VERSION + ":"
        names = [_NAME, long_name, "\t", "    ", "hidden\nfield"]
        f.entry["access"]["owner"] = dict(invoke=names, present=names)
        f.install()
        f.open()
        for ref in (prefix, prefix + long_name + "x", prefix + "not_granted",
                    _SOURCE.replace(_VERSION, "a"*63), _SOURCE.replace(_VERSION, "A"*64),
                    *(prefix + name for name in names[2:])):
            self.assertRaises(ValueError, f.api, dict(self.preview, source=ref))
        self.assertIn(long_name, f.api(dict(self.preview, source=prefix+long_name))["title"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_caption_and_retry_survive_reopening_in_a_human_only_workspace(self):
        from studio import org_app_forms, org_arrivals, org_peer_access, org_store
        from types import SimpleNamespace
        from pathlib import Path
        from tempfile import TemporaryDirectory

        folder = self.enterContext(TemporaryDirectory())
        path = Path(folder) / "human.db"
        seeded_roster.init(path, founder_only=True)
        with org_store.database(path) as db:
            self.assertFalse(org_peer_access.installed(db, "org_arrival_signer"))
            entry = self.f.service.apps.read().items[self.app["app"]]
            access = SimpleNamespace(install=entry, authority=("owner", 1), permits=lambda _: True)
            tool = dict(fixture.TOOL, version=_VERSION, title="Book a desk", present=True)
            org_app_forms.offer(access, org_app_forms.signer(db, access), tool)
        seeded_roster.init(path, founder_only=True)
        with org_store.database(path, write=True) as db:
            org_arrivals.install(db)
            again = dict(tool)
            original = again.pop("form_source")
            org_app_forms.offer(access, org_app_forms.signer(db, access), again)
            self.assertEqual(tool, again)
            self.assertEqual(org_app_forms.parse(db, access, original, False), (_VERSION, _NAME, "Book a desk"))

    def test_builtin_operation_cannot_be_posted_as_external_form(self):
        from studio import app_native
        f = self.f
        native = app_native.Tool(_NAME, "Preview", "Check a revision.", self.fail)
        service = app_native.App("studio.preview", "Preview", "Check a revision.", lambda ctx: [native])
        f.service.apps.native = {service.id: service}
        profile = service.profile()
        source = "form:" + native.describe()["version"] + ":" + _NAME
        attempt = dict(self.preview, app=service.id, revision=profile["revision"], source=source)
        self.assertRaises(ValueError, f.api, attempt)
        self.assertRaises(ValueError, f.client.preview_form, profile, native.describe(), f.dest)
        self.assertTrue(f.api(self.preview)["form"])
        f.discovery.assert_not_called()
        f.transport.assert_not_called()

    def test_guided_private_descriptor_keeps_current_owner_approval(self):
        f = self.f
        f.api(self.publish())
        app, = f.client.catalog()["items"]
        f.client.preferences(app, enabled=True)
        card, = f.client.shared(f.dest)["items"]
        f.room.t.owner(body="Check the shared room form for the third floor.")
        msg, = f.room.poll()
        guided = agent_apps.Client(f.agent, f.p.exchange, owner_dm=msg)
        app, tool = guided.form(card)
        self.assertTrue(tool["approval"])
        self.assertTrue(tool["present"])
        f.transport.assert_not_called()
        receipt = guided.call(app, tool, {"floor": 3}, request_id=agent_apps.request_id())
        self.assertEqual(receipt["state"], "succeeded")
        self.assertEqual(len(f.calls), 1)
