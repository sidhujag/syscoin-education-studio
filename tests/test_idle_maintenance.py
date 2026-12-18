"""Schedule hosted maintenance from the worker's existing read. No live services."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_background, cloud_mail, cloud_pull, cloud_rental, cloud_servers, cloud_sessions
from studio import org_inboxes, org_sessions, org_store as store
from tests import test_external_worker as worker


class IdleMaintenance(TestCase):
    def setUp(self):
        self.mail, self.session = cloud_mail.tick, cloud_sessions.tick
        self.f = f = worker.ExternalWorker()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.service.org_pull = object()
        self.enterContext(patch.object(cloud_pull,"tick",return_value=False))
        self.addCleanup(f.process.assert_not_called)

    def test_idle_after_initial_configuration_only_runs_monitors_on_heartbeat(self):
        f = self.f
        f.run_cycles(7)  # 0, 5, ... 30 seconds
        self.assertEqual(f.reads,[False]*7)
        self.assertEqual(f.service.heartbeat.call_count,2)
        self.assertEqual(cloud_servers.tick.call_count,2)
        self.assertEqual(cloud_rental.tick.call_count,2)
        for mod in (cloud_sessions,cloud_background,cloud_mail,cloud_pull):
            with self.subTest(dispatcher=mod.__name__):
                mod.tick.assert_called_once_with(f.service)

    def connect_inbox(self):
        f = self.f
        start = f.now
        name = f.rows("SELECT name FROM org_members WHERE id='protocol'")[0][0]
        cloud_mail.configure(f.path,"botsinbox",1,True,start,links=[
            dict(member_id="protocol",name=name,account_id="one",address="one@botsinbox.com")])
        return start

    def test_connected_inbox_checks_on_startup_and_when_due(self):
        f = self.f
        start = self.connect_inbox()
        # Reconnection starts at the next second. A successful read advances the poll.
        cloud_mail.tick.side_effect = lambda service:self.mail(service,lambda:f.now)
        with patch.object(org_inboxes,"_read",return_value=[]) as read:
            f.run_cycles(3)
        read.assert_called_once()
        self.assertEqual(f.rows("SELECT checked_at FROM org_accounts"),[(start+5,)])
        self.assertEqual(cloud_mail.tick.call_count,2)

    def test_mail_deadline_crossed_between_snapshot_and_dispatch(self):
        f = self.f
        start = self.connect_inbox()
        f.update(f"UPDATE org_accounts SET next_at={start+11}")
        # At +10 the snapshot shows no work yet. The worker reads the clock at +11.
        cloud_mail.tick.side_effect = lambda service:self.mail(service,lambda:f.now+1)
        with patch.object(org_inboxes,"_read",return_value=[]) as read:
            f.run_cycles(4)
        read.assert_called_once()
        self.assertEqual(f.rows("SELECT checked_at FROM org_accounts"),[(start+11,)])
        self.assertEqual(cloud_mail.tick.call_count,2)

    def test_failed_queue_check_preserves_poll_and_skips_other_empty_queues(self):
        with patch.object(cloud_mail,"pending",side_effect=RuntimeError("private diagnostics")), \
                self.assertLogs("studio.cloud_daemon",level="ERROR") as entries:
            self.f.run_cycles(2)
        self.assertEqual(cloud_mail.tick.call_count,2)
        cloud_pull.tick.assert_called_once_with(self.f.service)
        self.assertNotIn("private diagnostics",str(entries.output))

    def test_creation_request_wakes_mail_without_a_connected_inbox(self):
        f = self.f
        cloud_mail.configure(f.path,"agentmail:protocol",1,True,f.now)
        dispatched = []
        def enqueue(service):
            dispatched.append(f.now)
            if len(dispatched)==1:
                f.update(f"UPDATE org_enrollment SET plan='agentmail:protocol',decided_at={f.now} WHERE member_id='protocol'")
        cloud_mail.tick.side_effect = enqueue
        f.run_cycles(2)
        self.assertEqual(f.reads,[False,False])
        self.assertEqual(dispatched,[f.now-10,f.now-5])

    def test_stop_still_reconciles_an_expired_session_without_resend(self):
        f = self.f
        model = f.swarm.org_api_model
        f.swarm.org_parallelism = 1
        with store.database(f.path,write=True) as db:
            org_sessions.configure(db,f.now,dict(daily=100,revision=0,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)
            actor = store.member(db,"engineering")
            turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES('engineering',0,?,?,?,'completed')""",(f.now,f.now+60,model)).lastrowid
            context = {}
            org_sessions.attach(db,actor,f.now,context,dict(properties={},required=[]))
            org_sessions.stage(db,actor,turn,f.now,context,
                dict(kind="review",title="Check",brief="Review the example.",cents=25,helpers=0))
            db.execute("UPDATE org_sessions SET state='unknown',started=?,cancel=1",(f.now,))
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        f.now += store.DAY
        start, polls = f.now, []
        f.update(f"UPDATE org_sessions SET due={start+11}")
        def reconcile(service):
            polls.append(f.now-start)
            return self.session(service,lambda:f.now)
        cloud_sessions.tick.side_effect = reconcile
        f.run_cycles(5)
        self.assertEqual(f.rows("SELECT state FROM org_sessions"),[("unresolved",)])
        self.assertEqual(polls,[0,10,15])
