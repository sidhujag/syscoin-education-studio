"""Read-only historical repository pin validation, never fetch or register a source."""
from unittest import TestCase
from unittest.mock import patch
from studio import cloud_source as source, org_engineering as eng

NAME="example/hello-world"
BASE="a"*40

def pins(value):
    return patch.dict("os.environ",CLOUD_REPOSITORIES=value)


class CloudRegistry(TestCase):
    def setUp(self):
        for symbol in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(symbol,side_effect=AssertionError("No fetch")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(pins(f"{NAME}@{BASE}"))

    def test_stable_registration_permissions_and_owner_removal(self):
        self.assertTrue(source.configured())
        row=source._registrations()[NAME]
        self.assertTrue(source.allowed(row))
        self.assertEqual((row["path"],row["base"],row["target"],row["can_submit"],row["runner"]),
                         ("cloud",BASE,BASE,0,""))
        self.assertRegex(row["identity"],"^[0-9a-f]{64}$")
        self.assertRegex(row["registration"],"^[0-9a-f]{32}$")
        self.assertEqual(source._registrations()[NAME],row)
        with pins(f"other/repo@{BASE},{NAME}@{'b'*40}"):
            self.assertFalse(source.allowed(row))
            changed=source._registrations()
            self.assertEqual(set(changed),{NAME,"other/repo"})
            self.assertNotEqual(row["registration"],changed[NAME]["registration"])
            self.assertEqual(row["identity"],changed[NAME]["identity"])
        with pins(""):
            self.assertFalse(source.configured())
            self.assertFalse(source.allowed(row))

    def test_invalid_lists_and_partial_rows_never_grant_access(self):
        row=source._registrations()[NAME]
        for invalid in (NAME,f"{NAME}@main",f"{NAME}@{BASE.upper()}",f"{NAME}@{BASE}0",
                        f"{NAME}@{BASE},{NAME.upper()}@{BASE}",f"../repo@{BASE}",f"https://github.com/{NAME}@{BASE}",
                        f"{NAME}.git@{BASE}",f"{NAME}@{BASE},",f"example/repo?url=elsewhere@{BASE}"):
            with self.subTest(invalid=invalid),pins(invalid):
                self.assertFalse(source.configured())
                self.assertFalse(source.allowed(row))
                with self.assertRaises(eng.Refused):
                    source._registrations()
        for field,value in (("path","/tmp"),("runner","{}"),("can_submit",1),("registration","b"*32),
                            ("identity","b"*64),("target","main")):
            self.assertFalse(source.allowed({**row,field:value}))
        self.assertTrue(source.allowed(row))

    def test_only_affected_historical_pin_loses_current_read_authority(self):
        with pins(f"{NAME}@{BASE},other/repo@{BASE}"):
            saved=source._registrations()
        with pins(f"{NAME}@{'b'*40},other/repo@{BASE}"):
            self.assertFalse(source.allowed(saved[NAME]))
            self.assertTrue(source.allowed(saved["other/repo"]))
        with pins(f"{NAME}@{BASE},other/repo@{BASE}"):
            self.assertTrue(source.allowed(saved[NAME]))
            # These are read predicates, not mutable leases or new registrations.
            self.assertFalse(hasattr(source,"checkout"))
            self.assertFalse(hasattr(source,"configure"))
