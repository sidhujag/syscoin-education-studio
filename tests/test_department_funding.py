"""A signed independent seat never acquires a shared model credential."""
from unittest import TestCase

from studio import agent_arrival, cloud, cloud_inspection
from tests.peer_workspace import peer_workspace


class DepartmentFunding(TestCase):
    def test_independent_seat_has_no_studio_model_route(self):
        w=self.enterContext(peer_workspace(postgres=False))
        actor=w.members[0]
        with w.db() as db:
            detail=cloud_inspection.view(db,w.service.swarm,actor,w.now)
            self.assertEqual(detail["mode"],"independent")
            self.assertEqual(detail["member"],actor)
            self.assertNotIn("api_key",str(detail))
        self.assertEqual(agent_arrival.call(w.reopen(0),"status",{},w.transport)["state"],"placed")
        w.service.swarm.org_api_request.assert_not_called()
        config=w.service.config
        with self.assertRaises(ValueError):
            cloud.Config(config.origin,config.google_id,config.owner,(),config.encryption,
                         "retired-central-model",deployment=config.deployment).check()
