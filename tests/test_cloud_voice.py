"""Current worker-relayed private calls against real disposable PG; provider synthetic."""
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_operator_live, cloud_presence, cloud_voice, cloud_ice, org_store as store
from tests.independent_voice_pg_fixture import paired
from tests.voice_relay_fixture import audio_sdp, RELAY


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
        self.preparations={}
        self.auth=dict(session_end=int(time.time())+7200,session_scope="b"*64)
        self.enterContext(patch.dict("os.environ",STUDIO_TURN=json.dumps(RELAY)))
        self.operator=self.enterContext(patch.object(cloud_operator_live,"private",side_effect=self.provider))

    def provider(self,binding,profile,sdp,*,worker_turn):
        self.assertIsInstance(binding,cloud_operator_live.Binding)
        self.assertEqual(binding,cloud_voice.preflight(self.f.owner,binding.ticket))
        self.assertEqual(binding.actor,self.actor)
        self.assertEqual(binding.route,cloud_operator_live.WORKER)
        self.assertEqual(sdp,audio_sdp())
        self.assertEqual(profile["delegation"]["responses"]["model"],"")
        self.assertNotIn("private phrase",str(profile))
        prepared=self.preparations[binding.ticket]
        self.assertEqual(worker_turn["ticket"],binding.ticket)
        self.assertEqual(worker_turn["relay"],prepared["relay"])
        self.assertNotEqual(worker_turn["ice"]["credential"],prepared["ice"]["credential"])
        self.sent.append(profile)
        if self.failure:
            raise TimeoutError("Synthetic lost response")
        return Item(session=Item(id="local_voice"),transport=Item(type="webrtc",sdp=audio_sdp(answer=True)))

    def data(self):
        if self.ticket not in self.preparations:
            self.preparations[self.ticket]=cloud_ice.prepare(self.f.owner,dict(action="prepare",member=self.actor,ticket=self.ticket),**self.auth)
        prep=self.preparations[self.ticket]
        self.assertEqual(prep["voice_transport"],"worker_relay")
        return dict(action="start",member=self.actor,ticket=self.ticket,sdp=audio_sdp(),relay=prep["proof"],confirm=True)

    def start(self):
        response=cloud_voice.start(self.f.owner,self.data(),**self.auth)
        self.assertTrue(response["private_transcript"])
        self.assertEqual(response["voice_transport"],"worker_relay")
        self.assertEqual(response["sdp"],audio_sdp(answer=True))
        return self.sent[-1]

    def dm(self,text):
        return self.f.action("message",member_id=self.actor,body=text,request_id=secrets.token_urlsafe(22),
                             version=self.f.owner.settings()["version"])["event_id"]

    def commands(self,**data):
        # Test the browser-exposed route, never internal Meet processing.
        return cloud_voice.route(self.f.owner,dict(action="update",ticket=self.ticket,payload=json.dumps(data)))

    def end(self):
        cloud_voice.end(self.f.owner,self.ticket)

    def tool(self,task,*,actor="coordinator"):
        return self.f.agents[actor].exchange("voice",dict(ticket=self.ticket,tool=task))

    def receipt(self):
        return self.f.agents["coordinator"].exchange("voice",dict(ticket=self.ticket))

    def test_end_before_registration_retires_only_that_preparation(self):
        delayed=self.data()
        end=dict(action="end",ticket=self.ticket,confirmed=False)
        for _ in range(2):
            self.assertEqual(cloud_voice.route(self.f.owner,end,**self.auth),{"ended":True})
        with self.assertRaises((store.Conflict,ValueError)):
            cloud_voice.route(self.f.owner,delayed,**self.auth)
        self.operator.assert_not_called()
        with self.assertRaises(store.Conflict):
            cloud_ice.prepare(self.f.owner,dict(action="prepare",member=self.actor,ticket=self.ticket),**self.auth)
        self.ticket=secrets.token_urlsafe(24)
        self.start()
        self.assertEqual(cloud_voice.route(self.f.owner,end,**self.auth),{"ended":True})
        self.assertEqual(len(self.sent),1)
        self.assertIn("call_ref",cloud_voice.route(self.f.owner,dict(action="end",ticket=self.ticket),**self.auth))

    def test_failed_provider_ack_cannot_reissue_session_or_drop_in_another_voice(self):
        self.failure=True
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises((store.Conflict,ValueError)):
            self.start()
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.receipt()["state"],"unknown")

    def test_parallel_browser_tabs_one_current_call_and_no_private_followup(self):
        data=self.data()  # exact one-use preparation shared by the tabs
        def attempt(_):
            try:
                return bool(cloud_voice.start(self.f.owner,data,**self.auth))
            except (store.Conflict,ValueError):
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(attempt,range(4))),1)
        self.assertEqual(len(self.sent),1)
        tool=call("remember_next",thought="Try the tutorial with Marki.",feeling="curious")
        with self.assertRaises(ValueError):
            self.commands(tools=[tool])
        receipt=self.tool(tool)
        self.assertEqual(receipt,self.tool(tool))
        self.assertIn("own worker",str(receipt["result"]))
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())

    def test_call_sends_one_deliberate_signed_chat_message_concurrently_no_echo(self):
        self.start()
        tool=call("send_studio_message",body="¡Listo! Here are the two steps.")
        captured=[]
        def transport(packet):
            captured.append(packet)
            return self.f.transport(packet)
        reply=agent_arrival.call(self.f.agents["coordinator"],"voice",dict(ticket=self.ticket,tool=tool),transport)
        expected=reply["result"]["result"]
        self.assertTrue(expected["sent"])
        # A used transport nonce is never reusable. Fresh signed retries of
        # the exact call operation still recover its one committed message.
        with self.assertRaises(ValueError):
            self.f.transport(captured[0])
        def retry(_):
            try:
                return self.tool(tool)["result"]
            except (agent_arrival.Superseded,agent_arrival.StaleSequence):
                return None  # A newer local or workspace signed check has priority.
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(retry,range(2)))
        self.assertIn(expected,replies)
        self.assertTrue(all(result is None or result==expected for result in replies))
        # Force delivery out of allocation order as well. The earlier signed
        # packet must be rejected before either tool dispatch or another
        # message; a fresh original operation still recovers its receipt.
        ready,release=Event(),Event()
        def delayed(packet):
            ready.set()
            self.assertTrue(release.wait(10))
            return self.f.transport(packet)
        with ThreadPoolExecutor(max_workers=1) as pool:
            older=pool.submit(agent_arrival.call,self.f.agents["coordinator"],"voice",
                             dict(ticket=self.ticket,tool=tool),delayed)
            try:
                self.assertTrue(ready.wait(10))
                self.assertEqual(self.tool(tool)["result"],expected)
            finally:
                release.set()
            with self.assertRaises(agent_arrival.StaleSequence):
                older.result(timeout=10)
        self.assertEqual(self.tool(tool)["result"],expected)
        self.assertFalse(self.tool(call("send_studio_message",body="Changed text."))["result"]["sent"])
        self.assertFalse(self.tool(call("send_studio_message",body=" "))["result"]["sent"])
        with self.assertRaises(ValueError):
            self.tool(tool,actor="engineering")
        self.assertNotIn("¡Listo!",str(self.commands()))
        self.end()
        cold=self.f.cold()
        items=json.loads(cold.owner_action("messages",{},self.actor).body)["items"]
        self.assertEqual([(m["member_id"],m["body"]) for m in items],[(self.actor,"¡Listo! Here are the two steps.")])
        self.assertFalse(json.loads(cold.owner_action("messages",{},self.f.members["engineering"]).body)["items"])
        with store.database(cold.swarm.db_path) as db:
            self.assertFalse(db.table_exists("org_turns"))
        self.ticket=secrets.token_urlsafe(24)
        self.assertNotIn("¡Listo!",str(self.start()))

    def test_speaking_fades_and_browser_transcript_never_enters_studio(self):
        self.enterContext(patch("time.time",side_effect=lambda:self.f.now))
        self.start()
        self.commands(speaking=True)
        self.dm("Use the red diagram instead.")
        def label():
            with store.database(self.path) as db:
                return cloud_presence.read(db,self.f.now)[self.actor][0]["label"]
        self.assertEqual(label(),"Speaking")
        self.f.now+=12
        with self.assertRaises(ValueError):
            self.commands(seconds=10,lines=[line("Use the blue diagram.",150)])
        self.assertEqual(self.commands(speaking=False)["events"],[])
        self.assertEqual(label(),"On a call")
        with store.database(self.path) as db:
            self.assertFalse(db.table_exists("org_spoken"))
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%blue diagram%'").fetchone())

    def test_current_call_marker_skips_retired_history(self):
        from tests.test_independent_voice import marker_history
        self.enterContext(patch("time.time",side_effect=lambda:self.f.now))
        self.start()
        self.commands(speaking=True)
        marker_history(self,self.path,self.f.now,lambda value:self.commands(speaking=value),self.end)

    def test_new_dm_only_in_signed_sdk_replay_no_browser_forwarding(self):
        old=self.dm("Use the original title.")
        a=self.f.agents["coordinator"]
        prior=a.events()
        self.assertIn(old,[e["id"] for e in prior["events"]])
        a.acknowledge_events(prior["cursor"])
        self.start()
        key=self.dm("Actually use the new workshop name, Lámpara.")
        self.assertEqual(self.commands()["events"],[])
        page=a.events()
        self.assertEqual([(e["id"],e["text"]) for e in page["events"]],[(key,"Actually use the new workshop name, Lámpara.")])
        self.assertEqual(a.events(after=old)["events"],page["events"])
        a.acknowledge_events(page["cursor"])
        self.assertEqual(a.events()["events"],[])
        self.assertEqual(self.commands()["events"],[])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(key,)).fetchone()[0],1)
            self.assertFalse(db.table_exists("org_spoken"))

    def test_mid_call_unicode_message_is_complete_and_remains_unread_for_worker(self):
        body="Café con música. "*22+"🪴 La lámpara se llama Violeta. "+("Luz cálida. "*36).strip()
        self.start()
        key=self.dm(body)
        self.assertEqual(self.commands()["events"],[])
        page=self.f.agents["coordinator"].events(after=key-1)
        self.assertEqual([(e["id"],e["text"]) for e in page["events"]],[(key,body)])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(key,)).fetchone()[0],1)
        self.end()
        self.ticket=secrets.token_urlsafe(24)
        self.assertNotIn(body,str(self.start()))

    def test_lost_sdk_page_replays_ordered_mail_without_skipping_a_burst(self):
        self.start()
        ids=[self.dm(f"Workshop change {i}") for i in range(9)]
        a=self.f.agents["coordinator"]
        first=a.events(after=ids[0]-1,limit=4)
        self.assertEqual(a.events(after=ids[0]-1,limit=4)["events"],first["events"])
        second=a.events(cursor=first["cursor"],limit=4)
        self.assertEqual(a.events(cursor=first["cursor"],limit=4)["events"],second["events"])
        third=a.events(cursor=second["cursor"],limit=4)
        self.assertFalse(third["more"])
        self.assertEqual([e["id"] for e in first["events"]+second["events"]+third["events"]],ids)
        self.assertEqual(self.commands()["events"],[])

    def test_oversized_signed_tool_inputs_do_not_create_studio_memory(self):
        self.start()
        with self.assertRaises(ValueError):
            self.commands(lines=[line("A normal question")],tools=[call(query="a"*301)])
        for task in (call(query="a"*301),call("remember_next",thought="语"*651,feeling="neutral")):
            self.assertIn("error",self.tool(task)["result"])
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())
            self.assertFalse(db.table_exists("org_spoken"))

    def test_quiet_private_call_stays_on_original_session_past_thirty_minutes(self):
        self.start()
        start,expires=self.f.rows(self.f.owner,"SELECT start,expires FROM org_calls")[0]
        self.assertGreater(expires,start+3601)
        for offset in (1799,1800,1801,3601):
            with patch.object(cloud_voice.time,"time",return_value=start+offset):
                self.assertEqual(self.commands(speaking=False),{"events":[],"saved":0})
        self.assertEqual(len(self.sent),1)
        self.end()
        self.assertEqual(self.f.rows(self.f.owner,"SELECT status,live_seconds FROM org_calls"),[("ended",None)])
        self.assertEqual(self.receipt(),{"state":"ended","seconds":None,"final":False})
        with self.assertRaises(store.Conflict):
            self.commands(speaking=False)

    def test_expired_call_cannot_rearm_tool_or_accept_browser_receipt(self):
        self.start()
        self.dm("Keep this for our next meeting.")
        start,expires=self.f.rows(self.f.owner,"SELECT start,expires FROM org_calls")[0]
        with patch.object(cloud_voice.time,"time",return_value=expires):
            with self.assertRaises(ValueError):
                self.commands(seconds=1800,lines=[line("A final observation")])
            with self.assertRaises(ValueError):
                self.tool(call(query="last response"))
            with self.assertRaises(store.Conflict):
                self.commands(speaking=False)
        self.end()
        self.assertEqual(self.receipt(),{"state":"ended","seconds":None,"final":False})
        self.assertEqual(self.f.rows(self.f.owner,"SELECT to_regclass('org_spoken')"),[(None,)])

    def test_browser_cannot_forge_usage_or_model_receipts(self):
        self.start()
        for data in (dict(seconds=11),dict(responses=[dict(id="resp-a",inputs=45,outputs=17,cached=32)]),
                     dict(through=10),dict(tools=[call(query="example")])):
            with self.assertRaises(ValueError):
                self.commands(**data)
        self.end()
        self.assertEqual(self.receipt(),{"state":"ended","seconds":None,"final":False})
        self.assertEqual(self.f.rows(self.f.owner,"SELECT live_seconds FROM org_calls"),[(None,)])
        metrics=self.f.cold().settings()["usage"]
        self.assertEqual([metrics[k] for k in ("inputs","outputs","cached","voice_seconds")],[None,None,None,None])
