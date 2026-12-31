"""A real SSH channel and a fresh child with pipes. Only loopback and synthetic accounts."""
import asyncio
from base64 import b64encode
from contextlib import asynccontextmanager, nullcontext
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace as Event
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, patch

from studio import client_live
from studio import agent_hiring, agent_live_command, agent_live_sdk
from studio import cloud_meet, cloud_operator_live as gateway, cloud_ssh, cloud_voice
from tests.meet_fixtures import event


HOST = "127.0.0.1"
LOG = "provider.txt"
CONTEXT_LOG = "provider-context.jsonl"
SESSION = "synthetic_session"


def _record(kind):
    with open(LOG,"a",encoding="utf8") as output:
        print(kind,file=output)


def _create(*, session, transport):
    assert session["delegation"]["responses"]["model"] == os.environ["FIXTURE_MODEL"]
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
        if kind == "session.thinking.append":
            with open(CONTEXT_LOG,"a",encoding="utf8") as output:
                print(json.dumps(packet),file=output)
        if kind == "session.start":
            await self.events.put(Event(type="session.started",session=Event(id=SESSION,model=cloud_voice.MODEL)))
        elif kind == "session.close":
            await self.events.put(Event(type="session.closed",session=Event(id=SESSION),
                                        reason="close_requested",usage=Event(seconds=9)))

    async def recv(self):
        return await self.events.get()

    def __aiter__(self):
        return self

    __anext__ = recv


def _worker():
    """Reopen the operator files through the production command. No Studio connection."""
    read = agent_hiring.config
    with (
        patch("socket.socket.connect",side_effect=AssertionError("No provider connections")),
        patch("socket.getaddrinfo",side_effect=AssertionError("No DNS")),
        patch("time.time",return_value=int(os.environ["FIXTURE_NOW"])),
        patch.object(agent_hiring,"config",side_effect=lambda _:read("team.json")),
        patch.object(client_live,"sdk",return_value=nullcontext(Event(create=_create))),
        patch.object(client_live,"meeting_sdk",return_value=nullcontext(_Live())),
        patch.object(agent_live_sdk,"_append_context",new_callable=AsyncMock),
    ):
        return agent_live_command.main()


@skipUnless(find_spec("asyncssh"),"Requires the SSH extra")
class Wire(TestCase):
    def setUp(self):
        import asyncssh
        from tests import test_agent_hiring as hire, test_agent_model_pool as pool, test_live_connection as fixture
        self.now, self.keys, self.fixture = hire.NOW, pool.VALUES, fixture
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
        # The isolated qualifier loads unittest with python -c, where
        # sys.path[0] is empty. Child cwd is a private actor directory.
        source=str(Path(__file__).resolve().parents[1])
        self.env = dict(PYTHONPATH=os.pathsep.join(dict.fromkeys([source,*(
                            str(Path(p).absolute()) for p in sys.path if p)])),
                        PYTHONNOUSERSITE="1",HOME=str(f.root),AGENT_KEY=b64encode(f.key).decode(),
                        AGENT_DATA_DIR=str(f.personal),FIXTURE_NOW=str(self.now),FIXTURE_MODEL=pool.MODEL.split(":")[1],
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
                                self.fixture.wire.voice(self.f.agent,self.f.send,enabled=False)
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
        for value in (*self.keys,self.test.secret):
            self.assertNotIn(value,repr(self.frames))

    def test_paired_command_refuses_even_a_valid_signed_private_offer(self):
        # A compromised transport cannot dispatch a Studio call through SSH:
        # present the *valid* current worker authorization to the real command.
        profile,_=cloud_voice.reserve(self.test.service,"coordinator",self.fixture.TICKET)
        identity=cloud_voice.preflight(self.test.service,self.fixture.TICKET,admitted=True)
        packet=dict(type="private",session=profile,sdp="v=0\r\nm=audio 9")
        async def check():
            async with self._local():
                async with gateway._channel(replace(identity,route=gateway.route())) as (recv,send):
                    ready=await recv()
                    auth=gateway._signed(identity,ready["nonce"],packet)
                    await send(dict(type="open",authorization=auth,packet=packet))
                    self.assertEqual(await recv(),dict(type="error",status="refused"))
        asyncio.run(check())
        self.assertFalse(self.sent)
        with self.f.agent.store() as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name='agent_live_calls'").fetchone())

    async def meet(self,hangup):
        service = self.test.service
        actor = "coordinator"
        invite = event(actor,self.now)
        # Another local task is already running. Its objective is private
        # reasoning context only, not a message to the Meet or its host.
        objective="Finish the fictional private compatibility check."
        private_brief="Fictional private detailed work input."
        lease="synthetic-wire-private-lease"
        goal=self.f.agent.goal(objective,text=private_brief)
        with self.f.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",(lease,self.now+300,goal))
        with self.f.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""",(actor,actor,invite.address,self.now))
        from tests.meet_fixtures import choose_join
        choose_join(service, invite)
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
        packets=[json.loads(line) for line in (self.f.root/CONTEXT_LOG).read_text().splitlines()]
        self.assertTrue(packets)
        self.assertEqual(self.sent,["session.start",*["session.thinking.append"]*len(packets),"session.close"])
        self.assertEqual(len({packet["event_id"] for packet in packets}),len(packets))
        for packet in packets:
            self.assertEqual(set(packet),{"type","delegation_id","event_id","content"})
            self.assertEqual(packet["type"],"session.thinking.append")
            self.assertIsNone(packet["delegation_id"])
            self.assertRegex(packet["event_id"],r"^hint-[0-9a-f]{32}$")
            self.assertGreater(len(packet["content"]),0)
            self.assertLessEqual(len(packet["content"].encode()),client_live.HINT_BYTES)
        content="".join(packet["content"] for packet in packets)
        prefix="\nCurrent own local activity: "
        self.assertTrue(content.startswith(prefix))
        view,end=json.JSONDecoder().raw_decode(content[len(prefix):])
        self.assertEqual({k:v for k,v in view.items() if k!="allowance"},
            dict(source="actor_local_activity",status="working",active_objectives=[dict(text=objective)],
                 local_live_session=dict(channel="Meet",state="open")))
        self.assertTrue(view["allowance"])
        self.assertIn("Keep private",content[len(prefix)+end:])
        self.assertTrue(all(set(item)<= {"remaining_calls","remaining_micros","state"} for item in view["allowance"].values()))
        for value in (private_brief,lease,self.test.secret):
            self.assertNotIn(value,repr(packets))
        for value in (objective,private_brief,lease,"Current own local activity"):
            self.assertNotIn(value,repr(self.frames))
        with self.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(9,1))

    def test_meet_eof_closes_provider_and_settles(self):
        asyncio.run(self.meet(False))

    def test_meet_normal_closure(self):
        asyncio.run(self.meet(True))
