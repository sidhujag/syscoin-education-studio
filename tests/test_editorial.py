from contextlib import closing
import copy
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import editorial as board
from studio.capabilities import connect
from studio.swarm import StepError, Swarm

ROOT=Path(__file__).resolve().parents[1]


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"test.sqlite"
        self.swarm=Swarm(self.path,ROOT/"sources")
        board.init(self.path)
        self.key=patch.dict("os.environ",{"OPENAI_API_KEY":"unit-test-placeholder"})
        self.key.start();self.addCleanup(self.key.stop)
        self.slides=[]
        for sid in ("auxpow-core","pq-plan"):
            src=self.swarm.catalog[sid]
            self.slides.append({"headline":src["title"],"explanation":src["summary"],"source_ids":[sid],
                                "interaction":{"kind":"compare","prompt":"Compare the supported states.",
                                               "states":[{"label":"Scope","detail":src["status"]},{"label":"Evidence","detail":src["summary"]}]}})
        self.packet={"title":"A checked proof","audience":"Node operators","slides":self.slides,"caveats":[],
                     "social":{"x":"","instagram":""},"sources":[]}
    def candidate(self,mode="demo",packet=None):
        ident=self.swarm.create_run("Which mining checks are independently observable?",2,mode)
        with closing(connect(self.path)) as db,db:
            db.execute("UPDATE runs SET status='done',result=?,updated_at=? WHERE id=?",(json.dumps(packet or self.packet),time.time(),ident))
        return ident

    def settle(self):
        for _ in range(16):
            if not board.process_one(self.swarm):break
        else:self.fail("Standalone editorial queue did not settle")

    def scripted(self,factual=False,outcome="release",kept=()):
        contexts=[]
        def decide(ctx,schema,instructions):
            contexts.append(copy.deepcopy(ctx))
            if "coordinating editor" in instructions or instructions.startswith("You are the commissioning editor"):
                return {"decision":outcome,"reason":"The chapter can be shared.","kept":[{"slide_index":i,"reason":"Useful source-grounded check."} for i in kept],"brief":"Correct the unsupported status."},12,4
            protocol=instructions.startswith("Act as the independent protocol")
            objection=( [{"slide_index":0,"kind":"scope","reason":"Unverified activation."}] if factual else []) if protocol else [
                {"slide_index":0,"kind":"creative","reason":"A more visual example would help."}]
            return {"vote":"revise" if objection else "release","reason":"Review of the cited evidence." if protocol else "Teaching preference.",
                    "objections":objection,"supported":[1] if factual and protocol else [0,1]},8,3
        self.swarm.persona_decision=decide
        return contexts

    def test_panel_receives_multiline_auxpow_condition_and_only_frozen_matching_quotes(self):
        source_id = "auxpow-validation"
        packet = copy.deepcopy(self.packet)
        packet["slides"][0].update(headline="Parent coinbase verification",
                                   explanation="Syscoin checks the parent coinbase Merkle branch at index zero.",
                                   source_ids=[source_id])
        run = self.candidate("openai", packet)
        frozen = self.swarm.catalog[source_id]
        guard = ('if (CheckMerkleBranch(coinbaseTx->GetHash(), vMerkleBranch, 0)\n'
                 '          != parentBlock.hashMerkleRoot)')
        block = guard + '\n        return error("Aux POW merkle root incorrect");'
        self.assertIn(block, frozen["excerpt"])
        normalized = " ".join(guard.split())
        with closing(connect(self.path)) as db, db:
            tasks = (
                ("guard", "done", source_id, source_id, normalized),
                ("diagnostic", "done", source_id, source_id, 'return error("Aux POW merkle root incorrect");'),
                ("wrong-source", "done", "pq-plan", source_id, guard),
                ("failed", "failed", source_id, source_id, guard),
                ("fabricated", "done", source_id, source_id, "This sentence is missing from the frozen source."),
            )
            for ordinal, (task, status, assigned, cited, quote) in enumerate(tasks, 1):
                db.execute("""INSERT INTO tasks(id,run_id,role,title,status,ordinal,model,payload,result,created_at,updated_at)
                              VALUES(?,?,'researcher','checked assignment',?,?,'local',?,?,0,0)""",
                           (task, run, status, ordinal, json.dumps({"source_id": assigned}),
                            json.dumps({"source_ids": [cited], "evidence_quote": quote})))

        # Review the run snapshot, even if the in-memory catalog has since changed.
        self.swarm.catalog[source_id] = {**frozen, "excerpt": "A subsequent revision of the source."}
        contexts = self.scripted()
        self.settle()
        self.assertEqual(len(contexts), 3)
        for context in contexts:
            evidence = context["sources"][source_id]
            self.assertEqual(evidence["source_version"], board.version_of(frozen))
            self.assertIn(block, evidence["extract"])
            self.assertLessEqual(len(evidence["extract"]), 2400)
            reports = {q["task_id"]: q for q in evidence["verified_quotes"]}
            self.assertEqual(set(reports), {"guard", "diagnostic"})
            self.assertEqual(reports["guard"]["quote"], guard)
            self.assertEqual(reports["guard"]["last_line"], reports["guard"]["first_line"]+1)
        self.assertEqual(contexts[0]["sources"], contexts[2]["sources"])

    def test_historical_campaign_without_quotes_retains_neighbouring_lines(self):
        source = self.swarm.catalog["auxpow-validation"]["excerpt"]
        query = board._tokens("Aux POW merkle root incorrect")
        extract, quotes = board._source_passages(source, query, {})
        self.assertIn("if (CheckMerkleBranch(coinbaseTx->GetHash(), vMerkleBranch, 0)\n"
                      "          != parentBlock.hashMerkleRoot)\n"
                      '        return error("Aux POW merkle root incorrect");', extract)
        self.assertEqual(quotes, [])
        self.assertLessEqual(len(extract), 2400)

    def test_independence_stylistic_dissent_receipts_and_version_gate(self):
        ident=self.candidate("openai");ctx=self.scripted()
        self.assertFalse(board.can_release(self.path,ident))
        self.settle();result=board.records(self.path,ident)[ident]
        self.assertEqual([r["vote"] for r in result["reviews"]],["release","revise"])
        self.assertEqual(len(ctx),3)
        self.assertNotIn("reviews",ctx[0]);self.assertNotIn("reviews",ctx[1]);self.assertEqual(set(ctx[2]["reviews"]),{"protocol","teaching"})
        self.assertEqual((result["input_tokens"],result["output_tokens"]),(28,10))
        self.assertTrue(board.can_release(self.path,ident))
        with closing(connect(self.path)) as db,db:
            db.execute("UPDATE runs SET result=? WHERE id=?",(json.dumps({**self.packet,"title":"Changed after approval"}),ident))
        self.assertFalse(board.can_release(self.path,ident))

    def test_factual_dissent_blocks_coordinator_and_one_revision_child(self):
        ident=self.candidate("openai");self.scripted(factual=True)
        self.settle();record=board.records(self.path,ident)[ident]
        self.assertEqual(record["coordinator"]["decision"],"release")
        self.assertEqual(record["decision"],"revise");self.assertIn("Unverified activation",record["brief"])
        self.assertTrue(record["revision_run_id"]);self.assertFalse(board.can_release(self.path,ident))
        with closing(connect(self.path)) as db,db:
            db.execute("UPDATE editorial_rounds SET revision_run_id=NULL,dispatch_attempts=3 WHERE run_id=?",(ident,))
        self.assertTrue(board.process_one(self.swarm))
        self.assertEqual(board.records(self.path,ident)[ident]["revision_run_id"],record["revision_run_id"])
        with closing(connect(self.path)) as db,db:
            db.execute("UPDATE runs SET status='done',result=?,updated_at=? WHERE id=?",
                       (json.dumps(self.packet),time.time(),record["revision_run_id"]))
        self.settle()
        child=board.records(self.path,record["revision_run_id"])[record["revision_run_id"]]
        self.assertEqual(child["decision"],"discard");self.assertIsNone(child["revision_run_id"])

    def test_salvage_and_discard_bank_only_independently_supported_parts(self):
        ident=self.candidate("openai");self.scripted(factual=True,outcome="salvage",kept=[0,1]);self.settle()
        audit=board.records(self.path,ident)[ident]
        self.assertFalse(board.can_release(self.path,ident));self.assertEqual(audit["decision"],"salvage")
        self.assertEqual([r["slide_index"] for r in audit["fragments"]],[1])
        frag=audit["fragments"][0];self.assertEqual(frag["run_id"],ident);self.assertEqual(frag["version"],audit["version"])
        self.assertEqual(frag["sources"][0]["source_version"],board.version_of(self.swarm.catalog["pq-plan"]))
        self.assertTrue(board.reusable(self.path,"openai",self.slides[1]["headline"]));self.assertFalse(board.reusable(self.path,"demo",self.slides[1]["headline"]))
        second=self.candidate("openai");self.scripted(outcome="discard",kept=[0,1]);self.settle()
        draft=board.records(self.path,second)[second]
        self.assertEqual(draft["decision"],"discard");self.assertEqual([f["slide_index"] for f in draft["fragments"]],[0])
        self.assertFalse(board.can_release(self.path,second))

    def test_failed_upstream_critique_can_only_retain_grounded_fragments(self):
        ident=self.candidate("openai")
        with closing(connect(self.path)) as db,db:
            db.execute("UPDATE runs SET status='failed',result=NULL WHERE id=?",(ident,))
            db.execute("UPDATE tasks SET role='revision',status='done',result=? WHERE run_id=?",(json.dumps(self.packet),ident))
            db.execute("""INSERT INTO tasks(id,run_id,role,title,status,ordinal,model,payload,result,created_at,updated_at)
                          VALUES('crit',?,'critic','Technical critique','done',1,'test','{}',?,0,0)""",
                       (ident,json.dumps({"verdict":"revise","issues":["Too broad"]})))
        self.scripted(outcome="release",kept=[1]);self.settle()
        record=board.records(self.path,ident)[ident]
        self.assertEqual(record["origin"],"revision");self.assertEqual(record["decision"],"salvage")
        self.assertEqual(record["fragments"][0]["slide_index"],1);self.assertFalse(board.can_release(self.path,ident))

    def test_prior_copy_disallows_another_release_and_stale_call_is_not_reissued(self):
        ident=self.candidate("openai");calls=self.scripted();self.settle()
        repeated=self.candidate("openai");self.settle()
        self.assertTrue(board.can_release(self.path,ident));self.assertEqual(board.records(self.path,repeated)[repeated]["decision"],"discard")
        third=self.candidate("openai");job=board._reserve(self.swarm);self.assertEqual(job[0]["run_id"],third)
        with closing(connect(self.path)) as db,db:db.execute("UPDATE editorial_votes SET deadline=0 WHERE run_id=?",(third,))
        previous=len(calls);self.settle();self.assertEqual(len(calls)-previous,2)
        self.assertFalse(board.can_release(self.path,third));self.assertTrue(board.records(self.path,third)[third]["reviews"][0]["unavailable"])

    def test_compound_scope_and_failed_model_attempt_fail_closed(self):
        packet=copy.deepcopy(self.packet)
        packet["slides"][1]["explanation"]="The proposed post-quantum certificate is currently live on mainnet."
        ident=self.candidate("openai",packet=packet)
        self.scripted(outcome="release");self.settle()
        record=board.records(self.path,ident)[ident]
        self.assertFalse(board.can_release(self.path,ident));self.assertIn("deployment assertion",record["brief"])

        next_run=self.candidate("openai")
        def broken(*args,**kwargs):
            raise StepError("Ambiguous provider failure",usage=(6,1))
        self.swarm.persona_decision=broken;self.settle()
        failed=board.records(self.path,next_run)[next_run]
        self.assertTrue(failed["reviews"][0]["unavailable"]);self.assertEqual(failed["input_tokens"],18)
        self.assertEqual(failed["decision"],"discard");self.assertFalse(board.can_release(self.path,next_run))

    def test_busy_pool_before_send_parks_same_editor_and_preserves_call_budget(self):
        ident=self.candidate("openai")
        self.swarm.persona_decision=lambda *args: (_ for _ in ()).throw(StepError("Capacity",retryable=True,unspent=True,wait=10))
        self.assertTrue(board.process_one(self.swarm))
        self.assertEqual(board.records(self.path,ident)[ident]["reviews"][0]["status"],"waiting")
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE editorial_votes SET deadline=0 WHERE run_id=?",(ident,))
        calls=self.scripted();self.settle()
        self.assertTrue(board.can_release(self.path,ident));self.assertEqual(len(calls),3)

    def test_private_hold_skips_claims_gate_archive_and_derived_revision(self):
        hidden=set()
        triage=SimpleNamespace(held_runs=lambda path:hidden,held=lambda path,run:run in hidden)
        with patch.object(board,"triage",triage):
            original=self.candidate("openai");hidden.add(original)
            calls=self.scripted()
            self.assertFalse(board.process_one(self.swarm));self.assertEqual(calls,[])
            self.assertFalse(board.records(self.path,original))
            hidden.clear();self.settle();self.assertTrue(board.can_release(self.path,original))
            hidden.add(original);self.assertFalse(board.can_release(self.path,original));self.assertFalse(board.records(self.path))
            second=self.candidate("openai");self.scripted(outcome="salvage",kept=[1]);self.settle()
            self.assertTrue(board.reusable(self.path,"openai",self.slides[1]["headline"]))
            hidden.add(second)
            self.assertFalse(board.reusable(self.path,"openai",self.slides[1]["headline"]))
            child=self.swarm.create_run("Review previous material",1,"openai",
                editorial_revision={"parent_id":original,"version":"hash","brief":"Discuss the educational scope."})
            with closing(connect(self.path)) as db,db:
                db.execute("UPDATE runs SET status='done',result=? WHERE id=?",(json.dumps(self.packet),child))
            self.assertFalse(board.process_one(self.swarm));self.assertFalse(board.records(self.path,child))

    def test_real_private_report_immediately_hides_reviewed_packet(self):
        ident=self.candidate("openai");calls=self.scripted();self.settle()
        self.assertTrue(board.can_release(self.path,ident))
        board.triage.flag(self.path,"Owner-only evidence hold","A private maintainer annotation.",origin=ident)
        self.assertFalse(board.can_release(self.path,ident))
        self.assertEqual(board.records(self.path,ident),{})
        self.assertFalse(board.process_one(self.swarm));self.assertEqual(len(calls),3)

    def test_demo_fixture_scores_the_candidate_without_api_calls(self):
        original=self.candidate()
        self.swarm.persona_decision=lambda *a:self.fail("Demo called a model")
        self.settle()
        self.assertTrue(board.can_release(self.path,original))
        next_packet=copy.deepcopy(self.packet)
        next_packet["slides"][0]["explanation"]=" ".join([self.slides[0]["explanation"]]*3)
        next_packet["slides"][1]["explanation"]="Independently check the planned signatures. "+self.slides[1]["explanation"]
        other=self.candidate(packet=next_packet);self.settle()
        record=board.records(self.path,other)[other]
        self.assertNotEqual(record["reviews"][0]["vote"], record["reviews"][1]["vote"])
        self.assertTrue(all(r["model"]=="local fixture" for r in record["reviews"]))

if __name__=="__main__":
    unittest.main()
