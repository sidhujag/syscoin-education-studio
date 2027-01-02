"""Exercise the local Anam adapter without a microphone, provider accounts or a paid session."""
import asyncio
from base64 import b64decode
from importlib.util import find_spec
import json
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from studio import agent_anam, agent_live_sdk, client_live, client_media, agent_call_memory
from tests.borrowed_fixture import setup_fixture
from tests.anam_local import MEDIA, Session, profile, text_client, tool, until

AVAILABLE = all(find_spec(name) for name in ("anam", "av", "aiortc", "openai", "webrtcvad", "PIL"))


@unittest.skipUnless(AVAILABLE, "Install the optional call media dependencies")
class Conversation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = Session()
        self.replies, self.requests = [], []
        self.local_outputs=[]
        self.text = await self.enterAsyncContext(text_client(self.replies, self.requests))
        self.live = agent_anam.Conversation(self.text, self.session.client, MEDIA)
        self.addAsyncCleanup(self.live.close)

    async def media_recv(self):
        while True:
            event=await self.live.recv()
            if event.type not in agent_call_memory.RENDERER_OUTPUTS:
                return event
            self.local_outputs.append(event)

    async def media_empty(self):
        # Only local-only observation events can be removed here. Existing
        # assertions still fail on an unexpected media/input/terminal event.
        while (not self.live.queue.empty() and
               self.live.queue._queue[0].type in agent_call_memory.RENDERER_OUTPUTS):
            self.local_outputs.append(await self.live.recv())
        return self.live.queue.empty()

    async def start(self):
        await self.live.send(dict(type="session.start", session=profile()))
        self.assertEqual((await self.media_recv()).session.id, self.session.session_id)
        self.assertFalse(self.session.client.connect_async.call_args.args[0].enable_session_replay)

    async def hear(self, value="Is anyone there?", key="first"):
        await self.session.data("userSpeechStarted")
        await self.session.data("userSpeechEnded")
        await self.session.words(key, value)

    async def wait_for(self, kind):
        async with asyncio.timeout(3):
            while (packet := await self.media_recv()).type != kind:
                self.assertNotEqual(packet.type,"session.closed")
            return packet

    def quiet_track(self, pts, count=10):
        for n in range(count):
            self.session.sound.put_nowait((bytes(960), pts + n*.02))

    async def test_history_pressure_preserves_earlier_words_and_current_question(self):
        await self.start()
        self.replies.append(["I will follow up."])
        queries=[]
        def context(query,ids):
            queries.append(query)
            return "",set(),lambda:("",set())
        self.live.private_input_context=context
        original=[]
        for n in range(10):
            text=f"Constraint {n} is active. "+("Fact. "*1190)+f" Deadline {n} is Monday."
            row=dict(role="user",content=text)
            original.append(row.copy())
            self.live.history.append([row])
        await self.live._user_complete("next","When should we meet?")
        await self.live.reply
        self.assertEqual(len(self.requests),1)
        self.assertEqual(queries,["When should we meet?"])
        request=self.requests[0]
        items=request["input"]
        self.assertLessEqual(len(json.dumps(items,ensure_ascii=False,separators=(",",":")).encode()),64000)
        self.assertIn("earlier",request["instructions"].lower())
        for i in range(10):
            self.assertEqual(str(items).count(f"Constraint {i} is active."),1)
            self.assertEqual(str(items).count(f"Deadline {i} is Monday."),1)
        self.assertEqual(items[-2],original[-1])
        self.assertEqual(items[-1],dict(role="user",content="When should we meet?"))
        self.assertEqual([group[0] for group in list(self.live.history)[:10]],original)

    async def test_history_pressure_and_admitted_context_share_one_hint(self):
        from studio import agent_context
        await self.start()
        self.replies.append(["I will check."])
        hint=agent_context.HISTORY_HINT
        # The evidence itself quotes the guidance. Preserve it verbatim and
        # distinguish it from the single instruction in this response.
        data=json.dumps({"text":"Earlier wording\n"+hint})
        observations=agent_context.with_history_hint("\nObservations",True,context="\n"+data)
        reminders=agent_context.with_history_hint("\nReminders",True,context=observations)
        self.assertEqual(reminders.count(hint),2)
        self.live.private_input_context=lambda query,ids:(reminders,set(),lambda:(reminders,set()))
        for i in range(10):
            self.live.history.append([dict(role="user",content=f"Update {i}. "+"Details. "*810)])
        await self.live._user_complete("next","What changed?")
        await self.live.reply
        packet,=self.requests
        self.assertLessEqual(len(json.dumps(packet["input"],separators=(",",":")).encode()),64000)
        self.assertEqual(packet["instructions"].count("\n"+hint),1)
        self.assertTrue(packet["instructions"].endswith(data))

    async def test_active_speech_survives_multiple_tools_and_interleaved_room_updates(self):
        await self.start()
        self.live.config["input"]=[dict(role="developer",content="Session guide. "*50)]
        question="Please read the notes. "*26+"Wait for my decision. "+"Check the date. "*26
        result="Summary of the work. "*320
        def context(query,keys,*,outputs=None):
            self.assertEqual(set(outputs or {}),set(keys))
            self.assertIn(query,(question,"Start a different task."))
            return "",set(keys),lambda:("",set(keys))
        self.live.private_input_context=context
        self.replies.extend([[tool("one")],[tool("two")],[],[]])
        for i in range(13):
            self.live.history.append([dict(role="user",content=f"Earlier {i}. "+result)])
        await self.hear(question)
        await self.live.reply
        answers=[]
        for i,cid in enumerate(("one","two")):
            answer=dict(type="function_call_output",call_id=cid,output=result)
            answers.append(answer)
            await self.live.send_current_tool(dict(type="response.item.create",item=answer))
            for n in range(1 if not i else 98):
                await self.live.send(dict(type="session.thinking.append",
                                          content=f"Room {n}. "+"An update arrived. "*55))
            await self.live.send(dict(type="response.create"))
            await self.live.reply
            items=self.requests[-1]["input"]
            self.assertLessEqual(len(json.dumps(items,ensure_ascii=False,separators=(",",":")).encode()),64000)
            self.assertEqual(items.count(dict(role="user",content=question)),1)
            self.assertEqual(items[0],self.live.config["input"][0])
            for expected in answers:
                self.assertEqual(items[items.index(expected)-1]["call_id"],expected["call_id"])
            self.assertLess(items.index(dict(role="user",content=question)),items.index(answer))
            self.assertIn("Room ",items[-1]["content"])
        await self.hear("Start a different task.",key="second")
        await self.live.reply
        self.assertNotIn(question,str(self.requests[-1]["input"]))
        self.assertEqual(self.requests[-1]["input"][-1]["content"],"Start a different task.")


    async def test_terminal_drains_full_admitted_queue_without_dropping_input(self):
        await self.start()
        await self.session.data("speechText",message_id="admitted",role="user",
                                content="A real received fragment.",content_index=0,end_of_speech=False)
        for _ in range(127):
            await self.live._enqueue(NS(type="session.output_audio.delta",delta="queued"))
        self.assertEqual(self.live.queue.qsize(),128)
        await self.live._lost()
        original=await self.media_recv()
        self.assertEqual((original.type,original.delta),(agent_call_memory.INPUT_PARTIAL,
                         "A real received fragment."))
        for _ in range(127):
            self.assertEqual((await self.media_recv()).type,"session.output_audio.delta")
        terminal=await self.media_recv()
        self.assertEqual((terminal.type,terminal.reason),("session.closed","connection_lost"))
        self.assertFalse(self.requests)

    async def test_caller_input_comes_only_from_authenticated_stream(self):
        import anam
        await self.start()
        self.replies.append(["I can hear you."])
        # The pinned SDK only emits USER aggregates after stream callbacks.
        # An aggregate alone is not an independent completed caller request.
        for interrupted in (False, True):
            await self.session.client._emit(anam.AnamEvent.MESSAGE_RECEIVED,
                anam.Message(id=f"user::aggregate-{interrupted}",
                             role=anam.MessageRole.USER, content="Aggregate alone.",
                             timestamp="", interrupted=interrupted))
        self.assertFalse(self.requests)
        self.assertFalse(self.live.history)
        self.assertTrue(await self.media_empty())
        await self.session.words("partial", "Interrupted caller.", interrupted=True)
        partial=await self.media_recv()
        self.assertEqual((partial.type, partial.delta),
                         (agent_call_memory.INPUT_PARTIAL, "Interrupted caller."))
        self.assertFalse(self.requests)
        self.assertFalse(self.live.history)
        self.assertTrue(await self.media_empty())
        await self.hear("Actual caller request.", key="current")
        complete=await self.wait_for(agent_call_memory.INPUT_COMPLETE)
        self.assertEqual(complete.delta, "Actual caller request.")
        await self.wait_for("response.event")
        request,=self.requests
        self.assertEqual(request["input"],[dict(role="user",content=complete.delta)])
        self.assertTrue(await self.media_empty())

    async def test_text_stream_and_final_words_are_distinct(self):
        await self.start()
        self.replies.append(["I", " can hear you."])
        await self.hear()
        await self.session.words("first","Is anyone there?")
        inbound = await self.wait_for(agent_call_memory.INPUT_COMPLETE)
        self.assertEqual(inbound.delta, "Is anyone there?")
        self.assertRegex(inbound.event_id, client_live.KEY)
        result = await self.wait_for("response.event")
        self.assertEqual(result.event["response"]["usage"]["input_tokens"],84)
        self.assertEqual(len(self.requests),1)
        self.assertFalse(self.requests[0]["store"])
        self.assertEqual(self.requests[0]["input"],[dict(role="user",content=inbound.delta)])
        self.assertIn("A private preference",self.requests[0]["instructions"])
        talk, = self.session.speech
        self.assertEqual(talk.sent, ["I", " can hear you."])
        self.assertTrue(talk.done.is_set())
        self.assertTrue(await self.media_empty())
        self.session.tone()
        first = await self.wait_for("session.output_audio.delta")
        self.assertEqual(len(b64decode(first.delta)), 960)
        await until(lambda: self.live.said)
        await self.session.words("answer","I can hear you.", role="persona")
        await self.session.words("answer","I can hear you.", role="persona")
        self.session.tone(25, silent=True)
        delivered = await self.wait_for("session.output_draft.delta")
        self.assertEqual(delivered.delta, "I can hear you.")
        self.assertGreater(delivered.end_ms, delivered.start_ms)
        self.assertTrue(await self.media_empty())

    async def test_agent_performance_baseline_serializes_only_public_direction(self):
        config=dict(profile(),delivery="curious",performance={
            "speaking":"Cheerful, relaxed smile","listening":"Attentive, gentle nods","expressivity":.75})
        before=self.session.client.get_persona_config().to_dict()
        await self.live.send(dict(type="session.start",session=config))
        await self.media_recv()
        expected={"customStylePrompt":"Cheerful, relaxed smile. Current mood: curious",
                  "customIdlingStylePrompt":"Attentive, gentle nods","expressivity":.75}
        self.assertEqual(self.session.client.get_persona_config().to_dict(),dict(before,directorNotes=expected))
        self.assertNotIn("private preference",str(expected))
        config["performance"]={"speaking":"Quiet","listening":"","expressivity":.1}
        self.assertEqual(self.session.client.get_persona_config().to_dict()["directorNotes"],expected)
        self.replies.append(["[curious] Tell me more."])
        await self.hear()
        await self.wait_for("response.event")
        self.assertEqual("".join(self.session.speech[0].sent),"[curious] Tell me more.")
        self.session.client.connect_async.assert_awaited_once()

    async def test_unsupported_avatar_does_not_receive_performance_directions(self):
        self.live.directed=False  # older media model, no Director Notes
        config=dict(profile(),performance={"speaking":"Cheerful","listening":"Attentive","expressivity":1})
        await self.live.send(dict(type="session.start",session=config))
        await self.media_recv()
        self.assertNotIn("directorNotes",self.session.client.get_persona_config().to_dict())

    async def test_a_style_outside_the_presets_keeps_the_same_face_and_voice(self):
        config = dict(profile(),delivery="reflective")
        before = self.session.client.get_persona_config().to_dict()
        await self.live.send(dict(type="session.start",session=config))
        await self.media_recv()
        self.assertEqual(self.session.client.get_persona_config().to_dict(),
                         dict(before,directorNotes={"customStylePrompt":"reflective"}))

    async def test_delivery_is_separate_from_the_callers_words_and_confirmed_speech(self):
        config = dict(profile(), delivery="warm")
        await self.live.send(dict(type="session.start", session=config))
        await self.media_recv()
        persona = self.session.client.get_persona_config().to_dict()
        self.assertEqual(persona["directorNotes"], {"presetStyle":"warm"})
        self.assertNotIn("private preference",str(persona))
        self.replies.extend([["[cur","ious] Which one? ", "[warm] I'm here."], []])
        await self.hear("I marked it [warm].")
        await self.wait_for("response.event")
        import anam
        self.assertIn(anam.__version__,self.requests[0]["instructions"])
        self.assertIn(agent_anam.__name__,self.requests[0]["instructions"])
        self.assertIn("[curious]",self.requests[0]["instructions"])
        speech = "Which one? I'm here."
        self.assertEqual("".join(self.session.speech[0].sent),"[curious] Which one? [warm] I'm here.")
        self.session.tone()
        await until(lambda: self.live.said)
        await self.session.words("answer",speech,role="persona")
        self.session.tone(25, silent=True)
        delivered = await self.wait_for("session.output_draft.delta")
        self.assertEqual(delivered.delta,speech)
        await self.hear("Yes.",key="next")
        await self.wait_for("response.event")
        self.assertEqual([r["content"] for r in self.requests[1]["input"]],
                         ["I marked it [warm].", "[Voice draft, playback unconfirmed] " + speech, "Yes."])

    async def test_interrupted_output_omits_unfinished_direction_only(self):
        import anam
        await self.start()
        for kind in ("stream", "complete", "cue-only", "empty"):
            with self.subTest(kind=kind):
                self.replies.append(["[wa", "rm] Hello [wing] [cu", "rious] later"])
                await self.hear("Keep [warm] and [cu", key=kind)
                caller = await self.wait_for(agent_call_memory.INPUT_COMPLETE)
                self.assertEqual(caller.delta, "Keep [warm] and [cu")
                await self.wait_for("response.event")
                talk = self.live.stream.correlation_id
                if kind == "stream":
                    for i, part in enumerate(("[wa", "rm] Hello [wing] [cu")):
                        await self.session.data("speechText", message_id=kind, role="persona",
                            content=part, content_index=i, end_of_speech=bool(i),
                            interrupted=bool(i), utterance_id=talk)
                else:
                    text = {"cue-only":"[wa", "empty":""}.get(kind, "[warm] Hello [wing] [cu")
                    await self.session.client._emit(anam.AnamEvent.MESSAGE_RECEIVED,
                        anam.Message("persona::"+kind, anam.MessageRole.ASSISTANT, text,
                            interrupted=True, utterances=[anam.MessageUtterance(talk, text)]))
                self.assertIsNone(self.live.stream)
                if kind in ("stream", "complete"):
                    observed = await asyncio.wait_for(self.live.recv(), 1)
                    self.assertEqual((observed.type, observed.delta),
                                     (agent_call_memory.OUTPUT_INTERRUPTED, "Hello [wing]"))
                self.assertTrue(self.live.queue.empty())

    async def test_new_speaker_invalidates_previous_draft_and_duplicate(self):
        await self.start()
        self.replies.extend([["old"],["current"]])
        await self.hear()
        await self.wait_for("response.event")
        self.session.tone()
        await until(lambda: self.live.said)
        await self.session.data("speechText",message_id="one",role="persona",content="ol",content_index=0)
        await self.hear("Please stop.", "second")
        await self.wait_for("response.event")
        self.session.tone()
        await until(lambda: self.live.said)
        await self.session.data("speechText", message_id="one", role="persona", content="d",
                                content_index=1, end_of_speech=True)
        await self.session.words("two","current",role="persona")
        self.session.tone(25, silent=True)
        self.assertEqual((await self.wait_for("session.output_draft.delta")).delta, "current")
        self.assertNotIn("old", str(self.live.history))

    async def test_one_interrupt_then_audio_resumes(self):
        await self.start()
        self.replies.append(["Will stop"])
        await self.hear()
        await self.wait_for("response.event")
        self.session.tone()
        await until(lambda: self.live.said)
        data = b"\x00\x23"*480
        with patch.object(self.live.near.detector, "is_speech", return_value=True):
            await self.live.input(data[:430])
            await self.live.input(data[430:])
            self.session.interrupt.assert_not_called()
            for _ in range(6):
                await self.live.input(data)
        self.session.interrupt.assert_awaited_once()
        await self.session.words("answer","Will stop",role="persona", interrupted=True)
        self.assertNotIn("Will stop", str(self.live.history))
        self.assertEqual((await self.session.mic.get())[1],dict(sample_rate=24000,num_channels=1))

    async def test_second_interrupt_does_not_need_a_renderer_packet(self):
        from tests.anam_local import Talk
        await self.start()
        self.replies.extend([["First."], ["Second.", " Tail.", tool()], ["Third."]])
        await self.hear()
        await self.wait_for("response.event")

        async def onset():
            with patch.object(self.live.near.detector, "is_speech", return_value=True):
                for _ in range(3):
                    await self.live.input(b"\x00\x23" * 480)

        await onset()
        with patch.object(self.live.near.detector, "is_speech", return_value=False):
            await self.live.input(bytes(960))
        entered, release = asyncio.Event(), asyncio.Event()
        send = Talk.send

        async def hold(talk, *args, **kwargs):
            await send(talk, *args, **kwargs)
            entered.set()
            await release.wait()

        # The microphone has gone quiet and a new turn has started. There
        # has been no incoming renderer audio to clear the previous drain.
        with patch.object(Talk, "send", hold):
            await self.hear(key="second")
            try:
                await asyncio.wait_for(entered.wait(), 2)
                await onset()
            finally:
                release.set()
            await until(self.live.reply.done)
        self.assertEqual(self.session.interrupt.await_count, 2)
        self.assertFalse(self.live.calls)
        await self.hear(key="third")
        await asyncio.wait_for(self.live.reply, 2)
        self.assertEqual([s.sent for s in self.session.speech], [["First."], ["Second."], ["Third."]])

    async def test_provider_interruption_stops_active_model_before_separate_signal(self):
        import anam
        from unittest.mock import AsyncMock
        await self.start()
        previous=None
        for i,complete in enumerate((False,True)):
            with self.subTest(complete=complete):
                release=asyncio.Event()
                sends=[]
                class Signals:
                    def register_talk_stream(self,key,talk):
                        self.talk=talk
                    async def send_talk_stream_input(self,**kw):
                        if kw["admitted"]():
                            sends.append(kw["content"])
                signal=Signals()
                def open_talk(correlation_id):
                    stream=anam.TalkMessageStream(correlation_id,signal,self.session.client)
                    self.session.speech.append(stream)
                    return stream
                class Response:
                    async def __aenter__(self):return self
                    async def __aexit__(self,*args):return None
                    async def __aiter__(self):
                        yield NS(type="response.output_text.delta",delta="Larch initial ")
                        await release.wait()
                        yield NS(type="response.output_text.delta",delta="unheard tail")
                invoke=AsyncMock(return_value=Response())
                with patch.object(self.session,"create_talk_stream",side_effect=open_talk),patch.object(
                        self.live.client.responses,"create",new=invoke):
                    await self.hear(key=f"interruption-{i}")
                    await until(lambda:sends==["Larch initial "])
                    talk=self.session.speech[-1]
                    self.assertTrue(talk.is_active)
                    if previous:
                        await self.session.data("speechText",message_id="stale-interrupt",role="persona",
                            content="Larch initial ",content_index=0,end_of_speech=True,
                            interrupted=True,utterance_id=previous)
                        self.assertIs(self.live.stream,talk)
                        self.assertFalse(self.live.reply.done())
                        # The older engine's identical delayed echo is genuine
                        # provider text, but cannot cancel this newer speech.
                        await self.session.data("speechText",message_id="stale-legacy",role="persona",
                            content="Larch initial ",content_index=0,end_of_speech=True,
                            interrupted=True)
                        self.assertIs(self.live.stream,talk)
                        self.assertEqual(self.live.playback,talk.correlation_id)
                        self.assertFalse(self.live.reply.done())
                        await self.wait_for(agent_call_memory.INPUT_COMPLETE)
                        legacy=await self.live.recv()
                        self.assertEqual((legacy.type,legacy.start_ms,legacy.end_ms),
                                         (agent_call_memory.OUTPUT_INTERRUPTED,0,0))
                        self.assertEqual(sends,["Larch initial "])
                    previous=talk.correlation_id
                    # A complete-only exact provider utterance and a correlated
                    # streaming fragment are both authenticated interruptions.
                    if complete:
                        await self.session.client._emit(anam.AnamEvent.MESSAGE_RECEIVED,
                            anam.Message(f"persona::output-{i}",anam.MessageRole.ASSISTANT,
                                         "Larch initial ",interrupted=True,
                                         utterances=[anam.MessageUtterance(talk.correlation_id,"Larch initial ")]))
                    else:
                        await self.session.data("speechText",message_id=f"output-{i}",role="persona",
                            content="Larch initial ",content_index=0,end_of_speech=False,
                            interrupted=True,utterance_id=talk.correlation_id)
                        await self.wait_for(agent_call_memory.INPUT_COMPLETE)
                    observed=await self.live.recv()
                    self.assertEqual((observed.type,observed.delta),
                                     (agent_call_memory.OUTPUT_INTERRUPTED,"Larch initial"))
                    release.set()
                    await until(lambda:self.live.reply.done())
                    self.assertTrue(self.live.reply.cancelled())
                    self.assertEqual(sends,["Larch initial "])
                    await self.session.client._handle_talk_stream_interrupted(talk.correlation_id)
                    self.assertEqual(sends,["Larch initial "])
                    self.assertEqual(self.history_drafts(), [client_live.voice_draft("Larch initial")] * (i + 1))
                    invoke.assert_awaited_once()

    async def test_camera_start_and_stop_use_approved_call_result(self):
        await self.start()
        self.replies.extend([[tool()], ["Hello."], [tool("t1",False)],["Off."]])
        self.session.frame()
        await until(self.session.picture.empty)
        self.assertTrue(await self.media_empty())
        for i, active in enumerate((True, False)):
            await self.hear("Can we change the view?",str(i))
            while True:
                event = (await self.wait_for("response.event")).event
                if event["type"]=="response.output_item.done":
                    break
            self.assertEqual(event["item"]["call_id"],f"t{i}")
            self.assertIs(self.live.camera,not active)
            await self.live.send(dict(type="response.item.create",item=dict(type="function_call_output",
                call_id=f"t{i}", output=json.dumps(dict(visual="camera",visual_order=i+1)))))
            await self.live.send(dict(type="response.create"))
            await until(lambda: len(self.session.speech)==i+1)
            self.assertIs(self.live.camera,active)
            self.session.frame(i+1)
            await until(self.session.picture.empty)
            if active:
                frame = await self.wait_for("session.output_video.delta")
                self.assertTrue(client_media._jpeg(frame.delta))
        self.assertEqual(self.session.client.connect_async.await_count,1)
        self.assertEqual(len(self.requests),4)

    async def test_local_speech_retires_reply_waiting_for_view(self):
        await self.caller_first(view=True)

    async def test_local_speech_retires_reply_waiting_for_context(self):
        await self.caller_first(view=False)

    async def test_local_speech_retires_admitted_reply_but_keeps_its_usage(self):
        await self.interrupt_generation(recognized=False)

    async def test_replacement_can_finish_before_superseded_usage_arrives(self):
        await self.interrupt_generation(recognized=True)

    async def test_only_a_current_request_failure_can_close_the_call(self):
        await self.start()
        self.replies.append(["The current answer."])
        started, drop, ready, respond = (asyncio.Event() for _ in range(4))
        create = self.text.responses.create

        async def pending(**options):
            if not started.is_set():
                started.set()
                await drop.wait()
                raise TimeoutError()
            ready.set()
            await respond.wait()
            return await create(**options)

        with patch.object(self.text.responses, "create", pending):
            self.live.answer()
            opening = self.live.reply
            await asyncio.wait_for(started.wait(), 2)
            await self.hear()
            await asyncio.wait_for(ready.wait(), 2)
            drop.set()
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(opening, 2)
            self.assertFalse(self.live.closing)
            respond.set()
            await asyncio.wait_for(self.live.reply, 2)
        self.assertEqual([s.sent for s in self.session.speech], [["The current answer."]])
        self.assertEqual((await self.wait_for("response.event")).event["response"]["id"], "response-1")
        self.assertTrue(await self.media_empty())
        with patch.object(self.text.responses, "create", side_effect=TimeoutError):
            await self.hear(key="new")
            await until(lambda: self.live.closing)
        self.assertEqual((await self.wait_for("session.closed")).reason, "connection_lost")

    async def test_retired_action_cannot_fail_validation_on_the_next_turn(self):
        await self.start()
        self.replies.extend([[dict(tool(), name="unavailable")], ["Current."], [dict(tool(), name="unavailable")]])
        self.live.answer()
        await asyncio.wait_for(self.live.reply, 2)
        await self.hear()
        await asyncio.wait_for(self.live.reply, 2)
        settled = []
        grant = NS(context="private", media=MEDIA, api_key="offline", current=Mock(return_value=True),
                   settle=lambda usage, final:settled.extend(usage["responses"]))
        relay = agent_live_sdk._Relay(grant, self.live, None, {"present_steps"}, "session", worker=object())

        async def queued():
            while not self.live.queue.empty():
                yield await self.live.recv()

        await relay._read(queued(), None)
        self.assertEqual([r["id"] for r in settled], ["response-1", "response-2"])
        self.assertEqual([s.sent for s in self.session.speech], [["Current."]])
        self.assertFalse(self.live.calls or relay.pending or relay.seen)
        grant.current.assert_not_called()
        await self.hear(key="next")
        await asyncio.wait_for(self.live.reply, 2)
        with self.assertRaisesRegex(ValueError, "Unexpected Live event"):
            await relay._read(queued(), None)

    async def test_retirement_during_permission_does_not_consume_the_replacement_id(self):
        await self.start()
        self.replies.extend([[tool()], [tool(enabled=False)]])
        self.live.answer()
        await asyncio.wait_for(self.live.reply, 2)
        old = self.live.turn
        relay = agent_live_sdk._Relay(NS(context="private", current=lambda:True),
                                      self.live, None, {"present_steps"}, "session")

        async def replace():
            await self.hear()
            await asyncio.wait_for(self.live.reply, 2)
            return True

        with patch.object(relay, "_permission", replace):
            retired = await relay.delegation(dict(type="response.output_item.done", item=tool()), origin=old)
        self.assertIsNone(retired)
        self.assertFalse(relay.pending or relay.seen)
        self.assertTrue(self.live.tool_current("t0"))
        current = await relay.delegation(dict(type="response.output_item.done", item=tool(enabled=False)),
                                         origin=self.live.turn)
        self.assertEqual(current["item"]["call_id"], "t0")

    async def test_queued_receipts_do_not_interrupt_a_new_tool(self):
        settled = []
        grant = NS(context="private", settle=lambda usage, final:settled.extend(usage["responses"]))
        relay = agent_live_sdk._Relay(grant, self.live, None, {"studio_native"}, "session", worker=object())
        for status in ("failed", "incomplete"):
            await self.live._event("response."+status, origin_turn=self.live.turn, response=dict(id=status, usage=dict(input_tokens=7)))
        self.live._cancel()
        relay._native_call = "current"
        native = relay._native_task = asyncio.create_task(asyncio.Event().wait())

        async def queued():
            while not self.live.queue.empty():
                yield await self.live.recv()

        try:
            await relay._read(queued(), None)
            self.assertFalse(native.done())
            self.assertEqual([(r["id"], r["inputs"]) for r in settled],
                             [("failed", 7), ("incomplete", 7)])
            await self.live._event("response.failed", origin_turn=self.live.turn, response=dict(id="current"))
            await relay._read(queued(), None)
            self.assertTrue(native.cancelled())
        finally:
            await relay._discard_native()

    async def interrupt_generation(self, *, recognized):
        await self.start()
        self.replies.extend([["Opening.", tool()], ["Next answer."]])
        admitted, release = asyncio.Event(), asyncio.Event()
        create = self.text.responses.create

        async def delayed(**options):
            stream = await create(**options)
            if not admitted.is_set():
                admitted.set()
                await release.wait()
            return stream

        with patch.object(self.text.responses, "create", delayed):
            self.live.answer()
            opening = self.live.reply
            try:
                await asyncio.wait_for(admitted.wait(), 2)
                with patch.object(self.live.near.detector, "is_speech", return_value=True):
                    for _ in range(2):
                        await self.live.input(b"\x00\x23" * 480)
                self.assertIsNotNone(self.live.onset)
                self.assertIsNone(self.live.heard)
                if recognized:
                    await self.hear("My question.")
                    await asyncio.wait_for(self.live.reply, 2)
            finally:
                release.set()
            await asyncio.wait_for(opening, 2)

        if not recognized:
            self.assertFalse(self.session.speech)
            await self.hear("My question.")
            await asyncio.wait_for(self.live.reply, 2)
        self.assertFalse(self.live.calls)
        receipts = [(await self.wait_for("response.event")).event["response"] for _ in range(2)]
        self.assertEqual({row["id"]:row["usage"]["input_tokens"] for row in receipts},
                         {"response-1":84, "response-2":84})
        self.assertEqual([stream.sent for stream in self.session.speech], [["Next answer."]])
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("Opening.", str(self.live.history))

    async def caller_first(self, *, view):
        import numpy
        started, release = Event(), Event()

        def wait():
            started.set()
            return release.wait(3)

        async def picture():
            if view:
                await asyncio.to_thread(wait)

        def context(query, ids):
            if not view:
                wait()
            return "", set(), lambda:("",set())

        self.live.speaker = NS(view=picture)
        self.live.private_input_context = context
        await self.start()
        self.replies.extend([["The answer."], ["Unexpected second request."]])
        self.live.answer()
        opening = self.live.reply
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            # Two 20 ms microphone frames arrive before Anam's speech callback.
            pcm = (numpy.sin(numpy.arange(960)*.061) * 13000).astype("<i2").tobytes()
            for frame in (pcm[:960], pcm[960:]):
                await self.live.input(frame)
                self.assertEqual(self.session.mic.get_nowait()[0], frame)
            self.assertIsNotNone(self.live.onset)
            self.assertIsNone(self.live.heard)
        finally:
            release.set()
        await until(opening.done)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.session.speech)
        self.session.interrupt.assert_not_called()
        await self.hear("My question.")
        # Recognition can complete before the local VAD releases its tail.
        # A trailing quiet packet is not a second caller turn.
        response = self.live.reply
        await self.live.input(bytes(960))
        await until(response.done)
        self.assertFalse(response.cancelled())
        await self.wait_for("response.event")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0]["input"], [dict(role="user",content="My question.")])
        self.assertEqual([s.sent for s in self.session.speech], [["The answer."]])

    async def test_interrupt_retires_a_tool_waiting_for_context(self):
        await self.start()
        started, release = Event(), Event()
        def context(query, seen):
            started.set()
            release.wait(5)
            return ""

        grant = NS(api_key="synthetic", context="private", media=MEDIA, current=lambda:True,
                   live_context=context, live_tool=Mock(), settle=Mock())
        relay = agent_live_sdk._Relay(grant, self.live, asyncio.Queue().put, {"present_steps"},
                                     self.session.session_id, worker=object())
        self.replies.extend([[tool()], ["Okay."]])
        refresh = asyncio.create_task(relay.refresh_context())
        reader = asyncio.create_task(relay.outgoing())
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            self.live.answer()
            await until(lambda:"t0" in relay.pending)
            await self.hear("Leave it off.")
            await until(lambda:len(self.requests) == 2)
            release.set()
            await refresh
            await until(lambda:"t0" not in relay.pending)
            grant.live_tool.assert_not_called()
            self.assertNotIn("t0", self.live.calls)
            self.assertFalse(self.live.camera)
            self.assertFalse(reader.done())
        finally:
            release.set()
            reader.cancel()
            refresh.cancel()
            await asyncio.gather(reader, refresh, return_exceptions=True)

    async def test_reused_id_cannot_revive_a_queued_camera_request(self):
        await self.camera_replacement(queued=True)

    async def test_reused_id_cannot_reassign_an_admitted_camera_result(self):
        await self.camera_replacement(queued=False)

    async def camera_replacement(self, *, queued):
        await self.start()
        entered, release = Event(), Event()
        actions = []

        def apply(name, call, arguments):
            actions.append((call, json.loads(json.loads(arguments)["deck"])["camera"]))
            entered.set()
            self.assertTrue(release.wait(3))
            return dict(result=dict(visual="camera", visual_order=len(actions)), agent_camera_id=call)

        grant = NS(api_key="synthetic", context="private", media=MEDIA, current=lambda:True,
                   live_tool=apply, settle=Mock())
        displays = asyncio.Queue()
        relay = agent_live_sdk._Relay(grant, self.live, displays.put, {"present_steps"},
                                      self.session.session_id, worker=object())
        self.replies.extend([[tool(enabled=False)], [tool()]])
        if not queued:
            self.replies.append([tool("fresh")])
        self.replies.append(["Done."])
        if queued:
            await relay._serial.acquire()
        reader = asyncio.create_task(relay.outgoing())
        try:
            self.live.answer()
            await until(lambda:"t0" in relay.pending)
            if not queued:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            await self.hear("Change the camera.")
            await self.live.reply
            self.assertTrue(self.live.tool_current("t0"))
            release.set()
            if queued:
                relay._serial.release()
            else:
                await until(lambda:grant.settle.call_count == 2 and not self.live.calls and not relay.pending)
                self.assertEqual(actions, [("t0", False)])
                self.assertFalse(self.live.camera)
                self.assertTrue(displays.empty())
                self.assertEqual(len(self.requests), 2)
                self.assertNotIn("function_call_output", str(self.live.history))
                await self.hear("Please try again.", key="retry")
            await until(lambda:grant.settle.call_count == (3 if queued else 4))
            self.assertEqual(actions, [("t0", True)] if queued else [("t0", False), ("fresh", True)])
            self.assertTrue(self.live.camera)
            self.assertEqual(displays.qsize(), 1)
            self.assertEqual(displays.get_nowait()["agent_camera_id"], "t0" if queued else "fresh")
        finally:
            release.set()
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def test_interrupted_queued_lookup_releases_id_for_another_tool(self):
        await self.replace_queued_lookup(tool(enabled=False))

    async def test_interrupted_queued_lookup_releases_id_for_another_lookup(self):
        await self.replace_queued_lookup(dict(tool(),name="studio_native",arguments='{"choice":"next","arguments":""}'))

    async def replace_queued_lookup(self,replacement):
        await self.start()
        old=dict(tool(),name="studio_native",arguments='{"choice":"catalog","arguments":""}')
        self.replies.extend([[old],[replacement],["Done."]])
        native=NS(choose=Mock(return_value=dict(state="read")),current_results=lambda ids:ids,close=Mock())
        grant=NS(api_key="synthetic",context="private",media=MEDIA,current=lambda:True,settle=Mock(),
                 live_tool=Mock(return_value=dict(result=dict(visual="camera",visual_order=1))))
        relay=agent_live_sdk._Relay(grant,self.live,None,{"present_steps","studio_native"},
                                    self.session.session_id,worker=object(),native=native)
        await relay._serial.acquire()
        reader=asyncio.create_task(relay.outgoing())
        try:
            self.live.answer()
            await until(lambda:relay._native_task is not None)
            first=relay._native_task
            old_turn=self.live.turn
            await self.hear("Change of plan.")
            await self.live.reply
            self.assertNotEqual(old_turn,self.live.turn)
            await until(first.done)
            relay._serial.release()
            await until(lambda:grant.settle.call_count==3)
            if replacement["name"]=="studio_native":
                native.choose.assert_called_once_with("next","t0",None)
                grant.live_tool.assert_not_called()
            else:
                native.choose.assert_not_called()
                grant.live_tool.assert_called_once_with("present_steps","t0",replacement["arguments"])
            self.assertFalse(relay.pending or self.live.calls)
            native.close.assert_not_called()
            self.assertEqual(len(self.requests),3)
        finally:
            reader.cancel()
            await asyncio.gather(reader,return_exceptions=True)

    async def overlapping_native_catalog(self,kind,slots,queued):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        from studio.agent_studio_turn import NativeReader
        await self.start()
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Catalog worker")
        entered,release=Event(),Event()
        observations=[]
        def observe():
            observations.append(True)
            if not queued and len(observations)==1:
                entered.set()
                self.assertTrue(release.wait(4))
            return True
        native=NativeReader(agent,None,dict(steps=2*slots+1),current=lambda db:True,
                            observer=observe,ticket="fixture",snapshot=lambda shared,checks:({},set()))
        self.assertEqual(native.limit,slots)
        grant=NS(api_key="synthetic",context=kind,media=MEDIA,current=lambda:True,settle=Mock(),
                 observer_current=lambda:True)
        relay=agent_live_sdk._Relay(grant,self.live,None,{"studio_native"},
                                    self.session.session_id,worker=object(),native=native)
        for key in ("old","fresh"):
            self.replies.append([dict(tool(key),name="studio_native",
                arguments=json.dumps(dict(choice="catalog",arguments="")))])
        self.replies.append(["Done."])
        queued_lock=queued
        if queued_lock:
            await relay._serial.acquire()
        stream=asyncio.create_task(relay.outgoing())
        try:
            with (patch.object(native,"_menu",side_effect=lambda **kwargs:
                               {} if native.records else {"catalog":dict(studio="catalog")}),
                  patch("studio.agent_apps.Client") as apps):
                fetch=apps.return_value.catalog
                fetch.return_value={"items":[],"next":None}
                self.live.answer()
                await until(lambda:relay._native_task is not None)
                first=relay._native_task
                old_turn=self.live.turn
                if not queued:
                    self.assertTrue(await asyncio.to_thread(entered.wait,2))
                await self.hear("Change of plan. Check the apps again.")
                await self.live.reply
                self.assertNotEqual(old_turn,self.live.turn)
                await until(lambda:first.done() and relay._native_call=="fresh")
                self.assertFalse(native.stopped.is_set())
                self.assertEqual(native.records,[])
                fetch.assert_not_called()
                release.set()
                if queued_lock:
                    relay._serial.release()
                    queued_lock=False
                await until(lambda:grant.settle.call_count==3)
                self.assertFalse(native.stopped.is_set())
                fetch.assert_called_once()
                self.assertEqual([r["call_id"] for r in native.records],["fresh"])
                self.assertEqual(len(observations),1 if queued else 2)
                self.assertFalse(relay.pending or self.live.calls)
                self.assertIn("fresh",self.live.private_tools)
                self.assertNotIn("old",self.live.private_tools)
                self.assertEqual(len(self.requests),3)
        finally:
            release.set()
            if queued_lock:
                relay._serial.release()
            stream.cancel()
            await asyncio.gather(stream,return_exceptions=True)

    async def test_private_native_observing_replacement_1_slot(self):
        await self.overlapping_native_catalog("private",1,False)

    async def test_private_native_queued_replacement_1_slot(self):
        await self.overlapping_native_catalog("private",1,True)

    async def test_private_native_observing_replacement_2_slot(self):
        await self.overlapping_native_catalog("private",2,False)

    async def test_private_native_queued_replacement_2_slot(self):
        await self.overlapping_native_catalog("private",2,True)

    async def test_private_native_observing_replacement_3_slot(self):
        await self.overlapping_native_catalog("private",3,False)

    async def test_private_native_queued_replacement_3_slot(self):
        await self.overlapping_native_catalog("private",3,True)

    async def test_meet_native_observing_replacement_1_slot(self):
        await self.overlapping_native_catalog("meet",1,False)

    async def test_meet_native_queued_replacement_1_slot(self):
        await self.overlapping_native_catalog("meet",1,True)

    async def test_meet_native_observing_replacement_2_slot(self):
        await self.overlapping_native_catalog("meet",2,False)

    async def test_meet_native_queued_replacement_2_slot(self):
        await self.overlapping_native_catalog("meet",2,True)

    async def test_meet_native_observing_replacement_3_slot(self):
        await self.overlapping_native_catalog("meet",3,False)

    async def test_meet_native_queued_replacement_3_slot(self):
        await self.overlapping_native_catalog("meet",3,True)

    async def test_interrupt_after_lookup_preserves_the_reader(self):
        await self.replace_finished_lookup(delivered=False)

    async def test_interrupt_after_lookup_delivery_preserves_the_reader(self):
        await self.replace_finished_lookup(delivered=True)

    async def replace_finished_lookup(self,*,delivered):
        await self.start()
        entered,release,closed=Event(),Event(),Event()
        def pause():
            entered.set()
            self.assertTrue(release.wait(4))
        def current():
            if delivered and "first" in self.live.private_tools and not entered.is_set():
                pause()
            return True
        def check(ids):
            if not delivered and "first" in ids:
                pause()
            return ids
        def choose(choice,call,selection):
            return dict(state="unavailable" if closed.is_set() else "read",title=choice)
        native=NS(choose=Mock(side_effect=choose),current_results=check,close=closed.set)
        grant=NS(api_key="synthetic",context="private",media=MEDIA,current=current,settle=Mock(),
                 observer_current=lambda:True)
        relay=agent_live_sdk._Relay(grant,self.live,None,{"studio_native"},
                                    self.session.session_id,worker=object(),native=native)
        for key in ("first","second"):
            self.replies.append([dict(tool(key),name="studio_native",arguments=json.dumps(dict(choice=key,arguments="")))])
        self.replies.append(["Done."])
        reader=asyncio.create_task(relay.outgoing())
        try:
            self.live.answer()
            self.assertTrue(await asyncio.to_thread(entered.wait,2))
            self.assertEqual("first" in self.live.private_tools,delivered)
            await self.hear("Check another item.")
            await until(lambda:grant.settle.call_count==3)
            self.assertFalse(closed.is_set())
            self.assertEqual([entry.args for entry in native.choose.call_args_list],
                             [("first","first",None),("second","second",None)])
            self.assertIn("second",self.live.private_tools)
            self.assertEqual(len(self.requests),3)
        finally:
            release.set()
            reader.cancel()
            await asyncio.gather(reader,return_exceptions=True)

    async def test_meet_result_must_belong_to_the_turn_that_requested_it(self):
        await self.start()
        self.replies.extend([[tool(enabled=False)], [tool()], ["Unexpected continuation."]])
        grant = NS(api_key="synthetic", context="meet", current=lambda:True)
        relay = agent_live_sdk._Relay(grant, self.live, None, {"present_steps"}, self.session.session_id)
        self.live.answer()
        await self.live.reply
        await relay.delegation(dict(type="response.output_item.done", item=tool(enabled=False)),
                               origin=self.live.turn)
        await self.hear()
        await self.live.reply
        self.assertTrue(self.live.tool_current("t0"))
        # The result arrives before the new request has cleared the queue.
        messages = asyncio.Queue()
        messages.put_nowait(dict(type="response.item.create", item=dict(type="function_call_output",
                            call_id="t0", output='{"visual":"camera","visual_order":1}')))
        messages.put_nowait(dict(type="response.create"))
        messages.put_nowait(dict(type="session.close"))
        await asyncio.wait_for(relay.incoming(messages.get), 2)
        await self.live.reply
        self.assertFalse(self.live.camera)
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(relay.pending or relay.ready)
        self.assertNotIn("function_call_output", str(self.live.history))

    async def test_interruption_before_camera_receipt_cannot_enable_video(self):
        await self.start()
        self.replies.append([tool()])
        await self.hear()
        await until(lambda:self.live.tool_current("t0"))
        await self.session.data("userSpeechStarted")
        result = dict(type="function_call_output", call_id="t0", output='{"visual":"camera","visual_order":1}')
        self.assertIs(await self.live.send(dict(type="response.item.create", item=result)), False)
        self.assertNotIn("t0", self.live.calls)
        self.assertFalse(self.live.camera)
        self.assertNotIn("function_call_output", str(self.live.history))

    async def test_fresh_renderer_request_rechecks_exact_private_tool_result(self):
        await self.start()
        action=dict(tool(),name="studio_native",arguments='{"choice":"catalog","arguments":""}')
        self.replies.extend([[action],["First spoken answer"],["Second spoken answer"]])
        await self.hear("Check the native catalog.")
        await until(lambda:self.live.calls and self.live.reply.done())
        current=True
        checked=[]
        def sources(ids):
            checked.append(set(ids))
            return set(ids) if current else set()
        def context(_query,ids,*,outputs=None):
            self.assertEqual(outputs,{"t0":"Current private native result 42"})
            allowed=sources(ids)
            return "",allowed,lambda:("",allowed if current else set())
        self.live.private_input_context=context
        result=dict(type="response.item.create",item=dict(type="function_call_output",
            call_id="t0",output="Current private native result 42"))
        self.assertIsNot(await self.live.send_current_tool(result),False)
        await self.live.send(dict(type="response.create"))
        await until(lambda:len(self.requests)==2 and self.live.reply.done())
        self.assertIn("Current private native result 42",str(self.requests[1]["input"]))
        current=False
        await self.hear("Another question.",key="second")
        await until(lambda:len(self.requests)==3 and self.live.reply.done())
        self.assertNotIn("Current private native result 42",str(self.requests[2]["input"]))
        self.assertIn("Original private tool result is no longer available.",str(self.requests[2]["input"]))
        self.assertIn("Check the native catalog.",str(self.requests[2]["input"]))
        self.assertEqual(checked,[{"t0"},{"t0"}])

    async def _direct_after_cache(self,discard=False,*,denial=None,refresh=False,route_both=False):
        from tests.test_live_context_private import Context, accounts
        from studio import agent_live, agent_messages, agent_observation_turn as attention, cloud_live_chat
        from unittest.mock import AsyncMock
        f=setup_fixture(self,Context())
        first="The Aspen panel begins at five."
        other="Cedar workshop opens in June."
        event=f.f.dm(first)
        sibling=f.f.dm(other)
        agent_messages.catch_up(f.agent,f.f.team.exchange)
        with f.agent.store() as db:
            items={i["source_id"]:i for i in attention.observations(db,f.agent,["studio_chat"])}
        record=dict(zip(("workspace","reference","member"),items[event]["scope"]))
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",f.agent,f.agent,
                               f.grant._cfg,record,_media_json=json.dumps(MEDIA))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=f.grant.source_snapshot))
        await self.start()
        self.replies.extend([[],[]])
        relay=agent_live_sdk._Relay(grant,self.live,AsyncMock(),set(),self.session.session_id)
        await relay.refresh_context()
        for text in (first,other):
            self.assertIn(text,relay.renderer_context[0])
        direct=dict(type="session.thinking.append",delegation_id=None,
                    content=cloud_live_chat._parts(first,"",owner=True)[0],event_id=f"chat-{event}-end-"+"a"*32)
        frames=[direct]
        if route_both:
            frames.append(dict(direct,event_id=f"chat-{sibling}-end-"+"b"*32,
                               content=cloud_live_chat._parts(other,"",owner=True)[0]))
        with self.assertRaises(StopAsyncIteration):
            await relay.incoming(AsyncMock(side_effect=[*frames,StopAsyncIteration()]))
        if discard:
            f.agent.consume_observations([items[sibling]["id"]],retain=False)
        ident=items[event]["id"]
        if denial=="discard":
            f.agent.consume_observations([ident],retain=False)
        if denial=="corrected":
            f.f.act("message",member_id=f.f.actor,body="Use the new schedule.",supersedes=event)
            agent_messages.catch_up(f.agent,f.f.team.exchange)
        if denial in ("signed","race"):
            def proof(pins,native):
                visible,current=f.grant.source_snapshot(pins,native)
                if denial=="signed":
                    visible.pop(ident,None)
                else:
                    f.agent.consume_observations([ident],retain=False)
                return visible,current
            self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=proof))
        if refresh:
            await relay.refresh_context()
        self.assertFalse(self.requests)
        await self.hear("Any updates?")
        await until(lambda:len(self.requests)==1 and self.live.reply.done())
        self.assertEqual(str(self.requests[0]).count(first),int(not denial))
        self.assertEqual(str(self.requests[0]).count(other),int(not discard))
        self.assertNotIn("_chat_event",str(self.requests[0]))
        if denial:
            return
        updated="The Aspen panel begins at seven."
        f.f.act("message",member_id=f.f.actor,body=updated,supersedes=event)
        await relay.refresh_context()
        await self.hear("What time?",key="second")
        await until(lambda:len(self.requests)==2 and self.live.reply.done())
        self.assertEqual(str(self.requests[1]).count(updated),1)
        self.assertIn("corrected or withdrawn",self.requests[1]["instructions"])

    async def test_direct_history_rechecks_only_packed_sources_before_each_request(self):
        from unittest.mock import AsyncMock
        from studio import agent_live,agent_observation_turn as attention
        from tests.test_agent_recall_identity import ConversationIdentity
        f=setup_fixture(self,ConversationIdentity())
        with f.agent.store() as db:
            seat=agent_live._seat(db,f.agent)
            rows=attention.open_ids(db,f.agent,list(f.exact))
        by_event={row["source_id"]:row["id"] for row in rows}
        denied=set()
        proofs=[]
        def read(pages,native):
            pins={key:stamp for page in pages for key,stamp in page.items()}
            proofs.append(set(pins))
            return {k:v for k,v in pins.items() if k not in denied},set()
        grant=NS(_agent=f.agent,_record=seat,current=lambda db=None:True,
                 context="meet",media=True,api_key="local-fixture",source_snapshot=read)
        await self.start()
        self.replies.extend([[],[],[],[]])
        relay=agent_live_sdk._Relay(grant,self.live,AsyncMock(),set(),"fixture")
        self.live.private_input_context=relay.current_renderer_context
        # These messages have identical text but distinct signed source IDs.
        words=f.events[0]["text"]
        parts=[dict(type="session.thinking.append",delegation_id=None,content=words,
                    event_id=f"chat-{i}-end-"+"a"*32) for i in (1,2,3,4)]
        with self.assertRaises(StopAsyncIteration):
            await relay.incoming(AsyncMock(side_effect=[*parts,StopAsyncIteration()]))
        async def ask():
            await self.hear("What changed?",str(len(self.requests)))
            await self.live.reply
            request=self.requests[-1]
            self.assertNotIn("_chat_",str(request))
            return str(request["input"]).count(words),request["instructions"]
        self.assertEqual((await ask())[0],4)
        denied.add(by_event[1])
        f.agent.consume_observations([by_event[2]],retain=False)
        f.replay([dict(f.events[2],id=5,at=1800000005,text="Updated crate.",supersedes=3)])
        count,notice=await ask()
        self.assertEqual(count,1)
        self.assertEqual(notice.count("corrected or withdrawn"),1)
        for i in (1,2,3):
            self.assertIn(by_event[i],notice)
        self.assertNotIn(by_event[4],notice)
        self.assertEqual(proofs,[set(f.exact),{by_event[1],by_event[4]}])
        self.assertEqual(sum(words in str(group) for group in self.live.history),4)
        # The signed proof can be valid when the local discard races dispatch.
        def withdraw(*args,**kwargs):
            result=relay.current_renderer_context(*args,**kwargs)
            f.agent.consume_observations([by_event[4]],retain=False)
            return result
        self.live.private_input_context=withdraw
        count,notice=await ask()
        self.assertEqual(count,0)
        self.assertIn(f'"unavailable":["{by_event[4]}"]',notice)
        self.live.private_input_context=relay.current_renderer_context
        for _ in range(96):
            await self.live.send(dict(type="session.thinking.append",content="Later update."))
        count,notice=await ask()
        self.assertEqual(count,0)
        self.assertNotIn("corrected or withdrawn",notice)
        self.assertEqual(len(proofs),3)

        # Three visit messages precede their signed history copies.
        # The first arrives during admission. The others leave the window
        # before the next question, one discarded and one still pending.
        self.replies.extend([[],[],[]])
        grant.context_access=lambda *args,**kwargs:True
        frames=[dict(parts[0],event_id=f"chat-{i}-end-"+"b"*32) for i in (6,7,8)]
        with self.assertRaises(StopAsyncIteration):
            await relay.incoming(AsyncMock(side_effect=[*frames,StopAsyncIteration()]))
        self.assertEqual((await ask())[0],3)
        def arrive(*args,**kwargs):
            result=relay.current_renderer_context(*args,**kwargs)
            f.replay([dict(f.events[-1],id=6,at=1800000006)])
            return result
        with patch.object(self.live,"private_input_context",arrive):
            count,notice=await ask()
        with self.subTest(phase="arrival"):
            self.assertEqual(count,2)
            self.assertNotIn("corrected or withdrawn",notice)
        f.replay([dict(f.events[-1],id=7,at=1800000007)])
        scope=[seat[k] for k in ("workspace","reference","member")]
        lost=attention.qualify("studio_chat",7,scope,{})
        f.agent.consume_observations([lost],retain=False)
        for _ in range(self.live.history.maxlen):
            await self.live.send(dict(type="session.thinking.append",content="Later update."))
        count,notice=await ask()
        with self.subTest(phase="eviction"):
            self.assertEqual(count,0)
            self.assertIn(f'"unavailable":["{lost}"]',notice)
            self.assertEqual(len(proofs),3)

    async def test_routed_input_can_precede_history_without_enabling_personal_memory(self):
        from tests.test_live_context_private import Context, accounts
        from studio import agent_live, cloud_live_chat
        from unittest.mock import AsyncMock
        f=setup_fixture(self,Context())
        text="The Orchard presentation starts now."
        key=f.f.dm(text)
        f.agent.memory(enabled=False)
        with f.agent.store() as db:
            record=agent_live._seat(db,f.agent)
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",f.agent,f.agent,
                               f.grant._cfg,record,_media_json=json.dumps(MEDIA))
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        proof=self.enterContext(patch.object(agent_live.Grant,"source_snapshot"))
        await self.start()
        self.replies.append([])
        relay=agent_live_sdk._Relay(grant,self.live,AsyncMock(),set(),self.session.session_id)
        self.live.private_input_context=relay.current_renderer_context
        frame=dict(type="session.thinking.append",delegation_id=None,event_id=f"chat-{key}-end-"+"a"*32,
                   content=cloud_live_chat._parts(text,"",owner=True)[0])
        with self.assertRaises(StopAsyncIteration):
            await relay.incoming(AsyncMock(side_effect=[frame,StopAsyncIteration()]))
        self.assertFalse(self.requests)
        await self.hear("Is there an update?")
        await until(lambda:self.live.reply and self.live.reply.done())
        self.assertEqual(len(self.requests),1)
        self.assertEqual(str(self.requests[0]).count(text),1)
        self.assertNotIn("_chat_event",str(self.requests[0]))
        proof.assert_not_called()

    async def _amendment_before_original(self,order):
        from tests.test_live_context_private import Context, accounts
        from studio import agent_live, agent_messages, cloud_live_chat
        from unittest.mock import AsyncMock
        f=setup_fixture(self,Context())
        first="The orchard workshop is on Tuesday."
        sibling="Park in the east lot."
        key=f.f.dm(first)
        other=f.f.dm(sibling)
        new=f.f.act("message",member_id=f.f.actor,body="The new day is Friday.",supersedes=key)["event_id"]
        page=agent_messages.events(f.agent,f.f.team.exchange,after=key)["events"]
        rows={row["id"]:row for row in page}
        with f.agent.store(write=True) as db:
            seat=agent_live._seat(db,f.agent)
            scope=agent_messages._scope(db)
            agent_messages._store_observations(db,scope,[rows[other]])
        def amend():
            with f.agent.store(write=True) as db:
                agent_messages._store_observations(db,scope,[rows[new]])
                self.assertEqual(agent_messages._amendment(db,scope,key)[0],new)
                self.assertIsNone(db.execute("SELECT 1 FROM arrival_observations WHERE event=?",(key,)).fetchone())
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",f.agent,f.agent,
                               f.grant._cfg,seat,_media_json=json.dumps(MEDIA))
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        def proof(pins,native):
            result=f.grant.source_snapshot(pins,native)
            if order=="during":
                amend()
            return result
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=proof))
        await self.start()
        self.replies.append([])
        relay=agent_live_sdk._Relay(grant,self.live,AsyncMock(),set(),self.session.session_id)
        self.live.private_input_context=relay.current_renderer_context
        frames=[dict(type="session.thinking.append",delegation_id=None,event_id=f"chat-{k}-end-"+"a"*32,
                     content=cloud_live_chat._parts(text,"",owner=True)[0]) for k,text in ((key,first),(other,sibling))]
        with self.assertRaises(StopAsyncIteration):
            await relay.incoming(AsyncMock(side_effect=[*frames,StopAsyncIteration()]))
        if order!="during":
            amend()
        if order=="replay":
            agent_messages.catch_up(f.agent,f.f.team.exchange)
        self.assertFalse(self.requests)
        await self.hear("Is there any news?")
        await until(lambda:self.live.reply and self.live.reply.done())
        self.assertEqual(len(self.requests),1)
        self.assertNotIn(first,str(self.requests[0]))
        self.assertEqual(str(self.requests[0]).count(sibling),1)

    async def test_amendment_only_blocks_an_unseen_original(self):
        await self._amendment_before_original("before")

    async def test_amendment_arrives_during_sibling_read(self):
        await self._amendment_before_original("during")

    async def test_amendment_persists_after_historical_copy_arrives(self):
        await self._amendment_before_original("replay")

    async def test_direct_discard_before_first_prompt(self):
        await self._direct_after_cache(denial="discard")

    async def test_direct_discard_before_refreshed_first_prompt(self):
        await self._direct_after_cache(denial="discard",refresh=True)

    async def test_direct_deny_before_first_prompt(self):
        await self._direct_after_cache(denial="signed")

    async def test_direct_deny_before_refreshed_first_prompt(self):
        await self._direct_after_cache(denial="signed",refresh=True)

    async def test_direct_signed_denial_keeps_other_routed_message(self):
        await self._direct_after_cache(denial="signed",route_both=True)

    async def test_direct_correction_before_first_prompt(self):
        await self._direct_after_cache(denial="corrected",route_both=True)

    async def test_direct_discard_after_first_proof(self):
        await self._direct_after_cache(denial="race")

    async def test_direct_after_cache_keeps_both_messages_once(self):
        await self._direct_after_cache(False)

    async def test_discarded_sibling_cannot_drop_a_direct_frame(self):
        await self._direct_after_cache(True)

    async def test_signed_recall_reopens_source_before_each_fresh_renderer_request(self):
        from tests.test_live_context_private import Context, accounts
        from studio import agent_live, agent_messages
        from unittest.mock import AsyncMock
        f=setup_fixture(self,Context())
        room=f.f.room()
        text="Unique Birch signed source content."
        event=f.f.post(room,text)
        retained="Another Birch source in the private owner DM."
        f.f.dm(retained)
        agent_messages.catch_up(f.agent,f.f.team.exchange)
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",f.agent,f.agent,
                               f.grant._cfg,f.grant._record,_media_json=json.dumps(MEDIA))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        # This conversation uses synthetic call authority, but real signed
        # source selection. Reuse Context's matching composite-proof adapter.
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=f.grant.source_snapshot))
        args=json.dumps(dict(query="Birch",cursor="",open=[]))
        raw=grant.local_recall(args)
        self.assertIn(text,str(raw))
        self.assertIn(retained,str(raw))
        self.assertEqual(grant.current_recall(raw["result"],raw["pins"],raw["shared"]),raw["result"])
        await self.start()
        self.replies.extend([[dict(tool(),name="local_recall",arguments=args)],["I checked Birch."],[],[],[]])
        browser=AsyncMock()
        relay=agent_live_sdk._Relay(grant,self.live,browser,{"local_recall"},self.session.session_id,
                                   worker=NS(output_pcm=AsyncMock()))
        self.live.private_input_context=relay.current_renderer_context
        task=asyncio.create_task(relay.outgoing())
        async def stop():
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.addAsyncCleanup(stop)
        async def request_count(count):
            await until(lambda:task.done() or len(self.requests)==count and self.live.reply.done())
            if task.done(): await task
        await self.hear("Check Birch.")
        await request_count(2)
        self.assertIn(text,str(self.requests[1]["input"]))
        self.assertNotIn(text,str(relay.recall_results))
        # Renderer-emitted prior speech remains private call history even
        # when an original tool page is later discarded.
        self.session.tone()
        await until(lambda:self.live.said)
        await self.session.words("spoken","I checked Birch.",role="persona")
        self.session.tone(25,silent=True)
        await until(lambda:any(row.get("role")=="assistant" for group in self.live.history for row in group))
        await self.hear("What else?",key="second")
        await request_count(3)
        self.assertIn(text,str(self.requests[2]["input"]))
        # Losing the group prevents a fresh read. The local copy already
        # consulted in this conversation is still available on the next turn.
        f.f.act("remove_group",members=[f.f.actor],group_id=room,revision=1)
        self.assertEqual(agent_messages.event_stamps(f.agent,f.f.team.exchange,[event]),{})
        current=grant.current_recall(raw["result"],raw["pins"],raw["shared"])
        self.assertEqual(current,raw["result"])
        await self.hear("A new question.",key="third")
        await request_count(4)
        self.assertIn(text,str(self.requests[3]["input"]))
        self.assertIn(retained,str(self.requests[3]["input"]))
        # Discarding a source on this worker invalidates the old tool page.
        key,=(i["id"] for i in current["items"] if i["audience"]=="group")
        f.agent.consume_observations([key],retain=False)
        await self.hear("Check once more.",key="fourth")
        await request_count(5)
        self.assertNotIn(text,str(self.requests[4]["input"]))
        self.assertNotIn(retained,str(self.requests[4]["input"]))
        # The exact still-current source remains independently available;
        # withholding an old raw result does not delete any valid observation.
        self.assertIn(retained,str(grant.current_recall(raw["result"],raw["pins"],raw["shared"])))
        self.assertIn("Check Birch.",str(self.requests[4]["input"]))
        self.assertIn("I checked Birch.",str(self.requests[4]["input"]))
        self.assertIn("Original private tool result is no longer available.",str(self.requests[4]["input"]))
        self.assertNotIn(text,str(browser.await_args_list))
        self.assertEqual(len(self.requests),5)

    async def test_optional_private_tool_result_cannot_cross_interrupted_turn(self):
        await self.start()
        action=dict(tool(),name="studio_native",arguments='{"choice":"catalog","arguments":""}')
        self.replies.extend([[action],["New utterance"]])
        await self.hear("Check the native catalog.")
        await until(lambda: self.live.calls and self.live.reply.done())
        self.assertTrue(self.live.tool_current("t0"))
        await self.session.data("userSpeechStarted")
        self.assertFalse(self.live.tool_current("t0"))
        result=dict(type="response.item.create",item=dict(type="function_call_output",
            call_id="t0",output="Old private native result"))
        self.assertIs(await self.live.send_current_tool(result),False)
        self.assertNotIn("t0",self.live.calls)
        self.assertNotIn("Old private native result",str(self.live.history))
        await self.session.data("userSpeechEnded")
        await self.session.words("second","Different question.")
        await until(lambda:len(self.requests)==2)
        self.assertNotIn("Old private native result",str(self.requests))

    async def test_relay_orders_usage_before_tool_and_rejects_unrequested_results(self):
        await self.start()
        outputs = asyncio.Queue()
        requests = asyncio.Queue()
        grant = NS(api_key="not-in-frames",current=lambda:True,context="meet",media=MEDIA,settle=Mock())
        relay = agent_live_sdk._Relay(grant,self.live,outputs.put,{"present_steps"},self.session.session_id)
        self.replies.extend([[tool()],["Continuing by audio."]])
        async with asyncio.timeout(5):
            runner = asyncio.create_task(relay.pump(requests.get))
            try:
                await self.hear()
                self.assertEqual((await outputs.get())["type"],"session.input_transcript.delta")
                while (await outputs.get()).get("event",{}).get("type")!="response.output_item.done":
                    pass
                grant.settle.assert_called_once()
                await requests.put(dict(type="response.item.create",item=dict(type="function_call_output",
                    call_id="t0",output='{"error":"Unavailable"}')))
                await requests.put(dict(type="response.create"))
                await until(lambda: len(self.requests)==2)
                self.assertFalse(self.live.camera)
                await requests.put(dict(type="session.close"))
                await runner
                self.assertTrue(relay.draining)
            finally:
                runner.cancel()
                await asyncio.gather(runner,return_exceptions=True)

    async def test_final_duration_is_bound_to_the_session_after_close(self):
        await self.start()
        sid=self.session.session_id
        async def close():
            self.session.session_id=None  # Anam SDK clears session info at local teardown.
        self.session.client.close.side_effect=close
        self.live.duration=Mock(return_value=56)
        await self.live.send(dict(type="session.close"))
        self.session.client.close.assert_awaited_once()
        self.live.duration.assert_called_once_with(sid)
        terminal=await self.media_recv()
        self.assertEqual((terminal.session.id,terminal.usage.seconds,terminal.local_terminal),(sid,56,True))
        await self.live.close()
        self.session.client.close.assert_awaited_once()

    async def test_local_close_without_exact_provider_receipt_is_uncertain(self):
        await self.start()
        sid=self.session.session_id
        async def close():
            self.session.session_id=None
        self.session.client.close.side_effect=close
        self.live.duration=Mock(return_value=None)
        await self.live.send(dict(type="session.close"))
        terminal=await self.media_recv()
        self.assertEqual(terminal.session.id,sid)
        self.assertFalse(terminal.local_terminal)
        self.assertFalse(hasattr(terminal,"usage"))
        self.live.duration.assert_called_once_with(sid)

    async def test_late_whole_utterance_does_not_use_new_audio(self):
        await self.start()
        self.replies.extend([["First."],["Second."]])
        for i in range(2):
            await self.hear("Which?",str(i))
            await self.wait_for("response.event")
            self.session.tone()
            await until(lambda:self.live.said)
        for i, value in enumerate(("First.","Second.")):
            await self.session.words(str(i),value,role="persona",
                                     utterance_id=self.session.speech[i].correlation_id)
        self.session.tone(25, silent=True)
        self.assertEqual((await self.wait_for("session.output_draft.delta")).delta,"Second.")

    async def test_uncorrelated_final_message_cannot_claim_the_next_answer(self):
        await self.start()
        self.replies.extend([["old"],["new", " answer"]])
        for key in ("before","after"):
            await self.hear("Which?", key)
            await self.wait_for("response.event")
        self.session.tone()
        await until(lambda:self.live.said)
        await self.session.words("stale","old",role="persona")
        await self.session.words("actual","new answer",role="persona")
        self.session.tone(25, silent=True)
        self.assertEqual((await self.wait_for("session.output_draft.delta")).delta,"new answer")
        self.assertNotIn("old",str(self.live.history))

    async def test_final_label_ahead_of_sound_waits_for_media(self):
        await self.start()
        self.replies.append(["Ready."])
        await self.hear()
        await self.wait_for("response.event")
        await self.session.words("reply","Ready.",role="persona",
                                 utterance_id=self.session.speech[0].correlation_id)
        self.assertNotIn("Ready.",str(self.live.history))
        fragment=await self.live.recv()
        provider=await self.live.recv()
        self.assertEqual((fragment.type,fragment.delta,fragment.start_ms,fragment.end_ms),
                         (agent_call_memory.OUTPUT_PARTIAL,"Ready.",0,0))
        self.assertEqual((provider.type,provider.delta,provider.start_ms,provider.end_ms),
                         (agent_call_memory.OUTPUT_PROVIDER,"Ready.",0,0))
        self.assertEqual(fragment.event_id,provider.event_id)
        self.session.tone(7)
        await until(lambda:self.live.said and self.session.sound.empty())
        self.session.tone(25, silent=True)
        await until(lambda:self.live.caption is None)
        await self.session.data("userSpeechStarted")
        await self.session.data("userSpeechEnded")
        self.replies.append([])
        await self.session.words("follow-up", "Thanks.")
        delivered=await self.wait_for("session.output_draft.delta")
        self.assertEqual(delivered.delta,"Ready.")
        self.assertEqual(delivered.event_id,provider.event_id)
        self.assertGreater(delivered.end_ms-delivered.start_ms,20)

    async def test_label_position_does_not_cut_audio_or_shorten_the_recorded_interval(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        frames = [bytes([i])*960 for i in range(1, 8)]
        for split in range(len(frames)+1):
            with self.subTest(split=split):
                text = f"Reply {split}"
                self.replies.append([text])
                await self.hear(key=f"ask-{split}")
                await self.wait_for("response.event")
                identity = {} if split % 2 else dict(utterance_id=self.session.speech[-1].correlation_id)
                for i in range(len(frames)+1):
                    if split == i:
                        await self.session.words(f"answer-{split}", text, role="persona", **identity)
                    if i < len(frames):
                        self.session.sound.put_nowait((frames[i], split + i*.02))
                        await until(self.session.sound.empty)
                for expected in frames:
                    packet = await self.media_recv()
                    self.assertEqual(packet.type, "session.output_audio.delta")
                    self.assertEqual(b64decode(packet.delta), expected)
                self.quiet_track(split + len(frames)*.02)
                caption = await self.wait_for("session.output_draft.delta")
                self.assertEqual(caption.delta, text)
                self.assertEqual(caption.end_ms - caption.start_ms, 20*len(frames))
                self.assertTrue(await self.media_empty())
                await self.session.data("userSpeechStarted")
                await self.session.data("userSpeechEnded")
                self.replies.append([])
                await self.session.words(f"next-{split}", "Go on.")
                self.assertEqual((await self.media_recv()).delta, "Go on.")
                self.assertEqual((await self.media_recv()).type, "response.event")
                self.assertTrue(await self.media_empty())

    async def test_later_media_survives_caption_settlement_until_explicit_interruption(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        self.replies.append(["A reply"])
        await self.hear()
        await self.wait_for("response.event")
        talk = self.session.speech[-1].correlation_id
        self.session.sound.put_nowait((b"x"*960, 0))
        await self.wait_for("session.output_audio.delta")
        await self.session.words("id", "A reply", role="persona", utterance_id=talk)
        self.quiet_track(.02)
        await self.wait_for("session.output_draft.delta")
        self.session.sound.put_nowait((b"y"*960, .5))
        self.assertEqual(b64decode((await self.wait_for("session.output_audio.delta")).delta), b"y"*960)
        await self.live._interrupted(talk)
        self.session.sound.put_nowait((b"z"*960, .52))
        await until(self.session.sound.empty)
        self.assertTrue(await self.media_empty())
        self.assertEqual(sum(batch[0]["role"] == "assistant" for batch in self.live.history), 1)

    async def test_new_mic_activity_after_silence_preserves_the_finished_reply(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        self.replies.append(["All done"])
        await self.hear()
        await self.wait_for("response.event")
        self.session.sound.put_nowait((b"x"*960, 0))
        await self.wait_for("session.output_audio.delta")
        await self.session.words("finished", "All done", role="persona")
        self.quiet_track(.02)
        await until(self.session.sound.empty)
        await until(lambda:self.live.caption is None)
        with patch.object(self.live.near, "active", return_value=True):
            await self.live.input(b"m"*960)
        self.session.interrupt.assert_not_called()
        self.assertEqual((await self.wait_for("session.output_draft.delta")).delta, "All done")
        self.assertIsNone(self.live.playback)

    def history_drafts(self):
        return [r["content"] for group in self.live.history for r in group if r.get("role") == "assistant"]

    def request_drafts(self):
        return [r["content"] for r in self.requests[-1]["input"] if r.get("role") == "assistant"]

    async def test_cut_off_speech_is_a_draft_in_the_next_request_in_either_event_order(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        for i, order in enumerate(("before", "after", "unsent", "stale")):
            with self.subTest(order=order):
                text = f"Reply {i}"
                self.replies.extend([[text], []])
                await self.hear(key=f"q-{i}")
                await self.wait_for("response.event")
                talk = self.session.speech[-1].correlation_id
                await self.session.words(f"early-{i}", text, role="persona", utterance_id=talk)
                self.session.sound.put_nowait((b"x"*960, i))
                await self.wait_for("session.output_audio.delta")
                interrupt = self.session.client._handle_talk_stream_interrupted
                if order == "before":
                    await interrupt(talk)
                elif order == "stale":
                    await interrupt("other")
                    self.quiet_track(i+.02)
                    await until(lambda:self.live.caption is None)
                await self.session.data("userSpeechStarted")
                if order == "after":
                    await interrupt(talk)
                elif order == "unsent":
                    self.session.sound.put_nowait((b"y"*960, i+.02))
                    await until(self.session.sound.empty)
                await self.session.data("userSpeechEnded")
                await self.session.words(f"again-{i}", "Can you repeat that?")
                captions = []
                while (event := await self.media_recv()).type != "response.event":
                    self.assertNotEqual(event.type, "session.closed")
                    if event.type == "session.output_draft.delta":
                        captions.append(event.delta)
                expected = [text] if order == "stale" else []
                self.assertEqual(captions, expected)
                self.assertEqual(self.request_drafts(), [client_live.voice_draft(f"Reply {n}") for n in range(i + 1)])

    async def test_missing_packets_and_timestamp_jumps_are_not_silence(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        self.replies.extend([["In progress."], []])
        await self.hear()
        await self.wait_for("response.event")
        key = self.session.speech[-1].correlation_id
        self.session.sound.put_nowait((b"x"*960, 0))
        await self.wait_for("session.output_audio.delta")
        await self.session.words("early", "In progress.", role="persona", utterance_id=key)
        await asyncio.sleep(.35)
        self.assertTrue(await self.media_empty())
        self.quiet_track(1, count=6)
        self.session.sound.put_nowait((b"y"*960, 1.12))
        self.quiet_track(2, count=6)
        await until(self.session.sound.empty)
        await self.hear("Please stop.", "second")
        await self.wait_for("response.event")
        self.assertEqual(self.request_drafts(), [client_live.voice_draft("In progress.")])

    async def test_unsettled_speech_cannot_be_confirmed_by_the_next_request(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        for i, onset in enumerate(("mic", "service", "recognition")):
            with self.subTest(onset=onset):
                self.replies.extend([["Partly played."], []])
                await self.hear(key=f"ask-{i}")
                await self.wait_for("response.event")
                key = self.session.speech[-1].correlation_id
                self.session.sound.put_nowait((b"x"*960, i))
                await self.wait_for("session.output_audio.delta")
                await self.session.words(f"part-{i}", "Partly played.", role="persona", utterance_id=key)
                if onset == "mic":
                    with patch.object(self.live.near, "active", return_value=True):
                        await self.live.input(b"m"*960)
                    await asyncio.sleep(.3)
                elif onset == "service":
                    await self.session.data("userSpeechStarted")
                    await self.session.data("userSpeechEnded")
                await self.session.words(f"correction-{i}", "Go back.")
                self.assertEqual((await self.media_recv()).type, agent_call_memory.INPUT_COMPLETE)
                await self.wait_for("response.event")
                await self.session.client._handle_talk_stream_interrupted(key)
                expected = [client_live.voice_draft("Partly played.")] * (i + 1)
                self.assertEqual(self.history_drafts(), expected)
                self.assertEqual(self.request_drafts(), expected)

    async def test_draft_survives_interruption_but_next_request_waits_for_the_caller(self):
        self.enterContext(patch.object(agent_anam, "pcm", lambda track: track))
        self.enterContext(patch.object(self.live.far, "active", side_effect=any))
        await self.start()
        for i, order in enumerate(("caller talking", "caller finished", "withheld audio", "short interruption",
                                   "awaiting recognition", "unplayed tail")):
            with self.subTest(order=order):
                self.replies.extend([["Interrupted."], []])
                await self.hear(key=f"question-{i}")
                await self.wait_for("response.event")
                key = self.session.speech[-1].correlation_id
                self.session.sound.put_nowait((b"x"*960, i))
                await self.wait_for("session.output_audio.delta")
                await self.session.words(f"possible-{i}", "Interrupted.", role="persona", utterance_id=key)
                await self.session.data("userSpeechStarted")
                expected = [client_live.voice_draft("Interrupted.")] * (i + 1)
                if order in ("awaiting recognition", "unplayed tail"):
                    await self.session.data("userSpeechEnded")
                    await asyncio.sleep(.5)
                    self.assertTrue(await self.media_empty())
                    self.assertEqual(self.history_drafts(), expected)
                    if order == "unplayed tail":
                        self.session.sound.put_nowait((b"y"*960, i+.02))
                        await until(self.session.sound.empty)
                    else:
                        await self.session.client._handle_talk_stream_interrupted(key)
                    await self.session.words(f"clarify-{i}", "Hold on.")
                elif order in ("caller finished", "short interruption"):
                    if order == "short interruption":
                        await asyncio.sleep(.13)
                    await self.session.data("userSpeechEnded")
                    final = asyncio.create_task(self.session.words(f"short-{i}", "Wait."))
                    await asyncio.sleep(.12 if order == "short interruption" else 0)
                    await self.session.client._handle_talk_stream_interrupted(key)
                    await final
                else:
                    await asyncio.sleep(.25)
                    self.assertTrue(await self.media_empty())
                    if order == "withheld audio":
                        self.session.sound.put_nowait((b"y"*960, i+.02))
                        await until(self.session.sound.empty)
                    else:
                        await self.session.client._handle_talk_stream_interrupted(key)
                    await self.session.data("userSpeechEnded")
                    await self.session.words(f"correction-{i}", "Stop.")
                self.assertEqual((await self.media_recv()).type, agent_call_memory.INPUT_COMPLETE)
                await self.wait_for("response.event")
                self.assertEqual(self.request_drafts(), expected)
                self.assertEqual(self.history_drafts(), expected)

    async def test_wrong_binding_does_not_contact_either_provider(self):
        config=profile()
        config["audio"]["output"]["voice"]=client_live.media_id(dict(MEDIA,voice_id="replacement"))
        with self.assertRaises(ValueError):
            await self.live.send(dict(type="session.start",session=config))
        self.session.client.connect_async.assert_not_called()
        self.assertFalse(self.requests)

    async def test_close_suppresses_late_speech_and_has_no_invented_invoice(self):
        await self.start()
        await self.live.send(dict(type="session.close"))
        await self.session.words("gone","One last thing")
        event=await self.media_recv()
        self.assertEqual((event.type,event.reason),("session.closed","close_requested"))
        self.assertFalse(hasattr(event,"usage"))
        self.assertFalse(self.requests)
