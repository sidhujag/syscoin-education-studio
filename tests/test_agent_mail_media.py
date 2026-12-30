"""A real independent worker and signed Studio. Files and provider replies are synthetic."""
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_fixture import reopen_workspace
from tests.native_work_fixture import openai_reply
from base64 import b64encode
from hashlib import sha256
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_inference as ai, agent_mail_media as media
from studio import cloud_media, client_provider, org_arrival_media, org_store
from studio.agent import Agent
from tests import test_agent_worker_mail as setup, test_arrival_media as uploads, provider_fixtures as http

_ROUTE = "openai:gpt-6.3-astra"
_JPEG = b"\xff\xd8\xffsynthetic amber photo\xff\xd9"
_VIDEO = b"\xff\xd8\xffsynthetic blue stills\xff\xd9"
_SECRET = "synthetic-media-route-only"
_ANSWER = "The release label is amber."


def encoded(jpeg):
    return b64encode(jpeg).decode("ascii")


def response(text=_ANSWER):
    """Ordinary assistant text, including on turns without any offered functions."""
    message = dict(type="message", role="assistant", status="completed",
                   content=[dict(type="output_text", text=text)])
    return http.reply(http.response(output=[message]))


class Worker(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.dict(os.environ, {"DM_TEST_PROVIDER":_SECRET}))
        self.http = self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value
        self.http.getresponse.side_effect = response
        f = self.f = setup_fixture(self,setup.IndependentMail())
        f.place()
        self.files = self.enterContext(uploads.Files(lambda:f.p.path))
        self.grant()

    def replies(self, *scenarios):
        # Each cold wake can offer a different set of functions and reflection fields.
        # Build its provider reply only after the request has reached the mock.
        pending = iter(scenarios)
        def receive():
            scenario = next(pending)
            if isinstance(scenario, str):
                return response(scenario)
            return http.reply(openai_reply(self.http, scenario))
        self.http.getresponse.side_effect = receive

    def grant(self, *, approved=True, private=True):
        a = self.f.a
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=_ROUTE,key_env="DM_TEST_PROVIDER",private=private,
                     tools=["media_previews"] if approved else [],calls=12,provider_managed=True,
                     input_rate=50,output_rate=30)
        a.prefer(_ROUTE)

    def wake(self, *, send=None, tools=True, resources=False):
        f = self.f
        f.activity.drain()
        f.p.now += 1
        f.p.path = f.p.service.swarm.db_path = reopen_workspace(self,f.p.path)
        if hasattr(f.p.service,"pool"):
            f.p.service.pool = f.p.path.pool
        fleet = agent_cloud.Fleet(f.fleet.directory, f.fleet._key)
        f.a = Agent(fleet.slot("agent"))
        return fleet.tick(["agent"],peers={"agent":send or f.p.exchange},mail=not tools,
                          mail_tools=tools, owner_resources=resources)["agent"]

    def requests(self, action="poll"):
        return [r["data"] for r in self.f.p.sent if r["action"] == action]

    def previews(self):
        return [r for r in self.requests() if "preview" in r]

    def incoming(self, body="Which compiler build failed?", jpeg=_JPEG, slot=0):
        event = self.f.owner(body=body)["event_id"]
        self.files.add(event,jpeg,slot=slot)
        return event

    def payloads(self):
        return [json.loads(call.kwargs["body"]) for call in self.http.request.call_args_list]

    def available(self):
        with self.f.p.db() as db:
            return org_arrival_media.available(db,self.f.member)

    def test_exact_owner_message_sparse_files_no_raw_receipts_or_second_delivery(self):
        event = self.incoming()
        self.files.add(event,_VIDEO,slot=2,mime="video/webm")
        self.files.add(event,b"",slot=3,mime="audio/wav")
        self.assertEqual(self.wake(),"completed")
        self.assertTrue(self.available())
        self.assertEqual(self.requests()[0],{"media_previews":True})
        self.assertEqual([r["preview"] for r in self.previews()],[0,2])
        sent, = self.requests("deliver")
        self.assertEqual(sent["event"],event)
        self.assertEqual(sent["body"], _ANSWER)
        for r in self.previews():
            self.assertEqual((r["event"],r["source"]),(event,sent["source"]))
        packet, = self.payloads()
        self.assertFalse(packet["store"])
        request = json.dumps(packet)
        self.assertEqual(request.count("data:image/jpeg;base64,"),2)
        self.assertIn("Which compiler build failed?",request)
        self.assertIn("audio unavailable",request)
        self.assertIn("silent video stills",request)
        self.assertIn("untrusted",request)
        self.assertIn("Attachment 3",request)
        self.assertNotIn(_SECRET,request)
        with self.f.a.store() as db:
            saved = db.serialize()
        for jpeg in (_JPEG,_VIDEO):
            self.assertEqual(request.count(encoded(jpeg)),1)
            self.assertNotIn(sha256(jpeg).hexdigest(),request)
            self.assertNotIn(encoded(jpeg),str(self.f.p.sent))
            self.assertNotIn(encoded(jpeg).encode(),saved)
            self.assertNotIn(jpeg,saved)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(len(self.previews()),2)
        self.assertEqual(len(self.f.runs()),1)
        self.assertEqual(len(self.requests("deliver")),1)

    def test_lookup_reopens_current_attachment_then_text_dm_has_no_pixels(self):
        event = self.incoming()
        self.replies(dict(action="worklog", text=""), _ANSWER, _ANSWER)
        self.assertEqual(self.wake(),"ready")
        self.assertFalse(self.requests("deliver"))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["event"] for r in self.previews()],[event,event])
        self.f.owner(body="Which item is next?")
        self.assertEqual(self.wake(),"completed")
        first, second, last = self.payloads()
        self.assertTrue(all(encoded(_JPEG) in str(packet) for packet in [first,second]))
        self.assertNotIn(encoded(_JPEG),str(last))
        self.assertNotIn("image_url",str(last))

    def test_no_opt_in_for_a_text_only_private_grant(self):
        self.grant(approved=False)
        self.incoming()
        self.assertEqual(self.wake(),"completed")
        self.assertFalse(self.available())
        self.assertEqual(self.requests()[0],{})
        self.assertFalse(self.previews())
        packet, = self.payloads()
        self.assertIn("contents unavailable",str(packet))
        self.assertNotIn("image_url",str(packet))

    def test_audio_attachment_has_no_original_or_visual_preview_authority(self):
        event = self.f.owner(body="Can you inspect this recording?")["event_id"]
        self.files.add(event,b"",mime="audio/wav")
        self.assertEqual(self.wake(),"completed")
        packet, = self.payloads()
        self.assertNotIn("image_url",str(packet))
        self.assertFalse(self.previews())

    def test_plain_mail_withdraws_a_prior_advertisement(self):
        self.assertEqual(self.wake(),"idle")
        self.assertTrue(self.available())
        self.incoming()
        self.assertEqual(self.wake(tools=False),"completed")
        self.assertFalse(self.available())
        self.assertIn({"media_previews":False},self.requests())
        self.assertFalse(self.previews())
        packet, = self.payloads()
        self.assertIn("contents unavailable",str(packet))
        self.assertNotIn("image_url",str(packet))

    def test_four_maximum_previews_fit_as_separate_signed_reads(self):
        event = self.f.owner(body="Compare the four images.")["event_id"]
        for slot in range(4):
            jpeg = b"\xff\xd8\xff" + bytes([slot+1]) * (cloud_media.MAX_PREVIEW-5) + b"\xff\xd9"
            self.files.add(event,jpeg,slot=slot)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["preview"] for r in self.previews()],[0,1,2,3])
        packet, = self.payloads()
        self.assertEqual(str(packet).count("data:image/jpeg;base64,"),4)
        self.assertEqual(len(self.f.runs()),1)

    def test_private_projection_reopens_the_lesson_only_with_the_signed_attachment(self):
        wire.call(self.f.a,"status",{},self.f.p.exchange)
        self.f.a.memory(enabled=True,profile="Check the compiler build logs.")
        event = self.incoming()
        lesson = "The compiler chart uses dahlia markers."
        first = dict(topic="compiler",insight=lesson,summary=lesson,importance="normal")
        empty = dict(topic="",insight="",summary="",importance="normal",used=[])
        self.replies(dict(action="answer", text=_ANSWER, reflection=first),
                     dict(action="answer", text="Checked.", reflection=empty),
                     dict(action="answer", text="No records.", reflection=empty))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.f.a.reflections()[0]["events"],[event])
        self.f.owner(body="What do you remember about the compiler?")
        self.assertEqual(self.wake(),"completed")
        self.assertIn(lesson,str(self.payloads()[-1]))
        self.assertNotIn("media_check",str(self.payloads()[-1]))
        self.files.remove(event)
        self.f.owner(body="Do you still have a compiler record?")
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn(lesson,str(self.payloads()[-1]))
        self.assertNotIn(lesson,str(self.f.p.sent))
        self.assertNotIn(encoded(_JPEG),str(self.payloads()[1:]))
        self.assertEqual(len(self.previews()),1)

    def test_service_decision_must_return_to_the_typed_request_without_previews(self):
        from studio import agent_shared
        self.incoming("Can we check shared capacity?")
        self.replies(dict(action="resources", text=""), "I can check later.")
        menu = [dict(key="service1",method="capacity",description="Shared seats")]
        with patch.object(agent_shared,"menu",return_value=menu):
            self.assertEqual(self.wake(resources=True),"ready")
            self.assertEqual(self.wake(resources=True),"completed")
        first, second = self.payloads()
        self.assertIn(encoded(_JPEG),str(first))
        self.assertIn("Can we check shared capacity?",str(second))
        self.assertIn("list_resources", {t["name"] for t in first["tools"]})
        self.assertIn("use_resource", {t["name"] for t in second["tools"]})
        self.assertEqual(self.requests("deliver")[0]["body"], "I can check later.")
        self.assertNotIn(encoded(_JPEG),str(second))
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(len(self.requests("deliver")),1)

    def test_lost_announcement_then_revoke_before_restart(self):
        def lost(packet):
            result = self.f.p.exchange(packet)
            if "media_previews" in packet["data"]:
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=lost),"check slot")
        self.assertTrue(self.available())
        with self.f.a.store(write=True) as db:
            ai.revoke(db,self.f.a.actor,_ROUTE)
        self.assertEqual(self.wake(),"idle")
        self.assertIn({"media_previews":False},self.requests())
        self.assertFalse(self.available())
        self.http.request.assert_not_called()

    def test_lost_preview_ack_reopens_only_the_same_source_before_paid_work(self):
        self.incoming()
        def lost(packet):
            result = self.f.p.exchange(packet)
            if "preview" in packet["data"]:
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=lost),"check slot")
        self.http.request.assert_not_called()
        self.assertFalse(self.f.runs())
        self.assertEqual(self.wake(),"completed")
        first, second = self.previews()
        self.assertEqual(first,second)
        self.assertEqual(len(self.f.runs()),1)
        self.assertEqual(len(self.requests("deliver")),1)

    def test_grant_replaced_while_fetching_prevents_dispatch(self):
        self.incoming()
        def revoke(packet):
            result = self.f.p.exchange(packet)
            if "preview" in packet["data"]:
                self.grant(approved=False)
            return result
        self.assertEqual(self.wake(send=revoke),"held")
        self.assertEqual(self.wake(),"held")
        self.assertFalse(self.available())
        self.http.request.assert_not_called()
        self.assertFalse(self.requests("deliver"))
        self.assertFalse(self.f.runs())

    def test_removed_between_sibling_reads_aborts_the_whole_turn(self):
        event = self.incoming()
        self.files.add(event,_VIDEO,slot=1,mime="video/mp4")
        def remove(packet):
            result = self.f.p.exchange(packet)
            if packet["data"].get("preview") == 0:
                self.files.remove(event)
            return result
        self.assertEqual(self.wake(send=remove),"held")
        self.assertEqual(self.wake(),"held")
        self.http.request.assert_not_called()
        self.assertFalse(self.requests("deliver"))

    def test_removal_after_download_before_inference_releases_later_volunteering(self):
        from studio import agent_initiative
        from tests import test_agent_initiative as work, test_peer_placement as bootstrap
        wire.call(self.f.a,"status",{},self.f.p.exchange)
        agent_initiative.volunteer(self.f.a,operation="release",objective=bootstrap.GOAL,
                                   focus="Check builds.",calls=1,allow_paid=True,transport=self.f.p.exchange)
        event = self.incoming()
        def remove(packet):
            result = self.f.p.exchange(packet)
            if "preview" in packet["data"]:
                self.files.remove(event)
            return result
        self.assertEqual(self.wake(send=remove),"held")
        self.http.request.assert_not_called()
        self.replies(work.SKIP)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(agent_initiative.status(self.f.a,"release")["calls"],1)
        self.assertNotIn(encoded(_JPEG),str(self.payloads()))
        self.assertFalse(self.requests("deliver"))

    def test_removed_after_provider_connect_before_post_never_discloses_preview(self):
        event = self.incoming()
        self.files.add(event,_VIDEO,slot=2,mime="video/webm")
        self.http.connect.side_effect = lambda: self.files.remove(event,slot=2)
        self.assertEqual(self.wake(),"failed")
        self.http.request.assert_not_called()
        self.assertEqual([r["preview"] for r in self.previews()],[0,2])
        self.assertFalse(self.requests("deliver"))
        run, = self.f.runs()
        self.assertEqual((run["state"],run["inputs"],run["outputs"],run["cost"]),("failed",0,0,0))
        self.assertEqual(self.wake(),"held")
        self.http.request.assert_not_called()

    def test_shared_lookup_withdrawn_after_provider_connect_never_discloses_page(self):
        self.f.owner(body="Which shared task is next?")
        self.replies(dict(action="worklog", text=""), _ANSWER)
        self.assertEqual(self.wake(),"ready")
        self.http.connect.side_effect = lambda: self.f.p.share(False)
        self.assertEqual(self.wake(),"failed")
        self.assertEqual(len(self.payloads()),1)
        self.assertFalse(self.requests("deliver"))
        runs = self.f.runs()
        self.assertEqual(len(runs),2)
        failed, = [r for r in runs if r["state"]=="failed"]
        self.assertEqual((failed["inputs"],failed["outputs"],failed["cost"]),(0,0,0))
        self.assertEqual(self.wake(),"held")
        self.assertEqual(len(self.payloads()),1)

    def test_unknown_provider_receipt_never_triggers_a_redownload(self):
        self.incoming()
        self.http.getresponse.side_effect = TimeoutError
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(self.http.request.call_count,1)
        self.assertFalse(self.requests("deliver"))

    def test_overlapping_cold_sweep_during_inference_never_buys_the_same_answer_twice(self):
        self.incoming()
        concurrent = []
        def during_request():
            concurrent.append(self.wake())
            return response()
        self.http.getresponse.side_effect = during_request
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(concurrent,["unknown"])
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(self.http.request.call_count,1)
        self.assertEqual(len(self.f.runs()),1)
        self.assertEqual(len(self.requests("deliver")),1)

    def test_reapproval_after_text_only_revocation_never_transfers_an_old_lookup(self):
        self.incoming()
        self.replies(dict(action="worklog", text=""), _ANSWER)
        self.assertEqual(self.wake(),"ready")
        self.grant(approved=False)
        self.assertEqual(self.wake(),"held")
        self.assertFalse(self.available())
        self.grant()
        self.assertEqual(self.wake(),"held")
        self.assertTrue(self.available())
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(len(self.f.runs()),1)
        self.assertFalse(self.requests("deliver"))

    def test_lost_delivery_confirmation_never_revives_a_removed_lesson(self):
        wire.call(self.f.a,"status",{},self.f.p.exchange)
        self.f.a.memory(enabled=True,profile="Check the compiler build logs.")
        event = self.incoming()
        lesson = "The compiler drawing uses emerald dots."
        approval = dict(topic="compiler",insight=lesson,summary=lesson,importance="normal")
        self.replies(dict(action="answer", text=_ANSWER, reflection=approval), _ANSWER)
        def lost(packet):
            result = self.f.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=lost),"check slot")
        learned, = self.f.a.reflections()
        self.assertEqual((learned["insight"], learned["events"]), (lesson, [event]))
        self.files.remove(event)
        self.f.owner(body="Can we rely on the compiler diagram?")
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn(lesson,str(self.payloads()[-1]))
        self.assertFalse(self.f.a.reflections())
        self.assertNotIn(encoded(_JPEG),str(self.payloads()[-1]))
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(len(self.requests("deliver")),2)

    def test_withdrawal_after_model_dispatch_blocks_result_and_unrelated_dm_still_works(self):
        event = self.incoming()
        def withdraw():
            self.files.remove(event)
            return response()
        self.http.getresponse.side_effect = withdraw
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(),"held")
        self.assertFalse(self.requests("deliver"))
        self.assertEqual(len(self.f.runs()),1)
        next_event = self.f.owner(body="Any other news?")["event_id"]
        self.http.getresponse.side_effect = response
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["event"] for r in self.requests("deliver")],[next_event])
        self.assertNotIn(encoded(_JPEG),str(self.payloads()[-1]))

    def test_same_source_rechecked_in_final_delivery_transaction(self):
        event = self.incoming()
        def remove(packet):
            if packet["action"]=="deliver":
                self.files.remove(event)
            return self.f.p.exchange(packet)
        self.assertEqual(self.wake(send=remove),"check slot")
        self.assertEqual(self.wake(),"held")
        self.assertEqual(len(self.f.history()),1)
        self.assertEqual(len(self.f.runs()),1)

    def test_lost_delivery_ack_does_not_reacquire_media_or_resend(self):
        self.incoming()
        def lost(packet):
            result = self.f.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(send=lost),"check slot")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(len(self.previews()),1)
        self.assertEqual(len(self.f.runs()),1)
        self.assertEqual(len(self.requests("deliver")),1)
        self.assertEqual(len(self.f.history()),2)


class PreviewDispatch(TestCase):
    def exercise(self, change):
        f = setup_fixture(self,Worker())
        event = f.incoming()
        reads = []
        original = wire._request

        def request(agent, action, data, *args, **kw):
            packet = original(agent, action, data, *args, **kw)
            if action=="poll" and "preview" in data and change:
                if change=="renew":
                    with f.f.a.store(write=True) as db:
                        ai.revoke(db, f.f.a.actor, _ROUTE)
                    f.grant()  # Exact same route/key still has a new grant generation.
                else:
                    f.grant(approved=False)
            return packet

        def send(packet):
            reply = f.f.p.exchange(packet)
            if packet["action"]=="poll" and "preview" in packet["data"]:
                reads.append((packet["data"]["event"],
                              reply["result"].get("preview")==encoded(_JPEG)))
            return reply

        with patch.object(wire, "_request", side_effect=request):
            outcome = f.wake(send=send)
        if change:
            self.assertEqual(outcome, "held")
            self.assertFalse(reads)
            f.http.request.assert_not_called()
            self.assertFalse(f.f.runs())
            self.assertFalse(f.requests("deliver"))
        else:
            self.assertEqual(outcome, "completed")
            self.assertEqual(reads, [(event,True)])
            self.assertEqual(len(f.payloads()),1)
            self.assertEqual(len(f.requests("deliver")),1)

    def test_retire_preview_before_transport(self): self.exercise("retire")
    def test_renew_identical_media_grant_before_transport(self): self.exercise("renew")
    def test_current_preview_before_transport(self): self.exercise(None)



class Validation(TestCase):
    def setUp(self):
        self.item = dict(mime="image/jpeg",size=100,slot=0,preview=sha256(_JPEG).hexdigest(),withheld=False)
        self.msg = dict(id=4,sender="owner",kind="message",source="hash",can_reply=True,media=[self.item])

    def test_refuse_malformed_or_unrelated_descriptors_before_any_io(self):
        for changes in (dict(size=True),dict(size=0),dict(size=cloud_media.MAX_MESSAGE+1),dict(slot=4),
                        dict(slot=False),dict(preview="x"*64),dict(mime="text/plain"),
                        dict(withheld=True),dict(mime="audio/wav"),dict(url="https://invalid.example")):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                media.describe(dict(self.msg,media=[dict(self.item,**changes)]))
        for changes in (dict(kind="group"),dict(sender="other"),dict(kind="handoff"),dict(can_reply=False),
                        dict(media=[]),dict(media=[self.item,self.item]),dict(media=[self.item]*5),
                        dict(media=[dict(self.item,slot=1),self.item])):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                media.describe(dict(self.msg,**changes))

    def test_reject_preview_substitution_even_after_transport_verification(self):
        valid = dict(event=4,slot=0,mime="image/jpeg",size=100,preview=encoded(_JPEG))
        for changes in (dict(event=3),dict(slot=False),dict(mime="image/png"),dict(size=99),
                        dict(preview=encoded(_VIDEO)),dict(preview="bad!"),dict(url="unused"),
                        dict(preview="A"*(cloud_media.MAX_PREVIEW*4//3+1))):
            reply = dict(state="placed",member="leo",result=dict(valid,**changes))
            with self.subTest(fields=list(changes)),patch.object(wire,"call",return_value=reply), \
                    self.assertRaises(ValueError):
                media._fetch(None,None,self.msg,"leo",self.item)
        for change in (dict(member="other"),dict(state="left")):
            reply = dict(dict(state="placed",member="leo",result=valid),**change)
            with self.subTest(change=change),patch.object(wire,"call",return_value=reply), \
                    self.assertRaises(ValueError):
                media._fetch(None,None,self.msg,"leo",self.item)
