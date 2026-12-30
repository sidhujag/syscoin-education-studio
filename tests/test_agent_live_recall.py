"""Real signed owner DM and private call over framed pipes, with both providers simulated."""
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_arrival as wire, agent_live, agent_live_command, agent_live_sdk, agent_memory, agent_models, cloud_voice
from studio import cloud_operator_live as gateway, org_arrivals, org_shared_work, org_store, organization
from studio.agent_store import digest
from tests.native_work_fixture import NativeMemoryFixture
from tests import test_agent_hiring as hiring, test_agent_memory_mail as mail, test_live_connection as voice


LESSON = "Check Olivine when comparing compiler traces."


class Recall(TestCase):
    def setUp(self):
        self.call = call = voice.Connection()
        self.addCleanup(call.doCleanups)
        call.setUp()
        self.f = call.f
        self.f.agent.prefer(hiring.pool.MODEL)
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
            return_value=mail.offer(lesson=LESSON)))

    def ask(self, body, **extra):
        with self.f.db() as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.call.service.swarm,dict(action="message",version=version,
            request_id=uuid4().hex,member_id="coordinator",body=body,**extra),now=self.call.clock)["event_id"]

    def teach(self):
        event = self.ask("The compiler release uses Magnolia.")
        result = self.f.fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},mail_tools=True)
        self.assertEqual(result[hiring.PARENT],"completed")
        self.assertEqual(self.f.agent.reflections("compiler")[0]["events"],[event])
        return event

    def start(self, *, model_calls=1):
        self.call.start()
        self.assertEqual(self.call.status(),("live","session_7"))
        self.assertEqual(self.call.sdk.create.call_count,1)
        self.assertEqual(self.model.call_count,model_calls)
        for value in (self.call.secret,LESSON):
            self.assertNotIn(value,str(self.call.wire))
            self.assertNotIn(value,str(self.call.sdk.create.call_args))
        if self.call.ctx.await_args:
            return self.call.ctx.await_args.args[0].instructions
        return ""

    def requests(self):
        return [p for p in self.call.wire if p["type"]=="recall" and "ids" in p]

    def private_start(self, *, model_calls=1):
        instructions=self.start(model_calls=model_calls)
        self.assertNotIn(LESSON,instructions)
        self.assertEqual(self.requests(),[])
        self.assertNotIn("sources",self.call.wire[-1])
        with self.f.db() as db:
            if db.table_exists("org_voice_reminders"):
                self.assertFalse(db.execute("SELECT * FROM org_voice_reminders").fetchone())
        return instructions

    def test_owner_reflection_stays_local_and_only_profile_opens_private_call(self):
        event=self.teach()
        self.ask("Discuss compiler testing.",reply_to=event)
        before=self.f.agent.reflections()
        self.assertIn(self.call.secret,self.private_start())
        self.assertEqual(self.f.agent.reflections(),before)
        self.assertNotIn("Magnolia",str(self.call.wire))

    def test_private_call_works_without_personal_memory(self):
        self.teach()
        self.f.agent.memory(enabled=False)
        self.assertEqual(self.private_start(),"")

    def test_reflection_without_profile_is_not_implicitly_exported_to_call(self):
        self.f.agent.memory(core=[])
        self.teach()
        self.assertEqual(self.private_start(),"")
        session=self.call.sdk.create.call_args.kwargs["session"]
        self.assertNotIn("client",session)
        self.assertEqual(session["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.call.ctx.assert_not_awaited()

    def test_old_or_corrected_subjects_do_not_create_a_shared_recall_handshake(self):
        event=self.teach()
        self.ask("Use Cherry for the compiler instead.",reply_to=event)
        self.ask("Please discuss compiler testing.")
        with patch.object(gateway,"_witness",side_effect=AssertionError("No private central source lookup")) as lookup:
            self.assertIn(self.call.secret,self.private_start())
        lookup.assert_not_called()

    def test_shared_work_paused_does_not_export_reminders_or_disable_private_audio(self):
        self.teach()
        with self.f.db() as db:
            org_shared_work.change(db,self.call.clock,"Verify the build",False)
        self.assertIn(self.call.secret,self.private_start())

    def test_new_message_during_provider_open_is_not_implicitly_recalled(self):
        self.teach()
        def create(**kw):
            self.ask("Mountain routes and descriptions.")
            return self.call.sdk.create.return_value
        self.call.sdk.create.side_effect=create
        self.assertIn(self.call.secret,self.private_start())
        events=cloud_voice.process(self.call.service,voice.TICKET,{})["events"]
        self.assertIn("Mountain routes",str(events))
        self.assertNotIn(LESSON,str(events))

    def test_lookup_count_and_positive_integer_limits(self):
        self.teach()
        with self.f.db() as db:
            for ids in [[], [True], [1]*2, list(range(1,9)), ["1"], [2**63]]:
                with self.subTest(ids=ids), self.assertRaises(ValueError):
                    gateway._witness(db,self.call.clock,"coordinator",ids)

    def owner_label(self):
        return dict(type="message",role="user",content=[dict(type="input_text",
            text="[Earlier Studio · owner · today] compiler")])

    def test_private_call_does_not_use_display_text_to_select_a_reflection(self):
        self.teach()
        setup=cloud_voice.setup
        def labelled(*args,**kwargs):
            profile=setup(*args,**kwargs)
            profile["input"].append(self.owner_label())
            return profile
        with patch.object(cloud_voice,"setup",side_effect=labelled), \
                patch.object(agent_memory,"_ranked",wraps=agent_memory._ranked) as ranked:
            self.assertIn(self.call.secret,self.private_start())
        ranked.assert_not_called()
        self.assertIn(self.owner_label(),self.call.sdk.create.call_args.kwargs["session"]["input"])

    def test_meet_has_no_private_selection_even_when_given_owner_text(self):
        self.teach()
        with self.f.agent.store() as db:
            self.assertIsNotNone(agent_memory.settings(db))
            seat=agent_live._seat(db,self.f.agent)
        with self.f.db() as db:
            profile=cloud_voice.setup(db,org_store.member(db,seat["member"]),self.call.clock,"",shared=True)
            profile["input"].append(self.owner_label())
            packet=dict(type="session.start",session=profile)
            record=dict({k:seat[k] for k in agent_live._SEAT},ticket=voice.TICKET,channel="Meet",
                        expires=self.call.clock+1800,nonce="a"*64,content=digest(packet))
            signed=wire._signed(org_arrivals._signer(db),gateway.LABEL,record)
        grant=agent_live_command._authorize(self.f.fleet,self.call.cfg,
            dict(type="open",packet=packet,authorization=signed),record["nonce"])
        self.assertEqual((grant.context,grant.instructions),("meet",""))
        with self.assertRaises(ValueError):
            agent_live_sdk._profile(grant,packet,meet=True)


class SourceTiming(TestCase):
    """Actual local-only profile fragmentation, while new Studio DMs remain explicit."""
    def setUp(self):
        actual=agent_live_sdk._append_context
        self.r=r=Recall()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.call=r.call
        self.call.ctx.side_effect=actual
        r.f.agent.memory(profile="Review each build before commenting on the results. "*10)
        self.original=r.teach()
        self.sent=[]
        self.received=0
        self.after_first=self.after_ack=lambda:None
        self.call.on_provider_send=self.send
        self.call.on_provider_ack=self.recv
        self.call.on_peer_run=voice.finish_opening_context

    def send(self,event):
        if event["type"]!="session.thinking.append":
            return
        self.sent.append(event)
        if len(self.sent)==1:
            self.after_first()

    def recv(self,event):
        if event.type!="session.thinking.appended":
            return
        self.received+=1
        if self.received==len(self.sent):
            self.after_ack()

    def open(self, *, superseded=False):
        self.r.private_start()
        self.assertTrue(self.sent)
        self.assertEqual(self.received,len(self.sent))
        text="".join(item["content"] for item in self.sent)
        self.assertIn("Review each build",text)
        self.assertNotIn("Olivine",str(self.call.wire))
        profile,marker,observations=text.partition("Your own current private observations")
        self.assertTrue(marker)
        self.assertNotIn("Magnolia",profile)  # Original private profile is unchanged.
        self.assertNotIn("Olivine",profile)
        if superseded:
            self.assertNotIn("Magnolia",text)
            self.assertNotIn("Olivine",text)
        else:
            # Only a replacement invalidates the source and its private lesson.
            self.assertIn("The compiler release uses Magnolia.",observations)
            self.assertEqual(observations.count(LESSON),1)
        self.assertIn('"audience":"direct"',observations)
        self.assertNotIn("sources",self.call.wire[-1])
        with self.r.f.db() as db:
            if db.table_exists("org_voice_reminders"):
                self.assertFalse(db.execute("SELECT * FROM org_voice_reminders").fetchone())
        status=cloud_voice.process(self.call.service,voice.TICKET,{"tools":[],"responses":[]},status_only=True)
        self.assertEqual(status["events"],[])  # Actual browser path never receives raw DMs.
        self.assertNotIn("Magnolia",str(status))
        self.assertNotIn("Olivine",str(status))
        return observations

    def correct(self, **fields):
        self.r.ask("Use Cherry for the compiler instead.",reply_to=self.original,**fields)

    def test_replacement_during_profile_retires_original_and_lesson(self):
        self.after_first=lambda:self.correct(supersedes=self.original)
        self.assertIn("Cherry",self.open(superseded=True))

    def test_replacement_during_last_ack_retires_original_and_lesson(self):
        self.after_ack=lambda:self.correct(supersedes=self.original)
        self.assertIn("Cherry",self.open(superseded=True))

    def test_correction_during_local_profile_handoff_remains_explicit_typed_dm(self):
        self.after_first=self.correct
        events=self.open()
        self.assertIn("Cherry",events)
        self.assertLess(events.index("Magnolia"),events.index("Cherry"))

    def test_unrelated_message_during_local_profile_handoff_never_exports_reflection(self):
        self.after_first=lambda:self.r.ask("What time is lunch?")
        self.assertIn("lunch",str(self.open()))

    def test_correction_during_final_ack_cannot_create_source_receipt(self):
        self.after_ack=self.correct
        self.assertIn("Cherry",str(self.open()))
