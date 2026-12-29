"""Exact managed session recovery after SDK setup. No live network."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_inference as ai, agent_managed as managed
from studio.agent import Agent
from tests import test_agent_managed as fixture
from tests.test_agent_model_pool import MODEL


class Recovery:
    def setUp(self):
        pool = self.enterContext(self.pool()) if self.postgres else None
        self.s = s = fixture.Sessions()
        self.addCleanup(s.doCleanups)
        s.setUp()
        if pool is not None:
            self.fleet = agent_cloud.Fleet(pool, b"b"*32)
            s.agent = Agent.create(self.fleet.slot("managed-recovery"), "Recovery")
        self.agent = s.agent
        s.grant()

    def pool(self):
        from tests.pg_fixture import pg_pool
        return pg_pool()

    def _revoked(self, lost):
        s = self.s
        s.lose = lost
        self.assertEqual(s.use()["state"], "waiting")
        if lost:
            self.assertFalse(managed.status(self.agent, "sample")["session"])
        before = list(s.wire)

        def revoke_then_client(**kw):
            with self.agent.store(write=True) as db:
                ai.revoke(db, self.agent.actor, MODEL)
            return s.client(**kw)

        s.api.side_effect = revoke_then_client
        state = s.settle()
        self.assertEqual(s.wire, before)
        self.assertEqual(state, "unknown")
        self.assertEqual(s.window(), (1, 80000, 1))
        self.assertEqual(len(s.records), 1)
        s.api.side_effect = s.client
        self.assertEqual(s.settle(), "unknown")
        self.assertEqual(s.wire, before)

    def test_revoked_exact_session_during_client_setup(self):
        self._revoked(False)

    def test_revoked_lost_creation_during_client_setup(self):
        self._revoked(True)

    def test_replaced_lease_before_recovery_never_reads_old_job(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")
        before = list(s.wire)
        successor = []

        def replace_then_client(**kw):
            s.now += 91
            successor.append(managed._claim(self.agent))
            return s.client(**kw)

        s.api.side_effect = replace_then_client
        self.assertEqual(s.settle(), "unknown")
        self.assertEqual(s.wire, before)
        self.assertEqual(len(successor), 1)
        self.assertIsNotNone(successor[0])
        self.assertEqual(s.window(), (1, 80000, 1))
        s.api.side_effect = s.client
        managed._step(self.agent, successor[0])
        self.assertEqual(managed.status(self.agent, "sample")["state"], "completed")
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(sum(v == "POST" for v, _, _ in s.wire), 1)

    def test_pause_during_client_setup_allows_original_receipt_only(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")

        def pause_then_client(**kw):
            self.agent.pause()
            return s.client(**kw)

        s.api.side_effect = pause_then_client
        self.assertEqual(s.settle(), "failed")
        self.assertEqual([(verb,path) for verb,path,_ in s.wire],
                         [("POST",""),("GET","/sess_1"),("GET","/sess_1/turns"),("GET","/sess_1")])
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(s.use(), {"state": "held"})


    def test_cancel_during_client_setup_allows_original_receipt_only(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")

        def cancel_then_client(**kw):
            self.assertTrue(managed.cancel(self.agent, "sample")["cancel"])
            return s.client(**kw)

        s.api.side_effect = cancel_then_client
        self.assertEqual(s.settle(), "failed")
        self.assertEqual([(verb,path) for verb,path,_ in s.wire],
                         [("POST",""),("GET","/sess_1"),("GET","/sess_1/turns"),("GET","/sess_1")])
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(s.use(), {"state": "held"})


    def _lost_receipt_after_pause_or_cancel(self, kind):
        s=self.s
        s.lose=True
        self.assertEqual(s.use()["state"],"waiting")
        self.assertFalse(managed.status(self.agent,"sample")["session"])

        def change_then_client(**kw):
            self._change(kind)
            return s.client(**kw)

        s.api.side_effect=change_then_client
        self.assertEqual(s.settle(),"failed")
        self.assertEqual([(verb,path) for verb,path,_ in s.wire],
                         [("POST",""),("GET",""),("GET","/sess_1/turns"),("GET","/sess_1")])
        self.assertEqual(s.window(),(1,30000,0))
        self.assertEqual(s.use(),{"state":"held"})
        self.assertEqual(len(s.records),1)
        with self.agent.store() as db:
            row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
            self.assertEqual(row["text"],"")

    def test_paused_lost_creation_can_list_only_original_receipt(self):
        self._lost_receipt_after_pause_or_cancel("pause")

    def test_cancelled_lost_creation_can_list_only_original_receipt(self):
        self._lost_receipt_after_pause_or_cancel("cancel")

    def _change(self, kind):
        s = self.s
        if kind=="revoke":
            with self.agent.store(write=True) as db:
                ai.revoke(db,self.agent.actor,MODEL)
        elif kind=="lease":
            s.now += 91
            return managed._claim(self.agent)
        elif kind=="pause":
            self.agent.pause()
        else:
            self.assertTrue(managed.cancel(self.agent,"sample")["cancel"])

    def _result_boundary(self, kind, *, paginate=False):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")
        receive = s.handle
        changed = []

        def after_page(request):
            response = receive(request)
            if request.url.path.endswith("/turns") and not changed:
                changed.append(self._change(kind))
                if paginate:
                    # The next GET would carry a real cursor in this response.
                    body = response.json()
                    body["has_more"] = True
                    return fixture.httpx2.Response(200,json=body)
            return response

        with patch.object(s,"handle",side_effect=after_page):
            state=s.settle()
        self.assertEqual(len(changed),1)
        expected=[("POST",""),("GET","/sess_1"),("GET","/sess_1/turns")]
        if kind in ("pause","cancel"):
            expected.append(("GET","/sess_1"))  # Final meter only; never result items.
        self.assertEqual([(verb,path) for verb,path,_ in s.wire],expected)
        if kind=="lease":
            self.assertEqual(state,"unknown")
            self.assertEqual(s.window(),(1,80000,1))
            self.assertIsNotNone(changed[0])
            managed._step(self.agent,changed[0])
            self.assertEqual(managed.status(self.agent,"sample")["state"],"completed")
            self.assertEqual(s.use()["response"],s.answer)
        elif kind=="revoke":
            # The previous idle meter is not authoritative after a turn survey.
            self.assertEqual(state,"unknown")
            self.assertEqual(s.window(),(1,80000,1))
            self.assertEqual(s.use(),{"state":"held"})
            self.assertEqual(s.settle(),"unknown")
            self.assertEqual([(verb,path) for verb,path,_ in s.wire],expected)
        else:
            self.assertEqual(state,"failed")
            self.assertEqual(s.use(),{"state":"held"})
            with self.agent.store() as db:
                row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
                self.assertEqual(row["text"],"")
        if kind!="revoke":
            self.assertEqual(s.window(),(1,30000,0))
        self.assertEqual(sum(verb=="POST" for verb,_,_ in s.wire),1)

    def test_revoked_key_between_result_collections_stops_next_read(self):
        self._result_boundary("revoke")

    def test_revoked_key_between_cursor_pages_stops_next_read(self):
        self._result_boundary("revoke",paginate=True)

    def test_replaced_lease_between_result_pages_stops_old_reader(self):
        self._result_boundary("lease")

    def test_paused_result_reader_keeps_terminal_cost_without_more_data(self):
        self._result_boundary("pause")

    def test_cancelled_result_reader_keeps_terminal_cost_without_more_data(self):
        self._result_boundary("cancel")


    def _operator_stopped_meter(self, kind, first, final, *, before=False, unavailable=False):
        s=self.s
        self.assertEqual(s.use()["state"],"waiting")
        if before:
            self._change(kind)
        receive=s.handle
        reads=[]
        def during_terminal(request):
            path=request.url.path
            reads.append(path)
            if path.endswith("/items"):
                self.fail("Receipt-only recovery must not read report text")
            if path.endswith("/turns"):
                if not before:
                    self._change(kind)
                s.records[0]["spend_control"]["consumed"]=final
            if unavailable and path.endswith("/sess_1") and reads.count(path)==2:
                raise TimeoutError("Final meter not yet available")
            return receive(request)
        with patch.object(s,"handle",side_effect=during_terminal):
            self.assertEqual(s.settle(first),"unknown" if unavailable else "failed")
        self.assertEqual([path.rsplit("/sessions",1)[1] for path in reads],
                         ["/sess_1","/sess_1/turns","/sess_1"])
        if unavailable:
            # Until settlement the payer holds the original reservation.
            # The job tracks the observed peak in cents, even above that cap.
            self.assertEqual(s.window(),(1,80000,1))
            with self.agent.store() as db:
                row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
                self.assertEqual((row["peak"],row["cost"],row["text"]),(first,None,""))
            self.assertEqual(s.settle(final),"failed")
        self.assertEqual(s.use(),{"state":"held"})
        self.assertEqual(s.window(),(1,final*10000,0))
        self.assertIsNone(managed.reconcile(Agent(self.agent.path)))
        self.assertEqual(len(s.records),1)
        self.assertEqual(sum(v=="POST" and not path for v,path,_ in s.wire),1)
        self.assertFalse(any(path.endswith("/items") for _,path,_ in s.wire))
        with self.agent.store() as db:
            row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
            self.assertEqual((row["text"],row["cost"]),("",final*10000))

    def test_paused_before_idle_rechecks_original_terminal_meter(self):
        self._operator_stopped_meter("pause",7,9,before=True)

    def test_paused_during_terminal_turns_rechecks_original_meter(self):
        self._operator_stopped_meter("pause",7,9)

    def test_cancelled_during_terminal_turns_rechecks_original_meter(self):
        self._operator_stopped_meter("cancel",9,11)

    def test_paused_over_cap_during_terminal_turns_rechecks_original_meter(self):
        self._operator_stopped_meter("pause",9,11)

    def test_cancelled_below_cap_during_terminal_turns_rechecks_original_meter(self):
        self._operator_stopped_meter("cancel",7,9)

    def test_paused_terminal_still_withholds_eligible_report(self):
        self._operator_stopped_meter("pause",7,8)

    def test_paused_terminal_unavailable_final_meter_recovers_later(self):
        self._operator_stopped_meter("pause",7,9,unavailable=True)

    def test_paused_over_cap_terminal_unavailable_final_meter_recovers_later(self):
        self._operator_stopped_meter("pause",9,11,unavailable=True)

    def _expiry_boundary(self, after, *, paginate=False, near=False, lost=False, invalid=None):
        s=self.s
        if lost:
            s.lose=True
        self.assertEqual(s.use()["state"],"waiting")
        receive=s.handle
        changed=[]

        def expire_after_response(request):
            response=receive(request)
            if request.url.path.endswith(after) and not changed:
                with self.agent.store() as db:
                    row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
                    deadline=row["due"]
                s.now=deadline-1 if near else deadline
                changed.append(deadline)
                if invalid:
                    self._change(invalid)
                if paginate:
                    body=response.json()
                    body["has_more"]=True
                    return fixture.httpx2.Response(200,json=body)
            return response

        with patch.object(s,"handle",side_effect=expire_after_response):
            state=s.settle()
        self.assertEqual(len(changed),1)
        if near:
            self.assertEqual(state,"completed")
            self.assertEqual(s.use()["response"],s.answer)
        else:
            expected=[("POST",""),("GET","" if lost else "/sess_1")]
            if after.endswith("/turns"):
                expected.append(("GET","/sess_1/turns"))
            self.assertEqual([(verb,path) for verb,path,_ in s.wire],expected)
            self.assertEqual(state,"unknown")
            self.assertEqual(s.window(),(1,80000,1))
            if invalid=="revoke":
                self.assertEqual(s.use(),{"state":"held"})
                self.assertEqual(s.settle(),"unknown")
                self.assertEqual([(verb,path) for verb,path,_ in s.wire],expected)
            else:
                successor=managed._claim(self.agent)
                self.assertIsNotNone(successor)
                managed._step(self.agent,successor)
                self.assertEqual(managed.status(self.agent,"sample")["state"],"failed" if invalid else "completed")
                if invalid:
                    self.assertEqual(s.use(),{"state":"held"})
                else:
                    self.assertEqual(s.use()["response"],s.answer)
        if invalid!="revoke":
            self.assertEqual(s.window(),(1,30000,0))
        self.assertEqual(sum(verb=="POST" for verb,_,_ in s.wire),1)

    def test_lease_expiry_after_retrieve_keeps_original_unknown_recoverable(self):
        self._expiry_boundary("/sess_1")

    def test_lease_expiry_between_cursor_pages_keeps_original_unknown_recoverable(self):
        self._expiry_boundary("/turns",paginate=True)

    def test_original_lease_just_before_expiry_can_collect_terminal_receipt(self):
        self._expiry_boundary("/sess_1",near=True)

    def test_lost_creation_expiry_after_nonce_list_keeps_original_unknown(self):
        self._expiry_boundary("/agents/sessions",lost=True)

    def test_paused_at_lease_expiry_still_settles_original_terminal_cost(self):
        self._expiry_boundary("/sess_1",invalid="pause")

    def test_revoked_at_lease_expiry_preserves_unsettled_original_cost(self):
        self._expiry_boundary("/sess_1",invalid="revoke")

    def _stop_boundary(self, kind):
        from studio import agent_session_tools
        s = self.s
        self.assertEqual(s.use()["state"],"waiting")
        changed = []
        validate = agent_session_tools._calls

        def after_poll(*args):
            changed.append(self._change(kind))
            return validate(*args)

        # An actual requires-action receipt without authorized tools causes the
        # normal stop decision. Change authority after polling, before stop.
        with patch.object(agent_session_tools,"_calls",side_effect=after_poll):
            self.assertEqual(s.settle(2,"requires_action"),"unknown")
        self.assertEqual(len(changed),1)
        if kind in ("pause","cancel"):
            self.assertEqual(len(s.cancels),1)
            self.assertEqual(s.settle(),"failed")
            self.assertEqual(s.window(),(1,30000,0))
        else:
            self.assertFalse(s.cancels)
            self.assertEqual(s.window(),(1,80000,1))
            if kind=="lease":
                # The replacement lease may reconcile the original session.
                s.records[0]["status"]="idle"
                s.records[0]["spend_control"]["consumed"]=3
                managed._step(self.agent,changed[0])
                self.assertEqual(managed.status(self.agent,"sample")["state"],"completed")
                self.assertEqual(s.window(),(1,30000,0))
        self.assertEqual(sum(verb=="POST" and not path for verb,path,_ in s.wire),1)

    def test_revoked_key_after_poll_cannot_send_stop(self):
        self._stop_boundary("revoke")

    def test_replaced_lease_after_poll_cannot_send_stop(self):
        self._stop_boundary("lease")

    def test_pause_after_poll_can_send_exact_original_stop(self):
        self._stop_boundary("pause")

    def test_cancel_after_poll_can_send_exact_original_stop(self):
        self._stop_boundary("cancel")


@skipUnless(fixture.openai, "Requires the installed OpenAI SDK.")
class SealedFixtureRecovery(Recovery, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL") and fixture.openai, "Requires isolated loopback PostgreSQL.")
class PostgresRecovery(Recovery, TestCase):
    postgres = True
