"""Actual encrypted disposable PostgreSQL: same-project image pool and crash receipts."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent
from studio.agent_cloud import Fleet, grant_pool
from studio import agent_image, agent_inference as ai, agent_model_pool as pools, agent_local
from tests.pg_fixture import pg_pool
from tests.test_agent_image import PROFILE, ROUTE
from tests.test_appearance import png


class ImagePool(TestCase):
    def test_four_keys_one_payer_and_no_unknown_retry(self):
        with pg_pool() as pg:
            fleet=Fleet(pg,os.urandom(32))
            a=Agent.create(fleet.slot("pictures"),"Test")
            names=["TEST_IMG_"+str(n) for n in range(4)]
            values=["synthetic-image-key-"+str(n) for n in range(4)]
            pool=dict(provider="openai",keys=names)
            with patch.dict(os.environ,{**dict(zip(names,values)),
                        "AGENT_MODEL_POOLS":json.dumps({"pilot":pool}),
                        "AGENT_IMAGE_GENERATION":json.dumps([PROFILE])}):
                grant_pool(a,"pilot",ROUTE,private=True,calls=4,budget_micros=100000,
                           input_rate=1000,output_rate=1000,payer="one-payer",tools=("image_generation",))
                cap,=a.images.discover()
                def invoke(op):
                    return a.images.generate("Fictional portrait.",operation=op,objective="picture",capability=cap)
                with a.store() as db:
                    expected=pools.select(db,a.actor,"personal:"+ai._digest([a.actor,"good"]),tuple(values))
                with patch.object(agent_image,"_provider",return_value=(png((8,9,10)),(15,100))) as provider:
                    first=invoke("good")
                    self.assertEqual(first["state"],"completed")
                    self.assertEqual(provider.call_args.args[-1],expected)
                    b=Agent(fleet.slot("pictures"))
                    self.assertEqual(b.images.generate("Fictional portrait.",operation="good",objective="picture",capability=cap),first)
                    self.assertEqual(a.images.read(first),b.images.read(first))
                    b.images.discard(first)
                    with self.assertRaises(ValueError):
                        a.images.read(first)
                    provider.assert_called_once()
                with patch.object(agent_image,"_provider",side_effect=OSError("No receipt")) as provider:
                    second=invoke("unknown")
                    self.assertEqual(second["state"],"unknown")
                    self.assertEqual(invoke("unknown"),second)
                    provider.assert_called_once()
                self.assertEqual(a.images.discover(),[])
                with a.store() as db:
                    self.assertEqual(tuple(ai._window(db,"one-payer",agent_local.now())),(2,100000,1))
                with patch.dict(os.environ,{"AGENT_MODEL_POOLS":json.dumps({"pilot":{"provider":"openai","accounts":names}})}):
                    self.assertEqual(a.images.discover(),[])
