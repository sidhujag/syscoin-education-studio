"""Complete ordinary replies use exact signed files only when they exceed inline text."""
from base64 import b64decode
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail as mail,agent_files,agent_models,agent_shared_files
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_worker_mail import IndependentMail
from tests.test_agent_shared_documents import Documents,ORIGIN

LONG="  "+("Detailed current synthetic résultat. "*46)+"END_OF_COMPLETE_AUTHORED_REPLY\n"
SHORT="A short current answer."

class Overflow(TestCase):
    _owner=Documents._owner
    _send_owner=Documents._send_owner
    def run_mode(self,*,structured,body,memory=False,lost_upload=False):
        f=setup_fixture(self,IndependentMail())
        send=f.place(ORIGIN)
        f.private_model()
        if memory:
            note=f.a.remember("Private unrelated memory.")
            f.a.memory(enabled=True,core=[note])
        self.team=f.p
        self._owner()
        event=f.owner(body="Provide the actual complete result.")["event_id"]
        seen=[]
        def complete(route,prompt,**kw):
            seen.append(bool(kw.get("functions")))
            return agent_models.NativeTurn(body),(30,400 if len(body)>1200 else 8)
        lost=[]
        def transfer(request):
            response=send(request)
            if lost_upload and request["action"]=="files" and request["data"].get("action")=="upload" and not lost:
                lost.append(request["data"]["id"])
                raise OSError("Lost exact stage acknowledgment.")
            return response
        transfer.studio_origin=ORIGIN
        with patch.object(agent_models,"complete",side_effect=complete) as model:
            result=mail.run_one(f.a,transfer,automatic=True,mail_tools=structured)
            if lost_upload:
                self.assertEqual(result["state"],"held",result)
                self.assertEqual(len(lost),1)
                result=mail.run_one(Agent(f.a.path),transfer,automatic=True,mail_tools=structured)
            model.assert_called_once()
        with f.a.store() as db:
            row,=list(db.execute("SELECT state,reason,text,inputs,outputs FROM agent_model_runs"))
            files=[dict(r) for r in db.execute("SELECT id,name,size,sha256 FROM actor_files")] if db.execute("SELECT 1 FROM sqlite_master WHERE name='actor_files'").fetchone() else []
        sent=[r["data"] for r in f.p.sent if r["action"]=="deliver"]
        self.assertEqual((row["inputs"],row["outputs"]),(30,400 if len(body)>1200 else 8))
        if body==LONG:
            self.assertEqual(result["state"],"delivered",result)
            self.assertEqual(row["state"],"completed")
            self.assertEqual(len(sent),1)
            out,=sent
            self.assertEqual((out["event"],out["body"]),(event,"Full reply attached."))
            if memory:
                self.assertIn(event,out["recall"])
            key,=out["files"]
            if lost:
                self.assertEqual(key,lost[0])
            raw=body.encode()
            reply=f.history()[-1]
            self.assertEqual(reply["reply_to"],event)
            self.assertEqual(b64decode(self._send_owner("media",dict(id=key,event_id=reply["id"],part=0))["data"]),raw)
            local,=files
            self.assertEqual((local["name"],local["size"],local["sha256"]),("Reply.txt",len(raw),sha256(raw).hexdigest()))
            with f.a.store() as db:
                self.assertEqual(agent_files.read_bytes(db,f.a.actor,local["id"],local["sha256"],0,len(raw)),raw)
            with f.p.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM studio_media WHERE event_id=%s",(reply["id"],)).fetchone()[0],1)
        elif body==SHORT:
            self.assertEqual(result["state"],"delivered",result)
            self.assertEqual(row["state"],"completed")
            out,=sent
            self.assertEqual((out["event"],out["body"]),(event,SHORT))
            self.assertNotIn("files",out)
            self.assertFalse(files)
        else:
            self.assertNotEqual(result["state"],"delivered")
            self.assertFalse(sent)
            self.assertFalse(files)

    def test_structured_large_reply_exact_file_and_recall(self):
        self.run_mode(structured=True,body=LONG,memory=True)

    def test_plain_large_reply_exact_file(self):
        self.run_mode(structured=False,body=LONG)

    def test_short_replies_unchanged_both_modes(self):
        for structured in (False,True):
            with self.subTest(structured=structured):
                self.run_mode(structured=structured,body=SHORT)

    def test_lost_file_upload_ack_reuses_actual_bytes_and_model_receipt(self):
        self.run_mode(structured=True,body=LONG,lost_upload=True)

    def test_unsafe_long_reply_never_becomes_a_file(self):
        for structured in (False,True):
            with self.subTest(structured=structured):
                self.run_mode(structured=structured,body=LONG+"join1_unsafe")
