"""Real personal stores, inference, restarts and optional sandbox execution."""
from tests.provide_fixture import current_question
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent, agent_inference, agent_local, agent_models, source_ref
from studio.agent import Agent


QUESTION = "Which package failed?"
LOG = "Build 1 passed.\nBuild failed on crate[stdio] source.rs\nBuild 3 available."
EXAMPLES = [dict(input="a crate[zip] @first", output="zip"), dict(input="b crate[second]!next", output="second")]


class Personal(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.root / "agent.db"
        self.archive = self.root / "personal.json"
        self.person = Agent.create(self.file, "Mika", actor="engineering")

    def restore(self):
        self.person.export(self.archive)
        return Agent.restore(self.root / "copy.db", self.archive)

    def test_cli_lifecycle(self):
        def cli(name, *args):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(agent.main(["--db", str(self.root / name), *args]), 0)
            return json.loads(out.getvalue())
        identity = cli("one", "init", "Una")["identity"]
        key = cli("one", "goal", QUESTION, "--text", LOG)["goal"]
        cli("one", "pause")
        self.assertEqual(cli("one", "run")["state"], "paused")
        cli("one", "resume")
        cli("one", "prefer", "bm25:passages")
        cli("one", "export", str(self.archive))
        self.assertEqual(cli("two", "restore", str(self.archive))["identity"], identity)
        result = cli("two", "run")
        self.assertEqual(result["text"], LOG.splitlines()[1])
        self.assertEqual(result["receipt"]["route"], "bm25:passages")
        self.assertEqual(cli("two", "inspect")["goals"][0]["id"], key)
        self.assertTrue(cli("two", "undo")["undone"])

    def test_private_scope_and_snapshot_no_implicit_knowledge(self):
        selected = self.person.remember("A test failed on crate[stdio].")
        self.person.remember("Other private context")
        self.person.preferences(voice="ash", recall=3)
        goal = self.person.goal(QUESTION, memories=[selected])
        with self.person.store(write=True) as db:
            db.execute("CREATE TABLE unrelated_team_data(body TEXT)")
            db.execute("INSERT INTO unrelated_team_data VALUES('NEVER EXPORT THIS TEAM ROW')")
            # An offline synthetic owner configuration, never issued.
            with patch.dict(os.environ, {"TEST_ROUTE_ENV": "synthetic-key-never-exposed"}):
                agent_inference.grant(db, self.person.actor, route="openai:test", payer="self",
                    key_env="TEST_ROUTE_ENV", budget_micros=5, input_rate=1, output_rate=1)
        with patch.object(agent_models, "complete", wraps=agent_models.complete) as complete:
            result = self.person.run()
        self.assertEqual(result["text"], "A test failed on crate[stdio].")
        self.assertNotIn("Other private", complete.call_args.args[1])
        clone = self.restore()
        self.assertEqual(clone.identity, self.person.identity)
        self.assertEqual(clone.preferences(), {"voice": "ash", "recall": 3})
        for bad in ("TEST_ROUTE_ENV", "synthetic-key", "NEVER EXPORT", "agent_model_grants"):
            self.assertNotIn(bad, self.archive.read_text())
        self.assertEqual(len(clone.inspect()["models"]), 2)
        self.assertEqual(clone.run(goal=goal)["text"], result["text"])
        self.assertEqual(clone.inspect()["costs"][QUESTION]["attempts"], 1)
        if os.name == "posix":
            self.assertEqual(self.file.stat().st_mode & 0o077, 0)
            self.assertEqual(self.archive.stat().st_mode & 0o077, 0)

    def test_export_reuses_the_exact_archive_checksum_and_preserves_atomic_output(self):
        from hashlib import sha256
        from studio import agent_store
        self.person.remember("Café notes — 測定結果")
        goal = self.person.goal(QUESTION, text=LOG)
        self.person.run(goal=goal, route="local:extractive")
        digest = agent_store.digest
        complete = []

        def observed(data):
            result = digest(data)
            if isinstance(data, dict) and {"format", "person", "memories", "checkpoints"} <= data.keys():
                complete.append(result)
            return result

        with patch.object(agent_store, "digest", observed):
            saved = self.person.export(self.archive)
        raw = self.archive.read_bytes()
        record = json.loads(raw)
        checksum = sha256(agent_store.encode(record["data"]).encode()).hexdigest()
        self.assertEqual(complete, [checksum])
        self.assertEqual(saved, {"archive": str(self.archive), "sha256": checksum})
        self.assertEqual(record["sha256"], checksum)
        self.assertEqual(raw, agent_store.encode(record).encode())
        with self.assertRaises(FileExistsError):
            self.person.export(self.archive)
        self.assertEqual(self.archive.read_bytes(), raw)

        other = self.root / "interrupted.json"
        with patch.object(agent_store.os, "fsync", side_effect=OSError("Synthetic write failure")):
            with self.assertRaises(OSError):
                self.person.export(other)
        self.assertFalse(other.exists())
        restored = Agent.restore(self.root / "restored.db", self.archive)
        self.assertEqual(restored.identity, self.person.identity)
        self.assertEqual(restored.run(goal=goal)["text"], self.person.run(goal=goal)["text"])

    def test_unsupported_archive_never_replaces_a_store(self):
        self.person.export(self.archive)
        with self.assertRaises(FileExistsError):
            Agent.restore(self.file, self.archive)
        data = json.loads(self.archive.read_text())
        data["data"]["person"][0][1] = "another"
        self.archive.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            Agent.restore(self.root / "bad", self.archive)
        self.assertFalse((self.root / "bad").exists())
        self.assertEqual(Agent(self.file).actor, "engineering")

    def test_unavailable_choice_can_use_local_after_restart(self):
        key = self.person.goal(QUESTION, text=LOG)
        self.assertEqual(self.person.run(route="openai:unapproved")["state"], "held")
        self.assertEqual(Agent(self.file).run(goal=key, route="local:extractive")["state"], "completed")

    def test_two_workers_pause_before_result_and_reuse_confirmed_receipt(self):
        key = self.person.goal(QUESTION, text=LOG)
        started, resume = Event(), Event()
        complete = agent_models.complete
        def slow(*args, **kwargs):
            started.set()
            if not resume.wait(5):
                raise TimeoutError()
            return complete(*args, **kwargs)
        with patch.object(agent_models, "complete", side_effect=slow) as model, ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.person.run, goal=key)
            self.assertTrue(started.wait(5))
            second = Agent(self.file)
            self.assertEqual(second.run(goal=key)["state"], "busy")
            second.pause()
            resume.set()
            self.assertEqual(first.result(5)["state"], "interrupted")
            self.assertFalse(second.inspect()["checkpoints"])
            second.resume()
            self.assertEqual(second.run(goal=key)["state"], "completed")
            self.assertEqual(model.call_count, 1)

    def test_lost_checkpoint_after_success_never_resends(self):
        key = self.person.goal(QUESTION, text=LOG)
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("Power loss")):
            with self.assertRaises(OSError):
                self.person.run(goal=key)
        clone = self.restore()
        with patch.object(agent_models, "complete", side_effect=AssertionError("Do not retry.")) as model:
            self.assertEqual(clone.run(goal=key)["text"], LOG.splitlines()[1])
            model.assert_not_called()
        self.assertEqual(clone.inspect()["costs"][QUESTION]["charges"], 1)

    def test_unknown_attempt_survives_restore_until_authenticated_receipt(self):
        key = self.person.goal(QUESTION, text=LOG)
        with patch.object(agent_models, "complete", side_effect=TimeoutError()) as model:
            request = self.person.run(goal=key)
            self.assertEqual(request["state"], "unknown")
            clone = self.restore()
            self.assertEqual(clone.run(goal=key, route="bm25:passages")["state"], "unknown")
            with clone.store(write=True) as db:
                agent_inference.reconcile(db, clone.actor, request["request_id"], now=agent_local.now(),
                    evidence="verified:one", spent_micros=0, text="Recovered result")
            self.assertEqual(clone.run(goal=key)["text"], "Recovered result")
            self.assertEqual(model.call_count, 1)

    def test_restored_work_has_no_new_external_call_authority(self):
        key = self.person.goal(QUESTION, text=LOG)
        clone = self.restore()
        with clone.store(write=True) as db:
            agent_inference.grant(db, clone.actor, route="llama:fixture", private=True)
        with patch.object(agent_models, "complete", return_value=("Verified sample.", (6, 2))) as model:
            self.assertEqual(clone.run(goal=key, route="llama:fixture")["state"], "held")
            model.assert_not_called()
            fresh = clone.goal("A new assignment", text="New material")
            self.assertEqual(clone.run(goal=fresh, route="llama:fixture")["state"], "completed")
            model.assert_called_once()
        self.assertEqual(clone.run(goal=key)["state"], "completed")

    def test_no_tool_requires_help_and_never_executes_arbitrary_input(self):
        key = self.person.goal(QUESTION, text=LOG, tool="auto")
        self.assertEqual(self.person.run(goal=key)["state"], "help")
        self.assertIn("matching", self.person.inspect()["goals"][0]["reason"])
        with self.assertRaises(ValueError):
            self.person.remember("api_key=" + "x" * 32)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_private_checkpoint_real_tool_and_two_offline_providers(self):
        key = self.person.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="crate")
        self.assertEqual(self.person.run(goal=key)["state"], "help")
        tool = self.person.synthesize("crate", EXAMPLES, objective=QUESTION)
        self.assertTrue(tool["ok"], tool)
        first = self.person.run(goal=key)
        self.assertEqual(first["next"], "tool")
        clone = self.restore()
        self.assertEqual(clone.synthesize("crate", EXAMPLES, objective=QUESTION)["id"], tool["id"])
        self.assertEqual(len(clone.inspect()["tools"]), 1)
        result = clone.run(goal=key, route="bm25:passages", steps=2)
        self.assertEqual(result["text"], "stdio")
        state = clone.inspect()
        self.assertEqual([r["phase"] for r in state["checkpoints"]], ["input", "plan", "tool", "summarize"])
        supplied, first, executed, last = state["checkpoints"]
        self.assertEqual(supplied["receipt"]["selection"], source_ref.records(LOG, by_format=True))
        self.assertEqual(first["receipt"]["route"], "local:extractive")
        self.assertEqual(executed["receipt"]["tool"]["digest"], tool["digest"])
        self.assertEqual(executed["value"], "stdio")
        self.assertEqual(last["receipt"]["route"], "bm25:passages")
        self.assertEqual(state["costs"][QUESTION]["attempts"], 4)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_tool_pin_cannot_silently_move_between_steps(self):
        first = self.person.synthesize("crate", EXAMPLES, objective=QUESTION)
        self.assertTrue(first["ok"])
        key = self.person.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="crate")
        self.assertEqual(self.person.run(goal=key)["next"], "tool")
        second = self.person.synthesize("crate", EXAMPLES, objective=QUESTION, purpose="Read another build log")
        self.assertTrue(second["ok"])
        self.assertEqual(Agent(self.file).run(goal=key)["state"], "help")
        self.person.replan(key, tool="crate")
        self.assertEqual(self.person.run(goal=key, steps=3)["text"], "stdio")
        observed = [s for s in self.person.inspect()["checkpoints"] if s["phase"] == "tool"]
        self.assertEqual([s["receipt"]["tool"]["version"] for s in observed], [2])


    def test_recall_matches_literal_words_without_domain_aliases(self):
        core = self.person.remember("Syscoin Core release checklist.")
        generic = self.person.remember("Syscoin wallet notes.")
        english = self.person.remember("Merge mining trial.")
        spanish = self.person.remember("Minería combinada en la red de pruebas.")
        plain = self.person.remember("Mining costs.")
        attorney = self.person.remember("DA approved the warrant.")
        self.person.remember("The rollup data availability committee met.")
        reopened = Agent(self.file)
        for query, expected in (("Syscoin", [generic, core]), ("syscoind", []),
                                ("Syscoin Core", [core,generic]), ("lanzamiento", []),
                                ("MINERÍA", [spanish]), ("mining", [plain,english]),
                                ("AuxPow", []), ("mineria combinada", [spanish]),
                                ("testnet", []), ("minin", []), ("DA",[attorney])):
            with self.subTest(query=query):
                self.assertEqual([m["id"] for m in reopened.recall(query)], expected)

    def test_explicit_literal_recall_can_find_common_tokens(self):
        first=self.person.remember("IT handles badges and HTTP service recovery.")
        second=self.person.remember("DA handles filing.")
        reopened=Agent(self.file)
        for query,expected in (("IT",first),("HTTP",first),("DA",second),("recovery",first)):
            self.assertEqual([m["id"] for m in reopened.recall(query)],[expected])

    def test_recall_uses_regular_word_overlap_for_multiword_query(self):
        english = self.person.remember("Explain auxiliary proof of work.")
        spanish = self.person.remember("Explica la prueba de trabajo auxiliar.")
        scattered = self.person.remember("Prepare a proof for the slides and finish the other work.")
        self.person.remember("Merge mining was discussed.")
        generic = self.person.remember("Explain proof of work separately.")
        reopened = Agent(self.file)
        for query, expected in (("proof of work",[generic,english,scattered]),
                                ("prueba de trabajo",[spanish]),("PoW",[]),("AuxPoW",[])):
            self.assertEqual([m["id"] for m in reopened.recall(query)], expected)

    def test_notes_require_explicit_selection_and_allow_a_local_limit(self):
        for n in range(7):
            self.person.remember(f"Rendering trial {n}")
        self.person.preferences(recall=3)
        self.person.remember("Private draft for tomorrow")
        matches = self.person.recall("rendering")
        self.assertEqual([r["text"] for r in matches], [f"Rendering trial {n}" for n in (6, 5, 4)])
        with self.assertRaises(ValueError):
            self.person.goal(QUESTION, memories=[matches[0]["id"]], context="minimal")
        self.assertEqual(len(self.restore().recall("rendering")), 3)

    def test_missing_evidence_is_recoverable_after_reopen(self):
        key = self.person.goal(QUESTION)
        self.assertEqual(self.person.run()["state"], "help")
        self.assertFalse(self.person.inspect()["checkpoints"])
        with redirect_stdout(StringIO()):
            self.assertEqual(agent.main(["--db", str(self.file), "provide", key, LOG, "--question-id", current_question(self.person,key)]), 0)
        self.assertEqual(self.person.run()["text"], LOG.splitlines()[1])
        with self.assertRaises(ValueError):
            self.person.provide(key, "overwrite", question_id=current_question(self.person, key))

    def test_confirmed_failure_only_gets_new_attempt_by_explicit_retry(self):
        key = self.person.goal(QUESTION, text=LOG)
        with patch.object(agent_models, "complete", side_effect=TimeoutError()) as model:
            first = self.person.run(goal=key)
            self.assertEqual(first["state"], "unknown")
            with self.assertRaises(ValueError):
                self.person.retry(key)
            with self.person.store(write=True) as db:
                agent_inference.reconcile(db, self.person.actor, first["request_id"], now=agent_local.now(),
                                           evidence="verified:failure", spent_micros=0)
            self.assertEqual(self.person.run(goal=key)["state"], "failed")
            self.assertEqual(self.person.run(goal=key)["state"], "failed")
            self.assertEqual(model.call_count, 1)
        with redirect_stdout(StringIO()):
            self.assertEqual(agent.main(["--db", str(self.file), "retry", key]), 0)
        self.assertEqual(self.person.run(route="bm25:passages")["text"], LOG.splitlines()[1])
        state = self.person.inspect()
        self.assertEqual([row["phase"] for row in state["checkpoints"]], ["failed", "answer"])
        self.assertEqual(state["costs"][QUESTION]["attempts"], 2)
        self.assertEqual(state["costs"][QUESTION]["failed"], 1)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_private_tool_receipt_survives_death_after_execution(self):
        from studio import agent_wasm
        self.person.synthesize("crate", EXAMPLES, objective=QUESTION)
        key = self.person.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="crate")
        self.assertEqual(self.person.run(goal=key)["next"], "tool")
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("Lost checkpoint")):
            with self.assertRaises(OSError):
                self.person.run(goal=key)
        clone = self.restore()
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Do not rerun.")) as wasm:
            self.assertEqual(clone.run(goal=key, steps=2)["text"], "stdio")
            wasm.assert_not_called()
        self.assertEqual(clone.inspect()["costs"][QUESTION]["attempts"], 4)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_author_and_rollback_using_the_cli(self):
        from studio import agent_synthesis
        first = self.person.synthesize("crate", EXAMPLES, objective=QUESTION)
        spec = agent_synthesis.proposal("crate", EXAMPLES, purpose="Check another release.")
        path = self.root / "proposal.json"
        path.write_text(json.dumps(spec))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(agent.main(["--db", str(self.file), "author", "--proposal", str(path),
                                         "--objective", QUESTION]), 0)
        second = json.loads(output.getvalue())
        self.assertEqual([second["id"], second["version"]], [first["id"], 2])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(agent.main(["--db", str(self.file), "rollback-tool", first["id"],
                                         "--version", "2", "--reason", "Use original tests."]), 0)
        self.assertEqual(json.loads(output.getvalue())["active_version"], 1)
        goal = self.restore().goal(QUESTION, tool="crate", text=LOG, selection=source_ref.records(LOG, by_format=True))
        self.assertEqual(Agent(self.root / "copy.db").run(goal=goal, steps=3)["text"], "stdio")


class ProvideReceiptRecovery(TestCase):
    hosted=False
    route="llama:provide-recovery"

    def setUp(self):
        if self.hosted:
            from studio.agent_store import Slot
            directory=operator_directory(self)
            key=os.urandom(32)
            path=Slot(directory,"provide-receipt",key)
            def cold():
                return Agent(Slot(directory,"provide-receipt",key))
            self.cold=cold
        else:
            for name in ("socket.socket.connect","socket.getaddrinfo"):
                self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
            path=Path(self.enterContext(TemporaryDirectory()))/"worker"
            self.cold=lambda:Agent(path)
        self.a=Agent.create(path,"Worker")

    def grant(self):
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=self.route,private=True,calls=3,payer="own")
        self.a.prefer(self.route)

    def question_needing_evidence(self):
        goal=self.a.goal(QUESTION)
        self.assertEqual(self.a.run(goal=goal)["state"],"help")
        self.grant()
        return goal

    def proof(self,goal):
        with self.a.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()
            key=agent_local._step(self.a.identity,row).key
            return (key,tuple(row[k] for k in ("brief","state","phase","step","lease")),
                    agent_inference.receipt(db,self.a.actor,key),
                    list(map(tuple,db.execute("SELECT * FROM checkpoints WHERE goal=? ORDER BY step",(goal,)))),
                    list(map(tuple,db.execute("SELECT usage_ref,state FROM org_cost_usage ORDER BY rowid"))))

    def test_provide_preserves_current_completed_uncheckpointed_answer(self):
        goal=self.question_needing_evidence()
        old="The previous answer refers to the original question only."
        with patch.object(agent_models,"complete",return_value=(old,(20,5))) as model:
            with patch.object(agent_local.Personal,"_save",side_effect=RuntimeError("Lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                    self.a.run(goal=goal)
            before=self.proof(goal)
            self.assertEqual(before[1],("","help","answer",0,""))
            self.assertEqual((before[2]["state"],before[2]["text"]),("completed",old))
            self.assertFalse(before[3])
            self.assertNotIn("question_id",next(g for g in self.cold().inspect()["goals"] if g["id"]==goal))
            with self.assertRaisesRegex(ValueError,"Recover the original model receipt"):
                self.cold().provide(goal,LOG, question_id=before[0])
            self.assertEqual(self.proof(goal),before)
            self.assertEqual(self.cold().run(goal=goal)["text"],old)
            model.assert_called_once()

    def test_provide_preserves_current_unknown_uncheckpointed_answer(self):
        goal=self.question_needing_evidence()
        infer=agent_local.Personal.infer
        def lost_status(driver,step):
            try:
                return infer(driver,step)
            except agent_local._Wait as wait:
                self.assertEqual(wait.state,"unknown")
                raise RuntimeError("Lost status checkpoint") from None
        with patch.object(agent_models,"complete",side_effect=TimeoutError("Lost reply")) as model:
            with patch.object(agent_local.Personal,"infer",lost_status):
                with self.assertRaisesRegex(RuntimeError,"Lost status checkpoint"):
                    self.a.run(goal=goal)
            before=self.proof(goal)
            self.assertEqual(before[1],("","help","answer",0,""))
            self.assertEqual(before[2]["state"],"unknown")
            self.assertNotIn("question_id",next(g for g in self.cold().inspect()["goals"] if g["id"]==goal))
            with self.assertRaisesRegex(ValueError,"Recover the original model receipt"):
                self.cold().provide(goal,LOG, question_id=before[0])
            self.assertEqual(self.proof(goal),before)
            self.assertEqual(self.cold().run(goal=goal)["state"],"unknown")
            verified="Authenticated answer to the original question."
            with self.a.store(write=True) as db:
                agent_inference.reconcile(db,self.a.actor,before[0],now=agent_local.now(),
                    evidence="verified:original",spent_micros=0,text=verified)
            self.assertEqual(self.cold().run(goal=goal)["text"],verified)
            model.assert_called_once()

    def test_no_receipt_and_prior_completed_clarification_allow_providing_evidence(self):
        self.grant()
        goal=self.a.goal(QUESTION,text="Package identity needs more evidence.")
        answer=agent_models.NativeTurn("",dict(id="request-input",name="request_input",
                                           arguments=dict(question="Supply the build log.")))
        with patch.object(agent_models,"complete",return_value=(answer,(20,5))) as model:
            choice=self.a.run(goal=goal,route=self.route,decide=True)
            self.assertEqual(choice["state"],"help")
            model.assert_called_once()
        old_key=agent_local.decision_key(self.a.identity,goal,0)
        with self.a.store() as db:
            original=agent_inference.receipt(db,self.a.actor,old_key)
            self.assertEqual(original["state"],"completed")
        self.a.prefer("bm25:passages")
        other=self.a.goal(QUESTION)
        self.assertEqual(self.a.run(goal=other)["state"],"help")
        # Neither this other goal's receipt nor the clarification at an older
        # step belongs to the exact answer input we are supplying now.
        for pending in (other,goal):
            self.cold().provide(pending,LOG, question_id=current_question(self.cold(), pending))
            self.assertEqual(self.cold().run(goal=pending,route="bm25:passages")["text"],LOG.splitlines()[1])
        with self.a.store() as db:
            self.assertEqual(agent_inference.receipt(db,self.a.actor,old_key),original)


class HostedProvideReceiptRecovery(ProvideReceiptRecovery):
    hosted=True
