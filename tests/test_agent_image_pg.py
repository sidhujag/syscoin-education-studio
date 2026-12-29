"""Same-project image pool and crash receipts across operator file reopens."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio.agent import Agent
from studio.agent_cloud import Fleet, grant_pool
from studio import agent_image, agent_inference as ai, agent_model_pool as pools, agent_local
from tests.test_agent_image import PROFILE, ROUTE
from tests.png_fixture import png


class ImagePool(TestCase):
    def test_sealed_key_revoked_during_connect_never_dispatches_or_retries(self):
        from studio import agent_cloud
        with TemporaryDirectory() as directory:
            fleet=Fleet(Path(directory).resolve(),os.urandom(32))
            a=Agent.create(fleet.slot("pictures"),"Test")
            with patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([PROFILE])}):
                agent_cloud.grant_model(a,"picture-key",ROUTE,value="synthetic-local-image-key",private=True,
                    calls=4,budget_micros=100000,input_rate=1000,output_rate=1000,
                    payer="own",tools=("image_generation",))
                cap,=a.images.discover()
                conn=MagicMock()
                def revoke():
                    b=Agent(fleet.slot("pictures"))
                    self.assertTrue(agent_cloud.forget_secret(b,"picture-key","openai"))
                conn.connect.side_effect=revoke
                def invoke(agent):
                    return agent.images.generate("Fictional portrait.",operation="revoked",objective="picture",capability=cap)
                with patch("http.client.HTTPSConnection",return_value=conn):
                    result=invoke(a)
                    self.assertEqual((result["state"],result["cost_micros"]),("failed",0))
                    self.assertEqual(invoke(Agent(fleet.slot("pictures"))),result)
                conn.connect.assert_called_once()
                conn.request.assert_not_called()
                with a.store() as db:
                    self.assertEqual(tuple(ai._window(db,"own",agent_local.now())),(1,0,0))

    def test_decoder_loss_prevents_new_dispatch_but_not_valid_asset_settlement(self):
        from PIL import Image, features
        from studio import agent_cloud
        with TemporaryDirectory() as directory:
            fleet = Fleet(Path(directory).resolve(), os.urandom(32))
            a = Agent.create(fleet.slot("codec"), "Test")
            with patch.dict(os.environ, {"AGENT_IMAGE_GENERATION": json.dumps([PROFILE])}):
                agent_cloud.grant_model(a, "picture-key", ROUTE, value="synthetic-local-image-key", private=True,
                    calls=4, budget_micros=100000, input_rate=1000, output_rate=1000,
                    payer="own", tools=("image_generation",))
                cap, = a.images.discover()
                def invoke(op, agent=a):
                    return agent.images.generate("Fictional portrait.", operation=op,
                        objective="picture", capability=cap)
                with patch.object(Image.core, "zip_decoder", None), patch.object(agent_image, "_provider") as provider:
                    self.assertTrue(features.check_codec("zlib"))
                    self.assertEqual(a.images.discover(), [])
                    self.assertEqual(invoke("missing")["state"], "held")
                    provider.assert_not_called()
                with a.store() as db:
                    self.assertIsNone(ai.receipt(db, a.actor, "missing"))
                    self.assertEqual(tuple(ai._window(db, "own", agent_local.now())), (0,0,0))
                normalize = agent_image._normalize
                with patch.object(agent_image, "_decoder", wraps=agent_image._decoder) as decoder:
                    def lose_after_decode(raw, size):
                        result = normalize(raw, size)
                        decoder.return_value = None
                        return result
                    with patch.object(agent_image, "_normalize", side_effect=lose_after_decode), patch.object(
                            agent_image, "_provider", return_value=(png((8,9,10)), (15,100))) as provider:
                        receipt = invoke("decoded")
                        self.assertEqual(receipt["state"], "completed")
                        b = Agent(fleet.slot("codec"))
                        self.assertEqual(invoke("decoded", b), receipt)
                        self.assertEqual(a.images.read(receipt), b.images.read(receipt))
                        self.assertEqual(b.images.discover(), [])
                        provider.assert_called_once()
                with b.store() as db:
                    self.assertEqual(tuple(ai._window(db, "own", agent_local.now())), (1,50000,0))

    def test_four_keys_one_payer_and_no_unknown_retry(self):
        with TemporaryDirectory() as directory:
            fleet=Fleet(Path(directory).resolve(),os.urandom(32))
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


    def test_same_project_pool_edits_private_asset_after_reopen(self):
        with TemporaryDirectory() as directory:
            fleet=Fleet(Path(directory).resolve(),os.urandom(32))
            a=Agent.create(fleet.slot("edits"),"Test")
            names=["TEST_EDIT_"+str(n) for n in range(4)]
            values=["synthetic-edit-key-"+str(n) for n in range(4)]
            with patch.dict(os.environ,{**dict(zip(names,values)),
                 "AGENT_MODEL_POOLS":json.dumps({"pilot":{"provider":"openai","keys":names}}),
                 "AGENT_IMAGE_GENERATION":json.dumps([PROFILE]),
                 "AGENT_IMAGE_EDIT":json.dumps([dict(PROFILE,image_input_rate=8000)])}):
                grant_pool(a,"pilot",ROUTE,private=True,calls=4,budget_micros=100000,
                           input_rate=1000,output_rate=1000,payer="one-payer",tools=("image_generation","image_edit"))
                gen,edit=a.images.discover()
                with patch.object(agent_image,"_provider",return_value=(png((1,2,3)),(12,100))) as provider:
                    original=a.images.generate("Synthetic person.",operation="source",objective="picture",capability=gen)
                    provider.assert_called_once()
                b=Agent(fleet.slot("edits"))
                source=b.images.asset_source(original)
                with b.store() as db:
                    expected=pools.select(db,b.actor,"personal:"+ai._digest([b.actor,"edit"]),tuple(values))
                with patch.object(agent_image,"_provider",return_value=(png((9,8,7)),(120,700,100))) as provider:
                    result=b.images.edit("New attire.",operation="edit",objective="picture",capability=edit,source=source)
                    self.assertEqual(result["state"],"completed")
                    self.assertEqual(result["estimate_micros"],21900)
                    self.assertEqual(provider.call_args.args[-1],expected)
                    self.assertEqual(provider.call_args.kwargs["source"],a.images.read(original))
                    c=Agent(fleet.slot("edits"))
                    self.assertEqual(c.images.edit("New attire.",operation="edit",objective="picture",capability=edit,source=source),result)
                    self.assertEqual(c.images.read(result),b.images.read(result))
                    provider.assert_called_once()
                with b.store() as db:
                    self.assertEqual(tuple(ai._window(db,"one-payer",agent_local.now())),(2,100000,0))
