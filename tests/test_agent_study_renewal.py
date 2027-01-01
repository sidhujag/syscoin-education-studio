"""Signed board changes on either side of an actual local inference reservation."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_inference as ai, agent_local, agent_models
from studio import agent_peer_work as work, agent_store, client_expenses, cloud_usage
from studio.agent import Agent
from tests import test_agent_mail_memory_accounting as fixtures
from tests.borrowed_fixture import setup_fixture


class Renewal(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self, fixtures.LocalHistoryAccounting())
        self.clock = self.enterContext(patch.object(agent_local, "now", return_value=1800000000))
        with f.a.store(write=True) as db:
            ai.grant(db, f.a.actor, route=fixtures.ROUTES[0], key_env="FIXTURE_MODEL_KEY", private=True,
                     calls=1, input_rate=100, output_rate=1, budget_micros=90000)
        self.records = []
        self.need = dict(id=3, kind="opportunity", state="open", actor="helper", exclusive=False,
                         title="Trees", body="Help with tree names.", target=0)

        def send(packet):
            request = wire._verify(f.device, b"request", packet)
            self.assertEqual((request["action"], request["data"]["action"]), ("board", "sync"))
            result = dict(goal=client_expenses.objective_id("Identify a tree."), actor=f.member,
                          records=self.records, before=0, enabled=True, grant="b"*64, counts={},
                          now=self.clock.return_value)
            return wire._signed(f.signer, b"reply", dict(request=agent_store.digest(packet), id=1,
                                state="placed", member=f.member, result=result))

        self.send = send
        send.studio_origin = f.origin
        work.approve(f.a, operation="study", objective="Identify a tree.", topic="Trees",
                     cases=[dict(input="ash", output="ash")], calls=2, batches=0, choose=True,
                     allow_paid=True, share=True, transport=send)

    def step(self):
        return work.advance(Agent(self.f.a.path), transport=self.send)

    def test_before_and_after_reservation(self):
        f = self.f
        f.ask(steps=1)
        self.assertEqual(f.wake(), "delivered")
        answer = (agent_models.NativeTurn("ash"), cloud_usage.Usage((15, 5), {}, cost_micros=23))
        with patch.object(agent_models, "complete", return_value=answer) as model:
            self.assertEqual(self.step(), "waiting")
            self.records.append(self.need)
            self.clock.return_value += 86399
            self.assertEqual(self.step(), "waiting")
            model.assert_not_called()
            self.clock.return_value += 1
            with patch.object(work.Study, "finish", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                self.step()
            self.assertEqual(json.loads(model.call_args.args[1])["open_need"], "Trees")
            pending = work.report(f.a, "study")["applying"][0]
            self.records.clear()
            self.assertEqual([self.step(), self.step()], ["held", "idle"])
            done = work.report(f.a, "study")
            self.assertEqual(done["attempts"][0]["receipt"], pending["receipt"])
            self.assertEqual((done["passed"], done["model_calls"], done["cost_micros"]), (0, 1, 23))
            model.assert_called_once()

    def test_late_allowance_check_does_not_retire_a_concurrent_answer(self):
        f = self.f
        f.ask(steps=1)
        infer = ai.infer
        answer = (agent_models.NativeTurn("ash"), cloud_usage.Usage((15, 5), {}, cost_micros=23))

        def delayed(*args, **kwargs):
            # A DM uses the last call after the study's quote. Another worker
            # then runs the same decision as the allowance rolls over.
            with patch.object(ai, "infer", infer):
                self.clock.return_value -= 86399
                self.assertEqual(f.wake(), "delivered")
                self.clock.return_value += 86399
                stale = infer(*args, **kwargs)
                self.assertEqual(stale["retry_at"], self.clock.return_value + 1)
                self.clock.return_value += 1
                with patch.object(agent_models, "complete", return_value=answer) as model:
                    with patch.object(work.Study, "finish", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                        self.step()
                    model.assert_called_once()
                return stale

        with patch.object(ai, "infer", side_effect=delayed):
            self.assertEqual(self.step(), "busy")
        with patch.object(agent_models, "complete") as model:
            self.assertEqual([self.step(), self.step()], ["ready", "completed"])
            model.assert_not_called()
        done = work.report(f.a, "study")
        self.assertEqual((done["model_calls"], done["passed"], done["cost_micros"]), (1, 1, 23))

    def _withdraw_at_renewal(self):
        self.f.a.prefer(fixtures.ROUTES[0])
        wait = agent_models.NativeTurn("", dict(id="w", name="study_operation", arguments=dict(choice="wait")))
        usage = cloud_usage.Usage((15, 5), {}, cost_micros=23)
        model = self.enterContext(patch.object(agent_models, "complete",
                         side_effect=[(wait, usage), (agent_models.NativeTurn("ash"), usage)]))
        self.assertEqual(self.step(), "waiting")
        self.records.append(self.need)
        self.assertEqual(self.step(), "waiting")
        self.records.clear()
        self.clock.return_value += 86400
        self.assertEqual([self.step(), self.step()], ["waiting", "waiting"])
        model.assert_called_once()
        self.assertEqual(work.report(self.f.a, "study")["waiting"], "Watching for new methods.")
        with self.f.a.store() as db:
            progress = db.execute("SELECT progress FROM peer_studies WHERE operation='study'").fetchone()[0]
            self.assertNotIn("retry_at", json.loads(progress))
        return model

    def test_expiry_does_not_cancel_a_voluntary_wait(self):
        model = self._withdraw_at_renewal()
        self.records.append(self.need)
        self.assertEqual([self.step(), self.step()], ["ready", "completed"])
        self.assertEqual(model.call_count, 2)

    def test_returning_offer_cannot_switch_the_payer(self):
        model = self._withdraw_at_renewal()
        with self.f.a.store(write=True) as db:
            ai.grant(db, self.f.a.actor, route=fixtures.ROUTES[0], key_env="FIXTURE_MODEL_KEY",
                     payer="second", private=True, calls=2, input_rate=500, output_rate=1, budget_micros=90000)
        self.assertEqual(self.step(), "waiting")
        self.records.append(self.need)
        self.assertEqual([self.step(), self.step()], ["held", "idle"])
        model.assert_called_once()
        report = work.report(self.f.a, "study")
        self.assertEqual((report["model_calls"], report["cost_micros"]), (1, 23))

    def _withdraw_while_choosing(self, *, quoted):
        from studio import agent_peer_choice as choice

        model = self._withdraw_at_renewal()
        self.records.append(self.need)
        module, name = (ai, "infer") if quoted else (choice, "_menu")
        original = getattr(module, name)

        def overlap(*args, **kwargs):
            if not quoted:
                menu = original(*args, **kwargs)
            # A second worker sees no offer before the first one reserves.
            self.records.clear()
            with patch.object(module, name, original):
                self.assertEqual(self.step(), "waiting")
            return original(*args, **kwargs) if quoted else menu

        with patch.object(module, name, side_effect=overlap):
            self.assertEqual(self.step(), "busy")
        model.assert_called_once()
        self.records.append(self.need)
        self.assertEqual([self.step(), self.step()], ["ready", "completed"])
        self.assertEqual(model.call_count, 2)
        self.assertEqual(work.report(self.f.a, "study")["passed"], 1)

    def test_withdrawal_supersedes_an_older_board_read(self):
        self._withdraw_while_choosing(quoted=False)

    def test_withdrawal_supersedes_an_unreserved_quote(self):
        self._withdraw_while_choosing(quoted=True)

    def test_late_board_read_cannot_retire_a_newer_receipt(self):
        from studio import agent_peer_choice as choice

        self.f.ask(steps=1)
        self.assertEqual(self.f.wake(), "delivered")
        answer = (agent_models.NativeTurn("ash"), cloud_usage.Usage((15, 5), {}, cost_micros=23))
        menu = choice._menu
        def delayed(*args, **kwargs):
            old = menu(*args, **kwargs)
            self.assertEqual(json.loads(old[1])["open_need"], "Trees")
            self.records.clear()
            # A second worker sees the original page again. Its inference
            # commits before the first worker acts on its stale board read.
            with patch.object(choice, "_menu", menu), patch.object(work.Study, "finish", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    self.step()
            return old

        with patch.object(agent_models, "complete", return_value=answer) as model:
            self.assertEqual(self.step(), "waiting")
            self.clock.return_value += 86400
            self.records.append(self.need)
            with patch.object(choice, "_menu", side_effect=delayed):
                self.assertEqual(self.step(), "busy")
            self.assertEqual([self.step(), self.step()], ["ready", "completed"])
            model.assert_called_once()
        done = work.report(self.f.a, "study")
        self.assertEqual((done["passed"], done["model_calls"], done["cost_micros"]), (1, 1, 23))

    def _grant_local_option(self):
        f = self.f
        with f.a.store(write=True) as db:
            payer = db.execute("SELECT payer FROM agent_model_grants WHERE actor=? AND route=?",
                               (f.a.actor, fixtures.ROUTES[0])).fetchone()[0]
            ai.grant(db, f.a.actor, route="llama:tree", private=True, payer=payer, calls=1, efforts=["low"])

    def _renew_with_local_option(self, allow_paid):
        f = self.f
        self._grant_local_option()
        operation = "study"
        if not allow_paid:
            work.stop(f.a, operation)
            operation = "local"
            work.approve(f.a, operation=operation, objective="Identify a tree.", topic="Trees",
                         cases=[dict(input="ash", output="ash")], calls=2, batches=0, choose=True,
                         allow_paid=False, share=True, transport=self.send)
        f.ask(steps=1)
        self.assertEqual(f.wake(), "delivered")
        f.a.prefer(fixtures.ROUTES[0], effort="low", policy="economy")
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("ash"), (15, 5))) as model:
            self.assertEqual(self.step(), "waiting")
            self.clock.return_value += 86400
            self.assertEqual([self.step(), self.step()], ["ready", "completed"])
            model.assert_called_once()
            self.assertEqual(model.call_args.args[0], "llama:tree")
        done = work.report(f.a, operation)
        self.assertEqual((done["passed"], done["model_calls"], done["cost_micros"]), (1, 1, 0))

    def test_unfunded_quote_does_not_pick_the_expensive_route(self):
        self._renew_with_local_option(True)

    def test_unfunded_quote_does_not_disqualify_a_local_study(self):
        self._renew_with_local_option(False)

    def test_grant_revocation_during_final_board_sync_invalidates_the_decision(self):
        f = self.f
        f.a.prefer(fixtures.ROUTES[0])
        ask = agent_models.NativeTurn("", dict(id="ask", name="study_operation", arguments=dict(choice="ask")))
        usage = cloud_usage.Usage((15, 5), {}, cost_micros=23)
        send = self.send

        def sync(packet):
            reply = send(packet)
            if model.called:
                with f.a.store(write=True) as db:
                    ai.revoke(db, f.a.actor, fixtures.ROUTES[0])
            return reply

        sync.studio_origin = send.studio_origin
        self.send = sync
        with patch.object(agent_models, "complete", return_value=(ask, usage)) as model:
            self.assertEqual([self.step(), self.step()], ["held", "idle"])
            model.assert_called_once()
        report = work.report(f.a, "study")
        self.assertEqual((report["posted"], report["model_calls"], report["cost_micros"]), (0, 1, 23))

    def test_capacity_lost_after_quote_still_uses_the_original_policy(self):
        f = self.f
        f.ask(steps=1)
        f.a.prefer(fixtures.ROUTES[0], effort="low", policy="economy")
        infer = ai.infer

        def reserve(*args, **kwargs):
            with patch.object(ai, "infer", infer):
                self.assertEqual(f.wake(), "delivered")
                return infer(*args, **kwargs)

        with patch.object(ai, "infer", side_effect=reserve):
            self.assertEqual(self.step(), "waiting")
        self._grant_local_option()
        self.clock.return_value += 86400
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("ash"), (15, 5))) as model:
            self.assertEqual([self.step(), self.step()], ["ready", "completed"])
            model.assert_called_once()
            self.assertEqual(model.call_args.args[0], "llama:tree")
        self.assertEqual(work.report(f.a, "study")["cost_micros"], 0)

    def test_stale_quote_cannot_consume_another_models_answer(self):
        self.f.a.prefer(fixtures.ROUTES[0], effort="low", policy="economy")
        infer = ai.infer

        def overlap(*args, **kwargs):
            self._grant_local_option()
            with patch.object(ai, "infer", infer):
                self.assertEqual(self.step(), "ready")
            return infer(*args, **kwargs)

        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("ash"), (15, 5))) as model:
            with patch.object(ai, "infer", side_effect=overlap):
                self.assertEqual(self.step(), "busy")
            self.assertEqual(self.step(), "completed")
            model.assert_called_once()
            self.assertEqual(model.call_args.args[0], "llama:tree")
        done = work.report(self.f.a, "study")
        self.assertEqual((done["passed"], done["model_calls"], done["cost_micros"]), (1, 1, 0))

    def test_current_quote_still_surfaces_a_validation_error(self):
        self.f.a.prefer(fixtures.ROUTES[0])
        with patch.object(ai, "infer", side_effect=ValueError("Invalid input.")):
            with self.assertRaisesRegex(ValueError, "Invalid input"):
                self.step()
        self.assertEqual(work.report(self.f.a, "study")["model_calls"], 0)
