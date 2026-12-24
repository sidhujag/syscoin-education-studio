"""Offline command pipes, private Unix socket, Lobby and synthetic Attendee replies."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
from copy import deepcopy
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from ops.meet import command
from studio import cloud_captions, cloud_meet, cloud_meet_link as link, cloud_meet_operator as operator
from studio import cloud_presentation

INFO = dict(operator=True, route="b"*64)


def plan(audio, video):
    return dict(meeting_url="https://meet.google.com/aaa-bbbb-ccc", bot_name="Test Agent",
                deduplication_key="studio-" + "a"*64,
                recording_settings=dict(format="none", record_participant_speech_start_stop_events=True),
                websocket_settings=dict(audio=dict(url=audio, sample_rate=24000),
                                        per_participant_video=cloud_presentation.settings(video)),
                automatic_leave_settings=dict(max_uptime_seconds=1800, waiting_room_timeout_seconds=300,
                    only_participant_in_meeting_timeout_seconds=120))


class Command(TestCase):
    def test_restricted_router_and_operator_instructions(self):
        root = command.HERE
        router = (root.parent/"agent"/"live.sh").read_text()
        self.assertIn('case "$' + '{SSH_ORIGINAL_COMMAND:-}" in', router)
        self.assertIn('studio-meet)\n        exec /usr/bin/python3 -ISB '
                      '"$HOME/.local/share/syscoin-studio-meet/command.py"', router)
        self.assertIn('*) exit 1', router)
        guide = (root/"README.md").read_text()
        for term in ("../agent/live.sh", "../../docs/agent-voice.md", "command.py", "studio-meet",
                     "restrict", "exclusive lease", "no access"):
            self.assertIn(term, guide)

    def test_no_general_api_or_alternate_media_destination(self):
        good = plan(*(link._ORIGIN + "/studio-audio/" + letter*43 for letter in "ab"))
        self.assertTrue(command._allowed("", good))
        for seconds in (1801, 7200, 86400):
            longer = deepcopy(good)
            longer["automatic_leave_settings"]["max_uptime_seconds"] = seconds
            self.assertFalse(command._allowed("", longer))
            longer["automatic_leave_settings"]["silence_timeout_seconds"] = seconds
            self.assertTrue(command._allowed("", longer))
            for invalid in (seconds + 1, 0, True, float(seconds)):
                longer["automatic_leave_settings"]["silence_timeout_seconds"] = invalid
                self.assertFalse(command._allowed("", longer))
        longer["automatic_leave_settings"].update(max_uptime_seconds=86401, silence_timeout_seconds=86401)
        self.assertFalse(command._allowed("", longer))
        with patch.object(command, "HTTPConnection") as http:
            for path, body in (("/", None), ("/bot_1/leave", None), ("/bot_1/leave", {"extra": 1}),
                               ("/bot_1/transcript?cursor=1", None), ("/bot_1/participant_events?other=1", None),
                               ("/bot_1/chat_messages", {"body": "text"}), ("", None)):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    command._request("synthetic", json.dumps([path,body,4]))
            for field, value in (("meeting_url","https://example.invalid"), ("webhook_url","https://example.invalid"),
                    ("automatic_leave_settings.max_uptime_seconds",1801), ("recording_settings.format","mp4"),
                    ("websocket_settings.audio.url","wss://other.invalid/"),
                    ("websocket_settings.per_participant_video.webcam_resolution","720p"),
                    ("websocket_settings.per_participant_video.url",good["websocket_settings"]["audio"]["url"])):
                bad = deepcopy(good)
                node, route = bad, field.split(".")
                for key in route[:-1]:
                    node = node[key]
                node[route[-1]] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    command._request("synthetic", json.dumps(["", bad, 4]))
            http.assert_not_called()


class Pipes(IsolatedAsyncioTestCase):
    async def test_exact_forced_command_and_lease_close(self):
        # Execute the actual isolated entry point with a synthetic, local child.
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = base/"command.py"
        script.write_bytes(Path(command.__file__).read_bytes())
        (base/"run").mkdir()
        (base/"lease.py").write_text('''import json, pathlib, sys
path = pathlib.Path(__file__).parent
print(json.dumps(dict(token="q"*32,socket=str(path/"run"/"voice.sock"),capacity=2)),flush=True)
for line in sys.stdin:
    print(json.dumps(dict(ok=json.loads(line)=={"alive":True})), flush=True)
(path/"released").touch()
''')
        for original in ("", "studio-meet extra", "studio-meet"):
            child = await asyncio.create_subprocess_exec(sys.executable, "-ISB", str(script),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env=dict(SSH_ORIGINAL_COMMAND=original,SSH_CONNECTION="synthetic",USER=base.owner()))
            data = b'{"alive":true}\n'
            try:
                async with asyncio.timeout(5):
                    if original == "studio-meet":
                        for expected in ({"capacity":2},{"ok":True}):
                            if "ok" in expected:
                                child.stdin.write(command.HEADER.pack(b"L", 0, len(data)) + data)
                                await child.stdin.drain()
                            frame = await child.stdout.readexactly(command.HEADER.size)
                            kind, ident, length = command.HEADER.unpack(frame)
                            self.assertEqual((kind,ident), (b"L",0))
                            self.assertEqual(json.loads(await child.stdout.readexactly(length)), expected)
                    child.stdin.close()
                    await child.wait()
                    self.assertEqual(await child.stdout.read(), b"")
                    self.assertEqual(await child.stderr.read(), b"")
                    self.assertEqual(child.returncode, 0)
                    self.assertEqual((base/"released").exists(), original == "studio-meet")
            finally:
                if child.returncode is None:
                    child.kill()
                    await child.wait()


class Bridge(IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory/"voice.sock"
        self.enterContext(patch.object(command, "SOCKET", self.path))
        self.token = "z"*32
        self.grant = dict(capacity=2, socket=str(self.path), token=self.token)
        self.lease = Obj(stdout=asyncio.StreamReader(), returncode=None,
                         stdin=Obj(write=self.wrote, drain=AsyncMock()))
        self.probes = []
        self.calls = []
        self.frames = []
        self.pending = []
        self.connection = self.enterContext(patch.object(operator.cloud_operator_live, "connection",
            return_value=nullcontext(Obj(create_process=self.process))))
        self.enterContext(patch.object(operator.cloud_ssh, "_library", return_value=Obj(DEVNULL="discard")))
        self.http = self.enterContext(patch.object(command, "HTTPConnection", side_effect=self.participant))
        send = command._send
        async def record(writer, kind, ident, data=b""):
            self.frames.append(data)
            return await send(writer, kind, ident, data)
        self.enterContext(patch.object(command, "_send", record))

    @asynccontextmanager
    async def process(self, name, **options):
        self.assertEqual((name, options), ("studio-meet", dict(request_pty=False,stderr="discard")))
        local, remote = socket.socketpair()
        reader, writer = await asyncio.open_connection(sock=local)
        source, sink = await asyncio.open_connection(sock=remote)
        self.reply(self.grant)
        async def serve():
            try:
                await command._relay(source, sink, self.lease)
            finally:
                sink.close()
        serving = asyncio.create_task(serve())
        try:
            yield Obj(stdin=writer, stdout=reader)
        finally:
            writer.close()
            await asyncio.wait_for(serving, 4)
            await asyncio.gather(*self.pending)
            self.assertNotIn(self.token.encode(), b"".join(self.frames))

    def participant(self, host, port, timeout):
        self.assertEqual((host,port), ("127.0.0.1",18765))
        reply = Mock(status=200)
        def request(method, path, body, headers):
            self.assertEqual(headers["Authorization"], "Token " + self.token)
            self.calls.append((method, path, timeout))
            obj = dict(results=[], next=None)
            if method == "POST":
                obj = dict(id="bot_1",state="ended")
            elif "/transcript" in path:
                obj = []
            elif path.endswith("/bot_1"):
                obj = dict(state="joined_not_recording")
            elif path.endswith("/participant_events"):
                obj["next"] = "https://example.invalid/?cursor=abc%3D"
            reply.read.return_value = json.dumps(obj).encode()
        return Obj(request=request, getresponse=lambda:reply, close=lambda:None)

    def reply(self, data):
        self.lease.stdout.feed_data(json.dumps(data).encode() + b"\n")

    def socket(self, address):
        from websockets.asyncio.client import unix_connect
        return unix_connect(self.path, uri="ws://localhost"+address.removeprefix(link._ORIGIN),
                            close_timeout=1, open_timeout=2, compression=None)

    def wrote(self, raw):
        msg = json.loads(raw)
        if msg == {"alive": True}:
            self.reply({"ok": True})
            return
        async def challenge():
            self.probes.append(msg["probe"])
            async with self.socket(msg["probe"]) as client:
                await client.send("studio-probe")
                self.reply({"ok": await client.recv() == "studio-ready"})
        self.pending.append(asyncio.create_task(challenge()))

    async def test_capacity_heartbeat_media_captions_and_departure(self):
        async with link._host(INFO) as (proc, lobby, api, capacity):
            self.connection.assert_called_once_with(INFO["route"])
            self.assertEqual(capacity, 2)
            self.assertEqual(len(self.probes), 1)
            self.assertEqual(await asyncio.to_thread(link._openings, api, capacity, ["ticket"]), 1)
            async with lobby.slot() as (audio, incoming), lobby.slot() as (screen, slides):
                bot = await asyncio.to_thread(api, "", plan(audio, screen))
                self.assertEqual(bot["id"], "bot_1")
                async with self.socket(audio) as sound, self.socket(screen) as picture:
                    first, second = await asyncio.gather(incoming, slides)
                    await sound.send("audio")
                    await picture.send(b"v"*142000)
                    self.assertEqual(await first.recv(), "audio")
                    self.assertEqual(await second.recv(), b"v"*142000)
                    self.assertGreaterEqual(sum(len(frame)>8000 for frame in self.frames), 2)
                    await first.send("reply")
                    self.assertEqual(await sound.recv(), "reply")
                    proc.stdin.write(b'{"alive":true}\n')
                    await proc.stdin.drain()
                    self.assertEqual(await link._read(proc), {"ok": True})
                captions = cloud_captions.Captions(api, bot["id"], 0)
                self.assertEqual(await asyncio.to_thread(captions.fetch, 1000), ([], [], 1000))
                self.assertTrue(any("?cursor=abc%3D" in path for _,path,_ in self.calls))
                captions.watermark = 1700000000456
                self.assertEqual(await asyncio.to_thread(captions.fetch, 2000), ([], [], 2000))
                provider = cloud_meet.participants(api)
                self.assertEqual(await asyncio.to_thread(cloud_meet._leave, provider, bot["id"], True), (True, True))
                self.assertEqual(self.calls[-1], ("POST", "/api/v1/bots/bot_1/leave", 4))
            await link._probe(proc,lobby)
            self.assertEqual(len(set(self.probes)), 2)

    async def test_slow_optional_lookup_keeps_other_receipts_and_heartbeat_separate(self):
        async with link._host(INFO) as (proc, _, api, _):
            gate = threading.Event()
            pending = asyncio.Event()
            loop = asyncio.get_running_loop()
            request = command._request
            def delayed(token, raw):
                if json.loads(raw)[0] == "/bot_slow":
                    loop.call_soon_threadsafe(pending.set)
                    gate.wait(3)
                    return b'{"state":"ended"}'
                return request(token, raw)
            with patch.object(command,"_request",delayed):
                delayed_read = asyncio.create_task(asyncio.to_thread(api, "/bot_slow", timeout=.8))
                try:
                    await asyncio.wait_for(pending.wait(), 2)
                    proc.stdin.write(b'{"alive":true}\n')
                    await proc.stdin.drain()
                    self.assertEqual(await link._read(proc), {"ok": True})
                    answer = await asyncio.to_thread(api, "/bot_1", timeout=.8)
                    self.assertEqual(answer["state"], "joined_not_recording")
                    self.assertFalse(delayed_read.done())
                finally:
                    gate.set()
                self.assertEqual(await delayed_read, {"state":"ended"})

    async def test_busy_lease_has_no_access(self):
        self.grant = {"busy": True}
        self.assertEqual(await link.check_host(INFO), {"state": "busy", "capacity": 0})
        self.assertFalse(self.path.exists())
        self.http.assert_not_called()

    async def test_cancel_during_actual_visit_creation_recovers_and_leaves_once(self):
        now = int(time.time())
        invitation = link.cloud_calendar.Invitation("guest", "room", "https://meet.google.com/aaa-bbbb-ccc",
                                                    now, now+200, "guest@example.invalid")
        gate, pending = threading.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()
        request = command._request
        def hold(token, raw):
            if json.loads(raw)[0] == "":
                loop.call_soon_threadsafe(pending.set)
                gate.wait(3)
            return request(token, raw)
        self.enterContext(patch.object(command, "_request", hold))
        self.enterContext(patch.object(cloud_meet, "_name", return_value="Test Agent"))
        self.enterContext(patch.object(cloud_meet.cloud_voice, "reserve"))
        finish = self.enterContext(patch.object(cloud_meet.cloud_voice, "end"))
        recorded = self.enterContext(patch.object(cloud_meet, "_bot"))
        authorize, connect = Mock(), Mock(side_effect=AssertionError("No Live call"))
        self.enterContext(patch("studio.cloud_operator_live.meeting",connect))
        floor = Obj(reserved=set(), limits={})
        async with link._host(INFO) as (_, lobby, api, _):
            visit = asyncio.create_task(cloud_meet.visit(None, api, lobby, invitation, floor,
                                                        authorize=authorize))
            try:
                await asyncio.wait_for(pending.wait(), 2)
                visit.cancel()
                await asyncio.sleep(0)
            finally:
                gate.set()
            with self.assertRaises(asyncio.CancelledError):
                await visit
            self.assertFalse(lobby.slots)
        authorize.assert_called_once()
        connect.assert_not_called()
        recorded.assert_called_once_with(None, invitation.ticket, "bot_1")
        finish.assert_called_once_with(None, invitation.ticket, failed=True, disrupted=False, departed=True)
        self.assertEqual(self.calls[1:], [("POST", "/api/v1/bots", 4), ("POST", "/api/v1/bots/bot_1/leave", 4)])

    async def test_changed_socket_refused(self):
        self.grant["socket"] += ".other"
        self.assertEqual(await link.check_host(INFO), {"state": "transport", "capacity": 0})
        self.assertFalse(self.path.exists())
        self.http.assert_not_called()

    async def test_lease_loss_blocks_api_and_closes_media(self):
        async with link._host(INFO) as (proc, lobby, api, _):
            async with lobby.slot() as (address, ready), self.socket(address):
                server = await ready
                self.lease.stdout.feed_eof()
                await asyncio.wait_for(proc.wait_closed(), 2)
                await asyncio.wait_for(server.wait_closed(), 2)
                with self.assertRaises(OSError):
                    await asyncio.to_thread(api, "/bot_1")
        self.assertEqual(len(self.calls), 1)

    async def test_unknown_and_partial_frame_close_without_dispatch(self):
        for header in (command.HEADER.pack(b"X", 1, 0), command.HEADER.pack(b"Q", 1, 8193),
                       command.HEADER.pack(b"L", 0, 20) + b"x"):
            reader = asyncio.StreamReader()
            reader.feed_data(header)
            reader.feed_eof()
            self.reply(self.grant)
            await command._relay(reader, Obj(write=Mock(), drain=AsyncMock()), self.lease)
            self.path.unlink(missing_ok=True)
        self.http.assert_not_called()
        self.lease.stdin.drain.assert_not_awaited()
