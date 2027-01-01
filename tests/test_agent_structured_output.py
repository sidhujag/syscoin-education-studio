"""Compare exact private mail requests on a single signed page, entirely offline."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail as mail, agent_inference as ai, agent_mail_context as context
from studio import agent_local, agent_models, agent_store
from tests import test_agent_signed_source_dispatch as signed
from tests.borrowed_fixture import setup_fixture


SHORT = signed.ROUTE
LONG = "openai:very-long-model-name-for-alternative-pricing-test"


class StructuredOutput(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self, signed.SourceDispatch())
        f.previews = []

    def boundary(self, *, preferred=SHORT, peer=False, automatic=True, role=""):
        f = self.f
        f.group = peer
        original = f.message
        def message():
            msg = original()
            msg.pop("source")
            if peer:
                msg.update(sender="peer", can_acknowledge=True)
            if role:
                msg["role_brief"] = role
            msg["source"] = agent_store.digest([f.reference, f.member, msg])
            return msg
        f.message = message

        def grant(amount):
            with f.a.store(write=True) as db:
                for route, rate in ((SHORT, 1000), (LONG, 999)):
                    terms = (dict(budget_micros=12000, peer_calls=2, peer_budget_micros=amount)
                             if peer else dict(budget_micros=amount))
                    ai.grant(db, f.a.actor, route=route, key_env="SOURCE_FIXTURE_KEY",
                             private=True, calls=8, input_rate=rate, output_rate=1000, **terms)

        # Calibrate the short route from its actual four-digit allowance text.
        grant(9000)
        f.a.prefer(preferred)
        with f.a.store() as db:
            quote = context.price(db, f.a, f.message(), f.member,
                dict(route=SHORT, effort="low", context="private", peer_reply=peer), None,
                route=SHORT, sender=dict(id="peer") if peer else None, mail_tools=True,
                resources=False, private_text=False, apps=False)
        size = quote["reserve_micros"] - 1024
        limit = 16 if automatic else 1024
        grant(size + limit)
        with (patch.object(agent_local, "now", return_value=1800000000),
              patch.object(ai, "_window", wraps=ai._window) as windows,
              patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Ready."),(10,2))) as send):
            reply = mail.run_one(f.a, f.send, automatic=automatic, mail_tools=True, decide=True)
        self.assertEqual(reply["state"], "delivered")
        send.assert_called_once()
        route, prompt = send.call_args.args
        self.assertEqual((route, send.call_args.kwargs["limit"]), (SHORT, limit))
        self.assertEqual(json.loads(prompt)["message"], message()["body"])
        if role:
            self.assertEqual(json.loads(prompt)["role_brief"], role)
        # The original direct-message audience check still precedes delivery.
        self.assertEqual([action for action, _ in f.packet], ["poll"] * (1 if peer else 2) + ["deliver"])
        with f.a.store() as db:
            row, = db.execute("SELECT * FROM agent_model_runs")
            self.assertEqual((row["reserve"], row["dispatches"]), (size + limit, 1))
        # Only automatic replies snapshot the inbox before pricing. The quote and
        # its recheck share one transaction. Dispatch always reads fresh usage.
        reads = [(call.args[0], call.kwargs["paid_peers"]) for call in windows.call_args_list]
        snapshots = {db for db, _ in reads}
        self.assertEqual(len(snapshots), 3 if automatic else 2)
        self.assertCountEqual(reads, [(db, peers) for db in snapshots
                                      for peers in ((False, True) if peer else (False,))])

    def test_longer_alternate_cannot_crowd_out_the_preferred_route(self):
        self.boundary()

    def test_shorter_alternate_can_fit_when_the_preferred_request_cannot(self):
        self.boundary(preferred=LONG, role="Respect the owner's briefing. Check the reviewer’s current sign-off.")

    def test_peer_budget_is_applied_before_comparing_the_two_requests(self):
        self.boundary(peer=True)

    def test_manual_reply_keeps_its_full_size(self):
        self.boundary(preferred=LONG, automatic=False)
