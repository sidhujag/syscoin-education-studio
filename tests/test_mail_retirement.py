"""Actor-local mail boundary; synthetic data only."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_resources, org_store as store


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires isolated PostgreSQL.")
class RetiredProvider(TestCase):
    def test_real_owner_cannot_save_reveal_check_or_reconnect_can_remove_original(self):
        from tests import test_cloud_resources as fixture
        f=fixture.Resources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.login()
        self.assertEqual(f.inventory().json()["providers"],{})
        with patch("socket.socket.connect",side_effect=AssertionError("No provider")):
            for provider in ("agentmail","botsinbox","agentmail:coordinator","botsinbox:coordinator"):
                for action,more in (("save",dict(value=f.code)),("reveal",{}),("check",{}),
                                    ("save",dict(value=f.code,reconnect="[]"))):
                    self.assertEqual(f.edit(action,provider,**more).status_code,400)
        # Seed a genuinely encrypted historical row, not a usable provider credential.
        key=b"fixture-retired-key-123456"
        with cloud_resources._database(f.service) as (db,cipher):
            db.execute("""INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed)
                          VALUES('agentmail',7,1,%s,%s)""",cloud_resources._seal(cipher,"agentmail",7,1,key))
        with store.database(f.service.swarm.db_path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail',7,1,0)")
        retired=f.inventory().json()["providers"]["agentmail"]
        self.assertTrue(retired["retired"])
        self.assertEqual(retired["hint"],"")
        self.assertNotIn(key.decode(),f.inventory().text)
        self.assertEqual(f.edit("reveal","agentmail",7).status_code,400)
        self.assertEqual(f.edit("remove","agentmail",6).status_code,409)
        response=f.edit("remove","agentmail",7)
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn("agentmail",response.json()["providers"])
        with store.database(f.service.swarm.db_path) as db:
            self.assertEqual(tuple(db.execute("SELECT enabled,revision FROM org_mail_pool WHERE provider='agentmail'").fetchone()),(0,8))
        self.assertEqual(f.edit("save","runpod",value=f.code).status_code,400)
        self.assertNotIn("runpod",f.inventory().json()["providers"])
