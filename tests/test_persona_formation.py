from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from studio import personas
from studio.__main__ import Studio


def proposal(name="Evidence Review Lab", **overrides):
    desk = {
        "name": name,
        "beat": "Review source provenance and trace factual caveats in new education drafts.",
        "voice": "editorial",
        "repo": "syscoin/sys-docs",
        "hours": 4,
    }
    desk.update(overrides)
    return {
        "action": "form_desk",
        "subject": "Persistent evidence review",
        "reason": "A standing review desk would notice gaps between cited evidence and draft wording.",
        "note": "",
        "source_ids": ["auxpow-core"],
        "next_interest": "",
        "syscoin_value": "Give Syscoin readers reliable evidence and precise release caveats.",
        "team_assessment": {"disposition": "recruit", "reason": "No existing desk owns draft provenance across campaigns."},
        "desk_proposal": desk,
    }


class PersonaFormationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.swarm = Studio(Path(directory.name), 1).swarm
        self.path = self.swarm.db_path

    def roster(self):
        return {p["id"]: p for p in personas.state(self.path, self.swarm)["personas"]}

    def demo(self, decision, founder="core-watch"):
        with patch.object(personas, "_offline", return_value=decision):
            return personas.check(self.swarm, founder, "demo")

    def test_formation_is_one_live_check_and_has_durable_founder_provenance(self):
        result = proposal(hours=1)
        start = int(time.time())
        with patch.object(self.swarm, "model_available", return_value=True), \
                patch.object(personas, "_public_json", side_effect=OSError("offline")), \
                patch.object(self.swarm, "persona_decision", return_value=(result, 20, 10)) as decide:
            outcome = personas.check(self.swarm, "core-watch", "openai")
        decide.assert_called_once()
        context, schema, instructions = decide.call_args.args
        self.assertTrue(context["desk_formation"]["available"])
        self.assertIn("team_assessment", schema["required"])
        self.assertIn("On every check-in", instructions)
        self.assertIsNone(outcome["run_id"])
        self.assertIsNone(outcome["message_id"])
        ident = outcome["formed_desk_id"]
        self.assertRegex(ident, r"^desk-[0-9a-f]{32}$")

        personas.init(self.path)
        roster = self.roster()
        new = roster[ident]
        self.assertEqual("openai", new["mode"])
        self.assertEqual("Evidence Review Lab · AI desk", new["name"])
        self.assertEqual([], new["notes"])
        self.assertEqual([], new["decisions"])
        self.assertEqual({"demo": [], "openai": []}, new["memories"])
        self.assertGreaterEqual(new["next_due"], start + 3600)
        self.assertEqual("core-watch", new["formation"]["parent_id"])
        decision = roster["core-watch"]["decisions"][0]
        self.assertEqual(ident, decision["formed_desk_id"])
        self.assertEqual(decision["id"], new["formation"]["decision_id"])
        self.assertEqual(outcome["team_assessment"], decision["team_assessment"])
        self.assertEqual(20, decision["input_tokens"])
        self.assertEqual(["auxpow-core"], [r["id"] for r in new["formation"]["sources"]])

    def test_concurrent_founders_cannot_duplicate_the_mandate(self):
        ready = Barrier(2)
        def fixture(profile, catalog):
            ready.wait(timeout=5)
            return proposal("Evidence Review Lab" if profile["id"] == "core-watch" else "Evidence Provenance Desk")

        with patch.object(personas, "_offline", side_effect=fixture), ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda ident: personas.check(self.swarm, ident, "demo"),
                                     ("core-watch", "tanenbaum-lab")))
        self.assertCountEqual([r["action"] for r in outcomes], ["form_desk", "idle"])
        self.assertEqual(3, len(self.roster()))
        self.assertEqual("idle", self.demo(proposal())["action"])

    def test_demo_desk_is_independent_and_cannot_enter_live_mode(self):
        ident = self.demo(proposal())["formed_desk_id"]
        self.assertRegex(ident, r"^demo-desk-[0-9a-f]{32}$")
        self.assertEqual("field_note", personas.check(self.swarm, ident, "demo")["action"])
        with self.assertRaisesRegex(ValueError, "stays in Local demo"):
            personas.configure(self.path, ident, {"mode": "openai", "hours": 1, "enabled": True,
                                                "voice": "Voice", "beat": "Beat"})
        with self.assertRaisesRegex(ValueError, "stays in Local demo"):
            personas.add_note(self.path, ident, "A demo note does not become a live note.", "openai")
        with patch.object(self.swarm, "model_available", return_value=True), \
                patch.object(personas, "_public_json", side_effect=OSError("offline")), \
                patch.object(self.swarm, "persona_decision", return_value=(self._idle(), 0, 0)) as decide:
            with self.assertRaisesRegex(ValueError, "stays in Local demo"):
                personas.check(self.swarm, ident, "openai")
            result = personas.check(self.swarm, "tanenbaum-lab", "openai")
        decide.assert_called_once()
        context = decide.call_args.args[0]
        self.assertNotIn(ident, {row["id"] for row in context["team_roster"] + context["peer_desks"]})
        self.assertEqual({"disposition": "reuse", "reason": "The existing Core Watch desk has the relevant training."},
                         result["team_assessment"])
        self.assertEqual("idle", result["action"])

    def test_cap_and_validation_prevent_untrusted_or_unbounded_growth(self):
        with patch.dict("os.environ", {"STUDIO_PERSONA_LIMIT": "2"}):
            outcome = self.demo(proposal())
        self.assertEqual("idle", outcome["action"])
        self.assertIsNone(outcome["formed_desk_id"])
        self.assertIn("roster is full", outcome["reason"])
        cases = (
            proposal(repo="owners/personal-account"),
            proposal(voice="Imitate a named person."),
            proposal(name="@human_account"),
            proposal(hours=0),
            proposal(account="integration-id"),
        )
        for invalid in cases:
            with self.subTest(desk=invalid["desk_proposal"]):
                self.assertEqual("error", self.demo(invalid)["action"])
        private = "This private note includes unpublished personal facts about a confidential project."
        personas.add_note(self.path, "core-watch", private, "demo")
        self.assertEqual("error", self.demo(proposal(beat=private))["action"])
        self.assertEqual(2, len(self.roster()))

    def test_no_public_formation_fields_copy_a_private_token(self):
        token = "SecretBriefingWord"
        credential = "ghp_" + "testStagingValueOnlyA1b2c3d4e5f6g7h8i9j0"
        personas.add_note(self.path, "core-watch", token, "demo")
        personas.add_note(self.path, "core-watch", credential, "demo")
        for field in ("name", "beat", "voice", "subject", "reason", "syscoin_value", "next_interest"):
            with self.subTest(field=field):
                candidate = proposal()
                fields = candidate["desk_proposal"] if field in ("name", "beat", "voice") else candidate
                fields[field] += " " + token
                outcome = self.demo(candidate)
                self.assertEqual("error", outcome["action"])
                self.assertNotIn(token, json.dumps(outcome))
        leaked = proposal(beat="Review public evidence and teach readers how to verify it. " + credential)
        self.assertEqual("error", self.demo(leaked)["action"])
        allowed = proposal()
        allowed["team_assessment"]["reason"] = "Do not share " + token + " or " + credential
        allowed["note"] = credential
        result = self.demo(allowed)
        self.assertEqual("form_desk", result["action"])
        # Parent notes are intentionally separate from the public audit and child profile.
        persisted = self.roster()
        outward = json.dumps([persisted[result["formed_desk_id"]], persisted["core-watch"]["decisions"]])
        self.assertNotIn(token, outward)
        self.assertNotIn(credential, outward)
        self.assertIn("Private details", result["team_assessment"]["reason"])

    def test_source_led_desk_keeps_original_voice_without_watching_a_release(self):
        voice = "Begin with a counterexample, then reconstruct the shared assumptions in plain language."
        draft = proposal("Proof Assumptions", repo="", voice=voice,
                         beat="Compare cryptographic assumptions and explain which conclusions change when a premise changes.")
        with patch.object(self.swarm, "model_available", return_value=True), \
                patch.object(personas, "_public_json", side_effect=OSError("offline")) as release, \
                patch.object(self.swarm, "persona_decision", side_effect=[(draft, 0, 0), (self._idle(), 0, 0)]):
            formed = personas.check(self.swarm, "core-watch", "openai")["formed_desk_id"]
            self.assertEqual("idle", personas.check(self.swarm, formed, "openai")["action"])
        release.assert_called_once_with("repos/syscoin/syscoin/releases/latest")
        desk = self.roster()[formed]
        self.assertEqual("", desk["repo"])
        self.assertEqual("Proof Assumptions · AI desk", desk["name"])
        self.assertIn(voice, desk["voice"])

    def test_private_codenames_are_blocked_without_filtering_shared_technical_terms(self):
        notes = (
            "Please keep the internal codename Paper Lantern confidential until the owner chooses to discuss plans for next quarter.",
            'The private label is "violet meadow" and refers to a decision we have not discussed publicly.',
            "Review ordinary proof evidence and chain locks in published Syscoin documentation when the team meets next.",
        )
        for note in notes:
            personas.add_note(self.path, "core-watch", note, "demo")
        self.assertEqual("error", self.demo(proposal("Paper Lantern Evidence"))["action"])
        self.assertEqual("error", self.demo(proposal(voice="Organize the teaching around violet meadow."))["action"])
        public = proposal("Proof Evidence and Chain Locks")
        public["team_assessment"]["reason"] = "The useful role is discussed under Paper Lantern."
        result = self.demo(public)
        self.assertEqual("form_desk", result["action"])
        self.assertNotIn("Paper Lantern", result["team_assessment"]["reason"])

    def test_maximum_roster_sends_a_bounded_relevant_team_context(self):
        desks = [{"id": f"desk-{i:032x}", "name": "變" * 48, "enabled": True, "beat": "問" * 300} for i in range(256)]
        desks[-1]["beat"] = "Review recurring post-quantum proof assumptions."
        shortlist, peers = personas._team_context(desks, "post-quantum proof assumptions", desks)
        self.assertEqual(desks[-1]["id"], shortlist[0]["id"])
        self.assertEqual(32, len(shortlist))
        self.assertEqual({d["id"] for d in shortlist}, {d["id"] for d in peers})
        self.assertLess(len(json.dumps([shortlist, peers]).encode("ascii")), 48_000)

    def _idle(self):
        return {
            "action": "idle", "subject": "Quiet review", "reason": "No new evidence this time.",
            "note": "", "source_ids": [], "next_interest": "", "syscoin_value": "",
            "team_assessment": {"disposition": "reuse", "reason": "The existing Core Watch desk has the relevant training."},
        }


if __name__ == "__main__":
    unittest.main()
