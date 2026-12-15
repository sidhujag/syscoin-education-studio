from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import attention, manager, manager_admin, triage
from studio.__main__ import Studio


class ManagerAdminChatTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict("os.environ",{"STUDIO_MODEL_PROVIDER":"api","OPENAI_API_KEY":"test-placeholder"})
        env.start()
        self.addCleanup(env.stop)
        self.swarm = Studio(Path(directory.name),1).swarm
        self.path = self.swarm.db_path

    def ask(self,text,key):
        return manager.respond(self.swarm,text,"manager-admin-chat-"+key)

    def desk(self,ident):
        with self.swarm._connection() as db:
            return dict(db.execute("SELECT enabled,hours,mode,next_due FROM personas WHERE id=?",(ident,)).fetchone())

    def inbox(self):
        with triage._connection(self.path) as db:
            return [tuple(row) for row in db.execute("SELECT id,title,body,status,unread FROM owner_attention ORDER BY id")]

    def test_natural_multi_admin_changes_apply_and_replay_locally(self):
        command = "Take care of pausing Core Watch and setting Tanenbaum Lab to 8 hours"
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Simple administration invoked a model")):
            result = self.ask(command,"multi")
            self.assertEqual(result,self.ask(command,"multi"))
        self.assertEqual([r["action"] for r in result["admin_receipts"]],["configure_desk","configure_desk"])
        self.assertEqual(result["reply"]["admin_receipts"],result["admin_receipts"])
        self.assertIn("Core Watch: paused",result["reply"]["text"])
        self.assertIn("Tanenbaum Lab: every 8 hours",result["reply"]["text"])
        self.assertEqual(self.desk("core-watch")["enabled"],0)
        self.assertEqual(self.desk("tanenbaum-lab")["hours"],8)
        self.assertEqual(len(manager_admin.history(self.path)),2)
        self.assertEqual(result["commissions"],[])

    def test_admin_cadence_is_not_research_and_question_changes_nothing(self):
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Expected local answer")):
            query = self.ask("What would happen if I pause Core Watch?","hypothetical")
            command = self.ask("Have Core Watch check in every 8 hours","cadence")
        self.assertFalse(query["admin_receipts"])
        self.assertEqual(self.desk("core-watch")["enabled"],1)
        self.assertEqual(self.desk("core-watch")["hours"],8)
        self.assertEqual(command["commissions"],[])
        self.assertEqual(command["admin_receipts"][0]["action"],"configure_desk")

    def test_contextual_mention_is_not_an_additional_admin_target(self):
        result = self.ask("Set Core Watch to check every 8 hours so Tanenbaum Lab can use the updates", "target-context")
        self.assertEqual([r["desk_id"] for r in result["admin_receipts"]],["core-watch"])
        self.assertEqual(self.desk("core-watch")["hours"],8)
        self.assertEqual(self.desk("tanenbaum-lab")["hours"],36)

    def test_schedule_and_assignments_disambiguate_a_live_and_demo_namesake(self):
        settings = dict(name="Evidence Review",hours=3,source_ids=["auxpow-core"],
                        voice="Check the chronology and explain technical words.",
                        beat="Check public wording against the sources cited in Syscoin educational materials.",
                        syscoin_value="Help readers understand the evidence behind a claim.")
        ids = {mode:manager_admin.execute(self.swarm,"form_desk",{**settings,"mode":mode},"create-"+mode)["desk_id"]
               for mode in ("demo","openai")}
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Local desk lookup invoked a model")):
            for i,prompt in enumerate(("Set Evidence Review to check every 7 hours","Pause Evidence Review",
                                       "Have Evidence Review explain Syscoin finality","Pause demo Core Watch")):
                result = self.ask(prompt,f"ambiguous-{i}")
                self.assertFalse(result["admin_receipts"])
                self.assertFalse(result["commissions"])
                self.assertIn("desk ID",result["reply"]["text"])
            self.ask("Set live Evidence Review to check every 5 hours","live-schedule")
            self.ask("Pause the local demo Evidence Review","demo-pause")
            receipt = self.ask("Have live Evidence Review explain Syscoin finality","live-brief")["commission"]
        self.assertEqual(receipt["desk_id"],ids["openai"])
        self.assertEqual(self.desk(ids["openai"])["hours"],5)
        self.assertEqual(self.desk(ids["openai"])["enabled"],1)
        self.assertEqual(self.desk(ids["demo"])["hours"],3)
        self.assertEqual(self.desk(ids["demo"])["enabled"],0)
        self.assertEqual(self.desk("core-watch")["enabled"],1)

    def test_first_check_and_recurring_interval_are_one_schedule_change(self):
        prompts = ("Schedule Core Watch to check in 2 hours and set Core Watch to check every 8 hours",
                   "Set Core Watch to check every 8 hours and schedule Core Watch to check in 2 hours",
                   "Schedule Core Watch to check in 2 hours and every 8 hours")
        for index,prompt in enumerate(prompts):
            now = 1_798_000_000 + index
            with patch("time.time",return_value=now):
                result = self.ask(prompt,f"timing-{index}")
                self.assertEqual(result,self.ask(prompt,f"timing-{index}"))
            self.assertEqual(len(result["admin_receipts"]),1)
            saved = self.desk("core-watch")
            self.assertEqual((saved["hours"],saved["next_due"]),(8,now+7200))
        conflict = self.ask("Set Core Watch to 5 hours and set Core Watch to 9 hours","conflict")
        self.assertFalse(conflict["admin_receipts"])
        self.assertEqual(self.desk("core-watch"),saved)
        regular = self.ask("Have Core Watch check every 4 hours","short-cadence")
        self.assertFalse(regular["commissions"])
        self.assertEqual(self.desk("core-watch")["hours"],4)

    def test_saved_desk_beat_keeps_links_local_and_private_paths_never_save(self):
        beat = "Follow releases at https://github.com/syscoin/syscoin and explain their scope."
        manager_admin.execute(self.swarm,"configure_desk",dict(desk_id="core-watch",beat=beat),"public-reference")
        for field in ("voice","beat"):
            with self.assertRaisesRegex(ValueError,"public-safe identity"):
                manager_admin.execute(self.swarm,"configure_desk",{"desk_id":"core-watch",field:"Read /Users/owner/notes"},
                                      "unsafe-"+field)
        self.ask("Have Core Watch explain Syscoin release scope","dispatch")
        self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT beat FROM personas WHERE id='core-watch'").fetchone()[0],beat)
            sent = json.loads(db.execute("SELECT persona FROM runs").fetchone()[0])
        self.assertIn("explain their scope",sent["beat"])
        self.assertNotIn("https://",sent["beat"])

    def test_inbox_read_and_add_preserve_all_existing_entries(self):
        private = "Owner-only body from the original assessment"
        ident = attention.enqueue(self.path,event_key="original-owner-item",title="Evidence timing question",
                                  body=private,require_owner=True)
        before = self.inbox()
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Owner inbox was sent to inference")):
            overview = self.ask(f"Read my inbox item #{ident}","browse")
            after = self.inbox()
            added = self.ask("Add this to my inbox: Compare the finality assumptions and timestamps.","add")
            self.assertEqual(added,self.ask("Add this to my inbox: Compare the finality assumptions and timestamps.","add"))
        self.assertEqual(before,after)
        self.assertIn("Evidence timing question",overview["reply"]["text"])
        self.assertNotIn(private,json.dumps(overview))
        self.assertEqual(overview["reply"]["links"][0]["kind"],"inbox")
        self.assertIn("Added unread owner inbox item #",added["reply"]["text"])
        self.assertEqual(self.inbox()[:1],before)
        self.assertEqual(len(self.inbox()),2)
        self.assertTrue(self.inbox()[-1][-1])

    def test_direct_and_contextual_inbox_changes_are_refused_in_full(self):
        attention.enqueue(self.path,event_key="protected-entry",title="Pending claim",
                          body="Do not change this item's review state.",require_owner=True)
        before = self.inbox()
        self.ask("Show me my inbox","open")
        prohibited = ("Clear those", "Mark all inbox items as read", "Resolve my owner inbox",
                      "Replace the inbox in bulk with this single note: fresh slate",
                      "Pause Core Watch and dismiss every item in my inbox",
                      "Make only the latest item remain in my inbox")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Forbidden command invoked a model")):
            for index,command in enumerate(prohibited):
                turn = self.ask(command,"denied-"+str(index))
                self.assertFalse(turn["admin_receipts"])
                self.assertIn("controlled directly",turn["reply"]["text"])
        self.assertEqual(self.inbox(),before)
        self.assertEqual(self.desk("core-watch")["enabled"],1)
        self.assertEqual(manager_admin.history(self.path),[])

    def test_admin_model_uses_manifest_and_requires_the_owned_target(self):
        voice = "Start with the observable proof check before referring to Tanenbaum Lab."
        command = f"Set the voice for Core Watch to this text: {voice}"

        def planned(desk, **extra):
            return {"operations":[{"action":"configure_desk","owner_phrase":command,
                                   "arguments_json":json.dumps({"desk_id":desk,"voice":voice,**extra})}]}

        with patch.object(self.swarm,"_request",side_effect=[(planned("tanenbaum-lab"),(9,4)),
                          (planned("core-watch",enabled=False),(9,4)),(planned("core-watch"),(10,5))]) as model:
            rejected = self.ask(command,"mismatch")
            extra = self.ask(command,"unapproved-toggle")
            accepted = self.ask(command,"match")
        self.assertFalse(rejected["admin_receipts"])
        self.assertFalse(extra["admin_receipts"])
        self.assertEqual(accepted["admin_receipts"][0]["status"],"done")
        with self.swarm._connection() as db:
            actual = dict(db.execute("SELECT id,voice FROM personas"))
        self.assertEqual(actual["core-watch"],voice)
        self.assertNotEqual(actual["tanenbaum-lab"],voice)
        self.assertEqual(self.desk("core-watch")["enabled"],1)
        name,_,context,_,_ = model.call_args.args
        self.assertEqual(name,"owner_studio_admin")
        self.assertIn("save_research_source",{a["action"] for a in context["studio_actions"]})
        self.assertNotIn("conversation",context)

    def test_new_managed_source_is_visible_to_the_registered_admin_context(self):
        args = {"source_id":"new-proof-scope","title":"Additional proof scope","url":"https://github.com/syscoin/syscoin",
                "status":"Public source","summary":"A scoped public verifier reference.",
                "excerpt":"This public reference documents what evidence is checked to verify a commitment."}
        text = f"Save a research source at {args['url']} with excerpt: {args['excerpt']}"
        plan = {"operations":[{"action":"save_research_source","owner_phrase":text,"arguments_json":json.dumps(args)}]}
        with patch.object(self.swarm,"_request",return_value=(plan,(10,3))):
            result = self.ask(text,"save-reference")
        self.assertEqual(result["admin_receipts"][0]["source_id"],args["source_id"])
        data = manager.state(self.path,catalog=self.swarm.research_sources())
        self.assertIn({"id":args["source_id"],"title":args["title"]},data["admin"]["sources"])
        self.assertNotIn("excerpt",data["admin"]["sources"][0])

    def test_recovery_reuses_a_previously_committed_admin_effect(self):
        request_id = "manager-replay-after-crash"
        text = "Add recheck the reviewer claim to my inbox"
        token,_ = manager._reserve_turn(self.path,text,request_id)
        args = {"title":"Recheck the reviewer claim","body":"Recheck the reviewer claim against sources."}
        operations = [{"action":"add_owner_item","arguments":args}]
        self.assertTrue(manager._save_admin_plan(self.path,request_id,token,operations,"local",(0,0)))
        child_id = sha256(f"manager-admin:{request_id}:0".encode()).hexdigest()
        initial = manager_admin.execute(self.swarm,"add_owner_item",args,child_id)
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_turns SET deadline=0 WHERE request_id=?",(request_id,))
        self.assertTrue(manager.process_one(self.swarm))
        receipt = manager.respond(self.swarm,text,request_id)
        self.assertEqual(receipt["admin_receipts"][0]["item_id"],initial["item_id"])
        self.assertEqual(len(self.inbox()),1)
