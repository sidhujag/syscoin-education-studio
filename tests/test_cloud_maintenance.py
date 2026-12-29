"""Check archived deployment pins without a current hosted source pack."""
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from studio import cloud_snapshot


class HistoricalSnapshot(TestCase):
    def test_archived_source_pin_checks_identity_and_registration(self):
        base = "a" * 40
        identity = sha256(f"studio-source-v1:{cloud_snapshot.REPO}:historical".encode()).hexdigest()
        key = sha256(f"{identity}:{base}".encode()).hexdigest()[:32]
        pin = cloud_snapshot.registration("historical", base)
        self.assertEqual(pin, dict(name=cloud_snapshot.REPO, path="deployment", identity=identity,
            base=base, target=base, can_submit=0, registration=key, runner=""))
        self.assertTrue(cloud_snapshot.allowed(pin, deployment="historical"))
        self.assertFalse(cloud_snapshot.allowed(pin, deployment="different"))
        with patch.dict("os.environ", VERCEL_DEPLOYMENT_ID="historical"):
            self.assertTrue(cloud_snapshot.allowed(pin))
        for field,value in (("base","b"*40),("target","b"*40),("identity","wrong"),
                ("registration","wrong"),("runner","external"),("name","example/other"),
                ("can_submit",1),("path","cloud")):
            self.assertFalse(cloud_snapshot.allowed(dict(pin,**{field:value}),deployment="historical"),field)
        for deployment,invalid in (("",base),("historical","short"),("historical","g"*40)):
            with self.assertRaises(ValueError):
                cloud_snapshot.registration(deployment,invalid)
