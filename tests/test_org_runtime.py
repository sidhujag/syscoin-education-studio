"""Exercise real organization turns against a temporary Studio and a scripted provider."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import model as contract, organization, org_runtime as runtime, org_store as store, org_work as work
from studio.model import StepError
from tests.hosted_fixture import hosted, authorize


NOW = 1_800_000_000
USAGE = (23, 14)
BRIEF = dict(kind="brief", title="Mining diagram", body="Compare two independent checks.", code="private draft code")
HIRE = dict(action="hire", rank="staff", role="Glossary specialist", reason="Readers need consistent definitions.")


def mail(to, body="Please check this example."):
    return {"to":to, "subject":"Example for review", "body":body}


class OrganizationRuntime(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api"}, clear=True))
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("This test must stay offline.")))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db"
        self.now = NOW
        self.sent = []
        self.restart()
        self.update("UPDATE org_control SET enabled=1, budget=96")

    def restart(self):
        self.swarm = hosted(self.path, Path(__file__).resolve().parents[1] / "sources")
        store.init(self.path, self.now)
        provider=getattr(self,"request",self.provider)
        self.request = authorize(self.swarm,self.now,provider)

    def update(self, sql, *values):
        with store.database(self.path, write=True) as db:
            db.execute(sql, values)

    def rows(self, sql, *values):
        with store.database(self.path) as db:
            return db.execute(sql, values).fetchall()

    def one(self, sql, *values):
        row, = self.rows(sql, *values)
        return row

    def ask(self, recipient, body="Review the current example."):
        with store.database(self.path, write=True) as db:
            return store.event(db, self.now, "owner", "message", "Owner question", body, peer=recipient, notify=True)

    def stop(self):
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=0, epoch=epoch+1, stopped_at=?", (self.now,))
            store.interrupt(db, self.now)

    def usage(self):
        with store.database(self.path) as db:
            return runtime.allowance(db, self.now)

    def provider(self, name, model, context, schema, instructions, **kwargs):
        self.assertEqual(name, "organization_turn")
        rank = context["you"]["rank"]
        self.assertEqual(model, self.swarm.org_api_model)
        self.assertIn(kwargs["effort"], ("low","medium","high","xhigh"))
        result = dict(title="Checked an example", report="One assumption needs review.", signal="progress",
                      focus="Seek a second example.", outlook="", memory="", revisit_minutes=60,
                      messages=[], read="", reference="",
                      deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0))
        result["project"] = dict(action="", id=0, title="", body="", status="", lead_id="")
        if rank != "staff":
            result.update(team_lesson="", management=dict(action="", member_id="", rank="", role="", region="", reason=""))
        if "group_reply" in schema["properties"]:
            result["group_reply"]="Group response for "+str(context["group_request"]["posts"][-1])
        for key, value in self.answer.items():
            if key in ("management", "deliverable"):
                result[key].update(value)
            else:
                result[key] = value
        if set(schema["properties"])=={"messages"} and "calendar_changes" in context:
            result={"messages":result["messages"]}
        self.assertTrue(contract._matches(result, schema))
        if self.before:
            self.before()
        kwargs["before_send"]()
        self.sent.append(context)
        if self.during:
            self.during()
        return result, USAGE

    def process(self):
        return runtime.process_one(self.swarm, clock=lambda: self.now)

    def owner_action(self, action, **values):
        version = self.one("SELECT version FROM org_control")[0]
        request_id = str(self.one("SELECT count(*) FROM org_receipts")[0] + 1)
        return organization.act(self.swarm, dict(action=action, version=version,
                                request_id=request_id, **values), now=self.now)

    def tick(self, *, after=0, before=None, during=None, **answer):
        self.now += after
        self.before, self.during, self.answer = before, during, answer
        return self.process()

    def test_rejected_session_cannot_broadcast_or_learn_a_launch(self):
        from studio import org_sessions
        self.swarm.org_cloud_engineering=True
        model=self.swarm.org_api_model
        with store.database(self.path,write=True) as db:
            org_sessions.configure(db,self.now,dict(revision=0,daily=100,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)
        self.ask("coordinator","Please start this review and tell Engineering.")
        claim="The separate review is running."
        self.assertTrue(self.tick(task=dict(kind="review",title="Review",brief="Compare both samples.",
            helpers=0,cents=101,verify="",targets=[]),report=claim,team_lesson=claim,memory=claim,focus=claim,
            messages=[mail("engineering",claim)]))
        self.assertFalse(self.rows("SELECT id FROM org_sessions"))
        self.assertFalse(self.rows("SELECT id FROM org_notes WHERE body=?",claim))
        self.assertFalse(self.rows("SELECT id FROM org_events WHERE body=?",claim))
        self.assertFalse(self.rows("SELECT id FROM org_minds WHERE focus=?",claim))
        self.assertIn("No task started",self.one("SELECT body FROM org_events WHERE kind='blocked'")[0])

    def test_new_heartbeat_between_claim_and_preparation_is_available_to_the_same_turn(self):
        from studio import org_compute,org_fleet
        self.swarm.org_cloud_engineering=True
        self.ask("coordinator","Run the public counter on our available CPU.")
        claim=runtime._claim
        def refresh(db,*args,**kw):
            receipt=claim(db,*args,**kw)
            self.now+=1
            org_fleet.sample(db,"script",1,"Synthetic CPU",self.now,{},offer=True)
            return receipt
        with store.database(self.path,write=True) as db:
            org_compute.install(db)
            org_fleet.sample(db,"script",1,"Synthetic CPU",self.now,{},offer=True)
        with patch.object(runtime,"_claim",side_effect=refresh):
            self.assertTrue(self.tick(compute=dict(action="cpu",job=0,purpose="Counter",program="print(4)")))
        self.assertEqual(self.one("SELECT state FROM org_compute")[0],"queued")

    def test_compute_receipt_corrects_group_success_when_not_launched(self):
        from studio import org_compute,org_fleet
        self.swarm.org_cloud_engineering=True
        room=self.owner_action("create_group",title="Run",members=["coordinator","marketing"])["group_id"]
        plan=dict(action="cpu",job=0,purpose="Public sample",program="print(4)")
        claim="I started a fresh sample."
        def attempt(detail,**options):
            self.owner_action("group_message",group_id=room,revision=1,body="@Aster Please run the sample.")
            self.assertTrue(self.tick(after=5,compute=plan,report=claim,group_reply=claim,memory=claim,
                team_lesson=claim,messages=[mail("engineering",claim)],**options))
            body=self.one("SELECT body FROM org_events WHERE member_id='coordinator' AND kind='group' ORDER BY id DESC LIMIT 1")[0]
            self.assertIn(detail,body)
            self.assertFalse(self.rows("SELECT id FROM org_notes WHERE body=?",claim))
            self.assertFalse(self.rows("SELECT id FROM org_events WHERE body=?",claim))
        with store.database(self.path,write=True) as db:
            org_fleet.sample(db,"fixture",1,"Fixture CPU",self.now,{},offer=True)
            org_compute.install(db)
        attempt("settings changed",during=lambda:self.update("UPDATE org_compute_policy SET revision=revision+1"))
        self.assertFalse(self.rows("SELECT id FROM org_compute"))
        with store.database(self.path,write=True) as db:
            who=store.member(db,"marketing")
            ctx={}
            org_compute.attach(db,who,self.now,ctx,dict(properties={},required=[]))
            job=org_compute.stage(db,who,100,self.now,ctx,plan)
            self.assertIsNotNone(job)
        attempt("already underway")
        with store.database(self.path,write=True) as db:
            self.assertEqual(org_compute.exchange(db,self.now,"worker","cpu",{})["job"],job)
            org_compute.exchange(db,self.now+1,"worker","cpu",dict(job=job,output="4"))
        attempt("reused execution")
        self.assertEqual(self.one("SELECT count(DISTINCT execution_id) FROM org_compute")[0],1)

    def test_reporting_line_memory_boundaries_and_work_handoff_survive_restart(self):
        with store.database(self.path, write=True) as db:
            for target, audience, title in (("auxpow","personal","My own note"),
                                            ("engineering","team","Engineering glossary"),
                                            ("engineering-team","team","Other branch"),
                                            ("protocol","personal","Manager diary"),
                                            ("marketing","sector","Other sector"),
                                            ("coordinator","shared","Project standard")):
                store.remember(db, self.now, "owner", audience, store.member(db,target),
                               "core", title, "AuxPoW example", "Reviewed fixture")
        self.assertTrue(self.tick(messages=[mail("engineering")]))
        self.assertIn("project", self.sent[-1])
        self.assertTrue(self.tick(after=5, messages=[mail("protocol")]))
        self.assertIn("charter", self.sent[-1])
        self.assertTrue(self.tick(after=5, messages=[dict(mail("auxpow"),attach_work=-1)], deliverable=BRIEF,
                                  team_lesson="Ask which check rules out the proposed example."))
        self.restart()
        self.assertTrue(self.tick(after=5, during=lambda: self.ask("auxpow","A new question."),
                                  memory="Keep proof and finality separate.", read="activity"))
        self.assertEqual([c["you"]["id"] for c in self.sent], ["coordinator","engineering","protocol","auxpow"])
        staff = self.sent[-1]
        self.assertEqual(staff["direction"],self.sent[0]["direction"])
        self.assertEqual(staff["charter"],self.sent[0]["charter"])
        for field in ("staffing", "project"):
            self.assertNotIn(field, staff)
        self.assertNotIn("management", self.request.call_args.args[3]["properties"])
        self.assertNotIn("zksys", staff["available_readings"])
        self.assertIn("protocol", {c["id"] for c in staff["contacts"]})
        self.assertNotIn("marketing", {c["id"] for c in staff["contacts"]})
        self.assertEqual({n["title"] for n in staff["memory"]},
                         {"My own note","Engineering glossary","Checked an example","Project standard"})
        self.assertEqual(staff["my_work"]["inspect"]["body"], BRIEF["body"])
        self.assertNotIn(BRIEF["code"], json.dumps(staff))
        self.assertEqual([m["sender"] for m in staff["messages"]], ["protocol"])
        self.assertTrue(self.tick(after=5))
        again = self.sent[-1]
        self.assertEqual(again["you"]["turns"], 1)
        self.assertEqual([m["body"] for m in again["messages"]], ["A new question."])
        self.assertIn("Keep proof and finality separate.", {m["body"] for m in again["memory"]})
        self.assertEqual(again["last_read"]["title"], "Internal work")
        self.assertFalse(self.rows("SELECT * FROM org_events WHERE unread=1"))
        self.assertEqual(self.usage()["calls"], 5)

    def test_an_unrelated_work_number_in_peer_text_is_not_a_handoff(self):
        self.ask("marketing")
        self.tick(deliverable=BRIEF)
        ident = self.one("SELECT id FROM org_work")[0]
        self.ask("auxpow")
        self.tick(after=5, messages=[mail("protocol",f"Consider Work #{ident}")])
        self.tick(after=5)
        self.assertEqual(self.sent[-1]["you"]["id"], "protocol")
        self.assertNotIn(BRIEF["body"], json.dumps(self.sent[-1]))
        self.ask("protocol",f"Inspect Work #{ident}")
        self.tick(after=5)
        self.assertEqual(self.sent[-1]["my_work"]["inspect"]["body"], BRIEF["body"])
        self.assertNotIn(BRIEF["code"], json.dumps(self.sent[-1]))

    def test_stop_during_preparation_retains_the_question_without_a_charge(self):
        self.ask("engineering")
        self.assertTrue(self.tick(before=self.stop, management=HIRE))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.usage()["calls"], 0)
        self.assertEqual(tuple(self.one("SELECT status,charged,sent_at FROM org_turns")), ("interrupted",0,None))
        self.assertEqual(self.one("SELECT unread FROM org_events")[0], 1)
        self.restart()
        self.assertFalse(self.tick(after=10))
        self.update("UPDATE org_control SET enabled=1")
        self.assertTrue(self.tick())
        self.assertEqual(self.sent[-1]["you"]["id"], "engineering")
        self.assertFalse(self.rows("SELECT id FROM org_members WHERE role=?", HIRE["role"]))

    def test_stop_and_resume_during_model_records_exactly_one_receipt_without_any_actions(self):
        def reset():
            self.stop()
            self.update("UPDATE org_control SET enabled=1")

        self.ask("engineering")
        with patch.object(work, "observe", wraps=work.observe) as reader:
            self.tick(during=reset, read="activity", deliverable=BRIEF, memory="Uncommitted.",
                      management=HIRE, messages=[mail("protocol")])
        reader.assert_not_called()
        row = self.one("SELECT * FROM org_turns")
        self.assertEqual((row["status"],row["charged"]), ("interrupted",1))
        self.assertEqual((row["input_tokens"],row["output_tokens"]), USAGE)
        self.assertFalse(self.rows("SELECT * FROM org_work"))
        self.assertFalse(self.rows("SELECT * FROM org_notes"))
        self.assertEqual(self.one("SELECT unread FROM org_events")[0], 1)
        with store.database(self.path, write=True) as db:
            runtime._receipt(db,row["id"],self.now+1,(99,99),"completed","Duplicate callback")
        self.assertEqual(self.one("SELECT * FROM org_turns"), row)

    def test_completed_appointment_is_durable_across_stop_and_start(self):
        self.ask("engineering")
        self.tick(management=HIRE)
        hired = self.one("SELECT id FROM org_members WHERE role=?", HIRE["role"])[0]
        self.stop()
        self.restart()
        self.assertFalse(self.tick(after=10))
        self.update("UPDATE org_control SET enabled=1")
        self.assertTrue(self.tick())
        self.assertEqual(self.sent[-1]["you"]["id"], hired)
        self.assertEqual([m["kind"] for m in self.sent[-1]["messages"]], ["hire"])
        self.assertEqual(self.one("SELECT count(*) FROM org_events WHERE kind='hire'")[0], 1)

    def test_owner_stop_after_preparation_discards_work_before_the_commit(self):
        self.ask("engineering")
        prepare = work.prepare

        def stop_at_commit(spec, observation):
            result = prepare(spec, observation)
            self.assertEqual(self.one("SELECT member_id FROM org_turns WHERE status='working'")[0], "engineering")
            version = self.one("SELECT version FROM org_control")[0]
            action = dict(action="stop",version=version,request_id="stop-at-commit")
            receipt = organization.act(self.swarm, action, now=self.now)
            self.assertEqual(organization.act(self.swarm, action, now=self.now), receipt)
            self.assertEqual(self.one("SELECT count(*) FROM org_turns WHERE finished_at IS NULL")[0],1)
            return result

        with patch.object(work, "prepare", side_effect=stop_at_commit):
            self.tick(deliverable=BRIEF, management=HIRE, team_lesson="Suppressed during Stop.")
        self.assertFalse(self.one("SELECT enabled FROM org_control")[0])
        self.assertEqual(self.one("SELECT count(*) FROM org_turns WHERE finished_at IS NULL")[0],0)
        self.assertEqual(self.usage()["calls"],1)
        for table in ("org_work","org_notes"):
            self.assertEqual(self.one("SELECT count(*) FROM "+table)[0],0)
        self.assertFalse(self.rows("SELECT * FROM org_events WHERE kind='hire'"))

    def test_replacing_manager_mid_turn_transfers_only_group_memories(self):
        with store.database(self.path, write=True) as db:
            who = store.member(db,"protocol")
            for scope in ("personal","team"):
                store.remember(db,self.now,"owner",scope,who,"core",scope,"Previous decision.","Reviewed")

        def replace():
            with store.database(self.path, write=True) as db:
                self.successor = store.retire(db,self.now,store.member(db,"protocol"),
                                              "Change in responsibilities.", True, owner=True)

        self.ask("protocol")
        self.tick(during=replace, management=HIRE, deliverable=BRIEF)
        self.assertFalse(self.rows("SELECT * FROM org_work"))
        self.assertFalse(self.rows("SELECT id FROM org_members WHERE role=?", HIRE["role"]))
        self.assertEqual(self.one("SELECT status FROM org_turns")[0], "interrupted")
        self.ask(self.successor)
        self.tick(after=5)
        self.assertEqual(self.sent[-1]["you"]["id"], self.successor)
        titles = {n["title"] for n in self.sent[-1]["memory"]}
        self.assertIn("team", titles)
        self.assertNotIn("personal", titles)

    def test_daily_allowance_rechecked_at_send_and_rolling_boundary_survives_restart(self):
        self.assertTrue(self.tick())
        self.ask("auxpow")
        self.tick(after=5, before=lambda: self.update("UPDATE org_control SET budget=1"))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.usage()["calls"], 1)
        self.restart()
        self.assertFalse(self.tick())
        self.assertEqual(self.one("SELECT next_at FROM org_control")[0], NOW+store.DAY)
        self.now = NOW+store.DAY-1
        self.assertFalse(self.tick())
        self.assertTrue(self.tick(after=1))
        self.assertEqual(self.sent[-1]["you"]["id"], "auxpow")
        self.assertEqual(self.usage()["calls"], 1)
        self.assertEqual(self.one("SELECT sum(charged) FROM org_turns")[0], 2)

    def test_explicit_budget_spaces_out_calls(self):
        for _ in range(8):
            self.assertTrue(self.tick(after=5))
        self.assertEqual(self.usage()["recent"], 8)
        self.update("UPDATE org_control SET budget=48")
        authorize(self.swarm,self.now,self.request)
        self.ask("auxpow")
        self.assertTrue(self.tick(after=5))
        self.assertEqual(self.sent[-1]["you"]["id"], "auxpow")
        self.assertFalse(self.tick(after=5))
        self.assertEqual(self.one("SELECT next_at FROM org_control")[0], NOW+5+3600)
        self.assertEqual(self.usage()["calls"], 9)

    def test_unspent_provider_rejection_never_costs_a_call_or_a_member_failure(self):
        def unavailable():
            raise StepError("Unspent attempt.", wait=45, unspent=True)

        self.tick(during=unavailable)
        self.assertEqual(self.usage()["calls"], 0)
        self.assertEqual(tuple(self.one("SELECT failures, enabled FROM org_control")), (0,1))
        self.assertFalse(self.rows("SELECT * FROM org_events"))
        self.assertFalse(self.tick(after=44))
        self.assertTrue(self.tick(after=1))
        self.assertEqual(self.usage()["calls"], 1)

    def test_missing_post_send_receipt_cannot_bypass_a_one_call_budget(self):
        def timeout():
            raise StepError("Usage unknown.")

        self.update("UPDATE org_control SET budget=1")
        authorize(self.swarm,self.now,self.request)
        self.tick(during=timeout)
        self.assertEqual(self.usage()["calls"], 1)
        self.assertEqual(self.usage()["awaiting"], 1)
        self.restart()
        self.ask("protocol")
        self.assertFalse(self.tick(after=900))
        self.assertEqual(self.request.call_count, 1)

    def test_partial_results_rollback_and_post_send_failure_still_counts(self):
        question = self.ask("engineering")
        invalid = {**mail("protocol"), "subject":"sensitive fixture "*20}
        with self.assertLogs(runtime.LOG, "WARNING") as warning:
            self.tick(messages=[mail("protocol"),invalid], deliverable=BRIEF, memory="Should roll back.",
                      team_lesson="Should roll back, too.", management=HIRE)
        self.assertNotIn("sensitive fixture", str(warning.output))
        self.assertEqual(self.one("SELECT unread FROM org_events WHERE id=?",question)[0], 1)
        self.assertFalse(self.rows("SELECT * FROM org_work"))
        self.assertFalse(self.rows("SELECT * FROM org_notes"))
        self.assertFalse(self.rows("SELECT * FROM org_events WHERE kind IN ('progress','hire','handoff')"))
        self.assertEqual(self.one("SELECT turns FROM org_minds WHERE id='engineering'")[0], 0)
        self.assertEqual(self.usage()["input_tokens"], USAGE[0])
        self.assertEqual(self.one("SELECT status FROM org_turns")[0], "failed")
        self.assertTrue(self.tick(after=180))
        self.assertEqual(self.one("SELECT failures FROM org_control")[0], 0)

    def test_handoffs_are_readable_but_only_current_own_work_can_be_revised(self):
        with store.database(self.path, write=True) as db:
            author = store.member(db,"protocol")
            recipient = store.member(db,"engineering")
            def item(person, previous=0):
                spec = work.prepare(dict(BRIEF,fixture="",revision_of=previous),{})
                return work.save(db,self.now,person,spec,[])
            old = item(recipient)
            current = item(recipient,old)
            other = item(author)
            store.event(db,self.now,"protocol","handoff","Read this","Review the design",
                        peer="engineering",notify=True,work_id=other)
            context, schema, _ = runtime.brain.prepare(db,recipient,self.swarm.catalog,self.now)
            runtime.org_lineage.Inputs().prepare(db,self.now,context,[])
            runtime.brain.revision_choices(db,"engineering",context,schema)
            self.assertEqual(context["my_work"]["inspect"]["id"],other)
            self.assertEqual(context["my_work"]["revisable_ids"], [current])
            field = schema["properties"]["deliverable"]["properties"]["revision_of"]
            for value in (0,current):
                self.assertTrue(contract._matches(value,field))
            for value in (old,other):
                self.assertFalse(contract._matches(value,field))
            context["my_work"]["mine"] = []
            runtime.brain.revision_choices(db,"engineering",context,schema)
            self.assertEqual(field["enum"],[0])
            self.assertFalse(context["my_work"]["revisable_ids"])
            with self.assertRaisesRegex(ValueError,"author"):
                item(recipient,other)

    def test_repeated_start_supersedes_only_the_older_control_messages(self):
        self.update("UPDATE org_minds SET next_at=?", NOW+store.DAY)
        for step in range(7):
            self.owner_action("stop")
            self.owner_action("start", goal=f"Priority {step}",budget=96,concurrency=1,_ceiling=1,_deployment="")
        self.ask("coordinator", "Keep this separate request.")
        self.restart()
        self.assertTrue(self.tick())
        self.assertEqual([m["body"] for m in self.sent[-1]["messages"]],
                         ["Priority 6", "Keep this separate request."])
        self.assertEqual(self.one("SELECT count(*) FROM org_events WHERE kind='control' AND peer_id='coordinator'")[0], 7)
        self.assertFalse(self.tick(after=6))
        self.assertEqual(self.usage()["calls"], 1)

    def test_unseen_owner_group_messages_keep_only_the_manager_due(self):
        self.update("UPDATE org_minds SET next_at=?", NOW+store.DAY)
        group = self.owner_action("create_group", title="Review", members=["engineering","auxpow"])["group_id"]
        def post(n):
            return self.owner_action("group_message",group_id=group,revision=1,body=f"Question {n}")["event_id"]
        ids = [post(n) for n in range(7)]
        self.assertTrue(self.tick(revisit_minutes=10080))
        self.restart()
        self.assertTrue(self.tick(after=5,revisit_minutes=10080,during=lambda:ids.append(post(7))))
        self.restart()
        self.assertTrue(self.tick(after=5,revisit_minutes=10080))
        self.assertFalse(self.tick(after=5))
        self.assertEqual([p["id"] for turn in self.sent for p in turn["group_chats"][0]["posts"]
                          if p.get("sender")=="owner"],ids)
        self.assertEqual([turn["group_request"]["posts"] for turn in self.sent],[ids[:6],ids[6:7],ids[7:]])
        self.assertEqual([turn["you"]["id"] for turn in self.sent], ["engineering"]*3)

    def test_group_reply_stops_when_a_member_outside_reporting_line_retires(self):
        group = self.owner_action("create_group", title="Workshop", members=["engineering","auxpow"])["group_id"]
        self.owner_action("group_message", group_id=group, revision=1, body="Should we revise this?")
        self.ask("engineering")
        def retire():
            with store.database(self.path,write=True) as db:
                store.retire(db,self.now,store.member(db,"auxpow"),"Change of role.",True,owner=True)
        self.assertTrue(self.tick(during=retire,
            messages=[dict(action="group_message",group_id=group,body="Response to the earlier group")]))
        self.assertEqual(tuple(self.one("SELECT status,charged FROM org_turns")), ("interrupted",1))
        self.assertEqual(self.one("SELECT count(*) FROM org_events WHERE kind='group'")[0], 1)
        self.assertEqual(self.one("SELECT revision FROM org_chat_groups")[0], 2)

    def test_ordinary_manager_rechecks_direct_report_email_before_send_and_before_commit(self):
        def connected(actor):
            self.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                           VALUES(?,'email','botsinbox',?,?,'fixture')""", actor,actor,actor+"@example.invalid")
        question = self.ask("engineering")
        self.assertTrue(self.tick(before=lambda:connected("protocol"),signal="owner"))
        self.assertEqual(self.usage()["calls"], 0)
        self.assertTrue(self.tick(during=lambda:connected("engineering-team"),signal="owner"))
        self.assertEqual(self.usage()["calls"], 1)
        self.assertFalse(self.rows("SELECT 1 FROM org_events WHERE attention"))
        self.assertEqual(self.one("SELECT unread FROM org_events WHERE id=?",question)[0], 1)
        self.assertTrue(self.tick())
        self.assertEqual(self.sent[-1]["email_followup"], {})
        self.assertEqual(self.one("SELECT unread FROM org_events WHERE id=?",question)[0], 0)

    def test_neutral_heading_does_not_copy_private_report_to_another_member(self):
        self.ask("engineering")
        self.assertTrue(self.tick(title="Private report",messages=[{**mail("protocol"),"subject":" "}]))
        self.assertEqual(tuple(self.one("SELECT title,body FROM org_events WHERE kind='handoff'")),
                         ("Team message",mail("protocol")["body"]))

    def test_empty_private_message_slots_cannot_pause_ordinary_work(self):
        for i, actor in enumerate(("engineering", "protocol", "engineering-team")):
            self.ask(actor)
            self.restart()
            parent = self.one("SELECT parent_id FROM org_members WHERE id=?", actor)[0]
            self.assertTrue(self.tick(after=180 if i else 0, deliverable=BRIEF,
                                      messages=[dict(to=parent, subject=" ", body="\n")]))
            self.assertEqual(self.sent[-1]["you"]["id"], actor)
        self.assertEqual(tuple(self.one("SELECT enabled,failures FROM org_control")), (1, 0))
        self.assertEqual(self.one("SELECT count(*) FROM org_work")[0], 3)
        self.assertEqual(self.usage()["calls"], 3)
        self.assertFalse(self.rows("SELECT id FROM org_events WHERE kind='handoff' OR unread"))

    def test_message_cap_counts_real_actions_and_reports_overflow(self):
        self.ask("engineering")
        self.assertTrue(self.tick(messages=[dict(to="", subject="", body=""), mail("protocol"),
                                            mail("engineering-team"), mail("marketing"),
                                            mail("developers", "Private fourth request")]))
        self.assertEqual([r[0] for r in self.rows(
            "SELECT peer_id FROM org_events WHERE kind='handoff' ORDER BY id")],
            ["protocol", "engineering-team", "marketing"])
        held = self.one("SELECT member_id,body FROM org_events WHERE kind='returned'")
        self.assertEqual(held["member_id"], "engineering")
        self.assertIn("three", held["body"])
        self.assertNotIn("Private fourth request", held["body"])
        self.assertEqual(self.usage()["calls"], 1)

    def test_work_instructions_cover_all_roles_and_kinds(self):
        with store.database(self.path) as db:
            for actor in ("coordinator","engineering","protocol","auxpow","spanish-glossary"):
                with self.subTest(actor=actor):
                    _, _, instructions = runtime.brain.prepare(
                        db,store.member(db,actor),self.swarm.catalog,self.now)
                    self.assertIn("every nonempty deliverable.kind",instructions)
                    self.assertIn("nonempty deliverable.title",instructions)
                    self.assertIn("nonempty deliverable.body",instructions)
                    self.assertIn("1–3000",instructions)
        for kind in work.KINDS:
            with self.subTest(kind=kind):
                for field, label in (("title","work title"),("body","work description")):
                    with self.assertRaisesRegex(ValueError,f"The {label} is empty"):
                        work.prepare(dict(BRIEF,kind=kind,**{field:" \n "}),{})
        self.assertIsNone(work.prepare(dict(kind=""),{}))

    def test_work_field_rejections_are_private_and_the_retry_keeps_the_complete_item(self):
        for field, value, reason in (
                ("title","  ","The work title is empty."),
                ("body","\n ","The work description is empty."),
                ("title","sensitive "+"T"*116,"The work title exceeds 125 characters."),
                ("body","sensitive "+"🌐"*4491,"The work description exceeds 4500 characters."),
                ("body","sensitive\x00","Use plain text for the work description field.")):
            with self.subTest(reason=reason):
                key = self.ask("engineering")
                calls = self.usage()["calls"]
                with self.assertLogs(runtime.LOG,"WARNING") as log:
                    self.tick(after=5,deliverable={**BRIEF,field:value},memory="sensitive memory",
                              report="sensitive report",messages=[mail("protocol")],management=HIRE)
                row = self.one("SELECT * FROM org_turns ORDER BY id DESC LIMIT 1")
                self.assertEqual(row["status"],"failed")
                self.assertEqual(row["result"],f"Turn rejected. {reason} No changes applied.")
                self.assertEqual((row["input_tokens"],row["output_tokens"]),USAGE)
                self.assertEqual(self.usage()["calls"],calls+1)
                self.assertNotIn("sensitive",str(log.output))
                self.assertEqual(self.one("SELECT unread FROM org_events WHERE id=?",key)[0],1)
                self.assertEqual(self.one("SELECT next_at FROM org_minds WHERE id='engineering'")[0],self.now+900)
                self.assertEqual(self.one("SELECT count(*) FROM org_work")[0],calls//2)
                self.assertFalse(self.rows("SELECT * FROM org_notes"))
                self.assertFalse(self.rows("SELECT * FROM org_events WHERE kind IN ('hire','handoff')"))
                runtime._fail(self.path,row["id"],self.now,"Duplicate",usage=(99,99),member_only=True)
                self.assertEqual(self.one("SELECT * FROM org_turns WHERE id=?",row["id"]),row)
                self.assertEqual(self.one("SELECT failures FROM org_control")[0],1)
                self.restart()
                self.assertTrue(self.tick(after=900,deliverable=dict(BRIEF,title="T"*125,body="🌐"*4500)))
                self.assertEqual(self.sent[-1]["you"]["id"],"engineering")
                prompt = self.request.call_args.args[4]
                self.assertIn(reason,prompt)
                self.assertIn("Check both deliverable.title and deliverable.body",prompt)
                self.assertNotIn("sensitive",prompt+json.dumps(self.sent[-1]))
                self.assertEqual(self.one("SELECT unread FROM org_events WHERE id=?",key)[0],0)
                self.assertEqual(tuple(self.one("SELECT title,body FROM org_work ORDER BY id DESC LIMIT 1")),
                                 ("T"*125,"🌐"*4500))
                self.assertEqual(self.one("SELECT failures FROM org_control")[0],0)
                self.assertEqual(self.request.call_count,calls+2)

    def test_historical_work_rejections_offer_safe_specific_repair(self):
        self.ask("engineering")
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.tick(deliverable=dict(BRIEF,body=""))
        for issue in ("Turn rejected. Check the work description field (maximum 4500 characters). No changes applied.",
                      "Turn rejected. Check the work title field (maximum 125 characters). No changes applied.",
                      "Turn rejected. Validation failed while checking the deliverable. No changes applied.",
                      "Turn rejected. No decisions were applied."):
            self.update("UPDATE org_turns SET result=?",issue)
            with store.database(self.path) as db:
                hint = runtime._repair_hint(db,"engineering",500)
                self.assertIn("Check both deliverable.title and deliverable.body",hint)
                self.assertIn("return no deliverable",hint)
                self.assertEqual(runtime._repair_hint(db,"protocol",500),"")
        self.update("UPDATE org_turns SET result='Turn rejected. private prose. No changes applied.'")
        with store.database(self.path) as db:
            self.assertNotIn("private prose",runtime._repair_hint(db,"engineering",500))

    def test_direct_question_only_wakes_its_recipient_during_routine_spacing(self):
        self.swarm.org_parallelism = 2
        authorize(self.swarm,self.now,self.request)
        self.assertTrue(self.tick())
        self.now+=1
        self.owner_action("message",member_id="marketing",body="Please check the draft.")
        siblings=[]
        self.assertTrue(self.tick(during=lambda:siblings.append(self.tick())))
        self.assertEqual([c["you"]["id"] for c in self.sent],["coordinator","marketing"])
        self.assertEqual(siblings,[False])
        self.assertFalse(self.tick(after=3))
        self.assertTrue(self.tick(after=1))

    def test_local_work_failure_allows_another_worker_before_send(self):
        self.swarm.org_parallelism = 2
        authorize(self.swarm,self.now,self.request)
        self.ask("engineering")
        self.ask("marketing")
        def sibling():
            self.assertTrue(self.tick(deliverable=dict(BRIEF,body="")))
            self.assertEqual(self.one("SELECT member_id FROM org_turns WHERE status='failed'")[0],"marketing")
            self.assertEqual(tuple(self.one("SELECT enabled,failures,next_at,issue FROM org_control")),(1,1,0,""))
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.assertTrue(self.tick(before=sibling))
        self.assertEqual([c["you"]["id"] for c in self.sent],["marketing","engineering"])
        self.assertEqual(self.usage()["calls"],2)
        self.assertEqual(self.one("SELECT failures FROM org_control")[0],0)
        self.assertEqual(self.one("SELECT peer_id FROM org_events WHERE unread")[0],"marketing")

    def test_local_work_failure_preserves_parallel_provider_hold(self):
        self.swarm.org_parallelism = 2
        authorize(self.swarm,self.now,self.request)
        self.ask("engineering")
        def fail():
            raise StepError("Unavailable.",wait=270,usage=USAGE)
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.tick(deliverable=dict(BRIEF,title=""),during=lambda:self.tick(during=fail))
        ctl = self.one("SELECT * FROM org_control")
        self.assertEqual((ctl["failures"],ctl["next_at"],ctl["enabled"]),(2,NOW+270,1))
        self.assertIn("Hosted API",ctl["issue"])
        self.assertTrue(runtime.provider_hold(ctl,self.now))
        self.restart()
        self.owner_action("message",member_id="marketing",body="Please review.")
        self.assertFalse(self.tick(after=269))
        self.assertTrue(self.tick(after=1))
        self.assertEqual(self.sent[-1]["you"]["id"],"marketing")
        self.assertEqual(self.one("SELECT failures FROM org_control")[0],0)

    def test_local_rejection_does_not_hide_an_unspent_provider_pause(self):
        self.ask("engineering")
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.tick(deliverable=dict(BRIEF,body=""))
        def busy():
            raise StepError("Private provider detail.",unspent=True,wait=75)
        self.assertTrue(self.tick(before=busy))
        self.owner_action("message",member_id="marketing",body="A separate question.")
        self.assertEqual(tuple(self.one("SELECT failures,issue,next_at FROM org_control")),
                         (1,runtime._API_WAIT,NOW+75))
        self.assertFalse(self.tick(after=74))
        self.assertTrue(self.tick(after=1))
        self.assertEqual(self.usage()["calls"],2)
        self.assertEqual(self.one("SELECT failures FROM org_control")[0],0)

    def test_member_repair_does_not_turn_pacing_into_a_provider_failure(self):
        self.update("UPDATE org_control SET budget=48")
        authorize(self.swarm,self.now,self.request)
        for _ in range(5):
            self.assertTrue(self.tick(after=6))
        self.ask("engineering")
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.assertTrue(self.tick(after=6,deliverable=dict(BRIEF,title="")))
        self.assertFalse(self.tick(after=6))
        ctl = self.one("SELECT * FROM org_control")
        self.assertEqual(ctl["issue"],runtime._HOURLY)
        self.assertFalse(runtime.provider_hold(ctl,self.now))
        self.ask("marketing")
        self.assertTrue(self.tick())
        self.assertEqual(self.sent[-1]["you"]["id"],"marketing")
        self.assertEqual(self.one("SELECT failures FROM org_control")[0],0)
        self.assertFalse(self.tick(after=6))

    def test_three_consecutive_work_rejections_pause_without_provider_wait(self):
        for actor in ("engineering","marketing","protocol"):
            self.ask(actor)
        with self.assertLogs(runtime.LOG,"WARNING"):
            for i in range(3):
                self.restart()
                self.assertTrue(self.tick(deliverable=dict(BRIEF,body="")))
                self.assertEqual(tuple(self.one("SELECT failures,enabled FROM org_control")),(i+1,int(i<2)))
        self.assertEqual(self.usage()["calls"],3)
        self.assertEqual(len({c["you"]["id"] for c in self.sent}),3)
        self.assertEqual(self.one("SELECT count(*) FROM org_events WHERE unread")[0],3)
        self.assertEqual(self.one("SELECT count(*) FROM org_events WHERE kind='interruption'")[0],3)
        ctl = self.one("SELECT * FROM org_control")
        self.assertEqual(ctl["stopped_at"],NOW)
        self.assertIn("The work description is empty.",ctl["issue"])
        self.restart()
        self.assertFalse(self.tick(after=901))

    def test_own_rejection_guides_next_attempt_without_leaking_draft(self):
        self.ask("engineering")
        with self.assertLogs(runtime.LOG,"WARNING"):
            self.tick(messages=[{**mail("protocol"),"subject":"unpublished "*20}])
        self.restart()
        self.ask("engineering")
        with store.database(self.path) as db:
            self.assertEqual(runtime._repair_hint(db,"protocol",500),"")
        self.assertTrue(self.tick(after=181,title="Standup reply"))
        instructions = self.request.call_args.args[4]
        self.assertIn("Check the subject field",instructions)
        self.assertNotIn("unpublished",instructions)
        with store.database(self.path) as db:
            self.assertEqual(runtime._repair_hint(db,"engineering",500),"")

    def test_provider_contention_does_not_invent_or_replace_repair_instructions(self):
        def busy():
            raise StepError("A Codex task is in progress.", wait=10, unspent=True)

        self.ask("engineering")
        self.tick(before=busy)
        with self.assertLogs(runtime.LOG, "WARNING"):
            self.tick(after=10, messages=[{**mail("protocol"), "subject":"unpublished "*20}])
        self.assertNotIn("Your previous result was not applied", self.request.call_args.args[4])
        self.tick(after=900, before=busy)
        self.restart()
        self.assertTrue(self.tick(after=10))
        self.assertIn("Check the subject field", self.request.call_args.args[4])
        self.assertNotIn("unpublished", self.request.call_args.args[4])
        self.assertEqual(self.usage()["calls"], 2)
        self.assertEqual(tuple(self.one("SELECT failures,enabled FROM org_control")), (0,1))

    def test_three_charged_provider_failures_pause_even_after_restart(self):
        def invalid_output():
            raise StepError("Synthetic malformed result with private text.", usage=USAGE)

        for _ in range(3):
            self.assertTrue(self.tick(after=60,during=invalid_output))
        self.restart()
        self.assertFalse(self.tick(after=store.DAY-1000))
        self.assertEqual(tuple(self.one("SELECT enabled,failures FROM org_control")), (0,3))
        self.assertEqual(self.usage()["output_tokens"], 3*USAGE[1])
        self.assertEqual(self.usage()["calls"], 3)
        events = self.rows("SELECT body FROM org_events WHERE kind='interruption'")
        self.assertEqual(len(events), 3)
        self.assertNotIn("private text", str([r[0] for r in events]))
        issue = self.one("SELECT issue FROM org_control")[0]
        self.assertIn("Hosted API",issue)
        self.assertNotIn("private text",issue)

    def test_provider_limit_is_distinct_from_invalid_work(self):
        def limit():
            raise StepError("Hosted API reached the turn's output limit.")
        self.tick(during=limit)
        self.assertEqual(self.one("SELECT issue FROM org_control")[0],
                         "Hosted API reached the turn's output limit. Token usage was not reported.")
        self.assertEqual(self.usage()["awaiting"],1)

    def test_contending_workers_never_claim_the_same_or_a_second_turn(self):
        entered, resume = Event(), Event()

        def hold():
            entered.set()
            self.assertTrue(resume.wait(timeout=5))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.tick, during=hold)
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertFalse(pool.submit(self.process).result(timeout=5))
                self.assertEqual(self.one("SELECT status FROM org_turns")[0], "working")
                self.assertEqual(self.usage()["awaiting"], 1)
            finally:
                resume.set()
            self.assertTrue(first.result(timeout=5))
        self.assertEqual(self.usage()["awaiting"], 0)
        self.assertEqual(self.request.call_count, 1)
        self.assertEqual(self.one("SELECT count(*) FROM org_turns")[0], 1)

    def test_expired_sent_attempt_does_not_publish_on_late_return_or_block_its_successor(self):
        def reclaim():
            self.now += runtime.LEASE
            self.restart()
            with store.database(self.path,write=True) as db:
                successor = runtime._claim(db,self.now,swarm=self.swarm,hosted_model=self.swarm.org_api_model)
            self.assertIsNotNone(successor)

        self.tick(during=reclaim, deliverable=BRIEF, memory="Late result.")
        self.assertFalse(self.rows("SELECT * FROM org_work"))
        self.assertFalse(self.rows("SELECT * FROM org_notes"))
        self.assertEqual([row[0] for row in self.rows("SELECT status FROM org_turns ORDER BY id")],
                         ["expired","preparing"])
        self.assertEqual(self.usage()["input_tokens"], USAGE[0])
        self.assertFalse(self.tick(after=runtime.LEASE-1))
        self.assertTrue(self.tick(after=1))
        self.assertEqual(self.usage()["calls"], 2)
        self.assertEqual(self.one("SELECT sum(turns) FROM org_minds")[0], 1)

    def test_owner_first_then_unserved_member_beats_busy_branch(self):
        self.update("UPDATE org_minds SET next_at=?", NOW+store.DAY)
        self.update("UPDATE org_minds SET next_at=0 WHERE id='auxpow'")
        self.now += 3*3600
        with store.database(self.path,write=True) as db:
            store.event(db,self.now,"engineering","handoff","New work",peer="protocol",notify=True)
        self.ask("marketing")
        self.assertTrue(self.tick())
        self.assertTrue(self.tick(after=5))
        self.assertTrue(self.tick(after=5))
        self.assertEqual([c["you"]["id"] for c in self.sent], ["marketing","auxpow","protocol"])
