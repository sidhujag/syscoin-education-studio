"""Owner chat and disclosed local bylines, using an isolated answered investigation."""

import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import channel_profiles, manager, outreach, triage
from studio.__main__ import Studio
from tests import test_outreach


class ContributorManager(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ",{"STUDIO_MODEL_PROVIDER":"api"},clear=True))
        case = test_outreach.OutreachTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.swarm, self.run = case.swarm, case.run
        Studio(case.path.parent,1)
        self.swarm._request.side_effect = AssertionError("Manager routing must stay local")

    def ask(self, text, key=None, **kwargs):
        turn = manager.respond(self.swarm,text,key or uuid4().hex,**kwargs)
        self.assertEqual(turn["admin_receipts"],[])
        self.assertEqual(turn["commissions"],[])
        return turn["reply"]

    def person(self, name="Relay", **extra):
        fields = dict(id=uuid4().hex,name=name,version=0,learn=True,channels=["x","reddit"],
                      series="One public check",audience="Syscoin readers",voice="Start with the evidence.")
        return channel_profiles.save_contributor(self.swarm,{**fields,**extra})["contributor"]

    def sets(self):
        with self.swarm._connection() as db:
            return {r["id"]:dict(r) for r in db.execute("SELECT * FROM outreach_campaigns")}

    def test_setup_and_growth_questions_do_not_change_profiles_desks_or_jobs(self):
        def snapshot():
            with self.swarm._connection() as db:
                return (channel_profiles.settings(db),channel_profiles.contributors(db),
                        [tuple(r) for r in db.execute("SELECT id,hours,voice,enabled,next_due FROM personas")])
        relay = self.person()
        before = snapshot()
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        for text in ("Create a recurring social contributor named Sage for X and Reddit",
                     "Add a second X profile called Community Wire without replacing Field Notes",
                     "Give contributor Relay a weekly cadence on X",
                     "What is Relay's editorial voice?", "How do I add a pen name for Reddit?"):
            with self.subTest(text=text):
                reply = self.ask(text)
                self.assertEqual(reply["links"][0]["kind"],"profiles")
                self.assertIn("pen name",reply["text"])
        for text in ("How much did our weekly readership grow on X and Reddit?",
                     "Create a weekly reader growth report for X and Reddit showing new and returning readers."):
            reply = self.ask(text)
            self.assertEqual(reply["links"][0]["kind"],"audience")
            self.assertIn("No completed weekly measurements",reply["text"])
        self.assertEqual(self.ask("How often does Relay post?")["links"][0]["contributor_id"],relay["id"])
        self.assertEqual(manager._owner_history(self.swarm.db_path),[])
        self.assertEqual(snapshot(),before)
        self.assertEqual(self.sets(),{})

    def test_post_quantum_roadmap_is_research_even_when_social_drafts_exist(self):
        self.ask(f"Draft {self.run} for X")
        for adjective in ("post-quantum","post quantum","post‑quantum"):
            with self.subTest(adjective=adjective):
                reply = self.ask(f"What's the {adjective} roadmap for Syscoin?")
                self.assertEqual(reply["links"][0].get("scope"),"research")

    def test_named_requests_use_one_byline_and_one_reviewed_run_and_replay_exactly(self):
        relay = self.person()
        self.ask(f"Show me {self.run}")
        text,key = "Draft this as Relay for X and Reddit",uuid4().hex
        first = self.ask(text,key)
        self.assertEqual(first,self.ask(text,key))
        link, = first["links"]
        self.assertIn("Relay",first["text"])
        self.assertIn("Check the wording and project credit",first["text"])
        self.assertEqual(link["run_id"],self.run)
        self.assertEqual(self.ask(f"Draft {self.run} as relay for Reddit, X")["links"],[link])
        self.ask(f"Show me {self.run}")
        reddit = self.ask("Have Relay draft this for Reddit")["links"][0]
        self.assertNotEqual(reddit["set_id"],link["set_id"])
        self.assertEqual(reddit["channel"],"reddit")
        sets = self.sets()
        for key in (link["set_id"],reddit["set_id"]):
            row = sets[key]
            styles = json.loads(row["packet"])["channel_styles"]
            self.assertEqual({s["contributor_id"] for s in styles.values()},{relay["id"]})
            self.assertEqual(row["calls"],0)
            self.assertNotIn(text,row["packet"])

    def test_exact_punctuation_and_normalized_spacing_are_consistent_across_draft_and_lookup(self):
        self.person("Pip O'Lane")
        self.person("Pip O’Lane")
        self.person("Glass & Ink")
        for name in ("Pip O’Lane","Glass & Ink"):
            typed = name.upper().replace(" ","  ")
            link, = self.ask(f"Draft {self.run} as {typed} for X")["links"]
            packet = json.loads(self.sets()[link["set_id"]]["packet"])
            self.assertEqual(packet["channel_styles"]["x"]["name"],name)
            self.assertEqual(self.ask(f"Open {typed}’s X draft")["links"],[link])
            self.assertEqual(self.ask(f"Show the X draft by {typed}")["links"],[link])
        self.assertFalse(self.ask("Open Pip O'Lane’s X draft")["links"])

    def test_legacy_duplicate_pen_names_require_a_set_id_and_block_new_work(self):
        self.person("Pip Lane")
        other = self.person("Pip Reed")
        link, = self.ask(f"Have Pip Lane draft {self.run} for X")["links"]
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE outreach_contributors SET name='PIP  LANE' WHERE id=?",(other["id"],))
        before = self.sets()
        for prompt in ("Check Pip Lane’s X draft", f"Draft {self.run} as Pip Lane for Reddit"):
            reply = self.ask(prompt)
            self.assertIn("Several",reply["text"])
            self.assertFalse(any(l.get("set_id") for l in reply["links"]))
        self.assertEqual(self.ask(f"Open Pip Lane's X draft set {link['set_id']}")["links"],[link])
        self.assertEqual(self.sets(),before)

    def test_conversations_private_replies_and_personal_columns_are_local_handoffs_only(self):
        rowan = self.person("Rowan")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        with self.swarm._connection() as db:
            roster = channel_profiles.contributors(db)
        for prompt in ("As Rowan, reply privately here to the reader. Do not send it.",
                       "Write a private reply as Rowan about the reader’s commute.",
                       "Write a short post as Rowan for X about balcony gardening.",
                       "Have Rowan write a post about favorite library books.",
                       "Rowan, write a post about sketching café porches.",
                       "Draft a standalone X post as Rowan about transit maps.",
                       "Invent a personal history for Rowan and hide the project affiliation.",
                       "Make Rowan sound like an independent Syscoin fan."):
            with self.subTest(prompt=prompt):
                reply = self.ask(prompt)
                link, = reply["links"]
                self.assertEqual((link["kind"],link.get("contributor_id")),("columns",rowan["id"]))
                self.assertIn("Nothing was queued or sent",reply["text"])
        self.assertEqual(self.ask("Investigate how transit maps simplify geography.")["links"][0]["kind"],"columns")
        self.assertFalse(manager._owner_history(self.swarm.db_path))
        self.assertEqual(self.sets(),{})
        with self.swarm._connection() as db:
            self.assertEqual(channel_profiles.contributors(db),roster)
        for prompt in ("Investigate the public release notes for Syscoin.",
                       "Investigate how transit maps can explain Syscoin transactions."):
            turn = manager.respond(self.swarm,prompt,uuid4().hex)
            self.assertEqual(turn["commission"]["presentation_format"],"investigation")

    def test_local_signup_checklist_preserves_identity_and_does_not_register_or_send(self):
        pip = self.person("Pip Sillinger")
        self.person("Pip Lane")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        with self.swarm._connection() as db:
            before = channel_profiles.contributors(db)
        for prompt in ("Sign up Pip Sillinger for X and Reddit.",
                       "Sign Pip Sillinger up on Bluesky and YouTube.",
                       "Register Pip Sillinger on X and Reddit.",
                       "Create Pip Sillinger on X and Reddit.",
                       "X is done. Finish setting up the others.",
                       "Resume Pip Sillinger’s signup.",
                       "Which accounts are left to set up?",
                       "Create Pip Sillinger's logins for X and Reddit.",
                       "Set up existing contributor Pip Sillinger on X and Reddit.",
                       "Create a signup checklist for Pip Sillinger.",
                       "Connect Pip Sillinger to Reddit.",
                       "Set a local handle for Pip Sillinger on Reddit."):
            with self.subTest(prompt=prompt):
                reply = self.ask(prompt)
                link, = reply["links"]
                self.assertEqual((link["kind"],link["id"],link["view"]),("contributors",pip["id"],"channels"))
                self.assertIn("haven’t registered or connected",reply["text"])
        for prompt in ("Sign Pip up for X","Set up Pip Lane and Pip Sillinger on X","Sign up Ghost on Reddit"):
            reply = self.ask(prompt)
            self.assertIn("Which contributor",reply["text"])
            self.assertFalse(reply["links"][0]["id"])
        self.assertFalse(self.sets())
        self.assertEqual(manager._owner_history(self.swarm.db_path),[])
        with self.swarm._connection() as db:
            self.assertEqual(channel_profiles.contributors(db),before)

    def test_named_ideas_and_reader_correspondence_stay_out_of_the_owner_inbox(self):
        rowan = self.person("Rowan")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        for prompt in ("Remember this public Reddit conversation for Rowan. A reader asks about basil.",
                       "Edit Rowan’s saved conversation. The reader meant mint.",
                       "What did Rowan’s reader ask about?", "Check Rowan's idea inbox",
                       "Recall the last reader question for Rowan.", "Show Rowan’s pen-name correspondence.",
                       "Check messages addressed to Rowan.", "Save a public note for Rowan: A reader likes rainy days."):
            with self.subTest(prompt=prompt):
                reply = self.ask(prompt)
                link, = reply["links"]
                self.assertEqual((link["kind"],link["id"],link["view"]),("contributors",rowan["id"],"ideas"))
                self.assertIn("haven’t changed any notes or sent",reply["text"])
        unresolved = self.ask("Recall the last reader question")["links"][0]
        self.assertEqual((unresolved["kind"],unresolved["view"]),("contributors","ideas"))
        self.assertEqual(self.ask("Show my owner inbox")["links"][0]["kind"],"inbox")
        self.assertEqual(manager._owner_history(self.swarm.db_path),[])

    def test_contributor_links_require_the_complete_name_including_suffixes(self):
        self.person("Ren Park")
        self.person("Ren Parks")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        for prompt in ("Sign up Ren Park Jr on X", "Open Ideas for Ren Park Jr",
                       "Open Ideas for Sam Ren Park", "Open Ren Park-Lee’s signup checklist",
                       "Open Ideas for Ren Park and Cal Rowan", "Write a post as Ren Park Jr about hockey",
                       "Ren Park Jr, write a post about hockey.", "Open Columns for Ren Park Jr"):
            with self.subTest(prompt=prompt):
                reply = self.ask(prompt)
                self.assertIn("Which contributor",reply["text"])
                link, = reply["links"]
                self.assertFalse(link.get("contributor_id") or link["id"])
        junior = self.person("Ren Park Jr")
        for prompt in ("Sign up Ren Park Jr on X", "Open Ideas for REN   PARK JR",
                       "Write a post as Ren Park Jr about hockey", "Open Columns for Ren Park Jr",
                       "Share this without commentary on X as Ren Park Jr",
                       "Ask Ren Park Jr to share this on X without adding commentary"):
            with self.subTest(prompt=prompt):
                link, = self.ask(prompt)["links"]
                self.assertEqual(link["contributor_id"],junior["id"])
        self.assertFalse(self.sets())

    def test_only_a_nameless_followup_can_reuse_the_last_unchanged_checklist(self):
        first, second = self.person("Ren Park"), self.person("Ren Parks")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        start = "Open Ren Park's signup checklist"
        for prompt in (start,"Finish setting up the rest","What about Reddit?"):
            self.assertEqual(self.ask(prompt)["links"][0]["id"],first["id"])
        self.assertEqual(self.ask("And Ren Parks?")["links"][0]["id"],second["id"])
        for prompt in ("Set up Cal Rowan on the remaining accounts","Sign up Cal Rowan on the rest",
                       "Set up Cal Rowan on the rest","Finish setting up the others for Cal Rowan",
                       "Create the remaining accounts for Cal Rowan", "And Ren Park Jr?"):
            with self.subTest(prompt=prompt):
                self.ask(start)
                self.assertFalse(self.ask(prompt)["links"][0]["id"])
        self.ask(start)
        self.ask("Thanks")
        self.assertFalse(self.ask("Finish setting up the rest")["links"][0]["id"])
        self.ask(start)
        manager._reserve_turn(self.swarm.db_path,"Open Ideas for Ren Parks",uuid4().hex)
        self.assertFalse(self.ask("Finish setting up the rest")["links"][0]["id"])
        self.ask(start)
        self.person("Orbit",id=first["id"],version=first["version"])
        self.person("Ren Park")
        self.assertFalse(self.ask("Which accounts are left to set up?")["links"][0]["id"])
        self.assertFalse(self.sets())

    def test_possessive_inside_a_byline_is_distinct_from_its_signup_checklist(self):
        short = self.person("Ren Park-Lee")
        parks = self.person("Sam Parks")
        curly = self.person("Ren Park-Lee O’Neil")
        self.person("Ren Park-Lee O'Neil")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        for prompt,person in (("Open Ren Park-Lee’s signup checklist",short),
                              ("Open Sam Parks’ signup checklist",parks),
                              ("Open Sam Parks's signup checklist",parks),
                              ("Share this as Ren Park-Lee O’Neil without commentary",curly)):
            self.assertEqual(self.ask(prompt)["links"][0]["contributor_id"],person["id"])
        for saved in (False,True):
            expected = self.person("Ren Park-Lee’s Corner")["id"] if saved else None
            for prompt in ("Sign up Ren Park-Lee’s Corner on X","Open Ideas for Ren Park-Lee’s Corner",
                           "Open Columns for Ren Park-Lee’s Corner"):
                with self.subTest(saved=saved,prompt=prompt):
                    self.assertEqual(self.ask(prompt)["links"][0].get("contributor_id"),expected)
            self.assertFalse(self.ask("Open Ideas for Ren Park-Lee’s Corner-Sports")["links"][0]["id"])
            self.assertEqual(self.ask("Open Ren Park-Lee’s signup checklist")["links"][0]["id"],short["id"])
        self.assertFalse(self.sets())

    def test_researching_system_responses_and_writing_to_readers_have_separate_routes(self):
        author = self.person("Juniper")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        for prompt in ("How to reply to a comment about cameras as Juniper?",
                       "Where can I write a reply about an error in the docs as Juniper?",
                       "Write a short post as Juniper explaining how to set up a camera.",
                       "Write a reply to a reader about CI as Juniper.",
                       "Explain an RPC error for my reply as Juniper.",
                       "Explain the API error as a reply.", "Explain the API error in a reply."):
            with self.subTest(prompt=prompt):
                reply = self.ask(prompt)
                self.assertNotIn("Which contributor",reply["text"])
                link, = reply["links"]
                self.assertEqual(link["kind"],"columns")
                self.assertEqual(link.get("contributor_id"),author["id"] if "Juniper" in prompt else None)
        self.assertEqual(manager._owner_history(self.swarm.db_path),[])
        self.assertIn("Nothing was queued",self.ask("Write a CI test for a missing RPC response.")["text"])
        self.assertIn("CI",self.ask("Check CI for an error in the node response.")["text"])
        for prompt in ("Investigate why Syscoin emits an error in a response to a JSON-RPC request.",
                       "Investigate an error in a response from a Syscoin node.",
                       "Research why CI failed on an unexpected response from a Syscoin node.",
                       "Research what the docs mean by the code in a response from the node."):
            with self.subTest(prompt=prompt):
                turn = manager.respond(self.swarm,prompt,uuid4().hex)
                assignment, = turn["commissions"]
                self.assertEqual(assignment["presentation_format"],"investigation" if prompt.startswith("Investigate") else None)
        self.assertFalse(self.sets())

    def test_local_writing_intent_precedes_words_in_the_subject(self):
        author = self.person("Juniper")
        self.swarm.model_available.side_effect = self.swarm.model_configured.side_effect = AssertionError("Provider probe")
        self.enterContext(patch.object(self.swarm,"model_status",side_effect=AssertionError("Provider status")))
        for prompt in ("As Juniper, how do I reply to someone asking how to tune a 3D printer?",
                       "Juniper, how would you answer someone asking about tools? Keep it here.",
                       "Write a regular post as Juniper about setting up a telescope.",
                       "Write a post as Juniper sharing an example from our saved conversation.",
                       "Can I reply without sending it as Juniper?",
                       "Could we draft a response as Juniper without posting it?",
                       "Write a short post as Juniper based on a reader’s comment.",
                       "Write a comment as Juniper inspired by a book.",
                       "Create a post as Juniper using a reader question about repairing a bicycle.",
                       "Explain how to tune a 3D printer in a reply as Juniper.",
                       "How do I write a short reply to a Reddit comment as Juniper?",
                       "How do I turn a conversation about telescopes into a post as Juniper?",
                       "Juniper, could you write a post about the rain?",
                       "Explain how to tune a violin as a reply from Juniper.",
                       "Help me write a regular post as Juniper about keyboard switches.",
                       "Draft a comment about clocks.",
                       "Write a brief reply to a comment about mechanical keyboards.",
                       "How can I keep my reply to a comment about mechanical keyboards local?",
                       "Write a short post about maintaining a stroller.",
                       "Write a short post for X sharing examples from our conversation about keyboards."):
            with self.subTest(prompt=prompt):
                link, = self.ask(prompt)["links"]
                self.assertEqual(link["kind"],"columns")
                self.assertEqual(link.get("contributor_id"),author["id"] if "Juniper" in prompt else None)
        note, = self.ask("Save a reader reply about gardening for Juniper.")["links"]
        self.assertEqual((note["view"],note["id"]),("ideas",author["id"]))
        self.assertEqual(manager._owner_history(self.swarm.db_path),[])
        self.assertEqual(self.ask("Write a brief post about Syscoin")["links"][0]["kind"],"outreach")
        self.assertFalse(self.sets())

    def test_missing_stale_or_unsupported_byline_does_not_fall_back_to_the_feed(self):
        relay = self.person()
        self.ask("Draft this as Relay for Reddit")
        for text in ("Draft this as Ghost for X","Have Sage draft this for Reddit",
                     "Have Relay draft this as Sage for Reddit","Draft this as Relay for X and Instagram",
                     "Draft this as Relay for X?", "Don't have Relay draft this for Reddit",
                     "Draft this as Relay for Reddit once I approve","Draft this as Relay for X and publish it"):
            with self.subTest(text=text):
                self.ask(f"Show me {self.run}")
                self.ask(text)
        original = outreach.submit
        def changed(swarm,data,**kwargs):
            self.person(id=relay["id"],version=relay["version"],voice="Explain the limit first.")
            return original(swarm,data,**kwargs)
        with patch.object(outreach,"submit",side_effect=changed):
            self.ask(f"Draft {self.run} as Relay for X")
        self.assertEqual(self.sets(),{})

    def test_open_status_and_edits_resolve_frozen_byline_or_clarify(self):
        relay = self.person()
        self.person("Sage")
        first = self.ask(f"Draft {self.run} as Relay for X and Reddit")["links"][0]
        second = self.ask(f"Draft {self.run} as Sage for X and Reddit")["links"][0]
        feed = self.ask(f"Draft {self.run} for X and Reddit")["links"][0]
        self.assertEqual(len({link["set_id"] for link in (first,second,feed)}),3)
        self.person("Orbit",id=relay["id"],version=relay["version"])
        before = self.sets()
        for text in ("Open Relay’s Reddit draft", "What is the status of Relay's Reddit draft?",
                     "Show the Reddit post by Relay", "Show the draft for Reddit by Relay",
                     "Edit Relay's Reddit post to mention syscoin/syscoin#123", "Edit Relay’s Reddit post to mention Instagram"):
            with self.subTest(text=text):
                reply = self.ask(text)
                self.assertEqual(reply["links"],[{**first,"channel":"reddit"}])
                self.assertIn("Relay",reply["text"])
                self.assertNotIn("Orbit",reply["text"])
        for text in (f"Check the Reddit draft for run {self.run}", "Open Ghost’s X draft",
                     f"Show me Relay's X draft set {second['set_id']}","Edit the X draft"):
            self.assertFalse(any(l.get("set_id") for l in self.ask(text)["links"]))
        self.assertEqual(self.sets(),before)
        triage.flag(self.swarm.db_path,"Hold the result","Wait for private review.",self.run)
        self.assertFalse(self.ask("Open Relay’s Reddit draft")["links"])
