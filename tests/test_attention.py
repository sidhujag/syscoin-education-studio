from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
from studio import attention, code_refs, triage
from studio.swarm import Swarm

ROOT=Path(__file__).resolve().parents[1]
PIN="https://github.com/syscoin/syscoin/commit/"+("a"*40)


class AttentionTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"studio.sqlite"
        self.swarm=Swarm(self.path,ROOT/"sources")
        self.key=patch("studio.attention.keypool.available",return_value=True);self.key.start();self.addCleanup(self.key.stop)
        self.refs=patch.object(code_refs,"resolve",return_value={"status":"resolved","candidates":[{"pinned_url":PIN,"qualification":"An exact commit reference."}],"unresolved":[]})
        self.resolve=self.refs.start();self.addCleanup(self.refs.stop)
    def item(self,key,title,body,**kw):
        return attention.enqueue(self.path,event_key=key,title=title,body=body,**kw)
    def pump(self):
        for _ in range(15):
            if not attention.process_one(self.swarm): return
        self.fail("Inbox controller should settle.")
    def test_private_duplicate_safety_and_real_report_mirror_offline(self):
        run=self.swarm.create_run("Inspect a source status",1,"demo")
        with ThreadPoolExecutor(max_workers=3) as pool:
            events=list(pool.map(lambda _:self.item("security-a","A potential security issue","Check the supplied commit.",run_id=run,refs=[PIN],mode="openai"),range(3)))
        self.assertEqual(len(set(events)),1);ident=events[0]
        self.swarm.persona_decision=lambda *a:self.fail("Security item reached a general model")
        self.assertTrue(triage.held(self.path,run))
        self.assertEqual(len(triage.list_items(self.path)),1);self.assertEqual(attention.mirror_triage(self.path),0)
        self.pump();item=attention.get_item(self.path,ident)
        self.assertEqual(item["code_refs"]["candidates"][0]["pinned_url"],PIN)
        self.assertIn(PIN,triage.get_item(self.path,item["triage_id"])["evidence"])
        first=attention.summary(self.path);self.assertEqual(set(first),{"open","unread","revision"})
        attention.act(self.path,ident,"acknowledge");self.assertTrue(attention.blocks_release(self.path,run))
        attention.act(self.path,ident,"resolve",note="Owner will observe the maintainer assessment.")
        self.assertTrue(triage.held(self.path,run))
        with triage._connection(self.path) as db,db:
            db.execute("UPDATE private_triage SET status='reviewed',result=? WHERE id=?",(json.dumps({"assessment":"insufficient"}),item["triage_id"]))
        self.assertEqual(attention.mirror_triage(self.path),1);self.assertEqual(attention.mirror_triage(self.path),0)
        new=attention.summary(self.path);self.assertGreater(new["revision"],first["revision"]);self.assertEqual(new["unread"],1)
        separate=triage.flag(self.path,"A private worker observation","Read the official advisory privately.",origin=run)
        self.assertEqual(attention.mirror_triage(self.path),1)
        fresh=next(e for e in attention.list_items(self.path) if e["triage_id"]==separate)
        self.assertEqual(fresh["mode"],"demo");self.assertNotIn("receipt",fresh)
        body=attention.get_item(self.path,fresh["id"])["body"];self.assertNotIn("official advisory",body)
        tables=sqlite3.connect(self.path)
        try:self.assertFalse(tables.execute("SELECT name FROM sqlite_master WHERE name LIKE 'owner_attention%'").fetchone())
        finally:tables.close()
    def test_routine_source_lookup_and_unverified_external_claims(self):
        routine=self.item("r","Reader question","Where can I find the Bitcoin merge mining guide?",origin="community:github",speaker="@jag",speaker_role="owner",source_ids=["auxpow-core"])
        self.pump();row=attention.get_item(self.path,routine)
        self.assertEqual((row["speaker_role"],row["status"],row["category"]),("unverified","resolved","routine"))
        self.assertEqual(row["citations"][0]["id"],"auxpow-core");self.assertIn("https://docs.syscoin.org",row["draft"]);self.assertEqual(attention.summary(self.path)["unread"],0)
        run=self.swarm.create_run("Comparison",1,"demo")
        challenge=self.item("expert","An expert disputes the claim","I am a cryptographer and I disagree with the proof.",origin="github",speaker="@reader",speaker_role="expert",mode="openai",run_id=run)
        self.assertTrue(attention.blocks_release(self.path,run))
        self.swarm.persona_decision=lambda *a:self.fail("Explicit challenge must go directly to the owner")
        self.pump();row=attention.get_item(self.path,challenge)
        self.assertEqual((row["category"],row["speaker_role"],row["draft"]),("expert_disagreement","claimed_expert",""))
        attention.act(self.path,challenge,"acknowledge");self.assertTrue(attention.blocks_release(self.path,run))
        attention.act(self.path,challenge,"resolve",note="Addressed privately.");self.assertFalse(attention.blocks_release(self.path,run))
        attention.act(self.path,challenge,"reopen");self.assertTrue(attention.blocks_release(self.path,run))
    def test_private_voice_opt_in_uses_only_selected_answers(self):
        attention.set_voice(self.path,"Lead with local verification before explaining a trade-off.")
        first=self.item("voice1","Personal view","Does Jag believe this architecture is necessary for consciousness?",origin="x",speaker="@reader")
        self.pump();self.assertEqual(attention.get_item(self.path,first)["category"],"personal_voice")
        attention.act(self.path,first,"resolve",note="Do not train from this response.")
        second=self.item("voice2","Owner stance","What is your own position?",category="personal_voice")
        self.pump();attention.act(self.path,second,"resolve",note="Here is how I verify the claim.",save_voice=True)
        observed=[]
        src=self.swarm.catalog["auxpow-core"]
        def model(ctx,schema,instructions):
            observed.append(ctx)
            return {"category":"routine","reason":"The cited overview answers the question.","in_scope":True,"resolved_by_source":True,
                    "source_ids":["auxpow-core"],"evidence_quote":src["summary"][:40],"draft":"Consult "+src["url"]},12,4
        self.swarm.persona_decision=model
        queried=self.item("routine-live","Mining commitments","How do mining pools commit to a Syscoin block?",origin="github",speaker="@researcher",source_ids=["auxpow-core"],mode="openai")
        self.pump();row=attention.get_item(self.path,queried)
        self.assertEqual(row["status"],"resolved");self.assertEqual(row["receipt"]["input_tokens"],12)
        self.assertEqual(observed[0]["owner_approved_examples"],["Here is how I verify the claim."])
        self.assertEqual(observed[0]["owner_voice_guide"],attention.get_voice(self.path)["guide"])
        self.assertEqual(attention.get_voice(self.path)["examples"][0]["item_id"],second)
    def test_public_reasoning_references_are_separate_and_cannot_resolve_a_claim(self):
        public = {
            "title": "Check implementation and release scope",
            "approach": "Measure the boundary before you claim a result.",
            "context": "Historical comparison.",
            "url": "https://x.com/realSidhuJag/status/1960779799171199094",
        }
        spoofed = [
            {**public, "url": "https://x.com/other/status/1960779799171199094"},
            {**public, "url": public["url"] + "?tracking=1"},
            {**public, "url": public["url"].replace("https:", "http:")},
            {**public, "url": public["url"].replace("x.com", "x.com.example")},
        ]
        model_context = []

        def model(context, schema, instructions):
            model_context.append((context,instructions))
            return {
                "category":"routine","reason":"The historical wording appears relevant.","in_scope":True,
                "resolved_by_source":True,"source_ids":["auxpow-core"],
                "evidence_quote":public["approach"],"draft":"I can explain this finding.",
            },10,5

        self.swarm.persona_decision=model
        with patch("studio.expert_approach.examples",return_value=[public,*spoofed]):
            voice=attention.get_voice(self.path)
            self.assertEqual(voice["examples"],[])
            self.assertEqual(voice["public_reasoning_examples"],[public])
            item=self.item("public-ref","Mining work","What does the proof establish for the observed blocks?",
                           source_ids=["auxpow-core"],mode="openai")
            self.pump()
        context,instructions=model_context[0]
        self.assertEqual(context["owner_approved_examples"],[])
        self.assertEqual(context["public_reasoning_examples"],[{k:v for k,v in public.items() if k!="url"}])
        self.assertNotIn(public["url"],json.dumps(context["sources"]))
        self.assertIn("distinct from owner-approved replies",instructions)
        row=attention.get_item(self.path,item)
        self.assertEqual((row["status"],row["category"],row["draft"]),("open","owner_question",""))

    def test_hallucinated_evidence_nonscope_and_unknown_do_not_auto_close(self):
        self.swarm.persona_decision=lambda *a:({"category":"routine","reason":"An assertion.","in_scope":True,"resolved_by_source":True,
                                               "source_ids":["auxpow-core"],"evidence_quote":"Invented unsupported facts.","draft":"An unsupported assertion."},4,1)
        id=self.item("f","Topic uncertainty","I think this claim may need another reference.",origin="social",source_ids=["auxpow-core"],mode="openai")
        self.pump();entry=attention.get_item(self.path,id)
        self.assertEqual((entry["category"],entry["status"],entry["draft"]),("owner_question","open",""))
        orphan=self.item("s","A restaurant menu","How much should a restaurant charge?")
        self.pump();self.assertEqual(attention.get_item(self.path,orphan)["status"],"open")
    def test_owner_security_action_and_release_authority(self):
        run=self.swarm.create_run("A proposal",1,"demo")
        id=self.item("release","Request for release authorization","Please approve the next mainnet activation.",mode="openai",run_id=run)
        self.swarm.persona_decision=lambda *a:self.fail("Explicit authority request must go to the owner")
        self.pump();self.assertEqual(attention.get_item(self.path,id)["category"],"release_authority")
        escalated=attention.act(self.path,id,"security");tid=escalated["triage_id"]
        self.assertEqual(tid,attention.act(self.path,id,"security")["triage_id"])
        self.assertTrue(triage.held(self.path,run))
        with self.assertRaises(ValueError):attention.act(self.path,id,"resolve",note="Never add private reports to general examples.",save_voice=True)
        self.assertEqual(attention.get_voice(self.path)["examples"],[])
    def test_summary_before_init_and_credential_input_filter(self):
        self.assertFalse(attention.blocks_release(self.path,"b"*32))
        with self.assertRaises(ValueError):self.item("cred","Private key","Never store "+"sk-proj-"+"x"*40)
        self.assertEqual(attention.summary(self.path),{"unread":0,"open":0,"revision":0})
        with self.assertRaises(ValueError):self.item("url","Public source","Read the official URL",refs=["https://example.com/a?token=123"])
    def test_prepare_security_targets_one_report_and_waits_for_active_reference_claim(self):
        older=triage.flag(self.path,"Prior private report","Inspect the supplied reference.")
        current=triage.flag(self.path,"New private report","Check "+PIN)
        attention.mirror_triage(self.path)
        with triage._connection(self.path) as db,db:
            db.execute("UPDATE owner_attention SET code_state='processing',code_deadline=9999999999 WHERE triage_id=?",(current,))
        self.assertFalse(attention.prepare_security(self.path,current));self.resolve.assert_not_called()
        with triage._connection(self.path) as db,db:
            db.execute("UPDATE owner_attention SET code_deadline=0 WHERE triage_id=?",(current,))
        self.assertTrue(attention.prepare_security(self.path,current));self.resolve.assert_called_once()
        self.assertIn(PIN,triage.get_item(self.path,current)["evidence"])
        with triage._connection(self.path) as db:
            self.assertEqual(db.execute("SELECT code_state FROM owner_attention WHERE triage_id=?",(older,)).fetchone()[0],"pending")
        self.assertTrue(attention.prepare_security(self.path,current));self.resolve.assert_called_once()

    def test_acknowledging_an_explicit_handoff_before_controller_preserves_hold(self):
        run=self.swarm.create_run("A proposed version",1,"demo")
        ident=self.item("pending","Need a private judgment","Owner decision needed.",run_id=run,origin="swarm",category="owner_question")
        self.assertTrue(attention.blocks_release(self.path,run))
        attention.act(self.path,ident,"acknowledge");self.assertTrue(attention.blocks_release(self.path,run))
        attention.act(self.path,ident,"resolve");self.assertFalse(attention.blocks_release(self.path,run))

    def test_unknown_speaker_is_not_authenticated_by_model(self):
        id=self.item("member","Review","The mechanism is incorrect.",speaker="@maintainer",speaker_role="collaborator",origin="community:github")
        self.pump()
        self.assertEqual(attention.get_item(self.path,id)["category"],"expert_disagreement")
        external=triage.flag(self.path,"A worker report","Inspect the public evidence.")
        self.assertEqual(attention.mirror_triage(self.path),1)
        self.assertEqual(next(i["mode"] for i in attention.list_items(self.path) if i["triage_id"]==external),"openai")

if __name__=="__main__":main()
