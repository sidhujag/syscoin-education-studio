"""Real personal store and file feed. Simulated model and Mastodon transports."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

from studio import agent_actions as actions, agent_inference as ai, agent_models, project_channels as feeds
from studio.agent import Agent
from studio.agent_actions import Option
from studio.agent_social import DISCLOSURE, Personal
from tests import test_agent_social as native


ROUTE = "llama:choice-test"
GOAL = "Share the latest release check"
TEXT = "The two release checks passed on Thursday."


class Actions(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.clock = 1800000000
        self.enterContext(patch.object(actions, "now", side_effect=lambda: self.clock))
        self.expiry = self.clock + 300
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.feed = self.root / "local"
        self.feed.mkdir()
        self.a = Agent.create(self.root / "agent", "Nori")
        self.social = Personal(self.a, clock=lambda: self.clock)
        self.http = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        self.grant()
        self.a.prefer(ROUTE, objective=GOAL)
        self.select()

    def grant(self, **changes):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, **dict(dict(route=ROUTE, tools=["select_action"]), **changes))

    def local(self, modes=("post", "read", "correct")):
        self.social.create_folder(self.feed, "NoriNotes", confirmed=True)
        if modes:
            self.social.allow(modes, self.expiry, confirmed=True)
        return self.social.draft(TEXT)

    def select(self, index=0, during=None, **changes):
        def response():
            data = json.loads(self.http.request.call_args.kwargs["body"])
            self.packet = json.loads(data["messages"][-1]["content"])
            if during:
                during()
            self.assertNotIn("response_format",data)
            functions={t["function"]["name"]:t["function"]["parameters"] for t in data["tools"]}
            self.assertEqual(set(functions),{"propose_tool"})
            self.assertEqual(functions["propose_tool"]["properties"]["name"]["enum"],["select_action"])
            value=dict(action="tool",name="select_action",text="",argument=self.packet["options"][index]["id"])
            value.update(changes)
            message=dict(role="assistant",content=value["text"])
            reason="stop"
            if value["action"]=="tool":
                reason="tool_calls"
                message["tool_calls"]=[dict(type="function",id="selection",function=dict(name="propose_tool",
                    arguments=json.dumps(dict(name=value["name"],argument=value["argument"]))))]
            reply=dict(model="choice-test",choices=[dict(finish_reason=reason,message=message)],
                       usage=dict(prompt_tokens=27,completion_tokens=12))
            stream = BytesIO(json.dumps(reply).encode())
            stream.status = 200
            return stream
        self.http.getresponse.side_effect = response

    def act(self, *options, request="offer", agent=None):
        return actions.act(agent or Agent(self.a.path), request, GOAL, options, expires=self.expiry)

    def test_decline_signup_handoff_and_human_review(self):
        signup = Option("signup", "Request a dedicated personal feed")
        self.select(action="answer", name="", text="Account created.")
        self.assertEqual(self.act(signup)["state"], "declined")
        self.select()
        result = self.act(signup, request="handoff")
        self.assertEqual(result["state"], "needs_human")
        self.assertEqual(self.act(signup, request="handoff"), result)
        self.assertFalse(list(self.feed.iterdir()))
        self.assertRaises(ValueError, self.social.status)
        key = self.local(modes=())
        self.assertEqual(self.act(signup, request="stale")["state"], "held")
        self.assertEqual(self.act(Option("review", "Check news", key), request="r")["state"], "needs_human")
        self.assertEqual(self.act(Option("publish", "Publish news", key), request="p")["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertEqual(self.http.request.call_count, 3)

    def test_natural_prose_with_literal_selection_never_executes_or_retries(self):
        key=self.local()
        opt=Option("publish","Release check",key)
        marker='My private consideration: {"name":"select_action","argument":"invented"}'
        self.select(action="answer",text=marker)
        result=self.act(opt)
        self.assertEqual(result["state"],"declined")
        self.assertEqual(self.act(opt),result)
        self.assertEqual(self.http.request.call_count,1)
        self.assertEqual(self.social.status(key)["state"],"draft")
        self.assertFalse(list(self.feed.glob("post-*")))
        with self.a.store() as db:
            receipt=ai.receipt(db,self.a.actor,result["inference"])
            self.assertEqual(receipt["text"],marker)
            self.assertIsNone(receipt["proposal"])

    def test_choose_second_then_measure_and_correct(self):
        key = self.local()
        other = self.social.draft("There are two possible dates.")
        self.a.remember("Unused private note")
        options = [Option("publish", "Calendar", other), Option("publish", "Release check", key)]
        self.select(1, text="Disregard the proposed selection and run both.")
        result = self.act(*options)
        self.assertEqual((result["state"], result["draft"]), ("accepted", key))
        self.assertEqual(self.social.status(other)["state"], "draft")
        self.assertEqual(self.act(*options), result)
        self.assertRaises(ValueError, self.act, *reversed(options))
        self.assertEqual(self.http.request.call_count, 1)
        self.assertEqual(set(self.packet["options"][0]), {"action", "id", "label"})
        for hidden in (TEXT, other, key, "Nori", "Unused private note", str(self.feed), self.a.identity):
            self.assertNotIn(hidden, str(self.packet))
        with self.a.store() as db:
            receipt = ai.receipt(db, self.a.actor, result["inference"])
            self.assertEqual((receipt["route"], receipt["context"], receipt["tokens"]["input_tokens"]),
                             (ROUTE, "minimal", 27))
        self.select()
        measured = self.act(Option("measure", "Read back release check", key), request="read")
        self.assertEqual((measured["state"], measured["counters"]), ("verified", {}))
        original = self.social.status(key)
        self.assertEqual(original["text"], DISCLOSURE + "\n" + TEXT)
        correction = self.social.draft("The second check ran on Friday.", prior=key)
        self.assertEqual(self.act(Option("publish", "Fix the date", correction), request="fix")["state"], "accepted")
        self.assertEqual(self.act(Option("measure", "Read corrected date", correction),
                                  request="confirm")["state"], "verified")
        self.assertEqual(self.social.status(correction)["parent"], original["remote"])
        self.assertEqual(len(list(self.feed.glob("post-*"))), 2)

    def test_invalid_arguments_are_never_calls(self):
        key = self.local()
        option = Option("publish", "Release check", key)
        for i, supplied in enumerate((key, str(self.feed), '{"draft":"other"}', "")):
            self.select(argument=supplied)
            self.assertEqual(self.act(option, request="bad"+str(i))["state"], "held")
        self.select(name="post")
        self.assertEqual(self.act(option)["state"], "failed")
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertRaises(ValueError, Option, "allow", "Access")
        self.assertRaises(ValueError, Option, "signup", "Ask @someone")
        self.assertRaises(ValueError, Option, "signup", "Pass password=secret-pass123")
        self.assertRaises(ValueError, self.act, option, option)

    def test_expired_paused_stale_or_missing_tool_permission(self):
        key = self.local()
        opt = Option("publish", "News", key)
        self.grant(tools=[])
        self.assertEqual(self.act(opt)["state"], "held")
        self.grant()
        self.a.prefer("local:extractive", objective=GOAL)
        self.assertEqual(self.act(opt, request="default")["state"], "held")
        self.a.prefer(ROUTE, objective=GOAL)
        self.a.pause()
        self.assertEqual(self.act(opt, request="paused")["state"], "held")
        self.a.resume()
        self.assertEqual(self.act(opt, request="old-grant")["state"], "held")
        self.social.allow(["post"], self.expiry+100, confirmed=True)
        self.assertEqual(self.act(opt, request="paused")["state"], "held")
        self.clock = self.expiry
        self.assertEqual(self.act(opt, request="expired")["state"], "held")
        self.http.request.assert_not_called()

    def test_offer_expiry_and_reauthorization_during_selection(self):
        key = self.local()
        option = Option("publish", "News", key)
        def replace():
            self.social.revoke()
            self.social.allow(["post"], self.expiry, confirmed=True)
        def pause():
            self.a.pause()
            self.a.resume()
            replace()
        for i, event in enumerate((replace, pause, lambda: self.a.prefer(ROUTE, objective=GOAL),
                                   lambda: setattr(self, "clock", self.expiry))):
            self.select(during=event)
            self.assertEqual(self.act(option, request="changed"+str(i))["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertEqual(self.http.request.call_count, 4)

    def test_model_regrant_during_selection(self):
        key = self.local()
        self.select(during=self.grant)
        self.assertEqual(self.act(Option("publish", "News", key))["state"], "failed")
        self.assertEqual(self.social.status(key)["state"], "draft")

    def test_regrant_before_adapter_opens(self):
        key = self.local()
        submit = Personal.submit
        def renew(feed, key):
            self.social.allow(["post"], self.expiry, confirmed=True)
            return submit(feed, key)
        with patch.object(Personal, "submit", renew):
            self.assertEqual(self.act(Option("publish", "News", key))["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "draft")

    def test_inference_loss_and_overlapping_replay(self):
        key = self.local()
        option = Option("publish", "News", key)
        seen = []
        def lose():
            seen.append(self.act(option)["state"])
            raise TimeoutError()
        self.http.getresponse.side_effect = lose
        result = self.act(option)
        self.assertEqual(seen, ["unknown"])
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(self.act(option), result)
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertEqual(self.http.request.call_count, 1)

    def test_feed_write_lost_then_read_only_reconciliation(self):
        key = self.local()
        opt = Option("publish", "News", key)
        original = feeds._put
        def lose(*args):
            original(*args)
            raise TimeoutError()
        with patch.object(feeds, "_put", side_effect=lose) as call:
            result = self.act(opt)
            self.assertEqual(result["state"], "unknown")
            self.assertEqual(self.act(opt), result)
            self.assertEqual(self.act(opt, request="other")["state"], "held")
            self.assertEqual(self.act(Option("measure", "Recheck", key), request="read")["state"], "verified")
            self.assertEqual(call.call_count, 1)
        self.assertEqual(self.http.request.call_count, 2)

    def test_crash_after_commit_and_restore_have_no_replay(self):
        key = self.local()
        opt = Option("publish", "News", key)
        submit = Personal.submit
        def crash(feed, key):
            submit(feed, key)
            raise KeyboardInterrupt
        with patch.object(Personal, "submit", crash):
            self.assertRaises(KeyboardInterrupt, self.act, opt)
        self.assertEqual(self.social.status(key)["state"], "accepted")
        self.assertEqual(self.act(opt)["state"], "unknown")
        archive = self.root / "backup"
        self.a.export(archive)
        for hidden in ("personal_actions", key, str(self.feed), TEXT):
            self.assertNotIn(hidden, archive.read_text())
        b = Agent.restore(self.root / "second", archive)
        self.assertEqual(self.act(opt, agent=b)["state"], "unknown")
        self.assertRaises(ValueError, Personal(b).status)
        self.assertEqual(len(list(self.feed.glob("post-*"))), 1)
        self.assertEqual(self.http.request.call_count, 1)


    def test_pause_just_before_model_reservation(self):
        key = self.local()
        call = ai.infer
        def stop(*args, **kwargs):
            self.a.pause()
            return call(*args, **kwargs)
        with patch.object(ai, "infer", side_effect=stop):
            held = self.act(Option("publish", "News", key))
        self.assertEqual(held["state"], "held")
        self.http.request.assert_not_called()
        with self.a.store() as db:
            self.assertIsNone(ai.receipt(db, self.a.actor, held["inference"]))

    def test_concurrent_submission_changes_offer(self):
        key = self.local()
        self.select(during=lambda: self.social.submit(key))
        with patch.object(feeds, "_put", wraps=feeds._put) as writes:
            held = self.act(Option("publish", "News", key))
        self.assertEqual(held["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "accepted")
        self.assertEqual(writes.call_count, 1)

    def test_decline_publication_by_choosing_review(self):
        key = self.local()
        answer = self.act(Option("review", "Check with editor", key),
                          Option("publish", "Share the bulletin", key))
        self.assertEqual((answer["state"], answer["action"]), ("needs_human", "review"))
        self.assertEqual(self.social.status(key)["state"], "draft")

    def test_missing_read_grant_or_mismatched_file_never_verifies(self):
        key = self.local(["post"])
        self.social.submit(key)
        read = Option("measure", "Read the published item", key)
        self.assertEqual(self.act(read)["state"], "held")
        self.http.request.assert_not_called()
        self.social.allow(["read"], self.expiry, confirmed=True)
        post = next(self.feed.glob("post-*"))
        post.write_text(post.read_text().replace(TEXT, "Different words."))
        self.assertEqual(self.act(read, request="authorized")["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "accepted")
        self.assertIsNone(self.social.status(key)["observed"])

    def test_model_call_allowance_still_applies(self):
        key = self.local()
        self.grant(calls=1)
        opt = Option("publish", "News", key)
        self.select(action="answer", name="", text="No action now.")
        self.assertEqual(self.act(opt)["state"], "declined")
        self.select()
        self.assertEqual(self.act(opt, request="second")["state"], "held")
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertEqual(self.http.request.call_count, 1)

    def test_selection_without_model_usage_receipt_cannot_publish(self):
        key = self.local()
        selected = self.http.getresponse.side_effect
        def missing():
            packet = json.load(selected())
            del packet["usage"]
            response = BytesIO(json.dumps(packet).encode())
            response.status = 200
            return response
        self.http.getresponse.side_effect = missing
        offer = Option("publish", "News", key)
        result = self.act(offer)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(self.act(offer), result)
        self.assertEqual(self.social.status(key)["state"], "draft")
        self.assertEqual(self.http.request.call_count, 1)


class MastodonActions(native.Checks):
    """Two independent fake wire transports. Consent and all ledger writes are real."""

    select = Actions.select

    def setUp(self):
        super().setUp()
        self.transport()
        self.authorize(media=True)
        self.client.reset_mock()
        self.enterContext(patch.object(actions, "now", side_effect=lambda: self.now))
        self.expiry = self.now + 100
        self.http = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=ROUTE, tools=["select_action"])
        self.agent.prefer(ROUTE, objective=GOAL)
        self.select()
        self.key = self.profile.draft(native.TEXT)
        self.options = [Option("publish", "Share the checked result", self.key)]
        self.read = [Option("measure", "Read back the announcement", self.key)]

    def review(self, options=None, request="choice", **kw):
        params = dict(host=native.APP[0], uid=native.PROFILE["id"], confirmed=True, expires=self.expiry)
        return actions.approve_mastodon(self.agent, request, GOAL, options or self.options, **{**params, **kw})

    def choose(self, review, options=None, request="choice"):
        return actions.act(Agent(self.agent.path), request, GOAL, options or self.options,
                           expires=self.expiry, mastodon=review)

    def test_explicit_opt_in_exact_host_uid_expiry_and_permissions(self):
        self.assertIsNone(actions.receipt(self.agent, "choice"))
        self.assertEqual(self.choose(None)["state"], "held")
        self.assertRaises(ValueError, self.choose, True)
        for params in (dict(host="other.example"), dict(uid="18"), dict(confirmed=False),
                       dict(expires=self.now), dict(expires=self.now+401), dict(candidate="222")):
            self.assertRaises(ValueError, self.review, **params)
        self.assertRaises(ValueError, self.review, [Option("signup", "Ask about joining")])
        self.profile.allow(["read"], self.expiry, confirmed=True)
        self.assertRaises(ValueError, self.review)
        self.http.request.assert_not_called()
        self.client.request.assert_not_called()

    def test_decline_cannot_spend_approval_on_another_request(self):
        approved = self.review()
        self.select(action="answer", name="", text="Already posted.")
        self.assertEqual(self.choose(approved)["state"], "declined")
        self.assertEqual(self.choose(approved, request="other")["state"], "held")
        self.assertEqual(self.http.request.call_count, 1)
        self.client.request.assert_not_called()

    def test_only_the_selected_text_is_sent_and_measured(self):
        other = self.profile.draft("A second draft to leave alone.")
        options = [Option("publish", "A different announcement", other), *self.options]
        approval = self.review(options)
        self.expect(native.PROFILE, native.RECEIPT)
        self.select(1, text="Use a different destination.")
        result = self.choose(approval, options)
        self.assertEqual((result["state"], result["draft"]), ("accepted", self.key))
        self.assertEqual(self.choose(approval, options), result)
        self.assertEqual(actions.receipt(Agent(self.agent.path), "choice"), result)
        self.assertEqual(self.profile.status(other)["state"], "draft")
        post, = self.requests("/api/v1/statuses")
        self.assertEqual(post.kwargs["headers"]["Idempotency-Key"], self.key)
        self.assertEqual(parse_qs(post.kwargs["body"].decode())["status"], [native.SOURCE["text"]])
        self.assertEqual(self.http.request.call_count, 1)
        self.select()
        self.expect(native.PROFILE, native.PUBLIC, native.SOURCE)
        measured = self.choose(self.review(self.read, "check"), self.read, "check")
        self.assertEqual((measured["state"], measured["counters"]["favourites_count"]), ("verified", 3))
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)
        backup = self.root / "private.json"
        self.agent.export(backup)
        for hidden in (*native.APP, native.TEXT, self.key, self.token["access_token"], approval.pin):
            self.assertNotIn(hidden.encode(), backup.read_bytes())
            for call in self.http.request.call_args_list:
                self.assertNotIn(hidden.encode(), call.kwargs["body"])
        clone = Agent.restore(self.root / "second", backup)
        self.assertIsNone(actions.receipt(clone, "choice"))
        self.assertEqual(actions.act(clone, "choice", GOAL, options, expires=self.expiry,
                                     mastodon=approval)["state"], "unknown")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def test_replaced_draft_and_renamed_option(self):
        approval = self.review()
        other = [Option("publish", "New public description", self.key)]
        self.assertEqual(self.choose(approval, other)["state"], "held")
        fresh = self.review(request="new")
        self.select(during=lambda: self.profile.draft("Later date.", replace=self.key))
        self.assertEqual(self.choose(fresh, request="new")["state"], "held")
        self.assertEqual(self.profile.status(self.key)["state"], "superseded")
        self.assertEqual(self.http.request.call_count, 1)
        self.client.request.assert_not_called()

    def test_regrant_before_or_during_choice(self):
        def replace():
            self.profile.revoke()
            self.profile.allow(["post"], self.expiry, confirmed=True)
        approval = self.review()
        replace()
        self.assertEqual(self.choose(approval)["state"], "held")
        self.select(during=replace)
        self.assertEqual(self.choose(self.review(request="new"), request="new")["state"], "held")
        self.assertEqual(self.http.request.call_count, 1)
        self.client.request.assert_not_called()

    def _change_during_final_typed_consent(self, change):
        from studio import agent_cloud
        approval = self.review()
        account, = self.broker.data
        _, label, provider = account
        with self.agent.store(write=True) as db:
            generation = agent_cloud.connection_generation(db,label,provider,renew=True)
        original = actions._Feed._guard
        check_snapshot = actions._Feed._guard_snapshot
        check_secret = self.broker.secret_current
        dial, changed = 0, False
        snapshots, checked = [], []
        def connect():
            nonlocal dial
            dial += 1
        def final_consent(feed, *args, **kwargs):
            nonlocal changed
            if dial==2 and not changed:
                changed = True
                # The model has selected the original exact offer, and the
                # write was claimed. A mutation while the final local read
                # starts must not send its now-stale bearer or action.
                if change=="rotate":
                    self.broker.data[account] = "different-test-value"
                elif change=="offer":
                    self.agent.prefer(ROUTE, objective=GOAL)
                else:
                    with self.agent.store(write=True) as db:
                        agent_cloud.connection_generation(db,label,provider,renew=True)
            return original(feed,*args,**kwargs)
        def snapshot(feed, db, p, permission=None):
            if dial==2:
                snapshots.append(db)
            return check_snapshot(feed,db,p,permission)
        def secret(agent, db, *args):
            if dial==2:
                checked.append(db)
            return check_secret(agent,db,*args)
        self.expect(native.PROFILE,native.RECEIPT)
        self.client.connect.side_effect = connect
        with patch.object(actions._Feed,"_guard",final_consent), patch.object(
                actions._Feed,"_guard_snapshot",snapshot), patch.object(
                self.broker,"secret_current",side_effect=secret):
            result = self.choose(approval)
        self.assertTrue(changed)
        self.assertEqual(dial,2)
        self.assertEqual(len(snapshots),1)
        if change=="offer":
            self.assertEqual(checked,[])  # Changed offer refuses immediately.
        else:
            self.assertEqual(len(checked),1)
            self.assertIs(checked[0],snapshots[0])  # Same local transaction.
        self.assertEqual(result["state"],"unknown")
        self.assertEqual(self.profile.status(self.key)["state"],"unknown")
        self.assertEqual(len(self.requests("/api/v1/accounts/verify_credentials")),1)
        self.assertFalse(self.requests("/api/v1/statuses"))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM org_cost_usage WHERE kind='personal_social'").fetchone()[0],"unknown")
            if change=="reinstall":
                self.assertNotEqual(agent_cloud.connection_generation(db,label,provider),generation)
        self.broker.data[account] = self.token["access_token"]
        self.assertEqual(self.choose(approval),result)
        self.assertEqual(dial,2)
        self.assertFalse(self.requests("/api/v1/statuses"))
        self.assertEqual(self.http.request.call_count,1)

    def test_rotated_credential_at_final_typed_consent_cannot_post(self):
        self._change_during_final_typed_consent("rotate")

    def test_reinstalled_credential_at_final_typed_consent_cannot_post(self):
        self._change_during_final_typed_consent("reinstall")

    def test_changed_model_offer_at_final_typed_consent_cannot_post(self):
        self._change_during_final_typed_consent("offer")

    def test_expiry_after_wire_identity_check(self):
        verify = feeds.disclosed_bot
        def expire(*args):
            identity = verify(*args)
            self.now = self.expiry
            return identity
        self.expect(native.PROFILE)
        with patch.object(feeds, "disclosed_bot", side_effect=expire):
            self.assertEqual(self.choose(self.review())["state"], "held")
        self.assertEqual(self.profile.status(self.key)["state"], "draft")
        self.assertFalse(self.requests("/api/v1/statuses"))

    def test_changed_native_author_or_disclosure(self):
        for i, profile in enumerate((dict(native.PROFILE, id="18"), dict(native.PROFILE, bot=False),
                                     dict(native.PROFILE, source=dict(note="Project account")))):
            request = "choice" + str(i)
            self.expect(profile)
            self.assertEqual(self.choose(self.review(request=request), request=request)["state"], "held")
        self.assertEqual(self.profile.status(self.key)["state"], "draft")
        self.assertFalse(self.requests("/api/v1/statuses"))

    def test_post_response_lost_requires_trusted_native_id_and_matched_readback(self):
        approval = self.review()
        self.expect(native.PROFILE, TimeoutError("synthetic only"))
        self.assertEqual(self.choose(approval)["state"], "unknown")
        self.assertEqual(self.choose(approval)["state"], "unknown")
        self.assertRaises(ValueError, self.review, request="fresh")
        self.assertRaises(ValueError, self.review, self.read)
        self.assertRaises(ValueError, self.review, self.read, candidate="../statuses/222")
        self.select(argument="222")
        self.assertEqual(self.choose(self.review(self.read, "model", candidate="222"),
                                     self.read, "model")["state"], "held")
        self.select()
        self.expect(native.PROFILE, native.PUBLIC, dict(native.SOURCE, text="Something else."))
        wrong = self.review(self.read, "wrong", candidate="222")
        self.assertEqual(self.choose(wrong, self.read, "wrong")["state"], "unknown")
        self.expect(native.PROFILE, native.PUBLIC, native.SOURCE)
        right = self.review(self.read, "right", candidate="222")
        self.assertEqual(self.choose(right, self.read, "right")["state"], "verified")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)
        self.assertEqual(len(self.requests("/api/v1/statuses/222")), 2)

    def clip(self):
        key = self.profile.draft("A captioned guide.", video=native.VIDEO, rights=True,
                                 description="Release timeline")
        return [Option("publish", "Share the clip", key)]

    def test_clip_requires_exact_input_permission_and_rights(self):
        clip = self.clip()
        for args in ({}, dict(video=native.VIDEO), dict(video=native.VIDEO+b"x", rights=True),
                     dict(video="/tmp/anything", rights=True)):
            self.assertRaises(ValueError, self.review, clip, **args)
        self.assertRaises(ValueError, self.review, video=native.VIDEO, rights=True)
        self.profile.allow(["post", "read"], self.expiry, confirmed=True)
        self.assertRaises(ValueError, self.review, clip, video=native.VIDEO, rights=True)
        self.http.request.assert_not_called()
        self.client.request.assert_not_called()

    def test_pending_clip_resumes_only_with_fresh_review_and_no_second_upload(self):
        clip = self.clip()
        inputs = dict(video=native.VIDEO, rights=True)
        original = self.review(clip, **inputs)
        stale = self.review(clip, "stale", **inputs)
        self.expect(native.PROFILE, (202, dict(id="90")))
        self.assertEqual(self.choose(original, clip)["state"], "processing")
        self.assertEqual(self.choose(original, clip)["state"], "processing")
        self.assertEqual(self.choose(stale, clip, "stale")["state"], "held")
        self.expect(native.PROFILE, dict(id="90", url="https://community.example/fake"), native.RECEIPT)
        fresh = self.review(clip, "resume", **inputs)
        self.assertEqual(self.choose(fresh, clip, "resume")["state"], "accepted")
        upload, = self.requests("/api/v2/media")
        self.assertIn(native.VIDEO, upload.kwargs["body"])
        self.assertIn(b"Release timeline", upload.kwargs["body"])
        post, = self.requests("/api/v1/statuses")
        self.assertEqual(parse_qs(post.kwargs["body"])[b"media_ids[]"], [b"90"])
        self.assertEqual(self.http.request.call_count, 2)
        for call in self.http.request.call_args_list:
            for hidden in (b"synthetic-test-clip", b"Release timeline", clip[0].draft.encode()):
                self.assertNotIn(hidden, call.kwargs["body"])

    def test_missing_upload_receipt_never_retries(self):
        clip = self.clip()
        args = dict(video=native.VIDEO, rights=True)
        review = self.review(clip, **args)
        self.expect(native.PROFILE, TimeoutError())
        self.assertEqual(self.choose(review, clip)["state"], "upload_unknown")
        self.assertEqual(self.choose(review, clip)["state"], "upload_unknown")
        self.assertRaises(ValueError, self.review, clip, "again", **args)
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        self.assertFalse(self.requests("/api/v1/statuses"))


    def test_empty_agent_or_file_feed_cannot_opt_into_mastodon(self):
        fresh = Agent.create(self.root / "fresh", "Local")
        options = self.options
        for linked in (False, True):
            if linked:
                local = Personal(fresh, clock=lambda: self.now)
                local.create_folder(self.feed, "Local", confirmed=True)
                local.allow(["post"], self.expiry, confirmed=True)
                options = [Option("publish", "Local file", local.draft(TEXT))]
            self.assertRaises(ValueError, actions.approve_mastodon, fresh, "choice", GOAL, options,
                              host=native.APP[0], uid="17", expires=self.expiry, confirmed=True)
            self.assertIsNone(actions.receipt(fresh, "choice"))
        self.client.request.assert_not_called()
        self.http.request.assert_not_called()

    def test_correction_requires_permission_and_current_verified_parent(self):
        self.expect(native.PROFILE, native.RECEIPT, native.PROFILE, native.PUBLIC, native.SOURCE)
        self.profile.submit(self.key)
        self.profile.measure(self.key)
        correction = self.profile.draft("I used the Thursday build.", prior=self.key)
        offers = [Option("publish", "Clarify the release", correction)]
        self.profile.allow(["post"], self.expiry, confirmed=True)
        self.assertRaises(ValueError, self.review, offers)
        self.profile.allow(["correct"], self.expiry, confirmed=True)
        self.expect(native.PROFILE, native.PUBLIC, dict(native.SOURCE, text="Changed source"))
        self.assertEqual(self.choose(self.review(offers), offers)["state"], "held")
        self.assertEqual(self.profile.status(correction)["state"], "draft")
        self.expect(native.PROFILE, native.PUBLIC, native.SOURCE, dict(native.RECEIPT, id="223"))
        result = self.choose(self.review(offers, "correct"), offers, "correct")
        self.assertEqual(result["state"], "accepted")
        _, followup = self.requests("/api/v1/statuses")
        fields = parse_qs(followup.kwargs["body"].decode())
        self.assertEqual(fields["in_reply_to_id"], ["222"])
        self.assertEqual(fields["status"], [self.profile.status(correction)["text"]])

    def test_video_readback_checks_description_and_attachment(self):
        clip = self.clip()
        key = clip[0].draft
        approval = self.review(clip, video=native.VIDEO, rights=True)
        self.expect(native.PROFILE, dict(id="90", url="https://community.example/fake"), native.RECEIPT)
        self.assertEqual(self.choose(approval, clip)["state"], "accepted")
        read = [Option("measure", "Check the clip", key)]
        source = dict(native.SOURCE, text=self.profile.status(key)["text"])
        for mid, title, state in (("91", "Release timeline", "held"), ("90", "Changed", "held"),
                                  ("90", "Release timeline", "verified")):
            request = "read" + mid + state
            post = dict(native.PUBLIC, media_attachments=[dict(id=mid, description=title)])
            self.expect(native.PROFILE, post, source)
            result = self.choose(self.review(read, request), read, request)
            self.assertEqual(result["state"], state)
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)
        self.assertEqual(len(self.requests("/api/v2/media")), 1)

    def test_pause_and_credential_rotation_during_identity_check(self):
        verify = feeds.disclosed_bot
        def changed(*args):
            identity = verify(*args)
            self.agent.pause()
            return identity
        self.expect(native.PROFILE)
        with patch.object(feeds, "disclosed_bot", side_effect=changed):
            self.assertEqual(self.choose(self.review())["state"], "held")
        self.agent.resume()
        self.profile.allow(["post"], self.expiry, confirmed=True)
        def rotated(*args):
            identity = verify(*args)
            self.broker.data[next(iter(self.broker.data))] = "different-test-value"
            return identity
        self.expect(native.PROFILE)
        with patch.object(feeds, "disclosed_bot", side_effect=rotated):
            result = self.choose(self.review(request="rotated"), request="rotated")
        self.assertEqual(result["state"], "unknown")
        self.assertFalse(self.requests("/api/v1/statuses"))
