"""Aster navigation is local even when the owner chooses Investigate."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import manager, operations, operator_feed, org_store, organization, triage
from studio.__main__ import Studio
from tests.test_manager_investigation import ANSWER, QUESTION


class ManagerAsterTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"HOME":str(root), "STUDIO_MODEL_PROVIDER":"api",
                                                  "OPENAI_API_KEY":"test-placeholder"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection")))
        self.swarm = Studio(root, 1).swarm
        self.path = self.swarm.db_path
        for obj, name in ((self.swarm,"_request"), (organization,"read"), (organization,"act"),
                          (org_store,"database")):
            self.enterContext(patch.object(obj,name,side_effect=AssertionError(name)))

    def handoff(self, text, investigate=False):
        key = uuid4().hex
        with patch.object(self.swarm,"research_sources",side_effect=AssertionError("No public planning")), \
                patch.object(self.swarm,"model_status",side_effect=AssertionError("No provider checks")):
            result = manager.respond(self.swarm,text,key,investigate=investigate)
            self.assertEqual(manager.respond(self.swarm,text,key,investigate=investigate),result)
            self.assertEqual(manager.request_status(self.path,"message",key)["result"],result)
        self.assertEqual(result["commissions"],[])
        self.assertEqual(result["admin_receipts"],[])
        self.assertEqual(result["reply"]["source"],"local")
        return result

    def answer(self, status="answered", **updates):
        # Write a synthetic, fully local investigation with one frozen citation.
        ident = self.swarm.create_run(QUESTION,2,"openai",presentation_format="investigation")
        source = self.swarm.catalog["auxpow-core"]
        result = {**ANSWER,"sources":[{key:source[key] for key in ("id","url","title","status")}],
                  "evidence":[{"id":"E1","source_id":"auxpow-core","quote":source["excerpt"].strip()[:150]}],**updates}
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status=?,result=?,updated_at=? WHERE id=?",
                       (status,json.dumps(result),time.time(),ident))
        return ident

    def test_private_handoffs_never_commission_or_open_organization(self):
        for text in ("Aster, what needs attention across Studio?", "What needs my attention across Studio?",
                     "Show me Aster’s overview", "Brief Aster on engineering and marketing",
                     "Give the checked research to Aster", "What is Mika working on?",
                     "What's Romi Tejada working on today?", "Please brief Aster Venn on Engineering",
                     "Ask Mika to check a private draft", "Tell Aster to investigate PR #609",
                     "Aster, please investigate our private draft", "Aster, what is Romi up to?"):
            for explicit in (False,True):
                with self.subTest(text=text,explicit=explicit):
                    reply = self.handoff(text,explicit)["reply"]
                    link, = reply["links"]
                    self.assertEqual((link["kind"],link["id"]),("organization","studio"))
                    self.assertNotIn("run_id",link)
                    self.assertNotIn("private draft",json.dumps(reply))
        self.assertEqual(manager._owner_history(self.path),[])
        mixed = self.handoff(f"Give research {uuid4().hex} and {uuid4().hex} to Aster",True)
        self.assertNotIn("run_id",mixed["reply"]["links"][0])
        self.assertEqual(manager._owner_history(self.path),[])
        with self.swarm._connection() as db:
            for table in ("runs","manager_commissions","outreach_campaigns"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_brief_creation_review_and_standup_requests_never_start_research(self):
        briefs = (
            "Brief Aster on Syscoin merge mining.", "Write a brief for Aster about Syscoin merge mining.",
            "Create a brief for Aster on Syscoin merge mining.", "Create a private brief for Aster about Syscoin merge mining.",
            "Create a new Aster brief for Engineering and Marketing.", "Draft a brief for Aster on zkSYS.",
            "Prepare an engineering brief for Aster on merge mining.", "Create a marketing brief for Aster about Pali.",
            "Write Aster a brief about merge mining.", "Send Aster a brief on merge mining.",
            "Add a brief for Aster about merge mining.", "Ask Engineering to review our latest bridge code.",
            "Ask Marketing to prepare a draft about Syscoin.", "Have Engineering and Marketing coordinate with Aster.",
            "Give engineering and marketing a brief about Syscoin.", "Tell Aster to check the engineering brief.",
            "Aster, create a brief for marketing about Syscoin mining.", "Aster, write a report for engineering.",
            "Aster, draft a brief for Engineering and Marketing.", "Aster, coordinate engineering and marketing.",
            "Give this investigation to Mika.", "Brief Aster on the checked result.",
            "Please prepare a new private brief for Aster Venn about syscoin/syscoin#609.",
            "Draft an Engineering brief for Aster and attach the latest findings.",
            "Write up a short technical brief for Aster on merge mining",
            "Create an Engineering and Marketing brief for Aster", "Make me a private Aster brief",
            "Create a brief in Aster’s desk", "Brief Engineering & Marketing with Aster’s checked sources",
            "Create a studio brief to send to Aster.",
        )
        reviews = ("Review Aster’s latest brief.", "Check Aster's open briefs.", "Show me Aster’s briefs.",
                   "Show Aster's open projects.", "Review the marketing brief from Aster.",
                   "Check the status of Aster’s engineering brief.", "Aster, can you look at my latest brief?")
        overview = ("Aster, what needs my review?", "Aster, open your overview.", "Can I open Aster's desk?")
        standup = ("Aster, take me to Standup.", "Aster, get my team ready for standup.",
                   "Open Aster’s Standup.", "Open the Organization standup.")
        for prompt in (*briefs,*reviews,*overview,*standup,"Show me the Organization’s marketing lead."):
            for investigate in (False,True):
                with self.subTest(prompt=prompt,investigate=investigate):
                    reply = self.handoff(prompt,investigate)["reply"]
                    link, = reply["links"]
                    self.assertEqual(link["kind"],"organization")
                    if prompt in briefs or prompt in reviews or prompt in overview:
                        self.assertEqual(link["id"],"studio")
                    if prompt in standup:
                        self.assertIn("Standup",reply["text"])
                    if prompt in briefs:
                        self.assertEqual(link["label"],"Brief Aster")
                        self.assertIn("haven’t saved",reply["text"])
                    if prompt in reviews:
                        self.assertIn("History",reply["text"])
        self.assertEqual(manager._owner_history(self.path),[])
        with self.swarm._connection() as db:
            for table in ("runs","manager_commissions","outreach_campaigns"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_meeting_actions_are_private_navigation_and_never_attendance(self):
        for prompt in (
            "Aster, please join the Google Meet at 11.", "Aster, run the daily standup for our team.",
            "Ask the team to join the 11am standup.", "Tell Aster to join the 11am standup.",
            "Aster, schedule a private call with Mika.", "Open Aster’s Standup.",
            "Have the coordinator host our morning stand-up.", "Could you have Aster Venn lead our standup?",
            "Hey Aster, please join https://meet.google.com/abc-defg-hij.", "Did Aster join our call?",
            "Can Aster rejoin our Meet?", "Aster, are you in the Google Meet?",
            "Aster, leave the meeting.", "Show me our private Standup.",
            "Can you invite Aster to our daily standup?", "Send Aster the Google Meet invitation.",
            "Aster, https://meet.google.com/abc-defg-hij", "Aster, hop on the Google Meet now.",
        ):
            for investigate in (False,True):
                with self.subTest(prompt=prompt,investigate=investigate):
                    reply = self.handoff(prompt,investigate)["reply"]
                    self.assertEqual(reply["links"],[{"kind":"organization","id":"room","label":"Open Standup"}])
                    self.assertIn("consent",reply["text"])
                    self.assertIn("I haven’t",reply["text"])
                    self.assertNotIn("abc-defg-hij",json.dumps(reply))
                    self.assertNotIn("Aster is in",reply["text"])
        self.assertEqual(manager._owner_history(self.path),[])

    def test_department_is_the_addressee_even_when_the_task_mentions_a_private_standup(self):
        briefs = (
            "Ask Engineering to review our latest bridge code.",
            "Ask the engineering team to review our latest bridge code.",
            "Aster, have Engineering own the developer quickstart and Marketing prepare a launch.",
            "Have Engineering fix the SDK example from our private standup.",
            "Have marketing turn our private build notes into a draft.",
            "Tell the marketing team to make a Reddit post about our Syscoin fix.",
            "Have Aster take over day-to-day engineering and marketing.",
            "Ask our engineers to reproduce the Syscoin build failure.",
            "Tell Marketing to cover tomorrow's release of Syscoin.",
            "Send my private workshop notes to Marketing.",
            "Have Engineering test this change and Marketing explain it.",
            "Ask Engineering and Marketing to coordinate on the Syscoin release.",
            "Aster, delegate our private Syscoin build issue to Engineering.",
            "Ask Mika to check a private draft", "Have our marketing team polish a meeting recap.",
            "Let’s have our engineers document the call from our private stand-up.",
            "Give the engineering team our private workshop notes.",
            "Send the marketing team our private call transcript.",
            "Ask Aster to turn our standup into a post.",
        )
        contacts = ("Assign the quickstart regression to the engineering lead.",
                    "Have the developers test the new Syscoin quickstart.")
        for prompt in (*briefs,*contacts):
            for investigate in (False,True):
                with self.subTest(prompt=prompt,investigate=investigate):
                    reply = self.handoff(prompt,investigate)["reply"]
                    link, = reply["links"]
                    self.assertEqual(link["kind"],"organization")
                    self.assertEqual(link["id"],"studio" if prompt in briefs else "")
                    self.assertIn("Brief Aster" if prompt in briefs else "Queue message",reply["text"])
                    self.assertNotIn("private build",reply["text"])
        self.assertEqual(manager._owner_history(self.path),[])
        with self.swarm._connection() as db:
            for table in ("runs","manager_commissions","outreach_campaigns"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_room_terms_preserve_the_activity_report_and_public_topics(self):
        for prompt in ("Daily standup", "Show me the daily stand-up", "What happened today?"):
            reply = manager.respond(self.swarm,prompt,uuid4().hex)["reply"]
            self.assertIn("past 24 hours",reply["text"])
        for prompt in ("Write an article about running a standup", "Investigate Google Meet alternatives",
                       "Ask Core Watch to explain Syscoin’s engineering changes",
                       "Ask the research coordinator to prepare a report on our private standup",
                       "Have Core Watch research private call examples in the SDK",
                       "Check syscoin/syscoin#609 for changes to Google Meet",
                       "Show my preview about Google Meet", "Show my inbox items about a private standup",
                       "Show the latest engineering research feed", "Get the marketing draft for X",
                       "Aster, is syscoin/syscoin#609 changing our RPC call?",
                       "Aster, what is the status of the bridge RPC call?",
                       "Add an inbox note: Ask Aster to join the private standup"):
            self.assertIsNone(manager._organization_reply(manager._admin_command(prompt)),prompt)

    def test_only_exact_checked_sources_survive_and_holds_withdraw_history(self):
        checked = self.answer()
        result = self.handoff(f"Brief Aster using checked investigation {checked.upper()}",True)
        link, = result["reply"]["links"]
        self.assertEqual(link,{"kind":"organization","id":"studio","run_id":checked,"label":"Brief Aster"})
        self.assertNotIn(ANSWER["answer"],json.dumps(result["reply"]))
        for run in (self.answer("unresolved"), self.answer(reviewed=False), self.answer(evidence=[]), uuid4().hex):
            reply = self.handoff(f"Give investigation {run} to Aster")["reply"]
            self.assertNotIn(run,json.dumps(reply))
            self.assertNotIn("run_id",reply["links"][0])
        triage.flag(self.path,"Local test","Withhold source.",checked)
        old = manager.request_status(self.path,"message",result["request_id"])["result"]
        self.assertFalse(old["reply"]["links"])
        self.assertNotIn(checked,json.dumps(old).lower())
        self.assertFalse(self.handoff(f"Give {checked} to Aster")["reply"]["links"])

    def test_private_monitor_questions_are_guidance_only_even_when_investigate_is_selected(self):
        # No probes, files or credentials are necessary for this response.
        for obj, name in ((operations,"state"), (operations,"_request"), (operations,"_operator"),
                          (operator_feed,"read_export"), (operator_feed,"main"),
                          (operator_feed.credentials,"default_data"), (self.swarm,"model_available")):
            self.enterContext(patch.object(obj,name,side_effect=AssertionError(name)))
        prompts = (
            "Check the operator feed", "Check the monitor connection",
            "Check why operator monitoring is disconnected", "Check if the operator feed is connected",
            "Check if my private operator report is connected", "Is my operator feed connected?",
            "Aster, is the operator feed connected?", "Show the latest operator report.",
            "Check the operator status", "Check operator health", "Check the operator feed status",
            "Check why the sequencer monitor is disconnected", "Check the missing operator signals",
            "Is the operator monitor disconnected?", "Please check the private monitor connection",
            "Aster, can you check why our monitor isn't reporting?", "Why is my operator report stale?",
            "Verify the operator-health.json file", "Are the operator readings expired?",
            "How do I reconnect the sequencer monitor?", "Check private telemetry coverage",
            "Investigate why the operator feed is offline", "Check studio.operator_feed",
            "Check why the private monitors are unavailable", "Is my sequencer monitor working?",
            "Status of the operator feed?", "Check the status of my operator",
            "Check the monitoring feed", "Run python3 -m studio.operator_feed",
            "What does '0 current private reports · 4 missing' mean?",
            "Verify private service health", "Check my operators’ reports",
            "Check the engineering monitor", "Check the feed under Engineering",
            "Check why the feed is missing from Engineering", "Check why private reporting stopped",
            "Check if private reports are current", "Check if any private report is disconnected",
            "Aster, why did the feed disappear under Engineering?", "Is private reporting up to date?",
            "Check the operator feed for private-marker-31",
        )
        answers = set()
        for prompt in prompts:
            for investigate in (False,True):
                with self.subTest(prompt=prompt,investigate=investigate):
                    reply = self.handoff(prompt,investigate)["reply"]
                    self.assertEqual(reply["links"],[{"kind":"organization","id":"studio","label":"Open Aster’s overview"}])
                    answers.add(reply["text"])
        answer, = answers
        self.assertIn("Engineering",answer)
        self.assertIn("python3 -m studio.operator_feed",answer)
        self.assertNotIn("--import",answer)
        self.assertNotIn("private-marker",answer)
        self.assertEqual(manager._owner_history(self.path),[])
        with self.swarm._connection() as db:
            for table in ("runs","manager_commissions","outreach_campaigns"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_monitor_guidance_preserves_public_checks_notes_and_pr_questions(self):
        for prompt in ("Check my feed connection", "Check why the reports are disconnected",
                       "Check the connection to the local status report", "Check the latest organizer report"):
            reply = self.handoff(prompt)["reply"]
            self.assertIn("Which feed",reply["text"])
            self.assertEqual(reply["links"][0]["id"],"studio")
        for prompt in ("Show my private reports", "Check the private reports",
                       "Show my inbox items about operator monitoring"):
            result = manager.respond(self.swarm,prompt,uuid4().hex)
            self.assertEqual(result["commissions"],[])
            self.assertEqual(result["reply"]["links"][0]["kind"],"inbox")
        for prompt in ("Check the warning on the inbound bridge", "Check bridge health",
                       "Check my network alerts", "Check the latest v32 controls",
                       "Check the USDC pause settings", "Is the outbound bridge paused?",
                       "Check the network monitor connection", "Check whether our RPC monitor is connected",
                       "Is the Genesis sequencer idle?", "Aster, is the bridge paused?"):
            with self.subTest(prompt=prompt):
                answer = manager.respond(self.swarm,prompt,uuid4().hex)
                self.assertEqual(answer["commissions"],[])
                self.assertEqual(answer["reply"]["links"][0]["scope"],"operations")
        for prompt in ("Add an inbox note: Check my operator feed", "Add an operator note: test wording",
                       "Have Core Watch research bridge controls", "Pause Core Watch",
                       "Check syscoin/syscoin#609 for operator report changes",
                       "Write an article about operator monitoring", "How do public RPCs work?",
                       "Check the latest PRs", "Review a draft about the operator feed",
                       "What is an operator feed in Chainlink?", "Check why my RPCs are offline",
                       "Show my private reports", "Show my inbox items about operator monitoring"):
            self.assertIsNone(manager._organization_reply(manager._admin_command(prompt)),prompt)

    def test_v32_shorthand_requires_the_monitored_deployment_and_control_wording(self):
        self.assertEqual(operations._topics("Check the latest v32 controls") & operations.BRIDGE_CHECKS,
                         operations.BRIDGE_CHECKS)
        for direction, expected in (("outbound","bridge_reverse"),("inbound","bridge_routes")):
            self.assertEqual(operations._topics(f"Show the v32 {direction} pause flags") & operations.BRIDGE_CHECKS,
                             {expected})
        for prompt in ("Check the latest v32", "Check v32 configuration", "Is v32 healthy?",
                       "Check the latest v31 controls", "Check the v32 release", "Compare v32 controls",
                       "Explain v32 controls", "What is new in the v32 control panel?",
                       "Show the latest PR for v32 controls", "Check the v32 controls in the GitHub repo"):
            self.assertFalse(operations._topics(prompt),prompt)

    def test_only_an_immediate_unchanged_selection_can_be_referenced(self):
        checked = self.answer()
        def select():
            manager.respond(self.swarm,f"What happened to {checked}?",uuid4().hex)
        select()
        result = self.handoff("Give this research to Aster")
        self.assertEqual(result["reply"]["links"][0]["run_id"],checked)
        self.assertNotIn("run_id",self.handoff("Give this research to Aster")["reply"]["links"][0])
        select()
        self.assertNotIn("run_id",self.handoff("Brief Aster on marketing")["reply"]["links"][0])
        select()
        self.assertNotIn("run_id",self.handoff("Give this investigation 123 to Aster")["reply"]["links"][0])
        select()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET updated_at=updated_at+300 WHERE id=?",(checked,))
        self.assertNotIn("run_id",self.handoff("Send that result to Aster")["reply"]["links"][0])

    def test_existing_controls_and_public_questions_keep_their_routes(self):
        for text, expected in (("Aster, stop my organization","choose Stop"),
                               ("Aster, can you start my organization?","Start organization")):
            reply = self.handoff(text)["reply"]
            self.assertIn(expected,reply["text"])
            self.assertEqual(reply["links"][0]["id"],"")
        for text, expected in (("Aster, are the zkSYS RPCs healthy?","operations"),
                               ("Aster, what is in syscoin/syscoin#609?","research")):
            reply = manager.respond(self.swarm,text,uuid4().hex)["reply"]
            self.assertEqual(reply["links"][0]["scope"],expected)
        for text in ("Investigate Aster flowers", "Research the engineering team’s test results",
                     "Add a note to Core Watch: Brief Aster", "Explain the word Aster",
                     "Write a post about Mika and Romi", "Draft this for X and Instagram",
                     "Write a brief article about Aster’s marketing brief",
                     "Review the article about a private brief for Aster",
                     "Show me the latest engineering research feed",
                     "Create a new research desk called Marketing", "Review the marketing draft about Pali",
                     "Revise preview [review-1]: Aster, what needs attention across Studio?",
                     "Give me the current Studio health report", "What is the syscoin/syscoin#609 PR about?"):
            self.assertIsNone(manager._organization_reply(manager._admin_command(text)),text)
