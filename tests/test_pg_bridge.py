"""Private libpq transport. Only in-memory SSH streams, never a network or database."""
import asyncio
from concurrent.futures import Future
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path
from threading import current_thread
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import pg_bridge, pg_tls
from tests.test_pg_tls import envelope


class Listener:
    """Like asyncio.Server, wait for client transports to close on exit."""
    def __init__(self):
        self.sockets = [Mock(getsockname=lambda: ("127.0.0.1", 45701))]
        self.clients = []
        self.closed = False

    async def start(self, relay, host, port, *, backlog):
        self.relay, self.address = relay, (host, port, backlog)
        self.thread = current_thread()
        self.loop = asyncio.get_running_loop()
        return self

    async def __aenter__(self):
        return self

    def close(self):
        self.closed = True

    async def __aexit__(self, *exc):
        self.close()
        for writer in self.clients:
            await writer.closed.wait()

    def accept(self):
        closed = asyncio.Event()
        writer = Mock(closed=closed, close=Mock(side_effect=closed.set))
        self.clients.append(writer)
        return asyncio.create_task(self.relay(self, writer))


class Engine:
    class Error(Exception):
        pass

    DEVNULL = object()

    def __init__(self):
        self.connect = Mock(side_effect=self.connection)
        self.create_process = Mock(side_effect=self.process)
        self.abort = Mock()
        self.entered = asyncio.Event()
        self.finished = asyncio.Event()
        self.exits = []

    @asynccontextmanager
    async def connection(self, *args, **kwargs):
        try:
            yield self
        finally:
            self.exits.append("connection")

    @asynccontextmanager
    async def process(self, *args, **kwargs):
        try:
            yield self
        finally:
            self.exits.append("process")

    async def wait_closed(self):
        self.entered.set()
        await self.finished.wait()


class Offline:
    def setUp(self):
        for target in ("socket.socket.bind", "socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline test")))
        self.listener = Listener()
        self.enterContext(patch.object(asyncio, "start_server", self.listener.start))


class Selection(TestCase):
    def test_invalid_bridge_never_reopens_either_legacy_database(self):
        bridge = dict(user="worker", key="-----BEGIN OPENSSH PRIVATE KEY-----\nfixture",
                      host_key="ssh-ed25519 AA==")
        invalid = (None, {}, dict(bridge, user="a b"), dict(bridge, user=""),
                   dict(bridge, host="other.invalid"), dict(bridge, key="fixture"),
                   dict(bridge, host_key=""), dict(bridge, host_key="ssh-ed25519 A= B="),
                   dict(bridge, host_key="ssh-rsa AA=="))
        duplicate = envelope(bridge=bridge).replace('"bridge": {', '"bridge": {"user":"extra",')
        for raw in [duplicate, *(envelope(bridge=x) for x in invalid)]:
            for prefix in ("STUDIO", "AGENT"):
                env = {"DATABASE_URL":"sslmode=require", "AGENT_DATABASE_URL":"old",
                       prefix+"_DATABASE_MTLS":raw}
                with self.assertRaisesRegex(ValueError, "^Invalid Postgres client certificate configuration.$"):
                    pg_tls.settings(env, personal=prefix=="AGENT")


@skipUnless(find_spec("psycopg") and find_spec("asyncssh"), "Needs cloud and bridge extras")
class Identity(Offline, TestCase):
    def setUp(self):
        # Linux may run ldconfig while importing AsyncSSH. Install the
        # no-process and no-network guards before exercising the bridge.
        import asyncssh
        super().setUp()
        self.ssh = asyncssh
        self.connect = self.enterContext(patch.object(asyncssh,"connect",side_effect=AssertionError("Offline")))
        # Unrelated ephemeral keys never leave this in-memory test.
        self.host = asyncssh.generate_private_key("ssh-ed25519")
        self.client = asyncssh.generate_private_key("ssh-ed25519")
        self.bridge = dict(user="db_relay", key=self.client.export_private_key().decode(),
                           host_key=self.host.export_public_key().decode().strip())

    def target(self, **updates):
        return pg_tls.settings({"STUDIO_DATABASE_MTLS":envelope(bridge=self.bridge | updates)})

    def test_unparseable_pin_or_client_key_never_opens_a_listener(self):
        with patch.object(pg_bridge, "Thread", side_effect=AssertionError("No listener")):
            for bad in (dict(host_key="ssh-ed25519 AA=="), dict(key="-----BEGIN OPENSSH PRIVATE KEY-----\ninvalid")):
                with self.assertRaisesRegex(ValueError, "^Check the database transport identity.$"):
                    with pg_tls.connection_string(self.target(**bad)):
                        self.fail("Unexpected connection string")

    def test_local_tcp_port_retains_real_tls_host_and_only_one_ssh_pin(self):
        from psycopg.conninfo import conninfo_to_dict
        engine = Engine()
        engine.finished.set()
        self.connect.side_effect = engine.connect
        target = self.target()
        with pg_tls.connection_string(target) as dsn:
            options = conninfo_to_dict(dsn)
            self.assertEqual((options["host"], options["hostaddr"], options["port"]),
                             ("db.invalid", "127.0.0.1", "45701"))
            self.assertEqual((options["user"], options["dbname"]), ("studio_app", "studio"))
            self.assertEqual((options["sslmode"], options["sslcertmode"], options["gssencmode"]),
                             ("verify-full", "require", "disable"))
            folder = Path(options["sslkey"]).parent
            self.assertEqual(Path(options["sslkey"]).read_text(), target.key)
            self.assertFalse(any(value in dsn + repr(target) + repr(target.bridge)
                                 for value in (*self.bridge.values(), "private-test-material")))
            self.connect.assert_not_called()
            # Drive the installed callback without opening even a loopback socket.
            task = self.listener.relay(self.listener, Mock())
            asyncio.run_coroutine_threadsafe(task, self.listener.loop).result(timeout=2)
            params = engine.connect.call_args.kwargs
            self.assertEqual(params["client_keys"], [self.client])
            trusted, *rest = self.ssh.match_known_hosts(params["known_hosts"], "db.invalid", "192.0.2.4", 22)
            self.assertEqual(trusted, [self.host.convert_to_public()])
            self.assertFalse(any(rest))
        self.assertFalse(folder.exists() or self.listener.thread.is_alive())
        self.assertTrue(self.listener.closed)

    def test_listener_failure_does_not_fall_back_or_echo_error(self):
        with patch.object(asyncio, "start_server", side_effect=OSError("sensitive path")):
            with self.assertRaisesRegex(RuntimeError, "^Cannot open the private database connection.$"):
                with pg_tls.connection_string(self.target()):
                    self.fail("Unexpected connection string")

    def test_failed_consumer_also_releases_listener_and_files(self):
        from psycopg.conninfo import conninfo_to_dict
        with self.assertRaises(OSError):
            with pg_tls.connection_string(self.target()) as dsn:
                folder = Path(conninfo_to_dict(dsn)["sslkey"]).parent
                self.assertTrue(folder.is_dir())
                raise OSError("fixture")
        self.assertFalse(folder.exists() or self.listener.thread.is_alive())
        self.assertTrue(self.listener.closed)


class Relays(Offline, IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Engine()
        ready = Future()
        self.server = asyncio.create_task(pg_bridge._serve(ready, self.engine, "db.invalid", "relay", "key", "pin"))
        _, self.stop, port = await asyncio.wait_for(asyncio.wrap_future(ready), 1)
        self.assertEqual(port, 45701)
        self.assertEqual(self.listener.address, ("127.0.0.1", 0, 8))

    async def asyncTearDown(self):
        if not self.server.done():
            self.stop.set()
            await asyncio.wait_for(self.server, 1)
        self.assertTrue(self.listener.closed)
        for writer in self.listener.clients:
            writer.close.assert_called_once()

    async def test_one_pinned_binary_channel_per_connection_and_no_retry(self):
        engine = self.engine
        engine.finished.set()
        await self.listener.accept()
        self.assertEqual(engine.connect.call_args.args, ("db.invalid", 22))
        params = engine.connect.call_args.kwargs
        for k, v in dict(username="relay", known_hosts=(["pin"], [], []), client_keys=["key"],
                         config=None, agent_path=None, agent_forwarding=False,
                         preferred_auth="publickey", password_auth=False, kbdint_auth=False,
                         gss_kex=False, gss_auth=False, encoding=None).items():
            self.assertEqual(params[k], v)
        engine.create_process.assert_called_once_with("studio-database", stdin=self.listener,
            stdout=self.listener.clients[0], stderr=engine.DEVNULL, request_pty=False, encoding=None)
        engine.connect.side_effect = engine.Error("host key rejected")
        await self.listener.accept()
        self.assertEqual((engine.connect.call_count, engine.create_process.call_count), (2, 1))
        self.assertEqual(engine.exits, ["process", "connection"])

    async def test_pool_plus_updates_encoder_and_retiring_stream_then_reuse(self):
        streams = [self.listener.accept() for _ in range(8)]
        await asyncio.wait_for(self.listener.accept(), 1)
        self.assertEqual(self.engine.connect.call_count, 8)
        streams[0].cancel()
        with self.assertRaises(asyncio.CancelledError):
            await streams[0]
        self.engine.finished.set()
        await asyncio.gather(*streams[1:], self.listener.accept())
        self.assertEqual(self.engine.connect.call_count, 9)
        self.assertEqual(self.engine.exits, ["process", "connection"] * 9)

    async def test_shutdown_releases_even_a_stalled_channel(self):
        stream = self.listener.accept()
        await asyncio.wait_for(self.engine.entered.wait(), 1)
        self.stop.set()
        await asyncio.wait_for(self.server, 1)
        self.assertTrue(stream.cancelled())
        self.engine.abort.assert_called_once_with()
        self.assertEqual(self.engine.exits, ["process", "connection"])

    async def test_cancelled_listener_also_releases_its_clients(self):
        stream = self.listener.accept()
        await asyncio.wait_for(self.engine.entered.wait(), 1)
        self.server.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(self.server, 1)
        self.assertTrue(stream.cancelled())
        self.engine.abort.assert_called_once_with()
