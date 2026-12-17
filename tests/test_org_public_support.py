"""Synthetic intake, real local grants, scripted Studio turns and manual attestations only."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import cloud_public as worker, org_cases, org_grants, org_public as ledger
from studio import org_public_support as support, org_social, org_store as store
from tests import test_org_public as project, test_org_runtime as scripted
from tests.test_org_social import Reply, TOKEN, X_ME, post, mentions, comment, listing


QUESTION="@StudioMember CaseOrchid. Which NEVM chain ID should I choose?"
ANSWER="NEVM mainnet uses chain ID 57. Tanenbaum NEVM testnet uses 5700."
SOURCE="https://docs.syscoin.org/docs/intro/status"
LINK="https://x.com/StudioMember/status/812"
FEEDBACK="https://x.com/PublicReader/status/815"


class Support(unittest.TestCase):
    connect=project.Public.connect
    ready=project.Public.ready
    tick=project.Public.tick
    view=project.Public.view
    calls=project.Public.calls

    def setUp(self):
        f=self.f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.dict(os.environ,{"STUDIO_REDDIT_CONTACT":"StudioMember"}))
        self.http=self.enterContext(patch.object(org_social,"HTTPSConnection")).return_value
        self.enterContext(patch.object(worker,"_key",return_value=TOKEN))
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
        self.assertTrue(self.tick(X_ME,mentions(*items)))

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

    def test_x_real_turn_zero_writes_and_owner_followup(self):
        self.intake()
        f=self.f
        self.restart()
        f.ask("community","Draft this support answer. Separately, when will you follow up?")
        claim="I posted the response and resolved it."
        self.assertTrue(f.tick(after=5,support_answer=dict(case_id=1,revision=1,answer=ANSWER),
            report=claim,memory=claim,team_lesson=claim,messages=[scripted.mail("engineering",claim)],
            other_answer="I will check tomorrow."))
        c,=f.sent
        self.assertEqual(c["you"]["id"],"community")
        brief,=c["support_questions"]
        self.assertEqual((brief["case_id"],brief["revision"],brief["source"],brief["language"]),(1,1,SOURCE,"en"))
        self.assertNotIn("project_accounts",c)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE body=?",claim))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body=?",claim))
        report=f.one("SELECT body FROM org_events WHERE title='Project account'")[0]
        self.assertIn("Nothing was sent.",report)
        self.assertIn("I will check tomorrow.",report)
        self.restart()
        v=self.view()
        q,=v["questions"]
        self.assertEqual((q["status"],q["revision"],q["drafter"],q["draft"]),("drafted",2,"community",ANSWER+" "+SOURCE))
        self.assertEqual(v["posts"],[])
        self.assertEqual(v["accounts"][0]["outcomes"]["answered"],0)
        self.assertEqual([r[0] for r in f.rows("SELECT action FROM org_grant_claims")],["social_read"]*2)
        for private in ("PublicReader","CaseOrchid",TOKEN):
            self.assertNotIn(private,str((c,v)))
        self.assertNotIn("support_questions",self.packet())
        self.assertIsInstance(self.answer(c),store.Held)

    def test_reddit_checked_top_level_comment_spanish(self):
        self.grant("reddit")
        self.ready("reddit",writable=False,purpose="support")
        at=self.f.now+1
        self.f.now=at
        article=listing(other=[{"kind":"t3","data":dict(name="t3_example",author_fullname="t2_acct123",
            subreddit_type="public",is_self=True,subreddit="Syscoin")}])
        base=dict(created_utc=at,parent_id="t3_example",link_id="t3_example")
        visible=listing(comment("abc",**base,body="Orquídea. ¿Cuál es el ID de cadena de Tanenbaum?"),
            comment("def",**base,subreddit_type="private",body="What is NEVM?"),
            comment("ghi",**base,author="StudioMember",body="What is NEVM?"),
            comment("jkl",**dict(base,parent_id="t1_abc"),body="What is NEVM?"))
        self.http.getresponse.side_effect=[Reply([article,visible])]
        with store.database(self.f.path,write=True) as db:
            a=ledger.account(db,"reddit")
            items=org_social.discussion(a,TOKEN,"t3_example",at-1)
            self.assertEqual(ledger.collect(db,a,items,at),1)
        self.f.ask("community","Prepare the answer for review.")
        text="La red de pruebas NEVM de Tanenbaum usa el ID de cadena 5700."
        self.assertTrue(self.f.tick(after=5,support_answer=dict(case_id=1,revision=1,answer=text)))
        c,=self.f.sent
        brief,=c["support_questions"]
        self.assertEqual(brief["language"],"es")
        base="https://www.reddit.com/r/syscoin/comments/example/_/"
        q,=self.view()["questions"]
        self.assertEqual((q["url"],q["draft"]),(base+"abc/",text+" "+SOURCE))
        for private in ("Orquídea","Reader_1",TOKEN):
            self.assertNotIn(private,str((c,q)))
        with self.assertRaises(ValueError):
            self.human("verify_answer",approved=True,observed=q["draft"],reply_url=base.replace("example","other")+"ack/")
        self.human("verify_answer",approved=True,observed=q["draft"],reply_url=base+"reply/")
        self.human("confirm",approved=True,evidence=base+"ack/")
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],1)

    def test_autonomous_private_safe_offer_and_authority_recheck(self):
        self.intake()
        self.restart()
        f=self.f
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[0]["you"]["id"],"marketing")
        self.assertNotIn("support_questions",f.sent[0])
        context=self.packet()
        self.assertEqual(len(context["support_questions"]),1)
        for member in ("coordinator","marketing","engineering"):
            self.assertNotIn("support_questions",self.packet(member))
            self.assertIsInstance(self.answer(context,actor=member),store.Held)
        for mode in ("group_request","huddle","simulation","voice_request","voice_followup","reading_project"):
            self.assertNotIn("support_questions",self.packet(**{mode:{}}))
        def revoke():
            with store.database(f.path,write=True) as db:
                org_grants.manage(db,f.now,dict(action="revoke",**self.permission),[])
        self.assertTrue(f.tick(after=5,during=revoke,support_answer=dict(case_id=1,revision=1,answer=ANSWER)))
        self.assertEqual(f.sent[-1]["you"]["id"],"community")
        self.assertTrue(f.sent[-1]["support_questions"])
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner'"))
        self.assertFalse(self.view()["questions"][0]["draft"])
        self.grant()
        self.restart()
        self.assertNotIn("support_questions",self.packet())
        self.assertIsInstance(self.answer(context),store.Held)

    def test_auto_draft_needs_no_owner_intervention(self):
        self.intake()
        f=self.f
        self.assertTrue(f.tick(after=5))  # Operation receipt to the connected operator.
        self.restart()
        self.assertTrue(f.tick(after=5,support_answer=dict(case_id=1,revision=1,answer=ANSWER)))
        self.assertEqual([c["you"]["id"] for c in f.sent],["marketing","community"])
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner'"))
        self.assertEqual(self.view()["questions"][0]["draft"],ANSWER+" "+SOURCE)
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["accepted"],0)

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
        self.assertTrue(self.tick(X_ME))
        self.assertNotIn("support_questions",self.packet())
        self.assertIsInstance(self.answer(c),store.Held)

    def test_duplicate_reobserved_question_and_stop_signal(self):
        self.intake(QUESTION,QUESTION)
        c=self.packet()
        at=self.f.now-1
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
            self.assertTrue(self.tick(X_ME,mentions(*items)))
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
        self.assertTrue(self.tick(X_ME))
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

    def test_exact_hosted_wire_schema_and_local_receipt(self):
        import json
        from studio import cloud_provider
        from tests.test_cloud_provider import reply, response
        self.intake()
        self.f.ask("community","Prepare one local answer.")
        self.f.swarm.org_api_request=cloud_provider.Provider(lambda:"offline-fixture")
        result=dict(title="Answer",report="I already posted it.",focus="Check the source",
            outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",
            reference="",team_lesson="",other_answer="",
            management=dict(action="",member_id="",rank="",role="",region="",reason=""),
            project=dict(action="",id=0,title="",body="",status="",lead_id=""),
            deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
            support_answer=dict(case_id=1,revision=1,answer=ANSWER))
        with patch.object(cloud_provider,"HTTPSConnection") as connection:
            http=connection.return_value
            http.getresponse.return_value=reply(response(result))
            self.assertTrue(self.f.tick(after=5))
            http.request.assert_called_once()
            data=json.loads(http.request.call_args.kwargs["body"])
        wire=data["text"]["format"]["schema"]
        self.assertIn("support_answer",wire["required"])
        self.assertNotIn("public_post",wire["properties"])
        self.assertIn("support_questions",str(data["input"]))
        self.assertNotIn("PublicReader",str(data))
        self.assertNotIn("CaseOrchid",str(data))
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens FROM org_turns")),(1,125,34))
        self.assertEqual(self.view()["questions"][0]["draft"],ANSWER+" "+SOURCE)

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
