"""The worker settles each private invitation only for choices it actually had."""
from types import SimpleNamespace
from unittest import TestCase

from studio import agent_initiative, org_peer_tasks
from studio.agent_store import digest


class InvitationProjection(TestCase):
    def test_an_exclusive_offer_reopens_only_when_acceptance_first_becomes_possible(self):
        actor = "worker"
        scope = SimpleNamespace(actor=actor, owner=False, enabled=True, oversees=lambda _: False,
                                seat=lambda member: SimpleNamespace(key=member))
        board = SimpleNamespace(scope=scope, circles={7: {actor: actor}})
        mine = dict(member=actor, state="offered", offer_id=19)
        seen = set()

        def choice(claimant):
            row = dict(id=7, actor="author", exclusive=True, claimant=claimant)
            offers = org_peer_tasks._choices(board, row, {actor: mine}, "")
            row["task"] = dict(commitments=[mine], offers=offers)
            return agent_initiative._assignment(row, dict(member=actor), 0, seen, None)

        _, _, limited, card = choice("")
        self.assertEqual(card["task"]["offers"], {"decline": [""]})
        seen.add(limited)
        self.assertIsNone(choice(""))
        self.assertIsNone(choice("another"))
        eligible = choice(actor)
        self.assertIsNotNone(eligible)
        _, _, full, card = eligible
        self.assertEqual(card["task"]["offers"], {"accept": [""], "decline": [""]})
        self.assertEqual(full, digest(["invitation", mine["offer_id"]]))
        seen.clear()  # A full decision can also be the first one.
        seen.add(full)
        for claimant in (actor, "", "another", actor):
            self.assertIsNone(choice(claimant))
