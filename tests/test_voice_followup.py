"""Real signed workers on a temporary Studio, no model or media transport."""
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, cloud_voice as voice
from studio import org_knowledge, org_review_links, org_sessions, org_spoken, org_store as store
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

    def assert_private(self,receipt):
        self.assertEqual(receipt["saved"],0)
        self.assertNotIn("message_id",receipt)
        self.assertFalse(self.inbox())
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_speech_cannot_queue_even_with_exact_request_replay_or_changed_words(self):
        for i,(lines,words) in enumerate((([],QUESTION),([calls.line(QUESTION)],QUESTION),
                    ([calls.line(QUESTION)],QUESTION.lower().rstrip(".")),
                    ([calls.line("Do not publish that.")],"Publish that."),
                    ([dict(calls.line("Publish that."), role="assistant",id="reply")],"Publish that."))):
            with self.subTest(i=i):
                receipt=self.process(*lines,request=words,key=f"request-{i}")
                self.assertIn("own worker",result(receipt)["error"])
                self.assert_private(receipt)
                self.assert_private(self.process(*lines,request=words,key=f"request-{i}"))
        self.assertFalse(self.call.messages()["items"])

    def test_legacy_notebook_and_work_tools_never_create_shared_state(self):
        for name,arguments in (("remember_next",{"thought":"Private draft","feeling":"warm"}),
                               ("studio_work",{"request":"Please check private draft."})):
            payload=dict(tools=[dict(name=name,call_id=name,arguments=json.dumps(arguments))])
            receipt=voice.process(self.call.service,calls.PRIVATE,payload)
            self.assertIn("own worker",result(receipt)["error"])
            self.assert_private(receipt)

    def test_late_split_and_out_of_order_fragments_never_become_central_work(self):
        parts=[calls.line("Please check"),calls.line("the build logs.",800)]
        self.assert_private(self.process(request="Please check the build logs."))
        self.team.now+=2
        self.assert_private(self.process(parts[1]))
        self.assert_private(self.process(parts[0],request="Please check the build logs.",key="late"))
        self.team.now+=47
        self.assert_private(self.process(*parts,request="Please check the build logs.",key="aged"))

    def test_cancellation_sharing_changes_and_old_speech_never_reopen_a_request(self):
        self.assert_private(self.process(request=QUESTION))
        self.team.share(False)
        self.assert_private(self.process(calls.line(QUESTION),request=QUESTION))
        self.team.share(True)
        self.assert_private(self.process(calls.line("No, wait.",2100),request=QUESTION,key="cancelled"))
        self.assert_private(self.process(calls.line(QUESTION),request=QUESTION,key="repeated"))
        self.call.send("Still online?")
        self.assertEqual([m["body"] for m in self.inbox()],["Still online?"])

    def test_typed_owner_request_cold_worker_and_lost_answer_ack(self):
        self.assert_private(self.process(calls.line(QUESTION),request=QUESTION))
        event=self.call.send(QUESTION)
        message,=self.inbox()
        self.assertEqual((message["id"],message["body"]),(event,QUESTION))
        update=self.process()
        self.assertIn(QUESTION,"".join(e.get("content","") for e in update["events"]))
        def lose(packet):
            response=self.team.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return response
        with self.assertRaises(TimeoutError):
            mail.run_one(Agent(self.team.agent.path),lose,route="local:extractive")
        self.assertEqual(mail.run_one(Agent(self.team.agent.path),self.team.exchange)["state"],"idle")
        original,answer=self.call.messages()["items"]
        self.assertEqual((answer["answers"],answer["body"]),([event],"Build 2 failed."))
        next_page=self.process(through=update["through"])
        self.assertIn("Build 2 failed.",str(next_page["events"]))
        self.assertFalse(self.process(through=next_page["through"])["events"])
        with self.team.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())

    def test_wrong_audience_or_unknown_ticket_cannot_originate_private_work(self):
        request=dict(tools=[task(QUESTION)],lines=[calls.line(QUESTION)])
        for ticket,meeting in ((calls.PRIVATE,True),(calls.PRIVATE+"_other",False)):
            with self.subTest(ticket=ticket,meeting=meeting), self.assertRaises(store.Conflict):
                voice.process(self.call.service,ticket,request,meeting=meeting)
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())
        self.assertFalse(self.inbox())

    def test_ended_ticket_cannot_enqueue_from_old_snapshot(self):
        self.process(calls.line(QUESTION))
        voice.end(self.call.service, calls.PRIVATE, failed=False)
        with self.assertRaises(store.Conflict):
            self.process(calls.line(QUESTION),request=QUESTION)
        self.assertFalse(self.inbox())
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_voice_tools").fetchone())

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

    def test_typed_private_worklog_lookup_stays_in_its_dm_even_while_call_active(self):
        self.call.send(QUESTION)
        self.deliver_lookup(lookup="worklog")
        self.assertEqual(self.call.messages()["items"][-1]["body"], "Two seats remain.")
        self.assertNotIn("Two seats remain.",str(self.process()["events"]))

    def test_ordinary_typed_resource_reply_is_still_isolated(self):
        self.call.send(QUESTION)
        self.deliver_lookup()
        self.assertNotIn("Two seats remain.",str(self.process()["events"]))


class ResourceFollowup(TestCase):
    def setUp(self):
        self.r = r = resource.Resources()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        self.enterContext(patch.object(voice, "time", SimpleNamespace(time=lambda:resource.team.NOW)))
        self.assertTrue(agent_arrival.voice(r.f.agent, r.f.send, enabled=True, worker=True)["enabled"])
        self.service = SimpleNamespace(config=SimpleNamespace(model="synthetic",deployment="test-build"),
            swarm=SimpleNamespace(db_path=r.f.path,model_provider=None,org_index=None),
            vault=SimpleNamespace(metadata=lambda:dict(configured=False,revision=0)))
        voice.reserve(self.service, calls.ACTOR, calls.PRIVATE)
        voice.preflight(self.service,calls.PRIVATE,admitted=True)
        voice.mark_live(self.service, calls.PRIVATE, "synthetic")

    def test_cold_signed_typed_capacity_request_preserves_private_receipt(self):
        r,s=self.r,self.service
        self.assertEqual(r.h.sweep(),"idle")
        request="Please check how many more workers the server can host."
        r.result="There is room for two more workers."
        inputs=dict(lines=[calls.line(request)],tools=[task(request)])
        refused=voice.process(s,calls.PRIVATE,inputs)
        self.assertNotIn("message_id",refused)
        self.assertEqual(refused["saved"],0)
        self.assertEqual(r.wake(),"idle")
        r.ask(request)
        self.assertEqual(r.wake(),"ready")
        self.assertEqual(r.wake(),"waiting")
        self.assertNotIn("message_id",voice.process(s,calls.PRIVATE,inputs))
        self.assertEqual(r.wake(),"waiting")
        self.assertEqual(r.h.sweep(),"completed")
        self.assertEqual(r.wake(),"completed")
        self.assertEqual(r.calls[-1]["receipt"]["response"]["remaining"],2)
        self.assertEqual(r.answers(),[r.result])
        self.assertEqual(r.wake(),"idle")
        self.assertEqual(len(r.calls),3)
        with r.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
        self.assertNotIn(r.result,str(voice.process(s,calls.PRIVATE,{})["events"]))

    def test_typed_operator_launch_and_coordinator_reviews_placements(self):
        r,s=self.r,self.service
        r.result="Two people applied. I will review their roles."
        r.form(["Release quality"], [1])
        report,=r.answers()
        updates=voice.process(s,calls.PRIVATE,{})
        self.assertNotIn(report,str(updates["events"]))
        self.assertNotIn("join1_",str(updates))
        self.assertFalse(r.f.posts)
        with r.f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_spoken").fetchone())
