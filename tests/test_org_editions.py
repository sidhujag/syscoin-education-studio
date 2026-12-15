"""Accepted marketing revisions, local owner decisions and offline Outreach calls."""

from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from studio import attention, channel_profiles, editorial, org_editions, org_store, outreach
from tests import test_contributor_outreach as bylines, test_org_coordination as briefs, test_outreach as drafts


STORY = {"frames": [
    {"scene": "outdoors", "member_ids": ["marketing"], "caption": "One flower, different visitors."},
    {"scene": "studio", "member_ids": [], "caption": "One header may meet two different targets."}]}
BODY = "Compare two bees visiting a single lavender flower."


class AcceptedEdition(TestCase):
    def setUp(self):
        # Coordination supplies disposable stores and forbids sockets, subprocesses and live providers.
        from studio import codex_runner
        from studio.swarm import Swarm
        self.dispatch, self.transport = Swarm._request, codex_runner.request
        self.c = briefs.Coordination()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.r = self.c.r
        self.enterContext(patch("time.time", side_effect=lambda: self.r.now))
        editorial.init(self.r.path)
        self.configure()
        self.source = self.c.source()
        self.run = self.source["source_id"]
        self.calls = []

    def configure(self):
        outreach.init(self.r.path)
        self.s = self.r.swarm
        self.s.model_available = self.s.model_configured = Mock(return_value=True)
        self.s._request = Mock(side_effect=self.infer)

    def infer(self, name, model, context, schema, instructions, **kwargs):
        self.assertIn(name, ("outreach_draft", "outreach_check"))
        self.calls.append((name, context))
        return (drafts.draft(context["channel"]) if name == "outreach_draft" else drafts.CHECK), (10, 7)

    def accept(self, title="Garden puzzle", *, body=BODY, sourced=True, accept=True, joint=False):
        project = self.c.create("joint" if joint else "marketing", title="Internal project " + title,
                                body="Confidential owner direction.", **(self.source if sourced else {}))
        if joint:
            self.c.turn("coordinator", key=project, lead="engineering", status="active")
            self.c.turn("engineering", key=project, deliverable=dict(kind="brief", title="Engineering review",
                                                                   body="Separate confidential finding."))
        self.c.turn("coordinator", key=project, lead="marketing", status="active")
        self.c.turn("marketing", key=project, deliverable=dict(kind="storyboard", title=title, body=body,
                    fixture=json.dumps(STORY), code="Confidential code"))
        self.c.turn("coordinator", key=project, status="done", note="Confidential coordinator assessment.")
        self.c.call("stop")
        item = self.c.item(project)
        self.assertEqual(item["phase"], "owner")
        if accept:
            self.c.decide("accept", project_id=project, revision=item["revision"])
        return {"project_id": project, "revision": self.c.item(project)["revision"]}

    def request(self, preview, action="approve", **extra):
        return {**{k: preview[k] for k in ("project_id", "revision", "version")}, "action": action,
                "request_id": uuid4().hex, **extra}

    def approve(self, query, **extra):
        return org_editions.decide(self.s, self.request(org_editions.preview(self.s, query), **extra))

    def submit(self, item, **extra):
        data = {"run_id": self.run, "channels": ["x"], "edition_id": item["edition_id"], **extra}
        return outreach.submit(self.s, data)["id"]

    def hold(self, run):
        return attention.enqueue(self.r.path, event_key=uuid4().hex, title="Review", body="Owner question",
                                 category="release_authority", run_id=run, mode="openai")

    def settle(self):
        for _ in range(20):
            if not outreach.process_one(self.s):
                return
        self.fail("Drafting did not stop")

    def test_joint_work_exact_preview_and_independent_checks(self):
        query = self.accept(joint=True)
        page = self.s.catalog["auxpow-core"]
        attached = [{key: page[key] for key in ("title", "url")}]
        self.r.update("UPDATE org_work SET sources=? WHERE kind='storyboard'", json.dumps(attached))
        preview = org_editions.preview(self.s, {k: [str(v)] for k, v in query.items()})
        self.assertTrue(preview["author"])
        self.assertFalse(preview["edition_id"])
        self.assertEqual(preview["work"], {"kind": "storyboard", "title": "Garden puzzle", "body": BODY,
            "version": 1, "sources": [*attached, {"title": page["title"] + " · checked revision",
                                               "url": page["source_pin"]}], "story": {"frames": [
                {k: frame[k] for k in ("scene", "caption")} for frame in STORY["frames"]]}})
        self.assertNotIn("Confidential", str(preview))
        self.assertEqual(outreach.state(self.s, self.run)["editions"], [])
        self.assertRaises(ValueError, self.submit, preview, edition_id=uuid4().hex)
        accepted = org_editions.decide(self.s, self.request(preview, publish_after=self.r.now + 3600))
        self.assertRegex(accepted["edition_id"], "^[0-9a-f]{32}$")
        self.assertFalse(self.r.rows("SELECT * FROM outreach_campaigns"))
        self.assertFalse(self.r.one("SELECT enabled FROM org_control")[0])
        self.assertEqual(self.calls, [])
        key = self.submit(accepted)
        self.settle()
        self.assertEqual([n for n, _ in self.calls], ["outreach_draft", "outreach_check"])
        writer, reviewer = [ctx for _, ctx in self.calls]
        self.assertEqual(writer["edition"], preview["work"])
        self.assertNotIn(accepted["edition_id"], str(writer))
        self.assertNotIn("edition", reviewer)
        self.assertNotIn(BODY, str(reviewer))
        state = outreach.state(self.s, set_id=key)
        card, = state["campaigns"]
        self.assertEqual(card["status"], "review")
        self.assertEqual(card["edition"]["work"], preview["work"])
        self.assertEqual(card["edition_id"], accepted["edition_id"])
        self.assertEqual(card["edition"], outreach.state(self.s, self.run)["editions"][0])
        for hidden in ("Confidential", "Internal project", "confidential finding", "Private reviewer",
                       "member_ids", "project_id", accepted["author"], self.source["source_version"]):
            self.assertNotIn(hidden, str([state, self.calls]))
        outreach.update(self.s, {"id": key, "action": "approve", "channel": "x", "revision": 1})
        self.assertEqual(self.submit(accepted), key)
        self.settle()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.r.one("SELECT status FROM outreach_campaigns")[0], "approved")

    def test_one_source_two_editions_and_ordinary_set_remain_independent(self):
        first = self.approve(self.accept(), publish_after=self.r.now + 86400)
        second = self.approve(self.accept("A different puzzle", body="Try two rulers instead."),
                              publish_after=self.r.now - 1)
        a, b = self.submit(first), self.submit(second)
        original = outreach.submit(self.s, {"run_id": self.run, "channels": ["x"]})
        self.assertEqual(len({a, b, original["id"]}), 3)
        self.settle()
        self.assertEqual([ctx.get("edition", {}).get("body") for role, ctx in self.calls if role=="outreach_draft"],
                         [BODY, "Try two rulers instead.", None])
        self.r.restart()
        self.configure()
        state = outreach.state(self.s, self.run)
        self.assertEqual([it["id"] for it in state["upcoming"]], [second["edition_id"], first["edition_id"]])
        self.assertEqual(len(state["editions"]), 2)
        self.assertEqual((self.submit(first), self.submit(second)), (a, b))
        self.assertEqual(outreach.submit(self.s, {"run_id": self.run, "channels": ["x"]}), original)
        self.settle()
        self.assertEqual(len(self.calls), 6)
        org_editions.decide(self.s, self.request(first, "withdraw"))
        state = outreach.state(self.s, self.run)
        self.assertEqual([it["id"] for it in state["upcoming"]], [second["edition_id"]])
        self.assertEqual({it["id"]: it["status"] for it in state["campaigns"]},
                         {a: "blocked", b: "review", original["id"]: "review"})
        self.assertNotIn(BODY, str(state))

    def test_concurrent_decisions_retries_and_frozen_byline(self):
        query = self.accept()
        request = self.request(org_editions.preview(self.s, query))
        with ThreadPoolExecutor(max_workers=5) as pool:
            approved = list(pool.map(lambda _: org_editions.decide(self.s, request), range(7)))
        self.assertEqual(len({a["edition_id"] for a in approved}), 1)
        author = bylines.author(name="Pip Sillinger")
        profile = channel_profiles.save_contributor(self.s, author)["contributor"]
        args = bylines.assignment(profile, self.run)
        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = list(pool.map(lambda a: self.submit(a, **args), approved))
        self.assertEqual(len(set(ids)), 1)
        self.assertNotEqual(self.submit(approved[0]), ids[0])
        channel_profiles.save_contributor(self.s, {**author, "version": 1, "name": "Pip Evergreen"})
        self.assertEqual(self.submit(approved[0], **args), ids[0])
        self.settle()
        card = next(c for c in outreach.state(self.s)["campaigns"] if c["id"] == ids[0])
        self.assertEqual(card["bylines"]["x"]["name"], "Pip Sillinger")
        self.assertEqual(card["contributor_version"], 1)
        self.assertEqual(len(self.calls), 4)

    def test_revoked_receipts_cannot_reauthorize_and_reapproval_is_distinct(self):
        query = self.accept()
        preview = org_editions.preview(self.s, query)
        request = self.request(preview)
        approved = org_editions.decide(self.s, request)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, self.request(preview))
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, {**request, "publish_after": 123})
        self.submit(approved)
        withdraw = self.request(approved, "withdraw")
        revoked = org_editions.decide(self.s, withdraw)
        self.r.restart()
        self.configure()
        self.assertEqual(org_editions.decide(self.s, withdraw), revoked)
        self.assertNotEqual(preview["version"], revoked["version"])
        self.assertFalse(revoked["edition_id"])
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, request)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, self.request(preview))
        self.assertRaises(ValueError, self.submit, approved)
        new = self.approve(query)
        self.assertNotEqual(new["edition_id"], approved["edition_id"])
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, withdraw)
        self.assertRaises(ValueError, self.submit, approved)
        self.assertFalse(outreach.process_one(self.s))
        self.assertEqual(self.calls, [])

    def test_cannot_override_approval_or_attach_another_source(self):
        query = self.accept()
        preview = org_editions.preview(self.s, query)
        self.assertEqual(preview["work"]["sources"][0]["url"], self.s.catalog["auxpow-core"]["url"])
        for fields in ({"body": "Swap in new copy"}, {"work": preview["work"]}, {"publish_after": True},
                       {"publish_after": -1}, {"publish_after": 4102444801}, {"publish_after": 12.0},
                       {"request_id": ""}, {"project_id": True}, {"revision": str(query["revision"])},
                       {"version": ""}, {"action": "send"}, {"action": "approve", "send": True}):
            self.assertRaises(ValueError, org_editions.decide, self.s, self.request(preview, **fields))
        for q in ({}, {**query, "edit": 1}, {**query, "project_id": ["1", "2"]},
                  {**query, "revision": True}, {**query, "revision": 2**63}):
            self.assertRaises(ValueError, org_editions.preview, self.s, q)
        self.assertFalse(self.r.rows("SELECT * FROM outreach_editions"))
        approved = self.approve(query)
        for fields in ({"run_id": self.c.source()["source_id"]}, {"edition_id": None}, {"edition_id": ""},
                       {"edition_id": uuid4().hex}, {"project_id": 1}, {"edition": preview["work"]},
                       {"publish_after": 1}, {"work": "unreviewed"}):
            self.assertRaises(ValueError, self.submit, approved, **fields)
        self.assertFalse(self.r.rows("SELECT * FROM outreach_campaigns"))

    def test_unaccepted_or_unsourced_work_cannot_become_an_edition(self):
        unsourced = self.accept(sourced=False)
        self.assertRaises(ValueError, org_editions.preview, self.s, unsourced)
        pending = self.accept("Waiting for approval", accept=False)
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, pending)
        self.c.decide("accept", **pending)
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, pending)
        self.assertFalse(outreach.state(self.s, self.run)["editions"])

    def test_private_unsafe_and_oversized_material_is_never_silently_truncated(self):
        query = self.accept()
        for body in ("See Work #225 for the internal analysis.", "Contact the writer at person@example.invalid",
                     "Use the shared folder /private/tmp/report", "A" * 4501, "Private request " + uuid4().hex,
                     "This feature is active on mainnet."):
            with self.subTest(body=body[:25]):
                self.r.update("UPDATE org_work SET body=?", body)
                self.assertRaises(ValueError, org_editions.preview, self.s, query)
        self.r.update("UPDATE org_work SET body=?", BODY)
        self.r.update("UPDATE org_work SET sources=?", json.dumps([{"title":"Inbox", "url":"https://example.invalid/me"}]))
        self.assertRaises(ValueError, org_editions.preview, self.s, query)
        story = json.loads(json.dumps(STORY))
        story["frames"][0]["caption"] = "Read the private file at /Users/operator/details"
        self.r.update("UPDATE org_work SET sources='[]',story=?", json.dumps(story))
        self.assertRaises(ValueError, org_editions.preview, self.s, query)
        self.assertEqual(outreach.state(self.s, self.run)["editions"], [])

    def test_changed_caption_breaks_preview_and_approved_scope_even_with_unchanged_version(self):
        query = self.accept()
        before = org_editions.preview(self.s, query)
        story = json.loads(json.dumps(STORY))
        story["frames"][1]["caption"] = "One solution may pass two tests."
        self.r.update("UPDATE org_work SET story=?", json.dumps(story))
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, self.request(before))
        approved = self.approve(query, publish_after=self.r.now)
        self.assertEqual(approved["work"]["story"]["frames"][1]["caption"], story["frames"][1]["caption"])
        key = self.submit(approved)
        self.r.update("UPDATE org_work SET story=?", json.dumps(STORY))
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, query)
        self.assertRaises(ValueError, self.submit, approved)
        self.settle()
        self.assertEqual(self.calls, [])
        state = outreach.state(self.s, self.run, key)
        self.assertEqual(state["campaigns"][0]["status"], "blocked")
        self.assertFalse(state["upcoming"] or state["editions"])
        self.assertNotIn(BODY, str(state))

    def test_work_successor_is_not_the_accepted_version(self):
        query = self.accept()
        approved = self.approve(query)
        key = self.submit(approved)
        self.r.ask("marketing")
        self.r.update("UPDATE org_control SET enabled=1")
        self.assertTrue(self.r.tick(after=6, deliverable=dict(kind="storyboard", title="New draft",
                            body="An unreviewed replacement.", fixture=json.dumps(STORY), revision_of=1)))
        self.c.call("stop")
        self.assertEqual(self.c.item()["issue"], "revision")
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, query)
        self.assertRaises(ValueError, self.submit, approved)
        self.settle()
        self.assertEqual(self.calls, [])
        self.assertEqual(outreach.state(self.s, set_id=key)["campaigns"][0]["status"], "blocked")

    def test_hold_hides_approved_copy_calendar_and_style_until_resolved(self):
        query = self.accept()
        preview = org_editions.preview(self.s, query)
        decision = self.request(preview, publish_after=self.r.now)
        hold = self.hold(self.run)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, decision)
        attention.act(self.r.path, hold, "resolve")
        approved = org_editions.decide(self.s, decision)
        key = self.submit(approved)
        self.settle()
        outreach.update(self.s, {"action":"approve", "id":key, "channel":"x", "revision":1})

        def samples():
            return next(p["approved"] for p in channel_profiles.state(self.s)["profiles"] if p["channel"] == "x")

        self.assertEqual(samples(), 1)
        attention.act(self.r.path, hold, "reopen")
        self.assertEqual(samples(), 0)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, decision)
        self.assertRaises(ValueError, self.submit, approved)
        state = outreach.state(self.s, self.run)
        self.assertFalse(state["editions"] or state["upcoming"])
        self.assertNotIn(BODY, str(state))
        attention.act(self.r.path, hold, "resolve")
        self.assertEqual(samples(), 1)
        self.assertEqual(self.submit(approved), key)
        self.assertEqual(org_editions.decide(self.s, decision), approved)
        org_editions.decide(self.s, self.request(approved, "withdraw"))
        self.assertEqual(samples(), 0)

    def test_related_hold_suppresses_only_the_dependent_edition(self):
        query = self.accept()
        independent = self.approve(self.accept("Second draft", body="A second story."))
        other = self.c.source()
        linked = self.c.create("engineering", title="Private neighboring project", **other)
        self.r.update("INSERT INTO org_brief_links VALUES('work',1,?)", linked)
        approved = self.approve(query, publish_after=self.r.now)
        key = self.submit(approved)
        self.submit(independent)
        self.hold(other["source_id"])
        self.assertRaises(ValueError, self.submit, approved)
        self.settle()
        state = outreach.state(self.s, self.run)
        self.assertEqual([e["id"] for e in state["editions"]], [independent["edition_id"]])
        self.assertFalse(state["upcoming"])
        self.assertEqual(next(card for card in state["campaigns"] if card["id"] == key)["status"], "blocked")
        self.assertEqual(len(self.calls), 2)
        self.assertNotIn(BODY, str([self.calls, state]))
        self.assertNotIn("Private neighboring project", str([self.calls, state]))
        self.assertNotIn(other["source_id"], str(self.calls))

    def test_withdraw_during_assignment_preparation_sends_nothing(self):
        approved = self.approve(self.accept())
        self.submit(approved)
        prepare = outreach._assignment

        def cancel(*args):
            result = prepare(*args)
            org_editions.decide(self.s, self.request(approved, "withdraw"))
            return result

        with patch.object(outreach, "_assignment", side_effect=cancel):
            self.assertTrue(outreach.process_one(self.s))
        self.assertEqual(tuple(self.r.one("SELECT status,calls,pieces FROM outreach_campaigns")), ("cancelled", 0, "[]"))
        self.assertFalse(self.r.rows("SELECT * FROM outreach_pending_usage"))
        self.assertFalse(self.calls)

    def test_withdraw_mid_request_drops_late_content_and_preserves_single_receipt(self):
        approved = self.approve(self.accept())
        key = self.submit(approved)
        observed = []

        def cancel(*args, **kwargs):
            org_editions.decide(self.s, self.request(approved, "withdraw"))
            observed.append(tuple(self.r.one("SELECT token,cancelled_token FROM outreach_campaigns")))
            return self.infer(*args, **kwargs)

        self.s._request.side_effect = cancel
        self.settle()
        self.assertEqual(len(self.calls), 1)
        token, pending = observed[0]
        self.assertIsNone(token)
        self.assertTrue(pending)
        self.assertFalse(self.r.rows("SELECT * FROM outreach_pending_usage"))
        with self.s._connection(write=True) as db:
            outreach._settle_usage(db, key, pending, (10, 7), False)
        receipt = self.r.one("SELECT status,calls,input_tokens,output_tokens,pieces,cancelled_token FROM outreach_campaigns")
        self.assertEqual(tuple(receipt), ("cancelled", 1, 10, 7, "[]", None))

    def test_hold_during_check_suppresses_late_verdict_and_allows_explicit_retry_only(self):
        approved = self.approve(self.accept())
        key = self.submit(approved)
        self.assertTrue(outreach.process_one(self.s))
        held = []

        def hold(*args, **kwargs):
            held.append(self.hold(self.run))
            return self.infer(*args, **kwargs)

        self.s._request.side_effect = hold
        self.settle()
        self.assertEqual(len(self.calls), 2)
        row = self.r.one("SELECT status,calls,input_tokens,output_tokens,pieces FROM outreach_campaigns")
        self.assertEqual(tuple(row)[:4], ("failed", 2, 20, 14))
        self.assertEqual(json.loads(row["pieces"])[0]["status"], "checking")
        self.assertRaises(ValueError, outreach.update, self.s, {"action":"retry", "id":key})
        self.assertRaises(ValueError, outreach.update, self.s,
                          {"action":"approve", "id":key, "channel":"x", "revision":1})
        attention.act(self.r.path, held[0], "resolve")
        self.assertEqual(self.submit(approved), key)
        self.assertFalse(outreach.process_one(self.s))
        self.s._request.side_effect = self.infer
        outreach.update(self.s, {"action":"retry", "id":key})
        self.settle()
        self.assertEqual([name for name, _ in self.calls], ["outreach_draft", "outreach_check", "outreach_check"])
        self.assertEqual(outreach.state(self.s, self.run)["campaigns"][0]["status"], "review")

    def test_owner_only_http_decision_and_public_draft_with_no_worker_wakeup(self):
        from tests import test_org_standalone as routes
        from urllib.parse import urlencode

        # Exercise the real HTTP handlers with byte buffers and synthetic credentials.
        fake = routes.StandaloneOrganization()
        fake.port = 8765
        fake.app = Mock(swarm=self.s, owner_token="test-owner", manager_token="test-manager",
                        organization_only=False)
        fake.app.owner_sessions.expiry.return_value = None
        path = routes.ORG + "/edition"
        target = path + "?" + urlencode(self.accept())
        owner = {"bearer": fake.app.owner_token}
        status, preview, _ = fake.request(target, **owner)
        self.assertEqual(status, 200)
        command = self.request(preview)
        for bearer in ("", fake.app.manager_token):
            self.assertEqual(fake.request(target, bearer=bearer)[0], 403)
            self.assertEqual(fake.request(path, command, bearer=bearer)[0], 403)
        fake.app.organization_only = True
        self.assertEqual(fake.request(target, **owner)[0], 404)
        self.assertEqual(fake.request(path, command, **owner)[0], 404)
        fake.app.organization_only = False
        self.assertEqual(fake.request(target + "&revision=1", **owner)[0], 400)
        self.assertFalse(self.r.rows("SELECT * FROM outreach_editions"))
        status, decision, _ = fake.request(path, command, **owner)
        self.assertEqual(status, 200)
        self.assertEqual(fake.request(path, command, **owner)[1], decision)
        self.assertEqual(fake.request(path, self.request(preview), **owner)[0], 409)
        fake.app.org_wake.set.assert_not_called()
        order = {"run_id": self.run, "channels": ["x"], "edition_id": decision["edition_id"]}
        status, result, _ = fake.request("/api/outreach", order)
        self.assertEqual(status, 201)
        self.assertEqual(fake.request("/api/outreach", order)[1], result)
        self.assertFalse(self.calls)
        self.settle()
        state = fake.request("/api/outreach?run=" + self.run)[1]
        self.assertEqual(state["campaigns"][0]["edition"], state["editions"][0])
        self.assertEqual(state["editions"][0]["work"], preview["work"])
        self.assertEqual(fake.request(path, self.request(decision, "withdraw"), **owner)[0], 200)
        self.assertEqual(fake.request("/api/outreach", order)[0], 400)
        self.assertEqual(fake.request(path, command, **owner)[0], 409)
        self.assertNotIn(BODY, str(fake.request("/api/outreach?run=" + self.run)))
        self.assertEqual(len(self.calls), 2)

    def test_only_corrected_version_reaches_multi_channel_writers_after_restart(self):
        pending = self.accept(accept=False)
        correction = "Private editor correction for the next draft."
        self.c.decide("return", body=correction, **pending)
        self.c.turn("coordinator", lead="marketing", status="active")
        revised = "Compare one header against each network's target."
        self.c.turn("marketing", deliverable=dict(kind="design", title="Two checks", body=revised, revision_of=1))
        self.c.turn("coordinator", status="done")
        self.c.call("stop")
        self.c.decide("accept")
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, pending)
        item = self.approve({"project_id": 1, "revision": self.c.item()["revision"]})
        self.assertEqual(item["work"]["version"], 2)
        self.assertIsNone(item["work"]["story"])
        self.r.restart()
        self.configure()
        key = self.submit(item, channels=["reddit", "instagram", "x"])
        self.assertEqual(self.submit(item, channels=["instagram", "x", "reddit"]), key)
        self.settle()
        writers = [ctx for name, ctx in self.calls if name == "outreach_draft"]
        self.assertEqual([ctx["edition"] for ctx in writers], [item["work"]] * 3)
        self.assertEqual(len(self.calls), 6)
        for hidden in (BODY, correction, STORY["frames"][0]["caption"]):
            self.assertNotIn(hidden, str(self.calls))
        state = outreach.state(self.s, self.run)
        card, = state["campaigns"]
        self.assertEqual(card["edition"]["work"]["body"], revised)
        self.assertEqual(card["status"], "review")
        for piece in card["pieces"]:
            outreach.update(self.s, dict(id=key, action="approve", channel=piece["channel"], revision=1))
        outreach.update(self.s, dict(id=key, action="edit", channel="x", revision=1,
                                    **{**drafts.draft("x"), "body":"How do the two target checks differ?"}))
        self.settle()
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.calls[-1][0], "outreach_check")
        self.assertNotIn("edition", self.calls[-1][1])
        card = outreach.state(self.s, self.run)["campaigns"][0]
        self.assertEqual({p["channel"]:p["status"] for p in card["pieces"]},
                         {"x":"review", "reddit":"approved", "instagram":"approved"})
        self.assertEqual(card["edition"]["work"]["version"], 2)
        self.assertEqual(card["edition_id"], item["edition_id"])

    def test_source_restamp_invalidates_only_owner_edition_even_if_ordinary_copy_is_identical(self):
        query = self.accept()
        item = self.approve(query, publish_after=self.r.now)
        edition = self.submit(item)
        standard = outreach.submit(self.s, {"run_id": self.run, "channels":["x"]})["id"]
        self.r.update("UPDATE runs SET updated_at=updated_at+1 WHERE id=?", self.run)
        self.assertRaises(org_store.Conflict, org_editions.preview, self.s, query)
        self.assertRaises(ValueError, self.submit, item)
        self.settle()
        self.assertEqual(len(self.calls), 2)
        self.assertNotIn(BODY, str(self.calls))
        state = outreach.state(self.s, self.run)
        self.assertFalse(state["editions"] or state["upcoming"])
        self.assertEqual({row["id"]: row["status"] for row in state["campaigns"]},
                         {standard:"review", edition:"blocked"})

    def test_rewrite_uses_the_same_edition_without_giving_the_reviewer_its_rationale(self):
        item = self.approve(self.accept())
        self.submit(item)

        def revise(*args, **kwargs):
            response, usage = self.infer(*args, **kwargs)
            if len(self.calls) == 2:
                response = {"decision":"revise", "reason":"Use an open question in the first sentence.", "supported_ids":[]}
            if len(self.calls) == 3:
                response["body"] = "Which target does the parent header have to meet?"
            return response, usage

        self.s._request.side_effect = revise
        self.settle()
        self.assertEqual([name for name, _ in self.calls], ["outreach_draft","outreach_check"] * 2)
        for name, ctx in self.calls:
            if name == "outreach_draft":
                self.assertEqual(ctx["edition"], item["work"])
            else:
                self.assertNotIn(BODY, str(ctx))
                self.assertNotIn("edition", ctx)
        self.assertEqual(outreach.state(self.s, self.run)["campaigns"][0]["status"], "review")

    def test_library_attachment_in_preview_never_becomes_extra_evidence(self):
        project = self.c.create("marketing", **self.source)
        self.c.turn("coordinator", lead="marketing", status="active")
        self.c.turn("marketing", read="library", reference="auxpow-validation")
        self.r.now += 120
        context = self.c.turn("marketing", deliverable=dict(kind="brief", title="One header", body=BODY))
        self.assertTrue(context["last_read"]["sources"])
        self.c.turn("coordinator", status="done")
        self.c.call("stop")
        self.c.decide("accept")
        query = {"project_id": project, "revision": self.c.item()["revision"]}
        edition = self.approve(query)
        link = self.s.catalog["auxpow-validation"]["url"]
        self.assertIn(link, [s["url"] for s in edition["work"]["sources"]])
        self.submit(edition)
        self.settle()
        writer = self.calls[0][1]
        self.assertIn(link, str(writer["edition"]))
        self.assertNotIn(link, str(writer["material"]))
        self.assertNotIn(link, str(self.calls[1][1]))
        self.assertEqual([e["id"] for e in writer["material"]["evidence"]], ["E1"])
        self.r.update("UPDATE org_work SET sources=?", json.dumps([{"url": link, "title": "Private note"}]))
        self.assertRaises(ValueError, org_editions.preview, self.s, query)
        self.assertFalse(outreach.state(self.s, self.run)["editions"])

    def test_held_source_cannot_prevent_exact_revocation_or_restore_a_queued_set(self):
        query = self.accept()
        edition = self.approve(query, publish_after=self.r.now)
        self.submit(edition)
        hold = self.hold(self.run)
        command = self.request(edition, "withdraw")
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, {**command, "version":"f"*64})
        revoked = org_editions.decide(self.s, command)
        self.assertTrue(revoked["unavailable"])
        self.assertFalse(revoked["edition_id"] or revoked["work"] or revoked["author"])
        self.assertEqual(org_editions.decide(self.s, command), revoked)
        attention.act(self.r.path, hold, "resolve")
        self.settle()
        state = outreach.state(self.s, self.run)
        self.assertFalse(self.calls or state["upcoming"] or state["editions"])
        self.assertNotIn(BODY, str([revoked, state]))
        new = self.approve(query)
        another_hold = self.hold(self.run)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, command)
        self.assertRaises(org_store.Conflict, org_editions.decide, self.s, self.request(edition, "withdraw"))
        attention.act(self.r.path, another_hold, "resolve")
        self.assertEqual(new, org_editions.preview(self.s, query))

    def test_withdraw_closes_outstanding_review_in_studio_counts(self):
        from studio import organization
        edition = self.approve(self.accept())
        self.submit(edition)
        self.settle()
        def count():
            signals = organization.read(self.s, "studio", now=self.r.now)["signals"]
            return signals["outreach"]["review"]
        self.assertEqual(count(), 1)
        org_editions.decide(self.s, self.request(edition, "withdraw"))
        self.assertEqual(count(), 0)
        self.assertEqual(self.r.one("SELECT calls FROM outreach_campaigns")[0], 2)

    def test_final_permission_check_after_local_provider_setup(self):
        from contextlib import nullcontext
        from studio import codex_runner

        edition = self.approve(self.accept())
        self.submit(edition)
        self.s._request = self.dispatch.__get__(self.s, type(self.s))
        moved = []
        def setup(_):
            org_editions.decide(self.s, self.request(edition, "withdraw"))
            moved.append(True)
            return True
        with patch.object(codex_runner, "request", self.transport), \
                patch.object(codex_runner, "_reservation", return_value=nullcontext()), \
                patch.object(codex_runner, "_check_cooldown"), patch.object(codex_runner, "enabled", return_value=True), \
                patch.object(codex_runner, "_summary", return_value=("test", {}, True, [], "", 0)), \
                patch.object(codex_runner, "_guard_ready", side_effect=setup), \
                patch.object(codex_runner, "_run", side_effect=AssertionError("Do not send")):
            self.assertTrue(outreach.process_one(self.s))
        self.assertEqual(moved, [True])
        self.assertFalse(self.r.rows("SELECT * FROM outreach_pending_usage"))
        receipt = self.r.one("SELECT calls,status,cancelled_token FROM outreach_campaigns")
        self.assertEqual(tuple(receipt), (0, "cancelled", None))

    def test_hold_during_api_setup_suppresses_checker_before_transport(self):
        from contextlib import nullcontext
        from studio import keypool

        edition = self.approve(self.accept())
        self.s.model_provider = "api"
        self.submit(edition)
        self.assertTrue(outreach.process_one(self.s))
        self.s._request = self.dispatch.__get__(self.s, type(self.s))
        def lease(_):
            self.hold(self.run)
            return nullcontext(Mock(key="synthetic"))
        with patch.object(keypool, "lease", side_effect=lease) as fake, \
                patch("urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = AssertionError("Do not send")
            self.assertTrue(outreach.process_one(self.s))
            fake.assert_called_once()
            opener.return_value.open.assert_not_called()
        receipt = self.r.one("SELECT status,calls,input_tokens,output_tokens FROM outreach_campaigns")
        self.assertEqual(tuple(receipt), ("failed", 1, 10, 7))
        self.assertFalse(self.r.rows("SELECT * FROM outreach_pending_usage"))
