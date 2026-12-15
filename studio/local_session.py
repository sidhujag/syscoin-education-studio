"""Scoped Studio browser sessions and local owner-approved pairing."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


MANAGER_PATH = "/api/private/manager"
SESSION_COOKIE = "syscoin_manager_session"
PAIRING_COOKIE = "syscoin_manager_pairing"
OWNER_PATH = "/api/private/owner"
OWNER_COOKIE_PATH = "/api/private"
OWNER_SESSION_COOKIE = "syscoin_owner_session"
OWNER_PAIRING_COOKIE = "syscoin_owner_pairing"
SESSION_TTL = 8 * 60 * 60
PAIRING_TTL = 10 * 60
MAX_PAIRINGS = 48
MAX_SESSIONS = 32
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_CODE = re.compile(r"[A-F0-9]{8}\Z")
_SWIFT = "/usr/bin/swift"
_NATIVE_PROMPT = threading.Lock()
_AUTH_PROGRAM = """
import Foundation
import LocalAuthentication
import Dispatch

let context = LAContext()
context.localizedCancelTitle = "Cancel"
context.touchIDAuthenticationAllowableReuseDuration = 0
var error: NSError?
guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else { exit(2) }
let code = CommandLine.arguments.last ?? ""
let section = CommandLine.arguments.dropLast().last ?? "Manager"
let reason = "Unlock the Syscoin Studio \\(section) for the browser showing code \\(code)."
context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { success, _ in
    exit(success ? 0 : 1)
}
dispatchMain()
"""


@dataclass(frozen=True)
class BrowserScope:
    path: str
    cookie_path: str
    session_cookie: str
    pairing_cookie: str
    label: str


MANAGER_SCOPE = BrowserScope(MANAGER_PATH, MANAGER_PATH, SESSION_COOKIE, PAIRING_COOKIE, "Manager")
OWNER_SCOPE = BrowserScope(OWNER_PATH, OWNER_COOKIE_PATH, OWNER_SESSION_COOKIE, OWNER_PAIRING_COOKIE, "Owner Inbox")


class PairingBusy(Exception):
    """A bounded local pairing resource is currently busy."""


class UnlockUnavailable(Exception):
    """This process cannot present a trusted Mac authentication prompt."""


@dataclass
class Pairing:
    origin: str
    code: str
    expires: int
    approved: bool = False


def cookie_value(headers, name):
    values = []
    for header in headers.get_all("Cookie", []):
        for item in header.split(";"):
            key, _, value = item.strip().partition("=")
            if key == name:
                values.append(value)
    return values[0] if len(values) == 1 and _TOKEN.fullmatch(values[0]) else None


def cookie_header(name, token=None, max_age=0, *, path=MANAGER_PATH):
    return ("Set-Cookie", f"{name}={token or ''}; Path={path}; "
            f"Max-Age={max_age}; HttpOnly; SameSite=Strict")


def _key(token):
    return hashlib.sha256(token.encode("ascii")).digest() if token else None


class BrowserSessions:
    def __init__(self, clock=time.time, *, scope=MANAGER_SCOPE):
        self.scope = scope
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions = {}
        self._pairings = {}

    def _prune(self, now):
        self._sessions = {key: value for key, value in self._sessions.items() if value[1] > now}
        self._pairings = {key: value for key, value in self._pairings.items() if value.expires > now}

    def expiry(self, token, origin):
        with self._lock:
            self._prune(int(self._clock()))
            session = self._sessions.get(_key(token))
            return session[1] if session and session[0] == origin else None

    def _pairing_code(self):
        raw = secrets.token_hex(4).upper()
        # Leave different code ranges for the two approval commands.
        prefix = (int(raw[0], 16) & 7) | (8 if self.scope.path == OWNER_PATH else 0)
        return f"{prefix:X}" + raw[1:]

    def pairing(self, token, origin):
        """Return this browser's challenge, creating one if necessary."""
        with self._lock:
            now = int(self._clock())
            self._prune(now)
            pair = self._pairings.get(_key(token))
            if pair and pair.origin == origin:
                return token, pair.code, pair.expires - now
            if len(self._pairings) >= MAX_PAIRINGS:
                raise PairingBusy
            used_codes = {value.code for value in self._pairings.values()}
            code = self._pairing_code()
            while code in used_codes:
                code = self._pairing_code()
            token = secrets.token_urlsafe(32)
            self._pairings[_key(token)] = Pairing(origin, code, now + PAIRING_TTL)
            return token, code, PAIRING_TTL

    def approve(self, code):
        """An existing bearer-authorized owner client may approve a pending code."""
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            return False
        with self._lock:
            self._prune(int(self._clock()))
            for item in self._pairings.values():
                if item.code == code:
                    item.approved = True
                    return True
            return False

    def confirm_on_mac(self, token, origin, code):
        key = _key(token)
        with self._lock:
            self._prune(int(self._clock()))
            item = self._pairings.get(key)
            if not item or item.origin != origin or code != item.code:
                raise ValueError("This pairing request expired. Get the current code and try again.")
            if item.approved:
                return True
            if not _NATIVE_PROMPT.acquire(blocking=False):
                raise PairingBusy
        try:
            success = native_confirmation(code) if self.scope is MANAGER_SCOPE else native_confirmation(code, self.scope)
        finally:
            _NATIVE_PROMPT.release()
        if not success:
            return False
        with self._lock:
            self._prune(int(self._clock()))
            current = self._pairings.get(key)
            if current is not item:
                raise ValueError("This pairing request expired. Get the current code and try again.")
            item.approved = True
        return True

    def _issue(self, origin, now):
        if len(self._sessions) >= MAX_SESSIONS:
            oldest = min(self._sessions, key=lambda key: self._sessions[key][1])
            del self._sessions[oldest]
        token = secrets.token_urlsafe(32)
        expiry = now + SESSION_TTL
        self._sessions[_key(token)] = (origin, expiry)
        return token, expiry

    def claim(self, pairing_token, origin):
        with self._lock:
            now = int(self._clock())
            self._prune(now)
            key = _key(pairing_token)
            item = self._pairings.get(key)
            if item and item.origin == origin and item.approved:
                del self._pairings[key]
                return self._issue(origin, now)
            return None

    def issue(self, origin, session_token=None, pairing_token=None):
        """Exchange an existing authenticated launcher bearer for a browser session."""
        with self._lock:
            now = int(self._clock())
            self._prune(now)
            self._discard(origin, session_token, pairing_token)
            return self._issue(origin, now)

    def _discard(self, origin, session_token, pairing_token):
        key = _key(session_token)
        if key in self._sessions and self._sessions[key][0] == origin:
            del self._sessions[key]
        key = _key(pairing_token)
        if key in self._pairings and self._pairings[key].origin == origin:
            del self._pairings[key]

    def revoke(self, origin, session_token, pairing_token):
        with self._lock:
            self._discard(origin, session_token, pairing_token)


ManagerSessions = BrowserSessions


def can_unlock():
    return sys.platform == "darwin" and os.access(_SWIFT, os.X_OK)


def native_confirmation(code, scope=MANAGER_SCOPE):
    if not can_unlock():
        raise UnlockUnavailable
    try:
        with tempfile.TemporaryDirectory(prefix="studio-mac-unlock-") as scratch:
            result = subprocess.run([_SWIFT, "-e", _AUTH_PROGRAM, scope.label, code],
                                    env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                                         "TMPDIR": scratch, "CLANG_MODULE_CACHE_PATH": scratch,
                                         "SWIFT_MODULECACHE_PATH": scratch},
                                    cwd=scratch, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UnlockUnavailable from exc
    if result.returncode not in (0, 1):
        raise UnlockUnavailable
    return result.returncode == 0


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    from . import credentials, owner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("approve",))
    parser.add_argument("code", help="Non-secret pairing code shown in the locked browser.")
    parser.add_argument("--owner", action="store_true", help="Approve pairing for Owner Inbox and private review.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", type=Path)
    args = parser.parse_args()
    code = args.code.strip().upper()
    if not _CODE.fullmatch(code) or not 1 <= args.port <= 65535:
        parser.error("Use the current eight-character browser pairing code and a valid local port.")
    scope = OWNER_SCOPE if args.owner else MANAGER_SCOPE
    if args.data is None:
        args.data = credentials.default_data()
    credential = "owner.token" if args.owner else "manager-client.token"
    if not (args.data / credential).is_file():
        parser.exit(1, f"The local {scope.label} credential is unavailable. Start the Studio and check its data directory.\n")
    bearer = owner.token(args.data) if args.owner else owner.manager_token(args.data)
    request = Request(f"http://127.0.0.1:{args.port}{scope.path}/approve", method="POST",
                      data=json.dumps({"code": code}).encode(),
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + bearer})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=5) as response:
            approved = json.loads(response.read(4_096)).get("approved") is True
    except (OSError, URLError, ValueError, AttributeError):
        approved = False
    if not approved:
        parser.exit(1, f"No matching browser pairing was approved. Refresh the locked {scope.label} to get its current code.\n")
    print("Approved. Return to the browser displaying that code.")


if __name__ == "__main__":
    main()
