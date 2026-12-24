"""Background organization worker. No HTTP listener or local state."""
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import signal
import time

from .cloud import configured_service
from . import org_store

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
    """Read queue hints for signed shared services and old receipt settlement."""
    from . import cloud_operations, cloud_requests, org_requests, cloud_public, cloud_signup
    from . import cloud_correspondence, org_correspondence
    for ledger,worker in ((None,cloud_operations),(None,cloud_public),(None,cloud_signup),(org_requests,cloud_requests),
                          (org_correspondence,cloud_correspondence)):
        try:
            if ledger is None:
                due=worker.due(db,swarm,now)
            else:
                due=ledger.installed(db) and db.execute(worker._NEXT,(now,)).fetchone()
            if due:
                yield worker.tick
        except Exception:
            LOG.error("%s check unavailable. Rechecking saved state.",worker.__name__)


def _reap(dispatchers):
    """Drop terminal service futures even if their lane never becomes due again."""
    for task, future in tuple(dispatchers.items()):
        if future.done():
            del dispatchers[task]
            if not future.cancelled() and future.exception():
                LOG.error("Dispatch unavailable. Existing reservations are preserved.")


def _schedule(service, interval, heartbeat):
    """Coordinate shared services. Independent agents own every model call."""
    from . import cloud_mail, cloud_servers, cloud_readings, cloud_email_invites
    swarm=service.swarm
    stop=swarm.org_shutdown
    due=maintenance=0
    reader=getattr(service,"calendar_reader",None)
    dispatchers={}
    # Each service lane has at most one in-flight task. Server batches
    # use a separate bounded pool so long computations cannot block polling.
    with (ThreadPoolExecutor(max_workers=8,thread_name_prefix="server-batch") as batches,
          ThreadPoolExecutor(max_workers=8,thread_name_prefix="studio-services") as workers):
        while not stop.is_set():
            revision=None
            try:
                pulse=time.monotonic()>=due
                if pulse:
                    service.heartbeat()
                    due=time.monotonic()+heartbeat
                polling=pulse or time.monotonic()>=maintenance
                if polling:
                    maintenance=time.monotonic()+interval
                    scheduled=[]
                    if pulse:
                        if getattr(swarm,"org_server_capacity",None):
                            scheduled.append(cloud_servers.tick)
                        if reader is not None:
                            scheduled.append(reader.tick)
                        if cloud_readings.enabled():
                            scheduled.append(cloud_readings.tick)
                    if interval>1 and hasattr(swarm.db_path,"revision"):
                        try:
                            revision=swarm.db_path.revision()
                        except Exception:
                            pass
                    with org_store.database(swarm.db_path) as db:
                        now=int(time.time())
                        scheduled.extend(_external(db,swarm,now))
                        for task,check in ((cloud_mail.tick,lambda:cloud_mail.pending(db,swarm,now)),
                                           (cloud_email_invites.tick,lambda:cloud_email_invites.due(db,service,now))):
                            try:
                                ready=check()
                            except Exception:
                                # The service's own worker rechecks its
                                # approval. A failed hint cannot block other lanes.
                                LOG.error("Service queue check unavailable. Using the normal poll.")
                                ready=True
                            if ready:
                                scheduled.append(task)
                    _reap(dispatchers)
                    for task in scheduled:
                        if stop.is_set() or task in dispatchers:
                            continue
                        dispatchers[task]=(workers.submit(task,service,batches)
                            if task is cloud_servers.tick else workers.submit(task,service))
            except Exception:
                LOG.error("Studio could not advance pending services. Rechecking saved state.")
            delay=interval
            now=time.monotonic()
            for next_at in (maintenance,due):
                if next_at>now:
                    delay=min(delay,next_at-now)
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
                raise SystemExit("External Studio worker unavailable. Check the worker, shared index and database session.") from None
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
