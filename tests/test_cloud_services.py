"""No network. Real HTTP framing over a synthetic resolver and fake TLS socket."""
from io import BytesIO
import json
import os
import socket
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import cloud_requests, cloud_services as services


KEY = "simulated-connection-credential"
ENV = "STUDIO_CONNECTION_WEATHER_KEY"


def profile():
    def operation(name, **extra):
        return dict(operationId=name, responses={"200": {"description": "OK"}}, **extra)

    body = {"required": True, "content": {"application/json": {"schema": {
        "type": "object", "required": ["count"], "properties": {
            "count": {"type": "integer", "minimum": 1, "maximum": 4},
            "label": {"type": "string", "maxLength": 50},
            "quiet": {"type": "boolean"}}}}}}
    paths = {
        "/stations/{id}": {"get": operation("station", parameters=[
            dict(name="id", required=True, **{"in": "path"}, schema={"type": "string"}),
            {"name": "q", "in": "query", "schema": {"type": "string"}},
            {"name": "units", "in": "query", "schema": {"type": "string", "enum": ["c", "f"]}}])},
        "/internal": {"get": operation("admin")},
        "/current": {"get": operation("current")},
        "/notes": {"post": operation("write", requestBody=body)},
        "/forecast": {"post": operation("compute", requestBody=body)},
    }
    allow = {"current": dict(action="service_read", fields=["state"]),
             "station": dict(action="service_read", fields=["state"]),
             "write": dict(action="service_write", fields=["saved"]),
             "compute": dict(action="service_compute", fields=["value"], max_micros=60, spent_field="cost")}
    return dict(name="weather", root="https://api.example.com/v1", auth="bearer", allow=allow,
                spec=dict(openapi="3.1.1", info=dict(title="Weather", version="1"), paths=paths))


class Connections(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {ENV: KEY}, clear=True))
        self.dns = self.enterContext(patch("socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]))
        self.sock = self.enterContext(patch("socket.socket")).return_value
        self.tls = self.enterContext(patch("ssl.SSLContext.wrap_socket", return_value=self.sock))
        self.config = profile()
        self.deploy()

    def deploy(self):
        os.environ["CLOUD_SERVICE_CONNECTIONS"] = json.dumps([self.config])
        rows = services.targets(None, 0)
        self.targets = {item["action"][8:]: item["target"] for item in rows}

    def reply(self, data, status=200):
        raw = data if type(data) is bytes else json.dumps(data).encode()
        headers = f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n"
        self.sock.makefile.return_value = BytesIO(headers.encode()+raw)

    def wire(self):
        return b"".join(c.args[0] for c in self.sock.sendall.call_args_list)

    def prepare(self, category="read", operation="current", **args):
        return services.prepare(self.targets[category], operation, args)

    def test_read_exact_method_and_path_or_operation_id(self):
        self.assertEqual(set(self.targets), {"read", "write", "compute"})
        info = services.describe(self.targets["read"])
        self.assertEqual([o["operation"] for o in info["operations"]], ["current", "station"])
        plan = self.prepare(operation="station", units="c", id="abc", q="día & cold")
        self.assertEqual(plan, self.prepare(operation="GET /stations/{id}", id="abc", q="día & cold", units="c"))
        self.dns.assert_not_called()
        self.reply(dict(state="ready", hidden=KEY))
        result = services.execute(plan, authorized=lambda: True)
        self.assertEqual((result["outcome"], result["response"], result["spent_micros"]),
                         ("succeeded", {"state": "ready"}, 0))
        self.assertTrue(services.verify(plan, result))
        self.assertFalse(services.verify(self.prepare(), result))
        self.assertFalse(services.verify(plan, dict(result, response={"state": "closed"})))
        self.assertNotIn(KEY, json.dumps([services.catalogue(), info, plan, result]))
        self.assertNotIn("api.example.com", json.dumps(info))
        self.assertIn(b"GET /v1/stations/abc?q=d%C3%ADa+%26+cold&units=c HTTP/1.1", self.wire())
        self.assertIn(b"Authorization: Bearer " + KEY.encode(), self.wire())
        self.sock.connect.assert_called_once_with(("93.184.216.34", 443))
        self.assertEqual(self.tls.call_args.kwargs["server_hostname"], "api.example.com")

    def test_write_typed_body_and_separate_header(self):
        self.config["auth"] = "x-api-key"
        self.deploy()
        plan = self.prepare("write", "write", count=2, quiet=False, label="One")
        self.reply({"saved": True})
        result = services.execute(plan, authorized=lambda: True)
        self.assertTrue(services.verify(plan, result))
        self.assertEqual(result["response"], {"saved": True})
        self.assertIn(b"POST /v1/notes HTTP/1.1", self.wire())
        self.assertIn(b"X-API-Key: " + KEY.encode(), self.wire())
        self.assertEqual(self.wire().split(b"\r\n\r\n")[1], b'{"count":2,"label":"One","quiet":false}')

    def test_paid_actual_cost_and_ambiguity(self):
        plan = self.prepare("compute", "compute", count=3)
        self.assertEqual(plan["max_micros"], 60)
        for reported, expected in [(35, 35), (0, 0), (64, 64), (-1, None), (False, None), (None, None)]:
            self.reply(dict(value=12.3, cost=reported))
            result = services.execute(plan, authorized=lambda: True)
            self.assertTrue(services.verify(plan, result))
            self.assertEqual((result["response"], result["spent_micros"]), ({"value": 12.3}, expected))
        self.sock.makefile.return_value = MagicMock()
        self.sock.makefile.return_value.readline.side_effect = TimeoutError(KEY)
        result = services.execute(plan, authorized=lambda: True)
        self.assertEqual((result["outcome"], result["spent_micros"]), ("unknown", None))
        self.assertNotIn(KEY, str(result))
        self.assertTrue(services.verify(plan, result))
        self.assertEqual(self.wire().count(b"POST "), 7)

    def test_fresh_authorization_before_connect_before_write_and_after_dispatch(self):
        plan = self.prepare("compute", "compute", count=1)
        for allowed in (False, 1, None):
            result = services.execute(plan, authorized=lambda: allowed)
            self.assertFalse(result["dispatched"])
        self.dns.assert_not_called()
        decisions = iter([True, False])
        result = services.execute(plan, authorized=lambda: next(decisions))
        self.assertEqual((result["dispatched"], result["spent_micros"]), (False, 0))
        self.sock.sendall.assert_not_called()
        decisions = iter([True, True, False])
        self.reply({"value": "private", "cost": 43})
        result = services.execute(plan, authorized=lambda: next(decisions))
        self.assertEqual((result["response"], result["spent_micros"]), ({}, 43))
        self.assertTrue(services.verify(plan, result))
        self.assertNotIn("private", str(result))
        self.assertEqual(self.wire().count(b"POST "), 1)

    def test_rotation_and_new_scope_require_new_approval(self):
        plan = self.prepare()
        self.reply({"state": "ready"})
        result = services.execute(plan, authorized=lambda: True)
        os.environ[ENV] = KEY+"2"
        self.assertFalse(services.verify(plan, result))
        self.assertFalse(services.execute(plan, authorized=lambda: True)["dispatched"])
        os.environ[ENV] = KEY
        self.config["allow"]["admin"] = dict(action="service_read", fields=["count"])
        self.deploy()
        self.assertFalse(services.verify(plan, result))
        self.assertFalse(services.execute(plan, authorized=lambda: True)["dispatched"])
        self.assertNotEqual(self.prepare()["version"], plan["version"])
        self.reply({"count": 11})
        added = self.prepare(operation="admin")
        self.assertEqual(services.execute(added, authorized=lambda: True)["response"], {"count": 11})
        os.environ.pop(ENV)
        self.assertEqual(services.catalogue(), {})
        self.assertFalse(services.execute(added, authorized=lambda: True)["dispatched"])
        self.assertEqual(self.wire().count(b"GET "), 2)

    def test_bound_shared_receipt_keeps_charge_after_key_rotation(self):
        plan = self.prepare("compute", "compute", count=1)
        send, check = services.dispatcher(None,"worker",plan,None)
        self.reply({"value":"private result","cost":40})
        self.sock.sendall.side_effect = lambda _:os.environ.__setitem__(ENV,KEY+"-rotated")
        result = send(plan,authorized=lambda:True)
        self.assertEqual((result["dispatched"],result["response"]),(True,{}))
        self.assertTrue(check(plan,result))
        self.assertFalse(services.verify(plan,result))  # Public verification still requires current approval.
        self.assertEqual(cloud_requests._checked(plan,result,check),("withheld",40,result["receipt"],None))
        self.assertEqual(self.wire().count(b"POST "),1)

    def test_bound_dispatch_rechecks_key_before_the_http_write(self):
        plan = self.prepare("compute", "compute", count=1)
        send,check = services.dispatcher(None,"worker",plan,None)
        os.environ[ENV] = KEY+"-rotated"
        result = send(plan,authorized=lambda:True)
        self.assertEqual(cloud_requests._checked(plan,result,check),("held",0,"",None))
        self.dns.assert_not_called()

        os.environ[ENV] = KEY
        send,check = services.dispatcher(None,"worker",plan,None)
        def rotate(*args,**kwargs):
            os.environ.pop(ENV)
            return self.sock
        self.tls.side_effect = rotate
        result = send(plan,authorized=lambda:True)
        self.assertEqual(cloud_requests._checked(plan,result,check),("held",0,"",None))
        self.assertFalse(check(plan,result))
        self.sock.sendall.assert_not_called()

    def test_bound_dispatch_receipt_belongs_to_one_exact_send(self):
        plan = self.prepare("compute", "compute", count=1)
        send,check = services.dispatcher(None,"worker",plan,None)
        other_send,other_check = services.dispatcher(None,"worker",plan,None)
        for changed in (dict(plan,arguments={"count":True}),dict(plan,arguments={"count":1.0}),
                        dict(plan,max_micros=60.0),dict(plan,digest="changed")):
            with self.assertRaises(ValueError):
                send(changed,authorized=lambda:True)
        self.sock.sendall.assert_not_called()
        self.reply({"value":1,"cost":20})
        first = send(plan,authorized=lambda:True)
        self.assertTrue(check(plan,first))
        self.assertFalse(other_check(plan,first))
        self.assertFalse(check(dict(plan,arguments={"count":True}),first))
        for changed in (dict(first,spent_micros=1),dict(first,response={"value":99}),dict(first,receipt="0"*64)):
            self.assertFalse(check(plan,changed))
        with self.assertRaises(ValueError):
            send(plan,authorized=lambda:True)
        self.assertEqual(self.wire().count(b"POST "),1)
        self.reply({"value":2,"cost":30})
        second = other_send(plan,authorized=lambda:True)
        self.assertTrue(other_check(plan,second))
        self.assertFalse(other_check(plan,first))
        self.assertFalse(check(plan,second))
        self.assertEqual(self.wire().count(b"POST "),2)

    def test_stale_plan_and_invalid_args_never_dispatch(self):
        for operation, args in [("admin", {}), ("write", {}), ("GET /stations/foo", {}),
                                ("current", {"headers": {}}), ("station", {}), ("station", {"id": 1}),
                                ("station", {"id": "."}), ("station", {"id": "x#bad"}),
                                ("station", {"id": "a", "q": KEY}), ("station", {"id": "x", "units": "k"})]:
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                self.prepare("read", operation, **args)
        for args in [{}, {"count": 1.0}, {"count": True}, {"count": 5}, {"count": 0},
                     {"count": 1, "label": "https://other.example.com"}, {"count": 1, "quiet": 1},
                     {"count": 2, "label": "a"*51}, {"count": 3, "authorization": KEY}]:
            with self.assertRaises(ValueError):
                self.prepare("write", "write", **args)
        plan = self.prepare("compute", "compute", count=1)
        for change in [dict(max_micros=0), dict(action="service_read"), dict(root="https://wrong.example.com"),
                       dict(arguments={"count": 4}), dict(version="new"), dict(digest="changed")]:
            result = services.execute(dict(plan, **change), authorized=lambda: True)
            self.assertEqual((result["dispatched"], result["spent_micros"], result["receipt"]), (False, 0, ""))
        self.dns.assert_not_called()

    def test_redirect_errors_malformed_and_private_payloads_do_not_escape(self):
        plan = self.prepare()
        cases = [(301, {"state": "redirect"}), (429, {"detail": KEY}), (500, b"down"), (202, {}),
                 (200, {"state": {"nested": 1}}), (200, {"state": KEY}), (200, {"state": "z"*2048}),
                 (200, {"state": "z"*65536}), (200, b'{"state": "first","state":"second"}')]
        for status, value in cases:
            self.reply(value, status)
            result = services.execute(plan, authorized=lambda: True)
            self.assertIn(result["outcome"], ("failed", "unknown"))
            self.assertTrue(services.verify(plan, result))
            self.assertEqual(result["response"], {})
            self.assertNotIn(KEY, str(result))
        self.assertEqual(self.wire().count(b"GET "), len(cases))

    def test_unavailable_profile_and_unsupported_spec_fail_closed(self):
        for bad in [{"root": "http://example.com"}, {"root": "https://user@example.com"},
                    {"root": "https://127.0.0.1"}, {"root": "https://a.example.com/a?b"},
                    {"credential": "REPLACEMENT"}, {"auth": "anonymous"}, {"name": "bad/name"},
                    {"spec": dict(profile()["spec"], servers=[])},
                    {"allow": {"write": dict(action="service_read", fields=["saved"])}},
                    {"allow": {"current": dict(action="service_read", fields=["apiKey"])}}]:
            self.config = dict(profile(), **bad)
            self.deploy()
            self.assertFalse(services.catalogue())
        for raw in ["", "[]", "null", "{}", '[{"name":"good","name":"bad"}]', json.dumps([profile()]*2)]:
            os.environ["CLOUD_SERVICE_CONNECTIONS"] = raw
            self.assertFalse(services.catalogue())
        self.dns.assert_not_called()

    def test_all_dns_answers_must_be_public_and_no_fallback(self):
        plan = self.prepare()
        self.dns.return_value.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)))
        self.assertFalse(services.execute(plan, authorized=lambda: True)["dispatched"])
        self.sock.connect.assert_not_called()
        self.dns.return_value[1] = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 443))
        self.sock.connect.side_effect = OSError(KEY)
        result = services.execute(plan, authorized=lambda: True)
        self.assertFalse(result["dispatched"])
        self.assertNotIn(KEY, str(result))
        self.sock.connect.assert_called_once()
        self.sock.sendall.assert_not_called()

    def test_no_partial_grant_or_collision_with_undeclared_sibling(self):
        paths = self.config["spec"]["paths"]
        paths["/stations/special"] = paths.pop("/internal")
        self.deploy()
        with self.assertRaises(ValueError):
            self.prepare(operation="station", id="special")
        self.assertTrue(self.prepare(operation="station", id="ordinary"))
        paths["/current"]["get"]["parameters"] = [
            {"name": "key", "in": "header", "schema": {"type": "string"}}]
        self.deploy()
        self.assertFalse(services.catalogue())
        self.dns.assert_not_called()

    def test_key_removed_at_tls_or_after_request(self):
        plan = self.prepare("compute", "compute", count=1)
        def drop_at_connect(*args, **kwargs):
            del os.environ[ENV]
            return self.sock
        self.tls.side_effect = drop_at_connect
        self.assertFalse(services.execute(plan, authorized=lambda: True)["dispatched"])
        self.sock.sendall.assert_not_called()
        self.tls.side_effect = None
        os.environ[ENV] = KEY
        self.reply({"value": "withheld", "cost": 40})
        self.sock.sendall.side_effect = lambda data: os.environ.pop(ENV, None)
        result = services.execute(plan, authorized=lambda: True)
        self.assertEqual((result["dispatched"], result["spent_micros"], result["response"]), (True, 40, {}))
        self.assertFalse(services.verify(plan, result))
        self.assertEqual(self.wire().count(b"POST "), 1)
