"""A same-serial terminal status fences an earlier signed private read."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from studio.agent import Agent
from studio import agent_arrival as wire, agent_peers, agent_resources, agent_store, agent_peer_compute


class TerminalSignedRead(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        directory = self.enterContext(TemporaryDirectory())
        self.agent = Agent.create(Path(directory)/"worker", "Fictional worker")
        self.signer = Ed25519PrivateKey.generate()
        with self.agent.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',
                          serial=10,id=1,state='placed',member='worker'""",
                       (wire._public(self.signer),"a"*32))
            self.epoch = db.execute("SELECT epoch FROM person").fetchone()[0]
        self.calls = []

    def reply(self, message, state, result):
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(message),
            id=1,state=state,member="worker" if state=="placed" else "",result=result))

    def terminal(self, state):
        def status(message):
            self.assertEqual(message["action"],"status")
            self.calls.append((message["action"],message["serial"]))
            return self.reply(message,state,None)
        return status

    def delayed(self, terminal, result):
        def transport(message):
            self.calls.append((message["action"],message["serial"]))
            answer = self.reply(message,"placed",result)
            # The server may retire a placement after the original read
            # completed, but before its signed reply reaches this worker.
            # Status observes that actual retirement on the same serial.
            retired=wire.call(self.agent,"status",{},self.terminal(terminal))
            self.assertEqual(retired["state"],terminal)
            self.assertEqual(wire.receipt(self.agent)["state"],terminal)
            return answer
        return transport

    def assert_terminal(self, state, channel):
        self.assertEqual(self.calls,[(channel,11),("status",11)])
        with self.agent.store() as db:
            self.assertEqual(wire._link(db)["state"],state)
            self.assertEqual(wire._link(db)["member"],"")
            self.assertEqual(wire._link(db)["serial"],11)
            self.assertEqual(db.execute("SELECT epoch FROM person").fetchone()[0],self.epoch)

    def test_resource_read_does_not_return_delayed_private_catalog_after_departure(self):
        client=agent_resources.Client(self.agent,self.delayed("left",dict(resources={"fictional":"old private catalog"})))
        with self.assertRaises(ValueError):
            client.catalog()
        self.assert_terminal("left","resource")

    def test_peer_read_does_not_return_delayed_private_board_after_departure(self):
        client=agent_peers.Client(self.agent,self.delayed("left",dict(records=[],grant="old-private-grant",before=0)))
        with self.assertRaises(ValueError):
            client.sync()
        self.assert_terminal("left","board")

    def test_terminal_decline_cannot_reopen_a_signed_read(self):
        # The same terminal receipt rule applies even to an inconsistent
        # delayed placed receipt after a verified decline.
        client=agent_resources.Client(self.agent,self.delayed("declined",dict(resources={"fictional":"old"})))
        with self.assertRaises(ValueError):
            client.catalog()
        self.assert_terminal("declined","resource")

    def test_explicit_historical_receipt_can_settle_after_departure(self):
        saved={"fictional":"original settled receipt"}
        result=dict(committed=True,result=saved)
        client=agent_peers.Client(self.agent,self.delayed("left",result))
        request=dict(action="close",operation="historical",target=1,grant="fictional-grant")
        with self.agent.store(write=True) as db:
            agent_peers._outbox(db)
            db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,NULL)",
                       (client.workspace,client.reference,"historical",self.epoch,
                        agent_store.digest(request),agent_store.encode(request)))
        self.assertEqual(client.reconcile("historical"),saved)
        self.assert_terminal("left","board")
        # The exact local acknowledgement is now durable and a later
        # retry returns it without another signed read or write.
        self.assertEqual(client.reconcile("historical"),saved)
        self.assert_terminal("left","board")

    def test_ordinary_read_and_newly_placed_snapshot_still_work(self):
        result=dict(resources={"fictional":"current authorized catalog"})
        def transport(message):
            self.calls.append((message["action"],message["serial"]))
            return self.reply(message,"placed",result)
        self.assertEqual(agent_resources.Client(self.agent,transport).catalog(),result)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET state='submitted',member=''")
        self.assertEqual(agent_resources.Client(self.agent,transport).catalog(),result)
        self.assertEqual(wire.receipt(self.agent)["state"],"placed")
        self.assertEqual(self.calls,[("resource",11),("resource",12)])

    def test_placement_preview_does_not_return_delayed_private_chart(self):
        chart=dict(stamp="fictional",goal="old-private-chart",grant="old-grant")
        client=agent_peers.Client(self.agent,self.delayed("left",chart))
        with self.assertRaises(ValueError):
            client.placements()
        self.assert_terminal("left","placement")

    def test_host_current_check_does_not_authorize_after_departure(self):
        # This check may record admission progress, but its result is
        # current authorization to start work, never a final effect receipt.
        client=agent_resources.Client(self.agent,self.delayed("left",dict(current=True)))
        with self.assertRaises(ValueError):
            client.resource(dict(action="host_check",host="a"*64,id=1))
        self.assert_terminal("left","resource")

    def test_delayed_board_write_still_records_original_commit(self):
        result=dict(id=9,state="closed")
        client=agent_peers.Client(self.agent,self.delayed("left",result))
        self.assertEqual(client.close(9,grant="fictional-grant",operation="close-once"),result)
        self.assert_terminal("left","board")
        self.assertEqual(client.reconcile("close-once"),result)
        self.assert_terminal("left","board")

    def test_delayed_service_submission_still_returns_original_receipt(self):
        # The old signed queue acknowledgement is not a fresh admission
        # after retirement. It is the original accepted operation.
        result=dict(state="queued",id=17,grant_id=4,method="fictional")
        client=agent_resources.Client(self.agent,self.delayed("left",result))
        preview=dict(request=dict(grant="fictional-grant",grant_id=4,revision=1,
                     target="fixture",method="fictional",arguments={},purpose="Check the build."),
                     digest="b"*64)
        self.assertEqual(client.submit(preview,operation="submit-once"),result)
        self.assert_terminal("left","resource")

    def test_delayed_service_result_keeps_the_original_committed_outcome(self):
        result=dict(state="succeeded",id=17,grant_id=4,method="fictional",
                    data=dict(fictional="original committed result"))
        client=agent_resources.Client(self.agent,self.delayed("left",result))
        self.assertEqual(client.result(grant="fictional-grant",operation="submit-once"),result)
        self.assert_terminal("left","resource")

    def _fresh_projections_after_confirmed_terminal(self, state):
        self.assertEqual(wire.call(self.agent,"status",{},self.terminal(state))["state"],state)
        with self.agent.store() as db:
            original=wire._link(db)["serial"]
        attempted=[]
        def refused(message):
            attempted.append(message)
            raise ValueError("The former origin correctly refuses current requests.")
        resources=agent_resources.Client(self.agent,refused)
        peers=agent_peers.Client(self.agent,refused)
        for operation in (
                lambda: resources.preview(grant="fictional-grant",grant_id=4,revision=1,
                    target="fixture",method="fictional",arguments={"note":"new private fictional dependency"},
                    purpose="Review the fictional dependency."),
                lambda: resources.catalog(),
                lambda: peers.fetch(9,grant="fictional-grant",purpose="Private fictional question."),
                lambda: peers.placements(),
                lambda: agent_peer_compute.Client(self.agent,refused).overview()):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual(attempted,[])
        self.assertEqual(self.calls,[("status",original)])
        with self.agent.store() as db:
            self.assertEqual(wire._link(db)["serial"],original)
            self.assertEqual(wire._link(db)["state"],state)

        # A prior operation's exact historical receipt is not fresh read
        # authority. Its settlement must remain possible after departure.
        result={"fictional":"original committed receipt"}
        operation=dict(action="close",operation="historical-terminal",target=1,grant="fictional-grant")
        def settle(message):
            self.calls.append((message["action"],message["serial"]))
            self.assertEqual(message["data"]["action"],"receipt")
            return self.reply(message,state,dict(committed=True,result=result))
        client=agent_peers.Client(self.agent,settle)
        with self.agent.store(write=True) as db:
            agent_peers._outbox(db)
            db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,NULL)",
                (client.workspace,client.reference,"historical-terminal",self.epoch,
                 agent_store.digest(operation),agent_store.encode(operation)))
        self.assertEqual(client.reconcile("historical-terminal"),result)
        self.assertEqual(client.reconcile("historical-terminal"),result)
        self.assertEqual(self.calls,[("status",original),("board",original+1)])
        self.assertEqual(wire.receipt(self.agent)["state"],state)

    def test_fresh_current_projection_never_transmits_after_confirmed_leave(self):
        self._fresh_projections_after_confirmed_terminal("left")

    def test_fresh_current_projection_never_transmits_after_confirmed_decline(self):
        self._fresh_projections_after_confirmed_terminal("declined")

    def test_compute_overview_current_projection_never_returns_after_departure(self):
        client=agent_peer_compute.Client(self.agent,self.delayed(
            "left",dict(fictional="old private supervised CPU grants")))
        with self.assertRaises(ValueError):
            client.overview()
        self.assert_terminal("left","compute")

    def test_compute_delayed_submission_keeps_original_receipt(self):
        result=dict(id=17,state="queued")
        client=agent_peer_compute.Client(self.agent,self.delayed("left",result))
        self.assertEqual(client.submit(grant="a"*64,operation="compute-once",
            purpose="Check one public value.",program="print([1])\n"),result)
        self.assert_terminal("left","compute")
        # Immutable job results and explicit operation outcomes are not
        # newly authorized roster/grant projections.
        for action in ("pull","submit","revoke","receipt","result"):
            self.assertFalse(wire.current_projection("compute",dict(action=action)))

    def _fresh_board_after_confirmed_terminal(self,state):
        self.assertEqual(wire.call(self.agent,"status",{},self.terminal(state))["state"],state)
        with self.agent.store() as db:
            original=wire._link(db)["serial"]
            before=db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone()
        forbidden=[]
        def refused(message):
            forbidden.append(message)
            return self.reply(message,state,None)
        client=agent_peers.Client(self.agent,refused)
        for action in (
                lambda:client.close(9,grant="fictional-grant",operation="fresh-close",reason="Private fictional note."),
                lambda:client.publish(dict(kind="record",title="Fictional title",body="Private fictional note."),
                                      grant="fictional-grant",operation="fresh-publish")):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(forbidden,[])
        with self.agent.store() as db:
            self.assertEqual(wire._link(db)["serial"],original)
            self.assertEqual(db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_outbox'").fetchone(),before)
            if before:
                self.assertFalse(db.execute("SELECT 1 FROM peer_outbox WHERE operation IN ('fresh-close','fresh-publish')").fetchone())

    def test_fresh_board_mutations_do_not_stage_or_send_after_confirmed_leave(self):
        self._fresh_board_after_confirmed_terminal("left")

    def test_fresh_board_mutations_do_not_stage_or_send_after_confirmed_decline(self):
        self._fresh_board_after_confirmed_terminal("declined")

    def _pending_board(self,*,committed,terminal):
        operation="original-pending"
        request=dict(target=9,grant="fictional-grant",operation=operation,reason="Original fictional note.")
        packets=[]
        result=dict(id=9,state="closed")
        def lost(message):
            packets.append(message)
            raise TimeoutError("Original acknowledgement lost.")
        with self.assertRaises(TimeoutError):
            agent_peers.Client(self.agent,lost).close(**request)
        with self.agent.store() as db:
            saved=tuple(db.execute("SELECT checksum,payload,result FROM peer_outbox WHERE operation=?",(operation,)).fetchone())
            original=wire._link(db)["serial"]
        self.assertIsNone(saved[2])
        if terminal:
            self.assertEqual(wire.call(self.agent,"status",{},self.terminal(terminal))["state"],terminal)
        def declared(message):
            packets.append(message)
            data=message["data"]
            if data["action"]=="receipt":
                self.assertEqual(data["checksum"],saved[0])
                return self.reply(message,terminal or "placed",dict(committed=committed,result=result if committed else {}))
            self.assertEqual(data["action"],"close")
            self.assertFalse(terminal)
            return self.reply(message,"placed",result)
        cold=agent_peers.Client(Agent(self.agent.path),declared)
        with self.assertRaises(ValueError):
            cold.close(**dict(request,reason="Changed fictional note."))
        if committed or not terminal:
            self.assertEqual(cold.close(**request),result)
            self.assertEqual(cold.close(**request),result)
        else:
            with self.assertRaises(ValueError):
                cold.close(**request)
        expected=["close","receipt"]+([] if committed or terminal else ["close"])
        self.assertEqual([m["data"]["action"] for m in packets],expected)
        with self.agent.store() as db:
            row=tuple(db.execute("SELECT checksum,payload,result FROM peer_outbox WHERE operation=?",(operation,)).fetchone())
            self.assertEqual(row[:2],saved[:2])
            self.assertEqual(wire._link(db)["serial"],original+len(expected)-1)
            if committed or not terminal:self.assertEqual(row[2],agent_store.encode(result))
            else:self.assertIsNone(row[2])

    def test_original_pending_board_commit_reconciles_after_confirmed_leave(self):
        self._pending_board(committed=True,terminal="left")

    def test_original_pending_board_noncommit_queries_receipt_but_never_resends_after_leave(self):
        self._pending_board(committed=False,terminal="left")

    def test_original_pending_board_nonterminal_retry_retains_original_payload(self):
        self._pending_board(committed=False,terminal=None)

    def test_terminal_between_board_staging_and_signing_fences_transport(self):
        forbidden=[]
        def refused(message):
            forbidden.append(message)
            return self.reply(message,"left",None)
        client=agent_peers.Client(self.agent,refused)
        send=client._send
        def now_terminal(request,**kwargs):
            self.assertEqual(wire.call(self.agent,"status",{},self.terminal("left"))["state"],"left")
            return send(request,**kwargs)
        with patch.object(client,"_send",side_effect=now_terminal):
            with self.assertRaises(ValueError):
                client.close(9,grant="fictional-grant",operation="staged-before-exit",reason="Private fictional note.")
        self.assertEqual(forbidden,[])
        self.assertEqual(self.calls,[("status",10)])
        with self.agent.store() as db:
            self.assertEqual(wire._link(db)["serial"],10)
            self.assertIsNone(db.execute("SELECT result FROM peer_outbox WHERE operation='staged-before-exit'").fetchone()[0])

    def test_board_terminal_observed_after_signing_before_transport(self):
        # The outbox was legitimately staged while placed. Do not erase
        # it, but do not send the original private payload after a status
        # observation retires the seat on the reserved operation serial.
        sent=[]
        def refused(message):
            sent.append(message)
            return self.reply(message,"left",None)
        original=wire._bound
        def between(transport, link, **kwargs):
            bound=original(transport,link,**kwargs)
            def before(message):
                self.assertEqual(wire.call(self.agent,"status",{},self.terminal("left"))["state"],"left")
                return bound(message)
            before.studio_origin=bound.studio_origin
            return before
        client=agent_peers.Client(self.agent,refused)
        with patch.object(wire,"_bound",side_effect=between), self.assertRaises(ValueError):
            client.close(9,grant="fictional-grant",operation="before-transport",reason="Private reason.")
        self.assertEqual(sent,[])
        self.assertEqual(self.calls,[("status",11)])
        with self.agent.store() as db:
            row=client._saved(db,"before-transport")
            self.assertIsNone(row["result"])
            self.assertEqual(wire._link(db)["serial"],11)
            self.assertEqual(wire._link(db)["state"],"left")
