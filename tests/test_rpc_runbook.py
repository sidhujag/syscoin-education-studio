"""Deterministic two-node operator fixture. No helper, host, shell or network is used."""
from dataclasses import asdict, replace
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_rpc_runner as bridge, org_rpc_runbook as rpc

NOW = 1_800_000_000
PLAN = rpc.Plan("job-87","testnet-rpc-a","testnet-rpc-b",3,"a"*64,"b"*64,"c"*64,
                NOW+300,100,True,True)


class Controller:
    def __init__(self):
        self.log = []
        self.version = PLAN.previous
        self.serving = True
        self.edits = {}
        self.declined = set()
        self.cost = 1
        self.fault = None
        self.authorized = True
        self.now = NOW
        self.ledger = {}
        self.sequence = 0

    def node(self, peer):
        return dict(slot=PLAN.peer if peer else PLAN.target,role="rpc",network="testnet",
                    domain="zone-two" if peer else "zone-one",genesis=PLAN.genesis,
                    version=PLAN.previous if peer else self.version,ready=True,spare_capacity=True,
                    serving=peer or self.serving,height=5100,peers=10,tip_age_s=50,in_flight=0,
                    requests=500,error_bps=5,p95_ms=110)

    def exchange(self, request):
        payload = request.payload()
        assert payload["scope"] == "redundant-testnet-rpc-v1"
        assert payload["plan"] == asdict(PLAN)
        step, action = payload["step"],payload["action"]
        if step in self.ledger:
            assert self.ledger[step]["request_id"] == payload["request_id"]
            return self.ledger[step]
        assert payload["sequence"] == self.sequence
        self.log.append(step)
        reply = dict(request_id=payload["request_id"],cost_micros=self.cost,status="ok")
        if step in self.declined:
            reply["status"] = "declined"
        elif action == "observe":
            self.sequence += 1
            data = dict(target=self.node(False),peer=self.node(True),revision=PLAN.revision,
                        data_compatible=True,rollback_ready=True,at=self.now,sequence=self.sequence)
            for name, overrides in self.edits.get(step,{}).items():
                if name in ("target","peer"):
                    data[name].update(overrides)
                else:
                    data[name] = overrides
            reply["observation"] = data
        elif action == "drain":
            self.serving = False
        elif action in ("apply_candidate","apply_previous"):
            assert not self.serving
            self.version = PLAN.candidate if action == "apply_candidate" else PLAN.previous
        elif action in ("restore_candidate","restore_previous"):
            assert not self.serving
            assert self.version == (PLAN.candidate if action == "restore_candidate" else PLAN.previous)
            self.serving = True
        else:
            raise ValueError("Unexpected operator action")
        self.ledger[step] = reply
        if self.fault:
            self.fault(step,reply)
        return reply

    def run(self, plan=PLAN):
        return rpc.execute(plan,self,authorized=lambda plan:self.authorized,clock=lambda:self.now)


class TestRpcRunbook(TestCase):
    def test_verified_requires_observed_traffic_and_independent_peer(self):
        f = Controller()
        receipt = f.run()
        self.assertEqual((receipt.state,receipt.known_cost_micros,receipt.cost_unconfirmed),
                         ("verified",7,False))
        self.assertEqual(f.log,["preflight","drain","drained","apply","candidate","restore","served"])
        self.assertEqual((f.serving,f.version),(True,PLAN.candidate))
        self.assertTrue(receipt.stages[-1]["target"]["chain_verified"])
        self.assertFalse(receipt.stages[2]["target"]["serving"])
        self.assertEqual(len({s["request_id"] for s in receipt.stages}),7)
        self.assertNotIn("zone-one",str(receipt))
        self.assertEqual(f.run(),receipt)
        self.assertEqual(len(f.log),7)

    def test_reject_unapproved_or_incompatible_without_launch(self):
        for field,value in (("job_id",""),("revision",True),("previous",PLAN.candidate),
                             ("candidate","release/latest"),("target","mainnet"),
                             ("target","testnet-rpc-a;ls"),("target",PLAN.peer),("peer","https://test"),
                             ("genesis","testnet"),("expires_at",NOW),("max_cost_micros",-1),
                             ("rollback_tested",1),("data_compatible",False)):
            with self.subTest(field=field,value=value):
                f = Controller()
                self.assertEqual(f.run(replace(PLAN,**{field:value})).state,"held")
                self.assertFalse(f.log)
        f = Controller()
        f.authorized = False
        self.assertEqual(f.run().reason,"authorization")
        self.assertFalse(f.log)

    def test_scope_and_health_gates_before_drain(self):
        for edit in (dict(target=dict(network="mainnet")),dict(target=dict(role="validator")),
                     dict(peer=dict(domain="zone-one")),dict(peer=dict(serving=False)),
                     dict(peer=dict(spare_capacity=False)),dict(peer=dict(height=0)),
                     dict(peer=dict(genesis="0"*64)),dict(peer=dict(tip_age_s=301)),
                     dict(target=dict(version=PLAN.candidate)),dict(target=dict(height=5050)),
                     dict(target=dict(in_flight=True)),dict(target=dict(peers=3)),
                     dict(target=dict(ready=False)),dict(rollback_ready=False),dict(data_compatible=False),
                     dict(revision=4),dict(at=NOW-1),dict(at=NOW+1),dict(sequence=0)):
            with self.subTest(edit=edit):
                f = Controller()
                f.edits["preflight"] = edit
                self.assertEqual(f.run().state,"held")
                self.assertEqual(f.log,["preflight"])

    def test_drain_must_be_complete_and_peer_still_available(self):
        for edit in (dict(target=dict(in_flight=1)),dict(target=dict(serving=True)),
                     dict(peer=dict(ready=False)),dict(target=dict(domain="changed")),dict(at=NOW-30),
                     dict(sequence=1),dict(revision=4),dict(data_compatible=False)):
            with self.subTest(edit=edit):
                f = Controller()
                f.edits["drained"] = edit
                self.assertEqual(f.run().state,"attention")
                self.assertEqual(f.log,["preflight","drain","drained"])

    def test_each_candidate_regression_rolls_back_before_restore(self):
        for key,value,reason in (("genesis","f"*64,"chain"),("height",5097,"tip"),
                                 ("peers",4,"peers"),("p95_ms",221,"latency"),
                                 ("error_bps",31,"errors"),("requests",99,"readiness")):
            with self.subTest(key=key):
                f = Controller()
                f.edits["candidate"] = {"target":{key:value}}
                outcome = f.run()
                self.assertEqual((outcome.state,outcome.reason), ("rolled_back",reason))
                self.assertEqual(f.log[-4:],["rollback","reverted","recover","recovered"])
                self.assertNotIn("restore",f.log)
                self.assertEqual((f.serving,f.version),(True,PLAN.previous))

    def test_post_restore_regression_redrains_before_reversion(self):
        f = Controller()
        f.edits["served"] = dict(target=dict(error_bps=500))
        self.assertEqual(f.run().state,"rolled_back")
        self.assertEqual(f.log[-6:],["isolate","isolated","rollback","reverted","recover","recovered"])
        self.assertEqual((f.serving,f.version),(True,PLAN.previous))

    def test_failed_rollback_verification_never_restores_traffic(self):
        for step in ("candidate","reverted","recovered"):
            with self.subTest(step=step):
                f = Controller()
                f.edits["candidate"] = dict(target=dict(peers=0))
                if step == "candidate":
                    f.edits[step]["data_compatible"] = False
                else:
                    f.edits[step] = dict(target=dict(ready=False))
                self.assertEqual(f.run().state,"attention")
                self.assertFalse(f.serving)
                if step == "candidate":
                    self.assertNotIn("rollback",f.log)
                if step == "reverted":
                    self.assertNotIn("recover",f.log)

    def test_unexpected_candidate_traffic_isolated_before_rollback(self):
        f = Controller()
        f.edits["candidate"] = dict(target=dict(serving=True))
        result = f.run()
        self.assertEqual((result.state,result.reason),("rolled_back","unexpected_traffic"))
        self.assertEqual(f.log[-6:],["isolate","isolated","rollback","reverted","recover","recovered"])
        self.assertNotIn("restore", f.log)

    def test_authorization_delay_cannot_use_expired_comparison(self):
        f = Controller()
        def authorized(plan):
            if f.log:
                f.now += 16
            return True
        result = rpc.execute(PLAN,f,authorized=authorized,clock=lambda:f.now)
        self.assertEqual((result.state,result.reason),("held","observation"))
        self.assertEqual(f.log,["preflight"])

    def test_unknown_result_with_known_usage_keeps_the_cost(self):
        f = Controller()
        def fault(step, reply):
            if step == "drain":
                reply["status"] = "unknown"
        f.fault = fault
        result = f.run()
        self.assertEqual((result.state,result.cost_unconfirmed,result.known_cost_micros),
                         ("unknown",False,2))
        self.assertEqual(f.log,["preflight","drain"])

    def test_decline_does_not_imply_a_success(self):
        for step in ("drain","apply","restore"):
            with self.subTest(step=step):
                f = Controller()
                f.declined.add(step)
                self.assertEqual(f.run().state,"held" if step == "drain" else "rolled_back")
                self.assertEqual((f.serving,f.version),(True,PLAN.previous))

    def test_revoked_or_expired_authority_stops_changes(self):
        for expired in (True, False):
            f = Controller()
            def revoke(step, reply):
                if step == "drained":
                    if expired:
                        f.now = PLAN.expires_at
                        reply["observation"]["at"] = f.now
                    else:
                        f.authorized = False
            f.fault = revoke
            result = f.run()
            self.assertEqual((result.state,result.reason),("attention","authorization"))
            self.assertEqual(f.log,["preflight","drain","drained"])

    def test_unknown_delivery_or_spend_never_relaunches(self):
        for fault in ("disconnect","wrong_receipt","missing_usage"):
            f = Controller()
            def interrupt(step, reply):
                if step != "apply":
                    return
                if fault == "disconnect":
                    raise TimeoutError("private detail")
                if fault == "wrong_receipt":
                    reply["request_id"] = "unrelated"
                if fault == "missing_usage":
                    reply["cost_micros"] = None
            f.fault = interrupt
            result = f.run()
            self.assertEqual((result.state,result.cost_unconfirmed,result.known_cost_micros),
                             ("unknown",True,3))
            self.assertEqual(f.log,["preflight","drain","drained","apply"])
            self.assertNotIn("private detail",str(result))
        f = Controller()
        f.cost = 101
        result = f.run()
        self.assertEqual((result.reason,result.known_cost_micros),("cost_limit",101))
        self.assertEqual(f.log,["preflight"])

    def test_disconnect_at_each_stage_including_failed_recovery(self):
        expected = ["preflight","drain","drained","apply","candidate","restore","served","isolate",
                    "isolated","rollback","reverted","recover","recovered","quarantine","contained"]
        for index, lost in enumerate(expected):
            with self.subTest(lost=lost):
                f = Controller()
                f.edits["served"] = dict(target=dict(error_bps=500))
                f.edits["recovered"] = dict(target=dict(error_bps=500))
                def lose(step, reply):
                    if step == lost:
                        raise TimeoutError
                f.fault = lose
                outcome = f.run()
                self.assertEqual((outcome.state,outcome.cost_unconfirmed),("unknown",True))
                self.assertEqual(outcome.known_cost_micros,index)
                self.assertEqual(f.log,expected[:index+1])

    def test_budget_and_confirmation_fields_are_bound_to_each_step(self):
        f = Controller()
        remaining = []
        exchange = f.exchange
        def capture(request):
            remaining.append(request.remaining_micros)
            return exchange(request)
        f.exchange = capture
        self.assertEqual(f.run().state,"verified")
        self.assertEqual(remaining,list(range(100,93,-1)))
        f = Controller()
        f.cost = 0
        result = f.run()
        self.assertEqual((result.state,result.known_cost_micros,result.cost_unconfirmed),
                         ("verified",0,False))


class LocalBridge(TestCase):
    def setUp(self):
        self.spawn = self.enterContext(patch.object(bridge.subprocess,"Popen"))
        self.kill = self.enterContext(patch.object(bridge.os,"killpg"))
        self.request = rpc.Request(PLAN,"preflight",0,PLAN.max_cost_micros)
        self.runner = bridge.LocalRunner(enabled=True)

    def test_default_off_and_unavailable_cost_nothing(self):
        for runner in (bridge.LocalRunner(),bridge.LocalRunner(enabled="true")):
            result = rpc.execute(PLAN,runner,authorized=lambda _:True,clock=lambda:NOW)
            self.assertEqual((result.state,result.reason,result.known_cost_micros,result.cost_unconfirmed),
                             ("held","unavailable",0,False))
        self.spawn.assert_not_called()
        self.spawn.side_effect = FileNotFoundError
        result = rpc.execute(PLAN,self.runner,authorized=lambda _:True,clock=lambda:NOW)
        self.assertEqual(result.reason,"unavailable")
        self.assertFalse(result.cost_unconfirmed)

    def pipes(self, raw, status=0):
        # Local pipes exercise framing and the selector. No subprocess starts.
        read,write = os.pipe()
        self.addCleanup(os.close,read)
        receive,send = os.pipe()
        process = self.spawn.return_value
        process.stdin = os.fdopen(write,"wb")
        process.stdout = os.fdopen(receive,"rb")
        process.returncode = status
        process.wait.return_value = status
        with os.fdopen(send,"wb") as writer:
            writer.write(raw)
        return read

    def test_fixed_program_and_typed_json(self):
        read = self.pipes(b'{"status":"declined"}\n')
        self.assertEqual(self.runner.exchange(self.request),{"status":"declined"})
        self.assertEqual(json.loads(os.read(read,8192)),self.request.payload())
        args,options = self.spawn.call_args
        self.assertEqual(args,(["/opt/studio/bin/testnet-rpc-runner"],))
        self.assertFalse(options["shell"])
        self.assertEqual(options["env"],{})
        self.assertEqual(options["stderr"],bridge.subprocess.DEVNULL)
        self.assertTrue(options["close_fds"])
        self.kill.assert_not_called()

    def test_oversized_duplicate_broken_or_nonzero_is_unknown(self):
        with patch.object(bridge,"_LIMIT",1024):
            for raw,status in ((b'x'*1025,0),(b'{"status":"ok","status":"declined"}',0),
                               (b'{',0),(b'{}',1)):
                self.pipes(raw,status)
                result = rpc.execute(PLAN,self.runner,authorized=lambda _:True,clock=lambda:NOW)
                self.assertEqual((result.state,result.cost_unconfirmed),("unknown",True))

    def test_stalled_helper_never_retried(self):
        self.pipes(b'{}',None)
        with patch.object(bridge,"_TIMEOUT",0):
            result = rpc.execute(PLAN,self.runner,authorized=lambda _:True,clock=lambda:NOW)
        self.assertEqual((result.state,result.cost_unconfirmed),("unknown",True))
        self.kill.assert_called_once()
        self.assertEqual(self.spawn.call_count,1)

    def test_full_controller_protocol_on_local_pipes(self):
        from threading import Thread
        from types import SimpleNamespace

        fixture = Controller()
        errors = []
        workers = []
        def start(*args,**kwargs):
            read, write = os.pipe()
            receive, send = os.pipe()
            def exchange():
                with os.fdopen(read,"rb") as inbound, os.fdopen(send,"wb") as outbound:
                    try:
                        payload = json.load(inbound)
                        request = rpc.Request(rpc.Plan(**payload["plan"]),payload["step"],
                                              payload["sequence"],payload["remaining_micros"])
                        self.assertEqual(payload,request.payload())
                        reply = fixture.exchange(request)
                        outbound.write(json.dumps(reply).encode())
                    except Exception as exc:
                        errors.append(exc)
            worker = Thread(target=exchange)
            workers.append(worker)
            worker.start()
            return SimpleNamespace(stdin=os.fdopen(write,"wb"), stdout=os.fdopen(receive,"rb"),
                                   returncode=0,wait=lambda timeout: 0)
        self.spawn.side_effect = start
        for bad in (False,True):
            fixture = Controller()
            if bad:
                fixture.edits["candidate"] = dict(target=dict(peers=1))
            outcome = rpc.execute(PLAN,self.runner,authorized=lambda _:True,clock=lambda:NOW)
            for worker in workers:
                worker.join(timeout=1)
                self.assertFalse(worker.is_alive())
            self.assertFalse(errors)
            self.assertEqual(outcome.state,"rolled_back" if bad else "verified")
            self.assertEqual(fixture.version,PLAN.previous if bad else PLAN.candidate)
            self.assertTrue(fixture.serving)
        self.kill.assert_not_called()
