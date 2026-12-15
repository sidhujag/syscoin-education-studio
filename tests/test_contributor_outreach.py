"""Named editorial bylines, frozen outreach and scoped learning, entirely offline."""
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from studio import channel_profiles as profiles, outreach, triage
from studio.__main__ import Handler
from tests import test_outreach as fixtures


def author(**changes):
    return {"id": uuid4().hex, "name": "Copper Lens", "version": 0,
            "voice": "Begin with a prediction about a familiar puzzle.", "audience": "curious readers",
            "channels": ["x", "reddit"], "series": "Guess the result", "learn": True, **changes}


def assignment(profile, run, *channels):
    return {"run_id": run, "channels": list(channels or ("x",)),
            "contributor_id": profile["id"], "contributor_version": profile["version"]}


class ContributorOutreach(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.fixture = fixtures.OutreachTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.swarm = self.fixture.swarm

    def api(self, path, data=None, *, unlocked=False):
        # Exercise request parsing and status mapping in memory, without a server or worker.
        handler = Mock(path=path, app=Mock(swarm=self.swarm))
        handler.can_access_private.return_value = unlocked
        handler.is_owner.return_value = False
        handler.browser_cookies.return_value = (None, None)
        handler.app.owner_sessions.expiry.return_value = 4567890123 if unlocked else None
        if data is None:
            Handler.do_GET(handler)
        else:
            body = json.dumps(data).encode()
            handler.headers = Message()
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Content-Length"] = str(len(body))
            handler.rfile = BytesIO(body)
            Handler.do_POST(handler)
        handler.json.assert_called_once()
        return handler.json.call_args.args

    def save(self, profile=None, **changes):
        fields = ("id", "name", "version", "voice", "audience", "channels", "series", "learn")
        data = author() if profile is None else {k: profile[k] for k in fields}
        return profiles.save_contributor(self.swarm, {**data, **changes})["contributor"]

    def current(self, profile):
        return next(p for p in profiles.state(self.swarm)["contributors"] if p["id"] == profile["id"])

    def campaign(self, key):
        return next(c for c in outreach.state(self.swarm, set_id=key)["campaigns"] if c["id"] == key)

    def settle(self, profile, *channels, desk="desk-a"):
        run = self.fixture.seed()
        persona = {"id": desk, "voice": "Compare two worked answers.", "note": "Excluded notebook"}
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET persona=? WHERE id=?", (json.dumps(persona), run))
        self.swarm._request.reset_mock()
        data = assignment(profile, run, *channels)
        key = outreach.submit(self.swarm, data)["id"]
        self.fixture.settle()
        self.assertEqual(self.campaign(key)["status"], "review")
        return key

    def test_optional_public_intro_stays_separate_from_attribution_and_model_input(self):
        path = "/api/contributors"
        data = author(intro="I follow a puzzle until the numbers make sense.")
        code, result = self.api(path, data)
        self.assertEqual(code, 200)
        current = result["contributor"]
        self.assertEqual(current["bio"], f"{data['name']} · {outreach.ATTRIBUTION}. {data['intro']}")
        for value in ("a" * 91, "@another", "first\nsecond", "/Users/alice/name", None):
            self.assertEqual(self.api(path, {**data, "version": 1, "intro": value})[0], 400)
        self.assertEqual(self.current(current), current)
        edited = self.save(current, voice="End with a short question.")
        self.assertEqual(edited["intro"], data["intro"])
        self.settle(edited)
        self.assertNotIn(data["intro"], str(self.swarm._request.call_args_list))
        cleared = self.save(edited, intro="")
        self.assertIn("For curious readers.", cleared["bio"])
        self.assertIn(outreach.ATTRIBUTION, cleared["bio"])

    def test_starter_profiles_are_optional_and_do_not_replace_any_feed(self):
        initial = profiles.state(self.swarm)
        self.assertEqual(initial["contributors"], [])
        for template in initial["starters"]:
            saved = self.save(**template)
            self.assertFalse(saved["learn"])
            self.assertIn(template["intro"], saved["bio"])
            self.assertIn(outreach.ATTRIBUTION, saved["bio"])
        self.assertEqual(profiles.state(self.swarm)["profiles"], initial["profiles"])

    def writers(self):
        return {c.args[2]["channel"]: c.args[2]["writing_style"] for c in self.swarm._request.call_args_list
                if c.args[0] == "outreach_draft"}

    def approve(self, key, channel="x", revision=1):
        self.fixture.update(key, "approve", channel=channel, revision=revision)

    def test_create_and_edit_replay_without_overwriting_a_newer_save(self):
        path = "/api/contributors"
        data = author(series="", channels=["reddit", "x"])
        code, first = self.api(path, data)
        self.assertEqual(code, 200)
        self.assertEqual(first["contributor"]["version"], 1)
        self.assertIn(outreach.ATTRIBUTION, first["contributor"]["bio"])
        self.assertEqual(self.api(path, data)[1], first)
        edit = {**data, "name": "Margin notes", "series": "A" * 55, "version": 1}
        code, second = self.api(path, edit)
        self.assertEqual((code, second["contributor"]["version"]), (200, 2))
        self.assertEqual(self.api(path, edit), (200, second))
        self.assertEqual(self.api(path, {**edit, "channels": ["x", "reddit"], "version": 2}), (200, second))
        self.assertEqual(self.api(path, {**edit, "voice": "A competing change."})[0], 409)
        self.assertEqual(self.api(path, data)[0], 409)
        code, state = self.api("/api/profiles")
        self.assertEqual(code, 200)
        self.assertEqual(state["contributors"], [second["contributor"]])
        self.assertEqual([p["channel"] for p in state["profiles"]], list(outreach.CHANNELS))
        code, outreach_state = self.api("/api/outreach")
        self.assertEqual(code, 200)
        self.assertEqual(outreach_state["contributors"],
                         [{k: second["contributor"][k] for k in ("id", "name", "channels", "series", "version")}])
        self.swarm._request.assert_not_called()

    def test_only_explicit_public_editorial_settings_are_accepted(self):
        for invalid in ({"id": "a" * 31}, {"id": "z" * 32}, {"version": True}, {"version": -1},
                        {"learn": 1}, {"channels": []}, {"channels": "x"}, {"channels": ["x", "x"]},
                        {"channels": ["x", "unknown"]}, {"series": "A" * 56}, {"series": "Bad\nseries"},
                        {"series": "https://example.org"}, {"name": "Official spokesperson"},
                        {"voice": "Hide our affiliation in each post."}, {"account": "handle"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.api("/api/contributors", author(**invalid))[0], 400)
        data = author()
        for field in data:
            with self.subTest(missing=field), self.assertRaises(ValueError):
                profiles.save_contributor(self.swarm, {k: v for k, v in data.items() if k != field})
        self.assertEqual(profiles.state(self.swarm)["contributors"], [])
        self.swarm._request.assert_not_called()

    def test_names_are_unique_across_disjoint_channels_and_default_feeds(self):
        self.save(channels=["x"])
        with self.assertRaises(profiles.Conflict):
            self.save(name="ＣOPPER   lens", channels=["reddit"])
        feed = next(p for p in profiles.state(self.swarm)["profiles"] if p["channel"] == "reddit")
        with self.assertRaises(profiles.Conflict):
            self.save(name=feed["name"], channels=["x"])
        payload = {k: feed[k] for k in ("channel", "name", "audience", "voice", "learn", "version")}
        with self.assertRaises(profiles.Conflict):
            profiles.save(self.swarm, {**payload, "name": "copper lens"})

    def test_competing_edits_commit_once_and_only_the_winner_can_replay(self):
        data = author()
        self.save(data)
        edits = [{**data, "name": name, "version": 1} for name in ("Margin notes", "Proof orchard")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda edit: self.api("/api/contributors", edit), edits))
        self.assertCountEqual([code for code, _ in replies], [200, 409])
        for edit, reply in zip(edits, replies):
            self.assertEqual(self.api("/api/contributors", edit), reply)
            if reply[0] == 200:
                self.assertEqual(self.current(data), reply[1]["contributor"])
                self.assertEqual(reply[1]["contributor"]["version"], 2)

    def test_new_sets_require_matching_id_version_and_channels(self):
        profile = self.save()
        data = assignment(profile, self.fixture.run)
        self.save(profile, name="Fresh byline")
        for stale in (data, {**data, "contributor_id": uuid4().hex}):
            self.assertEqual(self.api("/api/outreach", stale)[0], 409)
        bad = [{**data, "contributor_version": 2, "channels": ["x", "instagram"]},
               {**data, "contributor_version": 0}, {**data, "contributor_id": ""},
               {**data, "contributor_version": 2.0}, {**data, "contributor_version": True}]
        for field in ("contributor_id", "contributor_version"):
            bad.append({k: v for k, v in data.items() if k != field})
        for request in bad:
            with self.subTest(request=request):
                self.assertEqual(self.api("/api/outreach", request)[0], 400)
        self.assertEqual(outreach.state(self.swarm)["campaigns"], [])
        self.assertEqual(self.api("/api/outreach", {**data, "contributor_version": 2})[0], 201)
        self.swarm._request.assert_not_called()

    def test_retries_keep_the_original_author_while_other_authors_and_feeds_have_their_own_set(self):
        first = self.save()
        other = self.save(name="Second lens", voice="Use a surprising contrast.")
        run = self.fixture.run
        data = assignment(first, run, "reddit", "x")
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(lambda _: outreach.submit(self.swarm, data), range(3)))
        key = replies[0]["id"]
        self.assertEqual(replies, [{"id": key}] * 3)
        newer = self.save(first, name="New name", voice="Draw one diagram for every reader.")
        self.assertEqual(outreach.submit(self.swarm, data)["id"], key)
        self.assertEqual(outreach.submit(self.swarm, assignment(newer, run, "x", "reddit"))["id"], key)
        with self.assertRaises(ValueError):
            outreach.submit(self.swarm, assignment(first, run, "x"))
        self.fixture.settle()
        card = self.campaign(key)
        self.assertEqual(card["contributor_id"], first["id"])
        self.assertEqual(card["contributor_version"], first["version"])
        self.assertEqual({k: v["name"] for k, v in card["bylines"].items()},
                         {"x": first["name"], "reddit": first["name"]})
        styles = self.writers()
        self.assertEqual(set(styles), {"x", "reddit"})
        for style in styles.values():
            for field in ("name", "voice", "audience", "series"):
                self.assertEqual(style[field], first[field])
        calls = self.swarm._request.call_args_list
        self.assertEqual(len(calls), 4)
        for value in (other["name"], other["voice"], newer["name"], newer["voice"], "Excluded"):
            self.assertNotIn(value, str(calls))
        checks = {c.args[2]["channel"]: c for c in calls if c.args[0] == "outreach_check"}
        self.assertEqual(set(checks), set(styles))
        for piece in card["pieces"]:
            call = checks[piece["channel"]]
            for value in ("writing_style", first["id"], first["name"], first["voice"], first["series"]):
                self.assertNotIn(value, str(call))
            credit = first["name"] + " · " + outreach.ATTRIBUTION
            self.assertEqual(piece["text"].count(credit), 1)
            self.assertEqual(call.args[2]["formatted_text"], piece["text"].replace(credit, outreach.ATTRIBUTION))
        second = outreach.submit(self.swarm, assignment(other, run, "x", "reddit"))["id"]
        feed = self.fixture.submit("reddit", "x", run=run)
        self.assertEqual(len({key, second, feed}), 3)
        self.assertEqual(self.fixture.submit("x", "reddit", run=run), feed)
        self.assertFalse(self.campaign(feed).get("contributor_id"))
        self.fixture.settle()
        for piece in self.campaign(feed)["pieces"]:
            self.assertIn("\n\n" + outreach.ATTRIBUTION + "\n", piece["text"])
        for piece in self.campaign(second)["pieces"]:
            self.assertIn(other["name"] + " · " + outreach.ATTRIBUTION, piece["text"])

    def test_learning_follows_stable_id_only_within_the_same_desk_and_channel(self):
        first = self.save()
        key = self.settle(first, "x", "reddit")
        self.approve(key)
        renamed = self.save(first, name="Pencil notes")
        replacement = self.save(name=first["name"])
        self.assertEqual((renamed["approved"], replacement["approved"]), (1, 0))
        self.assertFalse(any(p["approved"] for p in profiles.state(self.swarm)["profiles"]))
        self.settle(renamed, "reddit", "x")
        self.assertEqual(self.writers()["x"]["lessons"], renamed["lessons"])
        self.assertEqual(self.writers()["x"]["name"], renamed["name"])
        self.assertTrue(renamed["lessons"])
        self.assertFalse(self.writers()["reddit"]["lessons"])
        self.assertNotIn(fixtures.BODY, str(self.writers()))
        self.assertNotIn("Excluded notebook", str(self.swarm._request.call_args_list))
        self.settle(renamed, desk="desk-b")
        self.assertFalse(self.writers()["x"]["lessons"])
        self.settle(replacement)
        self.assertFalse(self.writers()["x"]["lessons"])
        self.approve(key, "reddit")
        self.assertEqual(self.current(renamed)["approved"], 2)
        self.assertEqual(self.save(renamed, channels=["reddit"])["approved"], 1)
        self.assertEqual(self.current(replacement)["approved"], 0)

    def test_private_ideas_and_local_handles_stay_out_of_both_writers_and_reviewers(self):
        profile = self.save()
        base = {"contributor_id": profile["id"], "contributor_version": profile["version"]}
        public, private = "/api/contributor-desk", "/api/private/contributor-desk"
        selection = "?contributor=" + profile["id"]
        note = {**base, "action": "note", "id": uuid4().hex, "body": "Private desk brainstorm"}
        self.assertEqual(self.api(public, note)[0], 403)
        self.assertEqual(self.api(private, note)[0], 403)
        self.assertEqual(self.api(private + selection)[0], 403)
        code, result = self.api(private, note, unlocked=True)
        self.assertEqual(code, 200)
        self.assertEqual(result["expires_at"], 4567890123)
        self.assertEqual(result["ideas"][0]["body"], note["body"])
        self.assertEqual(self.api(private + selection, unlocked=True)[1]["open_count"], 1)
        self.assertNotIn("ideas", self.api(public + selection)[1])
        self.assertEqual(self.api(public + selection + "&contributor=" + "3" * 32)[0], 400)
        channel = {**base, "action": "channel", "channel": "x", "handle": "draftname6",
                   "intro": "Exploring the sky.", "voice": "Open with a single puzzle.",
                   "version": 0, "status": "planned"}
        code, public_view = self.api(public, channel)
        self.assertEqual(code, 200)
        self.assertNotIn("open_count", public_view)
        self.assertNotIn(note["body"], str(public_view))
        self.assertEqual(self.api(public, {**channel, "voice": "Another direction."})[0], 409)
        data = assignment(profile, self.fixture.run, "x", "reddit")
        key = outreach.submit(self.swarm, data)["id"]
        # The X writer must see the preference that applied when work started.
        self.assertEqual(self.api(public, {**channel, "version": 1, "voice": "New direction."})[0], 200)
        self.fixture.settle()
        self.assertEqual(self.writers()["x"]["voice"], channel["voice"])
        self.assertEqual(self.writers()["reddit"]["voice"], profile["voice"])
        for value in (channel["intro"], channel["handle"], note["body"]):
            self.assertNotIn(value, str(self.swarm._request.call_args_list))
            self.assertNotIn(value, str(self.campaign(key)))
        self.assertNotIn(channel["voice"], str([c for c in self.swarm._request.call_args_list
                                                if c.args[0] == "outreach_check"]))
        self.assertEqual(self.api("/api/profiles")[0], 200)
        self.assertNotIn(note["body"], str(self.api("/api/profiles")))

    def test_optional_ticker_belongs_only_to_the_public_bio(self):
        profile = self.save(name="Jules Vega", ticker=True)
        self.assertTrue(profile["bio"].endswith(" · $SYS"))
        profile = self.save(profile, voice="Ask a single question about a claim.")
        self.assertTrue(self.current(profile)["ticker"])
        key = self.settle(profile)
        self.assertNotIn("$SYS", self.campaign(key)["pieces"][0]["text"])
        self.assertNotIn("$SYS", str(self.swarm._request.call_args_list))
        self.assertNotIn("$SYS", self.save(profile, ticker=False)["bio"])
        for invalid in (None, 1, "yes"):
            self.assertEqual(self.api("/api/contributors", author(ticker=invalid))[0], 400)

    def test_legacy_publisher_line_is_anonymous_in_review_and_unchanged_in_storage(self):
        profile = self.save(name="Jules Vega")
        publisher = "Syscoin education · AI-assisted"
        with patch.object(outreach, "ATTRIBUTION", publisher):
            key = outreach.submit(self.swarm, assignment(profile, self.fixture.run, "reddit"))["id"]
            self.assertTrue(outreach.process_one(self.swarm))
        saved = self.campaign(key)["pieces"][0]["text"]
        self.assertIn("Jules Vega · " + publisher, saved)
        self.assertTrue(outreach.process_one(self.swarm))
        self.assertEqual(self.campaign(key)["pieces"][0]["text"], saved)
        review = self.swarm._request.call_args.args[2]
        self.assertNotIn(profile["name"], str(review))
        self.assertEqual(review["formatted_text"], saved.replace("Jules Vega · ", ""))

    def test_generated_signature_is_removed_but_manual_copy_is_never_silently_changed(self):
        profile = self.save(name="Jules Vega")
        key = self.settle(profile)
        with self.swarm._connection() as db:
            packet = json.loads(db.execute("SELECT packet FROM outreach_campaigns WHERE id=?", (key,)).fetchone()[0])
        for suffix in ("\n\n— Jules   Vega", "\nBy JULES VEGA", "\r\n– Jules Vega · Syscoin Studio",
                       "\nBy Jules Vega.", "\n— Jules Vega, Syscoin Studio", "\n**By Jules Vega**",
                       "\nSigned, Jules Vega", "\nJules Vega (Syscoin Studio)", "\nWritten by Jules Vega."):
            draft = {**fixtures.draft("x"), "body": fixtures.BODY + suffix}
            piece = outreach._piece("x", draft, packet, 1)
            self.assertEqual(piece["body"], fixtures.BODY)
            self.assertEqual(piece["text"].count("Jules Vega"), 1)
            with self.assertRaisesRegex(ValueError, "Studio adds the byline"):
                self.fixture.update(key, "edit", channel="x", revision=1, **draft)
        for title in ("By Design", "By design", "By the numbers", "By default"):
            self.assertEqual(outreach._unsigned(title, profile, generated=False), title)
        for other in ("\n\n— Other Writer", "\nBy Kit Spokes.", "\n— Another Writer, Syscoin Studio",
                      "\n- Kit Spokes", "\nSigned, Other Writer", "\nOther Writer (Syscoin Studio)"):
            with self.assertRaisesRegex(ValueError, "Studio adds the byline"):
                outreach._piece("x", {**fixtures.draft("x"), "body": fixtures.BODY + other}, packet, 1)
        self.assertEqual(self.campaign(key)["pieces"][0]["revision"], 1)

    def test_list_items_inside_the_body_reach_review_unchanged(self):
        profile = self.save(name="Jules Vega")
        for body in ("Two checks\n\n— Check each target separately.\n— Check Bitcoin’s active chain.",
                     "Two nodes\n\n- Bitcoin Core\n- Syscoin Core"):
            for generated in (True, False):
                self.assertEqual(outreach._unsigned(body, profile, generated=generated), body)
            signed = body + "\n\n— Jules Vega"
            self.assertEqual(outreach._unsigned(signed, profile, generated=True), body)
            with self.assertRaisesRegex(ValueError, "byline"):
                outreach._unsigned("By Jules Vega\n\n" + body, profile, generated=True)

    def test_x_budget_reserves_the_full_weight_of_a_wide_byline(self):
        profile = self.save(name="研修工房" * 9 + "講座")
        key = self.settle(profile)
        writer = self.swarm._request.call_args_list[0].args[2]
        # A transformed link takes 23, line breaks 3, and each of the 38 CJK characters takes two.
        budget = 280 - 23 - 3 - len(" · " + outreach.ATTRIBUTION) - 2 * len(profile["name"])
        body = fixtures.BODY + " Compare both targets and check the block header."
        self.assertEqual(len(body), budget)
        self.assertEqual(writer["max_body_chars"], budget)
        edit = {**fixtures.draft("x"), "channel": "x", "revision": 1, "body": body}
        with self.assertRaises(outreach.CopyLengthError):
            self.fixture.update(key, "edit", **{**edit, "body": body + "!"})
        self.fixture.update(key, "edit", **edit)
        self.fixture.settle()
        self.assertEqual(self.campaign(key)["status"], "review")

    def test_removed_channel_and_learning_opt_out_cannot_record_late_approval(self):
        profile = self.save()
        key = self.settle(profile, "reddit", "x")
        profile = self.save(profile, channels=["x"])
        self.approve(key, "reddit")
        profile = self.save(profile, channels=["reddit", "x"])
        self.assertEqual(profile["approved"], 0)
        profile = self.save(profile, learn=False)
        self.approve(key)
        second = self.settle(profile)
        profile = self.save(profile, learn=True)
        self.approve(second)
        self.assertEqual(self.current(profile)["approved"], 0)
        self.approve(self.settle(profile))
        self.assertEqual(self.current(profile)["approved"], 1)

    def test_edit_replaces_one_approval_and_hold_withdraws_the_sample(self):
        profile = self.save()
        key = self.settle(profile)
        self.approve(key)
        before = self.current(profile)
        self.assertEqual(before["approved"], 1)
        edit = {**fixtures.draft("x"), "body": "Which target applies? Syscoin checks its own target."}
        self.fixture.update(key, "edit", channel="x", revision=1, **edit)
        self.assertFalse(self.current(profile)["lessons"])
        self.fixture.settle()
        with self.assertRaises(ValueError):
            self.fixture.update(key, "edit", channel="x", revision=1, **edit)
        with self.assertRaises(ValueError):
            self.approve(key)
        self.approve(key, revision=2)
        after = self.current(profile)
        self.assertEqual(after["approved"], 1)
        self.assertNotEqual(before["lessons"], after["lessons"])
        triage.flag(self.fixture.path, "Hold", "Local report.", self.campaign(key)["run_id"])
        self.assertEqual(self.current(profile)["approved"], 0)
        self.assertEqual(self.campaign(key)["status"], "blocked")
        self.assertNotIn(profile["name"], str(self.campaign(key)))
