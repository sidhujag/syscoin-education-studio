"""An optional sealed list of operator accounts for a personal worker."""
import base64
import json
import os
from pathlib import Path
import re
import sys


def validate(accounts):
    if (not isinstance(accounts, (list, tuple)) or not accounts
            or not all(isinstance(a, str) and re.fullmatch(r"[!-~]{16,1024}", a) for a in accounts)
            or len(accounts) != len(set(accounts))):
        raise ValueError("Supply distinct provider credentials, one per account.")
    return tuple(accounts)


def _box(provider):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    root = base64.b64decode(os.environ.get("AGENT_KEY", ""), altchars=b"-_", validate=True)
    if len(root) != 32 or provider not in ("openai", "anthropic"):
        raise ValueError("Check the personal worker key and provider.")
    info = b"studio/operator/model-accounts/v1/" + provider.encode("ascii")
    key = HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(root)
    return Fernet(base64.urlsafe_b64encode(key))


def load(provider, filename):
    from cryptography.fernet import InvalidToken
    if not isinstance(filename, str) or not Path(filename).is_absolute():
        raise ValueError("Choose an absolute operator file path.")
    with open(filename, "rb") as handle:
        token = handle.read(131073)
    if len(token) > 131072:
        raise ValueError("Account file exceeds the size limit.")
    try:
        return validate(json.loads(_box(provider).decrypt(token)))
    except InvalidToken:
        raise ValueError("Check the sealed account file.") from None


def seal(args):
    """Read a pipe only. The encrypted result goes to a host-owned file."""
    if len(args) != 1 or sys.stdin.isatty() or sys.stdout.isatty():
        return 2
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            return 2
        accounts = validate(raw.decode("ascii").splitlines())
        data = json.dumps(accounts, separators=(",", ":")).encode("ascii")
        token = _box(args[0]).encrypt(data)
        if len(token) > 131072:
            return 2
        sys.stdout.buffer.write(token)
        return 0
    except (ValueError, OSError, ImportError):
        return 2


if __name__ == "__main__":
    sys.exit(seal(sys.argv[1:]))
