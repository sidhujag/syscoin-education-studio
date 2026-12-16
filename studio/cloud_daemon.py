"""Background organization worker on Vercel. No HTTP listener or local state."""
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import signal
import time

from .cloud import configured_service
from . import cloud_source, org_capacity, org_runtime, org_store

LOG = logging.getLogger(__name__)


def _memory_index():
    """Only the worker image carries the encoder. No network calls at runtime."""
    if os.getenv("STUDIO_MEMORY_MODEL_DIR"):
        from . import org_multilingual, org_semantic
        try:
            encoder = org_multilingual.Multilingual(org_multilingual.location(), compact=True)
            return org_semantic.Index(encoder)
        except (ImportError, OSError, RuntimeError, ValueError):
            LOG.warning("Worker memory model unavailable. Using the concept index.")


def run(service, *, interval=5, heartbeat=30):
    swarm = service.swarm
    index = _memory_index()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="recall") as recall:
        if index:
            swarm.org_index = index
            recall.submit(index.run, swarm.db_path, swarm.org_shutdown)
        try:
            _schedule(service, interval, heartbeat)
        finally:
            swarm.org_shutdown.set()
            if index:
                swarm.org_index = None


def _schedule(service, interval, heartbeat):
    swarm = service.swarm
    cloud_source.configure(swarm)
    stop = swarm.org_shutdown
    active = set()
    due = 0
    from . import cloud_background, cloud_rental,cloud_sessions
    dispatchers = {}
    with ThreadPoolExecutor(max_workers=service.config.workers+3,thread_name_prefix="organization") as workers:
        while not stop.is_set():
            try:
                for job in tuple(active):
                    if job.done():
                        active.remove(job)
                        job.result()
                pulse = time.monotonic() >= due
                if pulse:
                    service.heartbeat()
                    due = time.monotonic()+heartbeat
                if getattr(swarm,"org_server_capacity",None):
                    for task in (cloud_sessions.tick, cloud_rental.tick, cloud_background.tick):
                        if task is cloud_rental.tick and not pulse:
                            continue
                        prior=dispatchers.get(task)
                        if stop.is_set() or prior and not prior.done():
                            continue
                        if prior and prior.exception():
                            LOG.error("Dispatch unavailable. Existing reservations are preserved.")
                        dispatchers[task]=workers.submit(task,service)
                free = service.config.workers-len(active)
                # Don't start a second scheduler in the API. The transaction in
                # process_one checks the latest plan again at claim and send.
                if free:
                    with org_store.database(swarm.db_path) as db:
                        now = int(time.time())
                        ready = (org_runtime.api_authorized(db,swarm)
                                 and org_runtime._ready(db,org_store.settings(db),now))
                        if ready:
                            free = min(free,org_capacity.available(db,now,service.config.workers))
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
