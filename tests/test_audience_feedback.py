"""Offline coverage for audience snapshots, private intake and desk context."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import attention, capabilities, community, personas, postmill
from studio.__main__ import Studio


NOW = 1796420000
QUESTION = "How do readers verify a coinbase commitment?"
PRIVATE = "Private discussion about the next release"


def overview(total=83):
    def metrics(value):
        return [{"metric": "replies", "label": PRIVATE, "total": value}]
    return {"kpis": metrics(total+17), "byChannel": [
        {"integrationId": account, "identifier": channel, "name": PRIVATE, "kpis": metrics(replies)}
        for account, channel, replies in [
            ("core-feed", "twitter", total), ("lab-feed", "x", 12), ("forum", "reddit", 5),
        ]
    ]}


class AudienceFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_MODEL_PROVIDER": "api", "STUDIO_GITHUB_COMMUNITY_REPOS": "off",
            "STUDIO_X_READ_TOKEN": "fixture", "POSTMILL_URL": "https://example.invalid",
            "POSTMILL_API_KEY": "fixture",
        }, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.api = self.enterContext(patch.object(postmill, "_request", return_value=overview()))
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.swarm = Studio(self.data,1).swarm
        self.path = self.swarm.db_path
        self.routes = self.data / "draft-routes.json"
        self.enterContext(patch.object(self.swarm, "model_available", return_value=True))
        self.enterContext(patch.object(self.swarm, "model_configured", return_value=True))
        self.enterContext(patch.object(self.swarm, "_request", side_effect=AssertionError("offline")))

    def feedback(self, desk=None, mode="openai"):
        return capabilities.planning_context(self.path,mode,"Mining",persona_id=desk)["feedback"]

    def test_replay_and_concurrent_refresh_keep_one_report_and_the_operator_question(self):
        capabilities.add_note(self.path,"operator","Mining",QUESTION)
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertTrue(all(pool.map(capabilities.sync_audience,[self.path]*6)))
        self.api.return_value = overview(91)
        capabilities.sync_audience(self.path)
        reports = [n for n in capabilities.learning_state(self.path)["notes"] if n["kind"] == "analytics"]
        self.assertEqual(len(reports),1)
        self.assertNotIn(PRIVATE, reports[0]["body"])
        self.assertNotIn("core-feed", reports[0]["body"])
        self.assertIn("X account 1 · Replies: 91.", reports[0]["body"])
        self.assertIn("X account 2 · Replies: 12.", reports[0]["body"])
        self.assertIn("Reddit · Replies: 5.", reports[0]["body"])
        self.assertEqual([n["kind"] for n in self.feedback()], ["operator","analytics"])
        self.assertEqual([n["note"] for n in self.feedback(mode="demo")], [QUESTION])

    def test_only_current_matching_account_and_channel_enter_a_desk_and_its_planner(self):
        capabilities.sync_audience(self.path)
        self.routes.write_text(json.dumps({
            "core-watch":{"x":"core-feed"},
            "tanenbaum-lab":{"x":{"account":"lab-feed","action":"draft"}},
            "mismatch":{"x":"forum"}, "forum-watch":{"reddit":"forum"},
        }))
        core = self.feedback("core-watch")
        self.assertIn("Replies: 83", core[0]["note"])
        self.assertNotIn("Replies: 12", core[0]["note"])
        self.assertNotIn("Reddit", core[0]["note"])
        self.assertIn("Replies: 12",self.feedback("tanenbaum-lab")[0]["note"])
        self.assertIn("Replies: 5",self.feedback("forum-watch")[0]["note"])
        self.assertEqual(self.feedback("mismatch"),[])
        self.assertEqual(self.feedback("unrouted"),[])
        run = {"mode":"openai","topic":"Mining","persona":json.dumps({"id":"core-watch"})}
        self.assertEqual(self.swarm._planning(run)["feedback"],core)
        self.routes.write_text(json.dumps({"core-watch":{"x":"lab-feed"}}))
        self.assertIn("Replies: 12",self.swarm._planning(run)["feedback"][0]["note"])
        self.routes.write_text("broken")
        self.assertEqual(self.swarm._planning(run)["feedback"],[])
        self.assertIn("Reddit", self.swarm._planning({"mode":"openai","topic":"Mining"})["feedback"][0]["note"])

    def test_mode_filtering_happens_before_the_feedback_and_notebook_windows(self):
        live = self.swarm.create_run("Mining questions",1,"openai")
        demo = self.swarm.create_run("Demo questions",1,"demo")
        capabilities.add_note(self.path,"operator","",QUESTION,live)
        for i in range(50):
            capabilities.add_note(self.path,"operator","",f"Demo observation {i}",demo)
        self.assertEqual([n["note"] for n in self.feedback()], [QUESTION])
        personas.add_note(self.path,"core-watch",QUESTION,mode="demo")
        for i in range(12):
            personas.add_note(self.path,"core-watch",f"Live observation {i}",mode="openai")
        self.assertEqual(personas.check(self.swarm,"core-watch","demo")["subject"],QUESTION)

    def poll(self, now, recipient, *, partial=False):
        def request(url, **kwargs):
            if url.endswith("/users/me"):
                return {"data":{"id":recipient}},False
            since = int(parse_qs(urlsplit(url).query).get("since_id",["0"])[0])
            posts = [{"id":str(i),"author_id":str(i+100),"created_at":community._iso(NOW-1),"text":QUESTION}
                     for i in (105,104) if i>since]
            users = [{"id":"205","username":"reader","protected":False}]
            if not partial:
                users.append({"id":"204","username":"another_reader","protected":False})
            return {"data":posts,"includes":{"users":users}},False
        with patch.dict(os.environ,{"STUDIO_X_USER_ID":recipient}), patch.object(community,"_request",request):
            return community.poll_due(self.swarm,now=now)

    def test_partial_expansion_imports_known_public_posts_and_retries_the_missing_author(self):
        self.assertEqual(self.poll(NOW,"42001",partial=True),1)
        with closing(capabilities.connect(self.path)) as db:
            row = db.execute("SELECT watermark,imported FROM community_feeds").fetchone()
            self.assertEqual(tuple(row),("",1))
        self.assertEqual(self.poll(NOW+86400,"42001"),1)
        self.assertEqual(self.poll(NOW+172800,"42001"),0)
        self.assertEqual(len(attention.list_items(self.path)),2)

    def test_same_mention_to_two_accounts_survives_crashes_on_either_side_of_receipt(self):
        with patch.object(community,"_remember",side_effect=SystemExit), self.assertRaises(SystemExit):
            self.poll(NOW,"42001")
        self.assertEqual(self.poll(NOW+86400,"42001"),2)
        with patch.object(community,"_finish",side_effect=SystemExit), self.assertRaises(SystemExit):
            self.poll(NOW+1,"42002")
        self.assertEqual(self.poll(NOW+86401,"42002"),0)
        items = attention.list_items(self.path)
        self.assertEqual(len(items),4)
        self.assertTrue(all(item["speaker_role"] == "unverified" for item in items))
        for recipient in ("42001","42002"):
            self.assertEqual(sum(recipient in item["title"] for item in items),2)
        with closing(capabilities.connect(self.path)) as db:
            counts = dict(db.execute("SELECT id,imported FROM community_feeds"))
            self.assertEqual(counts,{"x:42001":2,"x:42002":2})
        attention.set_voice(self.path, PRIVATE)
        context = json.dumps(self.feedback())
        self.assertNotIn(PRIVATE,context)
        self.assertNotIn(QUESTION,context)
