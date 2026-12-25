"""The approved caller and current meeting own their own displays."""
import json
import os
import time
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_live_sdk, call_media, cloud_voice as voice, org_portraits, org_store as store
from studio.cloud_meet_stage import Stage
from tests import test_live_video as private, test_independent_voice as signed


DECK = {"title":"Sorting examples", "steps":[
    {"title":"Collect", "text":"Write three unique labels.", "visual":"steps", "items":["oak","bee","fin"]},
    {"title":"Sort", "text":"Place the labels alphabetically.", "visual":"flow","items":["bee","fin","oak"]}]}


def request(content=DECK, identity="view_1"):
    return dict(name="present_steps", call_id=identity, arguments=json.dumps({
        "deck":content if isinstance(content,str) else json.dumps(content)}))


def output(data):
    return data["result"] if "result" in data else json.loads(next(e["item"]["output"] for e in data["events"] if "item" in e))


class Projection(TestCase):
    def test_current_camera_motion_matches_its_binding(self):
        self._motion(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_camera_motion_matches_its_binding_postgres(self):
        self._motion(postgres=True)

    def _motion(self, *, postgres):
        from studio import client_live, org_appearance
        from tests import test_appearance
        f=test_appearance.Appearance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        if postgres:
            f.team._large_chart_backend()
        member=f.place()
        pair={"avatar_id":"face-one","voice_id":"voice-one"}
        chosen=f.client.propose(f.first,rights="self",previous=0,media=pair)
        self.assertEqual(f.approve(chosen)["state"],"accepted")
        approved=dict(pair,appearance_digest=chosen["sha256"],appearance_revision="1")
        f.worker_voice()
        f.declare(inventory=[approved])
        f.worker_ready(chosen,approved)
        self.assertEqual(f.aster.activate(chosen,application=f.application)["state"],"active")
        with store.database(f.team.path) as db:
            with patch.object(org_appearance,"persona",wraps=org_appearance.persona) as persona:
                options=call_media.media_options(db,member)
            self.assertEqual(options["motion"],{"stream":client_live.media_id(approved)})
            self.assertEqual(options["portrait"],"a"+chosen["asset"])
            persona.assert_called_once_with(db,member)
            # Return the exact motion bound to this read, not a second source
            # probe that could describe a different local renderer state.
            with patch.object(org_appearance,"persona",side_effect=[approved,None]) as changing:
                self.assertEqual(call_media.media_options(db,member),options)
            changing.assert_called_once_with(db,member)
            # Another independent read must qualify the now unavailable source.
            with patch.object(org_appearance,"persona",return_value=None):
                current=call_media.media_options(db,member)
            self.assertIsNone(current["motion"])
            self.assertNotEqual(current["binding"],options["binding"])
            self.assertEqual(call_media.media_options(db,member),options)


class Visuals(TestCase):
    def setUp(self):
        # Explicit retained built-in portrait scenario, not a new canonical face.
        from studio import org_appearance
        self.enterContext(patch.object(org_appearance,"enabled",return_value=False))
        self.f = private.LiveVideo()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.service = self.f.service
        self.ticket = self.f.ticket
        self.worker = self.f.call
        self.requests = self.worker.sdk.create
        from studio import org_arrivals, org_arrival_mail
        from functools import partial
        def exchange(packet):
            with store.database(self.worker.f.path,write=True) as db:
                return org_arrivals.exchange(db,self.worker.clock,packet,
                    handler=partial(org_arrival_mail.handle,service=self.service),deployment="test-build")
        exchange.studio_origin=self.worker.f.send.studio_origin
        self.exchange=exchange

    def start(self):
        from tests.test_live_connection import prepared
        offer,auth=prepared(self.service,self.ticket,"coordinator",self.worker.clock)
        return voice.route(self.service,dict(offer,demos=True),**auth)

    def step(self, tool):
        return agent_arrival.call(self.worker.f.agent,"voice",dict(ticket=self.ticket,tool=tool),self.exchange)["result"]

    def options(self, current=None, **edits):
        data=dict(action="visuals",member="coordinator")
        if current:
            data.update({k:current[k] for k in ("camera","present","binding","revision")}, **edits)
        return voice.route(self.service,data)

    def test_default_static_portraits_do_not_start_or_grant_meet_permission(self):
        with patch.dict(os.environ, clear=True):
            for key in org_portraits.CHOICES:
                self.assertEqual(call_media.camera_source("coordinator", key), {"portrait": key})
            self.assertIsNone(call_media.camera_source("coordinator", "p00"))
            self.assertEqual(call_media.clips(), ("team-portraits",))
        options = self.options()
        self.assertFalse(options["camera"] or options["present"])
        reply = self.start()
        self.assertEqual(reply["voice_transport"],"worker_relay")
        self.assertEqual(reply["motion"], {"portrait":"p01"})
        self.assertFalse(reply.get("agent_camera"))
        self.assertNotIn("presentation",reply)
        self.assertIn("audio-only portrait",self.requests.call_args.kwargs["session"]["instructions"])

    def test_clip_opt_out_removes_footage_without_changing_portrait_identity(self):
        with patch.dict(os.environ,{"STUDIO_PRESENTATION_CLIPS":""},clear=True):
            self.assertEqual(call_media.camera_source("coordinator","p01"),{"portrait":"p01"})
            self.assertEqual(call_media.clips(),())

    def test_real_sdk_and_replayed_response_no_second_effect(self):
        self.enterContext(patch.object(call_media,"camera_source",return_value=None))
        reply = self.start()
        self.assertNotIn("motion",reply)
        profile=self.requests.call_args.kwargs["session"]
        self.assertEqual(sum(t.get("name")=="present_steps" for t in profile["delegation"]["responses"]["tools"]),1)
        one=self.step(request())
        self.assertEqual(one["presentation"],DECK)
        self.assertEqual(self.step(request()),one)
        self.assertEqual(self.requests.call_count,1)
        with store.database(self.service.swarm.db_path) as db:
            rows = db.execute("select request,digest,result from org_voice_tools").fetchall()
            self.assertEqual(len(rows),1)
            self.assertNotIn("Sorting",str(list(rows[0])))
        with self.assertRaises(ValueError):
            self.step(request({}))
        stop=self.step(request({},"stop_it"))
        self.assertIsNone(stop["presentation"])
        self.assertNotIn("presentation",self.step(request()))
        voice.end(self.service,self.ticket)
        with self.assertRaises(ValueError):
            self.step(request())

    def test_reject_invalid_ambiguous_and_oversized_preserve_session(self):
        self.start()
        for i,invalid in enumerate(({"url":"example"}, None, "{", "[]", '{"title":"","title":"duplicate","steps":[]}',
                        dict(DECK,steps=DECK["steps"]*6), dict(DECK,title=" "*4),
                        dict(DECK,steps=[dict(DECK["steps"][0],visual="iframe")]),
                        dict(DECK,steps=[dict(DECK["steps"][0],items=["x"*37])]))):
            denied=self.step(request(invalid,f"invalid_{i}"))
            self.assertNotIn("presentation",denied)
            self.assertIn("error",output(denied))
        self.assertEqual(self.step(request())["presentation"],DECK)

    def test_current_portrait_identity_stale_writes_and_lost_reply(self):
        start=self.options()
        self.assertFalse(start["present"] or start["camera"])
        saved=self.options(start,camera=True,present=True)
        with self.assertRaises(store.Conflict):
            self.options(start,camera=True,present=True)
        self.assertEqual(self.options(),saved)
        self.assertEqual(saved["revision"],1)
        with self.assertRaises(ValueError):
            self.options(saved,camera=1)
        partial=self.options(saved,present=False)
        self.assertTrue(partial["camera"])
        self.assertFalse(partial["present"])
        before=partial["portrait"]
        other="p02" if before!="p02" else "p03"
        with store.database(self.service.swarm.db_path,write=True) as db:
            for a,b in ((before,other),(other,before)):
                org_portraits.portal(db,"owner",dict(member_id="coordinator",previous=a,portrait=b))
        self.assertFalse(self.options()["camera"])
        with self.assertRaises(store.Conflict):
            self.options(partial,camera=True)
        self.requests.assert_not_called()

    def test_static_portrait_is_the_original_approved_identity(self):
        self.assertEqual(self.start()["motion"],{"portrait":"p01"})
        self.assertIsNone(call_media.camera_source("coordinator","invalid"))
        with patch.object(call_media,"camera_source",return_value=None):
            self.assertIn("error",output(self.step(request({"camera":True},"no_picture"))))

    def test_removed_gesture_never_controls_static_or_live_camera(self):
        self.start()
        for i,payload in enumerate([{"gesture":"glance"},{"gesture":"glance","camera":False},
                                    {"gesture":"", "camera":True},{"gesture":"glance", "camera":True}]):
            reply = self.step(request(payload,f"bad_{i}"))
            self.assertIn("error",output(reply))
            self.assertNotIn("agent_camera",reply)
        on = request({"camera":True},"turn")
        first = self.step(on)
        self.assertTrue(first["agent_camera"])
        self.assertIn("static audio-only portrait",output(first)["status"])
        self.assertEqual(self.step(on),first)
        self.assertFalse(self.step(request({"camera":False},"stop"))["agent_camera"])
        self.assertNotIn("agent_camera",self.step(on))

    def test_camera_and_deck_keep_independent_receipts_on_late_retries(self):
        self.assertEqual(self.start()["motion"],{"portrait":"p01"})
        on, show = request({"camera":True},"camera_on"), request(DECK,"show")
        off, stop = request({"camera":False},"camera_off"), request({},"stop")
        turned, shown = self.step(on), self.step(show)
        self.assertEqual((turned["agent_camera_id"],turned["agent_camera"]),("camera_on",True))
        self.assertEqual((shown["presentation_id"],shown["presentation"]),("show",DECK))
        self.assertEqual(self.step(on),turned)
        self.assertEqual(self.step(show),shown)
        with self.assertRaises(ValueError):
            self.step(request({},"camera_on"))

        hidden = self.step(off)
        self.assertFalse(hidden["agent_camera"])
        self.assertNotIn("presentation",hidden)
        self.assertNotIn("agent_camera",self.step(on))
        self.assertEqual(self.step(show),shown)
        self.assertIsNone(self.step(stop)["presentation"])
        self.assertNotIn("presentation",self.step(show))
        self.assertEqual(self.step(off),hidden)
        with store.database(self.service.swarm.db_path) as db:
            orders = {k:json.loads(v)["visual_order"] for k,v in db.execute(
                "SELECT request,result FROM org_voice_tools")}
        self.assertEqual(orders,{"camera_on":1,"show":1,"camera_off":2,"stop":2})
        self.assertEqual(self.requests.call_count,1)

    def test_camera_unavailable_does_not_block_presenting_or_departure(self):
        self.enterContext(patch.object(call_media,"camera_source",return_value=None))
        self.assertNotIn("motion",self.start())
        result = self.step(request({"camera":True},"camera_on"))
        self.assertIn("error",output(result))
        self.assertNotIn("agent_camera",result)
        self.assertEqual(self.step(request())["presentation"],DECK)
        leave = dict(name="leave_call",call_id="depart",arguments="{}")
        self.assertFalse(self.step(request({"camera":False},"camera_off"))["agent_camera"])
        self.assertIsNone(self.step(request({},"stop"))["presentation"])
        final = self.step(leave)
        self.assertTrue(output(final)["leaving"])
        for key in ("agent_camera","agent_camera_id","presentation","presentation_id"):
            self.assertNotIn(key,final)
        self.assertEqual(self.requests.call_count,1)

    def test_clip_by_approved_name_only_recheck_before_return(self):
        with patch.dict(os.environ, STUDIO_PRESENTATION_CLIPS="studio-tour,demo"):
            self.start()
            self.assertIn("studio-tour",self.requests.call_args.kwargs["session"]["instructions"])
            for name in ("", "other", "https://example.invalid/movie", "demo.webm"):
                self.assertIn("error",output(self.step(request({"clip":name}))))
            item=request({"clip":"demo"})
            self.assertEqual(self.step(item)["presentation"],{"clip":"demo"})
        with patch.dict(os.environ, STUDIO_PRESENTATION_CLIPS=""):
            self.assertNotIn("presentation",self.step(item))
        self.assertEqual(self.requests.call_count,1)

    def test_distinct_signed_tools_and_departure(self):
        self.start()
        self.assertEqual(self.step(request())["presentation"],DECK)
        self.assertIsNone(self.step(request({},"stop"))["presentation"])
        leave=dict(name="leave_call",call_id="depart",arguments="{}")
        self.assertEqual(self.step(request(DECK,"second"))["presentation"],DECK)
        result=self.step(leave)
        self.assertTrue(output(result)["leaving"])
        with self.assertRaises(ValueError):
            self.step(request(DECK,"after"))
        self.assertNotIn("presentation",result)

    def test_browser_cannot_request_visual_or_depart_but_worker_can(self):
        self.start()
        for tool in (request(DECK),dict(name="leave_call",call_id="depart",arguments="{}")):
            with self.assertRaises(ValueError):
                voice.route(self.service,dict(action="update",ticket=self.ticket,
                    payload=json.dumps(dict(tools=[tool]))))
        self.assertEqual(voice.route(self.service,dict(action="update",ticket=self.ticket,
            payload=json.dumps(dict(tools=[],responses=[]))))["events"],[])
        self.assertEqual(self.step(request())["presentation"],DECK)
        item=self.step(request({"screen":True},"screen"))
        self.assertEqual(item["presentation"],{"screen":True})
        self.assertEqual(item["presentation_id"],"screen")
        self.assertTrue(output(item)["screen"])
        self.assertEqual(self.step(request({"screen":True},"screen")),item)
        self.assertIsNone(self.step(request({},"stop_live"))["presentation"])
        self.assertNotIn("presentation",self.step(request({"screen":True},"screen")))


class Meeting(TestCase):
    def setUp(self):
        self.f=signed.IndependentVoice()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.service=self.f.service

    def change(self, enabled, *, camera=False):
        request=dict(action="visuals",member=signed.ACTOR)
        read=voice.route(self.service,request)
        return voice.route(self.service,dict(request,revision=read["revision"],binding=read["binding"],
                                              camera=camera,present=enabled))

    def test_new_camera_assets_or_clip_menu_require_fresh_approval(self):
        self.enterContext(patch.dict(os.environ,STUDIO_CANONICAL_APPEARANCE="0",
                                     STUDIO_PRESENTATION_CLIPS="demo"))
        visit,_ = self.f.admitted()
        saved = self.change(True,camera=True)

        def ready_stage():
            stage = Stage(visit,None,None)
            with store.database(self.service.swarm.db_path) as db:
                stage.permission(db)
            stage.ack_until = time.monotonic()+30
            return stage

        def show(stage):
            tools = [request({"camera":True},"camera_on"),request({"clip":"demo"},"show")]
            return voice.process(self.service,visit.ticket,dict(tools=tools),meeting=True,stage_ready=stage.permitted)

        stage = ready_stage()
        first = show(stage)
        self.assertTrue(first["agent_camera"])
        self.assertEqual(first["presentation"],{"clip":"demo"})
        for source in (patch.object(call_media,"camera_source",return_value={"stream":"new-renderer"}),
                       patch.dict(os.environ,STUDIO_PRESENTATION_CLIPS="demo,tour")):
            with self.subTest(source=str(source)):
                self.enterContext(source)
                denied = show(stage)
                self.assertNotIn("agent_camera",denied)
                self.assertNotIn("presentation",denied)
                current = voice.route(self.service,dict(action="visuals",member=signed.ACTOR))
                self.assertFalse(current["camera"] or current["present"])
                self.assertNotEqual(saved["binding"],current["binding"])
                with self.assertRaises(store.Conflict):
                    voice.route(self.service,dict(action="visuals",member=signed.ACTOR,camera=True,
                        present=True,revision=current["revision"],binding=saved["binding"]))
                saved = self.change(True,camera=True)
                self.assertEqual(show(stage),denied)
                stage = ready_stage()
                self.assertEqual(show(stage),first)

    def test_old_prerecorded_visual_grant_is_not_reinterpreted(self):
        self.f.admitted()
        with patch.object(call_media,"camera_source",return_value={
                "portrait":"p01","articulation":"/motion/p01-articulation.webm"}):
            previous=self.change(True,camera=True)
        current=voice.route(self.service,dict(action="visuals",member=signed.ACTOR))
        self.assertNotEqual(previous["binding"],current["binding"])
        self.assertFalse(current["camera"] or current["present"])
        with self.assertRaises(store.Conflict):
            voice.route(self.service,dict(action="visuals",member=signed.ACTOR,
                revision=current["revision"],binding=previous["binding"],camera=True,present=True))
        approved=self.change(True,camera=True)
        self.assertTrue(approved["camera"] and approved["present"])

    def test_existing_exact_live_renderer_binding_is_unchanged(self):
        from studio import client_live, org_appearance
        self.f.admitted()
        media=dict(avatar_id="fixture-live",voice_id="fixture-voice")
        with patch.object(call_media,"camera_source",return_value={"stream":client_live.media_id(media)}):
            previous=self.change(True,camera=True)
        with patch.object(org_appearance,"persona",return_value=media):
            current=voice.route(self.service,dict(action="visuals",member=signed.ACTOR))
        self.assertEqual(current,previous)
        self.assertTrue(current["camera"] and current["present"])

    def test_independent_profile_includes_only_reviewed_functions(self):
        profile=call_media.offer(self.f.private())
        grant=SimpleNamespace(api_key="some-unused-test-text",model="offline",instructions="")
        from studio import agent_store
        from tests.test_live_connection import audio_sdp, TURN_RELAY
        packet=dict(type="private",session=profile,sdp=audio_sdp(),turn=TURN_RELAY)
        grant._record={"content":agent_store.digest(packet)}
        tools=agent_live_sdk._profile(grant,packet,False)[1]
        self.assertIn("present_steps",tools)
        self.assertNotIn("remember_next",tools)

    def test_agreement_watcher_readiness_and_revoke(self):
        with self.assertRaises(ValueError):
            self.change(True)
        visit,profile=self.f.admitted()
        self.assertNotIn("present_steps",signed.names(profile))
        call_media.offer(profile)
        self.assertIn("present_steps",agent_live_sdk._tools(profile["delegation"]["responses"]["tools"],True))
        def offer(ready):
            return voice.process(self.service,visit.ticket,dict(tools=[request()]),meeting=True,stage_ready=ready)
        self.assertIn("error",output(offer(True)))
        enabled=self.change(True)
        self.assertIn("error",output(offer(False)))
        self.assertIn("error",output(offer(lambda _:False)))
        result=offer(lambda row:row["binding"]==enabled["binding"])
        self.assertEqual(result["presentation"],DECK)
        self.assertNotIn("Sorting",json.dumps(result["events"]))
        self.change(False)
        self.assertNotIn("presentation",offer(True))


class DisplayBoundaries(TestCase):
    def test_grant_revalidates_owner_after_waiting_for_workspace(self):
        from dataclasses import replace
        from tests.test_cloud_discussions import Discussion, TOKEN
        portal = Discussion()
        self.addCleanup(portal.doCleanups)
        portal.setUp()
        from tests.meet_fixtures import signed_workspace
        from studio import org_appearance
        self.enterContext(patch.object(org_appearance,"enabled",return_value=False))
        team,_=signed_workspace(self)
        team.now=portal.now
        portal.service.swarm.db_path=team.path
        portal.service.config.deployment=team.service.config.deployment
        owner = replace(portal.user, fresh_until=portal.now+60)
        auth = portal.service.identity
        def request(data):
            return portal.client.post("/api/studio?op=voice",headers=portal.headers,json=data)
        query = dict(action="visuals",member="coordinator")
        auth.validate.side_effect = lambda token, **kw: owner if token==TOKEN else None
        initial = request(query).json()
        edit = dict(query,camera=True,present=False,revision=initial["revision"],binding=initial["binding"])
        for changed in (None,replace(owner,role="viewer"),replace(owner,fresh_until=portal.now)):
            # The initial session and confirmation both passed, then changed
            # while this request waited for its turn to write.
            auth.validate.side_effect = [owner,owner,changed]
            self.assertEqual(request(edit).status_code,428)
            auth.validate.side_effect = lambda token, **kw: owner if token==TOKEN else None
            self.assertEqual(request(query).json(),initial)
        self.assertTrue(request(edit).json()["camera"])
        auth.validate.side_effect = [owner,None]
        self.assertEqual(request(dict(edit,camera=False,revision=1)).status_code,428)

    def test_multibyte_walkthrough_and_oversize_refusal_preserve_call(self):
        import asyncio
        fixture = Visuals()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.start()
        deck = dict(title="何を確認しますか",steps=[dict(title="段階",text="例"*230,
            items=["項"*32]*4) for _ in range(10)])
        def encode(value):
            return json.dumps(dict(deck=json.dumps(value,ensure_ascii=False)),ensure_ascii=False)
        relay = agent_live_sdk._Relay(SimpleNamespace(current=lambda:True,context="private"),None,None,{"present_steps"},"live")
        def submit(key, raw):
            event = dict(type="response.output_item.done",
                         item=dict(type="function_call",name="present_steps",call_id=key,arguments=raw))
            result = asyncio.run(relay.delegation(event))
            self.assertIsNone(asyncio.run(relay.delegation(event)))
            item = result["item"]
            self.assertEqual(item["call_id"],key)
            self.assertEqual(relay.pending[key],"present_steps")
            return fixture.step({k:v for k,v in item.items() if k!="type"})
        self.assertGreater(len(encode(deck).encode()),8192)
        self.assertEqual(submit("long",encode(deck))["presentation"],deck)
        rejected = submit("longer",encode({"title":"a"*8400}))
        self.assertNotIn("presentation",rejected)
        self.assertIn("error",output(rejected))
        self.assertEqual(submit("next",encode(DECK))["presentation"],DECK)
