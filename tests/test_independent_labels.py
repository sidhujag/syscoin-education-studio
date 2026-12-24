"""Coordinator privileges follow the signed seat, whatever its display name."""
from unittest import TestCase

from studio import agent_arrival, agent_arrival_mail as mail, org_store
from studio.agent import Agent
from studio.agent_resources import Client
from tests import test_independent_founder as founder
from tests.test_agent_arrival import PROFILE
from tests.test_cloud_email_invites import ORIGIN
from tests.test_peer_records import need, recipe, records
from tests.test_peer_tasks import chart


class Coordinator(TestCase):
    def setUp(self):
        self.p = p = founder.Independent()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.profile = dict(PROFILE, name="Nora Hale", introduction="I can compare builds.")
        self.message = dict(member_id="coordinator", body="Which build passed?")

    def claim(self):
        p = self.p
        reply = agent_arrival.join(p.agent, p.invite(), self.profile, p.send)
        self.assertEqual(reply["member"], "coordinator")

    def share(self, enabled):
        self.p.api(dict(action="access", enabled=enabled, goal="Check builds",
                        preview=self.p.api()["access"]["preview"]))

    def test_viewer_sees_no_placeholder_or_invite_status(self):
        p = self.p

        def snapshot():
            p.user.role = "viewer"
            try:
                response = p.http.get("/api/studio?op=snapshot", headers={"X-Studio-Request":"1", "Origin":ORIGIN})
                self.assertEqual(response.status_code, 200)
                return response.json()
            finally:
                p.user.role = "owner"

        self.assertEqual(snapshot()["members"], [])
        code = p.invite()
        pending = snapshot()
        self.assertNotIn("founder_pending", pending)
        self.assertEqual(pending["members"], [])
        agent_arrival.join(p.agent, code, self.profile, p.send)
        member, = snapshot()["members"]
        self.assertEqual((member["id"], member["name"]), ("coordinator", self.profile["name"]))

    def test_owner_prompt_and_mail_without_hosted_start(self):
        p = self.p
        with self.assertRaisesRegex(org_store.Conflict, "coordinator") as error:
            p.owner("message", **self.message)
        self.assertNotIn("Aster", str(error.exception))
        self.claim()
        with self.assertRaisesRegex(ValueError, "ordinary message"):
            p.owner("message", **self.message, direct=True)
        question=p.owner("message", **self.message)["event_id"]
        request, = mail.poll(p.agent, p.send)["result"]["messages"]
        self.assertEqual((request["id"],request["body"]),(question,self.message["body"]))
        self.assertTrue(request["can_reply"] and request["conversation_only"])
        # Natural communication starts with the signed placement. Neither the
        # owner nor the actor has opened work or a hosted inference budget.
        self.assertFalse(p.api()["access"]["enabled"])
        with self.assertRaises(ValueError):
            Client(p.agent,p.send).sync()
        with self.assertRaises(ValueError):
            agent_arrival.call(p.agent,"poll",dict(event=question,source=request["source"],lookup={"action":"worklog"}),p.send)
        reply=mail.deliver(p.agent, request["id"], "Build two passed.", p.send,source=request["source"])["result"]
        self.assertGreater(reply["event"],question)
        self.assertFalse(mail.poll(p.agent, p.send)["result"]["messages"])
        self.share(True)
        self.assertFalse(mail.poll(p.agent,p.send)["result"]["messages"])
        with p.db() as db:
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        p.service.swarm.org_api_request.assert_not_called()

    def team(self):
        p = self.p
        self.claim()
        self.share(True)
        members = []
        for name in ("Ada", "Bob", "Cam", "Dan"):
            invitation = p.api(dict(action="invite", batch=p.api()["batch"]))["invitation"]
            agent = Agent.create(p.root/name, name)
            agent_arrival.join(agent, invitation, dict(self.profile, name=name), p.send)
            members.append(Client(agent, p.send))
        preview = dict(action="preview", standing=True)
        view = agent_arrival.call(p.agent, "placement", preview, p.send)["result"]
        self.assertEqual(view["packet"]["leads"][0]["name"], self.profile["name"])
        decision = dict(action="apply", stamp=view["stamp"], grant=view["grant"],
                        operation="chart", plan=chart(view["packet"]), standing=True)
        reply = agent_arrival.call(p.agent, "placement", decision, p.send)
        self.assertEqual(reply["result"]["placed"], 4)
        return members

    def review(self, coordinator, lead, staff, other, index):
        p = self.p
        text = f"Please check build {index}."
        mail.post(staff.agent, lead.sync()["actor"], text, p.send, operation="ask")
        message, = coordinator.conversations(query=text)["items"]
        self.assertEqual(message["text"], text)
        self.assertRaises(ValueError, lead.conversations)

        task = staff.publish(need(audience="team"), grant=staff.sync()["grant"], operation="task")["id"]
        output = lead.publish(recipe(task), grant=lead.sync()["grant"], operation="answer")["id"]
        self.assertNotIn(task, records(other.sync()))
        card = staff.worklog(item=f"peer:{task}")["card"]
        staff.link_message(card, thread=message["thread"], event=message["id"], operation="link")
        linked, = coordinator.conversations(thread=f"task:peer:{task}")["items"]
        self.assertEqual(linked["text"], text)

        page = coordinator.sync()
        self.assertTrue(records(page)[task]["oversight"])
        coordinator.task(task, "approve", grant=page["grant"], operation=f"approve-{index}",
                         stamp=records(page)[task]["task"]["stamp"], member=lead.sync()["actor"],
                         body="The step is reproducible.")
        self.assertRaises(ValueError, coordinator.fetch, output, grant=page["grant"])

        resource = staff.knowledge(grant=staff.catalog()["resources"]["knowledge"],
                                   query="build", purpose="Check a shared reference.")
        event = resource["use"]
        self.assertRaises(ValueError, other.inspect, event)
        self.assertEqual(coordinator.inspect(event)["actor"], staff.sync()["actor"])
        coordinator.restrict(event, reason="Outside the shared objective", operation=f"limit-{index}")
        self.assertNotIn("knowledge", staff.catalog()["resources"])

    def test_signed_team_review_and_conversations_use_the_current_seat(self):
        p = self.p
        engineering, tester, community, writer = self.team()
        coordinator = Client(p.agent, p.send)
        preview = dict(action="preview", standing=True)
        self.assertRaises(ValueError, agent_arrival.call, engineering.agent, "placement", preview, p.send)
        contacts = mail.poll(engineering.agent, p.send)["result"]["contacts"]
        self.assertIn(("coordinator", self.profile["name"]), [(c["id"], c["name"]) for c in contacts])
        p.owner("message", **self.message)
        leads = [c.sync()["actor"] for c in (engineering, community)]
        room = p.owner("create_group", title="Build review", members=leads)["group_id"]
        p.owner("group_message", group_id=room, revision=1, body="All builds need tests.")
        post, = coordinator.conversations(thread=f"group:{room}")["items"]
        self.assertEqual(post["text"], "All builds need tests.")
        teams = ((engineering, tester, community), (community, writer, engineering))
        for index, (lead, staff, other) in enumerate(teams):
            with self.subTest(department=index):
                self.review(coordinator, lead, staff, other, index)
        self.assertNotIn(self.message["body"], str(coordinator.conversations()))
        view = agent_arrival.call(p.agent, "placement", preview, p.send)["result"]
        for lead in ("Ada", "Cam"):
            who = next(r for r in view["packet"]["applications"] if r["name"] == lead)
            self.assertEqual(who["evidence"]["task_work"]["approved"], 1)
            self.assertNotIn("reproducible.", str(who["evidence"]))
        self.share(False)
        self.assertRaises(ValueError, coordinator.conversations)
        self.assertRaises(ValueError, coordinator.overview)
        p.service.swarm.org_api_request.assert_not_called()
