"""Real local image receipts; synthetic provider PNGs, no network or shared database."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import os
import struct
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase
from unittest.mock import MagicMock, patch

try:
    from PIL import Image, PngImagePlugin
except ImportError:
    raise SkipTest("Requires the optional PNG codec") from None

from studio import agent_image, agent_inference as ai, agent_local
from studio.agent import Agent


ROUTE = "openai:opacity-fixture"
SIZE = "1024x768"
PIXEL = (17, 31, 53)
PROFILE = dict(route=ROUTE, model="gpt-image-2.6-flare", size=SIZE,
               quality="medium", reserve_micros=50000, input_rate=5000, output_rate=30000)


def png(mode="RGB", color=PIXEL, *, pixel=None, transparent=None, size=(1024, 768)):
    with Image.new(mode, size, color) as picture, BytesIO() as data:
        if pixel is not None:
            picture.putpixel((0, 0), pixel)
        picture.save(data, format="PNG", **({"transparency": transparent} if transparent is not None else {}))
        return data.getvalue()


def png16(color, *, pixel=None, transparent=None):
    """True 16-bit samples; Pillow's RGB encoder would silently make them 8-bit."""
    w, h = 1024, 768
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    def sample(values):
        return struct.pack(">" + "H" * len(values), *values)
    color_type = 2 if len(color) == 3 else 6
    header = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, color_type, 0, 0, 0))
    key = chunk(b"tRNS", sample(transparent)) if transparent is not None else b""
    row = b"\0" + sample(color) * w
    first = row if pixel is None else b"\0" + sample(pixel) + sample(color) * (w - 1)
    return (b"\x89PNG\r\n\x1a\n" + header + key + chunk(b"IDAT", zlib.compress(first + row * (h - 1)))
            + chunk(b"IEND", b""))


class ImageOpacity(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only")))
        root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(root / "worker", "Reader")
        self.enterContext(patch.dict(os.environ, IMAGE_OPACITY_KEY="synthetic-fixture-only",
                                     AGENT_IMAGE_GENERATION=json.dumps([PROFILE]),
                                     AGENT_IMAGE_EDIT=json.dumps([dict(PROFILE, image_input_rate=8000)])))
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=ROUTE, payer="personal", key_env="IMAGE_OPACITY_KEY",
                     private=True, budget_micros=100000, calls=4, input_rate=1000, output_rate=1000,
                     tools=["image_generation", "image_edit"])

    def invoke(self, raw, operation, *, source=None):
        agent = Agent(self.agent.path)
        action = "image_edit" if source else "image_generation"
        capability = next(c for c in agent.images.discover() if c.get("action", "image_generation") == action)
        usage = dict(input_tokens=120, output_tokens=700)
        if source:
            usage["input_tokens_details"] = dict(image_tokens=100, text_tokens=20)
        connection = MagicMock()
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.getheader.side_effect = lambda name, default="": {"Content-Type": "application/json",
                                                                  "Content-Encoding": "identity"}.get(name, default)
        response.read.return_value = json.dumps(dict(model=PROFILE["model"], size=SIZE, output_format="png",
                                                     background="opaque", data=[dict(b64_json=b64encode(raw).decode())],
                                                     usage=usage)).encode()

        def run():
            tools = Agent(self.agent.path).images
            options = dict(operation=operation, objective="picture", capability=capability)
            return (tools.edit("Change the color.", source=source, **options) if source else
                    tools.generate("Draw an abstract color field.", **options))

        with patch("http.client.HTTPSConnection", return_value=connection):
            receipt = run()
            self.assertEqual(run(), receipt)
        connection.request.assert_called_once()
        response.read.assert_called_once_with(agent_image._REPLY + 1)
        args, kwargs = connection.request.call_args
        body = json.loads(kwargs["body"])
        self.assertEqual(body["background"], "opaque")
        self.assertEqual(args, ("POST", "/v1/images/edits" if source else "/v1/images/generations"))
        self.assertEqual(receipt["tokens"], dict(input_tokens=120, output_tokens=700))
        self.assertEqual(receipt["estimate_micros"], 21900 if source else 21600)
        self.assertIsNone(receipt["cost_micros"])
        return receipt, body

    def exercise(self, raw, alpha, expected, *, expected_pixel=PIXEL):
        with Image.open(BytesIO(raw)) as picture:
            self.assertEqual(picture.convert("RGBA").getchannel("A").getextrema(), alpha)
        receipt, _ = self.invoke(raw, "generation")
        self.assertEqual(receipt["state"], expected)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_image_assets").fetchone()[0],
                             int(expected == "completed"))
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (1, 50000, 0))
        if expected == "completed":
            result = self.agent.images.read(receipt)
            self.assertEqual(sha256(result).hexdigest(), receipt["text"])
            with Image.open(BytesIO(result)) as picture:
                self.assertEqual((picture.mode, picture.info, picture.getpixel((0, 0))), ("RGB", {}, expected_pixel))
        else:
            self.assertEqual(receipt["reason"], "The image response did not match the approved format.")
            self.assertEqual(receipt["text"], "")
            with self.assertRaises(ValueError):
                self.agent.images.read(receipt)

    def test_entirely_transparent_rgb(self):
        self.exercise(png(transparent=PIXEL), (0, 0), "failed")

    def test_one_transparent_rgb_pixel(self):
        self.exercise(png(pixel=(1, 2, 3), transparent=(1, 2, 3)), (0, 255), "failed")

    def test_unused_rgb_transparency_marker_preserves_opaque_pixels(self):
        self.exercise(png(transparent=(1, 2, 3)), (255, 255), "completed")

    def test_normal_opaque_rgb(self):
        self.exercise(png(), (255, 255), "completed")

    def test_normal_opaque_rgba(self):
        self.exercise(png("RGBA", (*PIXEL, 255)), (255, 255), "completed")

    def test_nonopaque_rgba_remains_rejected(self):
        self.exercise(png("RGBA", (*PIXEL, 255), pixel=(*PIXEL, 0)), (0, 255), "failed")

    def test_paid_edit_rejects_transparent_result_without_losing_original(self):
        original, _ = self.invoke(png(), "original")
        self.assertEqual(original["state"], "completed")
        source = self.agent.images.asset_source(original)
        saved = self.agent.images.read(original)
        edited, body = self.invoke(png(pixel=(1, 2, 3), transparent=(1, 2, 3)), "edit", source=source)
        self.assertEqual(edited["state"], "failed")
        self.assertEqual(edited["reason"], "The image response did not match the approved format.")
        self.assertEqual(body["images"], [{"image_url": "data:image/png;base64," + b64encode(saved).decode()}])
        with self.assertRaises(ValueError):
            self.agent.images.read(edited)
        self.assertEqual(self.agent.images.read(original), saved)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_image_assets").fetchone()[0], 1)
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (2, 100000, 0))

    def test_other_modes_still_rejected_and_bounds_precede_pixel_decode(self):
        for mode, color, transparent in (("P", 0, None), ("P", 0, 0), ("L", 10, None),
                                         ("L", 10, 10), ("LA", (10, 255), None), ("LA", (10, 0), None)):
            with self.subTest(mode=mode, color=color, transparent=transparent), self.assertRaises(ValueError):
                agent_image._normalize(png(mode, color, transparent=transparent), SIZE)
        wrong_size = png(size=(1152, 1152))
        self.assertIsNotNone(agent_image._decoder())  # warm the codec proof, not the result
        with patch.object(Image, "open", wraps=Image.open) as opened:
            with self.assertRaises(ValueError):
                agent_image._normalize(b"x" * (agent_image._LIMIT + 1), SIZE)
            opened.assert_not_called()
        with patch.object(PngImagePlugin.PngImageFile, "load", side_effect=AssertionError("Wrong-size decode")):
            with self.assertRaises(ValueError):
                agent_image._normalize(wrong_size, SIZE)
        with self.assertRaises(ValueError):
            agent_image._normalize(png(transparent=PIXEL, size=(1152, 1152)), "1152x1152")

    def test_plain_rgb16_preserves_existing_normalization(self):
        rgb = (0x1234, 0x5678, 0x9abc)
        raw = png16(rgb)
        self.assertEqual(raw[24], 16)
        self.exercise(raw, (255, 255), "completed", expected_pixel=tuple(value >> 8 for value in rgb))

    def test_rgb16_matching_transparency_key_cannot_be_verified_after_downsampling(self):
        rgb = (0x1234, 0x5678, 0x9abc)
        raw = png16(rgb, transparent=rgb)
        self.assertEqual(raw[24], 16)
        # Every true source pixel is transparent. Pillow's 8-bit conversion
        # loses the color-key match and incorrectly appears fully opaque.
        self.exercise(raw, (255, 255), "failed")

    def test_rgb16_unused_transparency_key_with_same_high_byte_is_ambiguous(self):
        rgb = (0x1234, 0x5678, 0x9abc)
        raw = png16(rgb, transparent=(0x1235, rgb[1], rgb[2]))
        self.assertEqual(raw[24], 16)
        self.exercise(raw, (255, 255), "failed")

    def test_rgb16_low_sample_matching_transparency_key(self):
        rgb = (1, 2, 3)
        raw = png16(rgb, transparent=rgb)
        self.assertEqual(raw[24], 16)
        self.exercise(raw, (255, 255), "failed")

    def test_rgba16_near_opaque_alpha_cannot_be_verified_after_downsampling(self):
        raw = png16((0x1234, 0x5678, 0x9abc, 65534))
        self.assertEqual(raw[24], 16)
        # 65534 is nonopaque even though it becomes 255 in the decoded RGBA.
        self.exercise(raw, (255, 255), "failed")

    def test_rgba16_fully_opaque_alpha_cannot_be_proven_by_8_bit_decoder(self):
        raw = png16((0x1234, 0x5678, 0x9abc, 65535))
        self.assertEqual(raw[24], 16)
        self.exercise(raw, (255, 255), "failed")

    def test_paid_edit_rejects_rgb16_transparency_and_keeps_original(self):
        original, _ = self.invoke(png(), "original")
        source = self.agent.images.asset_source(original)
        saved = self.agent.images.read(original)
        rgb = (0x1234, 0x5678, 0x9abc)
        other = (0x8734, 0x9878, 0xabcd)
        raw = png16(rgb, pixel=other, transparent=other)
        self.assertEqual(raw[24], 16)
        edited, body = self.invoke(raw, "edit", source=source)
        self.assertEqual(edited["state"], "failed")
        self.assertEqual(edited["reason"], "The image response did not match the approved format.")
        self.assertEqual(body["images"], [{"image_url": "data:image/png;base64," + b64encode(saved).decode()}])
        self.assertEqual(self.agent.images.read(original), saved)
        with self.assertRaises(ValueError):
            self.agent.images.read(edited)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_image_assets").fetchone()[0], 1)
            self.assertEqual(tuple(ai._window(db, "personal", agent_local.now())), (2, 100000, 0))

    def test_obviously_nonopaque_rgba16_still_rejected(self):
        for alpha in (0, 32768, 65280):
            with self.subTest(alpha=alpha), self.assertRaises(ValueError):
                agent_image._normalize(png16((0x1234, 0x5678, 0x9abc, alpha)), SIZE)
