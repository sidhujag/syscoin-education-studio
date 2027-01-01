"""Offline local guide discovery, ordinary use, source changes and restart."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_models, agent_recall as recall, guide_sources
from studio.agent import Agent


def opened(*keys, cursor=""):
    return dict(query="", cursor=cursor, open=list(keys))


class LocalGuides(TestCase):
    def setUp(self):
        for key in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(key, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")

    def test_worker_index_is_available_without_a_timeline_or_a_studio_session(self):
        from studio import agent_template, sdk
        self.agent.memory(enabled=False)
        self.assertIn("sdk.reference()", agent_template.GUIDE)
        self.assertNotIn("sdk.reference()", agent_template.STARTER)
        index = sdk.reference()
        ids = [line.split(" — ")[0] for line in index.splitlines() if line.startswith("guide:")]
        self.assertTrue({"guide:startup", "guide:sdk", "guide:local_recall"} <= set(ids))
        for key in ids:
            with self.subTest(key=key):
                self.assertTrue(sdk.reference(key))

    def test_empty_timeline_then_mixed_batch_and_reopen(self):
        with self.agent.store() as db:
            self.assertFalse(recall.model_page(db, self.agent, opened())["items"])
            index, = recall.model_page(db, self.agent, opened("guide:index"))["items"]
            self.assertIn("guide:sdk", index["text"])
            self.assertFalse(recall.page(db, "startup")["items"])
        note = self.agent.remember("Plan for Monday")
        keys = ["guide:startup", note, "guide:sdk", "guide:reply_card"]
        selector = opened(*keys)
        with self.agent.store() as db:
            page, pin = recall.capture_page(db, self.agent, selector)
            self.assertEqual([r["id"] for r in page["items"]], keys)
            relevant = {k:v for k,v in pin["rows"] if k.startswith("guide:")}
            self.assertEqual(recall.context_origins(db, relevant)["local_records"], relevant)
            self.assertTrue(all(t in page["items"][0]["text"] for t in ("Air:", "Food:", "Water:")))
            self.assertIn("client.apps.discover", page["items"][2]["text"])
            self.assertEqual([r["id"] for r in recall.page(db,"")["items"]], [note])
        fresh = Agent(self.agent.path)
        self.assertEqual(fresh.open_observations(keys)["items"], page["items"])
        self.assertEqual(fresh.open_observations(["guide:999:1","guide:../../settings","guide:"])["items"], [])
        with fresh.store() as db:
            self.assertEqual(recall.restore_page(db, fresh, selector, pin), page)

    def test_partial_guide_rechecks_whole_reference(self):
        with patch.object(recall,"_BUDGET",750), self.agent.store() as db:
            first = opened("guide:startup")
            page, pin = recall.capture_page(db,self.agent,first)
            resume = opened("guide:startup", cursor=page["cursor"])
            parts = [page["items"][0]["text"]]
            while page.get("cursor"):
                nxt = opened("guide:startup",cursor=page["cursor"])
                page = recall.model_page(db,self.agent,nxt)
                parts.append(page["items"][0]["text"])
            self.assertEqual("".join(parts), guide_sources.reference("guide:startup"))
            revised = tuple(dict(card, example="Revised.") if card["title"].startswith("Startup 5.")
                            else card for card in guide_sources.OFFICIAL)
            with patch.object(guide_sources,"OFFICIAL",revised):
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,first,pin)
                with self.assertRaises(ValueError):
                    recall.model_page(db,self.agent,resume)

    def test_restart_after_work_lookup(self):
        route = "llama:local-lookup"
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,payer="own",calls=2,private=True)
        goal = self.agent.goal("Read local reference", loop=dict(route=route,effort="low",steps=2,budget_micros=0))
        command = dict(id="lookup",name="local_recall",arguments=opened("guide:sdk"))
        with patch.object(agent_models, "complete", side_effect=[
                (agent_models.NativeTurn("",command),(30,8)), (agent_models.NativeTurn("Finished."),(30,8))]) as model:
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"], "ready")
            self.assertIn("guide:index",str(model.call_args.kwargs["functions"]))
            self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"], "completed")
            self.assertEqual(model.call_count, 2)
            self.assertIn("client.work.catalog()",model.call_args.args[1])

    def test_recover_completed_work_without_repeating_lookup(self):
        from tests.test_agent_memory_paging import LocalIterativePageRecovery
        case = LocalIterativePageRecovery()
        self.addCleanup(case.doCleanups)
        case.setUp()
        goal = case.choose_page(opened("guide:startup"))
        receipt = case.interrupted_answer(goal)
        self.assertIn("Startup 1. Air",case.model.call_args.args[1])
        self.assertNotIn("Startup 1. Air",str(case.offer(goal)))
        with patch.object(recall,"model_page",side_effect=AssertionError("Do not rerun a lookup.")):
            result = case.cold().run(goal=goal)
        self.assertEqual((result["state"],result["text"]),("completed",receipt["text"]))
        self.assertEqual(case.model.call_count,2)

    def test_card_examples_match_the_actual_mail_contract(self):
        from studio import sdk
        from studio.agent_mail_context import _Mail
        from tests.native_mail_fixture import native_mail_fixture
        self.assertIn("guide:reply_card",sdk.reference())
        self.assertIsNone(sdk.reference("guide:unlisted"))
        guide, = self.agent.open_observations(["guide:reply_card"])["items"]
        self.assertEqual(sdk.reference("guide:reply_card"), guide["text"])
        display, action = [line for line in guide["text"].splitlines() if line.startswith("{")]
        wire, = [json.loads(line) for line in guide["text"].splitlines() if line.startswith("  {")]
        for channel in (False,True):
            mail = _Mail({}, {}, {}, 0, 0, "", card="offer", channel=channel, local_memory=True)
            self.assertIn("guide:index",str(mail.native_contract()))
            call = dict(id="button", name="reply_card", arguments=wire)
            if channel:
                with self.assertRaises(ValueError):
                    agent_models.native_turn("",call,mail.native_contract())
            else:
                _, reply, _ = mail.native_unpack(agent_models.native_turn("",call,mail.native_contract()))
                self.assertEqual(reply["attachment"]["actions"][0]["inputSchema"]["properties"], {})
            for line in (display,action):
                functions=mail.native_contract()
                raw=json.dumps(dict(action="answer_card",text=line))
                turn,_=native_mail_fixture((raw,(1,1)),dict(functions=functions))
                if channel and line==action:
                    with self.assertRaises(ValueError):
                        agent_models.native_turn("",turn.call,functions)
                else:
                    verified=agent_models.native_turn("",turn.call,functions)
                    _,reply,_=mail.native_unpack(verified)
                    self.assertEqual(reply["attachment"],json.loads(line))

    def test_live_rechecks_local_guide_access(self):
        from tests import test_meet_local_recall as live
        case = live.Recall()
        self.addCleanup(case.doCleanups)
        case.setUp()
        cfg,_ = live.agent_live_sdk._profile(case.grant,live.packet(),True)
        self.assertIn("guide:index",str(cfg["delegation"]["responses"]["tools"]))
        result = case.grant.local_recall(json.dumps(opened("guide:index")))
        self.assertEqual(result["shared"],{})
        def read():
            return case.grant.recall_current(result["result"],result["pins"],{})
        self.assertEqual(read()["items"][0]["source"],"guide")
        tool = live.tool
        with patch.object(live,"tool",side_effect=lambda name,key,args:
                          tool(name,key,opened("guide:sdk") if name=="local_recall" else args)):
            output, = case.exercise()
        self.assertIn("client.work.catalog()",output)
        case.agent.memory(enabled=False)
        self.assertIn("error",read())

    def test_two_step_work_can_find_startup_in_one_read(self):
        route = "llama:local-lookup"
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,payer="own",calls=2,private=True)
        goal = self.agent.goal("Find the worker instructions", loop=dict(route=route,effort="low",steps=2,budget_micros=0))

        def choose(route,prompt,**kwargs):
            tools = {t["name"]:t for t in kwargs["functions"]}
            if "local_recall" in tools:
                for key in ("guide:index","guide:startup","guide:sdk"):
                    self.assertIn(key,tools["local_recall"]["description"])
                command = dict(id="lookup",name="local_recall",arguments=opened("guide:startup"))
                return agent_models.NativeTurn("",command),(30,8)
            for section in ("Startup 1. Air","Startup 2. Food","Startup 3. Water"):
                self.assertIn(section,prompt)
            return agent_models.NativeTurn("Ready."),(30,8)

        with patch.object(agent_models,"complete",side_effect=choose) as model:
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"completed")
            self.assertEqual(model.call_count,2)

    def test_owner_shared_help_without_private_memory(self):
        from studio.agent_mail_context import _Mail
        mail = _Mail({"history": True}, {}, {}, 0, 0, "", local_memory=False)
        tools = {t["name"]:t for t in mail.native_contract()}
        self.assertNotIn("local_recall",tools)
        self.assertIn("@guides:startup",tools["read_studio_history"]["description"])
