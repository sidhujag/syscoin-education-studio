"""Called inside the participant container. No microphone or meeting is used."""
import re
import sys

from websockets.sync.client import connect

path = sys.stdin.readline(96).strip()
if not re.fullmatch(r"/studio-audio/[A-Za-z0-9_-]{43}", path):
    raise SystemExit(1)
with connect("wss://studio-voice.internal:8443" + path, open_timeout=4, close_timeout=1) as connection:
    connection.send("studio-probe")
    if connection.recv(timeout=4) != "studio-ready":
        raise SystemExit(1)
