"""Exercise the real Live SDK and cold Studio instances, with offline transport only."""
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest import SkipTest, TestCase
from unittest.mock import patch

from tests import test_pg_dispatch as dispatch
from studio import cloud_voice, org_chat, org_knowledge, org_spoken, org_store as store
try:
    import openai
    import httpx2
except ImportError:
    raise SkipTest("Install the hosted SDK to exercise Live.")


def line(text, start=0, role="user"):
    return {"id":"part_"+str(start),"role":role,"text":text,"from":start,"to":start+500}


def call(name="search_studio", **args):
    return {"name":name,"arguments":json.dumps(args),"call_id":"tool_"+name}


class Live(TestCase):
    def setUp(self):
        self.f=f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.ordinary
        f.setUp()
        self.path=f.owner.swarm.db_path
        self.now=f.now
        self.actor="coordinator"
        self.ticket=secrets.token_urlsafe(24)
        self.sent=[]
        self.errors=[]
        self.code=200
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))
        self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=self.client))
        self.addCleanup(self.assertEqual,self.errors,[])

    def client(self,**kw):
        return httpx2.Client(transport=httpx2.MockTransport(self.transport),**kw)

    def ordinary(self,*args,**kw):
        conn=dispatch.SharedDispatch.transport(self.f,*args,**kw)
        original=conn.request.side_effect
        def send(method,path,*,body,headers):
            self.packet=json.loads(json.loads(body)["input"])
            original(method,path,body=body,headers=headers)
        conn.request.side_effect=send
        return conn

    def transport(self,request):
        try:
            self.assertEqual(str(request.url),"https://api.openai.com/v1/live/sessions")
            self.assertEqual(request.method,"POST")
            body=json.loads(request.content)
            self.sent.append(body)
            self.assertEqual(body["transport"]["type"],"webrtc")
            self.assertEqual(body["session"]["delegation"]["type"],"responses")
            self.assertEqual(body["session"]["model"],"gpt-live-1.1")
            self.assertIs(body["session"]["store"],False)
            self.assertNotIn("format",body["session"]["audio"])
            return httpx2.Response(self.code,json=dict(session=dict(id="ls_offline"),
                         transport=dict(sdp="v=0\r\nm=audio 9",type="webrtc")))
        except Exception as e:
            self.errors.append(str(e))
            raise

    def data(self):
        return dict(action="start",member=self.actor,ticket=self.ticket,
                    sdp="v=0\r\nm=audio 9",confirm=True)

    def start(self):
        response=self.f.action("voice",**self.data())
        self.assertEqual(set(response),{"expires","sdp"})
        self.assertEqual(response["sdp"],"v=0\r\nm=audio 9")
        return self.sent[-1]["session"]

    def dm(self,text):
        self.f.action("message",member_id="coordinator",body=text,request_id=secrets.token_urlsafe(22),
                      version=self.f.owner.settings()["version"])

    def commands(self, **data):
        return self.f.action("voice",action="update",ticket=self.ticket,payload=json.dumps(data))

    def end(self):
        self.f.action("voice",action="end",ticket=self.ticket)

    def test_studio_to_voice_to_cold_text_and_another_call(self):
        self.dm("For the Bogotá workshop, plan a lecture first.")
        session=self.start()
        self.assertIn("lecture first",str(session["input"]))
        self.assertEqual(session["audio"]["output"]["voice"],"marin")
        self.assertIn("Latin American",session["instructions"])
        correction="Change the Bogotá workshop. Start with a running demo, then the talk."
        lines=[line("A lecture first.",400,"assistant"),line(correction,1700)]
        self.assertEqual(self.commands(lines=lines)["saved"],2)
        self.assertEqual(self.commands(lines=lines)["saved"],0)
        self.end()
        with store.database(self.f.cold().swarm.db_path) as db:
            self.assertNotIn(correction,str(org_chat.history(db,self.now,"dm:coordinator")))
            events=org_spoken.history(db,self.actor,self.now)
            self.assertEqual(events[-1]["role"],"user")
            self.assertEqual(events[-1]["source"],"Studio call")
        self.f.start(24)
        self.dm("How should we open Bogotá?")
        self.assertTrue(self.f.tick(self.f.cold(),after=30))
        self.assertIn(correction,self.packet["recent_dialogue"][-1]["text"])
        self.ticket=secrets.token_urlsafe(24)
        self.assertIn(correction,str(self.start()["input"]))
        self.end()
        self.ticket=secrets.token_urlsafe(24)
        self.actor="engineering"
        other=self.start()
        self.assertNotIn("Bogotá",str(other))
        self.assertNotEqual(session["audio"],other["audio"])

    def test_no_unapproved_send_retries_or_other_member_tool_identity(self):
        with self.assertRaises(ValueError):
            self.f.action("voice",**dict(self.data(),confirm=False))
        self.assertEqual(self.sent,[])
        self.start()
        with self.assertRaises(store.Conflict):
            self.start()
        with self.assertRaises(ValueError):
            self.commands(tools=[call(query="agenda",actor="engineering")])
        self.end()
        with self.assertRaises(store.Conflict):
            self.commands(lines=[line("Arrived too late")])
        self.assertEqual(len(self.sent),1)

    def test_newest_memory_and_team_lesson_visible_excluding_unrelated_private_notes(self):
        with store.database(self.path,write=True) as db:
            a=store.member(db,self.actor)
            b=store.member(db,"engineering")
            key=store.remember(db,self.now,"owner","personal",a,"note","Lantern","Small preview first.","Owner")
            store.remember(db,self.now,"owner","personal",b,"note","Lantern","Large preview first.","Owner")
        self.start()
        result=self.commands(tools=[call(query="Lantern")])
        self.assertEqual([r["type"] for r in result["events"]],["response.item.create","response.create"])
        self.assertIn("Small preview",str(result))
        self.assertNotIn("Large preview",str(result))
        with store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,key,now=self.now+1)
        self.assertNotIn("Small preview",str(self.commands(tools=[call(query="Lantern")])))

    def test_failed_provider_ack_cannot_reissue_session_or_drop_in_another_voice(self):
        self.code=503
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(store.Conflict):
            self.start()
        self.assertEqual(len(self.sent),1)

    def test_parallel_browser_tabs_one_speaker_and_one_followup_receipt(self):
        def attempt(_):
            try:
                return bool(cloud_voice.start(self.f.owner,self.data()))
            except store.Conflict:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(attempt,range(4))),1)
        self.assertEqual(len(self.sent),1)
        tool=call("remember_next",thought="Try the tutorial with Marki.",feeling="curious")
        receipt=self.commands(tools=[tool])
        self.assertEqual(receipt,self.commands(tools=[tool]))
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT count(*) FROM org_voice_tools"),[(1,)])
        self.assertFalse(self.f.owner.settings()["enabled"])

    def test_out_of_order_audio_preserves_who_said_what_through_restart_and_rejects_conflict(self):
        self.start()
        self.commands(lines=[line("Blue",3000),line("Gold",1000,"assistant")])
        with self.assertRaises(store.Conflict):
            self.commands(lines=[line("Different",3000)])
        with store.database(self.f.cold().swarm.db_path) as db:
            self.assertEqual([(l["role"],l["text"]) for l in org_spoken.history(db,self.actor,self.now)],
                             [("assistant","Gold"),("user","Blue")])

    def test_promises_during_an_existing_turn_survive_restart_until_actually_seen(self):
        self.start()
        self.f.start(24)
        todo="Recheck the Bogotá workshop venue."
        def while_busy():
            self.f.during=None
            self.commands(tools=[call("remember_next",thought=todo,feeling="concerned")])
        self.f.during=while_busy
        self.assertTrue(self.f.tick(self.f.worker,after=5))
        self.assertNotIn(todo,str(self.packet))
        self.end()
        cold=self.f.cold()
        self.assertEqual(self.f.rows(cold,"SELECT seen_turn FROM org_voice_tools"),[(None,)])
        with store.database(self.path,write=True) as db:
            self.assertLessEqual(store.member(db,self.actor)["next_at"],self.now+5)
            db.execute("UPDATE org_minds SET next_at=next_at+5000 WHERE id!='coordinator'")
        self.dm("What did we agree to do?")
        self.assertTrue(self.f.tick(cold,after=35))
        self.assertIn(todo,str(self.packet["recent_dialogue"]))
        self.assertEqual(self.packet["recent_mood"]["feeling"],"concerned")
        self.assertIsNotNone(self.f.rows(cold,"SELECT seen_turn FROM org_voice_tools")[0][0])
        self.dm("Which team can do that?")
        self.assertTrue(self.f.tick(self.f.cold(),after=65))
        self.assertNotIn("Voice follow-up",str(self.packet.get("recent_dialogue",[])))

    def test_live_sdk_function_schema_matches_execution_and_rejects_duplicate_keys(self):
        config=self.start()
        schemas=config["delegation"]["responses"]["tools"]
        self.assertEqual([t["name"] for t in schemas if t["type"]=="function"],
                         ["search_studio","remember_next"])
        for name,args in (("search_studio",'{"query":"a","query":"b"}'),
                          ("search_studio",'{"query":"private","member":"engineering"}'),
                          ("remember_next",'{"thought":"draft","feeling":"unrecognized"}')):
            with self.assertRaises(ValueError):
                self.commands(tools=[{"name":name,"arguments":args,"call_id":"invalid_1"}])
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_voice_tools"),[(0,)])


    def test_new_dm_updates_running_private_call_once_without_triggering_speech(self):
        self.dm("Use the original title.")
        session=self.start()
        self.assertIn("session.thinking.append",session["client"]["data_channel"]["allowed_client_events"])
        self.assertEqual(self.commands()["events"],[])
        self.dm("Actually use the new workshop name, Lámpara.")
        batch=self.commands()
        event,=batch["events"]
        self.assertEqual(event["type"],"session.thinking.append")
        self.assertIsNone(event["delegation_id"])
        self.assertIn("Lámpara",event["content"])
        self.assertEqual(self.commands(),batch)
        self.assertEqual(self.commands(through=batch["through"])["events"],[])
        self.end()

    def test_lost_update_replays_ordered_mail_without_skipping_a_burst(self):
        self.start()
        for i in range(9):
            self.dm(f"Workshop change {i}")
        first=self.commands()
        self.assertEqual(self.commands(),first)
        second=self.commands(through=first["through"])
        self.assertEqual(self.commands(through=first["through"]),second)
        self.assertEqual(self.commands(through=second["through"])["events"],[])
        self.assertEqual([e["content"][-1] for e in first["events"]+second["events"]],list("012345678"))

    def test_oversized_tool_inputs_do_not_lose_the_voice_turn(self):
        self.start()
        result=self.commands(lines=[line("A normal question")],tools=[
            call(query="a"*301),call("remember_next",thought="语"*651,feeling="neutral")])
        self.assertEqual(result["saved"],1)
        for event in result["events"][:2]:
            self.assertIn("error",json.loads(event["item"]["output"]))
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_voice_tools"),[(0,)])

    def test_final_capture_can_arrive_at_expiry_without_new_conversation(self):
        self.start()
        self.dm("Keep this for our next meeting.")
        expires=self.f.rows(self.f.owner,"SELECT expires FROM org_calls")[0][0]
        with patch.object(cloud_voice.time,"time",return_value=expires):
            last=line("A final observation",1799400)
            self.assertEqual(self.commands(seconds=1800,lines=[last]),{"events":[],"saved":1})
            with self.assertRaises(store.Conflict):
                self.commands(tools=[call(query="last response")])
            with self.assertRaises(store.Conflict):
                self.commands(lines=[line("Late",1800000)])
        with patch.object(cloud_voice.time,"time",return_value=expires+9):
            with self.assertRaises(store.Conflict):
                self.commands(seconds=1800)
        self.end()
        self.assertEqual(self.f.rows(self.f.owner,"SELECT live_seconds FROM org_calls"),[(1800,)])

    def test_usage_cumulative_and_separate_from_model_receipts(self):
        self.start()
        data=dict(seconds=11,responses=[dict(id="resp-a",inputs=45,outputs=17,cached=32)])
        self.commands(**data)
        self.commands(**data)
        self.commands(seconds=9,responses=[dict(id="resp-b",inputs=6,outputs=9,cached=0)])
        self.end()
        metrics=self.f.cold().settings()["usage"]
        self.assertEqual([metrics[k] for k in ("inputs","outputs","cached","voice_seconds","voice_unreported")],
                         [51,26,32,11,0])
