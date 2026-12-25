"""Retained historical public cases and current manual evidence actions."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import cloud_public as worker, org_cases, org_public as ledger
from studio import org_public_support as support, org_social, org_store as store
from tests import test_org_public as project, historical_workspace_fixture as scripted


ANSWER="NEVM mainnet uses chain ID 57. Tanenbaum NEVM testnet uses 5700."
SOURCE="https://docs.syscoin.org/docs/intro/status"
LINK="https://x.com/StudioMember/status/812"
FEEDBACK="https://x.com/PublicReader/status/815"


class Support(unittest.TestCase):
    connect=project.Public.connect
    ready=project.Public.ready
    view=project.Public.view

    def setUp(self):
        f=self.f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.http=self.enterContext(patch.object(org_social,"HTTPSConnection")).return_value
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        self.s=SimpleNamespace(swarm=f.swarm)
        self.addCleanup(lambda:self.http.request.assert_not_called())

    def historical_question(self, remote, *, provider="x", at=None, held=False):
        """Seed one already recorded public case, never classify or contact a provider."""
        at=self.f.now if at is None else at
        url=(f"https://x.com/i/web/status/{remote}" if provider=="x" else
             f"https://www.reddit.com/r/syscoin/comments/example/_/{remote}/")
        with store.database(self.f.path,write=True) as db:
            account=ledger.account(db,provider)
            _,source,canonical=org_cases._public(url)
            result=org_cases.act(db,at,dict(action="case_create",approved=True,lead_id="community",
                url=canonical,request_id="historical:"+source,title=f"Public {provider} question · {remote}",
                criteria="Use approved public facts only.",next_action="Review the historical discussion.",
                due_at=at+store.DAY,call_budget=0),assigned_by="studio")
            key=result["case_id"]
            db.execute("""INSERT INTO org_public_questions(provider,account_id,source,at,case_id,topic)
                VALUES(?,?,?,?,?,?)""",(provider,account["account_id"],source,at,key,"historical"))
            support.install(db)
            db.execute("""INSERT INTO org_public_briefs(case_id,connection,permission,revision,subject,language,held)
                VALUES(?,?,0,0,'','',?)""",(key,account["revision"],int(held)))
            return key

    def historical_batch(self,start,count):
        for i in range(count):
            self.historical_question(start+i,at=self.f.now-i)

    def seed_questions(self,count=1):
        self.ready(writable=False,purpose="support")
        self.historical_batch(501,count)

    def hold(self,key=1):
        self.f.update("UPDATE org_public_briefs SET held=1 WHERE case_id=?",key)

    def restart(self):
        self.f.restart()
        self.s.swarm=self.f.swarm

    def human(self,action,**data):
        q,=self.view()["questions"]
        return worker.edit(self.s,dict(action=action,case_id=q["case_id"],revision=q["revision"],**data))


    def test_current_revision_in_place_edit_and_new_feedback_required(self):
        self.seed_questions()
        self.human("draft_answer",draft=ANSWER+" "+SOURCE,evidence=SOURCE)
        def compare(text,link=LINK):
            return self.human("verify_answer",approved=True,reply_url=link,observed=text)
        def confirm(link=FEEDBACK):
            return self.human("confirm",approved=True,evidence=link)
        def counts():
            o=self.view()["accounts"][0]["outcomes"]
            return o["answered"],o["requester_confirmed"]
        draft=ANSWER+" "+SOURCE
        with self.assertRaises(ValueError):confirm()
        with self.assertRaises(ValueError):compare(draft,LINK.replace("StudioMember","PublicReader"))
        compare(ANSWER)
        self.assertEqual(counts(),(0,0))
        self.restart()
        with self.assertRaises(store.Conflict):compare(draft,LINK.replace("812","813"))
        compare(draft)
        self.assertEqual(counts(),(1,0))
        for invalid in (LINK,LINK.replace("StudioMember","Other"),"https://x.com/Other/status/501",
                        LINK.replace("812","900"),"https://www.reddit.com/r/syscoin/comments/id/_/abc/"):
            with self.assertRaises(ValueError):confirm(invalid)
        confirm()
        self.restart()
        self.assertEqual(counts(),(1,1))
        self.assertNotIn("PublicReader",str(self.view()))
        with self.assertRaises(ValueError):confirm("https://x.com/PublicReader/status/899")
        correct=ANSWER+" Check the network name first."
        with self.assertRaises(ValueError):
            self.human("draft_answer",draft=correct,evidence="https://bad.invalid/",correcting=True)
        self.assertEqual(counts(),(1,1))
        self.human("draft_answer",draft=correct,evidence=SOURCE,correcting=True)
        self.restart()
        self.assertEqual(counts(),(0,0))
        q,=self.view()["questions"]
        self.assertFalse(q["drafter"])
        self.assertEqual(q["original_reply"],LINK.lower())
        self.assertFalse(q["evidence"])
        with self.assertRaises(store.Conflict):compare(correct,LINK.replace("812","813"))
        compare(correct)
        self.assertEqual(counts(),(1,0))
        with self.assertRaises(ValueError):confirm(FEEDBACK.replace("PublicReader","OtherName"))
        confirm(FEEDBACK.replace("815","818"))
        self.assertEqual(counts(),(1,1))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_case_sources WHERE source='x:812'")[0],1)

    def test_delayed_requester_confirmation_survives_newer_questions_on_the_same_account(self):
        self.seed_questions()
        self.human("draft_answer",draft=ANSWER,evidence=SOURCE)
        self.human("verify_answer",approved=True,observed=ANSWER,reply_url=LINK)
        self.human("confirm",approved=True,evidence=FEEDBACK)
        correction=ANSWER+" Confirm which network you selected."
        self.human("draft_answer",draft=correction,evidence=SOURCE,correcting=True)
        def newer(first,count):
            self.f.now+=21605
            self.historical_batch(first,count)
            self.restart()
        newer(1001,22)
        pending=self.view()["questions"][0]
        self.assertEqual((pending["case_id"],pending["draft"]),(1,correction))
        worker.edit(self.s,dict(action="verify_answer",case_id=1,revision=pending["revision"],
                                approved=True,observed=correction,reply_url=LINK))
        newer(2001,16)
        board=self.view()
        rows={q["case_id"]:q for q in board["questions"]}
        self.assertEqual(set(rows),{1,*range(24,40)})
        self.assertEqual((rows[1]["status"],rows[1]["reply_url"]),("answered",LINK.lower()))
        self.assertEqual(rows[1]["draft"],"")
        self.assertFalse(rows[1]["confirmed"])
        ack=dict(action="confirm",case_id=1,revision=rows[1]["revision"],approved=True,
                 evidence="https://x.com/Reader/status/922")
        self.connect(rev=2,account_id="43",writable=False,purpose="support")
        self.assertNotIn(1,[q["case_id"] for q in self.view()["questions"]])
        with self.assertRaises(store.Conflict):worker.edit(self.s,ack)
        self.connect(rev=3,writable=False,purpose="support")
        self.f.update("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider='x'",self.f.now)
        board=worker.edit(self.s,ack)
        self.assertEqual(board["accounts"][0]["outcomes"]["requester_confirmed"],1)
        self.assertTrue(next(q["confirmed"] for q in board["questions"] if q["case_id"]==1))
        with self.assertRaises(store.Conflict):
            worker.edit(self.s,dict(ack,evidence="https://x.com/Reader/status/923"))
        newer(3001,16)
        self.assertNotIn(1,[q["case_id"] for q in self.view()["questions"]])
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],1)

    def test_pre_upgrade_feedback_cannot_be_reused_after_a_correction(self):
        self.seed_questions()
        self.human("draft_answer",draft=ANSWER,evidence=SOURCE)
        self.human("verify_answer",approved=True,reply_url=LINK,observed=ANSWER)
        # Earlier workspaces stored the public URL on the question alone.
        with store.database(self.f.path,write=True) as db:
            db.execute("DROP TRIGGER org_public_reopen")
            db.execute("DROP TABLE org_public_briefs")
            db.execute("UPDATE org_public_questions SET confirmed=?,evidence=?",(self.f.now,FEEDBACK))
        self.restart()
        q,=self.view()["questions"]
        self.assertFalse(q["drafter"])
        corrected="For NEVM mainnet use chain ID 57."
        self.human("draft_answer",draft=corrected,evidence=SOURCE,correcting=True)
        self.human("verify_answer",approved=True,reply_url=LINK,observed=corrected)
        with self.assertRaises(ValueError):
            self.human("confirm",approved=True,evidence="https://x.com/i/web/status/815")
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],0)
