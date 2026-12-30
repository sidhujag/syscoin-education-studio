"""Exercise the actual next text request with offline speaker and model transports."""
import unittest

from studio import agent_anam, agent_call_memory, client_live
from tests.anam_local import MEDIA, Session, profile, text_client
from tests.test_agent_anam import AVAILABLE


@unittest.skipUnless(AVAILABLE, "Install the optional call media dependencies")
class InterruptedHistory(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = Session()
        self.replies, self.requests = [], []
        text = await self.enterAsyncContext(text_client(self.replies, self.requests))
        self.live = agent_anam.Conversation(text, self.session.client, MEDIA)
        self.addAsyncCleanup(self.live.close)
        await self.live.send(dict(type="session.start", session=profile()))
        self.assertEqual((await self.event()).type, "session.started")

    async def event(self):
        self.assertFalse(self.live.queue.empty())
        return await self.live.recv()

    async def ask(self, question, response):
        self.replies.append(response)
        await self.session.data("userSpeechStarted")
        await self.session.data("userSpeechEnded")
        await self.session.words(str(len(self.requests)), question)
        await self.live.reply
        self.assertEqual((await self.event()).type, agent_call_memory.INPUT_COMPLETE)
        self.assertEqual((await self.event()).type, "response.event")

    async def test_next_request_includes_only_the_captured_prefix_once(self):
        question = "When is the workshop?"
        repeat = "Sorry, what did you just say?"
        prefix = "The Magnolia workshop"
        await self.ask(question, [prefix, " starts at six."])
        talk = self.session.speech[0].correlation_id
        await self.session.data("speechText", message_id="answer", role="persona",
            content=prefix, content_index=0, end_of_speech=False, utterance_id=talk)
        partial = await self.event()
        await self.session.data("userSpeechStarted")
        interrupted = await self.event()
        self.assertEqual((partial.type, interrupted.type),
                         (agent_call_memory.OUTPUT_PARTIAL, agent_call_memory.OUTPUT_INTERRUPTED))
        self.assertEqual((partial.delta, interrupted.delta), (prefix, prefix))
        self.assertEqual(partial.event_id, interrupted.event_id)
        await self.session.client._handle_talk_stream_interrupted(talk)
        await self.session.data("userSpeechEnded")
        self.replies.append([])
        await self.session.words("repeat", repeat)
        await self.live.reply
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[1]["input"], [
            dict(role="user", content=question),
            dict(role="assistant", content=client_live.voice_draft(prefix)),
            dict(role="user", content=repeat)])
        self.assertNotIn("starts at six", str(self.requests[1]))
        self.assertEqual(len(self.session.speech), 1)

    async def test_cancelled_partial_id_cannot_be_reused_on_another_turn(self):
        await self.ask("Tell me more.", ["[warm] At the lake [curious] on Friday."])
        await self.session.data("speechText", message_id="part", role="persona",
            content="[warm] At the lake [cu", content_index=0, end_of_speech=False,
            utterance_id=self.session.speech[0].correlation_id)
        self.assertEqual((await self.event()).type, agent_call_memory.OUTPUT_PARTIAL)
        await self.session.client._handle_talk_stream_interrupted(self.session.speech[0].correlation_id)
        cut = await self.event()
        self.assertEqual((cut.type, cut.delta), (agent_call_memory.OUTPUT_INTERRUPTED, "At the lake"))
        await self.ask("Where?", ["Somewhere else."])
        await self.session.data("speechText", message_id="part", role="persona",
            content="Old fragment", content_index=0, end_of_speech=False, interrupted=True,
            utterance_id=self.session.speech[1].correlation_id)
        self.assertTrue(self.live.queue.empty())
        self.assertIs(self.live.stream, self.session.speech[1])
        await self.ask("Go on.", [])
        self.assertEqual([row["content"] for row in self.requests[-1]["input"] if row["role"] == "assistant"],
                         [client_live.voice_draft("At the lake")])

    async def test_old_or_unidentified_interruption_cannot_supply_a_new_draft(self):
        await self.ask("First question", ["Same words."])
        old = self.session.speech[0].correlation_id
        await self.ask("Another question", ["Same words."])
        await self.session.words("late", "Same words.", role="persona",
                                 utterance_id=old, interrupted=True)
        # A legacy echo may be genuine text without identifying this turn.
        await self.session.words("legacy", "Same words.", role="persona", interrupted=True)
        self.assertEqual((await self.event()).type, agent_call_memory.OUTPUT_INTERRUPTED)
        await self.ask("Please continue", [])
        self.assertEqual([row["role"] for row in self.requests[-1]["input"]], ["user"] * 3)
        self.assertNotIn("Same words.", str(self.requests[-1]))
