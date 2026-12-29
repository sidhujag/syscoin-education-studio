"""Canonical opaque PNG assets. No remote URLs, metadata, animation or image decoding hooks."""
from hashlib import sha256
import struct
import zlib

SIDE = 1152
LIMIT = 4_500_000
CHUNK = 18 * 1024
_SIG = b"\x89PNG\r\n\x1a\n"


def check(raw):
    """Validate a single bounded 8-bit RGB PNG and return its exact byte identity."""
    if type(raw) is not bytes or not 0 < len(raw) <= LIMIT or not raw.startswith(_SIG):
        raise ValueError("Choose a prepared 1152×1152 opaque RGB PNG.")
    size = 0
    stream = bytearray()
    pos, chunks = len(_SIG), 0
    while pos + 12 <= len(raw):
        length = int.from_bytes(raw[pos:pos+4], "big")
        end = pos + 12 + length
        if end > len(raw) or chunks >= 4096:
            break
        kind, body = raw[pos+4:pos+8], raw[pos+8:end-4]
        if zlib.crc32(kind + body) != int.from_bytes(raw[end-4:end], "big"):
            break
        if not chunks:
            if kind != b"IHDR" or body != struct.pack(">IIBBBBB", SIDE, SIDE, 8, 2, 0, 0, 0):
                break
            size = SIDE * 3 + 1
        elif kind == b"IDAT":
            stream.extend(body)
        elif kind == b"IEND" and not body and end == len(raw) and stream:
            try:
                decoder = zlib.decompressobj()
                image = decoder.decompress(stream, SIDE * size + 1)
                if (decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail
                        and len(image) == SIDE * size and all(b <= 4 for b in image[::size])):
                    return sha256(raw).hexdigest()
            except zlib.error:
                pass
            break
        else:
            break
        pos, chunks = end, chunks + 1
    raise ValueError("Use a static opaque RGB PNG without metadata, exactly 1152×1152.")

def require_opaque(picture,raw):
    """Check opacity of a bounded, loaded RGB/RGBA PNG or WebP raster."""
    # RGB PNGs can also encode transparent pixels via a tRNS chunk.
    if picture.mode=="RGBA" or "transparency" in picture.info:
        # Pillow reduces 16-bit PNG samples to 8 bits. Neither a color-key
        # comparison nor alpha extrema prove opacity after that reduction.
        # WebP has only 8-bit samples; PNG needs its exact IHDR depth.
        if picture.format!="WEBP" and (raw[8:16]!=b"\0\0\0\rIHDR" or raw[24]!=8):
            raise ValueError("Expected verifiably opaque image.")
        rgba=picture if picture.mode=="RGBA" else picture.convert("RGBA")
        if rgba.getchannel("A").getextrema()!=(255,255):
            raise ValueError("Expected opaque image.")
