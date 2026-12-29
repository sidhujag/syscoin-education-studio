"""Run the same personal slot CLI on a dedicated worker. No Studio credentials."""
import os
from pathlib import Path
import signal
import sys
from threading import Event
import time


def serve(args, interval, stop):
    from studio import agent_worker
    # The socket is an accelerator. The scheduled sweep is also how work
    # continues when a deployment is offline, or the operator prefers HTTPS.
    if os.environ.get("AGENT_REALTIME", "1") == "1":
        from studio import agent_online
        return agent_online.serve(args, interval, stop)

    while not stop.is_set():
        result = agent_worker.main(args)
        if result == 2:
            return result
        Path("/tmp/worker-poll").write_text(str(int(time.time())))
        stop.wait(interval)
    return 0


def main(args):
    os.umask(0o077)
    if not args:
        return 2
    mode, *options = args
    try:
        # The scheduler's interval is irrelevant to manual repair and
        # one-shot commands. Keep them available if scheduling is misconfigured.
        if mode in ("serve", "health"):
            interval = int(os.environ.get("AGENT_POLL_SECONDS", "60"))
            if not 5 <= interval <= 3600:
                return 2
        if mode == "health":
            elapsed = time.time() - int(Path("/tmp/worker-poll").read_text())
            return int(not 0 <= elapsed < 2 * interval + 180)
        if "AGENT_KEY" not in os.environ:
            os.environ["AGENT_KEY"] = Path("/run/operator/agent.key").read_text().strip()
    except (OSError, ValueError):
        return 2
    if mode == "seal-accounts":
        from studio.agent_account_file import seal
        return seal(options)
    if mode in ("agent", "arrival", "once"):
        target = {"agent":"studio.agent", "arrival":"studio.agent_arrival", "once":"studio.agent_worker"}
        os.execv(sys.executable, [sys.executable, "-B", "-m", target[mode], *options])
    if mode != "serve":
        return 2
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return serve(options, interval, stop)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
