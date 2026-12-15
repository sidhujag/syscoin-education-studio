"""Offline contributor settings, owner idea isolation and lost-save retries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import channel_profiles as profiles, contributor_desk as desk, outreach
from tests import test_outreach as fixtures
from tests.test_contributor_outreach import author


PRIVATE = "Reserve the afternoon for the private chalkboard exercise."
VOICE = "Compare two clocks on the same wall."


class ContributorDeskTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.fixture = fixtures.OutreachTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.swarm = self.fixture.swarm
        self.base = author(intro="One puzzle a day.", ticker=True)
        self.profile = profiles.save_contributor(self.swarm, self.base)["contributor"]
        self.ident = self.profile["id"]
        self.card = dict(action="channel", contributor_id=self.ident, contributor_version=1, channel="x",
                         handle="Copper.Lens-2", intro="A puzzle about a lighthouse.", voice=VOICE,
                         status="ready", version=0)
        self.note = dict(action="note", contributor_id=self.ident, contributor_version=1,
                         id=uuid4().hex, body=PRIVATE)
        self.mark = dict(action="mark", contributor_id=self.ident, contributor_version=1,
                         id=self.note["id"], status="done", version=1)

    def private(self, data, **changes):
        return desk.update(self.swarm, {**data, **changes}, private=True)

    def edit(self, profile, **changes):
        payload = {k: profile[k] for k in self.base}
        return profiles.save_contributor(self.swarm, {**payload, **changes})["contributor"]

    def test_cards_override_one_channel_and_keep_the_base_profile_and_credit(self):
        initial = desk.state(self.swarm, self.ident)
        self.assertEqual(set(initial), {"contributor_id", "name", "version", "channels"})
        x, reddit = initial["channels"]
        self.assertEqual((x["channel"], x["label"], x["status"], x["version"]), ("x", "X", "planned", 0))
        self.assertEqual(x["bio"], self.profile["bio"])
        saved = desk.update(self.swarm, self.card)
        self.assertEqual(desk.update(self.swarm, self.card), saved)
        card, other = saved["channels"]
        self.assertEqual(other, reddit)
        self.assertEqual(card["bio"], f"Copper Lens · {outreach.ATTRIBUTION}. A puzzle about a lighthouse. · $SYS")
        self.assertEqual((card["version"], saved["version"]), (1, 1))
        with self.swarm._connection() as db:
            self.assertEqual(desk.card(db, self.ident, "x"),
                             {k: card[k] for k in ("handle", "voice", "intro", "status", "version")})
        renamed = profiles.save_contributor(self.swarm, {**self.base, "version": 1, "name": "Mint Pencil",
                                                          "ticker": False, "intro": ""})["contributor"]
        self.assertEqual(renamed["version"], 2)
        x, reddit = desk.state(self.swarm, self.ident)["channels"]
        self.assertEqual(x["bio"], f"Mint Pencil · {outreach.ATTRIBUTION}. A puzzle about a lighthouse.")
        self.assertEqual((x["status"], x["version"], x["handle"]), ("planned", 2, self.card["handle"]))
        self.assertEqual(reddit["bio"], f"Mint Pencil · {outreach.ATTRIBUTION}. For curious readers.")
        self.swarm._request.assert_not_called()

    def test_competing_saves_and_removed_channels_never_overwrite_newer_work(self):
        def save(data):
            try:
                return desk.update(self.swarm, data)
            except profiles.Conflict:
                return None
        edits = [self.card, {**self.card, "handle": "Other-Choice"}]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, edits))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(list(map(save, edits)), results)
        self.assertIsNotNone(save({**self.card, "version": 1, "intro": "", "status": "planned"}))
        self.assertEqual(list(map(save, edits)), [None, None])
        profiles.save_contributor(self.swarm, {**self.base, "version": 1, "channels": ["reddit"]})
        for request in (self.card, self.note, self.mark):
            with self.assertRaises(profiles.Conflict):
                self.private(request)
        self.assertEqual([c["channel"] for c in desk.state(self.swarm, self.ident)["channels"]], ["reddit"])
        with self.assertRaises(ValueError):
            desk.update(self.swarm, {**self.card, "contributor_version": 2})
        with self.swarm._connection() as db, self.assertRaises(ValueError):
            desk.card(db, self.ident, "x")

    def test_only_a_changed_public_bio_resets_inherited_or_overridden_cards(self):
        desk.update(self.swarm, self.card)
        desk.update(self.swarm, {**self.card, "channel": "reddit", "intro": ""})
        def statuses():
            return [(c["status"], c["version"]) for c in desk.state(self.swarm, self.ident)["channels"]]
        edited = self.edit(self.profile, audience="another audience", series="Other clues",
                           voice="Give two very different answers.", learn=False)
        self.assertEqual(statuses(), [("ready", 1), ("ready", 1)])
        next_profile = self.edit(edited, intro="")
        self.assertEqual(statuses(), [("ready", 1), ("planned", 2)])
        self.assertEqual(self.edit(edited, intro=""), next_profile)
        self.assertEqual(statuses(), [("ready", 1), ("planned", 2)])
        self.edit(next_profile, ticker=False)
        self.assertEqual(statuses(), [("planned", 2), ("planned", 2)])

    def test_visible_audience_change_and_channel_removal_release_only_the_ready_handle(self):
        base = self.edit(self.profile, intro="")
        inherited = {**self.card, "contributor_version": base["version"], "intro": ""}
        desk.update(self.swarm, inherited)
        unchanged = self.edit(base, audience=base["audience"]+".")
        self.assertEqual(desk.state(self.swarm, self.ident)["channels"][0]["status"], "ready")
        changed = self.edit(unchanged, audience="builders")
        x = desk.state(self.swarm, self.ident)["channels"][0]
        self.assertEqual((x["status"], x["version"]), ("planned", 2))
        desk.update(self.swarm, {**inherited, "contributor_version": changed["version"], "version": 2})
        removed = self.edit(changed, channels=["reddit"])
        replacement = profiles.save_contributor(self.swarm, author(name="Book end"))["contributor"]
        desk.update(self.swarm, {**self.card, "contributor_id": replacement["id"]})
        restored = self.edit(removed, channels=["x", "reddit"])
        outreach.init(self.swarm.db_path)
        x = desk.state(self.swarm, self.ident)["channels"][0]
        self.assertEqual((x["status"], x["version"], x["voice"], x["handle"]),
                         ("planned", 4, VOICE, self.card["handle"]))
        with self.assertRaisesRegex(profiles.Conflict, "Another contributor"):
            desk.update(self.swarm, {**inherited, "contributor_version": restored["version"], "version": 4})

    def test_ready_identity_edit_requires_a_separate_confirmation_and_allows_replay(self):
        ready = desk.update(self.swarm, self.card)
        for delta in ({"intro": "A different puzzle."}, {"handle": "Copper_Lens"}):
            with self.assertRaisesRegex(profiles.Conflict, "as planned"):
                desk.update(self.swarm, {**self.card, "version": 1, **delta})
        self.assertEqual(desk.state(self.swarm, self.ident), ready)
        planned = {**self.card, "version": 1, "intro": self.base["intro"], "status": "planned"}
        confirmed = {**planned, "version": 2, "status": "ready"}
        # Removing an override identical to the inherited intro, or changing
        # the writing direction, leaves the visible identity alone.
        voice = {**confirmed, "version": 3, "intro": "", "voice": "Draw a lighthouse."}
        for payload in (planned, confirmed, voice):
            saved = desk.update(self.swarm, payload)
            self.assertEqual(desk.update(self.swarm, payload), saved)
            self.assertEqual(saved["channels"][0]["status"], payload["status"])
        with self.assertRaises(profiles.Conflict):
            desk.update(self.swarm, planned)

    def test_concurrent_ready_handles_are_unique_only_within_the_same_channel(self):
        other = profiles.save_contributor(self.swarm, author(name="Book end"))["contributor"]
        edits = [self.card, {**self.card, "contributor_id": other["id"], "handle": self.card["handle"].swapcase()}]
        def save(data):
            try:
                return desk.update(self.swarm, data)["channels"][0]["status"]
            except profiles.Conflict as exc:
                self.assertIn("Another contributor", str(exc))
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, edits))
        self.assertCountEqual(results, ["ready", "conflict"])
        self.assertEqual(list(map(save, edits)), results)
        loser = edits[results.index("conflict")]
        self.assertEqual(save({**loser, "status": "planned"}), "planned")
        reddit = desk.update(self.swarm, {**loser, "channel": "reddit"})
        self.assertEqual(reddit["channels"][1]["status"], "ready")
        self.assertEqual(save({**loser, "version": 1, "handle": ""}), "ready")
        third = profiles.save_contributor(self.swarm, author(name="Paper fold"))["contributor"]
        self.assertEqual(save({**self.card, "contributor_id": third["id"], "handle": ""}), "ready")

    def test_project_credit_cannot_be_used_as_a_contributor_name(self):
        for reserved in (outreach.ATTRIBUTION, "Ｓｙｓｃｏｉｎ   STUDIO"):
            with self.assertRaisesRegex(profiles.Conflict, "reserved"):
                profiles.save_contributor(self.swarm, author(name=reserved))
            with self.assertRaisesRegex(profiles.Conflict, "reserved"):
                self.edit(self.profile, name=reserved)
        self.assertEqual(self.edit(self.profile, name="Fresh pencil")["version"], 2)

    def test_upgrade_clears_only_disabled_and_ambiguous_confirmations_once(self):
        ideas = self.private(self.note)["ideas"]
        def person(name, **changes):
            return profiles.save_contributor(self.swarm, author(name=name, **changes))["contributor"]["id"]
        second, third = person("Book end"), person("Compass")
        retired = person("Teacup", channels=["reddit"])
        # Old cards could claim the same handle or stay ready after removal.
        rows = [(self.ident, "x", "Copper", "ready", 7), (second, "x", "cOPPER", "ready", 4),
                (third, "x", "Alarm", "ready", 2), (retired, "x", "alarm", "ready", 5),
                (self.ident, "reddit", "copper", "ready", 3), (second, "reddit", "", "ready", 1),
                (third, "reddit", "", "ready", 1), (retired, "reddit", "copper", "planned", 4)]
        with self.swarm._connection(write=True) as db:
            db.executemany("""INSERT INTO contributor_channel_cards
                (contributor_id,channel,handle,status,version,intro,voice)
                VALUES(?,?,?,?,?,'A local introduction.','Keep the question short.')""", rows)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(outreach.init, [self.swarm.db_path]*2))
        changed = {(self.ident, "x"), (second, "x"), (retired, "x")}
        with self.swarm._connection() as db:
            saved = {(r["contributor_id"], r["channel"]): dict(r)
                     for r in db.execute("SELECT * FROM contributor_channel_cards")}
        self.assertEqual(len(saved), len(rows))
        for ident, channel, handle, status, version in rows:
            if (ident, channel) in changed:
                status, version = "planned", version+1
            self.assertEqual(saved[ident, channel], dict(contributor_id=ident, channel=channel, handle=handle,
                             status=status, version=version, intro="A local introduction.", voice="Keep the question short."))
        self.assertEqual(desk.state(self.swarm, self.ident, private=True)["ideas"], ideas)
        with self.assertRaises(profiles.Conflict):
            desk.update(self.swarm, {**self.card, "handle": "Copper", "version": 7})
        confirmed = desk.update(self.swarm, {**self.card, "handle": "Copper", "version": 8})
        outreach.init(self.swarm.db_path)
        self.assertEqual(desk.state(self.swarm, self.ident), confirmed)

    def test_strict_shapes_public_field_limits_and_private_input(self):
        for request in (self.card, self.note, self.mark):
            for omitted in request:
                with self.subTest(missing=omitted), self.assertRaises(ValueError):
                    self.private({k: v for k, v in request.items() if k != omitted})
            for changes in ({"contributor_version": True}, {"contributor_version": 0},
                            {"contributor_id": "starter"}, {"post": True}):
                with self.assertRaises(ValueError):
                    self.private(request, **changes)
        for changes in ({"channel": "discord"}, {"handle": "example.com"}, {"handle": "@reader"},
                        {"handle": "https://example.invalid"}, {"handle": "with spaces"}, {"handle": "a"*49},
                        {"status": "verified"}, {"intro": "A\nB"}, {"intro": "x"*91},
                        {"voice": "Hide the affiliation."}, {"voice": "x"*241}, {"version": False}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                desk.update(self.swarm, {**self.card, **changes})
        for body in (" ", None, "x"*1201, "a\x00b", "Visit /Users/test/file", "Keep @reader's address"):
            with self.assertRaises(ValueError):
                self.private(self.note, body=body)
        self.assertEqual(desk.state(self.swarm, self.ident, private=True)["ideas"], [])
        self.assertEqual(self.private(self.note, body="文"*1200)["open_count"], 1)
        self.assertEqual(self.private(self.card, handle="a"*48, intro="文"*90, voice="文"*240)["open_count"], 1)

    def test_public_desk_cannot_read_or_mutate_private_ideas(self):
        self.private(self.note)
        original = self.swarm._connection
        @contextmanager
        def no_ideas(**kwargs):
            with original(**kwargs) as db:
                db.set_authorizer(lambda _, table, *args: sqlite3.SQLITE_DENY if table == "contributor_ideas"
                                  else sqlite3.SQLITE_OK)
                yield db
        with patch.object(self.swarm, "_connection", no_ideas):
            for request in (self.note, self.mark):
                with self.assertRaises(ValueError):
                    desk.update(self.swarm, request)
            saved = desk.update(self.swarm, self.card)
            self.assertEqual(desk.state(self.swarm, self.ident), saved)
            self.assertNotIn("ideas", saved)
            self.assertNotIn("open_count", saved)
            self.assertNotIn(PRIVATE, str(profiles.state(self.swarm)))
        self.assertEqual(desk.state(self.swarm, self.ident, private=True)["open_count"], 1)
        self.swarm._request.assert_not_called()

    def test_private_retries_are_scoped_and_never_reopen_a_completed_idea(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            states = list(pool.map(self.private, [self.note]*4))
        self.assertTrue(all(s == states[0] for s in states))
        idea, = states[0]["ideas"]
        self.assertEqual(set(idea), {"id", "body", "created_at", "version", "status"})
        self.assertIsInstance(idea["created_at"], float)
        self.assertEqual((idea["status"], idea["version"]), ("open", 1))
        with self.assertRaises(profiles.Conflict):
            self.private(self.note, body="Different idea")
        other = profiles.save_contributor(self.swarm, author(name="Book end"))["contributor"]["id"]
        for request in (self.note, self.mark):
            with self.assertRaises(profiles.Conflict):
                self.private(request, contributor_id=other)
        self.assertEqual(desk.state(self.swarm, other, private=True)["ideas"], [])
        closed = self.private(self.mark)
        self.assertEqual(closed, self.private(self.mark))
        self.assertEqual(closed, self.private(self.note))
        self.assertEqual((closed["open_count"], closed["ideas"][0]["version"]), (0, 2))
        reopened = self.private(self.mark, version=2, status="open")
        self.assertEqual(reopened["ideas"], [{**idea, "version": 3}])
        with self.assertRaises(profiles.Conflict):
            self.private(self.mark)

    def test_open_limit_retries_and_recent_completions(self):
        ideas = [uuid4().hex for _ in range(desk.OPEN_LIMIT)]
        for ident in ideas:
            result = self.private(self.note, id=ident)
        self.assertEqual(result["open_count"], 150)
        self.assertEqual(result, self.private(self.note, id=ideas[0]))
        with self.assertRaises(ValueError):
            self.private(self.note)
        self.private(self.mark, id=ideas[0])
        self.private(self.note)
        with self.assertRaises(ValueError):
            self.private(self.mark, id=ideas[0], version=2, status="open")
        for ident in ideas[1:31]:
            result = self.private(self.mark, id=ident)
        self.assertEqual(result["open_count"], 120)
        self.assertEqual([i["id"] for i in result["ideas"] if i["status"] == "done"], ideas[30:0:-1])
        self.assertEqual(result, self.private(self.note, id=ideas[0]))

    def test_restart_and_clearing_a_card_keep_the_revision_and_private_idea(self):
        self.private(self.note)
        desk.update(self.swarm, self.card)
        outreach.init(self.swarm.db_path)
        clear = {**self.card, "version": 1, "voice": "", "intro": "", "handle": "", "status": "planned"}
        result = self.private(clear)
        self.assertEqual(result["channels"][0]["version"], 2)
        self.assertEqual(result["channels"][0]["bio"], self.profile["bio"])
        self.assertEqual(result["ideas"][0]["body"], PRIVATE)
        self.assertEqual(self.private(clear), result)
        self.assertEqual(self.private(clear, version=2), result)
        with self.assertRaises(profiles.Conflict):
            desk.update(self.swarm, self.card)
        self.swarm._request.assert_not_called()
