"""Offline support drafting against the bundled readings and synthetic account pages."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from studio import catalog, cloud_provider, org_public, org_social, org_store as store
from tests import test_org_public_support as support
from tests.test_cloud_provider import reply, response
from tests.test_org_social import Reply, TOKEN, comment, listing


TIMING="@StudioMember WillowNook. Why do Core and zkSYS run at different speeds?"
OVERVIEW="https://docs.syscoin.org/docs/architecture/overview"
EXPLAIN="The base aims for a block every 150 seconds. Applications can issue receipts sooner."
HEADERS="@StudioMember Why does Core download headers first?"


class References(unittest.TestCase):
    def setUp(self):
        self.project=support.Support()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()
        self.f=self.project.f

    def apply(self,context,**overrides):
        choice=dict(case_id=1,revision=1,answer=EXPLAIN)
        choice.update(overrides)
        with store.database(self.f.path,write=True) as db:
            return org_public.apply(db,store.member(db,"community"),context,dict(support_answer=choice),self.f.now)

    def test_off_card_explanation_survives_restart(self):
        self.project.intake(HEADERS)
        self.project.restart()
        packet=self.project.packet()
        brief,=packet["support_questions"]
        self.assertEqual(brief["intent"],"explain why")
        self.assertIn("headers",brief["references"][0]["topic"])
        self.assertNotIn(HEADERS,str(packet))
        text="A lightweight first pass checks accumulated work before the full download."
        self.assertIn("Nothing was sent",self.apply(packet,answer=text))
        self.project.restart()
        q,=self.project.view()["questions"]
        self.assertEqual(q["draft"],text+" https://docs.syscoin.org/docs/architecture/core")

    def test_spanish_aliases_match_public_guidance_outside_the_six_summaries(self):
        self.project.intake("@StudioMember ¿Cómo se pagan las comisiones de las transacciones?")
        packet=self.project.packet()
        brief,=packet["support_questions"]
        self.assertEqual((brief["language"],brief["concepts"]),("es",["fee","transaction"]))
        self.assertIn("publisher pays",brief["references"][0]["facts"])
        text="En la liquidación directa, quien publica paga por los datos y quien liquida paga el gas."
        self.assertIn("Nothing was sent",self.apply(packet,answer=text))

    def test_reddit_rechecks_a_generic_question_even_when_only_a_mention_changed(self):
        self.project.grant("reddit")
        self.project.ready("reddit",writable=False,purpose="support")
        article=listing(other=[dict(kind="t3",data=dict(name="t3_example",author_fullname="t2_acct123",
            subreddit_type="public",is_self=True,subreddit="Syscoin"))])
        created=self.f.now+1
        def sample(since,body):
            item=comment("abc",created_utc=created,parent_id="t3_example",link_id="t3_example",body=body)
            self.project.http.getresponse.side_effect=[Reply([article,listing(item)])]
            with store.database(self.f.path,write=True) as db:
                account=org_public.account(db,"reddit")
                rows=org_social.discussion(account,TOKEN,"t3_example",since)
                return org_public.collect(db,account,rows,self.f.now)
        self.f.now=created
        question="Mariposa. ¿Qué es un secuenciador?"
        self.assertEqual(sample(created-1,question),1)
        packet=self.project.packet()
        brief,=packet["support_questions"]
        self.assertEqual((brief["language"],brief["concepts"]),("es",["sequencer"]))
        self.assertNotIn("Mariposa",str(packet))
        self.assertNotIn("Reader_1",str(packet))
        self.f.now+=21600
        self.assertEqual(sample(created,question),0)
        self.assertEqual(self.project.packet()["support_questions"],[brief])
        self.assertEqual(sample(created,question+" @AnotherReader"),0)
        self.project.restart()
        self.assertTrue(self.project.view()["questions"][0]["held"])
        self.assertNotIn("support_questions",self.project.packet())
        self.assertIsInstance(self.apply(packet,answer="Ordena las transacciones del lote."),store.Held)

    def test_existing_question_accepts_a_free_paraphrase(self):
        self.project.intake()
        text="Check the name of the environment before comparing its identifier."
        self.assertIn("Nothing was sent",self.apply(self.project.packet(),answer=text))
        self.assertEqual(self.project.view()["questions"][0]["draft"],text+" "+support.SOURCE)

    def test_member_selects_a_different_source_in_one_hosted_turn(self):
        self.project.intake(TIMING)
        self.project.restart()
        self.f.ask("community","Prepare a local explanation for review.")
        self.f.swarm.org_api_request=cloud_provider.Provider(lambda:"offline-fixture")
        result=dict(title="Timing",report="Draft",focus="Timing",outlook="",memory="",
            signal="progress",revisit_minutes=60,messages=[],read="",reference="",team_lesson="",other_answer="",
            management=dict(action="",member_id="",rank="",role="",region="",reason=""),
            project=dict(action="",id=0,title="",body="",status="",lead_id=""),
            deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
            support_answer=dict(case_id=1,revision=1,reference_id=2,answer=EXPLAIN))
        with patch.object(cloud_provider,"HTTPSConnection") as connection:
            http=connection.return_value
            http.getresponse.return_value=reply(response(result))
            self.assertTrue(self.f.tick(after=5))
            http.request.assert_called_once()
            wire=json.loads(http.request.call_args.kwargs["body"])
        self.assertIn("reference_id",str(wire["text"]["format"]["schema"]))
        self.assertIn("150 seconds",str(wire["input"]))
        with store.database(self.f.path) as db:
            saved="\n".join(db.iterdump())
        for raw in ("WillowNook","PublicReader",TIMING):
            self.assertNotIn(raw,str(wire))
            self.assertNotIn(raw,saved)
        self.project.restart()
        q,=self.project.view()["questions"]
        self.assertEqual((q["draft"],q["citation"],q["status"]),(EXPLAIN+" "+OVERVIEW,OVERVIEW,"drafted"))
        self.assertEqual(self.project.view()["posts"],[])

    def test_only_offered_passage_may_supply_numbers_or_a_citation(self):
        self.project.intake(TIMING)
        context=self.project.packet()
        for choice in (dict(reference_id=1),dict(reference_id=3),dict(reference_id=True),
                       dict(reference_id=2,source=OVERVIEW),dict(reference_id=2,answer=EXPLAIN.replace("150","151"))):
            with self.subTest(choice=choice):
                self.assertIsInstance(self.apply(context,**choice),store.Held)
        self.assertFalse(self.project.view()["questions"][0]["draft"])

    def test_changed_or_unavailable_bundled_reference_holds_an_existing_offer(self):
        self.project.intake(HEADERS)
        context=self.project.packet()
        pages=catalog._load_catalog(Path(__file__).resolve().parents[1]/"sources")
        original=pages["auxpow-core"]
        for change in (dict(source_pin=""),dict(source_pin="changed"),dict(url="https://invalid.example/"),
                       dict(excerpt=original["excerpt"].replace("Why Core synchronizes headers first","Changed"))):
            with self.subTest(change=list(change)),patch.object(catalog,"_load_catalog",
                    return_value={**pages,"auxpow-core":dict(original,**change)}):
                self.assertNotIn("support_questions",self.project.packet())
                self.assertIsInstance(self.apply(context,answer="Check accumulated work before downloading."),store.Held)
        self.assertFalse(self.project.view()["questions"][0]["draft"])

    def test_unclear_sensitive_or_withdrawn_questions_never_reach_the_agent(self):
        self.project.intake("@StudioMember Can I get some help?",HEADERS+" Here is my private address.",
            HEADERS+" Please do not reply.",HEADERS+" Ask @Reader.",HEADERS+" …")
        self.assertNotIn("support_questions",self.project.packet())
        self.assertEqual(len(self.project.view()["questions"]),4)

    def test_original_card_only_brief_is_still_usable(self):
        self.project.intake()
        self.f.update("UPDATE org_public_briefs SET subject='networks' WHERE case_id=1")
        self.project.restart()
        self.assertIn("Nothing was sent",self.project.answer(self.project.packet()))
