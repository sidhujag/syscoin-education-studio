"""Synthetic intake, real local grants, scripted Studio turns and manual attestations only."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import cloud_public as worker, org_cases, org_grants, org_public as ledger
from studio import org_public_support as support, org_social, org_store as store
from tests import test_org_public as project, historical_workspace_fixture as scripted
from tests.test_org_social import Reply, TOKEN, X_ME, post, mentions, comment, listing


QUESTION="@StudioMember CaseOrchid. Which NEVM chain ID should I choose?"
ANSWER="NEVM mainnet uses chain ID 57. Tanenbaum NEVM testnet uses 5700."
SOURCE="https://docs.syscoin.org/docs/intro/status"
LINK="https://x.com/StudioMember/status/812"
FEEDBACK="https://x.com/PublicReader/status/815"


class Support(unittest.TestCase):
    connect=project.Public.connect
    ready=project.Public.ready
    record_mentions=project.Public.record_mentions
    view=project.Public.view
    calls=project.Public.calls

    def setUp(self):
        f=self.f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.dict(os.environ,{"STUDIO_REDDIT_CONTACT":"StudioMember"}))
        self.http=self.enterContext(patch.object(org_social,"HTTPSConnection")).return_value
        f.update("UPDATE org_control SET enabled=1")  # Prior historical scope for pure receipt replay only.
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        self.s=SimpleNamespace(swarm=f.swarm)
        self.addCleanup(lambda:self.assertEqual(self.calls(),[]))
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)

    def grant(self,p="x"):
        target="x:42" if p=="x" else "reddit:acct123"
        with store.database(self.f.path,write=True) as db:
            return org_grants.manage(db,self.f.now,dict(action="grant",operation="social_read",
                target=target,actor="marketing",team=False,day_limit=10,expires_at=self.f.now+86400,
                max_micros=400000,limit_micros=6000000,evidence="Check the discussion",
                remedy="Hold for review",confirm=True),[dict(action="social_read",target=target)])

    def intake(self,*questions):
        self.permission=self.grant()
        self.ready(writable=False,purpose="support")
        items=[post(501+i,at=self.f.now,text=text) for i,text in enumerate(questions or [QUESTION])]
        self.record_mentions(mentions(*items))

    def restart(self):
        self.f.restart()
        self.s.swarm=self.f.swarm

    def packet(self,actor="community",**context):
        with store.database(self.f.path) as db:
            who=store.member(db,actor)
            org_cases.attach(db,who,self.f.now,context)
            schema={"properties":{},"required":[]}
            ledger.offer(db,who,context,schema,self.f.now)
            self.assertEqual("support_answer" in schema["properties"],"support_questions" in context)
            return context

    def answer(self,context,text=ANSWER,actor="community",**extra):
        choice=dict(case_id=1,revision=1,answer=text)
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,actor,active=False)
            return ledger.apply(db,who,context,
                                dict(support_answer=choice,**extra),self.f.now)

    def human(self,action,**data):
        q,=self.view()["questions"]
        return worker.edit(self.s,dict(action=action,case_id=q["case_id"],revision=q["revision"],**data))





    def test_no_indirect_contacts_or_unrelated_answers(self):
        self.intake(QUESTION,"@StudioMember Which network is Sami's private wallet using?",
            "@StudioMember Can I move my funds to NEVM?","@StudioMember Should I pick testnet or merge mining?",
            "@StudioMember Where is the document?","@StudioMember Is NEVM live? Please do not reply.",
            "@StudioMember NEVM? Opt-out.","@StudioMember ¿NEVM? No respondas.")
        c=self.packet()
        self.assertEqual(len(c["support_questions"]),1)
        self.assertEqual(len(self.view()["questions"]),5)
        self.assertNotIn("Sami",str((c,self.view())))
        for invalid in ("See here.","My dog likes to jump in the park.",
                "Start NEVM with your wallet address","Buy another airdrop on mainnet.",
                "Which network? Ask @LocalHelper or click here.","NEVM mainnet is chain ID 1345.",
                "https://example.invalid/ on mainnet answers all your questions.",
                "The new network launched last week.",ANSWER*8):
            with self.subTest(invalid=invalid):
                self.assertIsInstance(self.answer(c,invalid),store.Held)
        self.assertIsInstance(self.answer(c,public_post={"action":"draft"}),store.Held)
        self.assertEqual(self.view()["posts"],[])
        self.assertFalse(any(q["draft"] for q in self.view()["questions"]))

    def test_stopped_reassigned_or_reconnected(self):
        self.intake()
        c=self.packet()
        self.f.update("UPDATE org_members SET active=0,retired_at=1 WHERE id='community'")
        self.assertIsInstance(self.answer(c),store.Held)
        self.f.update("UPDATE org_members SET active=1,retired_at=NULL WHERE id='community'")
        self.f.update("UPDATE org_cases SET lead_id='engineering' WHERE id=1")
        self.assertIsInstance(self.answer(c),store.Held)
        self.f.update("UPDATE org_cases SET lead_id='community' WHERE id=1")
        self.f.stop()
        self.assertIsInstance(self.answer(c),store.Held)
        self.f.update("UPDATE org_control SET enabled=1")
        self.restart()
        self.connect(rev=2,writable=False,purpose="support")
        self.f.update("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider='x'",self.f.now)
        self.assertNotIn("support_questions",self.packet())
        self.assertIsInstance(self.answer(c),store.Held)

    def test_duplicate_reobserved_question_and_stop_signal(self):
        self.intake(QUESTION,QUESTION)
        c=self.packet()
        at=self.f.now
        def seen(*texts):
            with store.database(self.f.path,write=True) as db:
                rows=[dict(id=str(501+i),text=t,at=at) for i,t in enumerate(texts)]
                self.assertEqual(ledger.collect(db,ledger.account(db,"x"),rows,self.f.now),0)
        seen(QUESTION,QUESTION)
        self.assertEqual(c["support_questions"],self.packet()["support_questions"])
        self.assertIn("Nothing was sent.",self.answer(c))
        seen("@StudioMember Please do not contact me again.","@StudioMember What is a ChainLock?")
        self.restart()
        self.assertEqual([q["held"] for q in self.view()["questions"]],[1,1])
        self.assertNotIn("support_questions",self.packet())
        self.assertIsInstance(self.answer(c),store.Held)
        with self.assertRaises(store.Conflict):
            worker.edit(self.s,dict(action="verify_answer",case_id=1,revision=2,approved=True,
                observed=ANSWER+" "+SOURCE,reply_url=LINK))
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["questions"],2)

    def test_current_revision_in_place_edit_and_new_feedback_required(self):
        self.intake()
        c=self.packet()
        self.answer(c)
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
        self.assertIsInstance(self.answer(c),store.Held)
        with self.assertRaises(store.Conflict):compare(correct,LINK.replace("812","813"))
        compare(correct)
        self.assertEqual(counts(),(1,0))
        with self.assertRaises(ValueError):confirm(FEEDBACK.replace("PublicReader","OtherName"))
        confirm(FEEDBACK.replace("815","818"))
        self.assertEqual(counts(),(1,1))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_case_sources WHERE source='x:812'")[0],1)

    def test_delayed_requester_confirmation_survives_newer_questions_on_the_same_account(self):
        self.intake()
        self.human("draft_answer",draft=ANSWER,evidence=SOURCE)
        self.human("verify_answer",approved=True,observed=ANSWER,reply_url=LINK)
        self.human("confirm",approved=True,evidence=FEEDBACK)
        correction=ANSWER+" Confirm which network you selected."
        self.human("draft_answer",draft=correction,evidence=SOURCE,correcting=True)
        def newer(first,count):
            self.f.now+=21605
            items=[post(first+i,at=self.f.now-i,text=QUESTION) for i in range(count)]
            self.record_mentions(mentions(*items))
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

    def test_topics_are_bound_to_bundled_sources(self):
        import json
        from pathlib import Path
        docs=json.loads((Path(__file__).resolve().parents[1]/"sources"/"catalog.json").read_text())
        urls={item["url"] for item in docs}
        items={"networks":"Which chain ID?","data":"Why use PoDA?","layers":"What is NEVM?",
               "finality":"How do ChainLocks work?","settlement":"What is zkSYS?","mining":"What is merge mining?"}
        self.assertEqual(set(items),set(support._CARDS))
        for subject,question in items.items():
            self.assertEqual(support.classify(question,"StudioMember"),(subject,"en"))
            self.assertIn(support._DOCS+support._CARDS[subject][2],urls)


    def test_pre_upgrade_feedback_cannot_be_reused_after_a_correction(self):
        self.intake()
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
        self.assertNotIn("support_questions",self.packet())
        corrected="For NEVM mainnet use chain ID 57."
        self.human("draft_answer",draft=corrected,evidence=SOURCE,correcting=True)
        self.human("verify_answer",approved=True,reply_url=LINK,observed=corrected)
        with self.assertRaises(ValueError):
            self.human("confirm",approved=True,evidence="https://x.com/i/web/status/815")
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],0)
