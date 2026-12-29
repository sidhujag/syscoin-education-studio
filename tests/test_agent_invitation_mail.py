"""The published email protocol and standard IMAP client, with no live mailbox."""
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from io import StringIO
import imaplib
import json
import os
import ssl
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_email_invite, agent_invitation_mail as mail
from studio import cloud_email_invites as smtp, org_email_invites as invites
from tests import test_email_invites as fixture


ORIGIN = "https://studio.example.invalid"
SENDER = "invites@studio.example.invalid"
ADDRESS = "Studio+QA@agents.example.invalid"
NOW = 1800000000
CFG = dict(host="imap.example.invalid",address=ADDRESS,sender=SENDER,
           user_env="AGENT_INVITE_USER",password_env="AGENT_INVITE_PASS")
ENV = {CFG["user_env"]:"operator@example.invalid",CFG["password_env"]:"synthetic password"}
FIRST, SECOND = ("join1_"+c*107 for c in ("A","B"))
FINGER = "0123456789abcdef"


def message(stage="invitation", *, address=ADDRESS, origin=ORIGIN, deadline=None):
    item = invites.Delivery("","",stage,address,FIRST if stage=="invitation" else SECOND,
                            "" if stage=="invitation" else FINGER,deadline or NOW+750)
    return emit(item,origin=origin)


def emit(item, *, origin=ORIGIN, now=NOW):
    return smtp._message(smtp._Sender("","","",SENDER),origin,item,now)


def parse(raw, **options):
    return mail.parse(raw,**(dict(sequence=7,origin=ORIGIN,address=ADDRESS,sender=SENDER,now=NOW)|options))


class Protocol(TestCase):
    def test_first_and_proof_with_real_agent_and_server(self):
        flow = fixture.EmailInvitations()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.issue()
        code = parse(emit(flow.deliver("invitation")),address=fixture.ADDRESS)
        self.assertEqual((code["stage"],code["fingerprint"],code["sequence"]),("invitation","",7))
        receipt = agent_email_invite.request(flow.agent,code["token"],flow.send)
        proof = parse(emit(flow.deliver("proof")),address=fixture.ADDRESS)
        self.assertEqual(proof["stage"],"proof")
        self.assertEqual(proof["fingerprint"],receipt["fingerprint"])
        self.assertEqual(proof["expires"],receipt["expires"]//60*60)
        result = agent_arrival.join(flow.agent,proof["token"],fixture.PROFILE,flow.send)
        self.assertEqual((result["state"],flow.count()),("submitted",1))

    def test_configuration_preserves_exact_local_part_and_only_secret_names(self):
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(mail.validate(dict(CFG,address=ADDRESS.replace("agents","AGENTS"))),CFG)
        for change in (dict(user_env="USER"),dict(password_env=CFG["user_env"]),
                       dict(password_env=ENV[CFG["password_env"]]),dict(password="plaintext"),
                       dict(host="https://imap.example.invalid"),dict(host="mail.example.invalid:143"),
                       dict(address="Agent <"+ADDRESS+">"),dict(sender=SENDER+"\nother"),
                       dict(user_env="AGENT_INVITE_BOB\n"),dict(host="")):
            with self.subTest(keys=tuple(change)), self.assertRaises(ValueError):
                mail.validate(dict(CFG,**change))

    def test_exact_addresses_and_only_configured_https_origin(self):
        raw = message()
        for change in (dict(address=ADDRESS.lower()),dict(address=ADDRESS.replace("+QA","")),
                       dict(sender=ADDRESS),dict(origin=ORIGIN+".elsewhere.example"),
                       dict(origin=ORIGIN+":8443"),dict(origin=ORIGIN+"/landing"),
                       dict(origin="http://studio.example.invalid"),dict(sequence=0)):
            self.assertIsNone(parse(raw,**change))
        self.assertTrue(parse(raw,origin=ORIGIN+":443"))
        self.assertTrue(parse(message(origin=ORIGIN+":443")))
        self.assertTrue(parse(message(origin=ORIGIN+":8443"),origin=ORIGIN+":8443"))
        self.assertIsNone(parse(message(origin=ORIGIN+":8443")))
        self.assertIsNone(parse(raw.replace(ORIGIN.encode(),(ORIGIN+"/?join=1").encode())))

    def test_displayed_expiry_is_a_strict_upper_bound(self):
        for stage in ("invitation","proof"):
            raw = message(stage,deadline=NOW+119)
            self.assertEqual(parse(raw,now=NOW+59)["expires"],NOW+60)
            self.assertIsNone(parse(raw,now=NOW+60))
        self.assertIsNone(parse(message("proof",deadline=NOW+1000)))
        self.assertIsNone(parse(message(deadline=NOW+2*86400)))

    def test_addresses_can_contain_the_prefix_and_published_dates_must_be_complete(self):
        for local in ("join1_work","a"*64):
            address = local+"@agents.example.invalid"
            self.assertTrue(parse(message(address=address),address=address))
        raw = message()
        date = next(line for line in raw.splitlines() if line.startswith(b"Date: "))
        self.assertIsNone(parse(raw.replace(date,date+b" unknown")))
        self.assertIsNone(parse(raw,now=NOW-61))

    def test_extra_headers_alternatives_wrong_subject_and_appended_material(self):
        raw = message()
        self.assertTrue(parse(b"Received: delivery service\r\n"+raw))
        self.assertTrue(parse(raw.replace(b"\r\n",b"\n")))
        for header in ("From: "+SENDER,"To: "+ADDRESS,"Cc: "+ADDRESS,"Sender: "+SENDER,
                       "Bcc: "+ADDRESS,"Reply-To: "+SENDER,"Resent-From: "+SENDER,
                       "Subject: Your invitation to Studio","Content-Type: text/plain",
                       "X-Other: "+FIRST,"Content-Disposition: attachment"):
            self.assertIsNone(parse(header.encode()+b"\r\n"+raw))
        for old,new in ((ADDRESS,ADDRESS+", other@agents.example.invalid"),
                        (SENDER,"Example <"+SENDER+">"),("Your invitation","Re: Your invitation"),
                        ("invitation to Studio","invitation to studio"),("quoted-printable","base64"),
                        ("text/plain","text/html"),("auto-generated","auto-replied"),
                        ("Workspace:", "Forwarded message:"), ("Do not forward","Please forward"),
                        (FIRST[:32],FIRST[:31]), ("2027-01", "2027-21")):
            self.assertIn(old.encode(),raw)
            self.assertIsNone(parse(raw.replace(old.encode(),new.encode(),1)))
        for broken in (raw+b"\nextra",raw+b"\n"+FIRST.encode(),raw+bytes(20000),
                       raw.replace(b"\n",b"\r"),b"not mail",None):
            self.assertIsNone(parse(broken))

    def test_proof_requires_the_exact_fingerprint_block(self):
        raw = message("proof")
        for mark in (b"",b"bad",FINGER.upper().encode(),FINGER.encode()+b"\r\nAgent fingerprint: abc"):
            self.assertIsNone(parse(raw.replace(FINGER.encode(),mark)))
        self.assertIsNone(parse(raw.replace(b"Confirm your Studio agent identity",b"Your invitation to Studio")))


class Server:
    """A socket transcript for the actual IMAP4_SSL command/response parser."""
    def __init__(self, messages, *, reject=False, huge=False, uidvalidity=1):
        self.pending = b"* OK mock service\r\n"
        self.messages = messages
        self.commands = []
        self.reject, self.huge = reject,huge
        self.closed = False
        self.uidvalidity = uidvalidity

    def makefile(self, *args):
        return self

    def close(self):
        self.closed = True

    def shutdown(self, *args):
        pass

    def recv(self, n):
        result,self.pending = self.pending[:n],self.pending[n:]
        return result

    read = recv

    def readline(self, n):
        return self.recv(min(n,self.pending.find(b"\n")+1))

    def sendall(self, data):
        tag,cmd = data[:-2].split(b" ",1)
        self.commands.append(b"LOGIN" if cmd.startswith(b"LOGIN ") else cmd)
        result = b"OK done"
        if cmd==b"CAPABILITY":
            self.pending += b"* CAPABILITY IMAP4rev1\r\n"
        elif cmd.startswith(b"LOGIN "):
            if self.reject:
                result = b"NO "+FIRST.encode()+b" "+ENV[CFG["password_env"]].encode()
        elif cmd==b"EXAMINE INBOX":
            self.pending += b"* 42000 EXISTS\r\n"
            if self.uidvalidity is not None:
                self.pending += f"* OK [UIDVALIDITY {self.uidvalidity}] UIDs valid\r\n".encode()
        elif cmd.startswith(b"UID SEARCH "):
            subject = cmd.split(b'SUBJECT "')[1].split(b'"')[0]
            workspace = cmd.split(b'BODY "')[1][:-1]
            ids = [str(i).encode() for i,m in self.messages.items()
                   if b"Subject: "+subject in m and workspace in m]
            self.pending += b"* SEARCH "+b" ".join(ids)+b"\r\n"
        elif cmd.startswith(b"UID FETCH "):
            for selected in reversed(cmd.split()[2].split(b",")):
                uid = int(selected)
                raw = self.messages[uid]
                n = 10000000 if self.huge else len(raw)
                before = f"UID {uid} " if uid%2 else ""
                after = f" UID {uid}" if not uid%2 else ""
                self.pending += f"* 9 FETCH ({before}BODY[]<0> {{{n}}}\r\n".encode()
                if not self.huge:
                    self.pending += raw+f"{after})\r\n".encode()
        elif cmd==b"LOGOUT":
            self.pending += b"* BYE done\r\n"
        else:
            result = b"BAD unexpected operation"
        self.pending += tag+b" "+result+b"\r\n"


class Inbox(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,ENV))
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only")))

    def read(self, service, *, poll=None):
        with patch("socket.create_connection",return_value=service) as connect, \
                patch.object(ssl.SSLContext,"wrap_socket",autospec=True,return_value=service) as tls:
            try:
                return poll() if poll else mail.read(CFG,origin=ORIGIN,now=NOW)
            finally:
                connect.assert_called_once_with((CFG["host"],993),12)
                context = tls.call_args.args[0]
                self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)
                self.assertEqual(tls.call_args.kwargs["server_hostname"],CFG["host"])
                self.assertTrue(service.closed)

    def enrollment(self):
        from studio import agent_onboarding
        flow = fixture.EmailInvitations()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.issue()
        plan = flow.root / "onboarding.json"
        plan.write_text(json.dumps(dict(studio=ORIGIN,slots={
            "member":dict(approve_join=True,profile=fixture.PROFILE,inbox=dict(CFG,address=fixture.ADDRESS))})))
        fleet = SimpleNamespace(slot=lambda slot:flow.root/slot)
        def poll(send=None):
            return agent_onboarding.advance(fleet,"member",agent_onboarding.load(plan),
                                             transport=flow.send if send is None else send,now=flow.now)
        return flow,poll

    def test_normal_worker_polls_its_dedicated_inbox_for_both_stages(self):
        flow,poll = self.enrollment()
        inbox = {3:emit(flow.deliver("invitation"))}
        self.assertEqual(self.read(Server(inbox),poll=poll),"awaiting proof")
        self.assertEqual(flow.count(),0)
        inbox[4] = emit(flow.deliver("proof"))
        inbox[5] = message("proof",origin=ORIGIN+":8443")
        self.assertEqual(self.read(Server(inbox),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        with patch.object(mail,"_Reader") as connect:
            self.assertEqual(poll(),"submitted")
            connect.assert_not_called()

    def test_uidvalidity_is_valid_and_constant_for_a_selected_inbox(self):
        record, = self.read(Server({1:message()},uidvalidity=87))
        self.assertEqual(record["uidvalidity"],87)
        for invalid in (None,0,2**32,"bad"):
            with self.subTest(invalid=invalid),self.assertRaises(OSError):
                self.read(Server({1:message()},uidvalidity=invalid))

        class Changed(Server):
            def sendall(self,data):
                super().sendall(data)
                tag,command = data[:-2].split(b" ",1)
                if command.startswith(b"UID FETCH"):
                    done = tag+b" OK done\r\n"
                    assert self.pending.endswith(done)
                    self.pending = self.pending[:-len(done)]+b"* OK [UIDVALIDITY 88] changed\r\n"+done
        with self.assertRaises(OSError):
            self.read(Changed({1:message()},uidvalidity=87))

    def test_uidvalidity_rollover_accepts_current_proof_at_invitation_deadline(self):
        for invite_uid,proof_uid in ((1,2),(2,1)):
            with self.subTest(invite_uid=invite_uid,proof_uid=proof_uid):
                flow,poll = self.enrollment()
                first = emit(flow.deliver("invitation"),now=flow.now)
                # The proof already expires at the invitation deadline. It
                # cannot be renewed with a strictly later expiry.
                expires = flow.status()["expires"]
                flow.now = expires-420
                self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=poll),"awaiting proof")
                proof = flow.deliver("proof")
                self.assertEqual(proof.expires,expires)
                raw = emit(proof,now=flow.now)
                flow.now += 20
                self.assertEqual(self.read(Server({invite_uid:first,proof_uid:raw},uidvalidity=88),poll=poll),"submitted")
                self.assertEqual(flow.count(),1)
                self.assertIsNone(flow.take())
                self.assertEqual(poll(),"submitted")

    def test_uidvalidity_rollover_renews_expired_proof_without_replaying_it(self):
        flow,poll = self.enrollment()
        first = emit(flow.deliver("invitation"),now=flow.now)
        self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=poll),"awaiting proof")
        old = flow.deliver("proof")
        old_raw = emit(old,now=flow.now)
        flow.now = old.expires+1
        self.assertEqual(self.read(Server({1:first,2:old_raw},uidvalidity=88),poll=poll),"awaiting proof")
        self.assertEqual(flow.count(),0)
        fresh = flow.deliver("proof")
        self.assertGreater(fresh.expires,old.expires)
        self.assertEqual(self.read(Server({1:first,501:old_raw,502:emit(fresh,now=flow.now)},uidvalidity=88),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        self.assertIsNone(flow.take())

    def test_uidvalidity_rollover_recovers_lost_new_challenge_receipt(self):
        flow,poll = self.enrollment()
        first = emit(flow.deliver("invitation"),now=flow.now)
        self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=poll),"awaiting proof")
        old = flow.deliver("proof")
        flow.now = old.expires+1
        def lost(packet):
            flow.send(packet)
            raise TimeoutError("Lost signed challenge receipt")
        self.assertEqual(self.read(Server({1:first},uidvalidity=88),poll=lambda:poll(lost)),"check onboarding")
        fresh = flow.deliver("proof")
        self.assertEqual(self.read(Server({1:first,2:emit(fresh,now=flow.now)},uidvalidity=88),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        self.assertIsNone(flow.take())

    def test_uidvalidity_rollover_reconfirms_unknown_pending_current_proof(self):
        flow,poll = self.enrollment()
        first = emit(flow.deliver("invitation"),now=flow.now)
        def lost(packet):
            flow.send(packet)
            raise TimeoutError("Lost signed challenge receipt")
        flow.now = flow.status()["expires"]-420
        self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=lambda:poll(lost)),"check onboarding")
        proof = flow.deliver("proof")
        self.assertEqual(proof.expires,flow.status()["expires"])
        self.assertEqual(self.read(Server({2:first,1:emit(proof,now=flow.now)},uidvalidity=88),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        self.assertIsNone(flow.take())

    def test_uidvalidity_rollover_refuses_ambiguous_and_wrong_exact_proof(self):
        flow,poll = self.enrollment()
        first = emit(flow.deliver("invitation"),now=flow.now)
        self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=poll),"awaiting proof")
        proof = flow.deliver("proof")
        raw = emit(proof,now=flow.now)
        token = proof.token
        different = token[:90]+("A" if token[90]!="A" else "B")+token[91:]
        forged = emit(replace(proof,token=different),now=flow.now)
        actions = []
        def send(packet):
            actions.append(packet["action"])
            return flow.send(packet)
        self.assertEqual(self.read(Server({1:first,2:raw,3:forged},uidvalidity=88),poll=lambda:poll(send)),"check onboarding")
        self.assertEqual(actions,["email_challenge"])
        self.assertEqual(flow.count(),0)
        # A single forged token with the correct fingerprint, reference and
        # expiry is still rejected by Studio's exact delivered-token check.
        self.assertEqual(self.read(Server({1:first,3:forged},uidvalidity=88),poll=lambda:poll(send)),"check onboarding")
        self.assertEqual(actions[-2:],["email_challenge","join"])
        self.assertEqual(flow.count(),0)
        self.assertEqual(self.read(Server({1:first,2:raw,4:raw},uidvalidity=88),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        self.assertIsNone(flow.take())

    def test_uidvalidity_rollover_lost_receipt_reconfirms_same_exact_proof(self):
        flow,poll = self.enrollment()
        first = emit(flow.deliver("invitation"),now=flow.now)
        flow.now = flow.status()["expires"]-420
        self.assertEqual(self.read(Server({100:first},uidvalidity=87),poll=poll),"awaiting proof")
        proof = flow.deliver("proof")
        raw = emit(proof,now=flow.now)
        def lost(packet):
            flow.send(packet)
            raise TimeoutError("Lost signed challenge receipt")
        self.assertEqual(self.read(Server({1:first,2:raw},uidvalidity=88),poll=lambda:poll(lost)),"check onboarding")
        self.assertEqual(flow.count(),0)
        self.assertEqual(self.read(Server({1:first,2:raw},uidvalidity=88),poll=poll),"submitted")
        self.assertEqual(flow.count(),1)
        self.assertIsNone(flow.take())

    def test_read_only_authenticated_search_plain_and_proof_can_be_replayed(self):
        inbox = {7:message(),43:message(origin=ORIGIN+":8888"),14:message("proof")}
        for _ in range(2):
            service = Server(inbox)
            rows = self.read(service)
            self.assertEqual([(r["sequence"],r["stage"]) for r in rows],[(14,"proof"),(7,"invitation")])
            self.assertIn(b"EXAMINE INBOX",service.commands)
            self.assertEqual(service.commands[-1],b"LOGOUT")
            searches = [s for s in service.commands if s.startswith(b"UID SEARCH")]
            self.assertEqual(len(searches),2)
            for cmd in searches:
                self.assertIn(SENDER.encode(),cmd)
                self.assertIn(ADDRESS.encode(),cmd)
                self.assertNotIn(b"UNSEEN",cmd)
            for cmd in service.commands:
                self.assertIn(cmd.split()[0],(b"LOGIN",b"UID",b"CAPABILITY",b"EXAMINE",b"LOGOUT"))
                if cmd.startswith(b"UID FETCH"):
                    self.assertIn(b"BODY.PEEK[]<0.",cmd)

    def test_unrelated_and_malformed_mail_does_not_displace_an_invitation(self):
        messages = {9:message(),10:message("proof")}
        messages.update({i:b"Subject: normal inbox traffic\r\n" for i in range(400,1200)})
        other = message(origin="https://unrelated.example.invalid")
        messages.update({i:other for i in range(200,400)})
        messages.update({i:message()+b"extra text" for i in range(30,111)})
        rows = self.read(Server(messages))
        self.assertEqual([r["sequence"] for r in rows],[10,9])

    def test_search_and_fetch_limits_apply_to_each_stage(self):
        service = Server({1:message(),**{i:message("proof") for i in range(2,302)}})
        rows = self.read(service)
        self.assertEqual(len(rows),1+mail._PER_STAGE)
        self.assertEqual(rows[-1]["stage"],"invitation")
        for command in service.commands:
            if command.startswith(b"UID FETCH"):
                self.assertLessEqual(len(command.split()[2].split(b",")),16)

    def test_server_diagnostics_and_command_history_do_not_leak(self):
        for failure in ("reject","huge"):
            output = StringIO()
            service = Server({1:message()},**{failure:True})
            with patch.object(imaplib,"Debug",5),redirect_stderr(output),redirect_stdout(output):
                with self.assertRaises(OSError) as error:
                    self.read(service)
            self.assertEqual(output.getvalue(),"")
            self.assertEqual(str(error.exception),mail._UNAVAILABLE)
            self.assertIsNone(error.exception.__context__)

    def test_missing_operator_secret_does_not_connect(self):
        with patch.dict(os.environ,{},clear=True),patch.object(mail,"_Reader") as connect:
            with self.assertRaises(OSError):
                mail.read(CFG,origin=ORIGIN,now=NOW)
            connect.assert_not_called()

    def test_bad_credentials_and_transport_errors_remain_private(self):
        with patch.dict(os.environ,{CFG["user_env"]:"operator\r\nbad"}),patch.object(mail,"_Reader") as connect:
            with self.assertRaises(OSError):
                mail.read(CFG,origin=ORIGIN,now=NOW)
            connect.assert_not_called()
        def unavailable(*args,**kwargs):
            raise ValueError(SECOND)
        with self.assertRaises(OSError) as error:
            mail.read(CFG,origin=ORIGIN,now=NOW,connect=unavailable)
        self.assertEqual(str(error.exception),mail._UNAVAILABLE)
        self.assertIsNone(error.exception.__context__)

    def test_ambiguous_mislabeled_or_duplicate_literal_is_ignored(self):
        class Pending:
            @staticmethod
            def uid(*args):
                return "OK",[(b"1 (UID 1 BODY[]<0> {2}",b"ok"),b")",
                             (b"2 (UID 1 BODY[]<0> {2}",b"ok"),b")",
                             (b"3 (UID 2 BODY[]<0> {2}",b"ok"),b" UID 3)",
                             (b"4 (UID 4 BODY[]<0> {4}",b"ok"),b")"]
        self.assertFalse(any(mail._fetch(Pending(),[1,2,3,4]).values()))
