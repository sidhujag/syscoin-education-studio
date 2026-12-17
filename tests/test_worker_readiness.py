import io
import json
from unittest import TestCase

from studio import worker_readiness as readiness

NOW = 1_800_000_000


class WorkerReadiness(TestCase):
    def run_probe(self, status, expected, now=NOW):
        raw = status if isinstance(status, bytes) else json.dumps(status).encode()
        output = io.StringIO()
        code = readiness.main(io.BytesIO(raw),output,lambda: now)
        self.assertEqual(code, expected)
        self.assertEqual(output.getvalue().count("\n"),1)
        self.assertNotIn("private",output.getvalue())
        return output.getvalue()

    def test_heartbeat_age_independent_of_cached_online_and_team_state(self):
        status = dict(worker_online=True,last_seen=NOW,enabled=False,goal="private")
        self.run_probe(status, 0)
        self.run_probe(status, 0, NOW+89)
        self.assertIn("expired", self.run_probe(status, 1, NOW+90))
        self.assertIn("compatible", self.run_probe(dict(status,worker_online=False), 1))
        self.run_probe(dict(status,worker_online=False,last_seen=None), 1)

    def test_unknown_and_invalid_never_print_context(self):
        for status in (None, {}, [], {"worker_online":False},
                       b'{"private":', b'\xff', b'x'*65537, b'['*2000+b']'*2000,
                       b'{"worker_online":false,"worker_online":true,"last_seen":1799999999}',
                       dict(worker_online=1,last_seen=NOW), dict(worker_online=True,last_seen=True),
                       dict(worker_online=True,last_seen=NOW+1),dict(worker_online=True,last_seen=None)):
            with self.subTest(status=str(status)[:40]):
                self.assertEqual(self.run_probe(status, 2),"Worker status unavailable\n")
