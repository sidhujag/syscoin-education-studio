"""No live providers: paid binary result, payer limits and recovery boundaries."""
import json
import os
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
        def provider(*args):
            self.agent.pause()
            self.agent.resume()
            return png((1,2,3)),(2,100)
        with patch.object(agent_image,"_provider",side_effect=provider):
            receipt=self.generate("pause",capability=cap)
            self.assertEqual(receipt["state"],"failed")
            with self.assertRaises(ValueError):
                self.agent.images.read(receipt)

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
