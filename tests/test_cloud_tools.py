"""The real hosted turn, fake HTTPS. No Studio notes are sent to a real API."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply, response
from studio import org_knowledge, org_store, cloud_tools, org_lineage


class MemoryTools(TestCase):
    def setUp(self):
        self.outputs=[]
        self.query={"query":"saffron"}
        self.before_second=self.after_second=None
        self.f=f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.transport
        f.setUp()
        self.path=f.owner.swarm.db_path
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("No network")))
        with org_store.database(self.path,write=True) as db:
            aster=org_store.member(db,"coordinator")
            self.other=db.execute("SELECT id FROM org_members WHERE sector='engineering' AND active LIMIT 1").fetchone()[0]
            manager=org_store.member(db,self.other)
            self.note=org_store.remember(db,f.now-50,"owner","personal",aster,"note",
                            "Saffron","A soft blue cover for the beginner guide.","My notebook")
            org_store.remember(db,f.now-49,"owner","personal",manager,"note",
                            "Saffron","Separate personal material.","Another notebook")
            org_store.remember(db,f.now-48,"owner","shared",aster,"lesson",
                            "Saffron","The style guide is final.","Design review")
            for n in range(12):
                org_store.remember(db,f.now-40+n,"owner","personal",aster,"note",
                                   "Other work","Other unrelated work no. "+str(n),"My notebook")

    def transport(self,*a,**kw):
        conn=dispatch.SharedDispatch.transport(self.f,*a,**kw)
        if self.outputs and self.before_second:
            self.before_second()
        original=conn.request.side_effect
        def send(method,path,*,body,headers):
            packet=json.loads(body)
            self.outputs.append(packet)
            payload=packet["input"]
            base=payload if isinstance(payload,str) else payload[0]["content"]
            original(method,path,body=json.dumps({**packet,"input":base}),headers=headers)
            if packet.get("tools") and packet.get("tool_choice")!="none":
                conn.getresponse.return_value=reply(response(output=[
                    dict(type="reasoning",id="rs_1",summary=[],encrypted_content="opaque-reasoning"),
                    dict(type="message",id="msg_1",role="assistant",phase="commentary",status="completed",
                         content=[dict(type="output_text",text="Checking our design decisions.")]),
                    dict(type="function_call",id="fc_1",arguments=json.dumps(self.query),
                         name="search_studio",call_id="call_notes",status="completed")]))
            else:
                if self.after_second:
                    self.after_second()
                doc=json.loads(conn.getresponse.return_value.getvalue())
                part=doc["output"][-1]["content"][0]
                result=json.loads(part["text"])
                result.update(memory="The design brief now calls for illustrations.",
                              team_lesson="Double-check figure captions.")
                part["text"]=json.dumps(result)
                conn.getresponse.return_value=reply(doc)
        conn.request.side_effect=send
        return conn

    def run_turn(self,budget=3):
        self.f.start(budget)
        self.assertTrue(self.f.tick(self.f.worker))
        return self.f.rows(self.f.cold(),"SELECT status,charged,input_tokens,output_tokens FROM org_turns ORDER BY id")

    def withdraw(self):
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,self.note,now=self.f.now)

    def _parallel(self,budget,*,stagger=False):
        f=self.f
        for actor in ("coordinator","engineering"):
            f.action("message",member_id=actor,request_id="ask-"+actor,
                     version=f.owner.settings()["version"],body="Check both scales.")
        f.start(budget)
        admitted=Event()
        barrier=Barrier(2,timeout=6)
        def overlap():
            if len(self.outputs)<=2:
                admitted.set()
                barrier.wait()
        f.during=overlap
        second=f.cold()
        with ThreadPoolExecutor(2) as pool:
            first=pool.submit(f.tick,f.worker)
            if stagger:
                self.assertTrue(admitted.wait(5))
            other=pool.submit(f.tick,second)
            self.assertTrue(first.result() and other.result())
        self.assertEqual(len(self.outputs),budget)
        self.assertEqual(sum(p.get("tool_choice")=="none" for p in self.outputs),budget-2)
        cold=f.cold()
        self.assertEqual(f.rows(cold,"SELECT count(*) FROM org_chat_answers"),[(2,)])
        self.assertFalse(cold.settings()["held_turns"])

    def test_last_two_calls_go_to_two_answers(self):
        self._parallel(2)

    def test_waiting_conversation_gets_the_other_slot_before_dispatch(self):
        self._parallel(2,stagger=True)

    def test_three_calls_fund_one_lookup_and_two_answers(self):
        self._parallel(3)

    def test_four_calls_fund_two_lookups_and_two_answers(self):
        self._parallel(4)

    def test_pacing_leaves_an_answer_in_the_last_ordinary_slot(self):
        f=self.f
        f.start(36)
        # Two searches consume four calls. Use a direct answer in slot five.
        self.assertTrue(f.tick(f.worker,5))
        self.assertTrue(f.tick(f.worker,10))
        with patch("studio.cloud_tools.eligible",return_value=False):
            self.assertTrue(f.tick(f.worker,15))
        self.assertTrue(f.tick(f.worker,20))
        self.assertEqual(len(self.outputs),6)
        self.assertNotIn("tools",self.outputs[-1])
        self.assertFalse(f.cold().settings()["held_turns"])
        f.action("message",member_id="coordinator",request_id="priority",
                 version=f.owner.settings()["version"],body="Which scale did you pick?")
        self.assertTrue(f.tick(f.worker,25))
        self.assertEqual(self.outputs[-1].get("tool_choice"),"none")
        self.assertFalse(f.cold().settings()["held_turns"])

    def test_search_uses_decoded_length_for_escaped_unicode(self):
        self.query={"query":"🛠"*200}
        self.assertGreater(len(json.dumps(self.query)),2048)
        self.assertEqual(self.run_turn(),[("completed",1,125,34)]*2)
        self.assertEqual(self.outputs[-1]["input"][-1]["type"],"function_call_output")

    def test_search_spans_two_receipts_and_records_a_scoped_continuation(self):
        self.assertEqual(self.run_turn(),[("completed",1,125,34)]*2)
        first,second=self.outputs
        self.assertFalse(first["store"])
        self.assertFalse(first["parallel_tool_calls"])
        self.assertNotIn("soft blue cover",first["input"])
        self.assertEqual(first["tools"][0]["name"],"search_studio")
        self.assertEqual(second["tool_choice"],"none")
        prior=second["input"][1:-1]
        self.assertEqual([item["id"] for item in prior],["rs_1","msg_1","fc_1"])
        self.assertEqual(prior[1]["phase"],"commentary")
        self.assertEqual(prior[0]["encrypted_content"],"opaque-reasoning")
        self.assertEqual(second["input"][-1]["call_id"],"call_notes")
        self.assertEqual(second["input"][-1]["type"],"function_call_output")
        output=second["input"][-1]["output"]
        self.assertIn("soft blue cover",output)
        self.assertIn("style guide is final",output)
        self.assertNotIn("Separate personal material",str(self.outputs))
        with org_store.database(self.f.cold().swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT uses FROM org_recalled WHERE family='note' AND ref=?",
                                        (self.note,)).fetchone()[0],1)
            for member,includes in [("coordinator",True),(self.other,False)]:
                who=org_store.member(db,member)
                rows=cloud_tools.search(db,who,"illustrations saffron",None,org_lineage.Inputs(),[],self.f.now)
                self.assertIn("style guide is final",str(rows))
                self.assertEqual("calls for illustrations" in str(rows),includes)
                self.assertEqual("soft blue cover" in str(rows),includes)

    def test_cross_language_retrieval_survives_restart_and_withdrawal(self):
        from studio import cloud_daemon, org_semantic
        from tests.test_org_semantic import Vectors
        import os

        def make_index():
            if os.getenv("STUDIO_MEMORY_MODEL_DIR"):
                result = cloud_daemon._memory_index()
                self.assertIsNotNone(result)
                self.addCleanup(result.encoder.close)
                return result
            # Run the same storage and ranking path without downloading weights in CI.
            return org_semantic.Index(Vectors())

        query = "How can I get a ride to the airport?"
        body = "Necesito un taxi para ir al aeropuerto."
        ident = "stronghit" if not os.getenv("STUDIO_MEMORY_MODEL_DIR") else "Viaje"
        with org_store.database(self.path, write=True) as db:
            for member in ("coordinator", self.other):
                note = org_store.remember(db, self.f.now-120, "owner", "personal",
                    org_store.member(db, member), "note", ident, body, "Notebook")
                if member == "coordinator":
                    mine = note
        first = make_index()
        self.assertGreater(first.update(self.path, limit=100), 0)
        path = self.f.cold().swarm.db_path
        restarted = make_index()
        self.assertEqual(restarted.update(path, limit=100), 0)

        def find(index):
            with org_store.database(path) as db:
                who = org_store.member(db, "coordinator")
                matches = cloud_tools.search(db, who, query, index, org_lineage.Inputs(), [], self.f.now)
                return [r["id"] for r in matches["matches"]]

        self.assertNotIn(mine, find(None))
        self.assertEqual(find(restarted)[0], mine)
        self.assertNotIn(note, find(restarted))
        with org_store.database(self.path, write=True) as db:
            org_knowledge.withdraw(db, mine, now=self.f.now)
        self.assertNotIn(mine, find(restarted))

    def test_no_tool_when_one_call_left(self):
        self.assertEqual(self.run_turn(1),[("completed",1,125,34)])
        self.assertNotIn("tools",self.outputs[0])

    def test_model_cannot_choose_someone_elses_scope(self):
        self.query["member_id"]=self.other
        self.assertEqual(self.run_turn(),[("failed",1,125,34)])
        self.assertEqual(len(self.outputs),1)

    def test_withdrawal_before_continuation_stops_second_send(self):
        self.before_second=self.withdraw
        self.assertEqual(self.run_turn(),[("completed",1,125,34),("interrupted",0,None,None)])
        self.assertEqual(len(self.outputs),1)

    def test_withdrawal_after_continuation_keeps_usage_and_discards_copy(self):
        self.after_second=self.withdraw
        self.assertEqual(self.run_turn(),[("completed",1,125,34),("interrupted",1,125,34)])
        self.assertEqual(self.f.rows(self.f.owner,"SELECT turns FROM org_minds WHERE id='coordinator'"),[(0,)])

    def test_stop_before_followup(self):
        self.before_second=self.f.stop
        self.assertEqual(self.run_turn(),[("completed",1,125,34),("interrupted",0,None,None)])
        self.assertEqual(len(self.outputs),1)
        self.assertEqual([t["turn_id"] for t in self.f.cold().settings()["held_turns"]],[2])

    def test_changed_roster_before_lookup_receipt_holds_the_first_send(self):
        f=self.f
        def send(op,request,**data):
            return f.action(op,request_id=request,version=f.owner.settings()["version"],**data)
        send("message","question",member_id="coordinator",body="Review the diagram.")
        group=send("group","create",action="create_group",title="Design",
                   members=["coordinator","engineering"],teams=[])["group_id"]
        send("group-message","post",group_id=group,revision=1,body="Check the scale.")
        f.during=lambda: send("group","add",action="add_group",group_id=group,revision=1,
                              members=["marketing"],teams=[])
        self.assertEqual(self.run_turn(),[("interrupted",1,125,34)])
        self.assertEqual([t["turn_id"] for t in f.cold().settings()["held_turns"]],[1])
        self.assertEqual(len(self.outputs),1)

    def test_old_workspace_interrupted_between_lookup_and_followup(self):
        class WorkerLost(BaseException):
            pass
        def crash():
            raise WorkerLost()
        self.before_second=crash
        with self.assertRaises(WorkerLost):
            self.run_turn(2)
        self.before_second=None
        with org_store.database(self.path,write=True) as db:
            db.execute("DROP TABLE org_pending_sends")
        self.assertTrue(self.f.tick(self.f.cold(),901))
        self.assertEqual([c[0] for c in self.f.calls],["coordinator","engineering"])
        self.assertEqual([t["turn_id"] for t in self.f.cold().settings()["held_turns"]],[2])

    def test_lost_followup_cannot_repeat_a_paid_lookup(self):
        def unavailable():
            raise OSError("Synthetic connection setup failure")
        self.before_second=unavailable
        self.assertEqual(self.run_turn(budget=2),[("completed",1,125,34),("failed",0,None,None)])
        self.assertEqual(len(self.outputs),1)
        cold=self.f.cold()
        self.assertEqual([t["turn_id"] for t in cold.settings()["held_turns"]],[2])
        self.before_second=None
        self.assertTrue(self.f.tick(cold,1000))
        self.assertEqual([call[0] for call in self.f.calls],["coordinator","engineering"])
