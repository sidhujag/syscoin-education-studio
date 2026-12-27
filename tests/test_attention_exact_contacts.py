"""Resolve only the current received senders, without walking the directory."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_chat, agent_studio_turn
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_placement


class ExactAttentionContacts(TestCase):
    def test_signed_sender_chunks_exclude_unknown_retired_and_unrequested_members(self):
        origin = "https://studio.example"
        self.enterContext(patch.object(test_peer_placement.Placement.exchange,
                                       "studio_origin", origin, create=True))
        team = test_peer_placement.Placement()
        setup_fixture(self,team)
        agent, peer, retired = [team.submit(name) for name in ("Bob", "Ana", "Cam")]
        team.call(team.decision())
        for person in (agent, peer, retired):
            agent_arrival.call(person, "status", {}, team.exchange)
        client = agent_chat.Client(agent, team.exchange)
        target = agent_chat.Client(peer, team.exchange).member
        departed = agent_chat.Client(retired, team.exchange).member
        with team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",
                       (team.now, departed))
        team.share(False)  # Recipient preferences remain available during shared-work pause.
        expected, = client.contacts(ids=[target])["items"]
        # Simulate received observations from many unknown or no-longer-current IDs.
        # The signed native directory, rather than these local facts, decides eligibility.
        wanted = sorted([target, departed] + [f"unknown-{i:02}" for i in range(31)])
        def observation(sender, **changes):
            body = dict(sender=sender, direction="incoming", kind="message",
                        thread="pair:"+":".join(sorted((client.member, sender))))
            body.update(changes)
            return dict(source="studio_chat", scope=["workspace","reference",client.member], body=body)
        page = dict(items=[observation(sender) for sender in wanted] + [
            observation("coordinator", direction="outgoing"),
            observation("coordinator", thread="group:1"),
            observation(target)])
        team.sent.clear()
        with patch.object(agent_studio_turn, "transport", return_value=team.exchange):
            result = agent_studio_turn.attention_contacts(agent, page, current=lambda db: True)
        self.assertEqual(result, [dict(id=target, seat=expected["seat"])])
        requests = [p["data"] for p in team.sent if p["action"]=="chat"]
        self.assertEqual(requests, [dict(action="contacts", ids=wanted[:32]),
                                    dict(action="contacts", ids=wanted[32:])])
        answer = client.preference(result[0], "muted", operation="exact-sender-mute")
        self.assertEqual(next(c for c in client.contacts(ids=[target])["items"]
                              if c["id"]==target)["preference"], "muted")
        self.assertIsInstance(answer, dict)
