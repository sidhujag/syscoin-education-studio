"""Background organization worker. No HTTP listener or local state."""
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import signal
import time

from .cloud import configured_service
from . import cloud_source, org_capacity, org_runtime, org_store

LOG = logging.getLogger(__name__)


from .org_semantic import hosted_index as _memory_index


def _remote():
    remote = os.getenv("STUDIO_REMOTE_WORKER") == "1"
    if remote and os.getenv("VERCEL") == "1":
        raise RuntimeError("Start the external Studio worker on the database host.")
    return remote


def _check_session(pg, pid):
    # Never reacquire after connection loss. A replacement may already own it.
    if not pg.execute("""SELECT 1 FROM pg_locks WHERE pid=pg_backend_pid() AND pid=%s
            AND locktype='advisory' AND granted AND objsubid=2
            AND classid=hashtext(current_schema())::oid AND objid=hashtext('studio_daemon')::oid""",
            (pid,)).fetchone():
        raise RuntimeError("The Studio worker session changed.")


def _remote_run(service, interval, heartbeat):
    """One owner per workspace across deployments, including the Meet host."""
    from . import pg_encoder
    swarm = service.swarm
    stop = swarm.org_shutdown
    with service.pool.listener() as pg:
        pg.execute("SET statement_timeout='2s'; SET idle_session_timeout='60s'")
        locked,pid = pg.execute("""SELECT pg_try_advisory_lock(
            hashtext(current_schema()),hashtext('studio_daemon')), pg_backend_pid()""").fetchone()
        if not locked:
            raise RuntimeError("A Studio worker already owns this workspace.")
        if stop.is_set():
            return
        index = _memory_index()
        encoder = getattr(index,"encoder",None)
        if encoder is None:
            raise RuntimeError("The external worker needs a local memory model.")
        try:
            if getattr(encoder,"remote",False) is True or getattr(encoder,"tag",None) != pg_encoder.MODEL:
                raise RuntimeError("Unsupported local memory model.")
            _check_session(pg,pid)
            swarm.org_index = index

            def required(fn, *args, **kwargs):
                if stop.is_set():
                    return
                try:
                    fn(*args, **kwargs)
                    if not stop.is_set():
                        raise RuntimeError("A required Studio worker stopped early.")
                finally:
                    stop.set()

            with ThreadPoolExecutor(max_workers=4,thread_name_prefix="studio") as workers:
                try:
                    jobs = [workers.submit(required,pg_encoder.serve,service.pool,swarm.db_path.record_namespace,
                                           service.config.deployment,encoder,stop),
                            workers.submit(required,index.run,swarm.db_path,stop,close=False)]
                    if getattr(service,"calendar_reader",None) is not None:
                        from . import cloud_meet_host
                        jobs.append(workers.submit(required,cloud_meet_host.run,service))
                    jobs.append(workers.submit(required,_schedule,service,interval,heartbeat))
                    check = time.monotonic()+3
                    while any(not job.done() for job in jobs):
                        # Detect a closed socket promptly and keep the session
                        # alive through a long drain of already authorized work.
                        list(pg.notifies(timeout=.2,stop_after=1))
                        if time.monotonic()>=check:
                            _check_session(pg,pid)
                            check = time.monotonic()+3
                finally:
                    stop.set()
            for job in jobs:
                job.result()
        finally:
            swarm.org_index = None
            encoder.close()


def run(service, *, interval=5, heartbeat=30):
    remote = _remote()
    swarm = service.swarm
    if not hasattr(service,"org_pull"):
        from . import cloud_github
        service.org_pull = cloud_github.factory()
    if remote:
        return _remote_run(service,interval,heartbeat)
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


def _external(db,swarm,now):
    """Reuse the scheduler snapshot. Idle installations need no extra connections."""
    from . import cloud_operations, cloud_requests, cloud_public, org_requests
    from . import cloud_correspondence, cloud_signup, org_correspondence
    # Process interrupted reservations even after Stop. The worker rechecks
    # authorizations under its own write lock and again at dispatch.
    for ledger,worker in ((None,cloud_operations),(org_requests,cloud_requests),
                          (org_correspondence,cloud_correspondence),(None,cloud_public),(None,cloud_signup)):
        try:
            if ledger is None:
                due=worker.due(db,swarm,now)
            else:
                due=ledger.installed(db) and db.execute(worker._NEXT,(now,)).fetchone()
            if due:
                yield worker.tick
        except Exception:
            LOG.error("%s check unavailable. Rechecking saved state.",worker.__name__)


def _pollers(db, until, queues):
    """Skip empty queues using the scheduler read. Each tick still checks its own lease."""
    for queue in queues:
        try:
            if not queue.pending(db,until):
                continue
        except Exception:
            # A failed hint must not suppress recovery or stall unrelated work.
            LOG.error("%s queue check unavailable. Using the normal poll.",queue.__name__)
        yield queue.tick


def _schedule(service, interval, heartbeat):
    swarm = service.swarm
    first, registered = True, None
    stop = swarm.org_shutdown
    active = set()
    due = 0
    maintenance = 0
    from . import cloud_background, cloud_pull, cloud_rental, cloud_sessions, cloud_mail, cloud_servers, cloud_events, cloud_readings
    queues = (cloud_sessions, cloud_background, cloud_mail)
    if getattr(service,"org_pull",None) is not None:
        queues += (cloud_pull,)
    monitors = (cloud_rental.tick, cloud_servers.tick)
    reader = getattr(service,"calendar_reader",None)
    calendar = (reader.tick,) if reader is not None else ()
    dispatchers = {}
    # Leave space for public readings and all five external ledgers, even
    # while regular model turns occupy every authorized organization slot.
    extra = len(monitors)+len(queues)+len(calendar)+6
    with (ThreadPoolExecutor(max_workers=8,thread_name_prefix="server-batch") as batches,
          ThreadPoolExecutor(max_workers=service.config.workers+extra,thread_name_prefix="organization") as workers):
        while not stop.is_set():
            revision=None
            try:
                for job in tuple(active):
                    if job.done():
                        active.remove(job)
                        try:
                            job.result()
                        finally:
                            # A failed Future retains the turn through its traceback.
                            # The scheduler can sit idle here for hours.
                            del job
                pulse = time.monotonic() >= due
                if pulse:
                    service.heartbeat()
                    due = time.monotonic()+heartbeat
                scheduled = ()
                polling = getattr(swarm,"org_server_capacity",None) and (pulse or time.monotonic()>=maintenance)
                if polling:
                    maintenance=time.monotonic()+interval
                    if pulse:
                        scheduled = monitors + ((cloud_readings.tick,) if cloud_readings.enabled() else ())
                free = service.config.workers-len(active)
                # Don't start a second scheduler in the API. The transaction in
                # process_one checks the latest plan again at claim and send.
                if free or polling:
                    # Read this *before* planning so a concurrent owner post can't fall between
                    # the scheduling decision and the start of the watch.
                    if free and interval>1 and hasattr(swarm.db_path,"revision"):
                        try:
                            revision=swarm.db_path.revision()
                        except Exception:
                            pass  # A hint failure does not prevent a normal scheduling attempt.
                    with org_store.database(swarm.db_path) as db:
                        now = int(time.time())
                        ctl = org_store.settings(db)
                        enabled = org_runtime.api_authorized(db,swarm)
                        configure = first or (enabled and registered != ctl["epoch"])
                        ready = free and enabled and org_runtime._ready(db,ctl,now)
                        if ready:
                            free = min(free,org_capacity.available(db,now,service.config.workers))
                        hints=cloud_events.ready(db,now) if free and enabled and getattr(swarm,"org_server_capacity",None) else {}
                        # Standby revisions still heartbeat. Only the pinned worker
                        # maintains a running team. Stop must still drain receipts.
                        if ctl["enabled"] and not enabled:
                            scheduled = ()
                        elif polling:
                            # Configuration can change the workspace after this read.
                            # Otherwise include work coming due in the next interval.
                            scheduled += (tuple(q.tick for q in queues) if configure else
                                          tuple(_pollers(db,now+interval,queues)))
                            scheduled += tuple(_external(db,swarm,now))
                            from . import cloud_assembly, cloud_email_invites
                            if cloud_assembly.due(db,service,now):
                                scheduled += (cloud_assembly.tick,)
                            if cloud_email_invites.due(db,service,now):
                                scheduled += (cloud_email_invites.tick,)
                    # Keep heartbeating while another deployment owns the workspace.
                    # A fresh Start synchronizes before this worker dispatches a turn.
                    if configure:
                        first = False
                        if cloud_source.configure(swarm, epoch=ctl["epoch"]) is None:
                            ready = False
                            hints = {}
                        elif enabled:
                            registered = ctl["epoch"]
                    # A stopped team can still monitor Calendar. A running one
                    # needs the current worker, including after a cold Start.
                    if calendar and polling and pulse and (not ctl["enabled"] or (enabled and registered==ctl["epoch"])):
                        scheduled += calendar
                    for task in scheduled:
                        prior=dispatchers.get(task)
                        if stop.is_set() or prior and not prior.done():
                            continue
                        if prior and prior.exception():
                            LOG.error("Dispatch unavailable. Existing reservations are preserved.")
                        dispatchers[task]=workers.submit(task,service,batches) if task is cloud_servers.tick else workers.submit(task,service)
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
        remote = _remote()
        if remote:
            from . import cloud_worker
            service = cloud_worker.connect()
        else:
            service = configured_service()
    except Exception:
        raise SystemExit("Check production Studio variables and PostgreSQL connectivity.") from None

    def shutdown(*_):
        service.swarm.org_shutdown.set()

    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        if remote:
            try:
                return run(service)
            except Exception:
                raise SystemExit("External Studio worker unavailable. Check the worker, model and database session.") from None
        # Calendar and the separately authorized Meet host keep working
        # when the ordinary organization scheduler is stopped.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="meet") as host:
            if getattr(service, "calendar_reader", None) is not None:
                from . import cloud_meet_host
                host.submit(cloud_meet_host.run, service)
            try:
                run(service)
            finally:
                service.swarm.org_shutdown.set()
    finally:
        service.pool.close()


if __name__=="__main__":
    main()
