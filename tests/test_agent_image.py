"""No live providers: paid binary result, payer limits and recovery boundaries."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock
from base64 import b64encode
from io import BytesIO

from studio.agent import Agent
from studio import agent_image, agent_inference as ai, agent_local, agent_outcomes
from tests.test_appearance import png

ROUTE="openai:synthetic-visual"
KEY="synthetic-test-model-secret"
PROFILE=dict(route=ROUTE,model="gpt-image-2.6-flare",size="1152x1152",
             quality="medium",reserve_micros=50000,input_rate=5000,output_rate=30000)


class ImageTool(TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.agent=Agent.create(self.home/"agent.db","Person",actor="person")
        self.enterContext(patch.dict(os.environ,{"FAKE_IMAGE_KEY":KEY,"AGENT_IMAGE_GENERATION":json.dumps([PROFILE])}))
        self.grant()

    def grant(self,tools=("image_generation",),calls=4):
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=ROUTE,payer="personal",key_env="FAKE_IMAGE_KEY",private=True,
                     budget_micros=100000,calls=calls,input_rate=1000,output_rate=1000,tools=tools)

    def options(self):
        return self.agent.images.discover()

    def generate(self,operation, *, capability=None,prompt="Illustrate a fictional owl."):
        return self.agent.images.generate(prompt,operation=operation,objective="picture",
                                           capability=capability or self.options()[0])

    def test_missing_png_decoder_cannot_advertise_or_charge(self):
        with self.agent.store() as db:
            capability = agent_image.approved(db, self.agent.actor, ROUTE)
        self.assertIsNotNone(capability)
        with patch.dict(sys.modules, {"PIL": None}), patch.object(
                agent_image, "_provider", return_value=(png((10,20,30)), (120,700))) as provider:
            # Even a caller holding an earlier valid capability may not buy
            # an asset this worker can no longer decode.
            receipt = self.generate("no-decoder", capability=capability)
            self.assertEqual(receipt["state"], "held")
            self.assertEqual(self.options(), [])
            provider.assert_not_called()
        with self.agent.store() as db:
            self.assertIsNone(ai.receipt(db, self.agent.actor, "no-decoder"))
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (0,0,0))

    def test_native_png_decoder_missing_while_encoder_is_present_never_dispatches(self):
        from PIL import Image, features
        capability, = self.options()
        # Pillow's zlib feature checks the encoder, not the decoder.
        with patch.object(Image.core, "zip_decoder", None):
            self.assertTrue(features.check_codec("zlib"))
            with patch.object(agent_image, "_provider", return_value=(png((10,20,30)), (120,700))) as provider:
                receipt = self.generate("missing-native-decoder", capability=capability)
                self.assertEqual(receipt["state"], "held")
                self.assertEqual(self.options(), [])
                provider.assert_not_called()
        with self.agent.store() as db:
            self.assertIsNone(ai.receipt(db, self.agent.actor, "missing-native-decoder"))
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (0,0,0))

    def test_cached_png_proof_rechecks_a_replaced_broken_native_decoder(self):
        from PIL import Image
        capability, = self.options()
        with patch.object(Image.core, "zip_decoder", side_effect=OSError("broken decoder")) as broken:
            self.assertEqual(self.options(), [])
            self.assertGreater(broken.call_count, 0)
            with patch.object(agent_image, "_provider") as provider:
                self.assertEqual(self.generate("broken-native-decoder", capability=capability)["state"], "held")
                provider.assert_not_called()
        self.assertEqual(self.options(), [capability])
        with self.agent.store() as db:
            self.assertIsNone(ai.receipt(db, self.agent.actor, "broken-native-decoder"))

    def test_already_normalized_asset_survives_local_decoder_loss_during_settlement(self):
        capability, = self.options()
        normalize = agent_image._normalize
        with patch.object(agent_image, "_decoder", wraps=agent_image._decoder) as decoder:
            def lose_after_decode(raw, size):
                asset = normalize(raw, size)
                decoder.return_value = None
                return asset
            with patch.object(agent_image, "_normalize", side_effect=lose_after_decode), patch.object(
                    agent_image, "_provider", return_value=(png((10,20,30)), (120,700))) as provider:
                receipt = self.generate("decoded", capability=capability)
                self.assertEqual(receipt["state"], "completed")
                self.assertEqual(__import__("hashlib").sha256(self.agent.images.read(receipt)).hexdigest(),
                                 receipt["text"])
                self.assertEqual(self.options(), [])
                self.assertEqual(self.generate("decoded", capability=capability), receipt)
                provider.assert_called_once()

    def test_decoder_loss_after_connect_stops_post_and_settles_zero_dispatch(self):
        capability, = self.options()
        conn = MagicMock()
        with patch.object(agent_image, "_decoder", return_value=agent_image._decoder()) as decoder:
            conn.connect.side_effect = lambda: setattr(decoder, "return_value", None)
            with patch("http.client.HTTPSConnection", return_value=conn):
                receipt = self.generate("late-decoder-loss", capability=capability)
                self.assertEqual((receipt["state"], receipt["cost_micros"]), ("failed", 0))
                self.assertEqual(self.generate("late-decoder-loss", capability=capability), receipt)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        conn.close.assert_called_once()

    def test_private_asset_exact_receipt_and_shared_payer_window(self):
        capability,=self.options()
        self.assertNotIn(KEY,json.dumps(capability))
        with patch.object(agent_image,"_provider",return_value=(png((10,20,30)),(120,700))) as provider:
            first=self.generate("first",capability=capability)
            self.assertEqual(first["state"],"completed")
            self.assertIsNone(first["cost_micros"])
            self.assertEqual(first["estimate_micros"],21600)
            raw=self.agent.images.read(first)
            self.assertEqual(__import__("hashlib").sha256(raw).hexdigest(),first["text"])
            self.assertEqual(self.generate("first",capability=capability),first)
            with self.assertRaises(ValueError):
                self.generate("first",capability=capability,prompt="Different picture.")
            provider.assert_called_once()
            self.generate("second",capability=capability)
            self.assertEqual(self.options(),[])
            self.assertEqual(self.generate("third",capability=capability)["state"],"held")
            self.assertEqual(provider.call_count,2)
        with self.agent.store() as db:
            self.assertEqual(tuple(ai._window(db,"personal",agent_local.now())),(2,100000,0))
            attempts=list(agent_outcomes.attempts(db,self.agent.actor,"picture"))
            self.assertEqual(len(attempts),2)
            self.assertTrue(all(key[2]=="asset" and not attempt.eligible for key,attempt in attempts))
        self.agent.images.discard(first)
        with self.assertRaises(ValueError):
            self.agent.images.read(first)
        self.assertEqual(self.generate("first",capability=capability),first)

    def test_lost_provider_reply_never_regenerates_or_releases_payer(self):
        capability,=self.options()
        with patch.object(agent_image,"_provider",side_effect=OSError("offline fixture")) as provider:
            receipt=self.generate("lost",capability=capability)
            self.assertEqual(receipt["state"],"unknown")
            self.assertEqual(self.generate("lost",capability=capability),receipt)
            self.assertEqual(self.options(),[])
            self.assertEqual(self.generate("another",capability=capability)["state"],"held")
            provider.assert_called_once()
        with self.agent.store(write=True) as db:
            with self.assertRaises(ValueError):
                ai.reconcile(db,self.agent.actor,"lost",now=agent_local.now(),evidence="bill",spent_micros=20000,text="invented")
            self.assertEqual(ai.reconcile(db,self.agent.actor,"lost",now=agent_local.now(),
                             evidence="bill",spent_micros=20000)["state"],"failed")
        self.assertEqual(self.generate("lost",capability=capability)["state"],"failed")
        self.assertTrue(self.options())

    def test_revoked_changed_or_wrong_profile_never_spends(self):
        capability,=self.options()
        with patch.object(agent_image,"_provider") as provider:
            changed=dict(capability,model="gpt-image-2.5-flare")
            self.assertEqual(self.generate("wrong",capability=changed)["state"],"held")
            self.grant(tools=())
            self.assertEqual(self.options(),[])
            self.assertEqual(self.generate("stale",capability=capability)["state"],"held")
            provider.assert_not_called()

    def test_over_reservation_or_corrupt_image_fails_closed(self):
        cap,=self.options()
        with patch.object(agent_image,"_provider",return_value=(png((10,20,30)),(1,5000))) as provider:
            receipt=self.generate("over",capability=cap)
            self.assertEqual(receipt["state"],"unknown")
            self.assertEqual(self.generate("over",capability=cap),receipt)
            self.assertEqual(self.options(),[])
            with self.assertRaises(ValueError):
                self.agent.images.read(receipt)
            provider.assert_called_once()

    def test_pause_resume_during_generation_discards_result(self):
        cap,=self.options()
        def provider(*args,**kwargs):
            self.agent.pause()
            self.agent.resume()
            return png((1,2,3)),(2,100)
        with patch.object(agent_image,"_provider",side_effect=provider):
            receipt=self.generate("pause",capability=cap)
            self.assertEqual(receipt["state"],"failed")
            with self.assertRaises(ValueError):
                self.agent.images.read(receipt)

    def test_image_transport_rechecks_authority_after_connect_without_post(self):
        cap,=self.options()
        conn=MagicMock()
        def revoke():
            with self.agent.store(write=True) as db:
                ai.revoke(db,self.agent.actor,ROUTE)
        conn.connect.side_effect=revoke
        with patch("http.client.HTTPSConnection",return_value=conn):
            receipt=self.generate("connect-revoke",capability=cap)
            self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",0))
            self.assertEqual(self.generate("connect-revoke",capability=cap),receipt)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        conn.close.assert_called_once()

    def test_image_transport_attempted_post_stays_unknown_after_loss(self):
        cap,=self.options()
        conn=MagicMock()
        conn.request.side_effect=OSError("Synthetic transmission lost")
        with patch("http.client.HTTPSConnection",return_value=conn):
            receipt=self.generate("post-lost",capability=cap)
            self.assertEqual((receipt["state"],receipt["cost_micros"]),("unknown",None))
            self.assertEqual(self.generate("post-lost",capability=cap),receipt)
        conn.connect.assert_called_once()
        conn.request.assert_called_once()
        self.assertFalse(conn.auto_open)

    def test_wire_has_fixed_endpoint_one_image_no_remote_fetch(self):
        cap,=self.options()
        raw=png((1,2,3))
        response=MagicMock()
        response.__enter__.return_value=response
        response.status=200
        response.getheader.side_effect=lambda key,default: {"Content-Type":"application/json"}.get(key,default)
        response.read.return_value=json.dumps({"data":[{"b64_json":b64encode(raw).decode()}],
                        "usage":{"input_tokens":30,"output_tokens":90}}).encode()
        conn=MagicMock()
        conn.getresponse.return_value=response
        with patch("http.client.HTTPSConnection",return_value=conn) as open_connection:
            result=agent_image._provider(cap,"A fictional owl.",KEY)
        self.assertEqual(result,(raw,(30,90)))
        open_connection.assert_called_once_with("api.openai.com",timeout=120)
        conn.request.assert_called_once()
        args,kwargs=conn.request.call_args
        self.assertEqual(args,("POST","/v1/images/generations"))
        data=json.loads(kwargs["body"])
        self.assertEqual(data["n"],1)
        self.assertIs(data["stream"],False)
        self.assertEqual(data["size"],PROFILE["size"])
        self.assertEqual(data["model"],PROFILE["model"])
        self.assertNotIn(KEY,kwargs["body"].decode())
        self.assertEqual(kwargs["headers"]["Authorization"],"Bearer "+KEY)
        conn.close.assert_called_once()
        response.read.assert_called_once_with(agent_image._REPLY+1)


class ImageEdit(TestCase):
    grant=ImageTool.grant
    options=ImageTool.options
    generate=ImageTool.generate

    def setUp(self):
        ImageTool.setUp(self)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_EDIT":json.dumps([dict(PROFILE,image_input_rate=8000)])}))
        self.grant(tools=("image_generation","image_edit"))

    def edit_capability(self):
        return next(c for c in self.options() if c.get("action")=="image_edit")

    def generation_capability(self):
        return next(c for c in self.options() if "action" not in c)

    def original(self):
        with patch.object(agent_image,"_provider",return_value=(png((10,20,30)),(12,100))):
            receipt=self.generate("source",capability=self.generation_capability())
        return receipt,self.agent.images.asset_source(receipt)

    def test_missing_decoder_with_existing_asset_cannot_dispatch_an_edit(self):
        original, source = self.original()
        capability = self.edit_capability()
        generation = self.generation_capability()
        with patch.dict(sys.modules, {"PIL": None}), patch.object(agent_image, "_provider") as provider:
            result = self.agent.images.edit("Change the attire only.", operation="no-decoder",
                                            objective="picture", capability=capability, source=source)
            self.assertEqual(result["state"], "held")
            self.assertEqual(self.options(), [])
            self.assertEqual(self.generate("source", capability=generation), original)
            provider.assert_not_called()
        with self.agent.store() as db:
            self.assertIsNone(ai.receipt(db, self.agent.actor, "no-decoder"))
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (1, 50000, 0))

    def test_owned_asset_edit_uses_exact_bytes_and_same_payer(self):
        first,source=self.original()
        capability=self.edit_capability()
        raw=self.agent.images.read(first)
        with patch.object(agent_image,"_provider",return_value=(png((20,30,40)),(120,700,100))) as provider:
            result=self.agent.images.edit("Change the attire only.",operation="edit",objective="picture",
                                          capability=capability,source=source)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(result["tools"],["image_edit"])
            self.assertEqual(result["estimate_micros"],21900)
            self.assertEqual(provider.call_args.kwargs["source"],raw)
            self.assertEqual(self.agent.images.read(first),raw)
            self.assertNotEqual(self.agent.images.read(result),raw)
            self.agent.images.discard(first)
            self.assertEqual(self.agent.images.edit("Change the attire only.",operation="edit",objective="picture",
                             capability=capability,source=source),result)
            with self.assertRaises(ValueError):
                self.agent.images.edit("Change the attire only.",operation="edit",objective="picture",
                             capability=capability,source=dict(source,sha256="a"*64))
            self.assertEqual(self.agent.images.edit("Different.",operation="next-edit",objective="picture",
                             capability=capability,source=source)["state"],"held")
            provider.assert_called_once()
        with self.agent.store() as db:
            self.assertEqual(tuple(ai._window(db,"personal",agent_local.now())),(2,100000,0))

    def test_discarded_local_source_after_connect_never_leaves_actor(self):
        first,source=self.original()
        capability=self.edit_capability()
        conn=MagicMock()
        conn.connect.side_effect=lambda:self.agent.images.discard(first)
        def invoke():
            return self.agent.images.edit("Change the attire only.",operation="withdrawn-source",
                objective="picture",capability=capability,source=source)
        with patch("http.client.HTTPSConnection",return_value=conn):
            receipt=invoke()
            self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",0))
            self.assertEqual(invoke(),receipt)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()

    def test_callback_cannot_change_the_pinned_input_or_profile(self):
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=ROUTE,payer="personal",key_env="FAKE_IMAGE_KEY",private=True,
                     budget_micros=200000,calls=4,input_rate=1000,output_rate=1000,
                     tools=("image_generation","image_edit"))
        first,source=self.original()
        with patch.object(agent_image,"_provider",return_value=(png((40,50,60)),(12,100))):
            second=self.generate("second-source",capability=self.generation_capability())
        other=self.agent.images.asset_source(second)
        original=dict(source)
        capability=self.edit_capability()
        pinned=dict(capability)
        def changed(_):
            source.update(other)
            capability["quality"]="high"
            return True
        with patch.object(agent_image,"_provider",return_value=(png((20,30,40)),(20,100,10))) as provider:
            result=self.agent.images.edit("Change attire.",operation="pinned",objective="picture",
                                            capability=capability,source=source,before_send=changed)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(provider.call_args.args[0],pinned)
            self.assertEqual(provider.call_args.kwargs["source"],self.agent.images.read(first))
            self.assertEqual(self.agent.images.edit("Change attire.",operation="pinned",objective="picture",
                             capability=pinned,source=original),result)
            with self.assertRaises(ValueError):
                self.agent.images.edit("Change attire.",operation="pinned",objective="picture",
                                       capability=capability,source=source)
            provider.assert_called_once()

    def test_host_change_in_final_callback_fails_before_provider(self):
        _,source=self.original()
        capability=self.edit_capability()
        calls=[]
        def changed(_):
            calls.append(True)
            if len(calls)==2:
                os.environ["AGENT_IMAGE_EDIT"]=json.dumps([dict(PROFILE,image_input_rate=8000,quality="high")])
            return True
        with patch.object(agent_image,"_provider") as provider:
            result=self.agent.images.edit("Change attire.",operation="revoked",objective="picture",
                                            capability=capability,source=source,before_send=changed)
            self.assertEqual(result["state"],"failed")
            self.assertEqual(result["cost_micros"],0)
            provider.assert_not_called()

    def test_foreign_asset_and_invalid_source_never_dispatch(self):
        _,source=self.original()
        other=Agent.create(self.home/"other.db","Other",actor="other")
        with other.store(write=True) as db:
            ai.grant(db,other.actor,route=ROUTE,key_env="FAKE_IMAGE_KEY",private=True,
                     budget_micros=100000,calls=4,input_rate=1000,output_rate=1000,tools=("image_edit",))
        cap,=other.images.discover()
        with patch.object(agent_image,"_provider") as provider:
            self.assertEqual(other.images.edit("Change attire.",operation="foreign",objective="picture",
                                               capability=cap,source=source)["state"],"held")
            with self.assertRaises(ValueError):
                other.images.edit("Change attire.",operation="url",objective="picture",
                                  capability=cap,source={"kind":"url","sha256":"a"*64,"url":"https://example.com/x.png"})
            provider.assert_not_called()

    def test_unknown_edit_replay_even_after_source_discard(self):
        first,source=self.original()
        cap=self.edit_capability()
        with patch.object(agent_image,"_provider",side_effect=OSError("Lost response")) as provider:
            result=self.agent.images.edit("Change attire.",operation="lost-edit",objective="picture",capability=cap,source=source)
            self.assertEqual(result["state"],"unknown")
            self.agent.images.discard(first)
            self.assertEqual(self.agent.images.edit("Change attire.",operation="lost-edit",objective="picture",
                                                     capability=cap,source=source),result)
            provider.assert_called_once()
        self.assertEqual(self.options(),[])

    def test_edit_requires_separate_explicit_grant(self):
        receipt,source=self.original()
        cap=self.edit_capability()
        self.grant(tools=("image_generation",))
        with patch.object(agent_image,"_provider") as provider:
            self.assertEqual(self.agent.images.edit("Change attire.",operation="wrong",objective="picture",
                                                    capability=cap,source=source)["state"],"held")
            provider.assert_not_called()

    def test_edit_one_inline_source_fixed_endpoint_and_usage(self):
        cap=self.edit_capability()
        raw=png((1,2,3))
        response=MagicMock()
        response.__enter__.return_value=response
        response.status=200
        response.getheader.side_effect=lambda key,default: {"Content-Type":"application/json"}.get(key,default)
        response.read.return_value=json.dumps({"data":[{"b64_json":b64encode(raw).decode()}],
                        "usage":{"input_tokens":30,"output_tokens":90,
                                 "input_tokens_details":{"image_tokens":20,"text_tokens":10}}}).encode()
        conn=MagicMock()
        conn.getresponse.return_value=response
        with patch("http.client.HTTPSConnection",return_value=conn) as connect:
            result=agent_image._provider(cap,"Change attire.",KEY,source=raw)
        self.assertEqual(result,(raw,(30,90,20)))
        connect.assert_called_once_with("api.openai.com",timeout=120)
        conn.request.assert_called_once()
        args,kwargs=conn.request.call_args
        self.assertEqual(args,("POST","/v1/images/edits"))
        body=json.loads(kwargs["body"])
        self.assertEqual(body["images"],[{"image_url":"data:image/png;base64,"+b64encode(raw).decode()}])
        self.assertEqual(body["n"],1)
        self.assertIs(body["store"],False)
        self.assertNotIn("previous_request_id",body)
        self.assertNotIn(KEY,kwargs["body"].decode())
