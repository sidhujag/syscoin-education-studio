"""No network. Stable media selection and provider receipt identity."""
from contextlib import redirect_stdout, contextmanager
from io import StringIO
import json
import os
import unittest
from unittest.mock import patch

from studio import agent_personas as personas, client_live
from types import SimpleNamespace
from contextlib import nullcontext


def pair(name, face, voice, **tags):
    return dict(id=name, systemPrompt="private", tools=["secret"],
                avatar=dict(id=face, displayName=tags.get("display",face), activeVersion="cara-4.1-express"),
                voice=dict(id=voice, provider=tags.get("provider","ELEVENLABS"), providerVoiceId=tags.get("voice_ref",voice)))


class Personas(unittest.TestCase):
    @contextmanager
    def slot(self):
        from studio import agent_anam_account,agent_cloud
        fake=SimpleNamespace(store=lambda:nullcontext(None))
        fleet=SimpleNamespace(slot=lambda _:None)
        with patch.object(agent_cloud,"deployment",return_value=nullcontext(fleet)), \
                patch("studio.agent.Agent",return_value=fake), \
                patch.object(agent_anam_account,"current",return_value=SimpleNamespace(key="synthetic-slot-key")), \
                patch.object(agent_anam_account,"inventory",return_value=[]):
            yield

    def test_persistent_and_no_copy_of_provider_prompt(self):
        inventory=[pair("p1","f1","v1"),pair("p2","f2","v2"),pair("p3","f3","v3")]
        slots=personas.assign(["c","a"],inventory)
        current=personas.assign(["b","a","c"],reversed(inventory),saved=slots)
        self.assertEqual(personas.assign(["a","c"],reversed(inventory)), slots)
        self.assertEqual({k:current[k] for k in slots}, slots)
        for key in ("avatar_id","voice_id"):
            self.assertEqual(3,len({row[key] for row in current.values()}))
        self.assertNotIn("private",str(current))
        self.assertNotIn("secret",str(current))
        self.assertNotEqual(client_live.media_id(current["b"]),client_live.media_id(current["c"]))

    def test_alternate_outfit_and_same_voice_are_not_distinct_people(self):
        base=pair("p1","f1","v1")
        for other in (pair("p2","f2","v2",display="F1"),pair("p2","f2","v2",voice_ref="v1")):
            with self.assertRaisesRegex(ValueError,"Not enough"):
                personas.assign(["a","b"],[other,base])
        saved=personas.assign(["a"],[base])
        with self.assertRaisesRegex(ValueError,"missing"):
            personas.assign(["b"],[pair("p2","f2","v2")],saved=saved)
        self.assertEqual(saved,personas.assign(["a"],[base]))

    def test_approved_pairs_have_a_unique_matching(self):
        inventory=[pair("1","f1","v1"),pair("2","f1","v2"),pair("3","f2","v1")]
        selected=personas.assign(["a","b"],inventory)
        self.assertEqual({(item["avatar_id"],item["voice_id"]) for item in selected.values()},
                         {("f1","v2"),("f2","v1")})
        with self.assertRaisesRegex(ValueError,"Not enough"):
            personas.assign(["a","b"],inventory,allowed=["1","2"])

    def test_voice_preference_applies_only_to_new_approved_pairs(self):
        sonic = pair("1","f1","sonic",provider="other")
        sonic["voice"]["providerModelId"] = "sonic-3.6"
        turbo = pair("2","f2","turbo")
        turbo["voice"]["providerModelId"] = "eleven_v4_turbo"
        rows = [sonic, turbo]
        def voice(**kwargs):
            return personas.assign(["a"],rows,**kwargs)["a"]["voice_id"]
        self.assertEqual(voice(), "turbo")
        rows.reverse()
        self.assertEqual(voice(), "turbo")
        self.assertEqual(voice(allowed=["1"]), "sonic")
        self.assertEqual(voice(preferred_model="sonic-3.6"), "sonic")
        self.assertEqual(voice(saved=personas.assign(["a"],[sonic])), "sonic")
        self.assertEqual(voice(preferred_model="unavailable"), "sonic")

    def test_model_name_is_scoped_to_its_provider(self):
        rows=[pair("a","f1","v1",provider="other"),pair("b","f2","v2",provider="ElevenLabs")]
        for row in rows:
            row["voice"]["providerModelId"]="eleven_v4_turbo"
        self.assertEqual(personas.assign(["x"],rows)["x"]["voice_id"],"v2")
        self.assertEqual(personas.assign(["x"],rows,allowed=["a"])["x"]["voice_id"],"v1")

    def test_preference_survives_an_alternative_using_the_same_voice(self):
        rows=[pair("1","f0","v1"),pair("2","f1","v0"),pair("3","f2","v0"),
              pair("4","f2","fast",voice_ref="v1")]
        rows[-1]["voice"]["providerModelId"]="eleven_v4_turbo"
        for inventory in (rows,reversed(rows)):
            slots=personas.assign(["x","y"],inventory)
            self.assertEqual({p["voice_id"] for p in slots.values()},{"v0","fast"})

    def test_preference_preserves_distinct_voices_and_falls_back_when_needed(self):
        rows = [pair("1","f1","a"), pair("2","f1","b"),
                pair("3","f2","a"), pair("4","f2","c")]
        for row in rows:
            if row["id"] != "2":
                row["voice"]["providerModelId"] = "eleven_v4_turbo"
        def chosen(inventory):
            return {p["voice_id"] for p in personas.assign(["a","b"], inventory).values()}
        self.assertEqual(chosen(rows), {"a","c"})
        self.assertEqual(chosen(rows[:3]), {"a","b"})
        for row in rows[2:]:
            row["voice"]["providerModelId"] = "eleven_flash_v2_5"
        rows[2]["voice"].update(id="a-flash", providerVoiceId="a")
        self.assertEqual(chosen(rows), {"a","c"})
        # Two models can expose the same underlying voice on the same face.
        rows[1]["voice"]["providerVoiceId"] = "a"
        self.assertEqual(personas.assign(["a"],rows[:2])["a"]["voice_id"], "a")
        with self.assertRaisesRegex(ValueError, "Not enough"):
            chosen(rows[:3])

    def test_catalog_is_read_only_and_paged_and_selection_happens_locally(self):
        def read(route,*,key,page):
            self.assertEqual(key,"synthetic-slot-key")
            self.assertEqual(route,"personas")
            return dict(data=[pair(str(page),"face"+str(page),"voice"+str(page))],
                        meta=dict(currentPage=page,lastPage=2,next="https://invalid.invalid"))
        output=StringIO()
        with self.slot(), patch.object(personas,"_read",side_effect=read) as request, patch.dict(os.environ,STUDIO_ANAM=""), \
             patch("sys.argv",["agent_personas","--cloud","synthetic","local-participant","--allow","2"]),redirect_stdout(output):
            personas.main()
        self.assertEqual(request.call_count,2)
        selected=client_live.profiles(output.getvalue())
        self.assertEqual(selected["local-participant"]["voice_id"],"voice2")
        self.assertNotIn("local-participant",str(request.call_args_list))

    def test_voice_model_is_a_local_preference_across_pages(self):
        def read(route, *, key, page):
            row = pair(str(page),f"f{page}",f"v{page}")
            row["voice"]["providerModelId"] = ("sonic-3.6", "eleven_v4_turbo")[page-1]
            return dict(data=[row],meta=dict(currentPage=page,lastPage=2))
        for options, expected in (([], "v2"), (["--prefer-voice-model", "sonic-3.6"], "v1")):
            output = StringIO()
            args = ["agent_personas","--cloud","synthetic","me","--all-saved",*options]
            with self.slot(), patch.object(personas,"_read",side_effect=read) as query, \
                    patch("sys.argv",args), redirect_stdout(output):
                personas.main()
            self.assertEqual(client_live.profiles(output.getvalue())["me"]["voice_id"], expected)
            self.assertEqual(query.call_count,2)

    def test_voice_lookup_needs_no_roster_or_session_and_exposes_only_model_metadata(self):
        voice = dict(id="call-voice", provider="example", providerModelId=None, providerVoiceId="private")
        output = StringIO()
        with self.slot(),patch.object(personas,"_read",return_value=voice) as read, \
             patch("sys.argv",["agent_personas","--cloud","synthetic","--check-voice",voice["id"]]), redirect_stdout(output):
            personas.main()
        read.assert_called_once_with("voices/call-voice",key="synthetic-slot-key")
        self.assertEqual(json.loads(output.getvalue()),dict(provider="example",providerModelId=None))

    def test_no_silent_duplicates_or_injected_provider_settings(self):
        media=dict(avatar_id="first",voice_id="second")
        for raw in ('{"agent":{},"agent":{}}',json.dumps(dict(a=media,b=media)),
                    json.dumps(dict(a=dict(media,system_prompt="unwanted"))),
                    json.dumps(dict(a=dict(media,voice_id="")))):
            with self.assertRaises(ValueError):
                client_live.profiles(raw)

    def test_ended_session_must_match(self):
        base=dict(id="current",sessionLengthMs=74123,endTime="2026-01-01T12:00:00Z")
        def approved():
            return True
        with patch.object(personas,"_read",return_value=base) as read:
            self.assertIsNone(personas.duration("../",key="synthetic-slot-key",before_send=approved))
            read.assert_not_called()
            self.assertEqual(personas.duration("current",key="synthetic-slot-key",before_send=approved),74)
            read.assert_called_once_with("sessions/current",key="synthetic-slot-key",before_send=approved)
            for wrong in (dict(endTime=None),dict(sessionLengthMs=None),dict(sessionLengthMs=True),
                          dict(sessionLengthMs=-1),dict(id="other")):
                read.return_value=dict(base,**wrong)
                self.assertIsNone(personas.duration("current",key="synthetic-slot-key",before_send=approved))

    def test_provider_qualified_rendering_identity(self):
        from hashlib import sha256
        old=dict(avatar_id="face",voice_id="voice",appearance_digest="a"*64,appearance_revision="1")
        self.assertEqual(client_live.media_id(old),"anam-"+sha256(json.dumps(old,sort_keys=True).encode()).hexdigest())
        self.assertEqual(client_live.media_id(dict(old,provider="anam")),client_live.media_id(old))
        other=dict(old,provider="local-renderer")
        self.assertEqual(client_live.profiles(json.dumps(dict(a=old,b=other))),dict(a=old,b=other))
        self.assertTrue(client_live.rendered_id(client_live.media_id(other)))
        self.assertNotEqual(client_live.media_id(other),client_live.media_id(dict(other,provider="another")))
        self.assertNotEqual(client_live.media_id(other),client_live.media_id(dict(other,appearance_revision="2")))
        for malformed in ("https://provider", "unavailable", "a"*33, "Upper"):
            with self.assertRaises(ValueError): client_live.profiles(json.dumps(dict(a=dict(other,provider=malformed))))
        with self.assertRaises(ValueError): client_live.profiles(json.dumps(dict(a=old,b=dict(old,provider="anam"))))
        with self.assertRaises(ValueError): client_live.renderer(other)
