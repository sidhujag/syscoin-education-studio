"""Read the Codex subscription quota through the app-server account endpoint."""

from collections.abc import Mapping
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time


_TIMEOUT = 8.0
_MAX_FRAME = 128 * 1024
_MAX_MESSAGES = 64
_ARGS = (
    "--no-daemon", "app-server", "--listen", "stdio://",
    "--disable", "hooks", "--disable", "plugins", "--disable", "apps",
    "--disable", "respect_system_proxy", "--disable", "system_proxy_fallback",
    "-c", "notify=[]", "-c", "mcp_servers={}",
    "-c", "analytics.enabled=false", "-c", 'model_provider="openai"',
    "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
    "-c", 'openai_base_url="https://api.openai.com/v1"',
)
_ENV_NAMES = frozenset({
    "PATH", "HOME", "CODEX_HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL",
    "SystemRoot", "SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP",
})


def read_windows(binary, env: Mapping[str, str]) -> list[dict[str, int | float]]:
    """Return Codex windows, or [] on unavailable quota. Never start a model turn."""
    executable = os.fspath(binary)
    if os.path.dirname(executable):
        executable = os.path.abspath(executable)
    environment = {key: value for key, value in env.items() if key in _ENV_NAMES}
    if environment.get("CODEX_HOME"):
        environment["CODEX_HOME"] = os.path.abspath(environment["CODEX_HOME"])
    try:
        # The CLI shares its saved login with the app-server. Run outside the
        # project, and never initialize a thread or load any skills on purpose.
        with tempfile.TemporaryDirectory(prefix="studio-codex-quota-") as cwd:
            return _windows(_read_account(executable, environment, Path(cwd)))
    except (OSError, ValueError, queue.Empty, subprocess.SubprocessError):
        return []


def _read_account(executable, environment, cwd):
    deadline = time.monotonic() + _TIMEOUT
    # A separate SQLite home causes the signed-in macOS app-server to hang
    # before initialization. Keep its state directory and isolate only logs.
    log_dir = "log_dir=" + json.dumps(str(cwd))
    with subprocess.Popen(
        [executable, *_ARGS, "-c", log_dir], cwd=cwd, env=environment,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as process:
        messages = queue.Queue()
        reader = threading.Thread(target=_read_messages, args=(process.stdout, messages), daemon=True)
        reader.start()
        try:
            _send(process.stdin, {
                "id": 1, "method": "initialize", "params": {
                    "clientInfo": {
                        "name": "syscoin_education_studio",
                        "title": "Syscoin Education Studio",
                        "version": "1.0.0",
                    },
                },
            })
            if _result(messages, 1, deadline) is None:
                return None
            _send(process.stdin, {"method": "initialized"})
            _send(process.stdin, {"id": 2, "method": "account/rateLimits/read"})
            return _result(messages, 2, deadline)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            reader.join(0.5)


def _send(stream, message):
    stream.write(json.dumps(message).encode("utf-8") + b"\n")
    stream.flush()


def _read_messages(stream, messages):
    try:
        for _ in range(_MAX_MESSAGES):
            frame = stream.readline(_MAX_FRAME + 1)
            if not frame or len(frame) > _MAX_FRAME:
                break
            message = json.loads(frame)
            if isinstance(message, dict):
                messages.put(message)
    except (OSError, ValueError, RecursionError):
        pass
    finally:
        messages.put(None)


def _result(messages, request_id, deadline):
    while (remaining := deadline - time.monotonic()) > 0:
        message = messages.get(timeout=remaining)
        if message is None:
            return None
        if message.get("id") == request_id and "method" not in message:
            value = message.get("result")
            return value if isinstance(value, dict) else None
    return None


def _windows(account):
    if not isinstance(account, dict):
        return []
    buckets = account.get("rateLimitsByLimitId")
    if isinstance(buckets, dict):
        codex = buckets.get("codex")
    elif buckets is None:
        codex = account.get("rateLimits")
    else:
        return []
    if not isinstance(codex, dict) or codex.get("limitId") not in (None, "codex"):
        return []
    reached = codex.get("rateLimitReachedType")
    spend_control = codex.get("spendControlReached")
    if reached is not None and (not isinstance(reached, str) or not reached.strip()):
        return []
    if spend_control is not None and type(spend_control) is not bool:
        return []
    result = []
    for slot in ("primary", "secondary"):
        window = codex.get(slot)
        if window is None:
            continue
        if not isinstance(window, dict):
            return []
        minutes = window.get("windowDurationMins")
        used = window.get("usedPercent")
        resets = window.get("resetsAt")
        if type(minutes) is not int or minutes <= 0:
            return []
        if type(used) not in (int, float) or not 0 <= used <= 2_147_483_647:
            return []
        if type(resets) is not int or resets <= 0:
            return []
        result.append({
            "minutes": minutes,
            "used_percent": 100 if reached or spend_control else min(100, used),
            "resets_at": resets,
        })
    return result
