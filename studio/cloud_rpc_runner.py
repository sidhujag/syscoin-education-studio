"""Disabled-by-default local bridge for operator-provisioned testnet RPC jobs."""
import json
import os
import selectors
import signal
import subprocess
import time

from .org_rpc_runbook import Request, Unavailable

_EXECUTABLE = "/opt/studio/bin/testnet-rpc-runner"
_LIMIT = 8192
_TIMEOUT = 15


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate receipt field")
    return obj


def _transfer(process, data, deadline):
    """Bound both pipes, execution time and memory even if the helper stalls."""
    outgoing = memoryview(data)
    incoming = bytearray()
    with selectors.DefaultSelector() as poll:
        for stream, event in ((process.stdin,selectors.EVENT_WRITE),(process.stdout,selectors.EVENT_READ)):
            os.set_blocking(stream.fileno(),False)
            poll.register(stream,event)
        while poll.get_map():
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            for key, _ in poll.select(remaining):
                if key.fileobj is process.stdin:
                    outgoing = outgoing[os.write(key.fd,outgoing):]
                    if not outgoing:
                        poll.unregister(process.stdin)
                        process.stdin.close()
                else:
                    chunk = os.read(key.fd,_LIMIT+1-len(incoming))
                    if not chunk:
                        poll.unregister(process.stdout)
                    incoming.extend(chunk)
                    if len(incoming) > _LIMIT:
                        raise ValueError("Oversized receipt")
    if process.wait(timeout=max(0,deadline-time.monotonic())):
        raise ValueError("Unconfirmed receipt")
    return json.loads(incoming.decode("utf-8"),object_pairs_hook=_object)


class LocalRunner:
    """Only an operator can provision the fixed helper. No PATH lookup or agent-supplied argv."""

    def __init__(self, *, enabled=False):
        self.enabled = enabled is True

    def exchange(self, request):
        if not self.enabled or type(request) is not Request:
            raise Unavailable
        payload = json.dumps(request.payload(),sort_keys=True,separators=(",",":")).encode()+b"\n"
        deadline = time.monotonic()+_TIMEOUT
        if len(payload) > _LIMIT:
            raise Unavailable
        try:
            process = subprocess.Popen([_EXECUTABLE],shell=False,env={},cwd="/",close_fds=True,
                start_new_session=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL)
        except OSError:
            raise Unavailable from None
        try:
            return _transfer(process,payload,deadline)
        finally:
            process.stdin.close()
            process.stdout.close()
            if process.returncode is None:
                try:
                    os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=1)
