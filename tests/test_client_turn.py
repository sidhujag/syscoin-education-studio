import json
from unittest import TestCase
from unittest.mock import patch
from studio import client_turn

DATA=dict(urls="turn:8.8.8.8:3478?transport=udp",ip="8.8.8.8",first=50000,last=50015)
RAW=("v=0\r\no=- 123 1 IN IP4 192.168.0.1\r\ns=-\r\nt=0 0\r\n"
     "a=group:BUNDLE 0 1 2\r\nm=audio 50000 UDP/TLS/RTP/SAVPF 111\r\n"
     "c=IN IP4 8.8.8.8\r\na=rtcp:2255 IN IP4 10.0.0.10\r\n"
     "a=candidate:1 1 udp 100 10.0.0.10 23456 typ host\r\n"
     "a=candidate:2 1 udp 100 8.8.8.8 50000 typ relay raddr 10.0.0.10 rport 2233\r\n"
     "a=mid:0\r\na=end-of-candidates\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
     "c=IN IP4 0.0.0.0\r\na=mid:1\r\na=recvonly\r\na=rtpmap:96 H264/90000\r\n"
     "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\nc=IN IP4 0.0.0.0\r\na=mid:2\r\n")

class RelayOnly(TestCase):
    def test_canonical_sdp_has_no_related_address_or_direct_path(self):
        relay=client_turn.Relay.read(DATA)
        clean,peers=client_turn.sanitize(RAW,relay)
        self.assertEqual(peers,{("8.8.8.8",50000)})
        for token in ("192.168.0.1","10.0.0.10","raddr","rport","typ host","a=rtcp:"):
            self.assertNotIn(token,clean)
        self.assertEqual(client_turn.sanitize(clean,relay,strip=False),(clean,peers))
        for bad in (RAW,clean.replace("8.8.8.8","1.1.1.1"),clean.replace("50000","50016"),
                    clean.replace(" udp "," tcp "),clean.replace(" typ relay"," typ srflx"),
                    clean.replace("a=candidate:","a=CANDIDATE:"),
                    clean.replace("a=group:BUNDLE 0 1 2","a=group:BUNDLE 2 1 0"),
                    clean.replace("a=candidate:2 1 udp 100 8.8.8.8 50000 typ relay\r\n",""),
                    clean.replace("a=mid:0","a=mid:2")):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                client_turn.sanitize(bad,relay,strip=False)

    def test_missing_or_unsafe_relay_has_no_direct_fallback(self):
        for ip in ("127.0.0.1","10.0.0.1","169.254.0.1","224.0.0.1","relay.example.test","::1"):
            with self.subTest(ip=ip),self.assertRaises(ValueError):
                client_turn.Relay.read(dict(DATA,ip=ip,urls=f"turn:{ip}:3478?transport=udp"))
        for config in ({},dict(DATA,username="test",credential="test",urls="stun:8.8.8.8"),
                       dict(DATA,username="test",credential="test",last=65000)):
            with self.subTest(config=config),self.assertRaises(ValueError):
                client_turn.worker_config(json.dumps(config))
        with patch.dict("os.environ",ANAM_TURN=""):
            with self.assertRaises(ValueError):
                client_turn.worker_config("")

    def test_both_browser_control_urls_stay_on_one_approved_relay(self):
        urls=[DATA["urls"],DATA["urls"].replace("=udp","=tcp")]
        relay=client_turn.Relay.read(dict(DATA,urls=urls))
        self.assertEqual(relay.public(),dict(DATA,urls=urls))
        self.assertEqual(client_turn.Relay.read(relay.public()),relay)
        clean,peers=client_turn.sanitize(RAW,relay)
        self.assertEqual(client_turn.sanitize(clean,relay,strip=False),(clean,peers))
        # An independently configured worker can choose either control
        # transport with no change to the actual UDP relay endpoint policy.
        for url in urls:
            worker,ice=client_turn.worker_config(json.dumps(dict(DATA,urls=url,username="x",credential="x")))
            self.assertEqual(ice["urls"],url)
            self.assertEqual(client_turn.sanitize(clean,worker,strip=False),(clean,peers))
        for bad in (urls[::-1],urls[:1],urls+[urls[0]],urls[:1]*2,
                    [urls[0],urls[1].replace("8.8.8.8","1.1.1.1")],
                    [urls[0],urls[1].replace("3478","3479")],
                    [urls[0],"stun:8.8.8.8:3478"],[],[None,urls[1]]):
            with self.subTest(urls=bad),self.assertRaises(ValueError):
                client_turn.Relay.read(dict(DATA,urls=bad))
        with self.assertRaises(ValueError):
            client_turn.worker_config(json.dumps(dict(DATA,urls=urls,username="x",credential="x")))
