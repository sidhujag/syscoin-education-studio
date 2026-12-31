"""Actor-local mail boundary; synthetic data only."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires isolated PostgreSQL.")
class AgentOwnedMail(TestCase):
    def test_owner_cannot_manage_agent_mail_from_resources(self):
        from tests import test_cloud_resources as fixture
        f=fixture.Resources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.login()
        self.assertEqual(set(f.inventory().json()["providers"]),{"runpod","clore"})
        with patch("socket.socket.connect",side_effect=AssertionError("No provider")):
            for provider in ("agentmail","botsinbox","agentmail:coordinator","botsinbox:coordinator"):
                for action,more in (("save",dict(value=f.code)),("reveal",{}),("check",{}),("remove",{}),
                                    ("save",dict(value=f.code,reconnect="[]"))):
                    self.assertEqual(f.edit(action,provider,**more).status_code,400)
        self.assertEqual(set(f.inventory().json()["providers"]),{"runpod","clore"})
        self.assertEqual(f.edit("save","runpod",value=f.code).status_code,200)
