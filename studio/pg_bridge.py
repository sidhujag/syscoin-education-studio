"""Private database transport. One restricted SSH channel per physical libpq connection."""
import asyncio
from concurrent.futures import Future
from contextlib import contextmanager
from threading import Thread

_COMMAND = "studio-database"


async def _serve(ready, engine, host, user, key, pin):
    # Never run a shell or select a remote destination. The dedicated key's
    # forced command connects its byte stream to one fixed PostgreSQL socket.
    active = set()
    stop = asyncio.Event()

    async def relay(reader, writer):
        task = asyncio.current_task()
        active.add(task)
        try:
            if stop.is_set() or len(active) > 8:  # five pooled, updates, encoder and one retiring
                return
            async with engine.connect(host, 22, username=user, known_hosts=([pin], [], []),
                    config=None, client_keys=[key], agent_path=None, agent_forwarding=False,
                    password_auth=False, kbdint_auth=False, preferred_auth="publickey",
                    gss_kex=False, gss_auth=False, connect_timeout=6, login_timeout=7,
                    keepalive_interval=30, keepalive_count_max=2, encoding=None) as conn:
                async with conn.create_process(_COMMAND, stdin=reader, stdout=writer,
                        stderr=engine.DEVNULL, request_pty=False, encoding=None) as process:
                    try:
                        await process.wait_closed()
                    except asyncio.CancelledError:
                        # A half-closed remote channel can outlive the pool.
                        # Do not wait indefinitely for the remote exit receipt.
                        conn.abort()
                        raise
        except (OSError, ValueError, engine.Error):
            # A broken transport closes this connection. The pool's health
            # check can replace it. Never replay a transaction or log input.
            pass
        finally:
            active.discard(task)
            writer.close()

    async with await asyncio.start_server(relay, "127.0.0.1", 0, backlog=8) as server:
        ready.set_result((asyncio.get_running_loop(), stop, server.sockets[0].getsockname()[1]))
        try:
            await stop.wait()
        finally:
            # Server.wait_closed also waits for live transports on recent
            # Python. Release every client before leaving the server context.
            server.close()
            pending = tuple(active)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)


@contextmanager
def endpoint(host, port, bridge):
    if bridge is None:
        yield {"port": port}
        return
    import asyncssh
    try:
        pin = asyncssh.import_public_key(bridge.host_key)
        key = asyncssh.import_private_key(bridge.key)
    except (TypeError, ValueError, asyncssh.Error):
        raise ValueError("Check the database transport identity.") from None

    ready = Future()

    def run():
        try:
            asyncio.run(_serve(ready, asyncssh, host, bridge.user, key, pin))
        except Exception:
            if not ready.done():
                ready.set_exception(RuntimeError("Cannot open the private database connection."))

    thread = Thread(target=run, daemon=True, name="studio-postgres")
    thread.start()
    loop, stop, local_port = ready.result()
    try:
        # Keep the certificate's real DNS name or IP in host. Only the
        # destination of this TCP connection moves to the loopback socket.
        yield {"hostaddr": "127.0.0.1", "port": local_port}
    finally:
        if not loop.is_closed():
            loop.call_soon_threadsafe(stop.set)
        thread.join(timeout=8)
