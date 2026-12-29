"""Cold arrivals and signed work in one active organization, without hosted follow-up."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_cloud, org_arrival_mail
from studio import agent_template, org_chat, org_shared_work, org_store, organization
from studio.agent import Agent
from studio.agent_store import StoreError
from tests.peer_workspace import peer_workspace


class IndependentWorkers(TestCase):
    def test_two_private_disks_and_one_shared_studio(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        goal = "Check the release logs against approved build evidence."
        team = self.enterContext(peer_workspace(goal))
        self.assertEqual(len(set(team.directories)), 2)
        for index, agent in enumerate(team.agents):
            self.assertEqual(agent.path.file.parent, team.directories[index])
            self.assertTrue(agent.path.file.is_file())
        with team.service.pool.connection() as pg:
            self.assertIsNotNone(pg.execute("SELECT to_regclass('org_members')").fetchone()[0])
        with self.assertRaises(StoreError):
            Agent(agent_cloud.Fleet(team.directories[0], team._keys[1]).slot("worker"))

        signed = {}
        for i, agent in enumerate(team.agents):
            self.assertEqual((agent.actor, agent.name), (team.actors[i], team.names[i]))
            self.assertFalse(agent.inspect()["person"]["paused"])
            saved = agent_arrival.receipt(agent)
            self.assertEqual((saved["member"], saved["state"]), (team.members[i], "placed"))
            # Cold status returns this placement's exact current shared context,
            # without another member's private data or any local credential.
            expected = dict(starter=agent_template.STARTER, role="Build verification",
                            rank="staff", direction=goal,
                            organization=dict(coordinator="Aster Venn", supervisor="Engineering lead",
                                              purpose=goal))
            self.assertEqual(agent_arrival.call(team.reopen(i), "status", {}, team.transport),
                             dict(saved, result=expected))
            signed[saved["member"]] = (saved["id"], agent.identity, agent_arrival.public_key(agent, create=False))
        self.assertEqual(len({r[1] for r in signed.values()}), 2)
        self.assertEqual(len({r[2] for r in signed.values()}), 2)
        with team.db() as db:
            ctl = org_store.settings(db)
            self.assertEqual((ctl["goal"], ctl["epoch"], ctl["enabled"]), (goal, team.epoch, 0))
            self.assertTrue(org_shared_work.access(db)["enabled"])
            self.assertTrue(set(team.members) <= org_arrival_mail.external(db))
            self.assertIn("coordinator",org_arrival_mail.external(db))
            self.assertEqual(signed, {r[0]: tuple(r[1:]) for r in db.execute("""
                SELECT member,id,identity,public_key FROM org_arrivals WHERE state='placed' AND sponsor='' AND member=ANY(%s::text[])""",(list(team.members),))})
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            version = ctl["version"]

        # Both peers see the same owner request. The endpoint commits one reply
        # per person, including across a lost acknowledgment and a fresh worker.
        swarm = team.service.swarm
        swarm.org_api_request.assert_not_called()
        group = organization.act(swarm, dict(action="create_group", version=version, request_id="group",
                                  members=list(team.members), title="Release check"), now=team.now)
        room = group["group_id"]
        question = organization.act(swarm, dict(action="group_message", version=group["version"], group_id=room,
            request_id="ask", revision=1, body="@Tala Fen @Oren Lake Which build failed?"), now=team.now)["event_id"]

        def lost(request):
            team.transport(request)
            raise TimeoutError("Committed before client receipt.")

        for i, agent in enumerate(team.agents):
            item, = mail.poll(agent, team.transport)["result"]["messages"]
            self.assertEqual((item["group_id"], item["id"]), (room, question))
            answer = f"Build three failed according to {agent.name}."
            with self.assertRaises(TimeoutError):
                mail.deliver(team.reopen(i), question, answer, lost)
            self.assertEqual(mail.deliver(team.reopen(i), question, answer, team.transport)["result"]["state"],
                             "delivered")
            self.assertFalse(mail.poll(team.reopen(i), team.transport)["result"]["messages"])
        with team.db() as db:
            posts = org_chat.history(db, team.now, f"group:{room}")["items"]
            self.assertEqual([p["member_id"] for p in posts], ["owner", *team.members])
            self.assertEqual([p["answers"] for p in posts[1:]], [[question], [question]])
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            self.assertTrue(org_shared_work.access(db)["enabled"])
            swarm.org_api_request.assert_not_called()
