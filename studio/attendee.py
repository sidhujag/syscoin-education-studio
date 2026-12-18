"""Loopback transport to the participant container on the Meet host."""
import json

from http.client import HTTPConnection

class Attendee:
    """Only the paired participant service. No redirects, cookies or automatic retries."""
    supports_roster = True
    supports_presentations = True
    def __init__(self, port, token):
        self.port = port
        self.token = token

    def __call__(self, path, body=None, *, timeout=None):
        # Optional chat must not stall caption polling for a full request timeout.
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout or (.5 if path.endswith("/chat_messages") else 4))
        try:
            headers = {"Authorization": "Token " + self.token, "Content-Type": "application/json"}
            conn.request("GET" if body is None else "POST", "/api/v1/bots" + path,
                         None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise RuntimeError(f"Local participant service returned {response.status}")
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise RuntimeError("Unexpected participant response size")
            return json.loads(raw) if raw.strip() else {}
        finally:
            conn.close()
