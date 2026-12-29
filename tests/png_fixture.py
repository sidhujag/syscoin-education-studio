"""Synthetic opaque PNGs for local image tests without a Studio workspace."""
import struct
import zlib

from studio import appearance_bytes as image


def chunk(kind, body):
    return struct.pack(">I",len(body))+kind+body+struct.pack(">I",zlib.crc32(kind+body))


def png(rgb):
    return (b"\x89PNG\r\n\x1a\n"
            +chunk(b"IHDR",struct.pack(">IIBBBBB",image.SIDE,image.SIDE,8,2,0,0,0))
            +chunk(b"IDAT",zlib.compress((b"\0"+bytes(rgb)*image.SIDE)*image.SIDE))
            +chunk(b"IEND",b""))
