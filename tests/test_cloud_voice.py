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
        self.f.action("message",member_id=self.actor,body=text,request_id=secrets.token_urlsafe(22),
                      version=self.f.owner.settings()["version"])

    def commands(self, **data):
        return self.f.action("voice",action="update",ticket=self.ticket,payload=json.dumps(data))

    def end(self):
        self.f.action("voice",action="end",ticket=self.ticket)

    def test_every_member_carries_their_own_habits_and_lessons_across_channels(self):
        from studio import org_personality, cloud_memory
        with store.database(self.path,write=True) as db:
            actors=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active ORDER BY id")]
            self.assertTrue({"coordinator","marketing","protocol","spanish-glossary"}<=set(actors))
            self.assertGreaterEqual(len(actors),42)
            for i,actor in enumerate(actors):
                who=store.member(db,actor)
                turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES(?,1,?,?,?,'completed')""",(actor,self.now,self.now+30,"test")).lastrowid
                org_personality.apply(db,who,turn,self.now,dict(action="add",kind="habit",id=0,
                    perspective="",text=f"Use example {i} first.",why="One private discussion."))
                store.remember(db,self.now,actor,"personal",who,"lesson","Lantern",
                               f"Lantern diagram number {i}.","Conversation")
        cold=self.f.cold()
        with store.database(cold.swarm.db_path) as db:
            for i,actor in enumerate(actors):
                with self.subTest(member=actor):
                    who=store.member(db,actor)
                    habit=f"Use example {i} first."
                    self.assertIn(habit,cloud_memory.identity(db,who,self.now+60)["traits"])
                    for shared in (False,True):
                        profile=cloud_voice.setup(db,who,self.now+60,self.f.config.model,shared=shared)
                        self.assertIn(habit,profile["instructions"])
                        self.assertNotIn("One private discussion",profile["instructions"])
                        self.assertNotIn(f"Use example {i-1} first.",profile["instructions"])
                        self.assertEqual(profile["audio"]["output"]["voice"],cloud_voice.voice(actor))
                        self.assertIn("search_studio",str(profile["delegation"]))
                        self.assertEqual("Greet people when natural" in profile["instructions"],shared)
                        self.assertEqual("Daybreak Blue" in profile["instructions"],not shared)
                        recall=cloud_voice._memory(db,who,"Lantern",self.now+60,None,shared)
                        self.assertEqual([r["body"] for r in recall["matches"]],
                                         [f"Lantern diagram number {i}."])

    def test_meet_reads_latest_habits_on_admission(self):
        from studio import org_personality
        def revise(db,change,previous=0):
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES('protocol',1,?,?,?,'completed')""",(self.now,self.now+30,"test")).lastrowid
            org_personality.apply(db,store.member(db,"protocol"),turn,self.now,dict(
                action="change" if previous else "add",kind="habit",id=previous,perspective="",
                text=change,why="Changed my mind."))
            return turn
        with store.database(self.path,write=True) as db:
            earlier=revise(db,"Start with a summary.")
        config,_=cloud_voice.reserve(self.f.owner,"protocol",self.ticket,room="lobby")
        self.assertIsNone(config)
        with store.database(self.path,write=True) as db:
            revise(db,"Start with a question.",earlier)
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES('protocol','email','agentmail','id','guest@example.invalid','agentmail',?)""",(self.now,))
        ready=cloud_voice.preflight(self.f.cold(),self.ticket,address="guest@example.invalid",admitted=True)
        self.assertIn("Start with a question.",ready["instructions"])
        self.assertNotIn("Start with a summary.",ready["instructions"])
        self.end()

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

    def test_one_persisted_index_across_worker_direct_call_and_meet(self):
        import os
        from studio import org_semantic
        from tests.test_org_semantic import Vectors
        real=bool(os.getenv('STUDIO_MEMORY_MODEL_DIR'))
        def index():
            result=org_semantic.hosted_index() if real else org_semantic.Index(Vectors())
            self.assertIsNotNone(result)
            return result
        first=index()
        with store.database(self.path,write=True) as db:
            a=store.member(db,self.actor)
            b=store.member(db,'engineering')
            topic='Salida' if real else 'stronghit'
            old=store.remember(db,self.now-86000,'owner','shared',a,'note',topic,
                               'El taxi sale al aeropuerto a las seis.','Team')
            mine=store.remember(db,self.now-74000,'owner','personal',a,'note',topic,
                                'Necesito un taxi para ir al aeropuerto.','Private')
            store.remember(db,self.now-72000,'owner','personal',b,'note',topic,
                           'Otro taxi para el aeropuerto.','Private')
            for n in range(12):
                store.remember(db,self.now-100+n,'owner','personal',a,'note','Cooking',
                               f'Preparar {n} pasteles de naranja.','Kitchen')
        self.assertGreater(first.update(self.path,limit=100),0)
        with store.database(self.path,write=True) as db:
            org_knowledge.supersede(db,old,title=topic,body='El taxi sale al aeropuerto a las ocho.',
                                          source='Team',now=self.now-1)
        self.assertGreater(first.update(self.path,limit=100),0)
        query='How can I get a ride to the airport?'
        direct=index()
        self.enterContext(patch.object(cloud_voice,'_voice_index',return_value=direct))
        self.start()
        response=str(self.commands(tools=[call(query=query)]))
        self.assertIn('ocho',response)
        self.assertIn('Necesito',response)
        for stale in ['seis','Otro taxi','pasteles']:
            self.assertNotIn(stale,response)
        with store.database(self.f.cold().swarm.db_path) as db:
            who=store.member(db,self.actor)
            group=str(cloud_voice._memory(db,who,query,self.now,first,True))
        self.assertIn('ocho',group)
        for stale in ['seis','Necesito','Otro taxi']:
            self.assertNotIn(stale,group)
        with store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,mine,now=self.now+1)
        self.assertNotIn('Necesito',str(self.commands(tools=[call(query=query)])))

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

    def test_speaking_fades_and_delayed_transcript_does_not_jump_a_new_dm(self):
        from studio import cloud_presence
        self.enterContext(patch.object(cloud_voice.time,"time",side_effect=lambda:self.f.now))
        self.start()
        self.commands(speaking=True)
        self.dm("Use the red diagram instead.")
        def label():
            with store.database(self.path) as db:
                return cloud_presence.read(db,self.f.now)[self.actor][0]["label"]
        self.assertEqual(label(),"Speaking")
        self.f.now+=12
        self.commands(seconds=10,lines=[line("Use the blue diagram.",150)])
        self.assertEqual(label(),"On a call")
        with store.database(self.path) as db:
            recalled=org_spoken.history(db,self.actor,self.f.now)
        self.assertEqual([x["text"] for x in recalled],["Use the blue diagram.","Use the red diagram instead."])

    def test_simultaneous_dm_ack_and_later_speech_preserve_both_orders(self):
        from studio import org_episodes
        self.enterContext(patch.object(cloud_voice.time,"time",side_effect=lambda:self.f.now))
        self.start()
        self.f.now+=2
        self.dm("Use the blue diagram.")
        batch=self.commands()
        self.f.now+=2
        payload=dict(through=batch["through"],lines=[line("Use the red diagram instead.",2700)])
        self.assertEqual(self.commands(**payload)["saved"],1)
        self.assertEqual(self.commands(**payload)["saved"],0)
        with store.database(self.f.cold().swarm.db_path) as db:
            recalled=org_spoken.history(db,self.actor,self.f.now)
            matches=org_episodes.statements(db,"diagram",self.f.now,member=self.actor,direct=True)
        self.assertEqual([x["text"] for x in recalled],["Use the blue diagram.","Use the red diagram instead."])
        self.assertEqual(matches[0]["text"],"Use the red diagram instead.")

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
                         ["search_studio","remember_next","studio_work","studio_status"])
        for name,args in (("search_studio",'{"query":"a","query":"b"}'),
                          ("search_studio",'{"query":"private","member":"engineering"}'),
                          ("remember_next",'{"thought":"draft","feeling":"unrecognized"}')):
            with self.assertRaises(ValueError):
                self.commands(tools=[{"name":name,"arguments":args,"call_id":"invalid_1"}])
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_voice_tools"),[(0,)])

    def tool_output(self,tool):
        reply=self.commands(tools=[tool])
        return json.loads(next(e["item"]["output"] for e in reply["events"]
                               if e.get("item",{}).get("call_id")==tool["call_id"]))

    def test_private_explicit_quote_survives_live_delivery_and_redial(self):
        quote="Project #41 uses https://guide.example/diagram"
        self.dm(quote)
        target=self.f.rows(self.f.owner,"SELECT max(event_id) FROM org_chat_log")[0][0]
        for n in range(11):
            self.dm("Separate topic "+str(n))
        self.start()
        self.f.action("message",member_id=self.actor,body="Update it to https://guide.example/new",
                      request_id="explicit",reply_to=target,version=self.f.owner.settings()["version"])
        self.assertIn(quote,str(self.commands()))
        self.end()
        self.ticket=secrets.token_urlsafe(24)
        self.assertIn(quote,str(self.start()["input"]))

    def test_private_work_uses_one_normal_turn_after_start_and_links_to_its_report(self):
        self.start()
        work=call("studio_work",request="Compare both scales in the diagram and report the difference.")
        read=call("studio_status",refresh_servers=False)
        first=self.tool_output(work)
        self.assertEqual(first,self.tool_output(work))
        self.assertIn("stopped",first["status"])
        self.assertFalse(self.f.tick(self.f.worker))
        queued=self.tool_output(read)
        self.assertTrue(queued["worker_online"])
        self.assertFalse(queued["enabled"])
        self.assertEqual(queued["requests"][0]["state"],"queued")
        self.assertNotIn("report",queued["requests"][0])
        self.f.start(36)
        self.assertTrue(self.f.tick(self.f.cold(),after=5))
        self.assertEqual(self.packet["voice_request"]["note"],first["note"])
        self.assertEqual(self.packet["you"]["id"],self.actor)
        self.assertEqual(first,self.tool_output(work))
        report=self.tool_output(read)["requests"][0]
        self.assertEqual((report["state"],report["report"]),("reviewed","Review the second scale."))
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT count(*) FROM org_chat_log"),[(0,)])
        self.end()
        self.actor="engineering"
        self.ticket=secrets.token_urlsafe(24)
        self.start()
        self.assertEqual(self.tool_output(read)["requests"],[])

    def test_held_hire_closes_only_its_own_voice_request_across_workers(self):
        self.actor="engineering-team"
        self.start()
        job=call("studio_work",request="Hire an RPC engineer for the global team.")
        first=self.tool_output(job)
        self.f.start(180)
        original=dispatch.response
        attempts=[]
        def hire(result):
            if request:=self.packet.get("voice_request"):
                attempts.append(request["note"])
                result["management"].update(action="hire",rank="staff",role="RPC engineer",
                                            region="Global",reason="Add another client tester.")
            return original(result)
        with patch.object(dispatch,"response",side_effect=hire):
            for at in (5,10,311,612):
                self.f.tick(self.f.cold(),after=at)
        self.assertEqual(attempts,[first["note"]])
        status=self.tool_output(call("studio_status",refresh_servers=False))
        report,=status["requests"]
        self.assertEqual((report["state"],report["title"]),("reviewed","Staffing request held"))
        self.assertIn("team is unchanged",report["report"])
        self.assertEqual(self.f.rows(self.f.owner,
            "SELECT count(*) FROM org_members WHERE active AND role='RPC engineer'"),[(1,)])
        self.assertEqual(self.f.rows(self.f.owner,
            "SELECT sum(charged) FROM org_turns WHERE result='Staffing request held'"),[(1,)])

    def test_resume_voice_only_wakes_member_after_cooldown_without_extra_authorization(self):
        self.actor="changes"
        self.start()
        self.f.start(36)
        self.assertTrue(self.f.tick(self.f.worker))
        self.tool_output(call("studio_work",request="Check the diagram."))
        def lost():
            raise TimeoutError()
        self.f.during=lost
        self.assertTrue(self.f.tick(self.f.worker,after=5))
        self.f.during=None
        self.assertTrue(self.tool_output(call("studio_status",refresh_servers=False))["held"])
        cold=self.f.cold()
        key,=cold.settings()["held_turns"]
        self.f.action("control",action="resume_turn",turn_id=key["turn_id"],confirm_spend=True,
                      version=cold.settings()["version"],request_id="resume-private")
        self.assertFalse(self.f.tick(cold,after=15))
        # SharedDispatch returns a manager's answer. This recipient is staff.
        original=dispatch.response
        def staff(result):
            result.pop("team_lesson")
            result.pop("management")
            return original(result)
        with patch.object(dispatch,"response",side_effect=staff):
            self.assertTrue(self.f.tick(cold,after=130))
        self.assertEqual(self.packet["you"]["id"],self.actor)
        report,=self.tool_output(call("studio_status",refresh_servers=False))["requests"]
        self.assertEqual(report["state"],"reviewed")
        self.assertEqual(sum(actor==self.actor for actor,*_ in self.f.calls),2)

    def test_private_work_is_per_member_and_arrival_during_a_turn_waits_for_the_next(self):
        self.actor="engineering"
        self.start()
        self.f.start(36)
        self.assertTrue(self.f.tick(self.f.worker,after=5))
        first=self.tool_output(call("studio_work",request="Check the test plan."))
        second=dict(call("studio_work",request="Ask the team for a second check."),call_id="next_job")
        self.f.during=lambda: self.tool_output(second)
        self.assertTrue(self.f.tick(self.f.worker,after=10))
        self.assertEqual(self.packet["you"]["id"],"engineering")
        self.assertEqual(self.packet["voice_request"]["note"],first["note"])
        self.f.during=None
        status=call("studio_status",refresh_servers=False)
        self.assertEqual([r["state"] for r in self.tool_output(status)["requests"]],["queued","reviewed"])
        self.assertTrue(self.f.tick(self.f.cold(),after=15))
        self.assertEqual(self.packet["voice_request"]["request"],"Ask the team for a second check.")
        self.assertEqual([r["state"] for r in self.tool_output(status)["requests"]],["reviewed","reviewed"])
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(DISTINCT seen_turn) FROM org_voice_tools"),[(2,)])

    def test_private_voice_refresh_reads_paired_capacity_once_without_dispatch(self):
        from studio import cloud_resources,cloud_ssh,org_compute
        self.actor="engineering"
        self.start()
        # Synthetic inventory only. Never open a server connection or start a job.
        with cloud_resources._database(self.f.owner) as (pg,cipher):
            for slot in cloud_resources.SERVERS:
                raw=store.compact(dict(private="fixture-only",label=slot.title(),host="local.invalid",
                                      username="fixture-user",unit="",jobs=True)).encode()
                nonce,sealed=cloud_resources._seal(cipher,slot,1,self.now,raw)
                pg.execute("UPDATE studio_resources SET revision=1,updated_at=%s,nonce=%s,sealed=%s WHERE slot=%s",
                           (self.now,nonce,sealed,slot))
        metrics=dict(cores=8,load100=10,ram_available_mib=16000,disk_free_mib=50000,disk_total_mib=90000)
        def check(info,*,timeout):
            self.assertEqual(timeout,8)
            if info["label"]=="Explorer":
                raise ValueError("Do not expose internal diagnostics")
            return metrics,"","sha256:"+"a"*64 if info["label"]=="Faucet" else ""
        with patch.object(cloud_ssh,"call",side_effect=check) as sample,patch.object(org_compute,"exchange") as dispatch:
            tool=call("studio_status",refresh_servers=True)
            status=self.tool_output(tool)
            self.assertEqual(status["refresh"],dict(checked=3,refreshed=2,remaining=0))
            servers={item["label"]:item for item in status["servers"]}
            self.assertTrue(servers["Faucet"]["available"])
            self.assertFalse(servers["Sequencer"]["available"])
            self.assertIn("python:3.12-slim",servers["Sequencer"]["cpu_reason"])
            for private in ("fixture-only","local.invalid","fixture-user","internal diagnostics","sha256:"):
                self.assertNotIn(private,str(status))
            self.assertNotIn("refresh",self.tool_output(tool))
            throttled=dict(tool,call_id="another")
            self.assertNotIn("refresh",self.tool_output(throttled))
            with patch.object(cloud_voice,"time") as clock:
                clock.time.return_value=self.now+20
                self.assertNotIn("refresh",self.tool_output(throttled))
            self.assertEqual(sample.call_count,3)
            dispatch.assert_not_called()
        self.assertFalse(self.f.owner.settings()["enabled"])

    def test_explicit_refresh_rotates_past_unreachable_hosts_without_faking_freshness(self):
        from studio import cloud_servers,org_fleet
        configs=[("server-%016x"%i,1,{}) for i in range(10)]
        with store.database(self.path,write=True) as db:
            for slot,rev,_ in configs:
                org_fleet.configure(db,slot,rev,slot,self.now-500)
        with patch.object(cloud_servers,"_configs",return_value=configs), \
                patch.object(cloud_servers,"_probe",return_value=None) as check:
            for service in (self.f.owner,self.f.cold()):
                result=cloud_servers.refresh(service)
                self.assertEqual(result,dict(checked=8,refreshed=0,remaining=2))
        self.assertEqual({c.args[1] for c in check.call_args_list},{s for s,_,_ in configs})
        self.assertTrue(all(c.kwargs==dict(monitor_only=True) for c in check.call_args_list))
        self.assertEqual(self.f.rows(self.f.owner,"SELECT max(seen) FROM org_servers"),[(0,)])

    def test_meet_has_no_private_work_or_server_refresh_and_no_model_selected_member(self):
        from studio import cloud_servers
        with store.database(self.path) as db:
            config=cloud_voice.setup(db,store.member(db,self.actor),self.now,self.f.config.model,shared=True)
        names={t.get("name") for t in config["delegation"]["responses"]["tools"]}
        self.assertFalse(names.intersection({"studio_work","studio_status"}))
        self.start()
        with patch.object(cloud_servers,"refresh") as refresh:
            for item in [call("studio_status",refresh_servers="true"),
                         call("studio_work",request="Compare drafts",member_id="marketing")]:
                with self.assertRaises(ValueError):
                    self.tool_output(item)
            refresh.assert_not_called()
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

    def test_mid_call_unicode_message_is_complete_searchable_and_still_unread_for_work(self):
        body="Café con música. "*22+"🪴 La lámpara se llama Violeta. "+("Luz cálida. "*36).strip()
        self.actor="auxpow"
        self.start()
        self.dm(body)
        mail=self.commands()
        chunks=[event["content"] for event in mail["events"]]
        self.assertGreater(len(chunks),1)
        self.assertTrue(all(len(text.encode())<512 for text in chunks))
        self.assertEqual("".join(text.split("wrote ",1)[1] for text in chunks),body)
        self.assertEqual(mail,self.commands())
        self.assertEqual(self.commands(through=mail["through"])["events"],[])
        self.assertIn("Violeta",str(self.commands(tools=[call(query="Violeta")])))
        self.assertEqual(self.f.rows(self.f.worker,"SELECT unread FROM org_events WHERE kind='message'"),[(1,)])
        self.end()
        self.ticket=secrets.token_urlsafe(24)
        self.assertIn(body,str(self.start()["input"]))
        self.end()

    def test_reader_private_search_and_next_text_turn_share_personal_follow_up(self):
        from studio import org_brain,org_semantic
        from tests.test_org_semantic import Vectors
        self.actor=self.f.rows(self.f.worker,
            "SELECT id FROM org_members WHERE sector='community' AND rank='staff' LIMIT 1")[0][0]
        self.start()
        self.dm("stronghit · Recoger el paquete en la oficina.")
        index=org_semantic.Index(Vectors())
        self.enterContext(patch.object(cloud_voice,"_voice_index",return_value=index))
        self.assertIn("paquete",str(self.commands(tools=[call(query="Where is the parcel?")])))
        follow="Ask the designer to compare the two pictures."
        self.commands(tools=[call("remember_next",thought=follow,feeling="curious")])
        self.end()
        with store.database(self.f.cold().swarm.db_path) as db:
            member=store.member(db,self.actor)
            ctx,_,_=org_brain.prepare(db,member,{},self.now+2)
            self.assertEqual([row["text"] for row in ctx["recent_dialogue"]],[follow])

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
            over=line("Outside the call",1799501)
            self.assertEqual(self.commands(seconds=1800,lines=[last,over]),{"events":[],"saved":1})
            self.assertEqual(self.commands(seconds=1800,lines=[over]),{"events":[],"saved":0})
            self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_spoken"),[(1,)])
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
