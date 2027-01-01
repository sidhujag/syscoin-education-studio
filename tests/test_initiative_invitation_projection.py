"""The worker settles each invitation only for choices it actually had."""
import sqlite3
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

    def test_public_offer_reopens_once_even_if_the_board_stays_claimed(self):
        actor = "worker"
        scope = SimpleNamespace(actor=actor, owner=False, enabled=True, oversees=lambda _: False,
                                seat=lambda member: SimpleNamespace(key=member))
        board = SimpleNamespace(scope=scope, circles={7: None})
        mine = dict(member=actor, state="offered", at=2, offer_id=19)
        row = dict(id=7, actor="author", name="Author", audience="studio", kind="opportunity",
                   title="Check the build", body="Find the missing package.", expected="Log",
                   target=0, state="claimed", exclusive=True, source="", format="", result="",
                   checks=0, uses=0, reason="")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        agent_initiative.supervision.install(db)
        client = SimpleNamespace(agent=SimpleNamespace(store=lambda: db),
                                 pages=lambda **_: [dict(actor=actor, goal="build", records=[row])])
        spec = dict(member=actor, grant="board", goal="build", objective="Build", focus="Logs")
        previous = ""

        def poll(claimant):
            nonlocal previous
            row["claimant"] = claimant
            offers = org_peer_tasks._choices(board, row, {actor: mine}, "")
            row["task"] = dict(state="offered", stamp="current", commitments=[mine], offers=offers)
            changed, prompt, stamps = agent_initiative._snapshot(client, spec, previous, "check")
            if previous:
                self.assertEqual(changed, previous)
            previous = changed
            notices = stamps.get("reviews", ())
            # A plain-text response settles the exact notices the model saw.
            db.executemany("INSERT INTO peer_supervision VALUES('check',?)", [(s,) for s in notices])
            return set(agent_initiative._actions(prompt)) if notices else set()

        limited = poll("another")
        self.assertIn("decline_7", limited)
        self.assertNotIn("accept_7", limited)
        self.assertFalse(poll("another"))
        self.assertIn("accept_7", poll(actor))
        for claimant in (actor, "another", actor):
            self.assertFalse(poll(claimant))
