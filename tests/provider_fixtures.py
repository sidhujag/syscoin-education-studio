"""Synthetic provider response bytes, no model or hosted engine dependency."""
from io import BytesIO
import json

RESULT = {"title": "Checked"}
USAGE = {"input_tokens": 125, "output_tokens": 34}


def response(result=RESULT, **fields):
    return dict({"status": "completed", "usage": USAGE,
                 "output": [{"type": "reasoning", "summary": []},
                            {"type": "message", "role": "assistant", "status": "completed",
                             "content": [{"type": "output_text", "text": json.dumps(result)}]}]},
                **fields)


def reply(value, status=200, **headers):
    stream = BytesIO(value if isinstance(value, bytes) else json.dumps(value).encode())
    stream.status = status
    stream.headers = headers
    return stream
