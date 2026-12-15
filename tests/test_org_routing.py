"""Organization requests in Manager are navigation only, even in Investigate mode."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import manager, org_store, organization
from studio.__main__ import Studio


class OrganizationRoutingTests(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"HOME": str(folder), "STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.swarm = Studio(folder, 1).swarm
        self.path = self.swarm.db_path
        for obj, method in ((self.swarm, "_request"), (organization, "read"), (organization, "act"),
                            (org_store, "database"), (self.swarm, "model_status")):
            self.enterContext(patch.object(obj, method, side_effect=AssertionError(method)))

    def test_guidance_records_only_the_local_chat_turn(self):
        requests = (
            ("Start the organization", "Start organization"),
            ("Please stop my organisation", "Stop"),
            ("Restart my organization", "Stop first"),
            ("Can you turn off the org?", "Stop"),
            ("Turn my organization on", "Start organization"),
            ("Turn our private org off", "Stop"),
            ("How do I change my organization's priorities?", "Direction"),
            ("Set the turn limit for my organization to 25", "Direction"),
            ("Enable read-only testnet checks for my org", "Direction"),
            ("Ask my coordinator to investigate the zkSYS bridge", "Queue message"),
            ("Tell the engineering manager to write a post for Reddit", "Queue message"),
            ("Send a message to my coordinator about private activity", "Queue message"),
            ("Hire a worker under the engineering manager", "Add direct report"),
            ("Hire a manager under my coordinator", "Add report"),
            ("Replace the marketing manager", "Manage"),
            ("Open my org chart", "Team"),
            ("Where can I see my organization?", "Team"),
            ("What's my coordinator working on?", "Work"),
            ("Show my organization’s decisions", "Decisions"),
            ("Is our organization running?", "status"),
        )
        with patch.object(self.swarm, "research_sources", side_effect=AssertionError("No paid planning")):
            for prompt, label in requests:
                with self.subTest(prompt=prompt):
                    ident = uuid4().hex
                    result = manager.respond(self.swarm, prompt, ident)
                    self.assertEqual(result["reply"]["source"], "local")
                    self.assertIn(label, result["reply"]["text"])
                    self.assertEqual(result["reply"]["links"],
                                     [{"kind": "organization", "id": "", "label": "Open Organization"}])
                    self.assertEqual(result["commissions"], [])
                    self.assertEqual(result["admin_receipts"], [])
                    self.assertEqual(manager.respond(self.swarm, prompt, ident), result)
                    self.assertEqual(manager.request_status(self.path, "message", ident)["result"], result)
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM manager_turns").fetchone()[0], len(requests))
            for table in ("manager_commissions", "runs", "outreach_campaigns"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_investigate_button_does_not_send_private_handoff_to_models(self):
        fragment = "the private video https://x.com/fixture/status/123456789012345678"
        result = manager.respond(self.swarm, "Ask my coordinator to investigate " + fragment, uuid4().hex,
                                 investigate=True)
        self.assertEqual(result["commissions"], [])
        self.assertIn("Queue message", result["reply"]["text"])
        self.assertNotIn(fragment, json.dumps(result["reply"]))
        self.assertEqual(manager._owner_history(self.path), [])
        details = manager.state(self.path, include_provider=False)
        self.assertIn(fragment, details["conversation"][0]["text"])
        self.assertIsNone(manager._reference_context("Use that video", details))
        follow = manager.respond(self.swarm, "Investigate that", uuid4().hex)
        self.assertFalse(follow["commissions"])
        self.assertNotIn(fragment, json.dumps(follow["reply"]))

    def test_normal_research_edit_and_desk_requests_are_unchanged(self):
        for question in (
                "What is the role of a research coordinator?",
                "Ask the research coordinator to review the assignment",
                "Show the coordinator stage of this investigation",
                "How is the coordinator for my investigation doing?",
                "How do decentralized autonomous organizations work?",
                "Edit the organization of my video",
                "Edit the Reddit draft about my organization's budget",
                "Add an org chart to my deck",
                "Write an article about hiring a worker under an engineering manager",
                "Draft a Reddit post about my organization",
                "Investigate Syscoin's engineering changes",
                "Explain the work of the engineering manager in the research paper",
                "Add an inbox note: Start my organization",
                "Add a note to Core Watch: Hire a worker under the engineering manager",
                "Revise preview [review-1]: Show my org chart",
                "Pause Core Watch"):
            with self.subTest(question=question):
                self.assertIsNone(manager._organization_reply(manager._admin_command(question)))
        result = manager.respond(self.swarm, "Have Core Watch research the organization of Syscoin releases",
                                 uuid4().hex)
        self.assertEqual(result["commission"]["desk_id"], "core-watch")
