from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import community, documents, research_feed as feed
from studio.capabilities import ROOT, connect
from studio.swarm import Swarm


NOW = 1_796_420_000
CORE = "syscoin/syscoin"
SERVER = "syscoin/zksync-os-server"
UPSTREAM = "matter-labs/zksync-os-server"
SYS_BRIDGE = "syscoin/syscoin-bridge"
ZK_BRIDGE = "syscoin/zksys-bridge"


def pull(repo=CORE, number=1, title="Update wallet display", when=NOW - 100, *, merged=False):
    return {"title": title, "number": number, "html_url": f"https://github.com/{repo}/pull/{number}",
            "state": "closed" if merged else "open", "updated_at": community._iso(when),
            "merged_at": community._iso(when - 10) if merged else None, "body": "untrusted PR body"}


def release(repo=CORE, tag="v3.2.1", **extra):
    return {"tag_name": tag, "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "published_at": community._iso(NOW - 500), "prerelease": False, "draft": False,
            "body": "untrusted release notes", **extra}


class ResearchFeedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "studio.sqlite"
        self.swarm = Swarm(self.path, ROOT / "sources")
        clock = patch.object(feed.time, "time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def projects(self, *names):
        repos = patch.dict(feed.PROJECTS, {key: feed.PROJECTS[key] for key in names}, clear=True)
        repos.start()
        self.addCleanup(repos.stop)
        feed.init(self.path)

    def test_one_anonymous_get_per_tick_bounded_hourly_even_after_restart(self):
        self.assertIn("syscoin/pali-wallet", feed.PROJECTS)
        self.assertIn("syscoin/syscoin-bridge", feed.PROJECTS)
        self.assertIn(UPSTREAM, feed.PROJECTS)
        self.assertLessEqual(len(feed.PROJECTS) * len(feed.ROUTES), 24)
        self.projects(CORE)
        with patch.object(community, "_request", side_effect=[([pull()], True), (release(), False)]) as request:
            self.assertTrue(feed.poll(self.swarm))
            self.assertEqual(request.call_count, 1)
            self.assertEqual(feed.state(self.path)["status"], "partial")
            self.assertTrue(feed.poll(self.swarm))
            feed.init(self.path)
            self.assertFalse(feed.poll(self.swarm, now=NOW + 3599))
        self.assertEqual(request.call_count, 2)
        for call, endpoint in zip(request.call_args_list, ("pulls?", "releases/latest")):
            self.assertTrue(call.args[0].startswith("https://api.github.com/repos/syscoin/syscoin/" + endpoint))
            self.assertEqual(call.kwargs, {"github": True})
        state = feed.state(self.path)
        self.assertEqual(state["status"], "ready")
        self.assertEqual(state["next_due"], NOW + 3600)
        self.assertEqual([i["kind"] for i in state["items"]], ["open", "release"])
        self.assertNotIn("untrusted", json.dumps(state))
        self.assertEqual(feed.state(self.path, now=NOW + 7200)["status"], "stale")

    def test_only_public_titles_canonical_links_and_published_stable_tags_survive(self):
        self.projects(CORE)
        pulls = [
            pull(number=2, merged=True),
            pull(number=3, when=NOW-60),
            pull(number=4, title="api_key=" + "X" * 42, when=NOW-5),
            pull(number=5, title="Follow https://elsewhere.invalid", when=NOW-4),
            {**pull(number=6, when=NOW-3), "html_url": "https://github.com/unrelated/project/pull/6"},
            {**pull(number=7, when=NOW-2), "state": "closed"},
        ]
        for tag in [release(tag="rc1", prerelease=True), release(tag="next", draft=True)]:
            with self.assertRaises(ValueError):
                feed._snapshot(CORE, "releases", tag, NOW)
        with patch.object(community, "_request", side_effect=[(pulls, True), (release(), False)]):
            feed.poll(self.swarm)
            feed.poll(self.swarm)
        items = feed.state(self.path)["items"]
        self.assertEqual([(i["kind"], i["at"]) for i in items],
                         [("open", NOW - 60), ("merged", NOW - 110), ("release", NOW - 500)])
        self.assertEqual([i["url"] for i in items], [pulls[1]["html_url"], pulls[0]["html_url"], release()["html_url"]])
        with closing(connect(self.path)) as db:
            stored = " ".join(r[0] for r in db.execute("SELECT items FROM research_activity"))
        for forbidden in ("untrusted", "api_key", "elsewhere", "unrelated", "rc1", "next"):
            self.assertNotIn(forbidden, stored)

    def test_rate_limit_pauses_entire_feed_preserving_prior_snapshots(self):
        self.projects(CORE, SERVER)
        failure = community.FeedError("sensitive upstream text", retry_after=6000, platform_wide=True)
        with patch.object(community, "_request", side_effect=[([pull()], False), failure]) as request:
            self.assertTrue(feed.poll(self.swarm))
            self.assertFalse(feed.poll(self.swarm))
            self.assertFalse(feed.poll(self.swarm, now=NOW + 5999))
        self.assertEqual(request.call_count, 2)
        data = feed.state(self.path)
        self.assertEqual(data["next_due"], NOW + 6000)
        self.assertEqual(data["items"][0]["url"], pull()["html_url"])
        self.assertIn("rate limit", data["problem"])
        self.assertNotIn("sensitive upstream", json.dumps(data))

    def test_failed_refresh_preserves_last_good_and_recovers_with_new_status(self):
        self.projects(CORE)
        with patch.object(community, "_request", side_effect=[
            ([pull()], False), (release(), False), ({"message": "invalid"}, False), (release(), False),
            ([pull(merged=True)], False),
        ]):
            self.assertTrue(feed.poll(self.swarm))
            self.assertTrue(feed.poll(self.swarm))
            self.assertFalse(feed.poll(self.swarm, now=NOW + 3600))
            state = feed.state(self.path, now=NOW + 3600)
            self.assertTrue(state["items"][0]["stale"])
            self.assertEqual(state["last_success"], NOW)
            self.assertIn("stale", feed.answer(self.swarm, "what's new in sys?"))
            self.assertTrue(feed.poll(self.swarm, now=NOW + 3600))
            self.assertTrue(feed.poll(self.swarm, now=NOW + 7200))
        current = feed.state(self.path, now=NOW + 7200)
        self.assertEqual([i["kind"] for i in current["items"]], ["merged", "release"])
        self.assertFalse(current["stale"])
        self.assertEqual(current["problem"], "")

    def test_overlapping_poll_cannot_spend_another_request_or_hold_the_db(self):
        self.projects(CORE)
        def fetch(url, **kwargs):
            self.assertFalse(feed.poll(self.swarm))
            with closing(connect(self.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
            return [pull()], False
        with patch.object(community, "_request", side_effect=fetch) as request:
            self.assertTrue(feed.poll(self.swarm))
        request.assert_called_once()

    def test_late_reply_cannot_overwrite_recovered_reservation(self):
        self.projects(CORE)
        def delayed(url, **kwargs):
            with patch.object(community, "_request", return_value=([pull(title="Current")], False)):
                self.assertTrue(feed.poll(self.swarm, now=NOW + feed.LEASE))
            return [pull(title="Superseded")], False
        with patch.object(community, "_request", side_effect=delayed):
            self.assertFalse(feed.poll(self.swarm))
        state = feed.state(self.path, now=NOW + feed.LEASE)
        self.assertEqual(state["items"][0]["title"], "Current")
        self.assertEqual(state["last_success"], NOW + feed.LEASE)

    def test_offline_docs_and_fresh_official_overlay_never_assert_deployment(self):
        with patch.object(community, "_request", side_effect=AssertionError("chat went online")):
            self.assertTrue(feed.state(self.path)["docs_stale"])
            answer = feed.answer(self.swarm, "What's on the zkSYS roadmap?")
            self.assertIn("Direct zkSYS settlement (Integration)", answer)
            self.assertIn("Reference design", answer)
            self.assertIn(feed.STATUS_URL, answer)
            rev = "b" * 40
            pages = {key: entry["excerpt"].replace(documents._pinned(entry, documents.PAGES[key]), rev)
                     for key, entry in self.swarm.catalog.items() if key in documents.PAGES}
            pages["network-status"] = (pages["network-status"].split("## Development")[0] +
                                       "\n| zkSYS sample feature | **Planning.** No date announced. |\n")
            with closing(connect(self.path)) as db, db:
                db.execute("INSERT INTO studio_docs(id,revision,checked,documents) VALUES (1,?,?,?)",
                           (rev, NOW, json.dumps(pages)))
            state = feed.state(self.path)
            self.assertFalse(state["docs_stale"])
            self.assertEqual(state["roadmap"][0]["status"], "Planning")
            self.assertIn("zkSYS sample feature (Planning)", feed.answer(self.swarm, "roadmap"))
            pages.pop("architecture")
            with closing(connect(self.path)) as db, db:
                db.execute("UPDATE studio_docs SET documents=? WHERE id=1", (json.dumps(pages),))
            fallback = feed.state(self.path)
            self.assertTrue(fallback["docs_stale"])
            self.assertNotEqual(fallback["docs_revision"], rev)
            self.assertNotIn("zkSYS sample feature", feed.answer(self.swarm, "roadmap"))

    def test_scoped_questions_use_local_cache_and_leave_other_intents_alone(self):
        self.projects(CORE, SERVER, UPSTREAM)
        responses = [([pull(repo, title=title)], False) for repo, title in
                     ((CORE, "Core update"), (SERVER, "Server update"), (UPSTREAM, "Upstream update"))]
        responses += [(release(repo), False) for repo in (CORE, SERVER, UPSTREAM)]
        with patch.object(community, "_request", side_effect=responses) as request:
            for _ in range(6):
                feed.poll(self.swarm)
            general = feed.answer(self.swarm, "hey what's going on in sys?")
            self.assertIn("Core update", general)
            self.assertIn("Server update", general)
            self.assertNotIn("Upstream update", general)
            for question in ("whats new in sys", "whats up with Syscoin Core?", "What’s up with zkSYS?"):
                answer = feed.answer(self.swarm, question)
                self.assertIn("Server update" if "zkSYS" in question else "Core update", answer)
                self.assertNotIn("Upstream update", answer)
            self.assertIn("network documentation", feed.answer(self.swarm, "whats next for sys?").lower())
            upstream = feed.answer(self.swarm, "what's new upstream?")
            self.assertIn("Upstream update", upstream)
            self.assertNotIn("Core update", upstream)
            release_news = feed.answer(self.swarm, "latest zkSYS releases?")
            self.assertIn("v3.2.1", release_news)
            self.assertIn("network activation", release_news)
            self.assertNotIn("Server update", release_news)
            for question in ("how’s that going?", "any progress?", "write up the Syscoin roadmap", "What's next?",
                             "What's in my inbox?", "explain Syscoin merge mining", "review the latest zkSYS PR"):
                self.assertIsNone(feed.answer(self.swarm, question), question)
            self.assertEqual(request.call_count, 6)

    def test_busy_upstream_cannot_crowd_either_layer_out_of_a_combined_answer(self):
        self.projects(*feed.PROJECTS)
        responses = [([pull(repo, title="News for " + repo, when=NOW - 100 + i)], False)
                     for i, repo in enumerate(feed.PROJECTS)]
        with patch.object(community, "_request", side_effect=responses):
            for _ in feed.PROJECTS:
                feed.poll(self.swarm)
        general = feed.answer(self.swarm, "hey what's going on in sys, upstream stuff or roadmap")
        for phrase in ("Syscoin Core", "zkSYS", "Upstream", "Reference design"):
            self.assertIn(phrase, general)
        self.assertLessEqual(general.count("/pull/"), 4)
        self.assertIn("Upstream Bitcoin Core", feed.answer(self.swarm, "What's new in Bitcoin Core?"))
        self.assertIn("Syscoin Bridge", feed.answer(self.swarm, "any news on the bridge?"))
        self.assertNotIn("Syscoin Bridge", feed.answer(self.swarm, "latest Syscoin Core news"))
        self.assertNotIn("Core spending", feed.answer(self.swarm, "what's the roadmap for Pali?"))

    def test_named_bridge_news_keeps_the_repositories_and_matching_pr_numbers_separate(self):
        self.projects(SYS_BRIDGE, ZK_BRIDGE, SERVER)
        records = [([pull(repo, number=16, title=repo)], False) for repo in feed.PROJECTS]
        records += [(release(repo), False) for repo in feed.PROJECTS]
        with patch.object(community, "_request", side_effect=records) as requests:
            for i in range(len(records)):
                self.assertTrue(feed.poll(self.swarm))
                self.assertEqual(requests.call_count, i + 1)
            feed.init(self.path)
            self.assertFalse(feed.poll(self.swarm, now=NOW + 3599))
            for repo, other, label in ((SYS_BRIDGE, ZK_BRIDGE, "Syscoin Bridge"),
                                       (ZK_BRIDGE, SYS_BRIDGE, "zkSYS Bridge")):
                for name in (repo, repo.split("/")[1], label):
                    for prompt, path in ((f"Latest news on {name}?", "pull/16"),
                                         (f"Latest {name} releases?", "releases/tag/v3.2.1"),
                                         (f"Update on {name} PR #16?", "pull/16")):
                        with self.subTest(prompt=prompt):
                            answer = feed.answer(self.swarm, prompt)
                            self.assertIn(f"github.com/{repo}/{path}", answer)
                            self.assertNotIn(other, answer)
                            self.assertNotIn(SERVER, answer)
                for prompt in (f"{repo}#16", f"https://github.com/{repo}/pull/16"):
                    self.assertIn(f"github.com/{repo}/pull/16", feed.answer(self.swarm, prompt))
            both = feed.answer(self.swarm, "Latest news on zkSYS Bridge and Syscoin Bridge?")
            self.assertIn(ZK_BRIDGE, both)
            self.assertIn(SYS_BRIDGE, both)
            self.assertIn(SYS_BRIDGE, feed.answer(self.swarm, "Any news on the bridge?"))
            self.assertNotIn(ZK_BRIDGE, feed.answer(self.swarm, "Latest zkSYS releases?"))
            self.assertNotIn("/pull/", feed.answer(self.swarm, "Latest news about another/zksys-bridge?"))
            self.assertEqual(requests.call_count, len(records))

    def test_new_bridge_rows_respect_a_feed_wide_pause_during_upgrade(self):
        self.projects(SYS_BRIDGE)
        limited = community.FeedError("rate limited", retry_after=4800, platform_wide=True)
        with patch.object(community, "_request", side_effect=[([pull(SYS_BRIDGE)], False), limited]) as requests:
            self.assertTrue(feed.poll(self.swarm))
            self.assertFalse(feed.poll(self.swarm))
            with patch.dict(feed.PROJECTS, {ZK_BRIDGE: "zkSYS Bridge"}):
                feed.init(self.path)
                state = feed.state(self.path)
                self.assertEqual(state["items"][0]["repo"], SYS_BRIDGE)
                self.assertEqual(state["next_due"], NOW + 4800)
                self.assertFalse(feed.poll(self.swarm, now=NOW + 4799))
                self.assertEqual(requests.call_count, 2)

    def test_named_bridge_roadmap_does_not_borrow_general_zksys_plans(self):
        answer = feed.answer(self.swarm, "What's the roadmap for syscoin/zksys-bridge?")
        self.assertIn("No matching roadmap entry", answer)
        self.assertNotIn("Direct zkSYS settlement", answer)

    def test_manager_routes_named_bridge_activity_to_cache_and_pause_status_to_operations(self):
        from studio import manager, operations
        from studio.__main__ import Studio
        self.projects(SYS_BRIDGE, ZK_BRIDGE)
        with patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api", "HOME": str(self.path.parent)}, clear=True):
            swarm = Studio(self.path.parent, 1).swarm
            with patch.object(community, "_request", side_effect=[
                    ([pull(repo, number=16, title=repo)], False) for repo in feed.PROJECTS]):
                for _ in feed.PROJECTS:
                    self.assertTrue(feed.poll(swarm))
            with patch.object(community, "_request", side_effect=AssertionError("Unexpected network read")), \
                    patch.object(swarm, "_request", side_effect=AssertionError("Unexpected model call")):
                prompts = [("What's the latest on syscoin/zksys-bridge?", ZK_BRIDGE),
                           ("What's happening in syscoin/syscoin-bridge?", SYS_BRIDGE),
                           ("What's new in zkSYS Bridge?", ZK_BRIDGE),
                           ("Latest zkSYS Bridge PR #16?", ZK_BRIDGE)]
                for i, (prompt, repo) in enumerate(prompts):
                    reply = manager.respond(swarm, prompt, f"bridge-cache-{i}")
                    self.assertIn(f"github.com/{repo}/pull/16", reply["reply"]["text"])
                    self.assertEqual(reply["commissions"], [])
                for prompt in ("Is the zkSYS bridge paused?", "Latest zkSYS bridge pause flags?",
                               "What's the latest bridge health?", "What's the status of the zkSYS bridge?",
                               "Is the latest zkSYS bridge reading stale?"):
                    self.assertIn("bridge_routes", operations._topics(prompt), prompt)

    def test_manager_routes_news_locally_and_leaves_health_to_operations(self):
        from studio import manager, operations
        from studio.__main__ import Studio
        self.projects(SERVER)
        with patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True):
            swarm = Studio(self.path.parent, 1).swarm
            with patch.object(community, "_request", side_effect=[([pull(SERVER)], False), (release(SERVER), False)]):
                feed.poll(swarm)
                feed.poll(swarm)
            questions = {
                "latest zkSYS releases?": "v3.2.1",
                "what is happening in sys and zkSYS?": "Update wallet display",
                "latest Syscoin roadmap?": "Direct zkSYS settlement (Integration)",
                "what’s the post-quantum roadmap for Syscoin?": "Post-quantum ChainLocks (Integration)",
                "how's the zkSYS sequencer doing?": operations.state(self.path)["summary"],
            }
            with patch.object(community, "_request", side_effect=AssertionError("chat went online")), \
                    patch.object(swarm, "_request", side_effect=AssertionError("chat used a model")):
                for index, (prompt, expected) in enumerate(questions.items()):
                    answer = manager.respond(swarm, prompt, f"research-feed-manager-{index}")
                    self.assertIn(expected, answer["reply"]["text"])
                    self.assertEqual(answer["reply"]["source"], "local")
                    self.assertEqual(answer["commissions"], [])

    def test_exact_pr_uses_the_requested_record_and_subject_questions_fall_through(self):
        self.projects(CORE)
        records = [pull(number=635), pull(number=609, title="Change the balance label", when=NOW - 200)]
        with patch.object(community, "_request", return_value=(records, False)):
            feed.poll(self.swarm)
        self.assertEqual(len(feed.state(self.path)["items"]), 1)
        self.assertIn("/pull/635", feed.answer(self.swarm, "Latest Syscoin Core news?"))
        reply = feed.answer(self.swarm, "Latest update on Syscoin Core PR #609?")
        self.assertIn("/pull/609", reply)
        self.assertNotIn("/pull/635", reply)
        missing = feed.answer(self.swarm, "Latest update on Syscoin Core PR #9999?")
        self.assertIn("#9999", missing)
        self.assertNotIn("/pull/635", missing)
        for question in ("How does merged mining work on Syscoin?", "How does Syscoin merged mining work?",
                         "Are the new post-quantum ChainLocks active on Syscoin mainnet?"):
            self.assertIsNone(feed.answer(self.swarm, question))
