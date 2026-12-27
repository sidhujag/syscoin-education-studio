"""Opt-in, offline Chromium → Studio HTTP → native PostgreSQL owner workflow.

Set STUDIO_TEST_PG_URL to a disposable loopback database, install the normal
portal test dependencies and run
STUDIO_TEST_TEAM_BOARD=1 python -m unittest tests.test_team_board_live
Set STUDIO_TEAM_BOARD_EVIDENCE to a directory to save synthetic screenshots.
"""

from base64 import b64encode
import json
import os
from pathlib import Path
from subprocess import PIPE, Popen
from threading import Timer
from unittest import TestCase, skipUnless

from tests.borrowed_fixture import setup_fixture


@skipUnless(os.getenv("STUDIO_TEST_TEAM_BOARD") == "1", "Opt in with STUDIO_TEST_TEAM_BOARD=1.")
class TeamBoardLive(TestCase):
    def place_reviewer(self, web):
        """A real signed staff placement, with a synthetic solid-color portrait."""
        from studio import cloud_assembly, sdk
        from tests.independent_fixtures import current, place
        from tests.test_appearance import png

        team = web.fixture
        reviewer = sdk.Client.create(team.root / "reviewer", team.transport)
        batch = cloud_assembly.status(team.owner)["batch"]
        invite = cloud_assembly.change(team.owner, dict(action="invite", batch=batch), authorize=lambda: True)
        name = "María José Villaseñor Nakamura Fernández-Watanabe 李"
        reviewer.join(invite["invitation"], dict(name=name, role="Caption review", region="Global",
                      qualifications="Synthetic fixture", introduction="Check the captions."))
        founder = team.agents["coordinator"]
        offer = founder.work.placements()
        packet = offer["packet"]
        by = {row["name"]: row["application"] for row in packet["applications"]}
        plan = [*current(packet).values(), place(by[name], by["Engineering Lead"], "engineering", role="Review")]
        founder.work.place(offer, dict(placements=plan), operation="place-reviewer")
        identity = reviewer.status()
        portrait = reviewer.appearances.propose(png((95, 154, 198)), rights="synthetic", previous=0)
        accepted = founder.appearances.review(portrait, application=identity["id"], decision="accept")
        self.assertEqual(accepted["state"], "active")
        self.member = identity["member"]
        self.name = name
        self.asset = portrait["asset"]
        return reviewer

    def setUp(self):
        from tests import historical_hosted_receipts as archived, test_cloud_people as people
        from studio import org_store, peer_participation
        from scripts.build_portal import ASSETS

        web = self.web = setup_fixture(self, people.Channels())
        reviewer = self.place_reviewer(web)
        self.room = web.owner_post("group", action="create_group", title="Workshop notes",
                                   members=[self.member, web.marketing], teams=[])["group_id"]
        self.api = people.API

        # Independent actors sign the task and its progress on their own stores.
        founder = web.fixture.agents["coordinator"].work
        worker = reviewer.work
        task = dict(kind="opportunity", title="Verify the setup guide", body="Check the translated captions.",
                    expected="A reviewed set of captions")
        key = founder.publish(task, grant=founder.sync()["grant"], operation="publish-guide")["id"]
        # Enough open work for the narrow-screen jump and a signed-in continuation.
        ready = []
        for topic in ("audio levels", "speaker names", "timestamps", "chapter titles"):
            item = dict(kind="opportunity", title="Check "+topic, body="Review the "+topic+" in the preview.",
                        expected="Review notes on "+topic)
            opened = founder.publish(item, grant=founder.sync()["grant"], operation=f"open-{len(ready)}")
            ready.append(f"peer:{opened['id']}")
        blocker = "Missing the final transcript."
        update = "Checked the first three captions."
        action = "Compare the last caption."
        progress = dict(peer_participation.unknown_progress(), blockers=blocker, next_action=action)

        def report(step, body, operation, status=None):
            grant = worker.sync()["grant"]
            current = worker.task_history(key, grant=grant)["task"]
            worker.task(key, step, stamp=current["stamp"], grant=grant, operation=operation, body=body,
                        progress=status)

        report("volunteer", "I can review the captions.", "take-guide")
        report("update", update, "blocked-guide", progress)

        def resume():
            report("update", "Received the transcript.", "resume-guide", dict(progress, blockers=""))
            self.assertTrue(reviewer.report_activity("working")["accepted"])

        self.clear_blocker = resume

        # Owner questions are retained records. Exercise their current resolution
        # path without installing a hosted scheduler or a model account.
        question = "Should we keep the preview internal?"
        with org_store.database(web.service.swarm.db_path, write=True) as db:
            now = web.fixture.now
            decision = org_store.event(db, now, self.member, "owner", "Preview audience",
                                       question, attention=True)
            archived.direct(db, now, decision)

        item = f"peer:{key}"
        message = "The original caption review."
        event = web.owner_post("group-message", group_id=self.room, revision=1, body=message)["event_id"]
        card = web.ok(web.client.get(self.api + "worklog&item=" + item))["card"]
        link = dict(key=item, stamp=card["stamp"], thread=f"group:{self.room}", event=event,
                    link=True, operation="link-guide")
        self.assertTrue(web.ok(web.client.post(self.api + "task-link", json=link))["linked"])
        self.data = dict(origin=web.config.origin, assets=sorted(ASSETS), member=self.member,
                         room=self.room, name=self.name, asset=self.asset, event=event, message=message,
                         key=item, title=task["title"], ready=ready, blocker=blocker, update=update, action=action,
                         decision=decision, question=question, answer="Keep it internal for now.",
                         post="The captions are ready for review.", edited_post="The captions are ready for the final review.",
                         direct="Review the caption timing.", edited_direct="Review the opening caption timing.")

        # A signed member-created channel requires explicit restoration. Owner-created
        # channels can reopen on a new message and cannot exercise that restriction.
        lead = web.fixture.agents["engineering"].chat
        def channel(topic):
            room = lead.create("Workshop "+topic, operation=topic)["group_id"]
            contact, = lead.contacts(ids=[self.member])["items"]
            lead.invite(lead.get(room), contact, operation="invite-"+topic)
            invitation, = reviewer.chat.invitations()["items"]
            reviewer.chat.accept(invitation, operation="join-"+topic)
            return room

        native = channel("captions")
        group = lead.get(native)
        root = lead.post(group, "How did the mobile run go?", operation="mobile")["event_id"]
        reviewer.chat.post(reviewer.chat.get(native), "Ran normally.", operation="status", reply_to=root)
        self.data.update(native=native, root=root, revision=group["revision"], reply="Keep this device reply")

        # Work opens this reply on historical pages of both the channel and thread.
        room = channel("release")
        group = lead.get(room)
        root = lead.post(group, "Check the release build.", operation="release-build")["event_id"]
        linked = reviewer.chat.post(reviewer.chat.get(room), "Initial check passed.", operation="initial",
                                    reply_to=root)["event_id"]
        card = web.ok(web.client.get(self.api + "worklog&item=" + item))["card"]
        link = dict(key=item, stamp=card["stamp"], thread=f"group:{room}", event=linked,
                    link=True, operation="link-reply")
        self.assertTrue(web.ok(web.client.post(self.api + "task-link", json=link))["linked"])
        lead.post(lead.get(room), "Recheck before release.", operation="recheck", reply_to=root)
        current = web.ok(web.client.get(self.api + f"conversation&member=group:{room}"))["group"]
        self.assertTrue(web.owner_post("group", action="archive_group", group_id=room,
                                       checkpoint=current["status"]["checkpoint"])["archived"])
        self.data.update(release=room, linked=linked, parent=root, release_revision=group["revision"],
                         followup="Keep this release reply.")

    def test_owner_work_and_chats(self):
        from fastapi.testclient import TestClient
        from studio import cloud

        web = self.web
        # The browser must carry its own session, request and origin headers.
        # The ASGI client has no sign-in cookies or authorization defaults.
        http = self.enterContext(TestClient(cloud.routes(web.service), base_url=web.config.origin))
        script = Path(__file__).with_name("support") / "team_board_live.cjs"
        # PostgreSQL credentials stay in this process.
        keys = ("PATH", "HOME", "TMPDIR", "NODE_PATH", "CHROME_PATH",
                "PLAYWRIGHT_BROWSERS_PATH", "STUDIO_TEAM_BOARD_EVIDENCE")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        with Popen(["node", script], env=env, stdin=PIPE, stdout=PIPE, text=True, encoding="utf-8") as browser:
            timeout = Timer(180, browser.kill)
            timeout.start()
            try:
                def send(data):
                    print(json.dumps(data), file=browser.stdin, flush=True)

                send(dict(self.data, cookie=dict(name=cloud.SESSION, value=web.client.cookies[cloud.SESSION])))
                for line in browser.stdout:
                    frame = json.loads(line)
                    if frame.get("action") == "resume":
                        self.clear_blocker()
                        send({})
                        continue
                    self.assertTrue(frame["url"].startswith(self.api))
                    reply = http.request(**frame)
                    send(dict(status=reply.status_code, headers=dict(reply.headers),
                              body=b64encode(reply.content).decode("ascii")))
                self.assertEqual(browser.wait(timeout=15), 0, "Chromium owner workflow failed")
            finally:
                timeout.cancel()
                if browser.poll() is None:
                    browser.kill()

        # Read durable results from a new service. Check each restored channel
        # and parent separately, including the dropped response on the Work link.
        cold = web.cold(web.client)

        def bodies(thread, edited=None):
            rows = web.ok(cold.get(self.api + "conversation&member=" + thread))["items"]
            if edited:
                # The owner sees one bubble, but both records survive a restart.
                original, current = rows[-2:]
                self.assertEqual(current["reply"]["id"], original["id"])
                for row in (original, current):
                    edit = row["edit"]
                    self.assertEqual((edit["original"], edit["previous"], edit["current"], edit["body"]),
                                     (original["id"], original["id"], current["id"], edited))
            return [row["body"] for row in rows]

        self.assertEqual(bodies(f"group:{self.room}", self.data["edited_post"]),
                         [self.data["message"], self.data["post"], self.data["edited_post"]])
        self.assertEqual(bodies(f"group:{web.room}"), [])
        self.assertEqual(bodies("dm:" + self.member, self.data["edited_direct"]),
                         [self.data["question"], self.data["answer"], self.data["direct"], self.data["edited_direct"]])
        self.assertEqual(bodies("dm:" + web.marketing), [])
        self.assertEqual(cold.get(self.api + f"briefing&item=decision:{self.data['decision']}").status_code, 409)
        native, root = self.data["native"], self.data["root"]
        branch = web.ok(cold.get(self.api + f"conversation&member=group:{native}&root={root}"))
        self.assertFalse(branch["group"]["status"]["restore_required"])
        self.assertEqual(branch["group"]["revision"], self.data["revision"])
        self.assertCountEqual(branch["group"]["members"], [web.engineering, self.member])
        self.assertEqual(branch["root"]["id"], root)
        self.assertEqual([(row["member_id"], row["body"], row["reply"]["id"]) for row in branch["items"]],
                         [(self.member, "Ran normally.", root), ("owner", self.data["reply"], root)])
        self.assertEqual(bodies(f"group:{native}"), ["How did the mobile run go?", "Ran normally.", self.data["reply"]])
        room, root = self.data["release"], self.data["parent"]
        branch = web.ok(cold.get(self.api + f"conversation&member=group:{room}&root={root}"))
        self.assertFalse(branch["group"]["status"]["restore_required"])
        self.assertEqual(branch["group"]["revision"], self.data["release_revision"])
        self.assertCountEqual(branch["group"]["members"], [web.engineering, self.member])
        self.assertEqual(branch["root"]["id"], root)
        self.assertEqual(branch["items"][0]["id"], self.data["linked"])
        self.assertEqual([(row["member_id"], row["body"], row["reply"]["id"]) for row in branch["items"]],
                         [(self.member, "Initial check passed.", root), (web.engineering, "Recheck before release.", root),
                          ("owner", self.data["followup"], root)])
        self.assertEqual(bodies(f"group:{room}"), ["Check the release build.", "Initial check passed.",
                                                 "Recheck before release.", self.data["followup"]])
