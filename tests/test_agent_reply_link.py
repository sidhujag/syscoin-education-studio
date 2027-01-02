"""A received Studio address is an option, never a file read by itself."""
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail as mail, agent_mail_context as context, agent_models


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

    def test_withdrawn_link_reports_unavailable_on_the_same_reply(self):
        self._linked("withdraw")

    def _linked(self,mode):
        from studio import cloud_media, org_store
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
        reports=[Documents._body(self,raw,name) for raw,name in
                 [(b"UNSELECTED_BYTES","Other.txt"),(b"SELECTED_PRIVATE_BYTES","Report.txt")]]
        for report in reports:
            Documents._send_owner(self,"upload",report)
        with f.p.db() as db:
            version=org_store.settings(db)["version"]
        source=Documents._send_owner(self,"group-message",dict(group_id=room,revision=1,version=version,
            body="Reports.",request_id="link-source",media=[r["id"] for r in reports]))["event_id"]
        link=ORIGIN+f"/#chat=group%3A{room}&message={source}&file=1"
        event=f.owner(body="Please check this report: "+link)["event_id"]
        def remove():
            with f.p.db() as db:
                cloud_media.remove(db,dict(id=reports[1]["id"],event_id=source,confirm=True))
        if mode=="withdraw":
            remove()
        def requests():
            return [r["data"] for r in f.p.sent if r["action"]=="files"]
        def answer(route,prompt,**options):
            self.assertNotIn("UNSELECTED_BYTES",prompt)
            self.assertNotIn("SELECTED_PRIVATE_BYTES",prompt)
            packet=json.loads(prompt)
            self.assertIn(link,packet["message"])
            if "local_history" not in packet:
                self.assertIn("import_linked_file",actual_functions(options))
                self.assertEqual(requests(),[])
                if mode=="ignore":
                    return agent_models.NativeTurn("I have not opened it."),(30,8)
                return agent_models.NativeTurn("",dict(id="copy",name="import_linked_file",arguments=dict(link=link))),(30,8)
            if mode=="withdraw":
                self.assertEqual(packet["local_history"],dict(file_unavailable=link))
                return agent_models.NativeTurn("The file is unavailable."),(30,8)
            local=packet["local_history"]["imported_file"]
            self.assertEqual(local["sha256"],reports[1]["sha256"])
            return agent_models.NativeTurn("I copied the selected report."),(30,8)
        with patch.object(agent_models,"complete",side_effect=answer) as provider:
            state=mail.idle(f.a,send,mail_tools=True)
            provider.assert_called_once()
            if mode=="ignore":
                self.assertEqual(requests(),[])
            else:
                self.assertEqual(state,"ready")
                expected=[dict(action="list",event=source,thread=f"group:{room}")]
                if mode=="import":
                    expected.extend([dict(action="read",event=source,slot=1,part=0,sha256=reports[1]["sha256"]),
                                     dict(action="list",event=source)])
                self.assertEqual(requests(),expected)
                if mode=="import":
                    remove()  # The continuation needs only its existing private copy.
                before=requests()
                state=mail.idle(Agent(f.a.path),send,mail_tools=True)
                self.assertEqual(requests(),before)
                self.assertEqual(provider.call_count,2)
            self.assertEqual(state,"completed")
        self.assertEqual([r["data"]["event"] for r in f.p.sent if r["action"]=="deliver"],[event])
