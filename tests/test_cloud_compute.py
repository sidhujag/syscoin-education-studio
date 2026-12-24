"""Historical numeric graph validation, no automatic rental or provider dispatch."""
import json
from unittest import TestCase
from studio import cloud_tensor

GPU=dict(program='[["normal",10000000,1],["gt","$0",1.5],["mean","$1"]]')

class Compute(TestCase):
    def test_graph_data_only(self):
        for steps in ([["range",100000001]], [["call","evil"]], [["sum","$0"]],
                      [["normal",20,1],["values",[1,2]],["mul","$0","$1"]],
                      [["values",[False]]], [["pack","token"]], [["range",100]]):
            with self.assertRaises(ValueError):
                cloud_tensor.validate(steps)
        self.assertEqual(cloud_tensor.validate(json.loads(GPU["program"])),1)
