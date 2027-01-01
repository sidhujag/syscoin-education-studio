"""Quote real signed mail with synthetic provider calls, rates and attachments."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_inference as ai, agent_models
from studio.agent import Agent
from tests import test_agent_mail_media as media, test_agent_worker_mail as worker
from tests.borrowed_fixture import setup_fixture
from tests.received_speech_fixture import received, SPEECH
from tests.test_agent_channel_media import post
from tests.test_agent_mail_routing import FAST, CHEAP


class MailPricing(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self, worker.IndependentMail())
        f.place()
        self.files = self.enterContext(media.uploads.Files(lambda: f.p.path))
        self.enterContext(patch.dict(os.environ, TEST_MAIL_PRICE="synthetic-local-fixture-only"))
        self.model = self.enterContext(patch.object(agent_models, "complete",
            return_value=(agent_models.NativeTurn("Amber."), (24, 11))))
        self.select = self.enterContext(patch.object(ai, "choose", wraps=ai.choose))
        self.grant(FAST, 1)
        f.a.prefer(FAST, effort="low")

    def grant(self, route, budget, **changes):
        rate = 20 if route == FAST else 1
        opts = dict(key_env="TEST_MAIL_PRICE", private=True, payer="demo", efforts=["low"], calls=12,
                    budget_micros=budget, input_rate=rate, output_rate=rate, tools=["media_previews"])
        with self.f.a.store(write=True) as db:
            ai.grant(db, self.f.a.actor, route=route, **dict(opts, **changes))

    def step(self, **options):
        self.select.reset_mock()
        return mail.run_one(Agent(self.f.a.path), self.f.p.exchange, automatic=True,
                            mail_tools=True, decide=True, **options)

    def reads(self):
        return [p["data"]["preview"] for p in self.f.p.sent if p["action"] == "poll" and "preview" in p["data"]]

    def bounds(self):
        return [(c.kwargs["input_bound"], c.kwargs["output_limit"])
                for c in self.select.call_args_list if "input_bound" in c.kwargs]

    def unspent(self, **options):
        self.assertEqual(self.step(**options)["state"], "held")
        self.model.assert_not_called()
        self.assertFalse(self.reads())
        self.assertFalse(self.f.runs())

    def held_quote(self, *, direct):
        # The group-only poll also reopens any denied private prefix.
        quotes = self.bounds()
        self.assertEqual(len(quotes), 3 if direct else 2)
        self.assertEqual(quotes, [quotes[0]] * len(quotes))
        return quotes[0]

    def boundary(self, *, direct=False):
        # Start below the price. Recheck the exact same source one micro
        # below the quote, then at the quote, even as the wire schema grows.
        self.unspent()
        quote = self.held_quote(direct=direct)
        cost = (sum(quote) * 20 + 999) // 1000
        # The actor now sees its exact remaining allowance, so a changed
        # number's digit count also changes the real wire size. Converge
        # the current quote without dispatching below it.
        for _ in range(8):
            self.grant(FAST,cost-1)
            self.unspent()
            quote = self.held_quote(direct=direct)
            adjusted=(sum(quote)*20+999)//1000
            self.assertGreaterEqual(adjusted,cost)
            if adjusted!=cost:
                cost=adjusted
                continue
            self.grant(FAST,cost)
            result=self.step()
            if result["state"]=="held":
                self.model.assert_not_called()
                self.assertFalse(self.reads())
                self.assertFalse(self.f.runs())
                quote = self.held_quote(direct=direct)
                adjusted=(sum(quote)*20+999)//1000
                self.assertGreater(adjusted,cost)
                cost=adjusted
                continue
            self.assertEqual(result["state"],"delivered")
            actual_quote=self.bounds()[0]
            self.assertEqual((sum(actual_quote)*20+999)//1000,cost)
            return self.check_envelope(FAST,actual_quote)
        self.fail("The real allowance-aware quote did not converge.")

    def check_envelope(self, route, quote, *,preflight=None):
        call, = self.model.call_args_list
        model, prompt = call.args
        options = call.kwargs
        self.assertEqual((model, options["effort"]), (route, "low"))
        wire = json.dumps([prompt, options["instructions"], options.get("functions") or options["schema"]],
                          ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        actual = len(wire.encode()) + 512 + 4096 * len(options.get("previews", ()))
        self.assertEqual((actual, options["limit"]), quote)
        self.assertEqual(self.bounds(), [*(preflight or [quote]),quote])
        return options

    def test_corrected_request_leaves_last_call_for_current_request(self):
        from studio import agent_mail_context
        for i in range(2):
            held = self.f.owner(body=f"Review report {i}?\n" + "word " * 210)["event_id"]
        older = self.f.owner(body="Use draft A?")["event_id"]
        current = self.f.owner(body="Use draft B?")["event_id"]
        self.unspent()
        # Reserve enough for either short question, including allowance digits.
        cap = min((sum(q)*20+999)//1000 for q in self.bounds()) + 3
        self.grant(FAST, cap, calls=1)
        price = agent_mail_context.price
        edits = []
        self.f.p.sent.clear()

        def amend(db, agent, msg, *args, **kwargs):
            offer = price(db, agent, msg, *args, **kwargs)
            if msg["id"] == held and not edits:
                self.assertFalse(offer["available"])
                edits.append(self.f.owner(body="Withdraw draft A.", reply_to=older, supersedes=older)["event_id"])
            return offer

        with patch.object(agent_mail_context, "price", side_effect=amend):
            result = self.step()
        self.assertEqual(len(edits), 1)
        self.assertEqual((result["state"], result["event"]), ("delivered", current))
        self.model.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"] == "deliver"], [current])

    def test_group_omits_private_guidance_at_the_exact_limit(self):
        # Same payer and effort, but a different provider cannot take the turn.
        with self.f.a.store(write=True) as db:
            ai.grant(db, self.f.a.actor, route="llama:other", private=True, payer="demo", calls=12)
        self.f.group_question()
        self.assertNotIn("Private guidance", self.boundary()["instructions"])

    def test_dm_prices_visible_slots_and_attachment_limits(self):
        event = self.f.owner(body="Compare the builds.")["event_id"]
        self.files.add(event, media._JPEG)
        self.files.add(event, media._VIDEO, slot=2, mime="video/mp4")
        self.files.add(event, b"", slot=3, mime="audio/wav")
        options = self.boundary(direct=True)
        self.assertIn("Private guidance", options["instructions"])
        self.assertIn("audio unavailable", self.model.call_args.args[1])
        self.assertEqual(self.reads(), [0, 2])

    def test_group_media_prices_authorized_memory_without_a_private_lookup(self):
        f = self.f
        agent_arrival.call(f.a, "status", {}, f.p.exchange)
        received(f.a)
        room = f.owner("create_group", title="Build", members=["coordinator", f.member])["group_id"]
        event = post(f, room, "@Leo Grey Check the compiler label.")["event_id"]
        self.files.add(event, media._JPEG)
        self.grant(FAST, 100000)
        self.assertEqual(self.step()["state"], "delivered")
        self.check_envelope(FAST, self.bounds()[0])
        self.assertIn(SPEECH, self.model.call_args.args[1])
        self.assertEqual(self.reads(), [0])
        self.assertFalse(any("recall" in p["data"] for p in f.p.sent))

    def test_unaffordable_page_does_not_repoll_each_request(self):
        from studio.client_dialogue import MAIL_PAGE
        from studio import agent_mail_context
        events = [self.f.owner(body=f"Check shipment {i}?")["event_id"] for i in range(MAIL_PAGE)]
        self.f.p.sent.clear()
        with patch.object(agent_mail_context, "price", wraps=agent_mail_context.price) as prices:
            self.unspent()
        self.assertEqual([c.args[2]["id"] for c in prices.call_args_list], events * 2)
        self.assertEqual(len(self.bounds()), MAIL_PAGE * 2)
        self.assertLess(sum(p["action"] == "poll" for p in self.f.p.sent), MAIL_PAGE)

    def _check_refresh(self, change, route, prepare=None):
        first, second = [self.f.owner(body=f"Check shipment {i}?")["event_id"] for i in (1, 2)]
        if prepare:
            prepare()
        self.f.p.sent.clear()
        polls = 0

        def refresh(packet):
            nonlocal polls
            if packet["action"] == "poll":
                polls += 1
                if polls == 2:
                    change()
            return self.f.p.exchange(packet)

        result = mail.run_one(Agent(self.f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertEqual((result["state"], result["event"]), ("delivered", first))
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[0], route)
        self.grant(FAST, 10000)
        self.assertEqual(self.step()["event"], second)
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"] == "deliver"], [first, second])
        self.assertEqual(self.model.call_count, 2)

    def test_refresh_reconsiders_newly_affordable_alternative(self):
        self.grant(FAST, 80)
        self._check_refresh(lambda: self.grant(CHEAP, 80), CHEAP)

    def test_refresh_reprices_after_standing_approval_is_disabled(self):
        def prepare():
            # Fund the messages without the optional reminder tool, leaving
            # room for the changed digit count in the allowance text.
            self.unspent()
            cap = (sum(self.bounds()[0]) * 20 + 999) // 1000 + 2
            self.grant(FAST, cap)
            self.f.a.continuation(dict(route=FAST, effort="low", steps=2, budget_micros=cap))

        self._check_refresh(lambda: self.f.a.continuation(False), FAST, prepare)

    def test_final_refresh_reprices_earlier_unspent_requests(self):
        # The two long messages stay too large. Removing the optional tool
        # lets the next one fit before the smaller request is selected.
        for i in range(2):
            self.f.owner(body=f"Report {i}?\n" + "word " * 210)
        target = self.f.owner(body="Review?\n" + "word " * 65)["event_id"]
        self.f.owner(body="Next?")
        self.unspent()
        cap = min((sum(q) * 20 + 999) // 1000 for q in self.bounds()) + 9
        self.grant(FAST, cap, calls=1)
        self.f.a.continuation(dict(route=FAST, effort="low", steps=2, budget_micros=cap))
        self.f.p.sent.clear()
        polls = 0

        def refresh(packet):
            nonlocal polls
            if packet["action"] == "poll":
                polls += 1
                if polls == 2:
                    self.model.assert_not_called()
                    self.f.a.continuation(False)
            return self.f.p.exchange(packet)

        result = mail.run_one(Agent(self.f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertEqual((result["state"], result["event"]), ("delivered", target))
        self.model.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"] == "deliver"], [target])

    def test_member_removed_after_first_group_page(self):
        self._withdraw_group(page=1)

    def test_member_removed_after_final_group_page(self):
        self._withdraw_group(page=2)

    def test_member_removed_during_selected_group_check(self):
        self._withdraw_group(page=None)

    def _withdraw_group(self, page):
        f = self.f
        long = "Review report?\n" + "word " * 210
        f.owner(body=long)
        room = f.owner("create_group", title="Build audit", members=["coordinator", f.member])["group_id"]

        def ask(body, revision=1):
            return f.owner("group_message", group_id=room, revision=revision,
                           body="@Leo Grey " + body)["event_id"]

        if page == 2:
            ask(long)
        target = ask("Which build?")
        self.unspent()
        cap = min((sum(q)*20+999)//1000 for q in self.bounds()) + 3
        self.grant(FAST, cap, calls=1)
        pages = 0
        removed = False

        def withdraw():
            nonlocal removed
            self.model.assert_not_called()
            f.owner("remove_group", group_id=room, revision=1, members=[f.member])
            removed = True

        def refresh(packet):
            nonlocal pages
            if packet["action"] == "poll" and page is None and packet["data"].get("event") == target:
                withdraw()
            reply = f.p.exchange(packet)
            if packet["action"] == "poll" and "groups_after" in packet["data"]:
                pages += 1
                if pages == page:
                    withdraw()
            return reply

        result = mail.run_one(Agent(f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertTrue(removed)
        self.assertEqual(result["state"], "held")
        self.model.assert_not_called()
        self.assertFalse(f.runs())
        f.owner("add_group", group_id=room, revision=2, members=[f.member])
        current = ask("Which build?", revision=3)
        self.assertEqual(self.step()["event"], current)
        self.model.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in f.p.sent if p["action"] == "deliver"], [current])

    def test_selected_source_rechecks_earlier_siblings_after_grant_changes(self):
        f = self.f
        first = f.owner(body="Review report A?\n" + "word " * 210)["event_id"]
        second = f.owner(body="Review report B?\n" + "word " * 70)["event_id"]
        _, group = f.group_question()
        self.unspent()
        small, medium, large = sorted({(sum(q)*20+999)//1000 for q in self.bounds()})
        self.assertLess(medium+3, large)
        self.grant(FAST, small+3, calls=1)
        selected = []

        def refresh(packet):
            if packet["action"] == "poll" and set(packet["data"]) == {"event", "source"}:
                self.model.assert_not_called()
                event = packet["data"]["event"]
                selected.append(event)
                if event == group:
                    self.grant(FAST, medium+3, calls=1)
                elif event == second:
                    self.grant(FAST, 10000, calls=1)
            return f.p.exchange(packet)

        result = mail.run_one(Agent(f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertEqual(selected, [group, second, first])
        self.assertEqual((result["state"], result["event"]), ("delivered", first))
        self.model.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in f.p.sent if p["action"] == "deliver"], [first])

    def test_group_refresh_keeps_newly_affordable_owner_request_first(self):
        direct = self.f.owner(body="Check shipment?")["event_id"]
        _, group = self.f.group_question()
        self.unspent()
        cap = (sum(self.bounds()[0]) * 20 + 999) // 1000 + 2
        self.grant(FAST, cap, calls=1)
        self.f.a.continuation(dict(route=FAST, effort="low", steps=2, budget_micros=cap))
        self.f.p.sent.clear()
        changed = False

        def refresh(packet):
            nonlocal changed
            if not changed and packet["action"] == "poll" and "groups_after" in packet["data"]:
                self.model.assert_not_called()
                self.f.a.continuation(False)
                changed = True
            return self.f.p.exchange(packet)

        result = mail.run_one(Agent(self.f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertTrue(changed)
        self.assertEqual((result["state"], result["event"]), ("delivered", direct))
        self.model.assert_called_once()
        self.grant(FAST, 10000)
        self.assertEqual(self.step()["event"], group)
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"] == "deliver"], [direct, group])
        self.assertEqual(self.model.call_count, 2)

    def test_lost_grant_does_not_request_an_unavailable_group_turn(self):
        f = self.f
        f.owner(body="Review report?\n" + "word " * 210)
        _, group = f.group_question()
        self.unspent()
        cap = min((sum(q)*20+999)//1000 for q in self.bounds()) + 3
        self.grant(FAST, cap, calls=1)
        revoked = False

        def refresh(packet):
            nonlocal revoked
            if packet["action"] == "poll":
                self.assertNotEqual(set(packet["data"]), {"event", "source"})
                if not revoked and "groups_after" in packet["data"]:
                    with f.a.store(write=True) as db:
                        ai.revoke(db, f.a.actor, FAST)
                    revoked = True
            return f.p.exchange(packet)

        mail.run_one(Agent(f.a.path), refresh, automatic=True, mail_tools=True, decide=True)
        self.assertTrue(revoked)
        self.model.assert_not_called()
        self.assertFalse(f.runs())
        self.grant(FAST, cap, calls=1)
        self.assertEqual(self.step()["event"], group)
        self.model.assert_called_once()

    def test_refresh_reconsiders_expired_payer_usage(self):
        from studio import agent_local, agent_mail_context
        self.grant(FAST, 10000, calls=1)
        self.f.owner(body="Check yesterday's delivery.")
        self.assertEqual(self.step()["state"], "delivered")
        self.model.reset_mock()
        expiry = self.f.runs()[0]["ended"] + 86400
        clock = self.enterContext(patch.object(agent_local, "now", return_value=expiry - 1))

        def expire():
            clock.return_value = expiry

        # Expire the prior charge between the initial refusal and recheck.
        price = agent_mail_context.price
        def crossing(*args, **kwargs):
            result = price(*args, **kwargs)
            if quoted.call_count == 1:
                expire()
            return result

        with patch.object(agent_mail_context, "price", side_effect=crossing) as quoted:
            self._check_refresh(expire, FAST)

    def test_cheaper_preview_route_only_before_an_attempt_and_without_an_override(self):
        event = self.f.owner(body="Read this label.")["event_id"]
        self.files.add(event, media._JPEG)
        self.unspent()
        quote = self.held_quote(direct=True)
        budget = (sum(quote) * 20 + 999) // 1000 - 1
        self.grant(FAST, budget)
        self.grant(CHEAP, budget)
        self.unspent(route=FAST)
        self.model.side_effect = TimeoutError
        self.assertEqual(self.step()["state"], "unknown")
        first,selected,actual=self.bounds()
        self.assertEqual(selected,actual)
        self.check_envelope(CHEAP,actual,preflight=[first,selected])
        self.grant(FAST, 100000)
        self.assertEqual(self.step()["state"], "unknown")
        self.model.assert_called_once()
        self.assertEqual(self.reads(), [0])

    def test_incompatible_alternatives_leave_media_pending_and_text_can_proceed(self):
        photo = self.f.owner(body="Read this label.")["event_id"]
        self.files.add(photo, media._JPEG)
        self.grant(FAST, 60)
        for changes in (dict(payer="other"), dict(efforts=["high"]), dict(calls=15), dict(tools=[])):
            with self.subTest(changes=changes):
                self.grant(CHEAP, 60, **changes)
                self.unspent()
        self.f.a.prefer(FAST, effort="low", policy="economy")
        text = self.f.owner(body="What is the next release?")["event_id"]
        self.assertEqual(self.step()["event"], text)
        self.model.assert_called_once()
        self.assertFalse(self.reads())
        self.grant(CHEAP, 60)
        self.assertEqual(self.step()["event"], photo)
        self.assertEqual(self.reads(), [0])
        self.assertEqual([p["data"]["event"] for p in self.f.p.sent if p["action"] == "deliver"], [text, photo])
