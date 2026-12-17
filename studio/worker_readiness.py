"""Check the Studio worker from a separate operator process.

By default read settings JSON from stdin, without making any network request.
Use --database for one read-only presence check without Studio owner access.
"""
import json
import os
import sys
import time

_LIMIT = 65536
_EXPIRES = 90
_UNKNOWN = (2, "Worker status unavailable")
_NO_SAMPLE = (2, "unknown")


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
    if now - seen >= _EXPIRES:
        return 1, "Worker heartbeat expired"
    if not online:
        return 1, "No compatible worker"
    return 0, "Worker ready"


def _database(env):
    # Do not construct Service or Workspace. Both can initialize persistent state.
    from . import model, org_capacity
    deployment = env["VERCEL_DEPLOYMENT_ID"].strip()
    expected = env["CLOUD_API_MODEL"]
    capacity = int(env.get("CLOUD_WORKERS", "8"))
    if (env["VERCEL_ENV"] != "production" or not deployment or not model._MODEL_NAME.fullmatch(expected)
            or not 1 <= capacity <= len(org_capacity.SLOTS)):
        return _NO_SAMPLE

    from psycopg import connect
    from psycopg.conninfo import conninfo_to_dict
    url = env["DATABASE_URL"]
    if conninfo_to_dict(url).get("sslmode") not in ("require", "verify-ca", "verify-full"):
        return _NO_SAMPLE
    with connect(url, connect_timeout=5, prepare_threshold=None) as pg:
        pg.read_only = True
        pg.execute("SET LOCAL statement_timeout = '4s'")
        # Match Service.presence, including its legacy row and exact-build preference.
        row = pg.execute("""SELECT seen,clock_timestamp(),
            deployment=%s AND model=%s AND capacity=%s AS compatible
            FROM (SELECT deployment,model,capacity,seen FROM studio_presence_workers
                  UNION ALL SELECT deployment,model,capacity,seen FROM studio_presence WHERE id=1) workers
            ORDER BY compatible DESC,seen DESC LIMIT 1""", (deployment, expected, capacity)).fetchone()
    if not row:
        return _NO_SAMPLE
    seen, now, compatible = row
    # Compare instants even when the database time zone changes offset.
    seen, now = seen.timestamp(), now.timestamp()
    if type(compatible) is not bool or not 0 < seen <= now:
        return _NO_SAMPLE
    if now - seen >= _EXPIRES:
        return 1, "stale"
    return (0, "current") if compatible else (1, "different build")


def main(source, output, clock=time.time, *, args=()):
    if args:
        # Never echo arguments, connection details or database diagnostics.
        try:
            code, message = _database(os.environ) if tuple(args) == ("--database",) else _NO_SAMPLE
        except Exception:
            code, message = _NO_SAMPLE
        print(message, file=output)
        return code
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
    sys.exit(main(sys.stdin.buffer, sys.stdout, args=sys.argv[1:]))
