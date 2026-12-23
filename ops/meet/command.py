"""Forced studio-meet command. One exclusive lease, no SSH forwarding or shell."""
import asyncio
from http.client import HTTPConnection
import json
import logging
import os
from pathlib import Path
import re
import socket
import struct
import sys

HERE = Path(__file__).resolve().parent
SOCKET = HERE / "run" / "voice.sock"
# Frame type, request or stream ID, byte count. See studio.cloud_meet_operator.
HEADER = struct.Struct("!cII")
LIMITS = {b"L": 160, b"Q": 8192, b"D": 65536, b"C": 0}
MEDIA = r"wss://studio-voice\.internal:8443/studio-audio/[a-zA-Z0-9_-]{43}"
BOT = r"/bot_[a-zA-Z0-9_-]{1,128}"
SINCE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}%3A[0-9]{2}%3A[0-9]{2}(?:\.[0-9]{6})?%2B00%3A00"
CURSOR = r"cursor=[a-zA-Z0-9_.~%+-]{1,1536}"
STATES = ("joining", "joined_recording", "joined_not_recording", "waiting_room",
          "joined_recording_paused", "joining_breakout_room", "leaving_breakout_room",
          "joined_recording_permission_denied", "leaving", "post_processing",
          "connecting", "connected", "disconnecting")
OCCUPIED = "?" + "&".join("states=" + state for state in STATES)


def _admission(plan):
    """Only the ephemeral Studio participant. No alternate endpoints or recordings."""
    if isinstance(plan, dict) and "voice_agent_settings" in plan:
        plan = plan.copy()
        stage = plan.pop("voice_agent_settings")
        if (not isinstance(stage, dict) or set(stage) != {"url"} or not isinstance(stage["url"], str)
                or not re.fullmatch(r"https://studio-voice\.internal:8443/studio-stage/[a-zA-Z0-9_-]{43}",
                                    stage["url"])):
            return False
    if not isinstance(plan, dict) or set(plan) != {
            "bot_name", "meeting_url", "deduplication_key", "recording_settings",
            "websocket_settings", "automatic_leave_settings"}:
        return False
    name = plan["bot_name"]
    settings = plan["websocket_settings"]
    audio = settings["audio"]["url"]
    video = settings["per_participant_video"]["url"]
    settings_leave = plan["automatic_leave_settings"]
    seconds = settings_leave["max_uptime_seconds"]
    # Keep accepting the smaller pre-upgrade admission during a rolling
    # upgrade. New connectors bind their silence window to the same horizon.
    silence = {}
    if "silence_timeout_seconds" in settings_leave:
        if type(settings_leave["silence_timeout_seconds"]) is not int:
            return False
        silence = dict(silence_timeout_seconds=seconds)
    return (isinstance(name, str) and 0 < len(name) <= 128 and name.isprintable()
            and re.fullmatch(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}", plan["meeting_url"])
            and re.fullmatch(r"studio-[a-f0-9]{64}", plan["deduplication_key"])
            and re.fullmatch(MEDIA, audio) and re.fullmatch(MEDIA, video) and audio != video
            and settings == dict(audio=dict(url=audio, sample_rate=24000),
                                 per_participant_video=dict(url=video, webcam_resolution="none",
                                                             screenshare_resolution="720p"))
            and plan["recording_settings"] == dict(format="none",
                record_participant_speech_start_stop_events=True)
            and type(seconds) is int and 1 <= seconds <= (24 * 60 * 60 if silence else 1800)
            and settings_leave == dict(max_uptime_seconds=seconds, **silence,
                waiting_room_timeout_seconds=min(300, seconds),
                only_participant_in_meeting_timeout_seconds=120))


def _allowed(path, body):
    if body is not None:
        if path == "":
            return _admission(body)
        return body == {} and re.fullmatch(BOT + "/leave", path)
    return (path == OCCUPIED or re.fullmatch(r"\?deduplication_key=studio-readiness-[a-f0-9]{32}", path)
            or re.fullmatch(BOT, path)
            or re.fullmatch(BOT + rf"/transcript(?:\?updated_after={SINCE})?", path)
            or re.fullmatch(BOT + rf"/participant_events(?:\?(?:after={SINCE}(?:&{CURSOR})?|{CURSOR}))?", path))


def _request(token, raw):
    path, body, timeout = json.loads(raw)
    if timeout not in (.7, .8, 4) or not _allowed(path, body):
        raise ValueError()
    conn = HTTPConnection("127.0.0.1", 18765, timeout=timeout)
    try:
        conn.request("GET" if body is None else "POST", "/api/v1/bots" + path,
                     None if body is None else json.dumps(body),
                     {"Authorization": "Token " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status // 100 != 2:
            return b""
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            return b""
        return data if data.strip() else b"{}"
    finally:
        conn.close()


async def _send(writer, kind, ident, data=b""):
    try:
        writer.write(HEADER.pack(kind, ident, len(data)) + data)
        await asyncio.wait_for(writer.drain(), 5)
    except (OSError, asyncio.TimeoutError):
        # Stop queuing more frames to a peer that isn't reading them.
        writer.close()
        raise


async def _relay(reader, writer, lease):
    """The child owns the lock, heartbeat timeout, challenge and final departure."""
    grant = json.loads(await asyncio.wait_for(lease.stdout.readline(), 20))
    if grant == {"busy": True}:
        await _send(writer, b"L", 0, b'{"busy":true}\n')
        return
    capacity = grant["capacity"]
    offered = dict(capacity=capacity)
    if grant.pop("stage", None) is True:
        offered["stage"] = True
    if (set(grant) != {"socket", "capacity", "token"} or grant["socket"] != str(SOCKET)
            or not re.fullmatch(r"[a-zA-Z0-9]{32}", grant["token"])
            or type(capacity) is not int or not 1 <= capacity <= 42):
        raise ValueError()

    streams = {}
    requests = {}
    sequence = 0
    outstanding = False
    accepting = True

    async def media(source, client):
        nonlocal sequence
        if not accepting or len(streams) >= capacity * 3 + 1:
            client.close()
            return
        sequence += 1
        ident = sequence
        streams[ident] = client
        try:
            await _send(writer, b"O", ident)
            while data := await source.read(65536):
                await _send(writer, b"D", ident, data)
            await _send(writer, b"C", ident)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            client.close()
            streams.pop(ident, None)

    async def request(ident, raw):
        try:
            if not accepting or lease.returncode is not None:
                return
            try:
                data = await asyncio.to_thread(_request, grant["token"], raw)
            except Exception:
                data = b""
            await _send(writer, b"R", ident, data)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            requests.pop(ident, None)

    async def responses():
        nonlocal outstanding
        while True:
            line = await asyncio.wait_for(lease.stdout.readline(), 50)
            if not line:
                return
            if not outstanding or json.loads(line) not in ({"ok": True}, {"ok": False}):
                raise ValueError()
            outstanding = False
            await _send(writer, b"L", 0, line)

    async def incoming():
        nonlocal outstanding
        while True:
            kind, ident, length = HEADER.unpack(await reader.readexactly(HEADER.size))
            if length > LIMITS.get(kind, -1) or (kind == b"L") != (ident == 0):
                raise ValueError()
            data = await reader.readexactly(length)
            if lease.returncode is not None:
                return
            if kind == b"L":
                if outstanding or data.count(b"\n") != 1 or not data.endswith(b"\n"):
                    raise ValueError()
                outstanding = True
                lease.stdin.write(data)
                await lease.stdin.drain()
            elif kind == b"Q":
                if ident in requests or len(requests) >= 16:
                    raise ValueError()
                requests[ident] = asyncio.create_task(request(ident, data))
            elif client := streams.get(ident):
                if kind == b"C":
                    client.close()
                else:
                    try:
                        client.write(data)
                        await asyncio.wait_for(client.drain(), 2)
                    except (OSError, asyncio.TimeoutError):
                        client.close()

    # Bind only after the lease's exclusive lock. Never remove someone else's listener.
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(SOCKET))
        async with await asyncio.start_unix_server(media, sock=sock) as listener:
            await _send(writer, b"L", 0, (json.dumps(offered) + "\n").encode())
            tasks = (asyncio.create_task(incoming()), asyncio.create_task(responses()))
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                accepting = False
                listener.close()
                for task in tasks:
                    task.cancel()
                for client in streams.values():
                    client.close()
                # A POST already in flight can create a bot. Drain it before lease.py departs.
                await asyncio.gather(*tasks, *requests.values(), return_exceptions=True)
    finally:
        sock.close()


async def _run():
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    transport, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, sys.stdout.buffer)
    writer = asyncio.StreamWriter(transport, protocol, None, loop)
    lease = await asyncio.create_subprocess_exec(sys.executable, "-ISB", str(HERE / "lease.py"),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=4096)
    try:
        await _relay(reader, writer, lease)
    finally:
        lease.stdin.close()
        await lease.wait()
        writer.close()


def main():
    if (os.environ.get("SSH_ORIGINAL_COMMAND") != "studio-meet" or not os.environ.get("SSH_CONNECTION")
            or sys.stdin.isatty() or sys.stdout.isatty() or len(sys.argv) != 1
            or HERE.stat().st_mode & 0o077 or HERE.owner() != os.environ.get("USER")):
        return
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    asyncio.run(_run())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(1) from None
