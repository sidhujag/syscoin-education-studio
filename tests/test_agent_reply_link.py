"""A received Studio address is an option, never a file read by itself."""
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_mail_context as context, agent_models


class Offer(TestCase):
    def test_only_complete_current_links_in_the_message_body_are_selectable(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE arrival_link(singleton,origin,member,state)")
        db.execute("INSERT INTO arrival_link VALUES(1,'https://studio.example:443','mia','placed')")
        link="https://studio.example/#chat=group%3A4&message=42&file=0"
        other=link.replace("42","43")
        def offer(body,**options):
            msg=dict(id=9,kind="group",body=body,quote=dict(text=other))
            return context._offer(db,None,msg,{},card="",sender=None,mail_route="",**options)
        def select(url):
            return agent_models.NativeTurn("",dict(id="copy",name="import_linked_file",arguments=dict(link=url)))
        plain=offer("Hello.")
        for body in [link.replace("studio.","other."),link+"&extra=x",link+"1",link.rsplit("&",1)[0],
                     "https://other.example/?redirect="+link]:
            self.assertEqual(offer(body).native_contract(),plain.native_contract())
        for body,expected in [
            ("Can you review [Report]("+link+")?",(link,)),
            ("[A]("+link+")[B]("+other+")",(link,other)),
            ("[A]("+link+")\n[B]("+other+")",(link,other)),
            ("[A]("+link+"&extra=x) [B]("+other+")",(other,)),
            ("[A]("+link+"5)?",()),
            ("Can you read "+link+"?!",(link,)),
            ("Open “"+link+"” now.",(link,)),
            ("請看「"+link+"」和"+other+"。",(link,other)),
            (link+"?extra=1",()),
            (link+"&file=2",()),
            (link+"\n"+link,(link,)),
        ]:
            with self.subTest(body=body):
                self.assertEqual(offer(body).file_links,expected)
        self.assertFalse(offer(link,check="a signed page").file_links)
        choice=offer("Please check ("+link+").",check="local1|prior",local_check=True)
        with self.assertRaises(ValueError):
            choice.native_unpack(select(other))
        _,proposal,_=choice.native_unpack(select(link))
        self.assertEqual(proposal,dict(local_history=dict(shared_file=dict(link=link)),history_parent="local1|prior"))


class Reply(TestCase):
    def test_agent_can_ignore_a_link_without_fetching_or_taking_another_turn(self):
        self._linked("ignore")

    def test_chosen_group_link_imports_only_its_slot_and_resumes_the_dm(self):
        self._linked("import")

    def test_explicit_read_after_withdrawal_answers_from_the_imported_report(self):
        self._linked("read")

    def test_withdrawn_link_reports_unavailable_on_the_same_reply(self):
        self._linked("withdraw")

    def test_refused_link_metadata_does_not_block_later_mail(self):
        self._linked("refused",deny="list")

    def test_refused_link_read_does_not_block_later_mail(self):
        self._linked("refused",deny="read")

    def test_interrupted_link_reuses_the_decision_until_the_read_succeeds(self):
        self._linked("import",retry=(TimeoutError,wire.SequenceRejected,wire.StaleSequence,wire.Superseded))

    def _linked(self,mode,*,deny="",retry=()):
        from studio import cloud_assembly, cloud_media, org_store
        from studio.agent import Agent
        from tests.borrowed_fixture import setup_fixture
        from tests.native_work_fixture import actual_functions
        from tests.test_agent_worker_mail import IndependentMail
        from tests.test_agent_shared_documents import Documents, ORIGIN
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        self.team=f.p
        Documents._owner(self)
        room=f.owner("create_group",title="Shared reports",members=["coordinator",f.member])["group_id"]
        report=b"SELECTED_PRIVATE_BYTES\nBuild passed." if mode=="read" else b"SELECTED_PRIVATE_BYTES"
        reports=[Documents._body(self,raw,name) for raw,name in
                 [(b"UNSELECTED_BYTES","Other.txt"),(report,"Report.txt")]]
        for upload in reports:
            Documents._send_owner(self,"upload",upload)
        with f.p.db() as db:
            version=org_store.settings(db)["version"]
        source=Documents._send_owner(self,"group-message",dict(group_id=room,revision=1,version=version,
            body="Reports.",request_id="link-source",media=[r["id"] for r in reports]))["event_id"]
        link=ORIGIN+f"/#chat=group%3A{room}&message={source}&file=1"
        body="Check the build.\n\n[Report.txt]("+link+")" if mode=="read" else "Please check this report: "+link
        event=f.owner(body=body)["event_id"]
        if deny:
            later=f.owner(body="Are you still available?")["event_id"]
        if deny or retry:
            # Keep the signed placement and the normal request log. Fail only the selected file read.
            original=cloud_assembly.exchange
            failures=iter(retry)
            def exchange(service,request):
                if request["action"]=="files":
                    if request["data"]["action"]==deny:
                        raise wire.ResponseRejected()
                    if failure:=next(failures,None):
                        raise failure()
                return original(service,request)
            self.enterContext(patch.object(cloud_assembly,"exchange",exchange))
        def remove():
            with f.p.db() as db:
                cloud_media.remove(db,dict(id=reports[1]["id"],event_id=source,confirm=True))
        if mode=="withdraw":
            remove()
        def requests():
            return [r["data"] for r in f.p.sent if r["action"]=="files"]
        def answer(route,prompt,**options):
            self.assertNotIn("UNSELECTED_BYTES",prompt)
            packet=json.loads(prompt)
            if deny and "Are you still available?" in packet["message"]:
                self.assertNotIn("SELECTED_PRIVATE_BYTES",prompt)
                self.assertNotIn("local_history",packet)
                return agent_models.NativeTurn("Yes."),(30,8)
            self.assertIn(link,packet["message"])
            if mode=="read" and "previous_local_results" in packet:
                result=packet["previous_local_results"]["local_file"]["result"]
                self.assertEqual(result["text"],report.decode())
                return agent_models.NativeTurn(result["text"].splitlines()[-1]),(30,8)
            self.assertNotIn("SELECTED_PRIVATE_BYTES",prompt)
            if mode=="read":
                self.assertNotIn("Build passed.",prompt)
            if "local_history" not in packet:
                self.assertIn("import_linked_file",actual_functions(options))
                self.assertEqual(requests(),[])
                if mode=="ignore":
                    return agent_models.NativeTurn("I have not opened it."),(30,8)
                return agent_models.NativeTurn("",dict(id="copy",name="import_linked_file",arguments=dict(link=link))),(30,8)
            if mode=="withdraw" or deny:
                self.assertEqual(packet["local_history"],dict(file_unavailable=link))
                return agent_models.NativeTurn("The file is unavailable."),(30,8)
            local=packet["local_history"]["imported_file"]
            self.assertEqual(local["sha256"],reports[1]["sha256"])
            if mode=="read":
                self.assertIn("local_file",actual_functions(options))
                args=dict(action="read",id=local["id"],sha256=local["sha256"],offset=0,name="",text="")
                return agent_models.NativeTurn("",dict(id="read",name="local_file",arguments=args)),(30,8)
            return agent_models.NativeTurn("I copied the selected report."),(30,8)
        with patch.object(agent_models,"complete",side_effect=answer) as provider:
            state=mail.idle(f.a,send,mail_tools=True)
            provider.assert_called_once()
            lookup=dict(action="list",event=source,thread=f"group:{room}")
            for i in range(len(retry)):
                self.assertEqual(state,"held")
                self.assertEqual(requests(),[lookup]*(i+1))
                self.assertFalse(f.a.file("list")["files"])
                state=mail.idle(Agent(f.a.path),send,mail_tools=True)
                provider.assert_called_once()
            if mode=="ignore":
                self.assertEqual(requests(),[])
            else:
                self.assertEqual(state,"ready")
                expected=[lookup]*(len(retry)+1)
                if mode in ("import","read") or deny=="read":
                    expected.append(dict(action="read",event=source,slot=1,part=0,sha256=reports[1]["sha256"]))
                if mode in ("import","read"):
                    expected.append(dict(action="list",event=source))
                self.assertEqual(requests(),expected)
                if mode in ("import","read"):
                    remove()  # The continuation needs only its existing private copy.
                before=requests()
                state=mail.idle(Agent(f.a.path),send,mail_tools=True)
                self.assertEqual(requests(),before)
                self.assertEqual(provider.call_count,2)
                if mode=="read":
                    self.assertEqual(state,"ready")
                    self.assertFalse(any(r["action"]=="deliver" for r in f.p.sent))
                    state=mail.idle(Agent(f.a.path),send,mail_tools=True)
                    self.assertEqual(requests(),before)
                    self.assertEqual(provider.call_count,3)
                    self.assertEqual([r["data"]["body"] for r in f.p.sent if r["action"]=="deliver"],["Build passed."])
            self.assertEqual(state,"completed")
            if deny:
                self.assertEqual(mail.idle(Agent(f.a.path),send,mail_tools=True),"completed")
                self.assertEqual(provider.call_count,3)
                self.assertEqual(requests(),before)
                self.assertFalse(f.a.file("list")["files"])
                self.assertEqual([(r["data"]["event"],r["data"]["body"]) for r in f.p.sent if r["action"]=="deliver"],
                                 [(event,"The file is unavailable."),(later,"Yes.")])
                return
        self.assertEqual([r["data"]["event"] for r in f.p.sent if r["action"]=="deliver"],[event])
