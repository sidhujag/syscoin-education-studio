"""Current worker private calls against real disposable PG; provider transport synthetic."""
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_operator_live, cloud_presence, cloud_voice, org_spoken, org_store as store
from tests.independent_voice_pg_fixture import paired


def line(text,start=0,role="user"):
    return {"id":"part_"+str(start),"role":role,"text":text,"from":start,"to":start+500}


def call(name="search_studio",**args):
    return {"name":name,"arguments":json.dumps(args),"call_id":"tool_"+name}


class Live(TestCase):
    def setUp(self):
        self.f,self.route=paired(self,worker=True)
        self.path=self.f.owner.swarm.db_path
        self.now=self.f.now
        self.actor="coordinator"
        self.ticket=secrets.token_urlsafe(24)
        self.sent=[]
        self.failure=False
        self.operator=self.enterContext(patch.object(cloud_operator_live,"private",side_effect=self.provider))

    def provider(self,binding,profile,sdp):
        self.assertIsInstance(binding,cloud_operator_live.Binding)
        self.assertEqual(binding,cloud_voice.preflight(self.f.owner,binding.ticket))
        self.assertEqual(binding.actor,self.actor)
        self.assertEqual(binding.route,cloud_operator_live.WORKER)
        self.assertEqual(sdp,"v=0\r\nm=audio 9")
        self.assertEqual(profile["delegation"]["responses"]["model"],"")
        self.assertNotIn("private phrase",str(profile))
        self.sent.append(profile)
        if self.failure:
            raise TimeoutError("Synthetic lost response")
        return Item(session=Item(id="local_voice"),transport=Item(type="webrtc",sdp="v=0\r\nm=audio 8"))

    def data(self):
        return dict(action="start",member=self.actor,ticket=self.ticket,sdp="v=0\r\nm=audio 9",confirm=True)

    def start(self):
        response=cloud_voice.start(self.f.owner,self.data())
        self.assertTrue(response["private_transcript"])
        self.assertEqual(response["sdp"],"v=0\r\nm=audio 8")
        return self.sent[-1]

    def dm(self,text):
        return self.f.action("message",member_id=self.actor,body=text,request_id=secrets.token_urlsafe(22),
                             version=self.f.owner.settings()["version"])["event_id"]

    def commands(self,**data):
        return cloud_voice.process(self.f.owner,self.ticket,data)

    def end(self):
        cloud_voice.end(self.f.owner,self.ticket)

    def output(self,tool):
        return json.loads(self.commands(tools=[tool])["events"][0]["item"]["output"])

    def test_failed_provider_ack_cannot_reissue_session_or_drop_in_another_voice(self):
        self.failure=True
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(store.Conflict):
            self.start()
        self.assertEqual(len(self.sent),1)

    def test_parallel_browser_tabs_one_current_call_and_no_private_followup(self):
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
        self.assertIn("own worker",str(receipt["events"]))
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())

    def test_call_sends_one_deliberate_chat_message_concurrently_no_echo(self):
        self.start()
        tool=call("send_studio_message",body="¡Listo! Here are the two steps.")
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(lambda _:self.commands(tools=[tool]),range(2)))
        self.assertEqual(replies[0]["message_id"],replies[1]["message_id"])
        for reply in replies:
            self.assertEqual([e["type"] for e in reply["events"]],["response.item.create","response.create"])
            self.assertEqual(json.loads(reply["events"][0]["item"]["output"]),
                             {"sent":True,"message_id":reply["message_id"]})
        self.assertFalse(self.output(call("send_studio_message",body="Changed text."))["sent"])
        self.assertFalse(self.output(call("send_studio_message",body=" "))["sent"])
        with self.assertRaises(ValueError):
            self.commands(tools=[call("send_studio_message",body="Copy",to=self.f.members["engineering"])])
        self.end()
        cold=self.f.cold()
        items=json.loads(cold.owner_action("messages",{},self.actor).body)["items"]
        self.assertEqual([(m["member_id"],m["body"]) for m in items],[(self.actor,"¡Listo! Here are the two steps.")])
        self.assertFalse(json.loads(cold.owner_action("messages",{},self.f.members["engineering"]).body)["items"])
        with store.database(cold.swarm.db_path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        self.ticket=secrets.token_urlsafe(24)
        self.assertNotIn("¡Listo!",str(self.start()))

    def test_speaking_fades_and_delayed_transcript_never_enters_studio(self):
        self.enterContext(patch("time.time",side_effect=lambda:self.f.now))
        self.start()
        self.commands(speaking=True)
        self.dm("Use the red diagram instead.")
        def label():
            with store.database(self.path) as db:
                return cloud_presence.read(db,self.f.now)[self.actor][0]["label"]
        self.assertEqual(label(),"Speaking")
        self.f.now+=12
        receipt=self.commands(seconds=10,lines=[line("Use the blue diagram.",150)])
        self.assertEqual(receipt["saved"],0)
        self.assertEqual(label(),"On a call")
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%blue diagram%'").fetchone())

    def test_new_dm_only_once_with_same_ack_and_no_raw_speech(self):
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
        ack=self.commands(through=batch["through"],lines=[line("Private speech correction.")])
        self.assertEqual(ack["events"],[])
        self.assertEqual(ack["saved"],0)
        self.end()
        with store.database(self.f.cold().swarm.db_path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())

    def test_mid_call_unicode_message_is_complete_and_remains_unread_for_worker(self):
        body="Café con música. "*22+"🪴 La lámpara se llama Violeta. "+("Luz cálida. "*36).strip()
        self.start()
        key=self.dm(body)
        mail=self.commands()
        chunks=[event["content"] for event in mail["events"]]
        self.assertGreater(len(chunks),1)
        self.assertTrue(all(len(text.encode())<512 for text in chunks))
        self.assertEqual("".join(text.split("wrote ",1)[1] for text in chunks),body)
        self.assertEqual(mail,self.commands())
        self.assertEqual(self.commands(through=mail["through"])["events"],[])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(key,)).fetchone()[0],1)
        self.end()
        self.ticket=secrets.token_urlsafe(24)
        self.assertNotIn(body,str(self.start()))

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

    def test_oversized_tool_inputs_do_not_create_studio_memory(self):
        self.start()
        result=self.commands(lines=[line("A normal question")],tools=[
            call(query="a"*301),call("remember_next",thought="语"*651,feeling="neutral")])
        self.assertEqual(result["saved"],0)
        for event in result["events"][:2]:
            self.assertIn("error",json.loads(event["item"]["output"]))
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())

    def test_quiet_private_call_stays_on_the_original_session_past_thirty_minutes(self):
        self.start()
        start,expires=self.f.rows(self.f.owner,"SELECT start,expires FROM org_calls")[0]
        self.assertGreater(expires,start+3601)
        for offset in (1799,1800,1801,3601):
            with patch.object(cloud_voice.time,"time",return_value=start+offset):
                self.assertEqual(self.commands(seconds=offset),{"events":[],"saved":0})
        self.assertEqual(len(self.sent),1)
        self.end()
        self.assertEqual(self.f.rows(self.f.owner,"SELECT status,live_seconds FROM org_calls"),
                         [("ended",3601)])
        with self.assertRaises(store.Conflict):
            self.commands(seconds=3602)

    def test_final_capture_at_expiry_settles_usage_without_new_speech(self):
        self.start()
        self.dm("Keep this for our next meeting.")
        start,expires=self.f.rows(self.f.owner,"SELECT start,expires FROM org_calls")[0]
        cutoff=(expires-start)*1000
        with patch.object(cloud_voice.time,"time",return_value=expires):
            last=line("A final observation",cutoff-600)
            over=line("Outside the call",cutoff-499)
            self.assertEqual(self.commands(seconds=1800,lines=[last,over]),{"events":[],"saved":0})
            self.assertEqual(self.commands(seconds=1800,lines=[over]),{"events":[],"saved":0})
            with self.assertRaises(store.Conflict):
                self.commands(tools=[call(query="last response")])
        with patch.object(cloud_voice.time,"time",return_value=expires+9):
            with self.assertRaises(store.Conflict):
                self.commands(seconds=1800)
        self.end()
        self.assertEqual(self.f.rows(self.f.owner,"SELECT live_seconds FROM org_calls"),[(1800,)])
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_spoken"),[(0,)])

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
