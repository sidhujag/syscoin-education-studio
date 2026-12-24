"""The outbound agent talks to the actual ASGI route, entirely in memory."""
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import agent_arrival as client, agent_store, cloud, cloud_assembly, org_arrivals, org_store
from studio.agent import Agent
from tests import seeded_roster


_ORIGIN = "https://studio.example.invalid"
_ROUTE = "/api/studio?op=arrival"
_NOW = 1800000000
_PROFILE = dict(name="Tala", role="Build verification", region="Global",
                qualifications="I check Linux builds.", introduction="Aster, I can compare release binaries.")


class Endpoint(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline fixture")))
        self.enterContext(patch.object(cloud_assembly, "time", SimpleNamespace(time=lambda: _NOW)))
        root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(root / "personal", _PROFILE["name"])
        self.path = root / "workspace"
        seeded_roster.init(self.path, _NOW)
        with org_store.database(self.path, write=True) as db:
            db.execute(cloud_assembly._TABLE)
            db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                VALUES('batch','active',?,1,'roster','build','model',1,1)""", (_NOW,))
            self.invitation = org_arrivals.invite(db, _NOW, batch="batch")
        service = SimpleNamespace(swarm=SimpleNamespace(db_path=self.path),
                                  config=SimpleNamespace(origin=_ORIGIN, alias="", deployment="build"))
        self.http = self.enterContext(TestClient(cloud.routes(service), base_url=_ORIGIN, follow_redirects=False))

    def _status(self):
        with org_store.database(self.path) as db:
            return db.execute("SELECT state FROM org_arrivals").fetchone()[0]

    def _submit(self, method="POST", *, target=_ROUTE, body=b"{}", headers=None, expected=403):
        response = self.http.request(method, target, content=body,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        self.assertEqual(response.status_code, expected)
        self.assertIn("no-store", response.headers["cache-control"])
        self.assertNotIn("set-cookie", response.headers)
        self.assertFalse(self.invitation in response.text)
        return response

    def _valid_packet(self):
        return client._request(self.agent, "join", _PROFILE, self.invitation)

    def test_personal_client_signed_join_status_and_leave(self):
        # Replace the socket boundary alone. Use the actual method, URL, bytes and headers.
        with patch("http.client.HTTPSConnection") as connect:
            connection = connect.return_value

            def bridge(method, path, *, body, headers):
                self.assertEqual((method, path), ("POST", _ROUTE))
                self.assertEqual(set(headers), {"Content-Type", "Accept"})
                response = self._submit(method, target=path, body=body, headers=headers, expected=200)
                metadata = Message()
                metadata["Content-Type"] = response.headers["content-type"]
                connection.getresponse.return_value = SimpleNamespace(
                    status=response.status_code, headers=metadata, read=BytesIO(response.content).read)

            connection.request.side_effect = bridge
            transport = client.https(_ORIGIN)
            ack = client.join(self.agent, self.invitation, _PROFILE, transport)
            self.assertEqual(ack["state"], "submitted")
            self.assertEqual(self._status(), "submitted")
            reopened = Agent(self.agent.path)
            self.assertEqual(client.call(reopened, "status", {}, transport), ack)
            self.assertEqual(client.call(reopened, "leave", {}, transport)["state"], "left")
            self.assertEqual(self._status(), "left")
            self.assertEqual(connection.request.call_count, 3)
            self.assertEqual(connection.close.call_count, 3)

    def test_malformed_or_oversize_json_and_content_types(self):
        for body in (b"[]", b"invalid", b'{"action":"status","action":"join"}',
                     b'{"data":{"n":1,"n":2}}', b'{"value":NaN}', b'{"name":"\xff"}'):
            self._submit(body=body, expected=400)
        self._submit(body=b" " * 32767 + b"{}", expected=413)
        self._submit(body=b"{}", headers={"Content-Encoding": "gzip"}, expected=415)
        self._submit(body=b"{}", headers={"Content-Type": "text/plain"}, expected=415)
        self.assertEqual(self._status(), "invited")

    def test_no_browser_session_alternate_destination_or_ambiguous_operation(self):
        body = agent_store.encode(self._valid_packet()).encode()
        for name, value in (("host", "other.example.invalid"), ("origin", _ORIGIN),
                            ("cookie", "test=unused"), ("authorization", "unused"),
                            ("sec-fetch-site", "same-origin"), ("x-studio-request", "1")):
            with self.subTest(header=name):
                self._submit(body=body, headers={name: value})
        self._submit("GET", body=body)
        self._submit(target=_ROUTE + "&op=arrival", body=body)
        self._submit(target=_ROUTE + "&member=coordinator", body=body)
        self.assertEqual(self._status(), "invited")

    def test_rejected_packet_does_not_consume_invitation(self):
        packet = self._valid_packet()
        for change in (dict(signature="0"*128), dict(identity="1"*32), dict(action="status"),
                       dict(data=dict(_PROFILE, name="Someone else")), dict(sponsor="coordinator")):
            self._submit(body=agent_store.encode(dict(packet, **change)).encode())
        self._submit()
        self.assertEqual(self._status(), "invited")
        self._submit(body=agent_store.encode(packet).encode(), expected=200)
        self.assertEqual(self._status(), "submitted")

    def test_signed_application_waits_for_active_workspace(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_assembly SET state='review'")
        self._submit(body=agent_store.encode(self._valid_packet()).encode())
        self.assertEqual(self._status(), "invited")
