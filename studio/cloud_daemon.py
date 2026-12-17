"""Background organization worker on Vercel. No HTTP listener or local state."""
from concurrent.futures import ThreadPoolExecutor
import logging
import signal
import time

from .cloud import configured_service
from . import cloud_source, org_capacity, org_runtime, org_store

LOG = logging.getLogger(__name__)


from .org_semantic import hosted_index as _memory_index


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


def _wait(stop, interval, workspace, revision):
    """Let an enabled, idle worker notice a new message before the next maintenance cycle."""
    deadline=time.monotonic()+interval
    while not stop.wait(min(1,interval) if revision is not None else interval):
        interval=deadline-time.monotonic()
        if interval<=0 or revision is None:
            return
        try:
            if workspace.revision()!=revision:
                return
        except Exception:
            # Leave the normal scheduler responsible for reconnection and admission.
            stop.wait(max(0,deadline-time.monotonic()))
            return


def _schedule(service, interval, heartbeat):
    swarm = service.swarm
    first, registered = True, None
    stop = swarm.org_shutdown
    active = set()
    due = 0
    maintenance = 0
    from . import cloud_background, cloud_rental, cloud_sessions, cloud_mail, cloud_servers, cloud_events
    dispatchers = {}
    with (ThreadPoolExecutor(max_workers=8,thread_name_prefix="server-batch") as batches,
          ThreadPoolExecutor(max_workers=service.config.workers+5,thread_name_prefix="organization") as workers):
        while not stop.is_set():
            revision=None
            try:
                for job in tuple(active):
                    if job.done():
                        active.remove(job)
                        job.result()
                pulse = time.monotonic() >= due
                if pulse:
                    service.heartbeat()
                    due = time.monotonic()+heartbeat
                if getattr(swarm,"org_server_capacity",None) and (pulse or time.monotonic()>=maintenance):
                    maintenance=time.monotonic()+interval
                    for task in (cloud_sessions.tick, cloud_rental.tick, cloud_background.tick, cloud_mail.tick, cloud_servers.tick):
                        if task in (cloud_rental.tick,cloud_servers.tick) and not pulse:
                            continue
                        prior=dispatchers.get(task)
                        if stop.is_set() or prior and not prior.done():
                            continue
                        if prior and prior.exception():
                            LOG.error("Dispatch unavailable. Existing reservations are preserved.")
                        dispatchers[task]=workers.submit(task,service,batches) if task is cloud_servers.tick else workers.submit(task,service)
                free = service.config.workers-len(active)
                # Don't start a second scheduler in the API. The transaction in
                # process_one checks the latest plan again at claim and send.
                if free:
                    # Read this *before* planning so a concurrent owner post can't fall between
                    # the scheduling decision and the start of the watch.
                    if interval>1 and hasattr(swarm.db_path,"revision"):
                        try:
                            revision=swarm.db_path.revision()
                        except Exception:
                            pass  # A hint failure does not prevent a normal scheduling attempt.
                    with org_store.database(swarm.db_path) as db:
                        now = int(time.time())
                        ctl = org_store.settings(db)
                        enabled = org_runtime.api_authorized(db,swarm)
                        ready = enabled and org_runtime._ready(db,ctl,now)
                        if ready:
                            free = min(free,org_capacity.available(db,now,service.config.workers))
                        hints=cloud_events.ready(db,now) if enabled and getattr(swarm,"org_server_capacity",None) else {}
                    # Keep heartbeating while another deployment owns the workspace.
                    # A fresh Start synchronizes before this worker dispatches a turn.
                    if first or (enabled and registered != ctl["epoch"]):
                        first = False
                        if cloud_source.configure(swarm, epoch=ctl["epoch"]) is None:
                            ready = False
                            hints = {}
                        elif enabled:
                            registered = ctl["epoch"]
                    for kind,key in hints.items():
                        task=cloud_sessions.tick if kind==cloud_events.SESSION else cloud_background.tick
                        prior=dispatchers.get(task)
                        if not stop.is_set() and (not prior or prior.done() and not prior.exception()):
                            dispatchers[task]=workers.submit(task,service,hint=key)
                    if ready:
                        for _ in range(free):
                            if not stop.is_set():
                                active.add(workers.submit(org_runtime.process_one,swarm))
                    if not enabled:
                        registered = None
                        revision=None
            except Exception:
                # No provider retries here. Persisted receipts and leases decide
                # which turns remain eligible, including after a cold restart.
                LOG.error("Studio could not advance pending work. Rechecking saved state.")
            delay=min(interval,1 if active else interval)
            now=time.monotonic()
            for scheduled in (maintenance,due):
                if scheduled>now:
                    delay=min(delay,scheduled-now)
            _wait(stop,delay,swarm.db_path,revision)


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
