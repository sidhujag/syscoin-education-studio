"""Attachment and presentation formats shared by Studio and a worker."""
from base64 import b64decode, b64encode
from dataclasses import dataclass
import re

MAX_PREVIEW = 48 * 1024
MAX_MESSAGE = 24 * 1024 * 1024
MAX_FILES = 4
_UNEXPECTED_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7]")


@dataclass(frozen=True)
class Preview:
    event: int
    slot: int
    mime: str
    jpeg: bytes
    withheld: bool = False

    def content(self):
        if self.withheld:
            return [dict(type="input_text",text=f"Original recording on message {self.event} unavailable. "
                         "No preview was substituted. Say that you could not inspect it.")]
        if self.mime.startswith("audio/"):
            return [dict(type="input_text",text=f"Audio attachment on message {self.event}. "
                         "You can hear it only if an input_audio part is supplied.")]
        kind = "Video stills (no audio)" if self.mime.startswith("video/") else "Image preview"
        return [{"type":"input_text","text":f"{kind} from message {self.event}, attachment {self.slot+1}"},
                {"type":"input_image","image_url":"data:image/jpeg;base64,"+b64encode(self.jpeg).decode("ascii")}]


@dataclass(frozen=True)
class PublicVisual:
    """An explicitly shared public image, not an owner's message attachment."""
    source: str
    jpeg: bytes

    def content(self):
        return [{"type":"input_text","text":"Shared appearance image " + self.source},
                {"type":"input_image","image_url":"data:image/jpeg;base64,"+b64encode(self.jpeg).decode("ascii")}]


def _valid(mime, raw):
    if mime=="image/jpeg":
        return raw.startswith(b"\xff\xd8\xff")
    if mime=="image/png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if mime=="image/gif":
        return raw.startswith((b"GIF87a",b"GIF89a"))
    if mime=="image/webp":
        return raw[:4]==b"RIFF" and raw[8:12]==b"WEBP"
    if mime=="audio/wav":
        return raw[:4]==b"RIFF" and raw[8:12]==b"WAVE"
    if mime=="audio/mpeg":
        return raw.startswith(b"ID3") or len(raw)>1 and raw[0]==255 and raw[1]&224==224
    if mime=="audio/ogg":
        return raw.startswith(b"OggS")
    if mime=="audio/mp4":
        return raw[4:8]==b"ftyp"
    if mime in ("video/webm","audio/webm"):
        return raw.startswith(b"\x1aE\xdf\xa3")
    return mime in ("video/mp4","video/quicktime") and raw[4:8]==b"ftyp"


def _jpeg(encoded):
    """Check the bounded, single-scan 1280x720 canvas JPEG envelope without rendering it."""
    if not isinstance(encoded,str) or not encoded.isascii():
        return False
    raw=b64decode(encoded,validate=True)
    if not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        return False
    pos=2
    seen=set()
    for _ in range(64):
        if pos+4>=len(raw) or raw[pos]!=255:
            return False
        marker=raw[pos+1]
        size=int.from_bytes(raw[pos+2:pos+4],"big")
        end=pos+2+size
        if size<2 or end>len(raw)-2:
            return False
        if marker==0xc0:
            # Baseline, eight-bit colour at exactly the requested resolution.
            if marker in seen or size!=17 or raw[pos+4:pos+10]!=b"\x08\x02\xd0\x05\x00\x03":
                return False
        elif marker==0xda:
            return (size==12 and raw[pos+4]==3 and {0xc0,0xdb,0xc4}<=seen
                    and len(raw)-2-end>=3600 and not _UNEXPECTED_MARKER.search(raw,end,len(raw)-2))
        elif marker not in (0xc4,0xdb,0xdd,0xe0,0xe2):
            return False
        seen.add(marker)
        pos=end
    return False
