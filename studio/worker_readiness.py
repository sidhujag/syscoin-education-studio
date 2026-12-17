"""Check an existing Studio settings heartbeat from outside the worker.

Run with python -m studio.worker_readiness. Supply JSON on stdin. This process
never acquires owner access or makes a network request.
"""
import json
import sys
import time

_LIMIT = 65536
_UNKNOWN = (2, "Worker status unavailable")


def _object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate field")
    return values


def check(status, now):
    """Honor deployment compatibility and independently age out cached status."""
    if not isinstance(status, dict) or type(status.get("worker_online")) is not bool or "last_seen" not in status:
        return _UNKNOWN
    online, seen = status["worker_online"], status["last_seen"]
    if seen is None and not online:
        return 1, "No worker heartbeat"
    if type(seen) is not int or not 0 < seen <= now:
        return _UNKNOWN
    if now - seen >= 90:
        return 1, "Worker heartbeat expired"
    if not online:
        return 1, "No compatible worker"
    return 0, "Worker ready"


def main(source, output, clock=time.time):
    try:
        raw = source.read(_LIMIT+1)
        if len(raw) > _LIMIT:
            raise ValueError("Status too large")
        status = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        code, message = check(status, int(clock()))
    except (OSError, ValueError, RecursionError):
        code, message = _UNKNOWN
    print(message, file=output)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.stdin.buffer, sys.stdout))
