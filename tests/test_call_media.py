"""The approved caller and current meeting own their own displays."""
import json
import os
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_live_sdk, call_media, cloud_voice as voice, org_portraits, org_store as store
from studio.cloud_meet_stage import Stage
from tests import test_live_video as private, test_independent_voice as signed


DECK = {"title":"Sorting examples", "steps":[
    {"title":"Collect", "text":"Write three unique labels.", "visual":"steps", "items":["oak","bee","fin"]},
    {"title":"Sort", "text":"Place the labels alphabetically.", "visual":"flow","items":["bee","fin","oak"]}]}


def request(content=DECK, identity="view_1"):
    return dict(name="present_steps", call_id=identity, arguments=json.dumps({
        "deck":content if isinstance(content,str) else json.dumps(content)}))


def output(data):
    return json.loads(next(e["item"]["output"] for e in data["events"] if "item" in e))


class Visuals(TestCase):
    def setUp(self):
        self.f = private.LiveVideo()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.service = self.f.service
        self.ticket = self.f.offer["ticket"]

    def start(self):
        return voice.route(self.service, dict(self.f.offer,demos=True))

    def step(self, *tools):
        return voice.route(self.service,dict(action="update",ticket=self.ticket,payload=json.dumps(dict(tools=tools))))

    def options(self, current=None, **edits):
        data=dict(action="visuals",member="coordinator")
        if current:
            data.update({k:current[k] for k in ("camera","present","binding","revision")}, **edits)
        return voice.route(self.service,data)

    def test_real_sdk_and_replayed_response_no_second_effect(self):
        reply = self.start()
        self.assertNotIn("motion",reply)
        profile=self.f.requests[0][2]["session"]
        self.assertEqual(sum(t.get("name")=="present_steps" for t in profile["delegation"]["responses"]["tools"]),1)
        one=self.step(request())
        self.assertEqual(one["presentation"],DECK)
        self.assertEqual(self.step(request()),one)
        self.assertEqual(len(self.f.requests),1)
        with store.database(self.service.swarm.db_path) as db:
            rows = db.execute("select request,digest,result from org_voice_tools").fetchall()
            self.assertEqual(len(rows),1)
            self.assertNotIn("Sorting",str(list(rows[0])))
        with self.assertRaises(store.Conflict):
            self.step(request({}))
        stop=self.step(request({},"stop_it"))
        self.assertIsNone(stop["presentation"])
        self.assertNotIn("presentation",self.step(request()))
        voice.end(self.service,self.ticket)
        with self.assertRaises(store.Conflict):
            self.step(request())

    def test_reject_invalid_ambiguous_and_oversized_preserve_session(self):
        self.start()
        for invalid in ({"url":"example"}, None, "{", "[]", '{"title":"","title":"duplicate","steps":[]}',
                        dict(DECK,steps=DECK["steps"]*6), dict(DECK,title=" "*4),
                        dict(DECK,steps=[dict(DECK["steps"][0],visual="iframe")]),
                        dict(DECK,steps=[dict(DECK["steps"][0],items=["x"*37])])):
            denied=self.step(request(invalid))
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
        self.assertFalse(self.f.requests)

    def test_motion_opt_in_is_bound_to_approved_identity(self):
        with patch.dict(os.environ,STUDIO_MOTION_PORTRAITS="p01,p04,invalid"):
            self.assertIsNone(call_media.motion("invalid"))
            self.assertIsNone(call_media.motion("p02"))
            self.assertEqual(self.start()["motion"],dict(portrait="p01",
                listening="/motion/p01-listening.webm",speaking="/motion/p01-speaking.webm"))

    def test_camera_and_deck_keep_independent_receipts_on_late_retries(self):
        self.enterContext(patch.dict(os.environ,STUDIO_ARTICULATED_PORTRAITS="p01"))
        self.assertEqual(self.start()["motion"]["articulation"],"/motion/p01-articulation.webm")
        on, show = request({"camera":True},"camera_on"), request(DECK,"show")
        off, stop = request({"camera":False},"camera_off"), request({},"stop")
        first = self.step(on,show)
        self.assertEqual((first["agent_camera_id"],first["agent_camera"]),("camera_on",True))
        self.assertEqual((first["presentation_id"],first["presentation"]),("show",DECK))
        self.assertEqual(self.step(on,show),first)
        with self.assertRaises(store.Conflict):
            self.step(request({},"camera_on"))

        hidden = self.step(off)
        self.assertFalse(hidden["agent_camera"])
        self.assertNotIn("presentation",hidden)
        late = self.step(on,show)
        self.assertNotIn("agent_camera",late)
        self.assertEqual((late["presentation_id"],late["presentation"]),("show",DECK))
        self.assertIsNone(self.step(stop)["presentation"])
        late = self.step(show,off)
        self.assertNotIn("presentation",late)
        self.assertEqual((late["agent_camera_id"],late["agent_camera"]),("camera_off",False))
        with store.database(self.service.swarm.db_path) as db:
            orders = {k:json.loads(v)["visual_order"] for k,v in db.execute(
                "SELECT request,result FROM org_voice_tools")}
        self.assertEqual(orders,{"camera_on":1,"show":1,"camera_off":2,"stop":2})
        self.assertEqual(len(self.f.requests),1)

    def test_camera_unavailable_does_not_block_presenting_or_departure(self):
        self.assertNotIn("motion",self.start())
        result = self.step(request({"camera":True},"camera_on"),request())
        self.assertIn("error",output(result))
        self.assertNotIn("agent_camera",result)
        self.assertEqual(result["presentation"],DECK)
        leave = dict(name="leave_call",call_id="depart",arguments="{}")
        final = self.step(request({"camera":False},"camera_off"),request({},"stop"),leave)
        self.assertTrue(final["leaving"])
        for key in ("agent_camera","agent_camera_id","presentation","presentation_id"):
            self.assertNotIn(key,final)
        self.assertEqual(len(self.f.requests),1)

    def test_clip_by_approved_name_only_recheck_before_return(self):
        with patch.dict(os.environ, STUDIO_PRESENTATION_CLIPS="studio-tour,demo"):
            self.start()
            self.assertIn("studio-tour",self.f.requests[0][2]["session"]["instructions"])
            for name in ("", "other", "https://example.invalid/movie", "demo.webm"):
                self.assertIn("error",output(self.step(request({"clip":name}))))
            item=request({"clip":"demo"})
            self.assertEqual(self.step(item)["presentation"],{"clip":"demo"})
        with patch.dict(os.environ, STUDIO_PRESENTATION_CLIPS=""):
            self.assertNotIn("presentation",self.step(item))
        self.assertEqual(len(self.f.requests),1)

    def test_two_tools_one_batch_and_departure(self):
        self.start()
        self.assertIsNone(self.step(request(),request({},"stop"))["presentation"])
        leave=dict(name="leave_call",call_id="depart",arguments="{}")
        result=self.step(request(DECK,"second"),leave)
        self.assertTrue(result["leaving"])
        self.assertNotIn("presentation",result)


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
        self.enterContext(patch.dict(os.environ,STUDIO_MOTION_PORTRAITS="p01",STUDIO_PRESENTATION_CLIPS="demo"))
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
        for change in ({"STUDIO_ARTICULATED_PORTRAITS":"p01"},{"STUDIO_PRESENTATION_CLIPS":"demo,tour"}):
            with self.subTest(change=change):
                self.enterContext(patch.dict(os.environ,change))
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

    def test_independent_profile_includes_only_reviewed_functions(self):
        profile=call_media.offer(self.f.private())
        grant=SimpleNamespace(api_key="some-unused-test-text",model="offline",instructions="")
        packet=dict(type="private",session=profile,sdp=private.AUDIO+private.VIDEO+private.DATA)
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
