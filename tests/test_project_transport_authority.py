"""No-network checks for the final consent gate on Mastodon HTTPS operations."""
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from studio import project_channels as feeds


class SyntheticHTTPS:
    """Model the standard client's implicit connect, without any network."""
    def __init__(self, state):
        self.state = state
        self.auto_open = True
        self.connected = False
        self.closed = False
        self.requests = []
        self.connections = 0

    def set_debuglevel(self, level):
        if level:
            raise AssertionError("Do not log private credentials")

    def connect(self):
        self.connections += 1
        if self.state["fail_connection"]:
            raise OSError("Synthetic TLS failure")
        self.connected = True
        if self.state["revoke_on_connect"]:
            self.state["authorized"] = False

    def request(self, method, path, *, headers, body):
        if not self.connected:
            if not self.auto_open:
                raise OSError("Unexpected reconnect denied")
            self.connect()
        self.requests.append((method, path, body, self.auto_open))

    def getresponse(self):
        response = BytesIO(json.dumps({"id": "1", "account": {"id": "7"}}).encode())
        response.status = 200
        return response

    def close(self):
        self.connected = False
        self.closed = True


class TransportAuthority(TestCase):
    def setUp(self):
        self.state = dict(authorized=True, revoke_on_connect=False, fail_connection=False)
        self.client = SyntheticHTTPS(self.state)
        self.connect = self.enterContext(patch.object(feeds, "HTTPSConnection", return_value=self.client))

    def guard(self):
        if not self.state["authorized"]:
            raise ValueError("Permission changed")

    def call(self, body=b"status=fixture"):
        return feeds._https("social.example", "/api/v1/statuses", self.guard, body,
                            {"Authorization": "Bearer synthetic-private-key"}, (200,))

    def test_stop_during_tls_connection_never_sends_the_post(self):
        self.state["revoke_on_connect"] = True
        with self.assertRaisesRegex(ValueError, "Permission changed"):
            self.call()
        self.assertEqual(self.client.connections, 1)
        self.assertEqual(self.client.requests, [])
        self.assertTrue(self.client.closed)

    def test_valid_permission_sends_once_without_implicit_reconnect(self):
        status, body = self.call()
        self.assertEqual((status, body["id"]), (200, "1"))
        self.assertEqual(self.client.connections, 1)
        self.assertEqual(self.client.requests, [("POST", "/api/v1/statuses", b"status=fixture", False)])
        self.assertTrue(self.client.closed)

    def test_revoked_before_start_never_connects(self):
        self.state["authorized"] = False
        with self.assertRaisesRegex(ValueError, "Permission changed"):
            self.call()
        self.assertEqual(self.client.connections, 0)
        self.assertEqual(self.client.requests, [])

    def test_connection_dropped_after_final_check_cannot_reopen(self):
        checks = 0
        def guard():
            nonlocal checks
            checks += 1
            if checks == 2:
                self.client.connected = False
        with self.assertRaisesRegex(OSError,"Unexpected reconnect denied"):
            feeds._https("social.example","/api/v1/statuses",guard,b"status=fixture",
                         {"Authorization":"Bearer synthetic-private-key"},(200,))
        self.assertEqual(self.client.connections,1)
        self.assertEqual(self.client.requests,[])
        self.assertTrue(self.client.closed)

    def test_mastodon_driver_rechecks_its_resolver_after_tls(self):
        token = "synthetic-private-key"
        def credential():
            return self.state.get("token",token)
        driver = feeds.Mastodon("social.example","7","fixture",1,credential)
        connect = self.client.connect
        def rotate():
            connect()
            self.state["token"] = "different-test-value"
        self.client.connect = rotate
        with self.assertRaisesRegex(ValueError,"project connection"):
            driver.submit("A synthetic check", "", "", "fixture", self.guard)
        self.assertEqual(self.client.connections,1)
        self.assertEqual(self.client.requests,[])
        self.assertTrue(self.client.closed)

    def test_tls_failure_never_attempts_the_post(self):
        self.state["fail_connection"] = True
        with self.assertRaisesRegex(OSError, "TLS failure"):
            self.call()
        self.assertEqual(self.client.connections, 1)
        self.assertEqual(self.client.requests, [])
        self.assertTrue(self.client.closed)
