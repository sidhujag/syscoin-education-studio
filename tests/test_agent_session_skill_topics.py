"""Equivalent Unicode spellings select the same bounded private skill catalog."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_session_skills as skills, agent_tools as registry, agent_wasm as wasm, agent_store
from studio.agent import Agent
from tests.test_agent_tools import copy_tool


class CanonicalSkillTopics(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(wasm,"engine_path",return_value="/synthetic/engine-ready"))
        self.enterContext(patch.object(wasm,"run",side_effect=AssertionError("No guest execution")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Local reader")
        self.secret="fictionalcredentialx"
        self.titles=["Café","Cafe\u0301",self.secret]+[f"Unrelated method {i}" for i in range(16)]
        self.ids=[f"{i:032x}" for i in range(len(self.titles))]
        with self.agent.store(write=True) as db:
            registry.install(db)
            for i,(ident,title) in enumerate(zip(self.ids,self.titles)):
                manifest=registry._manifest(dict(copy_tool(),name=title,
                    purpose="Private fictional calibration material.",tests=[dict(input="value",output="value")]))
                db.execute("INSERT INTO agent_tools VALUES(?,?,?,1,0)",(ident,self.agent.actor,title))
                db.execute("""INSERT INTO agent_tool_versions
                    (tool,version,parent,manifest,digest,origin,created,validation,state)
                    VALUES(?,1,0,?,?,'authored',?,?,'private')""",
                    (ident,wasm.canonical(manifest),wasm.digest(manifest),i,'{"ok":true}'))

    def test_equal_spellings_preserve_rank_identity_and_exact_current_pins(self):
        with self.agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            before=db.total_changes
            original={item["id"]:item for item in registry.discover(db,self.agent.actor)}
            self.assertEqual([original[ident]["name"] for ident in self.ids],self.titles)
            selected=[]
            for brief in ("Café","Cafe\u0301","CAFE\u0301"):
                with self.subTest(brief=brief):
                    pins=skills.snapshot(db,self.agent.actor,brief=brief)
                    selected.append(pins)
                    self.assertEqual(len(pins),16)
                    self.assertEqual([item["id"] for item in pins[:2]],self.ids[1::-1])
                    self.assertEqual([item["topics"] for item in pins[:2]],[["café"],["café"]])
                    self.assertTrue(all(not item["topics"] for item in pins[2:]))
                    self.assertTrue(skills.current(db,self.agent.actor,pins))
                    for item in pins[:2]:
                        self.assertEqual(item["digest"],original[item["id"]]["digest"])
                        self.assertNotIn("Private fictional",item["description"])
            with self.subTest("all spellings"):
                self.assertEqual(selected[0],selected[1])
                self.assertEqual(selected[0],selected[2])
            for brief in ("CAFE","unrelated",""):
                with self.subTest(brief=brief):
                    pins=skills.snapshot(db,self.agent.actor,brief=brief)
                    self.assertFalse(set(self.ids[:2]) & {item["id"] for item in pins})
            self.assertEqual(db.total_changes,before)

    def test_exact_ascii_credential_filter_and_original_callback_recheck(self):
        with self.agent.store() as db, patch.object(registry,"execute",side_effect=AssertionError("No dispatch")) as execute:
            db.execute("PRAGMA query_only=ON")
            before=db.total_changes
            visible=skills.snapshot(db,self.agent.actor,brief=self.secret)
            selected=next(item for item in visible if item["id"]==self.ids[2])
            self.assertEqual(selected["topics"],[self.secret])
            self.assertTrue(skills.current(db,self.agent.actor,visible))
            filtered=skills.snapshot(db,self.agent.actor,brief=self.secret,secrets=(self.secret,))
            self.assertNotIn(self.ids[2],{item["id"] for item in filtered})
            self.assertNotIn(self.secret,agent_store.encode(filtered))
            # The same item was valid at snapshot but new credentials must
            # still stop its original callback before any tool executes.
            action=SimpleNamespace(type="function_call",name=selected["name"],
                                   arguments={"value":"local"},call_id="call_1",turn_id="turn_1")
            with self.assertRaisesRegex(ValueError,"original skill"):
                skills.execute(db,self.agent.actor,visible,action,request="local",
                               objective="fixture",secrets=(self.secret,))
            execute.assert_not_called()
            self.assertEqual(db.total_changes,before)
