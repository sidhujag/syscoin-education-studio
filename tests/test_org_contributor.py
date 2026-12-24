"""No new hosted feedback exchange; exact historical review and participant custody."""
from unittest import TestCase
from studio import org_contributor, org_store as store
from tests import test_org_community as human


SCHEMA="""CREATE TABLE org_community_exchange(
    post INTEGER PRIMARY KEY REFERENCES org_community_posts(id) ON DELETE CASCADE,
    binding TEXT NOT NULL, topic TEXT NOT NULL, state TEXT NOT NULL, updated INTEGER NOT NULL,
    opening TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '', turn INTEGER)"""


class Exchanges(TestCase):
    detail="El selector muestra la cadena solo al girar la pantalla."
    reply="¿Se ve el nombre completo al poner el teléfono en horizontal?"

    def setUp(self):
        self.f=f=human.Community()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.owner,self.person=f.a,f.b
        self.project=f.invite(self.person)
        f.submit(self.person,"join",consent=True,credit="Private credit")
        f.submit(self.person,"question",body="Private question qwerty",source="https://github.com/syscoin/syscoin/issues/407")

    def post(self,user=None):
        return self.f.member(user or self.person)["posts"][0]

    def state(self,user=None):
        return self.post(user).get("exchange")

    def act(self,action,*,user=None,scope=None,**extras):
        user=user or self.person
        member=self.f.member(user)
        post=member["posts"][0]
        if scope is None:
            scope=post.get("exchange",{}).get("scope","retired")
        return self.f.act(user,action,member,post=post["id"],scope=scope,**extras)

    def seed(self,state):
        """Explicit known older receipt. This is not executable model authority."""
        f=self.f
        with store.database(f.path,write=True) as db:
            post=db.execute("SELECT id,ticket FROM org_community_posts").fetchone()
            db.execute(SCHEMA)
            pin=org_contributor._binding(db,post["ticket"])
            self.assertTrue(pin)
            db.execute("""INSERT INTO org_community_exchange(post,binding,topic,state,updated,opening,
              kind,detail,answer) VALUES(?,?, 'network',?,?,?,'challenge',?,?)""",
              (post["id"],pin,state,f.now,"¿Qué etiqueta ves?",self.detail,self.reply))

    def test_new_exchange_has_no_offer_or_mutation_and_normal_human_answer_remains(self):
        f=self.f
        self.assertIsNone(self.state())
        for action,extra in (("ask_lead",dict(topic="network",consent=True)),
                             ("exchange_detail",dict(kind="challenge",detail=self.detail,consent=True))):
            with self.assertRaises(ValueError):
                self.act(action,**extra)
        with store.database(f.path) as db:
            self.assertFalse(org_contributor._installed(db))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        member=f.member(self.owner)
        f.act(self.owner,"answer",member,post=member["posts"][0]["id"],body="A personal reply",approved=True)
        self.assertEqual(self.post()["reply"],"A personal reply")
        self.assertIsNone(self.state())

    def test_historical_review_only_exact_owner_can_share_recorded_answer(self):
        self.seed("review")
        self.assertEqual(self.state()["state"],"review")
        self.assertNotIn("answer",self.state())
        self.assertEqual(self.state(self.owner)["answer"],self.reply)
        stale=self.state(self.owner)["scope"]
        with self.assertRaises(PermissionError):
            self.act("approve_exchange",approved=True)
        self.act("approve_exchange",user=self.owner,approved=True)
        self.assertEqual(self.state()["state"],"answered")
        self.assertEqual(self.state()["answer"],self.reply)
        with self.assertRaises(store.Conflict):
            self.act("approve_exchange",user=self.owner,approved=True,scope=stale)
        with self.assertRaises(PermissionError):
            self.act("confirm_exchange",user=self.owner,confirmed=True)
        self.act("confirm_exchange",confirmed=True)
        self.assertEqual(self.post()["state"],"resolved")
        self.assertEqual(self.state()["state"],"resolved")
        self.act("withdraw_exchange")
        self.assertIsNone(self.state())
        with store.database(self.f.path) as db:
            self.assertEqual(tuple(db.execute("SELECT state,opening,kind,detail,answer,turn FROM org_community_exchange").fetchone()),
                             ("closed","","","","",None))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_old_checking_record_cannot_be_advanced_to_an_unavailable_worker(self):
        self.seed("checking")
        self.assertEqual(self.state(self.owner)["state"],"checking")
        with self.assertRaises(store.Conflict):
            self.act("approve_exchange",user=self.owner,approved=True)
        with self.assertRaises(store.Conflict):
            self.act("confirm_exchange",confirmed=True)
        self.act("withdraw_exchange",user=self.owner)
        self.assertIsNone(self.state())
        with store.database(self.f.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_historical_binding_and_viewer_revocation_do_not_transfer_answer(self):
        self.seed("review")
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_cases SET revision=revision+1")
        self.assertEqual(self.state()["state"],"ended")
        self.assertNotIn("answer",self.state(self.owner))
        with self.assertRaises(store.Conflict):
            self.act("approve_exchange",user=self.owner,approved=True)
        self.act("withdraw_exchange")
        self.assertIsNone(self.state())

    def test_historical_review_cannot_share_private_link_or_reference(self):
        self.seed("review")
        for answer in ("Visit https://example.invalid to answer.", "Case 123 contains the reply."):
            with store.database(self.f.path,write=True) as db:
                db.execute("UPDATE org_community_exchange SET answer=?",(answer,))
            with self.assertRaises(ValueError):
                self.act("approve_exchange",user=self.owner,approved=True)
            self.assertEqual(self.state()["state"],"review")
            self.assertNotIn("answer",self.state())
