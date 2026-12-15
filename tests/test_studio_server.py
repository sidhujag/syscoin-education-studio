"""Multiple browser tabs can reconnect together without changing the model budget."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from threading import Barrier, Thread
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import __main__ as studio


class Startup(TestCase):
    def test_entry_point_uses_the_local_studio_server(self):
        with patch.object(studio, "Studio") as app, patch.object(studio, "StudioServer") as server, \
                patch.object(studio.credentials, "default_data", return_value="."), \
                patch("sys.argv", ["studio", "--port", "8765", "--workers", "1"]), patch("builtins.print"):
            studio.main()
        server.assert_called_once_with(("127.0.0.1", 8765), studio.Handler)
        app.return_value.start.assert_called_once()
        server.return_value.__enter__.return_value.serve_forever.assert_called_once()

    def test_bursts_of_loopback_health_checks(self):
        server = self.enterContext(studio.StudioServer(("127.0.0.1", 0), studio.Handler))
        server.app = Mock()
        server.app.health.return_value = {"ready": True, "workers": 1}
        serving = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        serving.start()
        self.addCleanup(serving.join, 2)
        self.addCleanup(server.shutdown)
        rendezvous = Barrier(12)

        def probe(_):
            rendezvous.wait(timeout=8)
            with closing(HTTPConnection(*server.server_address, timeout=8)) as connection:
                connection.request("GET", "/api/health")
                reply = connection.getresponse()
                self.assertEqual(reply.status, 200)
                self.assertEqual(json.loads(reply.read()), {"ready": True, "workers": 1})

        with ThreadPoolExecutor(max_workers=12) as pool:
            for _ in range(10):
                list(pool.map(probe, range(12)))
        self.assertEqual(server.app.health.call_count, 120)
