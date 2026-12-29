"""Check actual provider source pixels, signed worker receipts and the original charge offline."""
from base64 import b64encode
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import time
from unittest import SkipTest, TestCase
from unittest.mock import patch
import zlib

try:
    from PIL import Image, features
except ImportError:
    raise SkipTest("Requires the optional image codec") from None
try:
    import httpx2 as http
except ImportError:
    try:
        import httpx as http
    except ImportError:
        raise SkipTest("Requires the optional HTTP test transport") from None

from studio import agent_anam_account as account, agent_anam_provision as provision
from studio import agent_appearance, agent_arrival as wire, agent_cloud, appearance_bytes, client_live
from studio.agent import Agent
from studio.agent_store import digest


RGB = (10, 20, 30)
SIDE = appearance_bytes.SIDE
ORG, HOST, KEY = "fixture-org", "images.example.invalid", "synthetic-renderer-key"
AVATAR = "071b0286-4cce-4808-bee2-e642f1062de3"
VOICE, MODEL = "fixture-voice", "cara-4.1-express"
NAME, REF = "Studio-" + "a" * 64, "b" * 32


def png(depth=8, color=RGB, *, pixel=None, transparent=None):
    """True 8/16-bit samples with optional actual PNG color key."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    def sample(values):
        return struct.pack(">" + ("B" if depth == 8 else "H") * len(values), *values)
    row = b"\0" + sample(color) * SIDE
    first = row if pixel is None else b"\0" + sample(pixel) + sample(color) * (SIDE - 1)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIDE, SIDE, depth,
            2 if len(color) == 3 else 6, 0, 0, 0)) +
            (chunk(b"tRNS",struct.pack(">HHH",*transparent)) if transparent is not None else b"") +
            chunk(b"IDAT", zlib.compress(first + row * (SIDE - 1))) + chunk(b"IEND", b""))


class Source:
    def __init__(self, test, raw):
        self.test, self.raw, self.body = test, raw, raw
        self.mime = "image/png"
        self.requests = []

    def factory(self, **kwargs):
        return http.Client(transport=http.MockTransport(self.send), **kwargs)

    def send(self, request):
        self.requests.append((request.method, request.url.host))
        if request.url.host == "api.anam.ai":
            self.test.assertEqual(request.headers["Authorization"], "Bearer " + KEY)
            if request.method == "POST":
                self.test.assertEqual(request.url.path, "/v1/avatars")
                self.test.assertIn(self.raw, request.read())
                self.test.assertIn(NAME.encode(), request.read())
                status = 201
            else:
                self.test.assertEqual(request.url.path, "/v1/avatars/" + AVATAR)
                status = 200
            row = dict(id=AVATAR, displayName=NAME, createdByOrganizationId=ORG,
                       availableVersions=[MODEL], sourceImageUrl="https://" + HOST + "/source",
                       landscapeImageUrl="https://" + HOST + "/landscape")
            return http.Response(status, headers={"Content-Type": "application/json"},
                                 stream=http.ByteStream(json.dumps(row).encode()))
        self.test.assertEqual((request.method, request.url.host, request.url.path), ("GET", HOST, "/source"))
        self.test.assertNotIn("Authorization", request.headers)
        return http.Response(200, headers={"Content-Type": self.mime}, stream=http.ByteStream(self.body))


class RendererSource(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only")))
        self.raw = png()
        self.checksum = appearance_bytes.check(self.raw)
        self.source = Source(self, self.raw)
        self.expected = provision.pixels(self.raw)

    def inspect(self, body, *, mime="image/png"):
        self.source.body, self.source.mime = body, mime
        self.source.requests.clear()
        adapter = provision.Provider(KEY, [HOST], before_send=lambda: None, factory=self.source.factory)
        try:
            result = adapter.inspect(NAME, dict(organization=ORG, avatar_model=MODEL), AVATAR, self.expected)
        except ValueError:
            result = ("held", AVATAR, "")
        self.assertEqual(self.source.requests, [("GET", "api.anam.ai"), ("GET", HOST)])
        return result

    def test_png_source_identity_requires_original_opacity(self):
        high = tuple(v * 257 for v in RGB)
        for label, raw, ready in (
            ("canonical", self.raw, True),
            ("opaque RGBA8", png(color=(*RGB,255)), True),
            ("unused RGB8 color key", png(transparent=(1,2,3)), True),
            ("plain RGB16", png(16, high), True),
            ("entire RGB8 color key", png(transparent=RGB), False),
            ("RGB16 matching color key", png(16, high, transparent=high), False),
            ("unverifiable RGB16 unused color key", png(16, high, transparent=(high[0]+1,*high[1:])), False),
            ("RGBA16 alpha 65534", png(16, (*high,65534)), False),
            ("unverifiable RGBA16 full alpha", png(16, (*high,65535)), False),
            ("RGBA8 alpha 254", png(color=(*RGB,254)), False),
            ("different opaque pixels", png(color=(10,20,31)), False),
        ):
            with self.subTest(label=label):
                result = self.inspect(raw)
                self.assertEqual(result == ("ready",AVATAR,self.expected),ready)

    def test_one_rgb_transparent_pixel_cannot_match_the_approved_raster(self):
        other = (11,22,33)
        self.expected = provision.pixels(png(pixel=other))
        self.assertEqual(self.inspect(png(pixel=other)),("ready",AVATAR,self.expected))
        self.assertNotEqual(self.inspect(png(pixel=other,transparent=other)),
                            ("ready",AVATAR,self.expected))

    def test_lossless_webp_keeps_owned_source_check_and_alpha(self):
        if not features.check("webp"):
            self.skipTest("Requires the optional WebP codec")
        for color, mode, ready in ((RGB,"RGB",True), ((*RGB,255),"RGBA",True),
                                   ((*RGB,254),"RGBA",False), ((10,20,31),"RGB",False)):
            with self.subTest(color=color), Image.new(mode,(SIDE,SIDE),color) as picture, BytesIO() as data:
                picture.save(data,format="WEBP",lossless=True,exact=True)
                self.assertEqual(self.inspect(data.getvalue(),mime="image/webp") ==
                                 ("ready",AVATAR,self.expected),ready)

    def test_signed_original_charge_stays_pending_without_installing_transparent_source(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        agent = Agent.create(root / "worker", "Fixture")
        signer = wire.Ed25519PrivateKey.generate()
        workspace = wire._public(signer)
        with agent.store(write=True) as db:
            device = wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,id=1,state='placed',member='worker'
                       WHERE singleton=1""",(workspace,REF))
        policy = dict(id="renderer-fixture", operator=device, organization=ORG, scope="worker",
                      voices=[VOICE], models=[MODEL], limit=1, expires=int(time.time())+3600)
        # Existing test fixture pattern: synthetic secret only; bypass the
        # production sealed-storage type check, not the renderer grant.
        with patch.object(agent_cloud,"_sealed"):
            account.configure(agent,"renderer",ORG,value=KEY,
                creation=dict(policy=policy,source_hosts=[HOST]))
        request = dict(grant=policy["id"], provider="anam", terms=digest(policy),
                       voice_id=VOICE, avatar_model=MODEL,
                       **{k:policy[k] for k in ("operator","organization","scope","limit","expires")})
        render = dict(state="requested",name=NAME,request=request,attempt=0,avatar="")
        candidate = dict(state="accepted",revision=1,size=len(self.raw),sha256=self.checksum,
                         render=render,media={})
        settlements = []

        def exchange(packet):
            fields = wire._verify(device,b"request",packet)
            self.assertEqual((fields["workspace"],fields["reference"],fields["identity"]),
                             (workspace,REF,agent.identity))
            self.assertEqual(fields["action"],"appearance")
            data = fields["data"]
            action = data["action"]
            if action == "status":
                result = dict(candidate=candidate)
            elif action == "read":
                self.assertEqual(data["revision"],1)
                part = data["part"]
                start = part*appearance_bytes.CHUNK
                result = dict(part=part,bytes=b64encode(self.raw[start:start+appearance_bytes.CHUNK]).decode())
            elif action in ("render-next","render-inspect"):
                self.assertEqual(data["revision"],1)
                if render["state"]=="requested":
                    self.assertEqual(action,"render-next")
                    render.update(state="unknown",attempt=1)
                    result = dict(action="create",render=render)
                else:
                    self.assertEqual(render["state"],"pending")
                    result = dict(action="inspect",render=render)
            elif action == "render-result":
                self.assertEqual((data["name"],data["revision"],data["attempt"],data["sha256"]),
                                 (NAME,1,1,self.checksum))
                settlements.append(data["result"])
                render.update(state=data["result"],avatar=data["avatar"])
                result = dict(render=render)
            else:
                self.fail("Unexpected signed action: "+action)
            return wire._signed(signer,b"reply",dict(request=digest(packet),id=1,member="worker",
                                                    state="placed",result=deepcopy(result)))
        exchange.studio_origin = ""

        def advance(*, inspect_only=False):
            client = agent_appearance.Client(Agent(agent.path),exchange)
            return provision.advance(client,client.status()["candidate"],factory=self.source.factory,
                                     inspect_only=inspect_only)

        def local(state, installed):
            with agent.store() as db:
                self.assertEqual([tuple(row) for row in db.execute(
                    "SELECT name,attempt,state,charged FROM agent_anam_creates")],[(NAME,1,state,1)])
                self.assertEqual(db.execute("SELECT count(*) FROM agent_anam_media").fetchone()[0],int(installed))
                if installed:
                    current=account.current(db)
                    media=dict(avatar_id=AVATAR,voice_id=VOICE,avatar_model=MODEL,
                               appearance_digest=self.checksum,appearance_revision="1")
                    self.assertEqual(account.selected(db,current,client_live.media_id(media)),media)

        self.assertEqual(advance(),"waiting")
        local("pending",False)
        for invalid in (png(transparent=RGB), png(16,(*(c*257 for c in RGB),65534))):
            self.source.body=invalid
            self.assertEqual(advance(inspect_only=True),"held")
            self.assertEqual(settlements,["pending"])
            local("pending",False)
        self.source.body=self.raw
        self.assertEqual(advance(inspect_only=True),"ready")
        self.assertEqual(settlements,["pending","ready"])
        local("ready",True)
        self.assertEqual(self.source.requests.count(("POST","api.anam.ai")),1)
        self.assertEqual(self.source.requests.count(("GET",HOST)),3)
