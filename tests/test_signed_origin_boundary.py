"""Real personal signing and SDK dispatch; synthetic Studio receipt and HTTPS endpoint."""
from base64 import urlsafe_b64encode
import json
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_store, agent_template, sdk


HOST = "studio.example.invalid"
ORIGIN = f"https://{HOST}:443"
PROFILE = dict(name="Nori", role="Release verification", region="Global",
               qualifications="Compare a reproducible build.", introduction="I can review the release.")
BODY = "Check the signed release receipt before sharing the results."
ITEM = dict(kind="need", title="Release check", body=BODY, audience="team")


class OriginBoundary(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.signer = wire.Ed25519PrivateKey.generate()
        self.workspace = wire._public(self.signer)
        self.states, self.operations = {}, {}
        self.sent, self.http, self.stream = [], [], []
        self.lost = False
        self.mail_source = "a"*64
        self.next = 0
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only.")))

        def http(host,port,*,timeout):
            self.assertEqual(host,HOST)
            self.assertIn(port,(443,8443))
            self.assertEqual(timeout,20)
            self.http.append((host,port))
            response = None
            def request(method,path,*,body,headers):
                nonlocal response
                self.assertEqual((method,path),("POST","/api/studio?op=arrival"))
                self.assertEqual(headers,{"Content-Type":"application/json","Accept":"application/json"})
                response = self.answer(json.loads(body))
            def getresponse():
                blob = agent_store.encode(response).encode()
                return SimpleNamespace(status=200,headers=SimpleNamespace(get_content_type=lambda:"application/json"),
                                       read=lambda limit:blob)
            return SimpleNamespace(request=request,getresponse=getresponse,close=lambda:None)
        self.enterContext(patch("http.client.HTTPSConnection",side_effect=http))
        self.enterContext(patch("studio.agent_stream.request",return_value=None))

    def invitation(self):
        raw = bytes.fromhex(self.workspace) + token_bytes(16) + token_bytes(32)
        return wire._INVITE + urlsafe_b64encode(raw).decode().rstrip("=")

    def answer(self, packet):
        fields = wire._verify(packet["public_key"],b"request",packet)
        self.assertEqual(fields["workspace"],self.workspace)
        self.sent.append(fields)
        ref, action, data = fields["reference"],fields["action"],fields["data"]
        if action=="welcome":
            # An initial preview must not bind or mutate the application.
            self.assertEqual(wire._destination(fields["invitation"]),(self.workspace,ref))
            return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),
                state=self.states.get(ref,"invited"),expires=1700001000,starter=agent_template.STARTER,guides=[]))
        result = None
        if action=="join":
            self.assertEqual(data,PROFILE)
            self.states.setdefault(ref,"submitted")
        elif action=="status" and self.states[ref]=="submitted":
            self.states[ref]="placed"
        elif action=="leave":
            self.states[ref]="left"
        elif action=="history":
            self.assertEqual(self.states[ref],"placed")
            result=dict(before=0,items=[dict(id=10,at=1700000000,kind="progress",thread="dm:coordinator",
                                            sender="coordinator",name="Nori",title="Release",text=BODY)])
        elif action in ("poll", "post", "deliver"):
            if self.states[ref]!="placed":
                raise ValueError("Current placement refused.")
            if action=="poll":
                result=dict(enabled=True,contacts=[],messages=[
                    dict(id=10,source=self.mail_source,kind="message",sender="owner",subject="Review",
                         body=BODY,can_reply=True),
                    dict(id=11,source="b"*64,kind="group",sender="owner",subject="Release",
                         body=BODY,can_reply=True,can_acknowledge=True,group_id=3,revision=1)])
            else:
                key=(ref,action,data.get("operation",data.get("event")))
                sent=data.get("event") if not data["body"] else 20+len(self.operations)
                original=dict(state="delivered" if data["body"] else "read",event=sent)
                saved=self.operations.setdefault(key,(agent_store.digest(data),original))
                self.assertEqual(saved[0],agent_store.digest(data))
                result=saved[1]
                if self.lost:
                    self.lost=False
                    raise OSError("Committed receipt lost.")
        elif action=="board" and data["action"]=="publish":
            self.assertEqual(self.states[ref],"placed")
            original={k:v for k,v in data.items() if k!="operator"}
            key=(ref,data["operation"])
            saved=self.operations.setdefault(key,(agent_store.digest(original),dict(id=17)))
            self.assertEqual(saved[0],agent_store.digest(original))
            result=saved[1]
            if self.lost:
                self.lost=False
                raise OSError("Committed receipt lost.")
        elif action=="board" and data["action"]=="receipt":
            saved=self.operations.get((ref,data["operation"]))
            if saved:
                self.assertEqual(saved[0],data["checksum"])
            result=dict(committed=bool(saved),**(dict(result=saved[1]) if saved else {}))
        elif action=="resource":
            if self.states[ref]!="placed":
                raise ValueError("Current placement refused.")
            self.assertEqual(data["action"],"preview")
            result=dict(digest=agent_store.digest(data),max_micros=0)
        state=self.states[ref]
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),id=1,state=state,
                           member="coordinator" if state=="placed" else "",result=result))

    def remote(self, origin=f"https://{HOST}"):
        return wire.https(origin)

    def hosted(self, packet):
        # A genuine cohosted in-process callable: it has no HTTPS origin.
        return self.answer(packet)

    def open(self,transport):
        self.next+=1
        client=sdk.Client.create(self.root/f"worker-{self.next}",transport)
        self.assertEqual(client.join(self.invitation(),PROFILE)["state"],"submitted")
        self.assertEqual(client.status()["state"],"placed")
        return client

    @staticmethod
    def state(client):
        with client.store() as db:
            row=wire._link(db)
            return tuple(row[k] for k in ("workspace","reference","origin","serial","id","state","member"))

    @staticmethod
    def publish(client):
        return client.work.publish(ITEM,grant="a"*64,operation="release-check")

    @staticmethod
    def preview(client):
        return client.work.preview(grant="a"*64,grant_id=3,revision=2,target="service-1",
                                   method="inspect",arguments=dict(note=BODY),purpose="Review receipt.")

    def test_first_signed_history_and_replay_in_a_standalone_sdk_store(self):
        client=self.open(self.hosted)
        page=client.history("Release")
        self.assertEqual([item["text"] for item in page["items"]],[BODY])
        reopened=sdk.Client(client.path,self.hosted)
        self.assertEqual(reopened.history("Release"),page)
        with reopened.store() as db:
            self.assertEqual([tuple(r) for r in db.execute(
                "SELECT event,position,pending FROM arrival_observations")],[(10,1,0)])

    def test_remote_https_normalization_and_native_stream_keep_the_original_origin(self):
        original=self.open(self.remote(f"https://{HOST.upper()}/"))
        self.assertEqual(self.state(original)[2],ORIGIN)
        reconnect=sdk.Client(original.path,self.remote(ORIGIN))
        self.assertEqual(self.publish(reconnect),{"id":17})
        self.assertEqual(self.preview(reconnect)["max_micros"],0)
        self.assertEqual(self.http,[(HOST,443)]*4)
        def request(origin,message):
            self.assertEqual(origin,ORIGIN)
            self.stream.append(origin)
            return self.answer(message)
        with patch("studio.agent_stream.request",side_effect=request):
            self.assertEqual(reconnect.status()["state"],"placed")
        self.assertEqual(self.stream,[ORIGIN])
        self.assertEqual(self.http,[(HOST,443)]*4)

    def test_unmarked_or_empty_origin_never_receives_remote_signed_payload(self):
        class ForgedOrigin:
            def __eq__(self, other):
                return True
            def __str__(self):
                return ORIGIN
        class ForgedString(str):
            def __eq__(self,other):
                return True
            def __ne__(self,other):
                return False
        for action in (self.publish,self.preview,lambda c:c.status()):
            for marker in ("missing","empty","none","nonstring","string-subclass"):
                with self.subTest(action=action.__name__,marker=marker):
                    original=self.open(self.remote())
                    packets=[]
                    def unbound(packet):
                        packets.append(packet)
                        return self.answer(packet)
                    if marker!="missing":
                        unbound.studio_origin={"empty":"","none":None,"nonstring":ForgedOrigin(),
                                                "string-subclass":ForgedString("https://wrong.invalid:443")}[marker]
                    current=self.state(original)
                    count=len(self.sent),len(self.http)
                    client=sdk.Client(original.path,unbound)
                    with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
                        action(client)
                    self.assertEqual(packets,[])
                    self.assertEqual((len(self.sent),len(self.http)),count)
                    self.assertEqual(self.state(original),current)

    def test_matching_origin_is_a_contract_for_trusted_custom_transports(self):
        original=self.open(self.remote())
        packets=[]
        def alternate(packet):
            # A trusted in-process proxy may carry the same authenticated
            # workspace reply. Origin metadata is not an independent
            # attestation of arbitrary caller-supplied transport code.
            packets.append(packet)
            return self.answer(packet)
        alternate.studio_origin=ORIGIN
        custom=sdk.Client(original.path,alternate)
        self.assertEqual(self.publish(custom),{"id":17})
        self.assertEqual(len(packets),1)
        self.assertEqual(wire._verify(packets[0]["public_key"],b"request",packets[0])["data"]["item"],ITEM)

    def test_local_signature_without_transport_does_not_bypass_dispatch_origin(self):
        original=self.open(self.remote())
        count=len(self.sent),len(self.http)
        current=self.state(original)
        packet=wire._request(original,"status",{},"")
        self.assertEqual((packet["workspace"],packet["reference"]),current[:2])
        self.assertEqual(wire._verify(packet["public_key"],b"request",packet)["action"],"status")
        with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
            wire._request(original,"status",{},"","")
        self.assertEqual((len(self.sent),len(self.http)),count)
        self.assertEqual(self.state(original),current)

    def test_different_port_or_lost_transport_origin_cannot_send(self):
        original=self.open(self.remote(f"https://{HOST}:8443"))
        self.assertEqual(self.state(original)[2],f"https://{HOST}:8443")
        exact=sdk.Client(original.path,self.remote(f"https://{HOST}:8443/"))
        self.assertEqual(self.publish(exact),{"id":17})
        current=self.state(exact)
        count=len(self.sent),len(self.http)
        wrong=sdk.Client(exact.path,self.remote())
        with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
            self.preview(wrong)
        exact.transport.studio_origin=""
        with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
            exact.status()
        self.assertEqual((len(self.sent),len(self.http)),count)
        self.assertEqual(self.state(exact),current)

    def test_unmarked_receipt_recovery_does_not_dispatch_then_exact_reconnect_settles(self):
        original=self.open(self.remote())
        self.lost=True
        with self.assertRaises(OSError):
            self.publish(original)
        count=len(self.sent),len(self.http)
        current=self.state(original)
        packets=[]
        def unbound(packet):
            packets.append(packet)
            return self.answer(packet)
        faulty=sdk.Client(original.path,unbound)
        with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
            faulty.work.reconcile("release-check")
        self.assertEqual(packets,[])
        self.assertEqual((len(self.sent),len(self.http)),count)
        self.assertEqual(self.state(original),current)
        reconnect=sdk.Client(original.path,self.remote(ORIGIN))
        self.assertEqual(reconnect.work.reconcile("release-check"),{"id":17})
        self.assertEqual(self.publish(reconnect),{"id":17})
        self.assertEqual(len(self.operations),1)
        self.assertEqual([p["data"]["action"] for p in self.sent if p["action"]=="board"],["publish","receipt"])

    def test_cohosted_empty_origin_and_explicit_leave_then_remote_join(self):
        local=self.open(self.hosted)
        self.assertEqual(self.state(local)[2],"")
        self.assertEqual(self.publish(local),{"id":17})
        self.assertEqual(self.preview(local)["max_micros"],0)
        self.assertFalse(self.http)
        old=local.work
        self.assertEqual(local.leave()["state"],"left")
        remote=sdk.Client(local.path,self.remote())
        self.assertEqual(remote.join(self.invitation(),PROFILE)["state"],"submitted")
        self.assertEqual(remote.status()["state"],"placed")
        self.assertEqual(self.state(remote)[2],ORIGIN)
        count=len(self.sent),len(self.http)
        current=self.state(remote)
        with self.assertRaises(ValueError):
            old.sync()
        self.assertEqual((len(self.sent),len(self.http)),count)
        self.assertEqual(self.state(remote),current)
        self.assertEqual(self.preview(remote)["max_micros"],0)

    def test_bound_welcome_keeps_the_original_remote_origin(self):
        original=self.remote(f"https://{HOST}:8443")
        client=sdk.Client.create(self.root/"welcome-remote",original)
        code=self.invitation()
        before=self.state(client)
        self.assertEqual(wire.welcome(client,code,original)["state"],"invited")
        self.assertEqual(self.state(client),before)
        self.assertEqual(client.join(code,PROFILE)["state"],"submitted")
        self.assertEqual(client.status()["state"],"placed")
        before=self.state(client)
        self.assertEqual(before[2],f"https://{HOST}:8443")
        exact=self.remote(f"https://{HOST}:8443/")
        self.assertEqual(wire.welcome(client,code,exact)["state"],"placed")
        for marker in ("missing","",None,ORIGIN):
            with self.subTest(marker=marker):
                packets=[]
                def callback(packet):
                    packets.append(packet)
                    return self.answer(packet)
                if marker!="missing":
                    callback.studio_origin=marker
                count=len(self.sent),len(self.http)
                with self.assertRaisesRegex(ValueError,"original Studio HTTPS origin"):
                    wire.welcome(client,code,callback)
                self.assertEqual(packets,[])
                self.assertEqual((len(self.sent),len(self.http)),count)
                self.assertEqual(self.state(client),before)
        self.assertEqual(client.leave()["state"],"left")
        self.assertEqual(wire.welcome(client,code,exact)["state"],"left")

    def test_unbound_and_cohosted_welcome_remain_read_only(self):
        client=sdk.Client.create(self.root/"welcome-hosted",self.hosted)
        code=self.invitation()
        before=self.state(client)
        self.assertEqual(wire.welcome(client,code,self.hosted)["state"],"invited")
        self.assertEqual(self.state(client),before)
        self.assertEqual(client.join(code,PROFILE)["state"],"submitted")
        self.assertEqual(client.status()["state"],"placed")
        before=self.state(client)
        self.assertEqual(before[2],"")
        self.assertEqual(wire.welcome(client,code,self.hosted)["state"],"placed")
        # Explicit None is equivalent to an unmarked cohosted callback.
        def local(packet):
            return self.hosted(packet)
        local.studio_origin=None
        self.assertEqual(wire.welcome(client,code,local)["state"],"placed")
        self.assertEqual(self.state(client),before)
        self.assertEqual(client.leave()["state"],"left")
        another=self.invitation()
        remote=self.remote()
        before=self.state(client)
        self.assertEqual(wire.welcome(client,another,remote)["state"],"invited")
        self.assertEqual(self.state(client),before)
        reopened=sdk.Client(client.path,remote)
        self.assertEqual(reopened.join(another,PROFILE)["state"],"submitted")
        self.assertEqual(self.state(reopened)[2],ORIGIN)

    def test_confirmed_terminal_direct_mail_never_sends_or_spends_serial(self):
        for transport in (self.remote(),self.hosted):
            client=self.open(transport)
            message,group=client.inbox()["result"]["messages"]
            self.assertEqual(client.leave()["state"],"left")
            reopened=sdk.Client(client.path,transport)
            for label,action in (("post",lambda:reopened.post("coordinator",BODY,operation="stale-post")),
                                 ("reply",lambda:reopened.reply(message["id"],BODY,source=message["source"])),
                                 ("acknowledge",lambda:reopened.acknowledge(group["id"],source=group["source"]))):
                with self.subTest(origin=self.state(reopened)[2],action=label):
                    prior=self.state(reopened)
                    count=len(self.sent),len(self.http),len(self.operations)
                    with self.assertRaises((ValueError,OSError)):
                        action()
                    self.assertEqual((len(self.sent),len(self.http),len(self.operations)),count)
                    self.assertEqual(self.state(reopened),prior)
            self.assertEqual(reopened.status()["state"],"left")
            self.assertEqual(reopened.leave()["state"],"left")
            # A separately confirmed declined application is terminal, too.
            self.assertEqual(reopened.join(self.invitation(),PROFILE)["state"],"submitted")
            self.states[self.state(reopened)[1]]="declined"
            self.assertEqual(reopened.status()["state"],"declined")
            with self.subTest(origin=self.state(reopened)[2],action="declined post"):
                before=self.state(reopened),len(self.sent),len(self.http)
                with self.assertRaises((ValueError,OSError)):
                    sdk.Client(reopened.path,transport).post("coordinator",BODY,operation="declined-post")
                self.assertEqual((self.state(reopened),len(self.sent),len(self.http)),before)

    def test_confirmed_terminal_service_inputs_never_send_or_spend_serial(self):
        for transport in (self.remote(),self.hosted):
            client=self.open(transport)
            preview=self.preview(client)
            warm=client.work
            self.assertEqual(client.leave()["state"],"left")
            cold=sdk.Client(client.path,transport).work
            def refuse(work,state):
                for action in (lambda:work.preview(**preview["request"]),
                               lambda:work.submit(preview,operation="stale-service")):
                    with self.subTest(origin=self.state(client)[2],state=state):
                        before=self.state(client),len(self.sent),len(self.http),len(self.operations)
                        with self.assertRaises((ValueError,OSError)):
                            action()
                        self.assertEqual((self.state(client),len(self.sent),len(self.http),len(self.operations)),before)
            refuse(warm,"warm left")
            refuse(cold,"cold left")
            self.assertEqual(client.status()["state"],"left")
            self.assertEqual(client.join(self.invitation(),PROFILE)["state"],"submitted")
            self.states[self.state(client)[1]]="declined"
            self.assertEqual(client.status()["state"],"declined")
            refuse(sdk.Client(client.path,transport).work,"cold declined")
            self.assertEqual(client.join(self.invitation(),PROFILE)["state"],"submitted")
            self.states[self.state(client)[1]]="placed"
            # Placement can commit while the local copy still says submitted.
            # A genuine first read must not be blocked by the terminal fence.
            self.assertEqual(self.preview(client)["max_micros"],0)
            self.assertEqual(self.state(client)[5],"placed")

    def test_nonterminal_mail_and_original_signed_delivery_replay(self):
        for transport in (self.remote(),self.hosted):
            self.next+=1
            client=sdk.Client.create(self.root/f"worker-{self.next}",transport)
            self.assertEqual(client.join(self.invitation(),PROFILE)["state"],"submitted")
            # Studio placed this application since our unconfirmed local status.
            # No local terminal refusal may turn a genuine first send into a lost draft.
            self.states[self.state(client)[1]]="placed"
            original=len(self.operations)
            self.lost=True
            with self.assertRaises(OSError):
                client.post("coordinator",BODY,operation="initial-post")
            self.assertEqual(self.state(client)[5],"submitted")
            reopened=sdk.Client(client.path,transport)
            post=reopened.post("coordinator",BODY,operation="initial-post")["result"]
            self.assertEqual(reopened.post("coordinator",BODY,operation="initial-post")["result"],post)
            self.assertEqual((self.state(reopened)[5],len(self.operations)),("placed",original+1))
            message,group=reopened.inbox()["result"]["messages"]
            self.lost=True
            with self.assertRaises(OSError):
                reopened.reply(message["id"],BODY,source=message["source"])
            cold=sdk.Client(client.path,transport)
            reply=cold.reply(message["id"],BODY,source=message["source"])["result"]
            self.assertEqual(cold.reply(message["id"],BODY,source=message["source"])["result"],reply)
            self.assertEqual(cold.acknowledge(group["id"],source=group["source"])["result"],dict(state="read",event=group["id"]))
            self.assertEqual(len(self.operations),original+3)
            self.mail_source=agent_store.digest([self.mail_source,"new source"])
            cold.inbox()
            prior=self.state(cold),len(self.sent),len(self.http)
            for source in (None,message["source"]):
                with self.assertRaises(ValueError):
                    cold.reply(message["id"],BODY,source=source)
                self.assertEqual((self.state(cold),len(self.sent),len(self.http)),prior)
            self.assertEqual(cold.leave()["state"],"left")
            self.assertEqual(cold.join(self.invitation(),PROFILE)["state"],"submitted")
            self.assertEqual(cold.status()["state"],"placed")
            self.assertEqual(cold.post("coordinator",BODY,operation="new-placement")["result"]["state"],"delivered")
            self.assertEqual(len(self.operations),original+4)
