"""Synthetic BotsInbox responses and a real, in-process signed Studio application."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from email import message_from_bytes, policy
from io import StringIO
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_invitation_mail as mail
from studio import agent_onboarding, agent_worker, client_mail, client_botsinbox, org_email_invites, org_store
from studio.agent import Agent
from tests import test_email_invites as fixture
from tests.test_agent_invitation_mail import FIRST, NOW, ORIGIN, SENDER, emit, message
from tests.test_org_mail import KEY, MailFixture


BOX = dict(id="selected-1",address="personal-invite@botsinbox.com",active=1)
ACCOUNT = {"inboxes":[BOX,dict(id="another-2",address="not-selected@botsinbox.com",active=1)]}
CFG = dict(provider="botsinbox",account_id=BOX["id"],address=BOX["address"],sender=SENDER,
           key_env="AGENT_INVITE_FIRST_KEY")


def detail(ident="item-1", raw=None, received=NOW):
    # BotsInbox supplies the original decoded text, not SMTP transfer encoding.
    letter = message_from_bytes(raw or message(address=BOX["address"]),policy=policy.strict)
    return dict(id=ident,received_at=received,subject=str(letter["Subject"]),from_addr=SENDER,
                inbox_id=BOX["id"],to_addr=BOX["address"],text_body=letter.get_content(),
                attachments=[],prompt_injection_suspected=False)


def listing(*items):
    fields = ("id","received_at","subject","from_addr")
    return {"messages":[{k:row[k] for k in fields} for row in items]}


class _Offline(MailFixture):
    host = client_botsinbox.HOST

    def setUp(self):
        super().setUp()
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(client_mail, "HTTPSConnection", side_effect=self.connect))
        self.enterContext(patch.dict(os.environ,{CFG["key_env"]:KEY}))
        self.imap = self.enterContext(patch.object(mail,"_Reader",side_effect=AssertionError("Unexpected IMAP")))
        self.addCleanup(self.imap.assert_not_called)
        self.addCleanup(self.assert_gets)

    def assert_gets(self):
        for method,path,body in self.calls:
            self.assertEqual((method,body),("GET",None))
            self.assertNotIn(KEY,path)
            self.assertNotIn("join1_",path)
            self.assertNotIn(BOX["address"],path)
            self.assertNotIn("another-2",path)


class Reader(_Offline):
    def read(self,*items):
        if items:
            self.replies.extend([ACCOUNT,listing(*items),*items])
        return mail.read(CFG,origin=ORIGIN,now=NOW)

    def test_operator_supplies_one_id_and_environment_reference(self):
        self.assertEqual(mail.validate(CFG),CFG)
        for delta in (dict(provider="another"),dict(password=KEY),dict(host="elsewhere.example.invalid"),
                      dict(address="someone@example.invalid"),dict(sender="two@example.org, three@example.org"),
                      dict(account_id="../all"),dict(key_env="AGENT_KEY"),dict(key_env="AGENT_INVITE_")):
            with self.subTest(fields=list(delta)), self.assertRaises(ValueError):
                mail.validate(dict(CFG,**delta))
        del os.environ[CFG["key_env"]]
        with self.assertRaises(OSError):
            self.read()
        self.assertEqual(self.calls,[])

    def test_reconfirm_active_id_and_exact_address_before_message_access(self):
        for rows in ([],[dict(BOX,id="another-2")],[dict(BOX,active=False)],[BOX,BOX],
                     [dict(BOX,address=BOX["address"].capitalize())],
                     [dict(BOX,address="replacement@botsinbox.com")]):
            self.replies.append(dict(inboxes=rows))
            with self.assertRaises(OSError):
                self.read()
        self.assertEqual([path for _,path,_ in self.calls],["/v0/inboxes"]*6)

    def test_scoped_listing_only_reads_matching_recent_details(self):
        row = detail()
        summary = listing(row)["messages"][0]
        changes = (dict(subject="Re: "+row["subject"]),dict(from_addr="other@example.invalid"),
                   dict(test=True),dict(direction="outbound"),dict(spam=True),dict(blocked=True),
                   dict(prompt_injection_suspected=True),dict(has_attachments=True),dict(truncated=True),
                   dict(received_at=NOW-86401),dict(received_at=NOW+1),dict(cc_addr="extra@example.invalid"))
        ignored = [dict(summary,id=f"other-{i}",**fields) for i,fields in enumerate(changes)]
        self.replies.extend([ACCOUNT,dict(messages=ignored+[summary,summary]),row])
        record, = self.read()
        self.assertEqual(set(record),{"stage","expires","sequence","fingerprint","token"})
        self.assertEqual((record["stage"],record["token"]),("invitation",FIRST))
        self.assertEqual([path.partition("?")[0] for _,path,_ in self.calls],
                         ["/v0/inboxes","/v0/inboxes/selected-1/messages","/v0/messages/item-1"])
        self.assertEqual(self.query(1),dict(limit=["50"],since=["2027-01-14T07:59:59Z"]))

    def test_identifier_participant_and_timestamp_conflicts(self):
        row = detail()
        for delta in (dict(id="other"),dict(subject="Confirm your Studio agent identity"),
                      dict(inbox_id="another-2"),dict(to_addr="other@botsinbox.com"),
                      dict(received_at=NOW+.001),dict(from_addr="not-the-sender@example.invalid")):
            self.replies.extend([ACCOUNT,listing(row),dict(row,**delta)])
            with self.subTest(fields=list(delta)), self.assertRaises(OSError):
                self.read()
        summary = listing(row)["messages"][0]
        for change in (dict(inbox_id="another-2"),dict(to_addr="elsewhere@example.invalid"),
                       dict(received_at="2027-01-15T08:00:00"),dict(received_at=True)):
            self.replies.extend([ACCOUNT,dict(messages=[dict(summary,**change)])])
            with self.subTest(fields=list(change)), self.assertRaises(OSError):
                self.read()
        self.assertEqual(len(self.calls),26)

    def test_no_mass_read_on_incomplete_or_ambiguous_result(self):
        summary, = listing(detail())["messages"]
        cases = (dict(messages=[summary],has_more=True),dict(messages=[],next_page_token="more"),
                 dict(messages=[summary,dict(summary,subject="other")]),
                 dict(messages=[dict(summary,id=str(i)) for i in range(9)]),
                 dict(messages=[dict(summary,id=str(i),subject="other") for i in range(50)]))
        for page in cases:
            self.replies.extend([ACCOUNT,page])
            with self.assertRaises(OSError):
                self.read()
        self.assertEqual(len(self.calls),2*len(cases))

    def test_only_original_exact_text_qualifies(self):
        row = detail()
        text = row.pop("text_body")
        for body in (dict(body_text=text),dict(text_body=text.replace("\r\n","\n")),
                     dict(text_body=text.removesuffix("\r\n")),dict(body_text=text,body_text_clean="omitted")):
            record, = self.read(dict(row,**body))
            self.assertEqual(record["token"],FIRST)
        for body in (dict(body_text_clean=text),dict(extracted_code=FIRST),dict(snippet=text),
                     dict(text_body=text[:-4]),dict(text_body=text+"\n"),dict(text_body=text+FIRST),
                     dict(text_body=text+"\0"),dict(text_body="x"*17000),dict(text_body=text+" See below."),
                     dict(text_body=text,body_text="another body"),dict(text_body=text.replace(ORIGIN,ORIGIN+":8443")),
                     dict(text_body=text.replace("To apply","Forwarded: To apply")),dict(text_body="é")):
            with self.subTest(keys=list(body)):
                self.assertEqual(self.read(dict(row,**body)),[])

    def test_flags_attachments_and_tampered_proof_never_supply_codes(self):
        row = detail(raw=message("proof",address=BOX["address"]))
        for delta in (dict(attachments=[dict(id="never-open")]),dict(prompt_injection_suspected=True),
                      dict(has_attachments=1),dict(body_html="<div>more</div>"),dict(body_truncated=True),
                      dict(test=True),dict(direction="outgoing"),dict(spam=True),dict(reply_to="other"),
                      dict(text_body=row["text_body"].replace("Agent fingerprint: ",""))):
            self.assertEqual(self.read(dict(row,**delta)),[])
        self.assertFalse(any("never-open" in path for _,path,_ in self.calls))

    def test_delivery_clock_and_printed_deadline(self):
        iso = datetime.fromtimestamp(NOW,timezone.utc).isoformat().replace("+00:00","Z")
        [record] = self.read(detail(received=iso))
        self.assertEqual(record["expires"],NOW+720)
        for raw in (message(deadline=NOW+59),message("proof",deadline=NOW+901+60),
                    message(deadline=NOW+86460)):
            self.assertEqual(self.read(detail(raw=raw)),[])
        self.assertEqual(self.read(detail(received=NOW-86400)),[])

    def test_unavailable_rest_never_displays_provider_material(self):
        output = StringIO()
        for reply in (TimeoutError(KEY+FIRST),(401,dict(error=FIRST)),(302,dict(location="ignored")),
                      b"invalid",b"x"*1300000):
            self.replies.append(reply)
            with redirect_stdout(output),redirect_stderr(output),self.assertRaises(OSError) as problem:
                self.read()
            self.assertIsNone(problem.exception.__context__)
            self.assertEqual(str(problem.exception),mail._UNAVAILABLE)
        self.assertEqual(output.getvalue(),"")


class Worker(_Offline):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(fixture,"ADDRESS",BOX["address"]))
        self.flow = fixture.EmailInvitations()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.config = self.flow.root/"join.json"
        self.profile = dict(fixture.PROFILE,name="Selene Shore")
        self.config.write_text(json.dumps(dict(studio=ORIGIN,slots={"host-1":dict(
            approve_join=True,profile=self.profile,inbox=CFG)})))
        self.actions = []
        self.flow.issue(BOX["address"])
        self.first = self.deliver("first","invitation")

    def deliver(self, ident, stage):
        item = self.flow.deliver(stage)
        return detail(ident,emit(item,now=self.flow.now),self.flow.now)

    def reissue(self, ident):
        row = self.flow.status()
        with org_store.database(self.flow.path,write=True) as db:
            org_email_invites.reissue(db,self.flow.now,row["ref"],revision=row["revision"],**self.flow.opts)
        return self.deliver(ident,"invitation")

    def launch(self, expected, *items, drop=None):
        if items:
            self.replies.extend([ACCOUNT,listing(*items),*items])
        def dispatch(packet):
            self.actions.append(packet["action"])
            receipt = self.flow.send(packet)
            if packet["action"]==drop:
                raise TimeoutError(KEY+packet["invitation"])
            return receipt
        dispatch.studio_origin = wire.https(ORIGIN).studio_origin
        fleet = agent_cloud.Fleet(None,None)
        fleet.slot = lambda name:self.flow.root/name
        output = StringIO()
        with (patch.object(agent_cloud,"deployment",return_value=nullcontext(fleet)),
              patch.object(wire,"https",return_value=dispatch),
              patch.object(agent_onboarding,"time",SimpleNamespace(time=lambda:self.flow.now)),
              redirect_stdout(output),redirect_stderr(output)):
            code = agent_worker.main(["--onboard",str(self.config),"host-1"])
        self.assertEqual(code,int(expected not in agent_onboarding.OK))
        self.assertEqual(json.loads(output.getvalue()),dict(states=["idle"],onboarding=[expected]))
        self.assertFalse(self.replies)
        return Agent(fleet.slot("host-1"))

    def test_same_second_restart_across_both_lost_receipts(self):
        first = self.launch("check onboarding",self.first,drop="email_challenge")
        signer = wire.public_key(first,create=False)
        proof = self.deliver("verified","proof")
        self.assertEqual(proof["received_at"],self.first["received_at"])
        self.launch("check onboarding",proof,self.first,drop="join")
        self.assertEqual(self.flow.count(),1)
        count = len(self.calls)
        resumed = self.launch("submitted")
        self.assertEqual(len(self.calls),count)
        self.assertEqual(resumed.identity,first.identity)
        self.assertEqual(wire.public_key(resumed,create=False),signer)
        self.assertEqual(resumed.name,self.profile["name"])
        self.assertEqual(self.actions,["email_challenge","email_challenge","join","status"])
        self.assertIsNone(self.flow.take())
        archive = self.flow.root/"export"
        resumed.export(archive)
        for value in (BOX["address"],CFG["key_env"],KEY,"join1_",signer):
            self.assertNotIn(value,archive.read_text())

    def test_reissue_after_a_challenge_ignores_previous_proof(self):
        self.launch("awaiting proof",self.first)
        old = self.deliver("old-proof","proof")
        self.flow.now += 1
        new = self.reissue("second")
        self.launch("awaiting proof",new,old,self.first)
        self.assertNotIn("join",self.actions)
        fresh = self.deliver("new-proof","proof")
        self.flow.now += 1
        late = dict(old,id="late-old-proof",received_at=self.flow.now)
        self.launch("submitted",late,fresh,new,old,self.first)
        self.assertEqual(self.flow.count(),1)
        self.assertEqual(self.actions.count("join"),1)

    def test_delayed_old_proof_cannot_block_new_proof_in_same_second(self):
        self.launch("awaiting proof",self.first)
        old = self.deliver("old-proof","proof")
        self.flow.now += 1
        new = self.reissue("second")
        late = dict(old,id="late-old-proof",received_at=self.flow.now)
        self.launch("awaiting proof",new,late,self.first)
        fresh = self.deliver("new-proof","proof")
        self.assertEqual(fresh["received_at"],late["received_at"])
        self.launch("submitted",fresh,new,late,self.first)
        self.assertEqual(self.flow.count(),1)
        self.assertEqual(self.actions.count("join"),1)

    def test_other_applicant_proof_cannot_block_first_own_proof_in_same_second(self):
        # Someone else received the first code and asked Studio to send a
        # proof. The owner-approved worker has not started its own challenge.
        from studio import agent_email_invite
        token = self.first["text_body"].split("join1_")[1].split()[0]
        agent_email_invite.request(self.flow.agent,"join1_"+token,self.flow.send)
        other = self.deliver("other-proof","proof")
        self.launch("awaiting proof",self.first,other)
        own = self.deliver("own-proof","proof")
        self.assertEqual(own["received_at"],other["received_at"])
        self.launch("submitted",own,other,self.first)
        self.assertEqual(self.flow.count(),1)
        self.assertEqual(self.actions.count("join"),1)

    def test_same_second_reissue_requires_unambiguous_new_invitation(self):
        another = self.reissue("second")
        self.launch("check onboarding",another,self.first)
        self.launch("check onboarding",self.first,another)
        self.assertFalse(self.actions)
        self.flow.now += 61
        newest = self.reissue("third")
        self.launch("awaiting proof",newest,self.first,another)
        proof = self.deliver("proof","proof")
        self.launch("submitted",proof,newest,another,self.first)
        self.assertEqual(self.flow.count(),1)

    def test_wrong_key_or_untrusted_workspace_never_attempts_join(self):
        self.launch("awaiting proof",self.first)
        proof = self.deliver("proof","proof")
        mark = proof["text_body"].split("Agent fingerprint: ")[1].split()[0]
        wrong = dict(proof,text_body=proof["text_body"].replace(mark,"0"*16))
        elsewhere = dict(proof,text_body=proof["text_body"].replace(ORIGIN,ORIGIN+":444"))
        self.launch("awaiting proof",wrong,self.first)
        self.launch("awaiting proof",elsewhere,self.first)
        self.assertNotIn("join",self.actions)
        self.launch("submitted",proof,self.first)
        self.assertEqual(self.flow.count(),1)

    def test_submission_refused_if_the_signed_invitation_was_withdrawn(self):
        self.launch("awaiting proof",self.first)
        proof = self.deliver("proof","proof")
        self.flow.now += 2
        self.reissue("new")
        self.launch("check onboarding",proof,self.first)
        self.assertNotIn("join",self.actions)
        self.assertEqual(self.flow.count(),0)
