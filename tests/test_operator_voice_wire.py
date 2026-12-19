"""A real SSH channel and a fresh child with pipes. Only loopback and synthetic accounts."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
from importlib.util import find_spec
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
from types import SimpleNamespace as Event
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, patch

from studio import client_live
from studio import agent_cloud, agent_hiring, agent_live, agent_live_command, agent_live_sdk
from studio import cloud_meet, cloud_operator_live as gateway, cloud_ssh, cloud_voice, org_store
from tests import test_agent_hiring as hire, test_agent_model_pool as pool, test_live_connection as fixture
from tests.test_org_attendance import event


HOST = "127.0.0.1"
DB = "personal.sqlite"
LOG = "provider.txt"
SESSION = "synthetic_session"


def _record(kind):
    with open(LOG,"a",encoding="utf8") as output:
        print(kind,file=output)


def _create(*, session, transport):
    assert session["delegation"]["responses"]["model"] == pool.MODEL.split(":")[1]
    assert transport["type"] == "webrtc"
    _record("private")
    sdp = transport["sdp"]
    answer = sdp.replace("sendonly","recvonly") if "m=video " in sdp else "v=0\r\nm=audio 8"
    return Event(session=Event(id=SESSION,model=cloud_voice.MODEL),
                 transport=Event(type="webrtc",sdp=answer))


class _Live:
    def __init__(self):
        self.events = asyncio.Queue()

    async def send(self, packet):
        kind = packet["type"]
        _record(kind)
        if kind == "session.start":
            await self.events.put(Event(type="session.started",session=Event(id=SESSION,model=cloud_voice.MODEL)))
        elif kind == "session.close":
            await self.events.put(Event(type="session.closed",reason="close_requested",usage=Event(seconds=9)))

    async def recv(self):
        return await self.events.get()

    def __aiter__(self):
        return self

    __anext__ = recv


def _worker():
    """Run the actual command and authorization. Replace only the store adapter and provider."""
    read = agent_hiring.config
    db = hire._Pool()
    db.db.close()
    db.db = sqlite3.connect(DB,check_same_thread=False)
    fleet = agent_cloud.Fleet(db,bytes.fromhex(os.environ["AGENT_KEY"]))
    try:
        with (
            patch("socket.socket.connect",side_effect=AssertionError("No provider connections")),
            patch("socket.getaddrinfo",side_effect=AssertionError("No DNS")),
            patch("time.time",return_value=hire.NOW),
            patch.object(agent_cloud,"deployment",return_value=nullcontext(fleet)),
            patch.object(agent_hiring,"config",side_effect=lambda _:read("team.json")),
            patch.object(client_live,"sdk",return_value=nullcontext(Event(create=_create))),
            patch.object(client_live,"meeting_sdk",return_value=nullcontext(_Live())),
            patch.object(agent_live_sdk,"_personalize",new_callable=AsyncMock),
        ):
            return agent_live_command.main()
    finally:
        db.db.close()


@skipUnless(find_spec("asyncssh"),"Requires the SSH extra")
class Wire(TestCase):
    def setUp(self):
        import asyncssh
        self.host, self.client = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
        self.port = None
        connect, resolve = socket.socket.connect, socket.getaddrinfo

        def local(host):
            self.assertEqual(host,HOST)
            return HOST

        def numeric(host,port,family=0,type=0,proto=0,flags=0):
            return resolve(local(host),port,family,type,proto,flags|socket.AI_NUMERICHOST|socket.AI_NUMERICSERV)

        def loopback(sock,address):
            self.assertEqual(address,(HOST,self.port))
            return connect(sock,address)

        self.enterContext(patch.object(cloud_ssh,"address",local))
        original = gateway._channel
        self.test = test = fixture.Connection()
        test.settings_for = lambda a:dict(host=HOST,username="operator",
            host_key=self.host.export_public_key().decode(),private=self.client.export_private_key().decode(),
            operator=fixture.wire.public_key(a,create=False))
        self.addCleanup(test.doCleanups)
        test.setUp()
        # Restore the product transport instead of the queue in Connection.
        self.enterContext(patch.object(gateway,"_channel",original))
        self.enterContext(patch.object(socket.socket,"connect",loopback))
        self.enterContext(patch.object(socket,"getaddrinfo",numeric))
        self.f = f = test.f
        db = sqlite3.connect(f.root/DB,check_same_thread=False)
        self.addCleanup(db.close)
        f.personal.db.backup(db)
        f.personal.db = db
        self.env = dict(PYTHONPATH=os.pathsep.join(str(Path(p).absolute()) for p in sys.path if p),
                        PYTHONNOUSERSITE="1",HOME=str(f.root),AGENT_KEY=f.key.hex(),
                        AGENT_MODEL_POOLS=pool.config(),**dict(zip(pool.NAMES,pool.VALUES)))
        self.frames, self.errors, self.returncodes = [], [], []
        self.drop = None
        self.expected_exit = 0

    @property
    def sent(self):
        path = self.f.root/LOG
        return path.read_text().splitlines() if path.exists() else []

    async def _serve(self,proc):
        """Bridge SSH to true stdin/stdout. A dropped response is never manufactured by the SDK."""
        try:
            self.assertEqual(proc.command,gateway.COMMAND)
            self.assertIsNone(proc.term_type)
            child = await asyncio.create_subprocess_exec(
                sys.executable,"-B","-c","from tests.test_operator_voice_wire import _worker; raise SystemExit(_worker())",
                cwd=self.f.root,env=self.env,
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,
                limit=gateway.MAX_FRAME)

            async def incoming():
                try:
                    while data := await proc.stdin.readline():
                        if self.drop in ("open","stdin"):
                            if self.drop == "open":
                                proc.exit(1)
                            return
                        child.stdin.write(data)
                        await child.stdin.drain()
                finally:
                    child.stdin.close()

            task = asyncio.create_task(incoming())
            try:
                async with asyncio.timeout(12):
                    while data := await child.stdout.readline():
                        self.frames.append(json.loads(data))
                        if self.frames[-1]["type"] == "ready":
                            if self.drop == "withdraw":
                                fixture.wire.voice(self.f.agent,self.f.send,enabled=False)
                            if self.drop == "delay":
                                # The command sent ready, but Studio never received it.
                                # Wait for Studio's handshake deadline to close stdin.
                                await child.wait()
                                break
                        if self.drop == self.frames[-1]["type"]:
                            proc.exit(1)
                            break
                        try:
                            proc.stdout.write(data)
                            await proc.stdout.drain()
                        except (BrokenPipeError,ConnectionError):
                            break
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
                child.stdin.close()
                try:
                    self.returncodes.append(await asyncio.wait_for(child.wait(),4))
                    if child.returncode != self.expected_exit:
                        self.errors.append((await child.stderr.read()).decode()[-500:])
                finally:
                    if child.returncode is None:
                        child.kill()
                        await child.wait()
            proc.exit(0)
        except Exception as error:
            self.errors.append(repr(error))
            proc.exit(1)
        finally:
            self.finished.set()

    @asynccontextmanager
    async def _local(self):
        import asyncssh
        key = self.client.convert_to_public()
        self.finished = asyncio.Event()

        class Host(asyncssh.SSHServer):
            def public_key_auth_supported(self):
                return True

            def validate_public_key(self,username,offered):
                return username=="operator" and offered==key

        async with asyncssh.listen(HOST,0,server_factory=Host,server_host_keys=[self.host],
                                   process_factory=self._serve,encoding=None,config=None,
                                   allow_pty=False) as listener:
            self.port = listener.get_port()
            with patch.object(cloud_ssh,"PORT",self.port):
                async with asyncio.timeout(20):
                    yield
                    await asyncio.wait_for(self.finished.wait(),5)
        self.assertEqual(self.errors,[])
        self.assertEqual(self.returncodes,[self.expected_exit])
        for value in (*pool.VALUES,self.test.secret):
            self.assertNotIn(value,repr(self.frames))

    async def private(self,drop=None):
        self.drop = drop
        async with self._local():
            if drop:
                with self.assertRaises(RuntimeError):
                    await asyncio.to_thread(self.test.start)
            else:
                result = await asyncio.to_thread(self.test.start)
                self.assertEqual(result["sdp"],"v=0\r\nm=audio 8")

    def test_private_cold_worker_and_signed_completion(self):
        asyncio.run(self.private())
        self.assertEqual(self.sent,["private"])
        self.assertEqual(self.test.status(),("live",SESSION))
        cloud_voice.process(self.test.service,fixture.TICKET,dict(seconds=12))
        cloud_voice.end(self.test.service,fixture.TICKET)
        self.assertEqual(agent_live.reconcile(self.f.agent,self.f.send),1)
        with self.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(12,1))

    def test_screen_offer_and_answer_cross_pipe_boundaries(self):
        from tests.test_live_video import AUDIO, DATA, VIDEO
        sdp = AUDIO + VIDEO + DATA + ("a=x-fixture:" + "x"*160 + "\r\n")*500
        self.assertGreater(len(sdp),65536)
        request = dict(action="start",ticket=fixture.TICKET,member="coordinator",
                       sdp=sdp,confirm=True,screen=True)

        async def check():
            async with self._local():
                result = await asyncio.to_thread(cloud_voice.start,self.test.service,request)
                self.assertEqual(result["sdp"],sdp.replace("sendonly","recvonly"))
        asyncio.run(check())
        self.assertEqual(self.sent,["private"])

    def test_eof_before_readiness_is_definitive(self):
        asyncio.run(self.private("ready"))
        self.assertFalse(self.sent)
        self.assertEqual(self.test.status(),("interrupted",""))

    def test_invalid_operator_profile_fails_before_readiness(self):
        (self.f.root/"team.json").write_text("{}")
        self.expected_exit = 1
        asyncio.run(self.private("profile"))
        self.assertFalse(self.frames)
        self.assertFalse(self.sent)
        self.assertEqual(self.test.status(),("interrupted",""))

    def test_withdrawal_between_login_and_open(self):
        asyncio.run(self.private("withdraw"))
        self.assertEqual(self.frames[0]["type"],"ready")
        self.assertFalse(self.sent)
        self.assertEqual(self.test.status(),("interrupted",""))

    def test_readiness_timeout_cancels_the_waiting_command(self):
        asyncio.run(self.private("delay"))
        self.assertEqual(self.frames[0]["type"],"ready")
        self.assertFalse(self.sent)
        self.assertEqual(self.test.status(),("interrupted",""))

    def test_lost_first_write_never_redispatches(self):
        asyncio.run(self.private("open"))
        self.assertFalse(self.sent)
        self.assertEqual(self.test.status(),("interrupted","pending"))
        with self.assertRaises(org_store.Conflict):
            self.test.start()

    def test_child_eof_before_open_returns_a_definite_refusal(self):
        asyncio.run(self.private("stdin"))
        self.assertFalse(self.sent)
        self.assertEqual(self.frames[-1],dict(type="error",status="refused"))
        self.assertEqual(self.test.status(),("interrupted",""))

    def test_lost_answer_leaves_one_dispatched_call(self):
        asyncio.run(self.private("private"))
        self.assertEqual(self.sent,["private"])
        self.assertEqual(self.test.status(),("interrupted","pending"))
        with self.assertRaises(org_store.Conflict):
            self.test.start()

    async def meet(self,hangup):
        service = self.test.service
        actor = "coordinator"
        invite = event(actor,hire.NOW)
        with self.f.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(?,'email','agentmail',?,?,'fixture',?)""",(actor,actor,invite.address,hire.NOW))
        cloud_voice.reserve(service,actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_meet._name(service,invite)
        cloud_meet._bot(service,invite.ticket,"bot_synthetic")
        identity = cloud_voice.credential(service,invite.ticket,address=invite.address)
        async with self._local():
            async with gateway.meeting(identity) as stream:
                profile = cloud_voice.preflight(service,invite.ticket,address=invite.address,
                                                admitted=True,expected=identity)
                await stream.send(dict(type="session.start",session=profile))
                first = await stream.recv()
                self.assertEqual(first.type,"session.started")
                cloud_voice.mark_live(service,invite.ticket,first.session.id)
                if hangup:
                    await stream.send(dict(type="session.close"))
                    terminal = await stream.recv()
                    self.assertEqual((terminal.type,terminal.usage.seconds),("session.closed",9))
        self.assertEqual(self.sent,["session.start","session.close"])
        with self.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(9,1))

    def test_meet_eof_closes_provider_and_settles(self):
        asyncio.run(self.meet(False))

    def test_meet_normal_closure(self):
        asyncio.run(self.meet(True))
