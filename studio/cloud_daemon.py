"""Background organization worker on Vercel. No HTTP listener or local state."""
from concurrent.futures import ThreadPoolExecutor
import logging
import signal
import time

from .cloud import configured_service
from . import org_runtime, org_store

LOG = logging.getLogger(__name__)


def run(service, *, interval=5, heartbeat=30):
    swarm = service.swarm
    stop = swarm.org_shutdown
    active = set()
    due = 0
    with ThreadPoolExecutor(max_workers=service.config.workers,thread_name_prefix="organization") as workers:
        while not stop.is_set():
            try:
                for job in tuple(active):
                    if job.done():
                        active.remove(job)
                        job.result()
                if time.monotonic() >= due:
                    service.heartbeat()
                    due = time.monotonic()+heartbeat
                free = service.config.workers-len(active)
                # Don't start a second scheduler in the API. The transaction in
                # process_one checks the latest plan again at claim and send.
                if free:
                    with org_store.database(swarm.db_path) as db:
                        ready = (org_runtime.api_authorized(db,swarm)
                                 and org_runtime._ready(db,org_store.settings(db),int(time.time())))
                    if ready:
                        for _ in range(free):
                            if not stop.is_set():
                                active.add(workers.submit(org_runtime.process_one,swarm))
            except Exception:
                # No provider retries here. Persisted receipts and leases decide
                # which turns remain eligible, including after a cold restart.
                LOG.error("Studio could not advance pending work. Rechecking saved state.")
            stop.wait(interval)


def main():
    try:
        service = configured_service()
    except Exception:
        raise SystemExit("Check production Studio variables and PostgreSQL connectivity.") from None

    def shutdown(*_):
        service.swarm.org_shutdown.set()

    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        run(service)
    finally:
        service.pool.close()


if __name__=="__main__":
    main()
