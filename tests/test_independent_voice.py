"""Opting into calls never opts an independent worker into sponsored work."""
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, agent_arrival_mail, cloud, cloud_live_chat, cloud_meet, cloud_operator_live
from studio import cloud_usage, cloud_voice as voice, org_store as store, org_voice_access
from studio.agent import Agent
from tests import meet_fixtures as attendance, test_peer_placement as placement
from tests.voice_relay_fixture import RELAY, audio_sdp, prepare


ACTOR = "coordinator"
PRIVATE = "private_call_in_a_shared_studio"


def tool(name, **args):
    return dict(name=name, call_id="request_"+name, arguments=json.dumps(args))


def line(text, offset=0):
    return {"id":"speech_"+str(offset), "role":"user", "text":text, "from":offset, "to":offset+400}


def names(session):
    return {item["name"] for item in session["delegation"]["responses"]["tools"] if "name" in item}


def measured_presence(db, now):
    """Measure actual native read I/O using the production query and bindings."""
    from studio import cloud_presence
    original=db.execute
    plans=[]
    def execute(query,params=None):
        rows=original(query,params)
        plan=original("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
        plans.append(plan.get("Shared Hit Blocks",0)+plan.get("Shared Read Blocks",0))
        return rows
    with patch.object(db,"execute",side_effect=execute):
        labels=cloud_presence.read(db,now)
    return labels,sum(plans)


def marker_history(case, path, now, speak, end):
    """Current signed call markers use exact actor/ref, not a retained roster."""
    from studio import cloud_presence

    def read(at=now):
        with store.database(path) as db:
            return measured_presence(db,at)

    initial,small=read()
    case.assertEqual(initial,{ACTOR:[{"label":"Speaking"}]})
    with store.database(path,write=True) as db:
        # Ordinary previous members can retain both their final speaking
        # marker and a completed hosted turn marker across retirement.
        db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<12000)
            INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,personality,interests,active,created_at,retired_at)
            SELECT 'former-marker-'||i,%s,'studio','staff','Former contributor '||i,'Old role','Global','','',0,1,2 FROM n""",(ACTOR,))
        db.execute("""INSERT INTO org_calls(ticket,actor,sector,channel,status,start,expires,last_ping,room,revision,deployment,finished,live_seconds)
            SELECT 'old-mark-call-'||m.id,m.id,m.sector,'Studio call','ended',%s-240,%s-120,%s-121,'',1,'fixture',%s-120,120
            FROM org_members m WHERE m.id LIKE %s""",(now,now,now,now,'former-marker-%'))
        db.execute("""INSERT INTO org_activity_now SELECT actor,'call',id,'Speaking',
            jsonb_build_object('threads','[]'::jsonb,'groups','[]'::jsonb,'at',last_ping)::text
            FROM org_calls WHERE ticket LIKE 'old-mark-call-%'""")
        db.execute("ANALYZE org_members")
        db.execute("ANALYZE org_calls")
        db.execute("ANALYZE org_activity_now")
    labels,large=read()
    case.assertEqual(labels,initial)
    case.assertLessEqual(large,small+100)
    case.assertEqual(read(now+5)[0],initial)
    case.assertEqual(read(now+6)[0],{ACTOR:[{"label":"On a call"}]})
    with store.database(path,write=True) as db:
        # A fresh timestamp on a different, earlier call is not evidence
        # that the current call is speaking.
        prior=db.execute("""INSERT INTO org_calls(ticket,actor,sector,channel,status,start,expires,last_ping,room,revision,deployment,finished,live_seconds)
            SELECT 'previous-current-call',actor,sector,channel,'ended',%s-240,%s-120,%s-121,room,revision,deployment,%s-120,120
            FROM org_calls WHERE actor=%s AND status='live' RETURNING id""",(now,now,now,now,ACTOR)).fetchone()[0]
        cloud_presence.speaking(db,{"actor":ACTOR,"id":prior},True,now)
    case.assertEqual(read()[0],{ACTOR:[{"label":"On a call"}]})
    speak(True)
    case.assertEqual(read()[0],initial)
    speak(False)
    case.assertEqual(read()[0],{ACTOR:[{"label":"On a call"}]})
    end()
    case.assertEqual(read()[0],{})
    with store.database(path) as db:
        case.assertEqual(db.execute("SELECT count(*) FROM org_activity_now").fetchone()[0],12001)


class IndependentVoice(TestCase):
    def setUp(self, *, paired=True):
        self.team = t = placement.Placement()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.enterContext(patch("time.time", side_effect=lambda:t.now))
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1",STUDIO_TURN=json.dumps(RELAY)))
        self.service = s = t.service
        s.config.model = "synthetic"
        s.swarm.model_provider = None
        s.swarm.org_deployment = s.config.deployment
        s.swarm.org_index = SimpleNamespace(query=lambda q:None)
        self.configured = True
        s.vault = SimpleNamespace(metadata=lambda:dict(configured=self.configured, revision=1),
                                  read=Mock(return_value="test-shared-route"))
        s.pool = t.path.pool
        if paired:
            self.enterContext(patch.dict(os.environ,STUDIO_LIVE_OPERATOR="synthetic"))
            self.enterContext(patch.object(cloud_operator_live,"route",return_value="independent-test-operator"))
            self.enterContext(patch.object(cloud_operator_live,"operator",return_value=agent_arrival.public_key(t.agent)))

    def consent(self, enabled=None, agent=None, **kwargs):
        return agent_arrival.voice(agent or self.team.agent, self.team.exchange, enabled=enabled, **kwargs)

    def messages(self, actor=ACTOR):
        return json.loads(cloud.Service.owner_action(self.service,"messages",{},actor).body)

    def send(self, body, **extra):
        with self.team.db() as db:
            version=store.settings(db)["version"]
        data=dict(member_id=ACTOR, body=body, request_id="voice-dm", version=version, **extra)
        result=cloud.Service.owner_action(self.service,"message",data,ACTOR)
        self.assertEqual(result.status_code,200)
        return json.loads(result.body)["event_id"]

    def account(self):
        visit=attendance.event(ACTOR,self.team.now)
        with self.team.db() as db:
            from tests.meet_fixtures import verified_invitation
            visit = verified_invitation(db,self.service,visit)
        return visit

    def private(self,ticket=PRIVATE):
        self.consent(True,worker=True,meet=True)
        data,auth,prep=prepare(self.service,ticket,ACTOR,screen=True)
        profiles=[]
        def local(binding,config,sdp,*,worker_turn):
            self.assertEqual(binding.route,cloud_operator_live.WORKER)
            self.assertEqual(worker_turn["ticket"],ticket)
            profiles.append(config)
            return SimpleNamespace(session=SimpleNamespace(id="live_private"),
                transport=SimpleNamespace(type="webrtc",sdp=audio_sdp(answer=True,screen=True)))
        with patch.object(cloud_operator_live,"private",side_effect=local):
            answer=voice.start(self.service,data,**auth)
        self.assertEqual(answer["voice_transport"],"worker_relay")
        self.private_ref=answer["call_ref"]
        self.private_expiry=answer["expires"]
        self.assertRegex(self.private_ref,r"^display:[0-9a-f]{32}$")
        self.assertNotIn(ticket,json.dumps(answer))
        self.assertNotIn("live_private",json.dumps(answer))
        return profiles[0]

    def browser(self,ticket=PRIVATE,**payload):
        return voice.route(self.service,dict(action="update",ticket=ticket,payload=json.dumps(payload)))

    def worker_tool(self,task,ticket=PRIVATE):
        return agent_arrival.call(self.team.agent,"voice",dict(ticket=ticket,tool=task),self.team.exchange)["result"]["result"]

    def admitted(self):
        self.consent(True)
        visit=self.account()
        from tests.meet_fixtures import choose_join
        choose_join(self.service, visit)
        voice.reserve(self.service,ACTOR,visit.ticket,room=visit.room,expiry=visit.end,invitation=visit)
        cloud_meet._name(self.service,visit)
        cloud_meet._bot(self.service,visit.ticket,"bot_synthetic")
        session=voice.preflight(self.service,visit.ticket,address=visit.address,admitted=True)
        voice.mark_live(self.service,visit.ticket,"live_meet")
        return visit,session

    def test_independent_calls_need_own_consent_and_current_paired_route(self):
        self.assertEqual(self.consent(),dict(enabled=False,available=True,state="off",revision=0))
        self.assertFalse(self.messages()["voice"])
        with self.assertRaises(ValueError):
            voice.reserve(self.service,ACTOR,PRIVATE)
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="true"):
            self.assertEqual(self.consent(True)["state"],"unavailable")
        self.assertEqual(self.consent(True,worker=True,meet=True)["revision"],1)
        self.assertTrue(self.messages()["voice"])
        self.assertNotIn("preferences",self.messages())
        with patch.dict(os.environ,STUDIO_SHARED_VOICE=""):
            self.assertFalse(self.messages()["voice"])
            with self.assertRaises(ValueError):
                voice.reserve(self.service,ACTOR,PRIVATE)
        self.configured=False
        self.assertTrue(self.messages()["voice"])
        voice.reserve(self.service,ACTOR,PRIVATE)
        binding=voice.credential(self.service,PRIVATE)
        self.assertIsInstance(binding,cloud_operator_live.Binding)
        self.assertEqual((binding.actor,binding.route),(ACTOR,cloud_operator_live.WORKER))
        self.service.vault.read.assert_not_called()

    def test_private_call_display_reference_is_exact_and_owner_only(self):
        from studio import cloud_view, org_improve
        def snapshot(owner):
            return cloud_view.snapshot(self.service.swarm,self.team.now,owner=owner)["members"][0]

        viewer=SimpleNamespace(identity=SimpleNamespace(validate=lambda _:SimpleNamespace(role="viewer")))
        refs=[]
        previous=None
        for ticket in (PRIVATE,PRIVATE+"_next"):
            self.private(ticket)
            refs.append(self.private_ref)
            self.assertEqual(snapshot(True)["live"],[{"label":"On a call","call_ref":self.private_ref}])
            self.browser(ticket,speaking=True)
            self.assertEqual(snapshot(True)["live"],[{"label":"Speaking","call_ref":self.private_ref}])
            self.assertNotIn("live",snapshot(False))
            self.assertNotIn(self.private_ref,json.dumps(self.messages()))
            # When the admission reply is lost, only the owner can recover
            # its display reference from the finalization of that same call.
            end=dict(action="end",ticket=ticket,confirmed=False)
            self.assertEqual(cloud.Service._authorized(viewer,"voice",end,"viewer","").status_code,403)
            expected=dict(ended=True,call_ref=self.private_ref,expires=self.private_expiry)
            # A replay of the previous exact ticket cannot retire this new call.
            if previous:
                old_end,old_receipt=previous
                old=cloud.Service.owner_action(self.service,"voice",old_end,"")
                self.assertEqual(json.loads(old.body),old_receipt)
                self.assertEqual(snapshot(True)["live"],[{"label":"Speaking","call_ref":self.private_ref}])
            unknown=dict(end,ticket=PRIVATE+"_unknown")
            self.assertEqual(voice.route(self.service,unknown),dict(ended=True))
            self.assertEqual(snapshot(True)["live"],[{"label":"Speaking","call_ref":self.private_ref}])
            with patch.object(org_improve,"voice_outcome",wraps=org_improve.voice_outcome) as outcome:
                reply=cloud.Service.owner_action(self.service,"voice",end,"")
                self.assertEqual(json.loads(reply.body),expected)
                retry=cloud.Service.owner_action(self.service,"voice",end,"")
                self.assertEqual(json.loads(retry.body),expected)
                outcome.assert_called_once()
            previous=end,expected
            self.assertNotIn("live",snapshot(True))
        self.assertNotEqual(*refs)

    def test_owner_call_presence_skips_expired_history(self):
        from studio import cloud_presence, cloud_view
        self.private()
        self.browser(speaking=True)
        now=self.team.now
        with self.team.db() as db:
            def presence(at):
                return measured_presence(db,at)
            before,small=presence(now)
            self.assertEqual(before,{ACTOR:[{"label":"Speaking"}]})
            # Former members with no call receipts are not a work list.
            # Keep a bounded current-call read on a long-lived Studio roster.
            db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,personality,interests,
                    active,created_at,retired_at)
                SELECT 'retired-'||i,%s,'studio','staff','Former member '||i,'Former contributor','Global','','',
                    0,%s-2,%s-1 FROM n""",(ACTOR,now,now))
            db.execute("ANALYZE org_members")
            same,retired=presence(now)
            self.assertEqual(same,before)
            self.assertLess(retired,small+100)
            db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,finished,deployment)
                SELECT 'old_call_'||i,c.actor,c.channel,c.sector,%s-60-i*120,%s-i*120,'ended',c.revision,
                %s-i*120,c.deployment FROM n CROSS JOIN org_calls c WHERE c.ticket=%s""",(now,now,now,PRIVATE))
            # Expired and stale live calls, plus a still-opening Meet call,
            # must retain their original eligibility and ordering.
            for suffix,channel,status,start,expiry,ping,room in (
                ("expired","Studio call","live",now-40,now,now,""),
                ("stale","Studio call","live",now-90,now+60,now-45,""),
                ("opening","Meet","opening",now-319,now+60,None,"meeting"),
            ):
                db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
                    revision,room,last_ping,deployment) SELECT %s,actor,%s,sector,%s,%s,%s,revision,%s,%s,deployment
                    FROM org_calls WHERE ticket=%s""",(suffix,channel,start,expiry,status,room,ping,PRIVATE))
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
                revision,room,last_ping,deployment) VALUES('retired-call','retired-1','Meet','studio',%s,%s,'live',
                1,'meeting',%s,'fixture')""",(now-1,now+60,now))
            db.execute("ANALYZE org_calls")
            labels,large=presence(now)
            self.assertEqual(labels,{ACTOR:[{"label":"Speaking"},{"label":"Connecting"}],
                                     "retired-1":[{"label":"In Meet"}]})
            self.assertLess(large,small+100)
            self.assertEqual(presence(now+7)[0],{ACTOR:[{"label":"On a call"}],
                                                  "retired-1":[{"label":"In Meet"}]})
        owner=cloud_view.snapshot(self.service.swarm,now,owner=True)["members"][0]
        viewer=cloud_view.snapshot(self.service.swarm,now)["members"][0]
        self.assertEqual(owner["live"],[dict(labels[ACTOR][0],call_ref=self.private_ref),labels[ACTOR][1]])
        self.assertTrue(owner["working"])
        self.assertFalse(viewer["working"])
        self.assertNotIn("live",viewer)

    def test_current_call_marker_skips_retired_history(self):
        self.private()
        self.browser(speaking=True)
        marker_history(self,self.team.path,self.team.now,
                       lambda value:self.browser(speaking=value),lambda:voice.end(self.service,PRIVATE))

    def test_call_presence_index_eager_read_and_atomic_writer_rollback(self):
        from studio import cloud_presence
        from tests.native_pg_fixture import interrupt_write
        self.private()
        now=self.team.now
        expected={ACTOR:[{"label":"On a call"}]}
        revision=self.team.path.revision()
        with store.database(self.team.path) as db:
            self.assertTrue(db.execute("SELECT to_regclass('org_calls_presence')").fetchone()[0])
            self.assertEqual(cloud_presence.read(db,now),expected)
        self.assertEqual(self.team.path.revision(),revision)
        with self.assertRaises(InterruptedError), interrupt_write():
            voice.end(self.service,PRIVATE)
        with store.database(self.team.path) as db:
            self.assertEqual(cloud_presence.read(db,now),expected)
        voice.end(self.service,PRIVATE)
        with store.database(self.team.path) as db:
            self.assertEqual(cloud_presence.read(db,now),{})
            self.assertTrue(db.execute("SELECT to_regclass('org_calls_presence')").fetchone()[0])

    def test_cli_defaults_to_status_and_first_placement_does_not_reset_a_withdrawal(self):
        def run(*flags):
            with patch.object(agent_arrival,"https",return_value=self.team.exchange), redirect_stdout(StringIO()) as out:
                result=agent_arrival.main(["--db",str(self.team.agent.path),"--studio","https://studio.invalid",
                                           "voice",*flags])
                self.assertEqual(result,0)
                return json.loads(out.getvalue())
        self.assertEqual(run()["revision"],0)
        self.assertEqual(run("--enable")["revision"],1)
        self.assertTrue(run()["enabled"])
        self.assertEqual(run("--disable")["revision"],2)
        self.assertEqual(self.consent(True,initial=True),run())
        self.assertFalse(run()["enabled"])
        self.assertTrue(run("--enable")["enabled"])

    def test_lost_ack_and_withdrawal_while_operator_off_do_not_replay(self):
        def lose(request):
            reply=self.team.exchange(request)
            if request["data"]:
                raise OSError("lost")
            return reply
        with self.assertRaises(OSError):
            agent_arrival.voice(self.team.agent,lose,enabled=True,initial=True)
        fresh=Agent(self.team.agent.path)
        self.assertEqual(self.consent(True,fresh,initial=True)["revision"],1)
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="0"):
            self.assertEqual(self.consent(False,fresh)["revision"],2)
        self.assertEqual(self.consent(True,fresh,initial=True)["state"],"off")
        self.assertEqual(sum(bool(m["data"]) for m in self.team.sent if m["action"]=="voice"),2)

    def test_no_transfer_to_another_placement_or_old_decision_after_a_move_back(self):
        t=self.team
        other=t.submit("Ana")
        self.assertEqual(self.consent(True,other)["state"],"pending")
        t.call(t.decision())
        actor=agent_arrival.call(other,"status",{},t.exchange)["member"]
        self.assertTrue(self.consent(True)["enabled"])
        self.assertFalse(self.messages(actor)["voice"])
        offered=agent_arrival.call(t.agent,"voice",{},t.exchange)["result"]
        with self.assertRaises(store.Conflict):
            agent_arrival.call(other,"voice",dict(enabled=True,scope=offered["scope"],revision=0),t.exchange)
        self.assertTrue(self.consent(True,other,approver=t.agent)["enabled"])
        with t.db() as db:
            role=store.member(db,ACTOR)["role"]
            db.execute("UPDATE org_members SET role='A different role' WHERE id=%s",(ACTOR,))
            db.execute("UPDATE org_members SET role=%s WHERE id=%s",(role,ACTOR))
        self.assertEqual(self.consent(True,initial=True)["state"],"stale")
        self.assertEqual(self.consent(True,other,initial=True,approver=t.agent)["state"],"stale")
        with self.assertRaises(store.Conflict):
            agent_arrival.call(t.agent,"voice",dict(enabled=True,scope=offered["scope"],revision=1),t.exchange)
        self.assertTrue(self.consent(True,other,worker=True,meet=True,approver=t.agent)["enabled"])
        voice.reserve(self.service,actor,PRIVATE)
        binding=voice.credential(self.service,PRIVATE)
        self.assertIsInstance(binding,cloud_operator_live.Binding)
        self.assertEqual((binding.actor,binding.route),(actor,cloud_operator_live.WORKER))
        self.service.vault.read.assert_not_called()
        with t.db() as db:
            self.assertEqual(db.execute("SELECT sector FROM org_calls").fetchone()[0],store.member(db,actor)["sector"])
            self.assertNotIn("enabled",store.settings(db).keys())
            self.assertFalse(db.table_exists("org_turns"))
        # The retired hosted admission cannot be reached through the current
        # owner action boundary. Voice's paired route grants no model work.
        self.assertEqual(cloud.Service.owner_action(self.service,"sessions",{},actor).status_code,404)
        self.service.vault.read.assert_not_called()

    def test_private_call_and_owner_text_work_without_opening_shared_work(self):
        self.team.share(False)
        profile=self.private()
        self.assertIn("screen sharing off",profile["instructions"])
        self.assertNotIn("remember_next",names(profile))
        self.assertNotIn("studio_work",names(profile))
        self.assertIn("send_studio_message",names(profile))
        self.assertNotIn("test-shared-route",json.dumps(profile))
        key=self.send("Please show the short version.")
        self.assertEqual(self.browser()["events"],[])
        from studio import agent_messages
        page=agent_messages.events(self.team.agent,self.team.exchange,after=key-1)
        self.assertEqual([(e["id"],e["text"]) for e in page["events"]],[(key,"Please show the short version.")])
        with patch("studio.cloud_servers.refresh",side_effect=AssertionError("Not authorized")):
            actions=[tool("studio_status",refresh_servers=True),tool("search_studio",query="@accounts"),
                     tool("send_studio_message",body="Here is the short version.")]
            results=[self.worker_tool(task) for task in actions]
        self.assertNotIn("worker_online",json.dumps(results))
        self.assertNotIn("accounts",json.dumps(results))
        self.assertEqual(self.messages()["items"][-1]["id"],results[-1]["message_id"])
        denied=self.worker_tool(tool("remember_next",thought="Save it."))
        self.assertIn("own worker",str(denied))
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='Save it.'").fetchone())
            self.assertNotIn("enabled",store.settings(db).keys())
            self.assertFalse(db.table_exists("org_turns"))

    def test_early_and_late_withdrawal_cannot_revive_a_ticket(self):
        self.consent(True,worker=True,meet=True)
        voice.reserve(self.service,ACTOR,PRIVATE)
        voice.preflight(self.service,PRIVATE,admitted=True)
        self.consent(False)
        self.consent(True,worker=True,meet=True)
        with self.assertRaises(store.Conflict):
            voice.mark_live(self.service,PRIVATE,"late")
        voice.end(self.service,PRIVATE,failed=True)
        second=PRIVATE+"2"
        voice.reserve(self.service,ACTOR,second)
        voice.mark_live(self.service,second,"live")
        self.consent(False)
        self.consent(True,worker=True,meet=True)
        self.team.now+=2
        with self.assertRaises(ValueError):
            self.browser(second,seconds=2,lines=[line("Late")],tools=[tool("leave_call")])
        with self.assertRaises((ValueError,store.Conflict)):
            self.worker_tool(tool("leave_call"),second)
        self.assertEqual(self.browser(second),dict(saved=0,events=[],leaving=True))
        with self.team.db() as db:
            final=db.execute("SELECT live_seconds,last_ping FROM org_calls WHERE ticket=%s",(second,)).fetchone()
            self.assertEqual(tuple(final),(None,self.team.now-2))
            self.assertFalse(db.table_exists("org_spoken"))
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())

    def test_private_speech_stays_local_while_deliberate_typed_request_reaches_same_call(self):
        self.private()
        t=self.team
        speech="Please check the size of our latest build."
        with self.assertRaises(ValueError):
            self.browser(lines=[line(speech)],tools=[tool("studio_work",request=speech)],seconds=1)
        self.assertIn("own worker",str(self.worker_tool(tool("studio_work",request=speech))))
        self.assertFalse(self.messages()["items"])
        worker=Agent(t.agent.path)
        self.assertFalse(agent_arrival_mail.poll(worker,t.exchange)["result"]["messages"])
        text="Please check the build artifact."
        message=self.send(text)
        item,=agent_arrival_mail.poll(worker,t.exchange)["result"]["messages"]
        self.assertEqual((item["id"],item["body"]),(message,text))
        self.assertEqual(self.browser()["events"],[])
        answer="I saw the request. I need the build artifact."
        agent_arrival_mail.deliver(worker,item["id"],answer,t.exchange)
        self.assertEqual(self.browser()["events"],[])
        self.assertIn(answer,str(self.messages()["items"]))
        with t.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(db.table_exists("org_spoken"))

    def test_withdrawing_during_a_late_transcript_cancels_the_pending_followup(self):
        self.private()
        text="Please check the latest build."
        receipt=self.worker_tool(tool("studio_work",request=text))
        self.assertNotIn("message_id",receipt)
        self.consent(False)
        self.consent(True,worker=True,meet=True)
        with self.assertRaises(ValueError):
            self.browser(lines=[line(text)])
        self.assertTrue(self.browser()["leaving"])
        self.assertFalse(self.messages()["items"])

    def test_signed_opt_in_review_is_bound_to_one_build_and_one_revision(self):
        t=self.team
        offer=agent_arrival.call(t.agent,"voice",{},t.exchange)["result"]
        payload=dict(enabled=True,revision=offer["revision"],scope=offer["scope"])
        with patch.object(self.service.config,"deployment","replacement"),self.assertRaises(store.Conflict):
            agent_arrival.call(t.agent,"voice",payload,t.exchange)
        self.assertEqual(self.consent(False)["revision"],1)
        with self.assertRaises(store.Conflict):
            agent_arrival.call(t.agent,"voice",payload,t.exchange)
        self.assertFalse(self.consent(True,initial=True)["enabled"])
        self.consent(True)
        with patch.object(self.service.config,"deployment","replacement"):
            self.assertTrue(self.consent()["enabled"])

    def test_poll_and_admission_require_the_same_signed_seat_and_invited_address(self):
        t=self.team
        visit=self.account()
        def poll(v):
            calendar=SimpleNamespace(poll=lambda now:{ACTOR:v})
            return cloud_meet._poll(self.service,calendar,None,t.now,{})
        self.assertFalse(poll(visit))
        self.consent(True)
        changed=replace(visit,address="other@example.invalid")
        self.assertFalse(poll(changed))
        self.assertFalse(poll(visit))
        from tests.meet_fixtures import choose_join
        choose_join(self.service,visit)
        self.assertEqual(poll(visit),{ACTOR:visit})
        with self.assertRaises(store.Conflict):
            voice.reserve(self.service,ACTOR,visit.ticket,room=visit.room,invitation=changed)
        voice.reserve(self.service,ACTOR,visit.ticket,room=visit.room,invitation=visit)
        self.consent(False)
        with self.assertRaises(store.Conflict):
            cloud_meet._name(self.service,visit)
        self.assertFalse(poll(visit))

    def test_meet_owner_dm_and_receipt_survive_but_same_visit_revocation_stops_sends(self):
        visit,session=self.admitted()
        blocked={"remember_next","studio_work","send_studio_message"}
        self.assertFalse(blocked.intersection(names(session)))
        denied=voice.process(self.service,visit.ticket,dict(tools=[tool("studio_work",request="Do it")]),meeting=True)
        self.assertIn("error",json.loads(denied["events"][0]["item"]["output"]))
        self.assertEqual(denied["saved"],0)
        ref=self.messages()["meet"]["reference"]
        msg=self.send("Please ask for my view.",meet_reference=ref)
        guide=cloud_live_chat.Guidance(self.service,visit,"bot_synthetic",lambda:True,lambda:"")
        self.assertEqual(guide._claim()[0],msg)
        self.assertEqual(guide._current(msg),("owner","Please ask for my view."))
        voice.process(self.service,visit.ticket,dict(seconds=4),meeting=True)
        self.consent(False)
        self.consent(True,worker=True,meet=True)
        self.assertFalse(guide._current(msg))
        self.assertFalse(guide._claim())
        record=dict(seconds=7,tools=[tool("studio_status",refresh_servers=True)],lines=[line("Late")])
        self.assertEqual(voice.process(self.service,visit.ticket,record,meeting=True,terminal=True),
                         dict(saved=0,events=[],leaving=True))
        voice.end(self.service,visit.ticket,departed=True)
        with self.team.db() as db:
            usage=cloud_usage.summary(db,self.team.now+7)
            self.assertEqual((usage["voice_seconds"],usage["voice_unreported"]),(7,0))
            self.assertFalse(db.table_exists("org_spoken"))

    def test_a_move_without_withdrawal_stops_screen_and_delivery_before_next_poll(self):
        visit,_=self.admitted()
        msg=self.send("Use my latest comment.",meet_reference=self.messages()["meet"]["reference"])
        guide=cloud_live_chat.Guidance(self.service,visit,"bot_synthetic",lambda:True,lambda:"")
        self.assertEqual(guide._claim()[0],msg)
        api=Mock(return_value={"state":"joined_not_recording"})
        self.assertTrue(cloud_meet._can_view(self.service,api,visit,"bot_synthetic",None))
        with self.team.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE id=%s",(ACTOR,))
            self.assertFalse(org_voice_access.connected(db,visit.ticket,self.service.config.deployment))
        self.assertFalse(guide._current(msg))
        with self.assertRaises(store.Conflict):
            cloud_meet._can_view(self.service,api,visit,"bot_synthetic",None)

    def test_private_signed_worker_answer_is_context_for_its_original_meet_only(self):
        visit,_=self.admitted()
        ref=self.messages()["meet"]["reference"]
        with self.assertRaises(store.Conflict):
            self.send("Only during this meeting",meet_reference="0"*20)
        key=self.send("Please bring me into this discussion.",meet_reference=ref)
        worker=Agent(self.team.agent.path)
        item,=agent_arrival_mail.poll(worker,self.team.exchange)["result"]["messages"]
        self.assertEqual(item["id"],key)
        from studio import agent_messages, org_meet_chat
        with patch.object(org_meet_chat,"destination",wraps=org_meet_chat.destination) as destination:
            event,=agent_messages.events(worker,self.team.exchange,after=0)["events"]
            self.assertEqual(event["id"],key)
            self.assertNotIn("reply_audience",event)
            destination.assert_not_called()
        self.assertEqual(agent_arrival_mail.poll(worker,self.team.exchange)["result"]["messages"],[item])
        self.assertEqual(item["reply_audience"],dict(channel="Meet",reference=ref))
        answer="I will ask for your view at the next pause."
        agent_arrival_mail.deliver(worker,key,answer,self.team.exchange,source=item["source"],delivery=item["reply_audience"])
        guide=cloud_live_chat.Guidance(self.service,visit,"bot_synthetic",lambda:True,lambda:"")
        self.assertEqual(guide._claim()[0],key)
        self.assertEqual(guide._current(key),("owner",item["body"]))
        guide._received(key)
        receipt=guide._claim()[0]
        self.assertEqual(guide._current(receipt),(ACTOR,answer))
        guide._received(receipt)
        self.assertFalse(guide._claim())
