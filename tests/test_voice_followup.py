"""Real signed workers on a temporary Studio, no model or media transport."""
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, cloud_voice as voice
from studio import org_knowledge, org_review_links, org_sessions, org_spoken, org_store as store
from studio import org_voice_followup as followup
from studio.agent import Agent
from tests import test_agent_resource_turn as resource, test_independent_voice as calls
from tests.test_arrival_mail import QUESTION


def task(words, key="request"):
    return dict(calls.tool("studio_work", request=words), call_id=key)


def result(receipt):
    tool, = (e["item"] for e in receipt["events"] if e["type"]=="response.item.create")
    return json.loads(tool["output"])


class Followup(TestCase):
    def setUp(self):
        c = self.call = calls.IndependentVoice()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.team = c.team
        c.private()

    def process(self, *lines, request=None, key="request", **data):
        if request:
            data["tools"] = [task(request, key)]
        return voice.process(self.call.service, calls.PRIVATE, dict(data, lines=list(lines)))

    def inbox(self):
        return mail.poll(Agent(self.team.agent.path), self.team.exchange)["result"]["messages"]

    def stale(self):
        with self.team.db() as db:
            note, = db.execute("SELECT note FROM org_spoken ORDER BY note LIMIT 1").fetchone()
            self.assertTrue(org_knowledge.withdraw(db, note, now=self.team.now))

    def test_original_words_cold_worker_and_lost_answer_ack(self):
        ref = self.process(calls.line(QUESTION), request=QUESTION.lower().rstrip("."))
        message, = self.inbox()
        self.assertEqual((message["id"], message["body"], message["subject"]),
                         (ref["message_id"], QUESTION, "Voice follow-up"))
        self.assertFalse([e for e in ref["events"] if e["type"]=="session.thinking.append"])
        self.assertEqual(self.process(request=QUESTION, key="repeated")["message_id"], message["id"])
        self.assertFalse(result(self.process(request="Use different words."))["queued"])

        def lose(packet):
            response = self.team.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return response
        with self.assertRaises(TimeoutError):
            mail.run_one(Agent(self.team.agent.path), lose, route="local:extractive")
        self.assertEqual(mail.run_one(Agent(self.team.agent.path), self.team.exchange)["state"], "idle")
        original, answer = self.call.messages()["items"]
        self.assertEqual(original["subject"], "Voice follow-up")
        self.assertEqual((answer["answers"], answer["body"]), ([message["id"]], "Build 2 failed."))
        next_page = self.process(through=ref["through"])
        self.assertIn("Build 2 failed.", next_page["events"][0]["content"])
        self.assertFalse(self.process(through=next_page["through"])["events"])
        with self.team.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_late_transcript_and_socket_replay(self):
        self.assertTrue(result(self.process(request=QUESTION))["pending"])
        self.team.now += 4
        self.process(dict(calls.line("Of course."), role="assistant", id="reply"))
        receipt = self.process(calls.line(QUESTION))
        queued = result(self.process(calls.line(QUESTION), request=QUESTION))
        self.assertEqual(queued["message_id"], receipt["message_id"])
        self.assertFalse([k for k in queued if k.startswith("_")])
        self.assertEqual([m["id"] for m in self.inbox()], [receipt["message_id"]])

    def test_split_utterance_reassembles_in_speech_order(self):
        self.team.now += 2
        one, two = calls.line("Please check"), calls.line("the build logs.", 800)
        self.process(two)
        self.process(one, request="Please check the build logs.")
        msg, = self.inbox()
        self.assertEqual(msg["body"], "Please check the build logs.")
        self.stale()
        self.assertEqual(self.inbox(), [])
        self.assertNotIn("build logs", str(self.call.messages()["items"]))

    def test_tool_then_out_of_order_owner_fragments_across_two_batches(self):
        self.team.now += 2
        words = "Please check the build logs."
        self.process(request=words)
        self.team.now += 2
        self.process(calls.line("the build logs.", 800))
        self.assertFalse(self.inbox())
        self.process(calls.line("Please check"))
        self.assertEqual([m["body"] for m in self.inbox()], [words])

    def test_older_cancelled_speech_in_same_late_packet_never_resumes(self):
        self.team.now += 3
        self.process(request=QUESTION)
        self.process(calls.line("Cancel that."), calls.line(QUESTION, 1600))
        self.assertFalse(self.inbox())

    def test_typed_update_between_speech_and_tool_blocks_a_stale_request(self):
        self.process(calls.line(QUESTION))
        self.call.send("Never mind.")
        self.assertFalse(result(self.process(request=QUESTION))["queued"])
        self.assertEqual([m["body"] for m in self.inbox()], ["Never mind."])

    def test_pending_replaced_by_cancellation_and_ordinary_messages_keep_flowing(self):
        self.process(request=QUESTION)
        self.process(calls.line("Wait, cancel that."))
        self.team.now += 2
        self.process(calls.line(QUESTION, 1600))
        self.assertFalse(result(self.process(request=QUESTION))["queued"])
        self.assertEqual(self.inbox(), [])
        self.call.send("Check the other build, please.")
        self.assertEqual([m["body"] for m in self.inbox()], ["Check the other build, please."])

    def test_newer_dm_prevents_pending_commit(self):
        self.process(request=QUESTION)
        self.call.send("Cancel that, thanks.")
        self.process(calls.line(QUESTION))
        self.assertEqual([m["body"] for m in self.inbox()], ["Cancel that, thanks."])

    def test_different_utterance_cannot_be_rewritten_by_model(self):
        self.process(calls.line("Do not publish that."), request="Publish that.")
        self.process(dict(calls.line("Publish that."), role="assistant", id="assistant"))
        self.assertFalse(self.inbox())
        with self.team.db() as db:
            saved = db.execute("SELECT result FROM org_voice_tools").fetchone()[0]
            self.assertNotIn("Publish", saved)
        fresh = self.process(request="Do not publish that.", key="fresh")
        self.assertTrue(result(fresh)["queued"])
        self.assertEqual(self.inbox()[0]["body"], "Do not publish that.")

    def test_matching_older_request_after_newer_speech_is_held(self):
        self.team.now += 3
        self.process(calls.line("Please create a team."), calls.line("No, wait.", 2100),
                     request="Please create a team.")
        self.assertFalse(self.inbox())

    def test_aged_speech_and_expired_request_are_not_authority(self):
        self.process(calls.line(QUESTION))
        self.team.now += 47
        self.process(request=QUESTION)
        self.team.now += 9
        self.process(calls.line(QUESTION, 46200))
        self.assertFalse(self.inbox())
        self.assertFalse(result(self.process(request=QUESTION))["queued"])

    def test_movement_of_shared_grant_cancels_pending(self):
        self.process(request=QUESTION)
        self.team.share(False)
        self.team.share(True)
        self.process(calls.line(QUESTION))
        self.assertFalse(self.inbox())

    def test_disabled_sharing_never_queues_and_idle_voice_remains_usable(self):
        self.team.share(False)
        self.assertFalse(result(self.process(calls.line(QUESTION), request=QUESTION))["queued"])
        self.team.share(True)
        self.assertFalse(result(self.process(request=QUESTION))["queued"])
        self.assertFalse(self.inbox())
        self.call.send("Still online?")
        self.assertEqual(self.inbox()[0]["body"], "Still online?")

    def test_withdrawal_between_poll_and_delivery(self):
        self.process(calls.line(QUESTION), request=QUESTION)
        msg, = self.inbox()
        self.stale()
        self.assertFalse(self.inbox())
        with self.assertRaises(ValueError):
            mail.deliver(self.team.agent, msg["id"], "That build failed.", self.team.exchange)
        self.call.send("Next question.")
        self.assertEqual([m["body"] for m in self.inbox()], ["Next question."])

    def test_no_other_actor_or_public_room_can_originate_private_work(self):
        with self.team.db() as db:
            call = db.execute("SELECT * FROM org_calls").fetchone()
            who = store.member(db, call["actor"])
            for row, person in ((dict(call, room="other"), who), (dict(call, channel="Meet"), who),
                                (call, dict(who, id="other")), (dict(call, ticket="different"), who)):
                self.assertFalse(followup.request(db, row, person, self.team.now, "action", QUESTION)["queued"])
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())

    def test_ended_ticket_cannot_enqueue_from_old_snapshot(self):
        self.process(calls.line(QUESTION))
        with self.team.db() as db:
            call = db.execute("SELECT * FROM org_calls").fetchone()
            who = store.member(db, call["actor"])
        voice.end(self.call.service, calls.PRIVATE, failed=False)
        with self.team.db() as db:
            self.assertFalse(followup.request(db, call, who, self.team.now, "action", QUESTION)["queued"])
        self.assertFalse(self.inbox())

    def deliver_lookup(self, *, lookup="resources", other_question=None, anchors=False):
        message, = self.inbox()
        query = dict(event=message["id"], source=message["source"])
        if anchors:
            ids = ([other_question] if other_question else []) + [message["id"]]
            page = agent_arrival.call(self.team.agent, "poll", dict(query, recall=ids), self.team.exchange)
            self.origins = page["result"]["items"]
            query.update(recall=ids, recall_check=page["result"]["check"])
        view = dict(event=message["id"], source=message["source"], lookup=dict(action=lookup))
        loaded = agent_arrival.call(self.team.agent, "poll", view, self.team.exchange)
        data = dict(query, lookup=view["lookup"], check=loaded["result"]["check"], body="Two seats remain.")
        return agent_arrival.call(self.team.agent, "deliver", data, self.team.exchange)["result"]["event"]

    def test_another_private_lookup_is_never_replayed_to_voice(self):
        self.process(calls.line(QUESTION), request=QUESTION)
        self.deliver_lookup(lookup="worklog")
        self.assertEqual(self.call.messages()["items"][-1]["body"], "Two seats remain.")
        self.assertFalse(self.process()["events"])

    def test_resource_answer_with_prior_explicit_anchor_stays_in_dm(self):
        old = self.call.send("How many staff are on the team?")
        self.inbox()
        mail.deliver(self.team.agent, old, "I will check.", self.team.exchange)
        through = self.process()["through"]
        self.process(calls.line(QUESTION), request=QUESTION, through=through)
        self.deliver_lookup(other_question=old, anchors=True)
        self.assertFalse(self.process()["events"])

    def test_ordinary_recent_dm_keeps_the_voice_resource_return(self):
        old = self.call.send("How many staff are on the team?")
        self.inbox()
        mail.deliver(self.team.agent, old, "I will check.", self.team.exchange)
        through = self.process()["through"]
        self.process(calls.line(QUESTION), request=QUESTION, through=through)
        self.deliver_lookup(anchors=True)
        self.assertTrue(self.origins[0]["earlier"])
        only, = self.process()["events"]
        self.assertIn("Two seats remain.", only["content"])
        self.assertNotIn("How many staff", only["content"])

    def test_recalled_speech_keeps_the_resource_reply_in_dm(self):
        self.process(calls.line("The build target is Tamarack."))
        self.team.now += 3
        self.process(calls.line(QUESTION, 2100), request=QUESTION)
        self.deliver_lookup(anchors=True)
        self.assertIn("Tamarack", str(self.origins[0]["speech"]))
        self.assertFalse(self.process()["events"])

    def test_direct_resource_return_needs_unchanged_shared_authorization(self):
        self.process(calls.line(QUESTION), request=QUESTION)
        self.deliver_lookup()
        self.team.share(False)
        self.team.share(True)
        self.assertFalse(self.process()["events"])

    def test_resource_return_does_not_outlive_source(self):
        self.process(calls.line(QUESTION), request=QUESTION)
        self.deliver_lookup()
        self.stale()
        self.assertFalse(self.process()["events"])
        self.assertNotIn("Two seats", str(self.call.messages()["items"]))

    def test_resource_reply_after_hangup_cannot_enter_the_next_call(self):
        self.process(calls.line(QUESTION), request=QUESTION)
        voice.end(self.call.service, calls.PRIVATE)
        ticket = calls.PRIVATE+"2"
        voice.reserve(self.call.service, calls.ACTOR, ticket)
        voice.mark_live(self.call.service, ticket, "synthetic")
        self.deliver_lookup()
        self.assertFalse(voice.process(self.call.service, ticket, {})["events"])
        with self.team.db() as db:
            self.assertNotIn("Two seats", str(org_spoken.history(db, calls.ACTOR, self.team.now)))
        self.assertEqual(self.call.messages()["items"][-1]["body"], "Two seats remain.")

    def test_ordinary_typed_resource_reply_is_still_isolated(self):
        self.call.send(QUESTION)
        self.deliver_lookup()
        self.assertFalse(self.process()["events"])


class ResourceFollowup(TestCase):
    def setUp(self):
        self.r = r = resource.Resources()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        self.enterContext(patch.object(voice, "time", SimpleNamespace(time=lambda:resource.team.NOW)))
        agent_arrival.voice(r.f.agent, r.f.send, enabled=True)
        self.service = SimpleNamespace(config=SimpleNamespace(model="synthetic", deployment="test-build"),
            swarm=SimpleNamespace(db_path=r.f.path, model_provider=None, org_index=None),
            vault=SimpleNamespace(metadata=lambda:dict(configured=True, revision=1)))
        voice.reserve(self.service, calls.ACTOR, calls.PRIVATE)
        voice.mark_live(self.service, calls.PRIVATE, "synthetic")

    def test_cold_signed_operator_capacity_request_and_live_result(self):
        r, s = self.r, self.service
        self.assertEqual(r.h.sweep(), "idle")
        request = "Please check how many more workers the server can host."
        r.result = "There is room for two more workers."
        inputs = dict(lines=[calls.line(request)], tools=[task(request)])
        saved = voice.process(s, calls.PRIVATE, inputs)
        with r.f.db() as db:
            org_sessions.install(db)
            org_review_links.bind(db, saved["message_id"], {1})
            self.assertTrue(org_review_links.installed(db))
        self.assertEqual(r.wake(), "ready")
        self.assertEqual(r.wake(), "waiting")
        self.assertEqual(voice.process(s, calls.PRIVATE, inputs)["message_id"], saved["message_id"])
        self.assertEqual(r.wake(), "waiting")
        self.assertEqual(r.h.sweep(), "completed")
        self.assertEqual(r.wake(), "completed")
        self.assertEqual(r.calls[-1]["receipt"]["response"]["remaining"], 2)
        self.assertEqual(r.answers(), [r.result])
        self.assertEqual(r.wake(), "idle")
        self.assertEqual(len(r.calls), 3)
        with r.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)
        result = voice.process(s, calls.PRIVATE, dict(through=saved["through"]))
        only, = result["events"]
        self.assertIn(r.result, only["content"])
        self.assertFalse(voice.process(s, calls.PRIVATE, dict(through=result["through"]))["events"])

    def test_voice_originates_operator_launch_and_coordinator_reviews_placements(self):
        # Reuse exactly the ordinary signed operator staffing journey. Only
        # the source of its initial owner request changes from typed to spoken.
        r, s = self.r, self.service
        r.result = "Two people applied. I will review their roles."
        def speak(words):
            start = dict(lines=[calls.line(words)], tools=[task(words)])
            unconfirmed = voice.process(s, calls.PRIVATE, start)
            self.assertEqual(voice.process(s, calls.PRIVATE, start), dict(unconfirmed, saved=0))
            self.through = unconfirmed["through"]
            return unconfirmed["message_id"]
        with patch.object(r, "ask", side_effect=speak):
            r.form(["Release quality"], [1])
        result = voice.process(s, calls.PRIVATE, dict(through=self.through))
        # Voice reuses the confirmed per-person receipt sent to the owner's DM.
        report, = r.answers()
        only, = result["events"]
        self.assertIn(report, only["content"])
        self.assertNotIn(r.result, only["content"])
        self.assertFalse(voice.process(s, calls.PRIVATE, dict(through=result["through"]))["events"])
        self.assertNotIn("join1_", str(result))
        self.assertFalse(r.f.posts)
