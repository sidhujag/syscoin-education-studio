"""Ordinary own local comparable multi-field demonstrations with Unicode values."""
from importlib.util import find_spec
import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from unicodedata import normalize
from studio import agent_models,agent_wasm,source_ref,agent_tools
from studio.agent import Agent

@unittest.skipUnless(find_spec("wasmtime"), "Use the standalone tools extra.")
class Local(unittest.TestCase):
    postgres=False
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        if self.postgres:
            from studio.agent_postgres import Postgres
            from studio.pg_store import Pool
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with pool.connection() as pg:schema=pg.execute("SELECT current_schema()").fetchone()[0]
            seed=os.urandom(32)
            self.a=Agent.create(Postgres(pool,"local-composite",seed),"Private fixture")
            def cold():
                fresh=Pool(pool.fixture_dsn,schema=schema);self.addCleanup(fresh.close)
                return Agent(Postgres(fresh,"local-composite",seed))
            self.cold=cold
        else:
            self.a=Agent.create(self.root/"local-composite","Private fixture")
            self.cold=lambda:Agent(self.a.path)
        self.enterContext(patch.object(agent_models,"HTTPConnection",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_models,"HTTPSConnection",side_effect=AssertionError("Offline only.")))
    def check(self,form=None,labels=None,*,reuse=False):
        labels=labels or [normalize(form,n) for n in ("Café","Québec","Montréal")]
        cases=[dict(input=f"alpha city[{labels[0]}] zone[Ottawa].",output=f"{labels[0]} / Ottawa"),
               dict(input=f"beta zone[Madrid] city[{labels[1]}]!",output=f"{labels[1]} / Madrid")]
        packet=f"gamma zone[Rome] city[{labels[2]}]!"
        objective="Read the city and zone."
        goal=self.cold().goal(objective,text=packet,examples=cases,exact=True,local_only=True,
                           selection=source_ref.records(packet,by_format=True))
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as guest,patch.object(agent_models,"complete",wraps=agent_models.complete) as runner:
            learned=self.cold().run(goal=goal,steps=1)
            self.assertEqual(learned["state"],"ready",learned)
            self.assertTrue(learned["method"]["ok"],learned)
            self.assertEqual(guest.call_count,1);runner.assert_not_called()
            final=self.cold().run(goal=goal,route="local:extractive",steps=3)
            self.assertEqual((final["state"],final.get("text")),("completed",f"{labels[2]} / Rome"),final)
            self.assertEqual(guest.call_count,2);self.assertEqual(runner.call_count,1)
            self.assertEqual(self.cold().run(goal=goal),final)
            self.assertEqual((guest.call_count,runner.call_count),(2,1))
            if reuse:
                other=self.cold().goal(objective,text=packet,examples=cases,exact=True,local_only=True,
                                       selection=source_ref.records(packet,by_format=True))
                method=self.cold().run(goal=other,steps=1)["method"]
                self.assertEqual((method["decision"],method["id"],method["version"],method["digest"]),
                                 ("reuse",learned["method"]["id"],learned["method"]["version"],learned["method"]["digest"]))
                self.assertEqual(self.cold().run(goal=other,route="local:extractive",steps=3)["text"],f"{labels[2]} / Rome")
                self.assertEqual(len(self.cold().inspect()["tools"]),1)
    def test_composed_current_comparable_city_zone(self):self.check("NFC")
    def test_decomposed_current_comparable_city_zone(self):self.check("NFD",reuse=True)
    def test_hindi_current_comparable_city_zone(self):
        self.check(labels=["दिल्ली","मुंबई","जयपुर"])
    def test_arabic_current_comparable_city_zone(self):
        self.check(labels=["عَمَّان","بَيْرُوت","دُبَيّ"])
    def test_ambiguous_duplicate_source_still_asks_for_help(self):
        cases=[dict(input="alpha city[Café] alias[Café] zone[Ottawa].",output="Café / Ottawa"),
               dict(input="beta zone[Madrid] city[Québec] alias[Québec]!",output="Québec / Madrid")]
        goal=self.cold().goal("Read the city and zone.",text="city[Paris] alias[Paris] zone[Rome]",examples=cases,exact=True,local_only=True)
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No guest for ambiguous sources.")) as guest,patch.object(agent_models,"complete",side_effect=AssertionError("No model.")) as runner:
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"help")
            guest.assert_not_called();runner.assert_not_called()
    def test_noncomparable_output_still_asks_for_help(self):
        cases=[dict(input="alpha city[Café] zone[Ottawa].",output="Café / Ottawa"),
               dict(input="beta zone[Madrid] city[Québec] country[Spain]!",output="Québec / Madrid / Spain")]
        goal=self.cold().goal("Read the city and zone.",text="city[Paris] zone[Rome]",examples=cases,exact=True,local_only=True)
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No guest for incompatible outputs.")) as guest,patch.object(agent_models,"complete",side_effect=AssertionError("No model.")) as runner:
            self.assertIn("comparable",self.cold().run(goal=goal,steps=1)["reason"])
            guest.assert_not_called();runner.assert_not_called()

    def test_legacy_same_position_marks_and_composed_artifact_stays_exact(self):
        # Exact WAT and manifest fingerprints from previously accepted cases.
        # Replaying their immutable requests must still use the same artifact.
        legacy={
            "Composed":("7e7f5f7b1ad3c69b51955fc62e1b12264ad36fd8ab63fe9b4788a152eea26bb4",
                        "839827c874c5552f29c67d5bea546b19dc53f3f2db99ff83fc09163cfd4f86c7"),
            "Decomposed":("439fb25f995793e87d898b2c0bdf77a2e6571084a769eb9d5fd5aeec96b3101b",
                          "3305db2dcd454454cd6a947a4b59518825e56a84fa4e68d2606d779b38215b99"),
        }
        for name,words in (("Composed",[normalize("NFC",n) for n in ("Café","Lomé","Balé")]),
                           ("Decomposed",[normalize("NFD",n) for n in ("Café","Lomé","Balé")])):
            with self.subTest(name=name):
                cases=[dict(input=f"alpha city[{words[0]}] zone[Ottawa].",output=f"{words[0]} / Ottawa"),
                       dict(input=f"beta zone[Madrid] city[{words[1]}]!",output=f"{words[1]} / Madrid")]
                objective=name+" city and zone."
                receipt=self.cold().synthesize(name,cases,objective=objective,request_id="exact-"+name)
                self.assertTrue(receipt["ok"],receipt)
                with self.cold().store() as db:
                    spec=agent_tools.publish(db,self.a.actor,receipt["id"],receipt["version"])
                    self.assertEqual((spec["digest"],agent_wasm.digest(spec["manifest"]["source"])),legacy[name])
                self.assertEqual(self.cold().synthesize(name,cases,objective=objective,request_id="exact-"+name),receipt)
                packet=f"gamma zone[Rome] city[{words[2]}]!"
                goal=self.cold().goal(objective,text=packet,tool=receipt["id"],exact=True,local_only=True,
                                   selection=source_ref.records(packet,by_format=True))
                current=self.cold().run(goal=goal,route="local:extractive",steps=3)
                self.assertEqual((current["state"],current.get("text")),("completed",f"{words[2]} / Rome"),current)
                self.assertEqual(self.cold().run(goal=goal),current)
@unittest.skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL.")
class Postgres(Local):postgres=True
