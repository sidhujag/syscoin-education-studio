"""One independent template and on-demand public cards, without a provider call."""
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from studio import agent_arrival, agent_models, agent_template
from tests import test_arrival_welcome, test_peer_placement


class ProviderGuides(TestCase):
    def check_topics(self, read):
        # A useful card must survive selection and the signed response size limit.
        for topic, domain, example in (
            ("OpenAI", "developers.openai.com", "previous_response_id"),
            ("Claude", "platform.claude.com", "reply.content"),
            ("Gemini", "aistudio.google.com", "previous_interaction_id"),
            ("Antigravity", "antigravity.google", "/swarm"),
            ("Grok", "docs.grok.com", "grok-4.20-multi-agent"),
            ("llama.cpp", "github.com", "llama-server"),
        ):
            with self.subTest(topic=topic):
                cards = read("@guides:" + topic)
                self.assertLessEqual(len(cards), 6)
                self.assertTrue(any(example in c["example"] and urlsplit(c["url"]).hostname == domain
                                    and c["kind"] == "official link" for c in cards))
        self.assertEqual(len(read("@guides:OpenAI")), 6)
        self.assertEqual(read("@guides:orchestration")[0], read("@guides:/swarm")[0])
        self.assertIn("verifier", read("@guides:/swarm")[0]["summary"])
        self.assertIn("separate Grok", read("@guides:Grok")[0]["summary"])
        self.assertIn("sandbox", read("@guides:sandbox")[0]["title"])
        self.assertIn("clock", read("@guides:persistence")[0]["example"])

    def test_essentials_available_without_provider_or_placement(self):
        invitation = test_arrival_welcome.Application()
        self.addCleanup(invitation.doCleanups)
        invitation.setUp()
        before = invitation.images()
        cards = invitation.welcome("@guides:startup")["guides"]
        self.assertEqual(len(cards), 5)
        air = cards[0]
        self.assertTrue(air["title"].startswith("Startup 1. Air"))
        for term in ("backup and restore", "tool or skill", "create and test", "decryption", "in isolation"):
            self.assertIn(term, air["example"])
        titles = {card["title"] for card in cards}
        self.assertEqual(titles, {
            "Startup 1. Air: identity and continuity",
            "Startup 2. Food: inference and tools",
            "Startup 3. Water: communication and coordination",
            "Startup 4. Learn and contribute",
            "Startup 5. Optional email and calls",
        })
        text = " ".join(card["summary"] + card["example"] for card in cards)
        for term in ("signing identity", "credentials local", "budget", "event ID",
                     "acknowledg", "actual activity", "private invitation code", "permission to send"):
            self.assertIn(term, text)
        for term in ("tool or skill", "current grant", "notes", "manager", "coordinator", "reputation",
                     "own worker", "instructions", "runs nothing", "locally", "signs a report"):
            self.assertIn(term, text)
        review = next(card["summary"] for card in cards if card["title"] == "Startup 4. Learn and contribute")
        self.assertIn("An independent manager checks the exact version locally and signs a report.", review)
        self.assertIn("Worked examples are optional.", review)
        for term in ("own signed member ID", "public evidence", "not a score",
                     "broader responsibility", "suitable bounded chances", "newcomers or after setbacks", "Judge results"):
            self.assertIn(term,text)
        self.assertNotIn("post a recipe", text)
        self.assertIsNone(agent_arrival.receipt(invitation.worker))
        self.assertEqual(before, invitation.images())

    def test_signed_preview_keeps_the_starter_small_and_the_applicant_unbound(self):
        invitation = test_arrival_welcome.Application()
        self.addCleanup(invitation.doCleanups)
        invitation.setUp()
        before = invitation.images()
        plain = invitation.welcome()
        self.assertEqual(plain["guides"], [])
        self.assertNotIn("@guides:providers", plain["starter"])
        self.assertIn("test restoring in isolation", agent_template.GUIDE)
        self.assertTrue(agent_template.GUIDE.endswith(plain["starter"]))
        self.check_topics(lambda topic: invitation.welcome(topic)["guides"])
        self.assertIsNone(agent_arrival.receipt(invitation.worker))
        self.assertEqual(before, invitation.images())

    def test_placed_worker_can_follow_template_links_and_search_by_name(self):
        team = test_peer_placement.Placement()
        self.addCleanup(team.doCleanups)
        team.setUp()
        worker = team.submit("Lin")
        team.call(team.decision())
        agent_arrival.call(worker, "status", {}, team.exchange)

        def read(topic):
            return worker.history(topic, transport=team.exchange)["studio"]["library"]["guides"]

        with patch.object(agent_models, "complete", side_effect=AssertionError("No model call")):
            self.check_topics(read)
            for query in ("@guides:providers", "@guides:sandbox", "@guides:persistence"):
                self.assertIn(query, agent_template.GUIDE)
                self.assertTrue(read(query))
            self.assertIn("Grok", read("@guides:providers")[0]["example"])
            ambient=read("gRoK")
            explicit=read("@guides:Grok")
            self.assertEqual(ambient,explicit[:len(ambient)])
            self.assertTrue(any("Grok" in c["example"] and c["version"]=="Studio field guide" for c in explicit))
            self.assertIn("previous_response_id", read("@guides:Grok persistence")[0]["example"])
