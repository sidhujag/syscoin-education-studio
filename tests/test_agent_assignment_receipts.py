"""Retire the exact task when its last uncertain model receipt settles."""
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_assignment, agent_inference as ai, agent_iterative, agent_local
from tests import test_agent_assignment as assignment


class ReceiptCases:
    def setUp(self):
        f = self.f = assignment.Assigned()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def interrupted(self):
        f = self.f
        f.prepare(); goal = f.start()
        original = type(f.agent).store
        class LostRelease:
            def __init__(self, db):
                self.db = db
            def __getattr__(self, name):
                return getattr(self.db, name)
            def execute(self, sql, *args, **kwargs):
                if "UPDATE goals SET lease='',deadline=0 WHERE lease=?" in sql:
                    raise RuntimeError("Lost process before lease release.")
                return self.db.execute(sql, *args, **kwargs)
        @contextmanager
        def store(agent, write=False):
            with original(agent, write=write) as db:
                yield LostRelease(db) if write else db
        f.model.side_effect = KeyboardInterrupt("Lost process after provider reservation.")
        with patch.object(type(f.agent), "store", store), self.assertRaisesRegex(RuntimeError, "before lease release"):
            f.wake()
        cold = f.w.reopen(0)
        with cold.store() as db:
            state,lease,deadline = db.execute("SELECT state,lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual(state, agent_iterative.READY)
            self.assertTrue(lease)
            request, = db.execute("""SELECT r.request_id FROM agent_model_runs r
                JOIN agent_model_steps s USING(actor,usage_ref)
                WHERE s.goal=? AND r.state='unknown'""", (goal,)).fetchone()
        self.assertEqual(f.model.call_count,3)
        return cold,goal,lease,deadline,request

    def settle(self, cold, request, now, *, text=""):
        with cold.store(write=True) as db:
            return ai.reconcile(db,cold.actor,request,now=now,evidence="confirmed-original-provider-receipt",
                                spent_micros=0,text=text)

    def ready(self, cold, goal, lease):
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?", (goal,)).fetchone()),
                             (agent_iterative.READY,lease))

    def inflight_settlement(self, *, stop=True, failed=False, disable=False, unresolved=False):
        f=self.f
        f.prepare(); goal=f.start()
        cold=f.w.reopen(0)
        request=[]
        response="Original confirmed task answer."
        def provider(*args,**kwargs):
            with cold.store() as db:
                state,lease=db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()
                self.assertEqual(state,agent_iterative.READY)
                self.assertTrue(lease)
                key,=db.execute("""SELECT r.request_id FROM agent_model_runs r
                    JOIN agent_model_steps s USING(actor,usage_ref)
                    WHERE s.goal=? AND r.state='unknown'""",(goal,)).fetchone()
                request.append(key)
            if stop:
                self.assertEqual(f.status(stop=True)["work"]["state"],"unknown")
            if disable:
                self.assertFalse(cold.continuation(False)["enabled"])
                with cold.store() as db:
                    self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                                     ("unknown",""))
            else:
                cold.resume(recover=True)
                self.ready(cold,goal,"")
            if unresolved:
                raise TimeoutError("Original provider receipt remains unconfirmed.")
            if failed:
                # Plain prose is a valid answer. An unoffered action must fail.
                return assignment.agent_models.NativeTurn("",dict(
                    id="invalid-call",name="unoffered_action",arguments={})),(93,17)
            return assignment.agent_models.NativeTurn(response),(93,17)
        f.model.side_effect=provider
        original=agent_local.run
        def lost(*args,**kwargs):
            result=original(*args,**kwargs)
            if kwargs.get("goal")!=goal:
                return result
            self.assertEqual(result["state"],"unknown" if unresolved else "failed" if failed else "interrupted")
            with cold.store() as db:
                self.assertEqual(db.execute("SELECT lease FROM goals WHERE id=?",(goal,)).fetchone()[0],"")
                receipt=ai.receipt(db,cold.actor,request[0])
                self.assertEqual(receipt["state"],"unknown" if unresolved else "failed" if failed else "completed")
                if not failed and not unresolved:
                    self.assertEqual(receipt["text"],response)
            raise RuntimeError("Lost process after the original receipt settled.")
        with patch.object(agent_local,"run",lost), self.assertRaisesRegex(RuntimeError,"after the original receipt settled"):
            f.wake()
        self.assertEqual(f.model.call_count,3)
        return cold,goal,request[0]

    def test_inflight_completed_receipt_retires_its_stopped_assignment(self):
        cold,goal,request=self.inflight_settlement()
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_inflight_failed_receipt_retires_its_stopped_assignment(self):
        cold,goal,request=self.inflight_settlement(failed=True)
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_revoked_stopped_assignment_no_longer_reports_known_receipt_as_unknown(self):
        cold,goal,request=self.inflight_settlement(disable=True)
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_revoked_stopped_assignment_preserves_truly_unknown_receipt(self):
        cold,goal,request=self.inflight_settlement(disable=True,unresolved=True)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("unknown",""))
            self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"unknown")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_inflight_completed_receipt_keeps_its_active_assignment(self):
        cold,goal,request=self.inflight_settlement(stop=False)
        self.ready(cold,goal,"")
        self.assertEqual(self.f.wake(),"ready")
        self.assertEqual(self.f.status()["last"],"work-retained")
        self.assertEqual(self.f.model.call_count,3)
        with cold.store() as db:
            self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"completed")
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"completed")

    def settle_before_release(self, *, recover=False, unresolved=False, stop=True, deferred=False, crash=False, failed=False):
        f=self.f
        f.prepare();goal=f.start()
        cold=f.w.reopen(0)
        original=type(f.agent).store
        seen=[]
        if deferred:
            other=cold.goal("Unrelated deferred local work",text="A separate observation.")
            with cold.store(write=True) as db:
                other_deadline=agent_local.now()+3600
                db.execute("UPDATE goals SET deadline=? WHERE id=?",(other_deadline,other))
                other_state=db.execute("SELECT state FROM goals WHERE id=?",(other,)).fetchone()[0]
        def provider(*args,**kwargs):
            if stop:
                self.assertEqual(f.status(stop=True)["work"]["state"],"unknown")
            raise TimeoutError("Original provider acknowledgment lost.")
        f.model.side_effect=provider
        class WatchWait:
            def __init__(self,db,changed):
                self.db,self.changed=db,changed
            def __getattr__(self,name):
                return getattr(self.db,name)
            def execute(self,sql,*args,**kwargs):
                if crash and seen and "UPDATE goals SET lease='',deadline=0 WHERE lease=?" in sql:
                    raise RuntimeError("Lost process before the settled lease release.")
                result=self.db.execute(sql,*args,**kwargs)
                if ("UPDATE goals SET state=?,reason=? WHERE lease=?" in sql
                        and args[0][0]=="unknown" and result.rowcount):
                    self.changed.append(True)
                return result
        @contextmanager
        def store(agent,write=False):
            changed=[]
            with original(agent,write=write) as db:
                yield WatchWait(db,changed) if write else db
            if changed:
                # The real unknown state is durable but the original
                # worker's lease has not yet reached its finally release.
                with original(cold,write=True) as db:
                    state,lease,deadline=db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()
                    self.assertEqual(state,"unknown")
                    self.assertTrue(lease and deadline>agent_local.now())
                    request=agent_local.decision_key(cold.identity,goal,0)
                    self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"unknown")
                    if not unresolved:
                        receipt=ai.reconcile(db,cold.actor,request,now=agent_local.now(),
                            evidence="confirmed-before-worker-release",spent_micros=0,
                            text="" if failed else "The original provider returned an answer.")
                        self.assertEqual(receipt["state"],"failed" if failed else "completed")
                    self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                                     ("unknown",lease))
                    seen.append(request)
                if recover:
                    cold.resume(recover=True)
                    if deferred:
                        with original(cold) as db:
                            self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(other,)).fetchone()),
                                             (other_state,"",other_deadline))
        with patch.object(type(f.agent),"store",store):
            if crash:
                with self.assertRaisesRegex(RuntimeError,"before the settled lease release"):
                    f.wake()
            else:
                f.wake()
        self.assertEqual(len(seen),1)
        self.assertEqual(f.model.call_count,3)
        return cold,goal,seen[0]

    def test_known_receipt_before_normal_lease_release_retires_stopped_assignment(self):
        cold,goal,request=self.settle_before_release()
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_known_receipt_before_explicit_lease_recovery_retires_stopped_assignment(self):
        cold,goal,request=self.settle_before_release(recover=True)
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_unknown_receipt_before_normal_release_stays_unresolved(self):
        cold,goal,request=self.settle_before_release(unresolved=True)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("unknown",""))
            self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"unknown")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def test_explicit_release_keeps_active_assignment_and_preserves_deferred_deadline(self):
        cold,goal,request=self.settle_before_release(recover=True,stop=False,deferred=True)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("unknown",""))
            self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"completed")
        self.assertEqual(self.f.status()["state"],"active")
        self.assertEqual(self.f.model.call_count,3)

    def test_unknown_receipt_before_explicit_release_stays_unresolved(self):
        cold,goal,request=self.settle_before_release(recover=True,unresolved=True)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("unknown",""))
            self.assertEqual(ai.receipt(db,cold.actor,request)["state"],"unknown")
        self.assertEqual(self.f.wake(),"idle")
        self.assertEqual(self.f.model.call_count,3)

    def _expired_unknown_lease(self, *, unresolved=False, stop=True, failed=False):
        cold,goal,request=self.settle_before_release(crash=True,unresolved=unresolved,stop=stop,failed=failed)
        with cold.store() as db:
            state,lease,deadline=db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(state,"unknown")
            self.assertTrue(lease and deadline>agent_local.now())
            receipt=ai.receipt(db,cold.actor,request)
            self.assertEqual(receipt["state"],"unknown" if unresolved else "failed" if failed else "completed")
        with patch.object(agent_local,"now",return_value=deadline-1):
            self.assertEqual(cold.run()["state"],"idle")
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("unknown",lease,deadline))
        with patch.object(agent_local,"now",return_value=deadline+1):
            self.assertEqual(cold.run()["state"],"idle")
            self.assertEqual(cold.run()["state"],"idle")
        with cold.store() as db:
            self.assertEqual(ai.receipt(db,cold.actor,request),receipt)
            if unresolved or not stop:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                 ("unknown",lease,deadline))
        if stop and not unresolved:
            self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.f.model.call_count,3)

    def _disable_after_lost_release(self, *, failed=False, unresolved=False):
        cold,goal,request=self.settle_before_release(crash=True,failed=failed,unresolved=unresolved)
        with cold.store() as db:
            receipt=ai.receipt(db,cold.actor,request)
            lease,deadline=db.execute("SELECT lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()
        self.assertTrue(lease and deadline>agent_local.now())
        self.assertEqual(receipt["state"],"unknown" if unresolved else "failed" if failed else "completed")
        self.assertEqual(receipt["dispatches"],1)

        def check():
            with self.f.w.reopen(0).store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                                 ("unknown" if unresolved else "held","",0))
                self.assertEqual(ai.receipt(db,cold.actor,request),receipt)
                self.assertFalse(db.execute("SELECT 1 FROM checkpoints WHERE goal=?",(goal,)).fetchone())

        with patch.object(agent_local,"now",return_value=deadline-1):
            self.assertFalse(cold.continuation(False)["enabled"])
            check()
        with patch.object(agent_local,"now",return_value=deadline+1):
            worker=self.f.w.reopen(0)
            self.assertEqual(worker.run()["state"],"idle")
            worker.resume(recover=True)
            check()
        self.assertEqual(self.f.status()["calls"],3)
        self.assertEqual(self.f.model.call_count,3)
        self.assertFalse(any(e["step"]=="submit" for e in self.f.history()["events"]))

    def test_disable_after_lost_release_retires_completed_assignment(self):
        self._disable_after_lost_release()

    def test_disable_after_lost_release_retires_failed_assignment(self):
        self._disable_after_lost_release(failed=True)

    def test_disable_after_lost_release_preserves_unsettled_receipt(self):
        self._disable_after_lost_release(unresolved=True)

    def test_expired_unknown_lease_with_settled_receipt_retires_stopped_assignment(self):
        self._expired_unknown_lease()

    def test_expired_unknown_lease_with_failed_receipt_retires_stopped_assignment(self):
        self._expired_unknown_lease(failed=True)

    def test_expired_unknown_lease_preserves_unresolved_original_receipt(self):
        self._expired_unknown_lease(unresolved=True)

    def test_expired_unknown_lease_preserves_active_assignment(self):
        self._expired_unknown_lease(stop=False)

    def test_stopped_assignment_settles_after_explicit_recovery(self):
        cold,goal,lease,deadline,request = self.interrupted()
        self.assertEqual(self.f.status(stop=True)["work"]["state"],"unknown")
        cold.resume(recover=True)
        self.ready(cold,goal,"")
        self.assertEqual(cold.run()["state"],"idle")
        self.ready(cold,goal,"")
        settled = self.settle(cold,request,deadline+1)
        self.assertEqual(settled["state"],"failed")
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.settle(cold,request,deadline+1),settled)
        self.assertEqual(self.f.model.call_count,3)

    def test_active_assignment_settlement_does_not_retire_its_work(self):
        cold,goal,lease,deadline,request = self.interrupted()
        cold.resume(recover=True)
        self.assertEqual(self.settle(cold,request,deadline+1)["state"],"failed")
        self.ready(cold,goal,"")
        self.assertEqual(cold.run()["state"],"idle")
        self.ready(cold,goal,"")
        self.assertEqual(self.f.model.call_count,3)

    def test_unexpired_retired_lease_remains_owned_until_cold_expiry(self):
        cold,goal,lease,deadline,request = self.interrupted()
        self.assertEqual(self.f.status(stop=True)["work"]["state"],"unknown")
        self.assertEqual(self.settle(cold,request,deadline+1)["state"],"failed")
        self.ready(cold,goal,lease)
        with patch.object(agent_local,"now",return_value=deadline-1):
            self.assertEqual(cold.run()["state"],"idle")
        self.ready(cold,goal,lease)
        with patch.object(agent_local,"now",return_value=deadline+1):
            self.assertEqual(cold.run()["state"],"idle")
        self.f.held_assignment(goal,"The initiative approval was stopped.")

    def test_retired_assignment_preserves_completed_receipt_without_replay(self):
        cold,goal,lease,deadline,request = self.interrupted()
        self.assertEqual(self.f.status(stop=True)["work"]["state"],"unknown")
        cold.resume(recover=True)
        receipt = self.settle(cold,request,deadline+1,text="Original provider returned a usable answer.")
        self.assertEqual((receipt["state"],receipt["text"]),("completed","Original provider returned a usable answer."))
        self.f.held_assignment(goal,"The initiative approval was stopped.")
        self.assertEqual(self.settle(cold,request,deadline+1,text=receipt["text"]),receipt)
        self.assertEqual(self.f.model.call_count,3)


class LocalAssignmentReceipts(ReceiptCases, TestCase):

    def test_settlement_seek_skips_unrelated_future_and_terminal_goals(self):
        cold,goal,lease,deadline,request = self.interrupted()
        self.assertEqual(self.f.status(stop=True)["work"]["state"],"unknown")
        cold.resume(recover=True)
        with cold.store(write=True) as db:
            ref = ai.receipt(db,cold.actor,request)["usage_ref"]
            def work():
                ticks=[]
                db.set_progress_handler(lambda: ticks.append(1) or 0,100)
                try: agent_assignment.recover_settled(db,cold.actor,ref)
                finally: db.set_progress_handler(None,0)
                return len(ticks)
            small=work()
            db.execute("SAVEPOINT history")
            db.execute("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO goals SELECT 'future-'||i,objective,brief,memories,context,tool,arguments,
                step,phase,state,reason,result,created,'',? FROM n CROSS JOIN goals WHERE id=?""",(deadline+7200,goal))
            db.execute("""INSERT INTO agent_goal_loops SELECT g.id,json_remove(l.config,'$.assignment'),
                l.route,l.effort,l.offer,'' FROM goals g CROSS JOIN agent_goal_loops l ON l.goal=?
                WHERE g.id GLOB 'future-*'""",(goal,))
            db.execute("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<12000)
                INSERT INTO goals SELECT 'terminal-'||i,objective,brief,memories,context,tool,arguments,
                step,'done','completed','',result,created,'',0 FROM n CROSS JOIN goals WHERE id=?""",(goal,))
            db.execute("INSERT INTO reserved_goals SELECT id FROM goals WHERE id GLOB 'terminal-*'")
            db.execute("""INSERT INTO goal_operations SELECT 'task-work-'||id,'fixture-terminal',id
                FROM goals WHERE id GLOB 'terminal-*'""")
            db.execute("""INSERT INTO agent_goal_loops SELECT g.id,l.config,l.route,l.effort,l.offer,''
                FROM goals g CROSS JOIN agent_goal_loops l ON l.goal=? WHERE g.id GLOB 'terminal-*'""",(goal,))
            self.assertLess(work(),small+100)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],agent_iterative.READY)
            db.execute("ROLLBACK TO history")
            db.execute("RELEASE history")
        self.assertEqual(self.settle(cold,request,deadline+1)["state"],"failed")
        self.f.held_assignment(goal,"The initiative approval was stopped.")
