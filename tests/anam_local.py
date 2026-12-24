"""Offline Anam test doubles. Exercise installed SDK events and real media formats."""
import asyncio
from fractions import Fraction
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

MEDIA = dict(avatar_id="example-face", voice_id="example-voice", avatar_model="cara-4.1-express")


def profile():
    from studio import client_live
    return dict(model="anam", instructions="A private preference", input=[],
                delegation=dict(responses=dict(model="test-text", tools=[], instructions="Call guidance",
                                              parallel_tool_calls=False, reasoning=dict(effort="low"))),
                audio=dict(output=dict(voice=client_live.media_id(MEDIA))))


class Talk:
    def __init__(self, correlation_id):
        self.correlation_id = correlation_id
        self.is_active = True
        self.sent = []
        self.done = asyncio.Event()

    async def send(self, text, *, utterance_id=None):
        assert utterance_id == (None if self.sent else self.correlation_id)
        self.sent.append(text)

    async def end(self):
        self.is_active = False
        self.done.set()


class Session:
    def __init__(self):
        import anam
        self.client = anam.AnamClient(api_key="synthetic", persona_config=anam.PersonaConfig(
            **MEDIA, llm_id="CUSTOMER_CLIENT_V1"))
        self.client.connect_async = AsyncMock(side_effect=self.connect)
        self.client.close = AsyncMock()
        self.session_id = "test-session"
        self.sound, self.picture = asyncio.Queue(), asyncio.Queue()
        self.interrupt = AsyncMock()
        self.speech = []
        self.sent = asyncio.Queue()
        self.mic = asyncio.Queue()
        self.position = 0

    async def connect(self, options):
        import anam
        await self.client._emit(anam.AnamEvent.SESSION_READY)
        return self

    async def data(self, name, **payload):
        await self.client._handle_data_message(dict(messageType=name, data=payload))

    async def words(self, key, value, role="user", **kwargs):
        await self.data("speechText", message_id=key, role=role, content=value,
                        content_index=0, end_of_speech=True, **kwargs)

    def create_talk_stream(self, correlation_id):
        talk = Talk(correlation_id)
        self.speech.append(talk)
        self.sent.put_nowait(talk)
        return talk

    def send_user_audio(self, data, **kwargs):
        self.mic.put_nowait((data, kwargs))

    async def audio_frames(self):
        while True:
            yield await self.sound.get()

    async def video_frames(self):
        while True:
            yield await self.picture.get()

    def tone(self, count=4, *, silent=False):
        import av
        import numpy
        for i in range(count):
            tone = numpy.zeros(960) if silent else numpy.sin(numpy.arange(self.position, self.position+960) * .061)
            frame = av.AudioFrame.from_ndarray((tone*13000).astype("<i2").reshape(1,-1),
                                              format="s16", layout="mono")
            frame.sample_rate = 48000
            frame.pts, frame.time_base = self.position, Fraction(1, 48000)
            self.position += 960
            self.sound.put_nowait(frame)

    def frame(self, i=0):
        import av
        import numpy
        frame = av.VideoFrame.from_ndarray(numpy.full((180, 320, 3), 128, dtype="uint8"), format="rgb24")
        frame.pts, frame.time_base = i*3600, Fraction(1, 90000)
        self.picture.put_nowait(frame)


def text_client(replies, requests):
    """Only the local mock transport ever sees these synthetic requests."""
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
    import httpx2

    def handler(request):
        requests.append(json.loads(request.content))
        chunks = []
        def emit(kind, **data):
            row = dict(type=kind, sequence_number=len(chunks), **data)
            chunks.append(f"event: {kind}\ndata: {json.dumps(row)}\n\n")
        for item in replies.pop(0):
            if isinstance(item, str):
                emit("response.output_text.delta", delta=item, content_index=0,
                     item_id="itm", output_index=0, logprobs=[])
            else:
                emit("response.output_item.done", item=item, output_index=0)
        usage = dict(input_tokens=84, output_tokens=6, input_tokens_details=dict(cached_tokens=0),
                     output_tokens_details=dict(reasoning_tokens=0), total_tokens=90)
        emit("response.completed", response=dict(id=f"response-{len(requests)}", usage=usage,
                                                 status="completed", output=[]))
        return httpx2.Response(200, headers={"content-type":"text/event-stream"}, text="".join(chunks))

    return AsyncOpenAI(api_key="test-text-only", base_url="https://example.invalid/v1", max_retries=0,
                       http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)))


def tool(identifier="t0", enabled=True):
    return dict(type="function_call", id="fn", name="present_steps", status="completed",
                call_id=identifier, arguments=json.dumps(dict(deck=json.dumps(dict(camera=enabled)))))


async def until(function, duration=3):
    async with asyncio.timeout(duration):
        while not function():
            await asyncio.sleep(.01)


def local_camera_peer(mp):
    """Synthetic loopback-only media fixture; production has no direct fallback."""
    from aiortc import RTCPeerConnection, RTCConfiguration
    from studio import agent_camera
    class LoopbackPeer(agent_camera.Peer):
        def _connection(self,transport=None):
            return RTCPeerConnection(RTCConfiguration(iceServers=[]))
        def _remote(self,offer):
            return "\r\n".join(line for line in offer.splitlines()
                if not line.startswith(("a=candidate:","a=end-of-candidates"))) + "\r\n"
        def _guard(self):
            pass
        def _answer(self):
            return self.pc.localDescription.sdp
        def qualified(self):
            return self.pc.connectionState=="connected"
    return mp.object(agent_camera,"Peer",LoopbackPeer)
