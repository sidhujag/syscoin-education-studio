"""Cross-channel behaviour. Exercise the worker and its real SQLite history offline."""
import unittest
from tests import test_org_runtime as scripted


class PersonalRecall(unittest.TestCase):
    def setUp(self):
        f = self.f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.request.side_effect = self.answer

    def answer(self, name, model, context, schema, instructions, **opts):
        if name != "organization_reply":
            return self.f.provider(name,model,context,schema,instructions,**opts)
        if self.f.before:
            self.f.before()
        opts["before_send"]()
        self.f.sent.append(context)
        if self.f.during:
            self.f.during()
        return {"answer":self.f.answer.get("answer","Understood.")},scripted.USAGE

    def turn(self, actor, prompt, *, voice=False, **options):
        f = self.f
        f.now += 4
        f.owner_action("ask" if voice else "message",member_id=actor,body=prompt)
        self.assertTrue(f.tick(after=5,**options))
        ctx = f.sent[-1]
        self.assertEqual(ctx["you"]["id"],actor)
        self.assertNotIn("_episode_rows",ctx)
        return ctx.get("earlier_studio",[])

    def test_same_topic_different_people_and_latest_correction(self):
        for actor,place in (("engineering","Maple Park"),("marketing","Clover Glen"),("auxpow","Eagle Bay")):
            self.turn(actor,"Meet for the picnic at "+place+".")
        self.turn("engineering","Scratch that, let's go to Birch Grove instead.")
        self.f.restart()
        question = "Where did we decide to have the picnic?"
        for actor,place in (("engineering","Birch Grove"),("marketing","Clover Glen"),("auxpow","Eagle Bay")):
            with self.subTest(actor=actor):
                history = self.turn(actor,question,voice=True)
                self.assertIn(place,history[0]["text"])
                self.assertEqual(history[0]["sender"],"owner")
                for other in {"Birch Grove","Clover Glen","Eagle Bay"}-{place}:
                    self.assertNotIn(other,str(history))

    def test_reply_keeps_its_original_question_and_attribution(self):
        self.turn("engineering","What did you think of the coast?",voice=True,
                  answer="I liked watching the eagles on Oak Beach.")
        self.f.restart()
        history = self.turn("engineering","What did you say about the coast?")
        self.assertTrue(any(i["sender"]=="you" and "Oak Beach" in i["text"] for i in history))
        self.assertFalse(self.turn("marketing","What did you say about the coast?"))

    def test_new_subject_precedes_previous_question(self):
        self.turn("coordinator","The mural depicts a hummingbird.")
        self.turn("coordinator","The picnic is at Willow Point.")
        self.turn("coordinator","What is on the mural?",voice=True)
        self.f.restart()
        result = self.turn("coordinator","Who told you where the picnic is?",voice=True)
        self.assertIn("Willow Point",str(result))
        self.assertNotIn("hummingbird",str(result))
        self.assertIn("Willow Point",str(self.turn("coordinator","How do you know?",voice=True)))

    def test_correction_during_reply_prevents_persisting_an_outdated_answer(self):
        f = self.f
        f.stop()
        f.owner_action("message",member_id="coordinator",body="Our newsletter title is Orchard.")
        item = f.owner_action("ask",member_id="coordinator",body="What is our newsletter title?")
        def change():
            f.owner_action("message",member_id="coordinator",body="Correction. Our newsletter title is Grove.")
        self.assertTrue(f.tick(after=5,during=change,answer="Orchard."))
        self.assertEqual(tuple(f.one("SELECT status,answer FROM org_questions WHERE id=?",item["item_id"])),
                         ("cancelled",""))
        self.assertEqual(f.usage()["calls"],1)
        f.restart()
        self.assertIn("Grove",self.turn("coordinator","What is the newsletter title?",voice=True)[0]["text"])
